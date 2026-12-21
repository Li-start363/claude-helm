#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""原生终端输出/输入契约回归（2026-12-21 维护窗口）：
- TermSession.write 短写循环 / EINTR 重试 / 关闭拒绝 / 写入串行
- mark_closed 关闭 fd 并置关闭态
- SSE 环形缓冲起点缺口时发 event: gap
运行：python3 -I tests/test_term_write_contract.py
"""
import base64
import errno
import json
import socket
import sys
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import server  # noqa: E402


class _Proc:
    pid = 4242

    def wait(self, timeout=None):
        return 0

    def poll(self):
        return 0


class TermWriteContractTests(unittest.TestCase):
    def test_short_write_loop_writes_all_bytes_in_order(self):
        ts = server.TermSession('s', _Proc(), 99)
        chunks = []

        def fake_write(fd, data):
            raw = bytes(data)
            n = min(3, len(raw))
            chunks.append(raw[:n])
            return n

        with mock.patch.object(server.os, 'write', side_effect=fake_write):
            ok = ts.write(b'abcdefgh')
        self.assertTrue(ok)
        self.assertEqual(b''.join(chunks), b'abcdefgh')

    def test_eintr_is_retried(self):
        ts = server.TermSession('s', _Proc(), 99)
        seq = [InterruptedError(errno.EINTR, 'intr'), 4, 3]

        def fake_write(fd, data):
            v = seq.pop(0)
            if isinstance(v, Exception):
                raise v
            return v

        with mock.patch.object(server.os, 'write', side_effect=fake_write):
            self.assertTrue(ts.write(b'hello!!'))
        self.assertEqual(seq, [])

    def test_oserror_returns_false(self):
        ts = server.TermSession('s', _Proc(), 99)
        with mock.patch.object(server.os, 'write', side_effect=OSError('EIO')):
            self.assertFalse(ts.write(b'x'))

    def test_zero_length_write_fails_not_spins(self):
        ts = server.TermSession('s', _Proc(), 99)
        with mock.patch.object(server.os, 'write', return_value=0):
            self.assertFalse(ts.write(b'x'))

    def test_closed_rejects_without_os_write(self):
        ts = server.TermSession('s', _Proc(), 99)
        ts.closed = True
        with mock.patch.object(server.os, 'write') as w:
            self.assertFalse(ts.write(b'x'))
        w.assert_not_called()

    def test_write_is_serialized(self):
        ts = server.TermSession('s', _Proc(), 99)
        active = {'n': 0, 'max': 0}
        chunks = []
        lock = threading.Lock()

        def fake_write(fd, data):
            with lock:
                active['n'] += 1
                active['max'] = max(active['max'], active['n'])
            raw = bytes(data)
            n = min(2, len(raw))
            time.sleep(0.004)
            chunks.append(raw[:n])
            with lock:
                active['n'] -= 1
            return n

        def worker(i):
            ts.write(('m%03d' % i).encode())

        with mock.patch.object(server.os, 'write', side_effect=fake_write):
            ths = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
            for t in ths:
                t.start()
            for t in ths:
                t.join()
        self.assertEqual(active['max'], 1)   # 同一时刻只有一个写者在 os.write 里
        self.assertEqual(len(b''.join(chunks)), 6 * 4)

    def test_mark_closed_sets_state_and_closes_fd_once(self):
        ts = server.TermSession('s', _Proc(), 77)
        with mock.patch.object(server.os, 'close') as cl:
            ts.mark_closed(3)
            ts.mark_closed(4)
        self.assertTrue(ts.closed)
        self.assertEqual(ts.exit_code, 3)
        self.assertEqual(ts.master_fd, -1)
        self.assertEqual(cl.call_count, 1)
        self.assertEqual(cl.call_args[0][0], 77)


class TermSseGapTests(unittest.TestCase):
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

    def test_gap_event_emitted_when_ring_buffer_started_later(self):
        from tests.test_term_window import FakeTerm
        ts = FakeTerm(b'world')
        ts.base = 5
        ts.end = 10
        ts.closed = True
        ts.exit_code = 0
        with mock.patch.dict(server.TERMS, {'sid1': ts}, clear=True):
            raw = self._get('/api/term/stream?sid=sid1&since=0')
        self.assertIn(b'event: gap', raw)
        # gap data JSON
        seg = raw.split(b'event: gap\ndata: ', 1)[1].split(b'\n', 1)[0]
        info = json.loads(seg.decode('utf-8'))
        self.assertEqual(info['dropped'], 5)
        self.assertEqual(info['from'], 0)
        self.assertEqual(info['to'], 5)
        self.assertIn(b'data: ' + base64.b64encode(b'world'), raw)
        self.assertIn(b'id: 10', raw)


if __name__ == '__main__':
    unittest.main()
