#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""首次使用初始化（CLI 缺失检测 / 自动安装 / 前置组件 / 自动配置）离线回归。"""
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import server  # noqa: E402


class _FakeProc:
    def __init__(self, lines=None, rc=0):
        self.stdout = iter(lines or [])
        self.rc = rc

    def wait(self, timeout=None):
        return self.rc

    def kill(self):
        pass


class OnboardingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.td = Path(self._tmp.name)
        self._env_p = mock.patch.dict(os.environ, {'APPDATA': str(self.td / '_appdata'), 'LOCALAPPDATA': str(self.td / '_localappdata')})
        self._env_p.start()
        self._orig = (server.HOME, server.CLAUDE_BIN, dict(server.ONBOARD_JOB))
        server.HOME = self.td
        (self.td / '.local' / 'bin').mkdir(parents=True, exist_ok=True)
        with server.ONBOARD_LOCK:
            server.ONBOARD_JOB.update({'id': '', 'status': 'idle', 'progress': 0, 'step_index': 0,
                                       'step': '', 'logs': [], 'error': '', 'started': 0, 'finished': 0})
        self._which_map = {}

    def tearDown(self):
        self._env_p.stop()
        server.HOME, server.CLAUDE_BIN, old = self._orig
        with server.ONBOARD_LOCK:
            server.ONBOARD_JOB.clear(); server.ONBOARD_JOB.update(old)
        self._tmp.cleanup()

    def _claude_local_bin(self):
        return self.td / '.local' / 'bin' / ('claude.cmd' if server.IS_WIN else 'claude')

    def _which(self, name):
        return self._which_map.get(name)

    def _fake_run(self, cmd, **kw):
        class R:
            returncode = 0
            stdout = ('claude 2.1.337' if 'claude' in str(cmd[0]) else 'git version 2.45\n')
            stderr = ''
        return R()

    def test_status_missing_cli_needs_onboarding(self):
        self._which_map = {}
        with mock.patch.object(server.shutil, 'which', side_effect=self._which), \
             mock.patch.object(server.subprocess, 'run', side_effect=self._fake_run):
            st = server._onboarding_status()
        self.assertTrue(st['needs_onboarding'])
        self.assertFalse(st['cli']['found'])
        self.assertEqual([p['id'] for p in st['prereqs']], ['git', 'node', 'npm'])
        self.assertFalse(st['brew'])
        self.assertEqual(len(st['steps']), 5)

    def test_status_installed_cli_no_onboarding(self):
        c = self._claude_local_bin()
        c.write_text('#!/bin/sh\n', encoding='utf-8')
        self._which_map = {}
        with mock.patch.object(server.shutil, 'which', side_effect=self._which), \
             mock.patch.object(server.subprocess, 'run', side_effect=self._fake_run):
            st = server._onboarding_status()
        self.assertFalse(st['needs_onboarding'])
        self.assertTrue(st['cli']['found'])
        self.assertEqual(st['cli']['bin'], str(c))
        self.assertIn('2.1.337', st['cli']['version'])

    def test_auto_install_via_npm_and_config(self):
        cmds = []

        def fake_popen(cmd, **kw):
            cmds.append(list(cmd))
            if 'npm' in ' '.join(cmd):
                # 模拟 npm 安装完成后 claude 出现
                (self._claude_local_bin()).write_text('#!/bin/sh\n', encoding='utf-8')
                return _FakeProc(['added 42 packages in 3s'])
            return _FakeProc()

        self._which_map = {'npm': '/fake/npm', 'git': '/fake/git'}
        with mock.patch.object(server.shutil, 'which', side_effect=self._which), \
             mock.patch.object(server.subprocess, 'run', side_effect=self._fake_run), \
             mock.patch.object(server.subprocess, 'Popen', side_effect=fake_popen):
            r = server._onboarding_start({'prereqs': []})
            self.assertTrue(r.get('ok'))
            for _ in range(200):
                if server.ONBOARD_JOB.get('status') != 'running':
                    break
                time.sleep(0.02)
            st = server._onboarding_status()
        self.assertEqual(st['job']['status'], 'done', st['job'])
        self.assertEqual(st['job']['progress'], 100)
        self.assertEqual(st['job']['step_index'], 4)
        self.assertFalse(st['needs_onboarding'])
        self.assertTrue(any('npm' in ' '.join(c) for c in cmds))
        self.assertTrue((self.td / '.claude').is_dir())
        self.assertTrue((self.td / '.config' / 'claude-local-view').is_dir())
        self.assertEqual(server.CLAUDE_BIN, str(self._claude_local_bin()))
        self.assertTrue(any('安装与基础配置完成' in x for x in st['job']['logs']))

    def test_install_fails_without_npm_or_curl(self):
        self._which_map = {}
        with mock.patch.object(server.shutil, 'which', side_effect=self._which), \
             mock.patch.object(server.subprocess, 'run', side_effect=self._fake_run):
            r = server._onboarding_start({'prereqs': []})
            self.assertTrue(r.get('ok'))
            for _ in range(200):
                if server.ONBOARD_JOB.get('status') != 'running':
                    break
                time.sleep(0.02)
            st = server._onboarding_status()
        self.assertEqual(st['job']['status'], 'error')
        self.assertIn('npm 或 PowerShell' if server.IS_WIN else 'npm 或 curl', st['job']['error'])

    def test_prereq_install_via_brew(self):
        cmds = []

        def fake_popen(cmd, **kw):
            cmds.append(list(cmd))
            if 'npm' in ' '.join(cmd):
                (self._claude_local_bin()).write_text('#!/bin/sh\n', encoding='utf-8')
                return _FakeProc(['installed'])
            return _FakeProc(['brew ok'])

        which_state = {'brew': '/fake/brew', 'npm': '/fake/npm'}

        def which_fn(name):
            return which_state.get(name)

        def fake_popen_update(cmd, **kw):
            res = fake_popen(cmd, **kw)
            if cmd[:2] == ['/fake/brew', 'install']:
                which_state[cmd[2]] = '/fake/' + cmd[2]
            return res

        with mock.patch.object(server.shutil, 'which', side_effect=which_fn), \
             mock.patch.object(server.subprocess, 'run', side_effect=self._fake_run), \
             mock.patch.object(server.subprocess, 'Popen', side_effect=fake_popen_update):
            server._onboarding_start({'prereqs': ['git']})
            for _ in range(200):
                if server.ONBOARD_JOB.get('status') != 'running':
                    break
                time.sleep(0.02)
            st = server._onboarding_status()
        self.assertEqual(st['job']['status'], 'done', st['job'])
        self.assertTrue(any(c[:2] == ['/fake/brew', 'install'] for c in cmds), cmds)


if __name__ == '__main__':
    unittest.main(verbosity=2)
