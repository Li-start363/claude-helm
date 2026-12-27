#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""定时任务「自动新开窗口 + 跑完自动关闭」回归测试（离线；不启动 Claude CLI / 不真的建窗口）。

运行：python3 -I tests/test_task_auto_window.py
"""
import datetime
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import server  # noqa: E402


class TaskAutoWindowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='helm-task-aw-'))
        self.patches = [
            mock.patch.object(server, 'TASK_AUTO_WINDOWS', self.tmp / 'task_auto_windows.json'),
            mock.patch.object(server, 'CUSTOM_TASKS', self.tmp / 'custom_tasks.json'),
        ]
        for p in self.patches:
            p.start()
        server._SCHED_FIRED_MEMO.clear()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    # ---------- create / update ----------
    def test_create_auto_new_requires_no_window(self):
        with mock.patch.object(server, 'list_windows', side_effect=AssertionError('should not call list_windows')):
            r = server._custom_task_create({'kind': 'daily', 'time': '08:37', 'title': 'T', 'description': 'D',
                                            'autoNewWindow': True, 'autoClose': False})
        self.assertTrue(r.get('ok'), r)
        t = server._custom_tasks_load()[0]
        self.assertTrue(t.get('autoNewWindow'))
        self.assertFalse(t.get('autoClose'))
        self.assertEqual(t.get('windowSessionId'), '')

    def test_create_normal_still_requires_window(self):
        r = server._custom_task_create({'kind': 'daily', 'time': '08:37', 'description': 'D'})
        self.assertFalse(r.get('ok'))
        self.assertIn('执行窗口', r.get('error', ''))

    def test_create_auto_new_default_auto_close_true(self):
        r = server._custom_task_create({'kind': 'weekly', 'time': '18:07', 'weekday': 5, 'description': 'D',
                                        'autoNewWindow': True})
        self.assertTrue(r.get('ok'), r)
        t = server._custom_tasks_load()[0]
        self.assertTrue(t.get('autoClose'))

    def test_update_toggle(self):
        r = server._custom_task_create({'kind': 'daily', 'time': '08:37', 'description': 'D', 'autoNewWindow': True})
        tid = r.get('id')
        u = server._custom_task_update({'id': tid, 'autoNewWindow': False})
        self.assertTrue(u.get('ok'))
        t = server._custom_tasks_load()[0]
        self.assertFalse(t.get('autoNewWindow'))
        self.assertFalse(t.get('autoClose'))
        server._custom_task_update({'id': tid, 'autoNewWindow': True, 'autoClose': True})
        t = server._custom_tasks_load()[0]
        self.assertTrue(t.get('autoNewWindow'))
        self.assertTrue(t.get('autoClose'))

    # ---------- scheduler tick ----------
    def test_tick_auto_new_uses_spawn_helper_not_send(self):
        r = server._custom_task_create({'kind': 'daily', 'time': '08:37', 'description': 'D', 'autoNewWindow': True})
        now = datetime.datetime(2026, 12, 27, 8, 37, 0)
        with mock.patch.object(server, '_task_auto_new_window',
                               return_value={'ok': True, 'via': 'auto_new_window', 'sessionId': 'S1', 'pid': 1}) as m_sp, \
             mock.patch.object(server, 'send_to_session', side_effect=AssertionError('should not send')) as m_send, \
             mock.patch.object(server, '_note_task_sent', side_effect=AssertionError('should not note')):
            server._custom_scheduler_tick(now)
        self.assertEqual(m_sp.call_count, 1)
        t = server._custom_tasks_load()[0]
        self.assertEqual(t.get('lastResult'), 'ok')

    def test_tick_normal_still_sends_to_window(self):
        server._custom_tasks_save([{'id': 'c1', 'title': 'N', 'kind': 'daily', 'cron': '37 8 * * *',
                                    'description': 'D', 'windowSessionId': 'W1', 'windowPid': 11,
                                    'enabled': True, 'autoNewWindow': False}])
        now = datetime.datetime(2026, 12, 27, 8, 37, 0)
        with mock.patch.object(server, 'send_to_session', return_value={'ok': True, 'via': 'stdin'}) as m_send, \
             mock.patch.object(server, '_note_task_sent') as m_note, \
             mock.patch.object(server, '_task_auto_new_window', side_effect=AssertionError('nope')):
            server._custom_scheduler_tick(now)
        self.assertEqual(m_send.call_count, 1)
        self.assertEqual(m_send.call_args[0][0], 'W1')
        self.assertEqual(m_note.call_count, 1)

    def test_tick_auto_new_spawn_failure_records_error(self):
        server._custom_tasks_save([{'id': 'c2', 'title': 'T', 'kind': 'daily', 'cron': '37 8 * * *',
                                    'description': 'D', 'enabled': True, 'autoNewWindow': True}])
        now = datetime.datetime(2026, 12, 27, 8, 37, 0)
        with mock.patch.object(server, '_task_auto_new_window', return_value={'ok': False, 'error': 'spawn boom'}):
            server._custom_scheduler_tick(now)
        t = server._custom_tasks_load()[0]
        self.assertEqual(t.get('lastResult'), 'error')
        self.assertIn('spawn boom', str(t.get('lastError')))

    # ---------- _task_auto_new_window ----------
    def test_spawn_registers_window_and_skips_auto_continue(self):
        with mock.patch.object(server, '_spawn_managed',
                               return_value={'ok': True, 'sessionId': 'S9', 'pid': 99}) as m_sp, \
             mock.patch.object(server, '_auto_register_new_window') as m_reg:
            res = server._task_auto_new_window({'id': 'c3', 'title': '每日情报', 'autoClose': True}, 'PROMPT TEXT')
        self.assertTrue(res.get('ok'))
        self.assertEqual(res.get('via'), 'auto_new_window')
        self.assertEqual(m_sp.call_args[1].get('text'), 'PROMPT TEXT')
        reg = json.loads((self.tmp / 'task_auto_windows.json').read_text(encoding='utf-8'))['windows']
        self.assertEqual(len(reg), 1)
        self.assertEqual(reg[0]['sessionId'], 'S9')
        self.assertTrue(reg[0]['autoClose'])
        self.assertEqual(m_reg.call_count, 0)   # 不登记自动接续（任务窗口不参与上下文接续）

    def test_spawn_failure_not_registered(self):
        with mock.patch.object(server, '_spawn_managed', return_value={'ok': False, 'error': 'bad'}):
            res = server._task_auto_new_window({'id': 'c4', 'title': 'T'}, 'P')
        self.assertFalse(res.get('ok'))
        self.assertFalse((self.tmp / 'task_auto_windows.json').exists())

    # ---------- watcher ----------
    def _write_reg(self, recs):
        (self.tmp / 'task_auto_windows.json').write_text(json.dumps({'windows': recs}, ensure_ascii=False), encoding='utf-8')

    @staticmethod
    def _wins(sid, state, pid=1):
        return {'windows': [{'sessionId': sid, 'pid': pid, 'state': state, 'managed': True, 'kind': 'interactive'}]}

    def test_watch_closes_after_idle(self):
        now = 2000.0
        self._write_reg([{'taskId': 'c', 'sessionId': 'S1', 'pid': 7, 'spawnedAt': now - 100,
                          'autoClose': True, 'seenRunning': False, 'idleSince': 0}])
        with mock.patch.object(server, 'close_session') as m_close:
            with mock.patch.object(server, 'list_windows', return_value=self._wins('S1', 'running')):
                server._task_window_watch_tick(now)
            reg = server._task_windows_load()
            self.assertTrue(reg[0].get('seenRunning'))
            with mock.patch.object(server, 'list_windows', return_value=self._wins('S1', 'waiting')):
                server._task_window_watch_tick(now + 1)     # 记 idleSince
                self.assertEqual(m_close.call_count, 0)
                server._task_window_watch_tick(now + 31)    # 空闲满 30s → 关闭
            self.assertEqual(m_close.call_count, 1)
            self.assertEqual(m_close.call_args[0][0], 'S1')
            self.assertEqual(server._task_windows_load(), [])

    def test_watch_auto_close_false_keeps_open(self):
        now = 2000.0
        self._write_reg([{'taskId': 'c', 'sessionId': 'S2', 'pid': 8, 'spawnedAt': now - 200,
                          'autoClose': False, 'seenRunning': True, 'idleSince': 0}])
        with mock.patch.object(server, 'close_session') as m_close, \
             mock.patch.object(server, 'list_windows', return_value=self._wins('S2', 'waiting', 8)):
            server._task_window_watch_tick(now)
            server._task_window_watch_tick(now + 31)
        self.assertEqual(m_close.call_count, 0)
        self.assertEqual(server._task_windows_load(), [])

    def test_watch_user_closed_window_drops_record(self):
        now = 2000.0
        self._write_reg([{'taskId': 'c', 'sessionId': 'S3', 'pid': 9, 'spawnedAt': now - 100,
                          'autoClose': True, 'seenRunning': True, 'idleSince': 0}])
        with mock.patch.object(server, 'close_session') as m_close, \
             mock.patch.object(server, 'list_windows', return_value={'windows': []}):
            server._task_window_watch_tick(now)
        self.assertEqual(m_close.call_count, 0)
        self.assertEqual(server._task_windows_load(), [])

    def test_watch_needs_user_not_closed(self):
        now = 2000.0
        self._write_reg([{'taskId': 'c', 'sessionId': 'S4', 'pid': 10, 'spawnedAt': now - 100,
                          'autoClose': True, 'seenRunning': True, 'idleSince': 0}])
        with mock.patch.object(server, 'close_session') as m_close, \
             mock.patch.object(server, 'list_windows', return_value=self._wins('S4', 'needs_user', 10)):
            server._task_window_watch_tick(now)
        self.assertEqual(m_close.call_count, 0)
        self.assertEqual(server._task_windows_load(), [])

    def test_auto_continue_ignores_unenrolled_task_window(self):
        """自动接续/阈值提醒只遍历 cfg['windows'] 已登记集合 → 未登记的任务窗口不受影响。"""
        cfg = {'enabled': True, 'windows': {}, 'threshold': 80}
        wins = [{'sessionId': 'S5', 'pid': 12, 'state': 'running', 'kind': 'interactive', 'managed': True,
                 'raw_status': 'busy', 'context_pct': 99}]
        self.assertEqual(server._auto_remind_candidates(cfg, wins, time.time()), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)