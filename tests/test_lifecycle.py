#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Claude Helm 服务生命周期回归测试（离线；不启动服务、不调用真实 Claude CLI）。

运行：python3 -I tests/test_lifecycle.py
"""
import io
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import server  # noqa: E402

TRUE_BIN = '/usr/bin/true' if os.path.isfile('/usr/bin/true') else shutil.which('true')


def _dead_entry(started_ago):
    p = subprocess.Popen([sys.executable, '-c', 'pass'])
    p.wait()
    return {'sid': 'dead-x', 'proc': p, 'pid': p.pid, 'started': time.time() - started_ago,
            'cwd': '/tmp', 'model': '', 'name': '', 'via_router': False, 'skip_perms': True,
            'out_tail': [], 'err_tail': []}


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self._orig_bin = server.CLAUDE_BIN
        server.CLAUDE_BIN = TRUE_BIN or self._orig_bin
        with server.MANAGED_LOCK:
            server.MANAGED.clear()

    def tearDown(self):
        server.CLAUDE_BIN = self._orig_bin
        for sid in list(getattr(server, 'MANAGED', {}).keys()):
            try:
                server._discard_managed(sid)
            except Exception:
                pass
        with server.MANAGED_LOCK:
            server.MANAGED.clear()
        server._SCHED_FIRED_MEMO.clear()

    # ---- 本次 NameError 的直接回归 ----
    def test_spawn_cleans_old_dead_entry(self):
        entry = _dead_entry(120)
        with server.MANAGED_LOCK:
            server.MANAGED['dead-old'] = entry
        r = server._spawn_managed(text='', cwd='/tmp', skip_perms=True, via_router=False)
        self.assertTrue(r.get('ok'), r)
        self.assertNotIn('dead-old', server.MANAGED)
        server.close_session(r['sessionId'])

    def test_spawn_keeps_young_dead_entry(self):
        entry = _dead_entry(10)
        with server.MANAGED_LOCK:
            server.MANAGED['dead-young'] = entry
        r = server._spawn_managed(text='', cwd='/tmp', skip_perms=True, via_router=False)
        self.assertTrue(r.get('ok'), r)
        self.assertIn('dead-young', server.MANAGED)
        server.close_session(r['sessionId'])

    def test_managed_lookup_purges_dead_entry(self):
        with server.MANAGED_LOCK:
            server.MANAGED['dead-sid'] = _dead_entry(5)
        self.assertIsNone(server._managed_lookup('dead-sid'))
        self.assertNotIn('dead-sid', server.MANAGED)

    # ---- spawn 失败回滚 ----
    def test_spawn_rolls_back_when_first_send_fails(self):
        orig = server._managed_send
        server._managed_send = lambda sid, text: {'ok': False, 'error': 'boom'}
        try:
            r = server._spawn_managed(text='hi', cwd='/tmp', skip_perms=True, via_router=False)
        finally:
            server._managed_send = orig
        self.assertFalse(r.get('ok'))
        self.assertTrue(r.get('rolled_back'))
        self.assertEqual(len(server.MANAGED), 0)

    # ---- close_session 真实回收 / 失败不虚报 ----
    def test_close_session_reaps_real_process(self):
        p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
        info = {'sid': 's1', 'proc': p, 'pid': p.pid, 'started': time.time(), 'cwd': '/tmp',
                'model': '', 'name': '', 'via_router': False, 'skip_perms': True,
                'out_tail': [], 'err_tail': []}
        with server.MANAGED_LOCK:
            server.MANAGED['s1'] = info
        r = server.close_session('s1')
        self.assertTrue(r.get('ok'), r)
        self.assertNotIn('s1', server.MANAGED)
        self.assertIsNotNone(p.poll())

    def test_close_session_reports_failure_and_keeps_record(self):
        class StuckProc:
            def __init__(self):
                self.stdin = io.StringIO()
            def poll(self):
                return None
            def terminate(self):
                raise RuntimeError('no signal')
        info = {'sid': 's2', 'proc': StuckProc(), 'pid': 999999, 'started': time.time(), 'cwd': '/tmp',
                'model': '', 'name': '', 'via_router': False, 'skip_perms': True,
                'out_tail': [], 'err_tail': []}
        with server.MANAGED_LOCK:
            server.MANAGED['s2'] = info
        r = server.close_session('s2')
        self.assertFalse(r.get('ok'))
        self.assertEqual(r.get('code'), 'close_failed')
        self.assertIn('s2', server.MANAGED)

    # ---- 输入类型 ----
    def test_send_rejects_non_string_text(self):
        r = server.send_to_session('x', 123)
        self.assertFalse(r.get('ok'))
        r2 = server._spawn_managed(text=123, cwd='/tmp')
        self.assertFalse(r2.get('ok'))

    def test_continuation_rejects_non_string_prompt(self):
        r = server._continuation_apply({'sessionId': 'x', 'prompt': 123, 'mode': 'new_window'})
        self.assertFalse(r.get('ok'))

    # ---- 外部进程身份复核 ----
    def test_verify_external_pid(self):
        from unittest import mock
        tmp = tempfile.mkdtemp(prefix='helm-test-')
        link = None
        try:
            if sys.platform.startswith('win'):
                p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],
                                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            else:
                link = os.path.join(tmp, 'claude_sleeper')
                os.symlink('/bin/sleep', link)
                p = subprocess.Popen([link, '30'])
            try:
                start = server._proc_start_utc(p.pid)
                self.assertTrue(start)
                rec = {'sessionId': 's-ext', 'pid': p.pid, 'procStart': start}
                extra = []
                if sys.platform.startswith('win'):
                    extra = [mock.patch.object(server, '_proc_is_claude', lambda pid: int(pid) == p.pid)]
                    for e in extra:
                        e.start()
                self.assertEqual(server._verify_external_pid(rec, 's-ext', str(p.pid)), '')
                bad = dict(rec, procStart='0')
                self.assertIn('启动时间', server._verify_external_pid(bad, 's-ext', str(p.pid)))
                self.assertIn('会话记录', server._verify_external_pid(rec, 'other', str(p.pid)))
                self.assertIn('PID', server._verify_external_pid(rec, 's-ext', 'abc'))
                self.assertIn('自身', server._verify_external_pid(rec, 's-ext', str(os.getpid())))
                if extra:
                    for e in extra:
                        e.stop()
            finally:
                if sys.platform.startswith('win'):
                    subprocess.run(['taskkill', '/PID', str(p.pid), '/T', '/F'], capture_output=True)
                p.terminate()
                p.wait(timeout=3)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # ---- 调度器：逐任务异常隔离 + 同分钟不重复 ----
    def test_scheduler_isolates_task_error_and_no_duplicate(self):
        now = server.datetime.now()
        store = [
            {'id': 'A', 'cron': '* * * * *', 'createdAt': 1234567890, 'enabled': True,
             'windowSessionId': 'SA', 'windowPid': 1, 'description': 'a'},
            {'id': 'B', 'cron': '* * * * *', 'createdAt': 1234567890, 'enabled': True,
             'windowSessionId': 'BOOM', 'windowPid': 2, 'description': 'b'},
            {'id': 'C', 'cron': '* * * * *', 'createdAt': 1234567890, 'enabled': True,
             'windowSessionId': 'SC', 'windowPid': 3, 'description': 'c'},
        ]
        orig_load, orig_save, orig_send = server._custom_tasks_load, server._custom_tasks_save, server.send_to_session
        calls = []

        def load():
            return [dict(x) for x in store]

        def save(tasks):
            store[:] = [dict(x) for x in tasks]

        def send(sid, text, pid=None, **kw):
            calls.append(sid)
            if sid == 'BOOM':
                raise RuntimeError('simulated send failure')
            return {'ok': True, 'via': 'stdin'}

        server._custom_tasks_load, server._custom_tasks_save, server.send_to_session = load, save, send
        server._SCHED_FIRED_MEMO.clear()
        try:
            server._custom_scheduler_tick(now)
            first = list(calls)
            server._custom_scheduler_tick(now)  # 同一分钟第二轮
            second = list(calls)
        finally:
            server._custom_tasks_load, server._custom_tasks_save, server.send_to_session = orig_load, orig_save, orig_send
        self.assertEqual(first, ['SA', 'BOOM', 'SC'])
        self.assertEqual(second, first, '同一分钟不应重复投递/重复异常')

    def test_scheduler_skips_disabled_and_deleted(self):
        now = server.datetime.now()
        store = [
            {'id': 'D', 'cron': '* * * * *', 'createdAt': 1234567890, 'enabled': False,
             'windowSessionId': 'SD', 'windowPid': 1, 'description': 'd'},
        ]
        orig_load, orig_save, orig_send = server._custom_tasks_load, server._custom_tasks_save, server.send_to_session
        calls = []
        server._custom_tasks_load = lambda: [dict(x) for x in store]
        server._custom_tasks_save = lambda tasks: None
        server.send_to_session = lambda sid, text, pid=None, **kw: calls.append(sid) or {'ok': True}
        try:
            server._custom_scheduler_tick(now)
        finally:
            server._custom_tasks_load, server._custom_tasks_save, server.send_to_session = orig_load, orig_save, orig_send
        self.assertEqual(calls, [])

    # ---- replace 保护（P0）----
    def test_managed_replace_keeps_old_when_new_spawn_fails(self):
        win = {'sessionId': 'S1', 'pid': 111, 'cwd': '/tmp', 'label': 'w1'}
        orig = (server.list_windows, server._managed_lookup, server._spawn_preflight,
                server._spawn_managed, server.close_session)
        server.list_windows = lambda: {'windows': [win]}
        server._managed_lookup = lambda sid: {'pid': 111, 'cwd': '/tmp', 'model': '', 'name': '', 'skip_perms': True}
        server._spawn_preflight = lambda cwd, via: ''
        server._spawn_managed = lambda **kw: {'ok': False, 'error': 'boom'}
        def _no_close(*a, **kw):
            raise AssertionError('旧窗口不应在新窗口启动失败时被关闭')
        server.close_session = _no_close
        try:
            r = server._continuation_apply({'sessionId': 'S1', 'pid': 111, 'mode': 'replace', 'prompt': 'hi'})
        finally:
            (server.list_windows, server._managed_lookup, server._spawn_preflight,
             server._spawn_managed, server.close_session) = orig
        self.assertFalse(r.get('ok'))
        self.assertEqual(r.get('error'), 'boom')

    def test_external_replace_refuses_without_identity(self):
        win = {'sessionId': 'S2', 'pid': 222, 'cwd': '/tmp', 'label': 'w2'}
        rec = {'sessionId': 'S2', 'pid': 222, 'procStart': ''}
        orig = (server.list_windows, server._managed_lookup, server._live_records_for_sid, server._spawn_managed)
        server.list_windows = lambda: {'windows': [win]}
        server._managed_lookup = lambda sid: None
        server._live_records_for_sid = lambda sid: [rec]
        def _no_spawn(**kw):
            raise AssertionError('身份复核失败时不应启动新窗')
        server._spawn_managed = _no_spawn
        try:
            r = server._continuation_apply({'sessionId': 'S2', 'pid': 222, 'mode': 'replace', 'prompt': 'hi'})
        finally:
            (server.list_windows, server._managed_lookup, server._live_records_for_sid, server._spawn_managed) = orig
        self.assertFalse(r.get('ok'))
        self.assertEqual(r.get('code'), 'identity_mismatch')

    def test_external_replace_requires_pid(self):
        win = {'sessionId': 'S3', 'pid': 333, 'cwd': '/tmp', 'label': 'w3'}
        rec = {'sessionId': 'S3', 'pid': 333, 'procStart': 'x'}
        orig = (server.list_windows, server._managed_lookup, server._live_records_for_sid)
        server.list_windows = lambda: {'windows': [win]}
        server._managed_lookup = lambda sid: None
        server._live_records_for_sid = lambda sid: [rec]
        try:
            r = server._continuation_apply({'sessionId': 'S3', 'mode': 'replace', 'prompt': 'hi'})
        finally:
            (server.list_windows, server._managed_lookup, server._live_records_for_sid) = orig
        self.assertFalse(r.get('ok'))
        self.assertEqual(r.get('code'), 'pid_required')


if __name__ == '__main__':
    unittest.main(verbosity=2)
