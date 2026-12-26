#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""定时任务窗口归属守卫回归测试（离线；不启动 Claude CLI 推理）。

覆盖：别窗（仍活动）的定时任务在本窗被 exit 2 阻断 / 同窗任务放行 /
创建窗已退出（全局任务或接续窗）放行 / 普通输入放行 / 空白归一化匹配 /
阻断留日志；以及 Helm 的 --settings 注入结构（_window_settings_dict）与
Windows 下绝不误杀目标进程的判活、cmd.exe 下注入命令串真实可执行。

运行：python -I tests/test_sched_guard.py
"""
import importlib.util
import json
import shutil
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import server  # noqa: E402

GUARD = REPO / 'static' / 'helm_sched_guard.py'
IS_WIN = (os.name == 'nt')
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

    def tearDown(self):
        import shutil
        shutil.rmtree(str(self.tmp), ignore_errors=True)

    def _write_sessions(self, items):
        for pid, sid in items:
            (self.sessions / f'{pid}.json').write_text(
                json.dumps({'pid': pid, 'sessionId': sid}), encoding='utf-8')

    def _write_tasks(self, tasks):
        self.tasks.write_text(json.dumps({'tasks': tasks}, ensure_ascii=False), encoding='utf-8')

    def _env(self):
        env = dict(os.environ)
        env.update({'HELM_SCHED_GUARD_TASKS': str(self.tasks),
                    'HELM_SCHED_GUARD_SESSIONS': str(self.sessions),
                    'HELM_SCHED_GUARD_LOG': str(self.log)})
        return env

    def _run(self, prompt, sid='this-session'):
        payload = json.dumps({'session_id': sid, 'prompt': prompt, 'hook_event_name': 'UserPromptSubmit'})
        p = subprocess.run([sys.executable, '-I', '-X', 'utf8', str(GUARD)], input=payload,
                           capture_output=True, text=True, encoding='utf-8', errors='replace',
                           env=self._env(), timeout=15)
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
        p = subprocess.run([sys.executable, '-I', '-X', 'utf8', str(GUARD)], input='not-json',
                           capture_output=True, text=True, encoding='utf-8', errors='replace',
                           env=env, timeout=15)
        self.assertEqual(p.returncode, 0)

    def test_live_claude_process_pid_fallback_blocks_when_not_in_sessions_registry(self):
        """创建窗不在 sessions/*.json 注册表，但 createdByPid 是活 claude 进程 → 兜底判活阻断。

        用 mock 让 _proc_is_claude 返回 True 模拟 claude 进程，且同时验证 Windows 判活绝不杀掉目标进程。
        """
        spec = importlib.util.spec_from_file_location('helm_sched_guard_test_mod', str(GUARD))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'])
        try:
            time.sleep(0.3)
            self.assertTrue(mod._pid_alive(p.pid))
            self.assertIsNone(p.poll(), 'pid_alive 绝不能杀死正在运行的目标进程')
            self.assertFalse(mod._proc_is_claude(p.pid))
            with mock.patch.object(mod, '_proc_is_claude', return_value=True):
                self.assertTrue(mod._creator_live({'createdBySessionId': 'owner-no-reg',
                                                   'createdByPid': p.pid})[0])
        finally:
            p.terminate()
            try:
                p.wait(timeout=5)
            except Exception:
                p.kill()
            self.assertFalse(mod._pid_alive(p.pid))


class HelmSettingsInjectionTests(unittest.TestCase):
    def test_window_settings_includes_guard_hook_and_env(self):
        cfg = server._window_settings_dict({'FOO': 'bar'})
        self.assertEqual(cfg.get('env'), {'FOO': 'bar'})
        ups = (cfg.get('hooks') or {}).get('UserPromptSubmit') or []
        self.assertEqual(len(ups), 1)
        cmds = [h.get('command') for h in ups[0].get('hooks') or []]
        self.assertTrue(any('helm_sched_guard.py' in (c or '') for c in cmds), cmds)
        if IS_WIN:
            # Windows 不能用 Microsoft Store 的 python3 占位；必须是可执行的真实解释器 + 双引号转义
            self.assertNotIn('python3 -I', cmds[0])
            self.assertIn('-I', cmds[0])
        else:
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

    @unittest.skipUnless(IS_WIN, 'Windows 命令行 hook 经 cmd.exe 执行验证')
    def test_windows_hook_command_runs_under_cmd_shell(self):
        """把 _window_settings_dict 产出的 command 原样交给 cmd.exe /c（Claude Code Windows hook 路径）执行。"""
        tmp = Path(tempfile.mkdtemp(prefix='helm-guard-cmd-'))
        try:
            sessions = tmp / 'sessions'
            sessions.mkdir()
            (sessions / f'{os.getpid()}.json').write_text(
                json.dumps({'pid': os.getpid(), 'sessionId': 'owner-live-cmd'}), encoding='utf-8')
            tasks = tmp / 'scheduled_tasks.json'
            tasks.write_text(json.dumps({'tasks': [
                {'id': 't-cmd', 'prompt': TASK_TEXT, 'createdBySessionId': 'owner-live-cmd',
                 'createdByPid': os.getpid()}]}, ensure_ascii=False), encoding='utf-8')
            log = tmp / 'guard.log'
            env = dict(os.environ)
            env.update({'HELM_SCHED_GUARD_TASKS': str(tasks), 'HELM_SCHED_GUARD_SESSIONS': str(sessions),
                        'HELM_SCHED_GUARD_LOG': str(log)})
            cfg = server._window_settings_dict(None)
            cmd_str = cfg['hooks']['UserPromptSubmit'][0]['hooks'][0]['command']
            # shell=True 在 Windows 走 cmd.exe /c
            p1 = subprocess.run(cmd_str, shell=True, input=json.dumps({'session_id': 'other-win', 'prompt': TASK_TEXT}),
                                capture_output=True, text=True, encoding='utf-8', errors='replace',
                                env=env, timeout=20)
            self.assertEqual(p1.returncode, 2, f'cmd={cmd_str}\nout={p1.stdout}\nerr={p1.stderr}')
            self.assertIn('窗口归属守卫', p1.stderr or '')
            self.assertIsNotNone(os.getpid())
            self.assertTrue((tmp / 'guard.log').is_file())
            p2 = subprocess.run(cmd_str, shell=True, input=json.dumps({'session_id': 'owner-live-cmd', 'prompt': TASK_TEXT}),
                                capture_output=True, text=True, encoding='utf-8', errors='replace',
                                env=env, timeout=20)
            self.assertEqual(p2.returncode, 0, p2.stderr)
        finally:
            import shutil
            shutil.rmtree(str(tmp), ignore_errors=True)

    @unittest.skipUnless(IS_WIN, 'Windows Git Bash hook 执行验证')
    def test_windows_hook_command_runs_under_git_bash(self):
        """Claude Code Windows 默认用 Git Bash 跑 hook：直接拿 Git Bash 跑注入命令串（复现反斜杠转义坑）。"""
        candidates = [
            Path(r'C:\Program Files\Git\bin\bash.exe'),
            Path(os.environ.get('USERPROFILE', '')) / 'Tools' / 'Git' / 'bin' / 'bash.exe',
            Path(r'C:\Program Files\Git\usr\bin\bash.exe'),
        ]
        bash = next((str(p) for p in candidates if p.is_file()), None)
        if not bash:
            self.skipTest('本机未找到 Git Bash')
        tmp = Path(tempfile.mkdtemp(prefix='helm-guard-bash-'))
        try:
            sessions = tmp / 'sessions'
            sessions.mkdir()
            (sessions / f'{os.getpid()}.json').write_text(
                json.dumps({'pid': os.getpid(), 'sessionId': 'owner-live-bash'}), encoding='utf-8')
            tasks = tmp / 'scheduled_tasks.json'
            tasks.write_text(json.dumps({'tasks': [
                {'id': 't-bash', 'prompt': TASK_TEXT, 'createdBySessionId': 'owner-live-bash',
                 'createdByPid': os.getpid()}]}, ensure_ascii=False), encoding='utf-8')
            log = tmp / 'guard.log'
            env = dict(os.environ)
            env.update({'HELM_SCHED_GUARD_TASKS': str(tasks), 'HELM_SCHED_GUARD_SESSIONS': str(sessions),
                        'HELM_SCHED_GUARD_LOG': str(log)})
            cfg = server._window_settings_dict(None)
            cmd_str = cfg['hooks']['UserPromptSubmit'][0]['hooks'][0]['command']
            # Windows 环境变量传给 Git Bash 子进程由 Git Bash 自动转为正斜杠路径或 Python 可直接识别；
            # 显式转成正斜杠确保 Git Bash 内 bash 内建处理与 Python 打开一致
            bash_env = dict(env)
            for k in ('HELM_SCHED_GUARD_TASKS', 'HELM_SCHED_GUARD_SESSIONS', 'HELM_SCHED_GUARD_LOG'):
                bash_env[k] = bash_env[k].replace('\\', '/')
            p1 = subprocess.run([bash, '-c', cmd_str],
                                input=json.dumps({'session_id': 'other-win', 'prompt': TASK_TEXT}),
                                capture_output=True, text=True, encoding='utf-8', errors='replace',
                                env=bash_env, timeout=20)
            self.assertEqual(p1.returncode, 2, f'bash={bash}\ncmd={cmd_str}\nout={p1.stdout}\nerr={p1.stderr}')
            self.assertIn('窗口归属守卫', p1.stderr or '')
            p2 = subprocess.run([bash, '-c', cmd_str],
                                input=json.dumps({'session_id': 'owner-live-bash', 'prompt': TASK_TEXT}),
                                capture_output=True, text=True, encoding='utf-8', errors='replace',
                                env=bash_env, timeout=20)
            self.assertEqual(p2.returncode, 0, p2.stderr)
        finally:
            shutil.rmtree(str(tmp), ignore_errors=True)


if __name__ == '__main__':
    unittest.main(verbosity=2)
