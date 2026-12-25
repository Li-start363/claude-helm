#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""启动 PATH 补齐回归测试（离线）。

macOS 从 Finder/launchd 启动时 PATH 只有 /usr/bin:/bin:/usr/sbin:/sbin，
托管窗口里的 claude 拉 MCP 服务器（uvx / npx）会 ENOENT → 掉线。
server.py 启动时把 Homebrew、nvm node、~/.local/bin 等已有用户工具目录补进
本进程 PATH，所有子进程继承。

运行：python3 -I tests/test_boot_path.py
"""
import os
import shutil
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import server  # noqa: E402


class BootPathTests(unittest.TestCase):
    def test_import_augments_path_with_existing_tool_dirs(self):
        """import server 后（生产同一入口）PATH 已含存在的用户工具目录，且无重复。"""
        parts = [p for p in (os.environ.get('PATH') or '').split(os.pathsep) if p]
        self.assertEqual(len(parts), len(set(parts)), 'PATH 出现重复项')
        cands = ['/opt/homebrew/bin', str(Path.home() / '.local' / 'bin')]
        nvm = Path.home() / '.nvm' / 'versions' / 'node'
        if nvm.is_dir():
            cands += [str(d / 'bin') for d in nvm.iterdir()]
        for d in cands:
            if os.path.isdir(d):
                self.assertIn(d, parts, f'已有工具目录未补进 PATH：{d}')

    def test_augment_is_idempotent_under_minimal_path(self):
        """最小 PATH 下补齐；再调一次不重复添加；不存在目录不写入。"""
        old = os.environ.get('PATH')
        try:
            os.environ['PATH'] = '/usr/bin:/bin'
            added = server._augment_user_path()
            parts = os.environ['PATH'].split(os.pathsep)
            self.assertEqual(len(parts), len(set(parts)))
            self.assertIn('/usr/bin', parts)
            for d in added:
                self.assertTrue(os.path.isdir(d), f'补进了不存在的目录：{d}')
                self.assertIn(d, parts)
            self.assertEqual(server._augment_user_path(), [])
        finally:
            if old is None:
                os.environ.pop('PATH', None)
            else:
                os.environ['PATH'] = old

    def test_minimal_env_can_find_uvx_or_npx_when_installed(self):
        """补齐后（本进程 PATH 已被 import 时增强）能解析到 uvx / npx（已安装时）。"""
        if os.path.isdir('/opt/homebrew/bin') or shutil.which('uvx'):
            self.assertIsNotNone(shutil.which('uvx'), 'uvx 已安装但 PATH 找不到')
        nvm = Path.home() / '.nvm' / 'versions' / 'node'
        if nvm.is_dir() and any((d / 'bin' / 'npx').exists() for d in nvm.iterdir()):
            self.assertIsNotNone(shutil.which('npx'), 'npx 已安装但 PATH 找不到')


if __name__ == '__main__':
    unittest.main(verbosity=2)