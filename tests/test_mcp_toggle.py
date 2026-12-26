#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MCP 开关（开启/关闭）离线回归测试。

覆盖：关闭→从 ~/.claude.json 摘除并存到 mcp_disabled.json / 列表显示已停用 /
开启→按原位置写回并清掉停用记录 / project 级条目恢复回 projects[home] /
重复开启/关闭幂等 / 非法名称与未知名称报错 / 改动前留快照。

运行：python3 -I tests/test_mcp_toggle.py
"""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import server  # noqa: E402


class McpToggleTests(unittest.TestCase):
    def setUp(self):
        self._orig = (server.HOME, server.MCP_DISABLED_CFG, server.MCP_DESC_CACHE)
        self.tmp = Path(tempfile.mkdtemp(prefix='helm-mcp-toggle-test-'))
        server.HOME = self.tmp
        server.MCP_DISABLED_CFG = self.tmp / '.config' / 'claude-local-view' / 'mcp_disabled.json'
        server.MCP_DESC_CACHE = self.tmp / '.config' / 'claude-local-view' / 'mcp_desc.json'
        cfg = {
            'mcpServers': {
                'doubao-exec': {'type': 'stdio', 'command': '/usr/bin/python3',
                                'args': ['/Users/ll-player/Desktop/doubao_delegate/mcp_server.py'], 'env': {}},
                'playwright': {'command': 'npx', 'args': ['-y', '@playwright/mcp@latest']},
            },
            'projects': {
                str(self.tmp): {
                    'mcpServers': {'proj-srv': {'command': 'uvx', 'args': ['mcp-server-time']}}
                }
            },
        }
        self.cjf = self.tmp / '.claude.json'
        self.cjf.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')

    def tearDown(self):
        server.HOME, server.MCP_DISABLED_CFG, server.MCP_DESC_CACHE = self._orig
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _cj(self):
        return json.loads(self.cjf.read_text(encoding='utf-8'))

    def _list_by_name(self):
        d = server._mcp_list()
        return {s['name']: s for s in d['servers']}

    def test_list_shows_configured_servers_enabled(self):
        m = self._list_by_name()
        self.assertTrue({'doubao-exec', 'playwright', 'proj-srv'} <= set(m))
        self.assertFalse(m['doubao-exec']['disabled'])
        self.assertEqual(m['doubao-exec']['scope'], 'user')

    def test_disable_removes_from_claude_json_and_shows_stopped(self):
        res = server._mcp_toggle({'name': 'doubao-exec', 'enabled': False})
        self.assertTrue(res['ok'], res)
        self.assertFalse(res['enabled'])
        self.assertTrue(res['backup'])
        self.assertNotIn('doubao-exec', self._cj().get('mcpServers') or {})
        self.assertIn('playwright', self._cj().get('mcpServers') or {})
        store = json.loads(server.MCP_DISABLED_CFG.read_text(encoding='utf-8'))
        self.assertEqual(store['doubao-exec']['scope'], 'user')
        self.assertEqual(store['doubao-exec']['config']['command'], '/usr/bin/python3')
        m = self._list_by_name()
        self.assertTrue(m['doubao-exec']['disabled'])
        self.assertTrue(m['doubao-exec']['scope'] == 'user')

    def test_enable_restores_original_config(self):
        before = self._cj()['mcpServers']['doubao-exec']
        server._mcp_toggle({'name': 'doubao-exec', 'enabled': False})
        res = server._mcp_toggle({'name': 'doubao-exec', 'enabled': True})
        self.assertTrue(res['ok'], res)
        self.assertTrue(res['enabled'])
        self.assertEqual(self._cj()['mcpServers']['doubao-exec'], before)
        store = json.loads(server.MCP_DISABLED_CFG.read_text(encoding='utf-8')) if server.MCP_DISABLED_CFG.is_file() else {}
        self.assertNotIn('doubao-exec', store)
        m = self._list_by_name()
        self.assertFalse(m['doubao-exec']['disabled'])

    def test_project_scope_restores_to_project_node(self):
        res = server._mcp_toggle({'name': 'proj-srv', 'enabled': False})
        self.assertTrue(res['ok'], res)
        self.assertEqual(res['scope'], 'project')
        cj = self._cj()
        self.assertNotIn('proj-srv', (cj['projects'][str(self.tmp)].get('mcpServers') or {}))
        self.assertTrue(self._list_by_name()['proj-srv']['disabled'])
        res = server._mcp_toggle({'name': 'proj-srv', 'enabled': True})
        self.assertTrue(res['ok'], res)
        cj = self._cj()
        self.assertEqual(cj['projects'][str(self.tmp)]['mcpServers']['proj-srv'],
                         {'command': 'uvx', 'args': ['mcp-server-time']})

    def test_idempotent_toggle(self):
        r1 = server._mcp_toggle({'name': 'playwright', 'enabled': False})
        self.assertTrue(r1['ok'])
        r2 = server._mcp_toggle({'name': 'playwright', 'enabled': False})
        self.assertTrue(r2['ok'])
        self.assertTrue(r2.get('already'))
        r3 = server._mcp_toggle({'name': 'playwright', 'enabled': True})
        self.assertTrue(r3['ok'])
        r4 = server._mcp_toggle({'name': 'playwright', 'enabled': True})
        self.assertTrue(r4['ok'])
        self.assertTrue(r4.get('already'))

    def test_invalid_and_unknown_names(self):
        self.assertFalse(server._mcp_toggle({'name': 'bad name!', 'enabled': False})['ok'])
        self.assertFalse(server._mcp_toggle({'name': 'nope', 'enabled': False})['ok'])
        self.assertFalse(server._mcp_toggle({'name': 'nope', 'enabled': True})['ok'])

    def test_backup_snapshot_written(self):
        server._mcp_toggle({'name': 'doubao-exec', 'enabled': False})
        snaps = list((self.tmp / '.claude').glob('snapshot-*-mcp-toggle/claude.json'))
        self.assertTrue(snaps)

    def test_missing_claude_json_handled(self):
        self.cjf.unlink()
        res = server._mcp_toggle({'name': 'doubao-exec', 'enabled': False})
        self.assertFalse(res['ok'])


if __name__ == '__main__':
    unittest.main()