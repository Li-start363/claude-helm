#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""定时任务窗口归属守卫回归测试（离线；不启动 Claude CLI）。

覆盖：别窗（仍活动）的定时任务在本窗被 exit 2 阻断 / 同窗任务放行 /
创建窗已退出（全局任务或接续窗）放行 / 普通输入放行 / 空白归一化匹配 /
阻断留日志；以及 Helm 的 --settings 注入结构（_window_settings_dict）。

运行：python3 -I tests/test_sched_guard.py
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import server  # noqa: E402

GUARD = REPO / 'static' / 'helm_sched_guard.py'
TASK_TEXT = ('夜班接力 · 投稿线独立探索（窗口B → 2026-12-26 11:00 CST）。先读 任务状态 与 日志，'
             '按 next_action 执行一步；GPT 全程在线。')


def _dead_pid():
    p = subprocess.Popen([sys.executable, '-c', 'pass'])
    p.wait()
    return p.pid


class SchedGuardScriptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='helm-sched-guard-'))
        self.sessions = self.tmp / 'sessions'
        self.sessions.mkdir()
        self.tasks = self.tmp / 'scheduled_tasks.json'
        self.log = self.tmp / 'sched_guard.log'
        self.alive = os.getpid()
        self.dead = _dead_pid()

    def _write_sessions(self, items):
        for pid, sid in items:
            (self.sessions / f'{pid}.json').write_text(
                json.dumps({'pid': pid, 'sessionId': sid}), encoding='utf-8')

    def _write_tasks(self, tasks):
        self.tasks.write_text(json.dumps({'tasks': tasks}, ensure_ascii=False), encoding='utf-8')

    def _run(self, prompt, sid='this-session'):
        payload = json.dumps({'session_id': sid, 'prompt': prompt, 'hook_event_name': 'UserPromptSubmit'})
        env = dict(os.environ)
        env.update({'HELM_SCHED_GUARD_TASKS': str(self.tasks),
                    'HELM_SCHED_GUARD_SESSIONS': str(self.sessions),
                    'HELM_SCHED_GUARD_LOG': str(self.log)})
        p = subprocess.run([sys.executable, '-I', str(GUARD)], input=payload,
                           capture_output=True, text=True, env=env, timeout=15)
        return p.returncode, (p.stdout or '') + (p.stderr or '')

    def test_foreign_live_session_is_blocked_with_message_and_log(self):
        self._write_sessions([(self.alive, 'owner-live-session')])
        self._write_tasks([{'id': 't-live', 'prompt': TASK_TEXT,
                            'createdBySessionId': 'owner-live-session', 'createdByPid': self.alive}])
        rc, out = self._run(TASK_TEXT)
        self.assertEqual(rc, 2)
        self.assertIn('窗口归属守卫', out)
        self.assertIn('owner-live-session', out)
        self.assertIn('不执行', out)
        log = self.log.read_text(encoding='utf-8')
        self.assertIn('BLOCK tid=t-live', log)
        self.assertIn('owner=owner-live-session', log)

    def test_same_window_task_is_allowed(self):
        self._write_sessions([(self.alive, 'this-session')])
        self._write_tasks([{'id': 't-same', 'prompt': TASK_TEXT,
                            'createdBySessionId': 'this-session', 'createdByPid': self.alive}])
        rc, out = self._run(TASK_TEXT)
        self.assertEqual(rc, 0, out)
        self.assertFalse(self.log.exists())

    def test_dead_owner_is_allowed(self):
        """创建窗已退出（每日/周评等全局任务，或自动接续替换后的继任窗）→ 放行。"""
        self._write_sessions([(self.dead, 'owner-dead-session')])
        self._write_tasks([{'id': 't-dead', 'prompt': TASK_TEXT,
                            'createdBySessionId': 'owner-dead-session', 'createdByPid': self.dead}])
        rc, out = self._run(TASK_TEXT)
        self.assertEqual(rc, 0, out)

    def test_legacy_no_session_record_and_dead_pid_is_allowed(self):
        self._write_tasks([{'id': 't-legacy', 'prompt': '执行每日情报任务：... 旧任务 ...',
                            'createdBySessionId': 'old-dead-session', 'createdByPid': self.dead}])
        rc, out = self._run('执行每日情报任务：... 旧任务 ...')
        self.assertEqual(rc, 0, out)

    def test_plain_prompt_is_allowed_even_with_other_live_task(self):
        self._write_sessions([(self.alive, 'owner-live-session')])
        self._write_tasks([{'id': 't-live', 'prompt': TASK_TEXT,
                            'createdBySessionId': 'owner-live-session', 'createdByPid': self.alive}])
        rc, out = self._run('帮我看一下论文里的数字。')
        self.assertEqual(rc, 0, out)

    def test_whitespace_variant_still_matches(self):
        self._write_sessions([(self.alive, 'owner-live-session')])
        self._write_tasks([{'id': 't-live', 'prompt': TASK_TEXT,
                            'createdBySessionId': 'owner-live-session', 'createdByPid': self.alive}])
        prompt = '  ' + TASK_TEXT.replace(' ', '  ') + '\n\n'
        rc, out = self._run(prompt)
        self.assertEqual(rc, 2)
        self.assertIn('窗口归属守卫', out)

    def test_two_tasks_one_matches_live_owner(self):
        """同名 prompt 多条任务：只要其中一条撞上『别窗仍活动』就阻断。"""
        self._write_sessions([(self.alive, 'owner-live-session')])
        self._write_tasks([
            {'id': 't-old', 'prompt': TASK_TEXT, 'createdBySessionId': 'dead-x', 'createdByPid': self.dead},
            {'id': 't-new', 'prompt': TASK_TEXT, 'createdBySessionId': 'owner-live-session',
             'createdByPid': self.alive},
        ])
        rc, out = self._run(TASK_TEXT)
        self.assertEqual(rc, 2)
        self.assertIn('t-new', out)

    def test_bad_payload_or_missing_files_exit_zero(self):
        env = dict(os.environ)
        env.update({'HELM_SCHED_GUARD_TASKS': str(self.tmp / 'nope.json'),
                    'HELM_SCHED_GUARD_SESSIONS': str(self.sessions),
                    'HELM_SCHED_GUARD_LOG': str(self.log)})
        p = subprocess.run([sys.executable, '-I', str(GUARD)], input='not-json',
                           capture_output=True, text=True, env=env, timeout=15)
        self.assertEqual(p.returncode, 0)


class HelmSettingsInjectionTests(unittest.TestCase):
    def test_window_settings_includes_guard_hook_and_env(self):
        cfg = server._window_settings_dict({'FOO': 'bar'})
        self.assertEqual(cfg.get('env'), {'FOO': 'bar'})
        ups = (cfg.get('hooks') or {}).get('UserPromptSubmit') or []
        self.assertEqual(len(ups), 1)
        cmds = [h.get('command') for h in ups[0].get('hooks') or []]
        self.assertTrue(any('helm_sched_guard.py' in (c or '') for c in cmds), cmds)
        self.assertIn('python3 -I', cmds[0])

    def test_window_settings_without_script_has_no_hooks(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(server, 'STATIC', Path(td)):
                cfg = server._window_settings_dict({'FOO': 'bar'})
        self.assertEqual(cfg.get('env'), {'FOO': 'bar'})
        self.assertNotIn('hooks', cfg)

    def test_window_settings_without_env_still_has_hook(self):
        cfg = server._window_settings_dict(None)
        self.assertNotIn('env', cfg)
        self.assertIn('UserPromptSubmit', (cfg.get('hooks') or {}))


if __name__ == '__main__':
    unittest.main(verbosity=2)