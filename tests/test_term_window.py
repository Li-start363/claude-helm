#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""原生终端窗口（实验，PTY + xterm.js）离线回归：端点参数校验、SSE 输出、终端窗口发送与中断。

不启动真 claude：用假 TermSession + 假 MANAGED 记录验证逻辑；真机冒烟另行手动做。
运行：python3 -I tests/test_term_window.py
"""
import base64
import json
import socket
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import server  # noqa: E402


class FakeTerm:
    def __init__(self, data=b''):
        self.sid = 'sid1'
        self.pid = 4242
        self.master_fd = 0
        self.buf = bytearray(data)
        self.base = 0
        self.end = len(data)
        self.closed = False
        self.exit_code = None
        self.cond = threading.Condition()
        self.written = []

    def write(self, data):
        if self.closed:
            return False
        self.written.append(data)
        return True


class TermInputResizeTests(unittest.TestCase):
    def test_input_unknown_sid(self):
        with mock.patch.dict(server.TERMS, {}, clear=True):
            r = server._term_input('nope', 'aGk=')
        self.assertFalse(r.get('ok'))
        self.assertEqual(r.get('code'), 'not_found')

    def test_input_bad_base64(self):
        ts = FakeTerm()
        with mock.patch.dict(server.TERMS, {'sid1': ts}, clear=True):
            r = server._term_input('sid1', '!!!not-b64')
        self.assertFalse(r.get('ok'))
        self.assertEqual(ts.written, [])

    def test_input_empty_rejected(self):
        ts = FakeTerm()
        with mock.patch.dict(server.TERMS, {'sid1': ts}, clear=True):
            r = server._term_input('sid1', '')
        self.assertFalse(r.get('ok'))
        self.assertEqual(ts.written, [])

    def test_input_writes_decoded_bytes(self):
        ts = FakeTerm()
        with mock.patch.dict(server.TERMS, {'sid1': ts}, clear=True):
            r = server._term_input('sid1', base64.b64encode('中文\r'.encode('utf-8')).decode())
        self.assertTrue(r.get('ok'))
        self.assertEqual(b''.join(ts.written), '中文\r'.encode('utf-8'))

    def test_input_closed_term(self):
        ts = FakeTerm()
        ts.closed = True
        with mock.patch.dict(server.TERMS, {'sid1': ts}, clear=True):
            r = server._term_input('sid1', 'aGk=')
        self.assertFalse(r.get('ok'))
        self.assertEqual(r.get('code'), 'not_running')

    def test_resize_unknown_and_invalid(self):
        with mock.patch.dict(server.TERMS, {}, clear=True):
            self.assertEqual(server._term_resize('nope', 80, 24).get('code'), 'not_found')
        ts = FakeTerm()
        with mock.patch.dict(server.TERMS, {'sid1': ts}, clear=True):
            self.assertFalse(server._term_resize('sid1', 'x', 24).get('ok'))

    def test_resize_clamps_and_ioctl(self):
        ts = FakeTerm()
        if sys.platform.startswith('win'):
            ts.proc = mock.Mock()
            ts.master_fd = None
            with mock.patch.dict(server.TERMS, {'sid1': ts}, clear=True):
                r = server._term_resize('sid1', 9999, 1)
            self.assertTrue(r.get('ok'))
            self.assertEqual((r.get('cols'), r.get('rows')), (400, 5))
            ts.proc.resize_pty.assert_called_once_with(400, 5)
            return
        calls = []

        def fake_ioctl(fd, req, data):
            calls.append((fd, req, data))

        with mock.patch.dict(server.TERMS, {'sid1': ts}, clear=True), \
             mock.patch.object(server.fcntl, 'ioctl', fake_ioctl):
            r = server._term_resize('sid1', 9999, 1)
        self.assertTrue(r.get('ok'))
        self.assertEqual((r.get('cols'), r.get('rows')), (400, 5))
        self.assertEqual(len(calls), 1)


class TermSpawnValidationTests(unittest.TestCase):
    def test_bad_resume_sid(self):
        r = server._term_spawn(resume_sid='../../etc')
        self.assertFalse(r.get('ok'))

    def test_bad_types(self):
        self.assertFalse(server._term_spawn(text=123).get('ok'))
        self.assertFalse(server._term_spawn(model=123).get('ok'))
        self.assertFalse(server._term_spawn(name=123).get('ok'))

    def test_windows_unsupported(self):
        with mock.patch.object(server, '_term_supported', return_value=False):
            r = server._term_spawn(cwd='/tmp')
        self.assertFalse(r.get('ok'))
        self.assertIn('原生终端', r.get('error') or '')

    def test_windows_conpty_spawn_path(self):
        """Windows ConPTY 分支：调用 win_bridge.spawn_conpty 并把 TermSession 接入 TERMS/MANAGED。"""
        if not server.IS_WIN:
            self.skipTest('Windows ConPTY 分支专属')
        seen = {}
        class Proc:
            pid = 4242
            is_conpty = True
            stdin = stdout = stderr = None
            def poll(self):
                return None
            def wait(self, timeout=None):
                return 0
            def terminate(self):
                pass
        class TS:
            pass
        class Th:
            def __init__(self, *a, **k):
                pass
            def start(self):
                pass
        sid_holder = {}
        def fake_ts(sid, *a, **k):
            sid_holder['sid'] = sid
            return TS()
        with mock.patch.object(server, '_term_supported', return_value=True), \
             mock.patch.object(server, '_spawn_preflight', lambda c, v: ''), \
             mock.patch.object(server, '_active_provider_env', lambda: {}), \
             mock.patch.object(server, '_default_skip_perms', lambda: False), \
             mock.patch('win_bridge.spawn_conpty', lambda cmd, cwd=None, env=None, rows=40, cols=120: (seen.update(env=env, cmd=cmd) or Proc())), \
             mock.patch.object(server, 'TermSession', fake_ts), \
             mock.patch.object(server.threading, 'Thread', Th):
            r = server._term_spawn(cwd='/tmp', text='hello')
        try:
            self.assertTrue(r.get('ok'), r)
            self.assertTrue(r.get('term'))
            self.assertEqual(seen['env'].get('TERM_PROGRAM'), 'Windows_Terminal')
            self.assertIn('--session-id', seen['cmd'])
        finally:
            sid = sid_holder.get('sid')
            with server.MANAGED_LOCK:
                server.MANAGED.pop(sid, None)
            with server.TERMS_LOCK:
                server.TERMS.pop(sid, None)

    def test_resume_missing_sid(self):
        self.assertFalse(server._term_resume('').get('ok'))


    def test_spawn_env_mimics_terminal_app_for_mascot(self):
        """Clawd 吉祥物按 TERM_PROGRAM 选画法：POSIX 模拟 Terminal.app，Windows ConPTY 模拟 Windows_Terminal。"""
        if sys.platform.startswith('win'):
            return self.test_windows_conpty_spawn_path()
        seen = {}

        class Proc:
            pid = 4242
            stdin = stdout = stderr = None
            def poll(self):
                return None
            def wait(self, timeout=None):
                return 0
            def terminate(self):
                pass

        class TS:
            pass

        class Th:
            def __init__(self, *a, **k):
                pass
            def start(self):
                pass

        def fake_popen(cmd, **kw):
            seen['env'] = kw.get('env') or {}
            return Proc()

        sid_holder = {}

        def fake_ts(sid, *a, **k):
            sid_holder['sid'] = sid
            return TS()

        with mock.patch.object(server.sys, 'platform', 'darwin'), \
             mock.patch.object(server, '_spawn_preflight', lambda c, v: ''), \
             mock.patch.object(server, '_active_provider_env', lambda: {}), \
             mock.patch.object(server, '_default_skip_perms', lambda: False), \
             mock.patch.object(server.pty, 'openpty', lambda: (10, 11)), \
             mock.patch.object(server.fcntl, 'ioctl', lambda *a: None), \
             mock.patch.object(server.os, 'close', lambda fd: None), \
             mock.patch.object(server.subprocess, 'Popen', fake_popen), \
             mock.patch.object(server, 'TermSession', fake_ts), \
             mock.patch.object(server.threading, 'Thread', Th):
            r = server._term_spawn(cwd='/tmp')
        try:
            self.assertTrue(r.get('ok'), r)
            env = seen.get('env') or {}
            self.assertEqual(env.get('TERM_PROGRAM'), 'Apple_Terminal')
            self.assertEqual(env.get('COLORTERM'), 'truecolor')
            self.assertEqual(env.get('TERM'), 'xterm-256color')
        finally:
            sid = sid_holder.get('sid')
            with server.MANAGED_LOCK:
                server.MANAGED.pop(sid, None)
            with server.TERMS_LOCK:
                server.TERMS.pop(sid, None)


class TermManagedRoutingTests(unittest.TestCase):
    def _info(self, ts):
        return {'sid': 'sid1', 'pid': 4242, 'term': True, 'term_obj': ts, 'proc': mock.Mock()}

    def test_managed_send_writes_text_and_cr(self):
        ts = FakeTerm()
        with mock.patch.object(server, '_managed_lookup', lambda sid: self._info(ts) if sid == 'sid1' else None):
            r = server._managed_send('sid1', 'hello')
        self.assertTrue(r.get('ok'))
        self.assertEqual(r.get('via'), 'pty')
        self.assertEqual(b''.join(ts.written), b'hello\r')

    def test_managed_send_rejects_images(self):
        ts = FakeTerm()
        with mock.patch.object(server, '_managed_lookup', lambda sid: self._info(ts)):
            r = server._managed_send('sid1', 'hi', images=[{'media_type': 'image/png', 'data': 'aGk='}])
        self.assertFalse(r.get('ok'))
        self.assertEqual(r.get('code'), 'images_text_only')
        self.assertEqual(ts.written, [])

    def test_managed_send_closed(self):
        ts = FakeTerm()
        ts.closed = True
        with mock.patch.object(server, '_managed_lookup', lambda sid: self._info(ts)):
            r = server._managed_send('sid1', 'hi')
        self.assertFalse(r.get('ok'))
        self.assertEqual(r.get('code'), 'not_running')

    def test_interrupt_term_writes_ctrl_c(self):
        ts = FakeTerm()
        with mock.patch.object(server, '_managed_lookup', lambda sid: self._info(ts)):
            r = server.interrupt_session('sid1', pid=4242)
        self.assertTrue(r.get('ok'))
        self.assertEqual(r.get('via'), 'pty-ctrl-c')
        self.assertEqual(b''.join(ts.written), b'\x03')


class TermSseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        cls.srv.daemon_threads = True
        cls.port = cls.srv.server_address[1]
        cls.th = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.th.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def _get(self, path):
        s = socket.create_connection(('127.0.0.1', self.port), timeout=5)
        try:
            s.sendall(('GET %s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n\r\n' % (path, self.port)).encode())
            data = b''
            while True:
                try:
                    d = s.recv(65536)
                except socket.timeout:
                    break
                if not d:
                    break
                data += d
            return data
        finally:
            s.close()

    def test_stream_unknown_sid_404(self):
        raw = self._get('/api/term/stream?sid=nope')
        self.assertIn(b'404', raw.split(b'\r\n', 1)[0])
        self.assertIn(b'term window not found', raw)

    def test_stream_replays_buffer_and_exit_event(self):
        ts = FakeTerm(b'hello-term')
        ts.closed = True
        ts.exit_code = 0
        with mock.patch.dict(server.TERMS, {'sid1': ts}, clear=True):
            raw = self._get('/api/term/stream?sid=sid1')
        head = raw.split(b'\r\n\r\n', 1)[0]
        self.assertIn(b'200', head.split(b'\r\n', 1)[0])
        self.assertIn(b'text/event-stream', head)
        self.assertIn(b'Transfer-Encoding: chunked', head)
        b64 = base64.b64encode(b'hello-term').decode()
        self.assertIn(('data: ' + b64).encode(), raw)
        self.assertIn(b'id: 10', raw)
        self.assertIn(b'event: exit', raw)


if __name__ == '__main__':
    unittest.main()
