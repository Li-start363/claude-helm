#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""会话停止（interrupt）/ 关闭外部窗口 / Claude Code CLI 版本检测与更新的离线回归。

运行：python3 -I tests/test_session_controls_and_cli_version.py
"""
import io
import json
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import server  # noqa: E402


class InterruptSessionTests(unittest.TestCase):
    def test_managed_writes_interrupt_control_request(self):
        stdin = io.StringIO()
        info = {'pid': 123, 'proc': mock.Mock(stdin=stdin)}
        with mock.patch.object(server, '_managed_lookup', lambda sid: info if sid == 's1' else None):
            r = server.interrupt_session('s1', pid=123)
        self.assertTrue(r.get('ok'))
        self.assertEqual(r.get('via'), 'control_request')
        lines = stdin.getvalue().strip().splitlines()
        self.assertEqual(len(lines), 1)
        msg = json.loads(lines[0])
        self.assertEqual(msg.get('type'), 'control_request')
        self.assertEqual((msg.get('request') or {}).get('subtype'), 'interrupt')

    def test_managed_pid_mismatch_rejected(self):
        stdin = io.StringIO()
        info = {'pid': 123, 'proc': mock.Mock(stdin=stdin)}
        with mock.patch.object(server, '_managed_lookup', lambda sid: info):
            r = server.interrupt_session('s1', pid=999)
        self.assertFalse(r.get('ok'))
        self.assertEqual(r.get('code'), 'target_mismatch')
        self.assertEqual(stdin.getvalue(), '')

    def test_external_interrupts_after_identity_check(self):
        rec = {'sessionId': 's2', 'pid': 4321, 'procStart': 'x'}
        killed = []
        if sys.platform.startswith('win'):
            import win_bridge
            esc_calls = []
            with mock.patch.object(server, '_managed_lookup', lambda sid: None), \
                 mock.patch.object(server, '_live_records_for_sid', lambda sid: [rec]), \
                 mock.patch.object(server, '_verify_external_pid', lambda rec, sid, pid_s, expected_start=None: ''), \
                 mock.patch.object(win_bridge, 'try_console_esc', lambda pid: (esc_calls.append(pid) or (True, ''))), \
                 mock.patch.object(server.os, 'kill', lambda pid, sig: killed.append((pid, sig))):
                r = server.interrupt_session('s2', pid=4321)
            self.assertTrue(r.get('ok'))
            self.assertEqual(r.get('via'), 'console-esc')
            self.assertEqual(esc_calls, [4321])
            self.assertEqual(killed, [], 'Windows 外部中断绝不可调用 os.kill 强杀进程')
        else:
            with mock.patch.object(server, '_managed_lookup', lambda sid: None), \
                 mock.patch.object(server, '_live_records_for_sid', lambda sid: [rec]), \
                 mock.patch.object(server, '_verify_external_pid', lambda rec, sid, pid_s, expected_start=None: ''), \
                 mock.patch.object(server.os, 'kill', lambda pid, sig: killed.append((pid, sig))):
                r = server.interrupt_session('s2', pid=4321)
            self.assertTrue(r.get('ok'))
            self.assertEqual(r.get('via'), 'signal')
            self.assertEqual(killed, [(4321, signal.SIGINT)])

    def test_external_interrupt_console_unsupported_never_kills(self):
        if not sys.platform.startswith('win'):
            self.skipTest('Windows 专属：验证控制台中断不支持时不误杀外部进程')
        import win_bridge
        rec = {'sessionId': 's2', 'pid': 4321, 'procStart': 'x'}
        killed = []
        with mock.patch.object(server, '_managed_lookup', lambda sid: None), \
             mock.patch.object(server, '_live_records_for_sid', lambda sid: [rec]), \
             mock.patch.object(server, '_verify_external_pid', lambda *a, **k: ''), \
             mock.patch.object(win_bridge, 'try_console_esc', lambda pid: (False, 'ConPTY 拒绝附加')), \
             mock.patch.object(server.os, 'kill', lambda pid, sig: killed.append((pid, sig))), \
             mock.patch.object(win_bridge, 'terminate_tree', lambda pid: killed.append(('term', pid))):
            r = server.interrupt_session('s2', pid=4321)
        self.assertFalse(r.get('ok'))
        self.assertEqual(r.get('code'), 'interrupt_console_unsupported')
        self.assertIn('未结束目标进程', r.get('error') or '')
        self.assertEqual(killed, [])

    def test_external_identity_mismatch_no_signal(self):
        rec = {'sessionId': 's2', 'pid': 4321}
        killed = []
        with mock.patch.object(server, '_managed_lookup', lambda sid: None), \
             mock.patch.object(server, '_live_records_for_sid', lambda sid: [rec]), \
             mock.patch.object(server, '_verify_external_pid', lambda *a, **k: 'procStart 不符'), \
             mock.patch.object(server.os, 'kill', lambda pid, sig: killed.append((pid, sig))):
            r = server.interrupt_session('s2', pid=4321)
        self.assertFalse(r.get('ok'))
        self.assertEqual(r.get('code'), 'identity_mismatch')
        self.assertEqual(killed, [])

    def test_not_running(self):
        with mock.patch.object(server, '_managed_lookup', lambda sid: None), \
             mock.patch.object(server, '_live_records_for_sid', lambda sid: []):
            r = server.interrupt_session('s3')
        self.assertFalse(r.get('ok'))
        self.assertEqual(r.get('code'), 'not_running')


class CloseExternalTests(unittest.TestCase):
    def test_close_external_success(self):
        rec = {'sessionId': 's2', 'pid': 4321}
        killed, terms = [], []
        term_patch = None
        if sys.platform.startswith('win'):
            import win_bridge
            term_patch = mock.patch.object(win_bridge, 'terminate_tree', lambda pid: terms.append(pid) or True)
        else:
            term_patch = mock.patch.object(server.os, 'kill', lambda pid, sig: killed.append((pid, sig)))
        with term_patch, \
             mock.patch.object(server, '_managed_lookup', lambda sid: None), \
             mock.patch.object(server, '_live_records_for_sid', lambda sid: [rec]), \
             mock.patch.object(server, '_verify_external_pid', lambda *a, **k: ''), \
             mock.patch.object(server, '_pid_alive', lambda pid: False):
            r = server.close_session('s2', pid=4321)
        self.assertTrue(r.get('ok'))
        self.assertTrue(r.get('external'))
        if sys.platform.startswith('win'):
            self.assertEqual(terms, [4321])
        else:
            self.assertEqual(killed, [(4321, signal.SIGTERM)])

    def test_close_external_rejects_bad_identity(self):
        rec = {'sessionId': 's2', 'pid': 4321}
        killed = []
        with mock.patch.object(server, '_managed_lookup', lambda sid: None), \
             mock.patch.object(server, '_live_records_for_sid', lambda sid: [rec]), \
             mock.patch.object(server, '_verify_external_pid', lambda *a, **k: '不是 claude 进程'), \
             mock.patch.object(server.os, 'kill', lambda pid, sig: killed.append((pid, sig))):
            r = server.close_session('s2', pid=4321)
        self.assertFalse(r.get('ok'))
        self.assertEqual(r.get('code'), 'identity_mismatch')
        self.assertEqual(killed, [])

    def test_close_external_requires_pid(self):
        rec = {'sessionId': 's2', 'pid': 4321}
        with mock.patch.object(server, '_managed_lookup', lambda sid: None), \
             mock.patch.object(server, '_live_records_for_sid', lambda sid: [rec]):
            r = server.close_session('s2')
        self.assertFalse(r.get('ok'))
        self.assertEqual(r.get('code'), 'pid_required')

    def test_close_external_still_alive_reports_failure(self):
        rec = {'sessionId': 's2', 'pid': 4321}
        term_patch = None
        if sys.platform.startswith('win'):
            import win_bridge
            term_patch = mock.patch.object(win_bridge, 'terminate_tree', lambda pid: True)
        else:
            term_patch = mock.patch.object(server.os, 'kill', lambda pid, sig: None)
        with term_patch, \
             mock.patch.object(server, '_managed_lookup', lambda sid: None), \
             mock.patch.object(server, '_live_records_for_sid', lambda sid: [rec]), \
             mock.patch.object(server, '_verify_external_pid', lambda *a, **k: ''), \
             mock.patch.object(server, '_pid_alive', lambda pid: True):
            r = server.close_session('s2', pid=4321)
        self.assertFalse(r.get('ok'))
        self.assertEqual(r.get('code'), 'close_failed')


class CliVersionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.bin = Path(self._tmp.name) / 'claude'
        self.bin.write_text('#!/bin/sh\n', encoding='utf-8')
        self._cache = dict(server._CLI_VER_CACHE)

    def tearDown(self):
        server._CLI_VER_CACHE.update(self._cache)
        self._tmp.cleanup()

    def _state(self, inst, latest, err=''):
        with mock.patch.object(server, '_find_claude_bin', lambda: str(self.bin)), \
             mock.patch.object(server, '_cli_installed_version', lambda force=False: inst), \
             mock.patch.object(server, '_cli_latest_version', lambda force=False: (latest, err)):
            return server._cli_version_state()

    def test_update_available(self):
        s = self._state('2.1.337 (Claude Code)', '2.1.353')
        self.assertTrue(s['ok'] and s['found'] and s['has_update'])
        self.assertEqual(s['installed_version'], '2.1.337')
        self.assertEqual(s['latest_version'], '2.1.353')

    def test_up_to_date(self):
        s = self._state('2.1.353 (Claude Code)', '2.1.353')
        self.assertFalse(s['has_update'])

    def test_compare_numeric_not_lexical(self):
        s = self._state('2.1.100', '2.1.99')
        self.assertFalse(s['has_update'])

    def test_network_error_preserved(self):
        s = self._state('2.1.337 (Claude Code)', '', '联网检查失败：timeout')
        self.assertTrue(s['found'])
        self.assertFalse(s['has_update'])
        self.assertIn('联网检查失败', s['error'])

    def test_missing_cli(self):
        with mock.patch.object(server, '_find_claude_bin', lambda: ''):
            s = server._cli_version_state()
        self.assertFalse(s['ok'])
        self.assertFalse(s['found'])
        self.assertIn('未检测到', s['error'])

    def test_cli_update_success(self):
        calls = []
        def fake_run(cmd, **kw):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout='Claude Code updated to 2.1.353', stderr='')
        seq = iter(['2.1.337 (Claude Code)', '2.1.353 (Claude Code)'])
        with mock.patch.object(server, '_find_claude_bin', lambda: str(self.bin)), \
             mock.patch.object(server, '_cli_installed_version', lambda force=False: next(seq)), \
             mock.patch.object(server, '_cli_version_state', lambda force=False: {'ok': True, 'has_update': False}), \
             mock.patch.object(server.subprocess, 'run', fake_run):
            r = server._cli_update()
        self.assertTrue(r.get('ok'))
        self.assertEqual(r.get('before'), '2.1.337 (Claude Code)')
        self.assertEqual(r.get('after'), '2.1.353 (Claude Code)')
        self.assertEqual(calls[0][-1], 'update')

    def test_cli_update_failure_reports_output(self):
        def fake_run(cmd, **kw):
            return subprocess.CompletedProcess(cmd, 1, stdout='', stderr='npm ERR! permission denied')
        seq = iter(['2.1.337 (Claude Code)', '2.1.337 (Claude Code)'])
        with mock.patch.object(server, '_find_claude_bin', lambda: str(self.bin)), \
             mock.patch.object(server, '_cli_installed_version', lambda force=False: next(seq)), \
             mock.patch.object(server.subprocess, 'run', fake_run):
            r = server._cli_update()
        self.assertFalse(r.get('ok'))
        self.assertIn('permission denied', r.get('error'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
