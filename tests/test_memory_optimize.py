#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""记忆 / Skills 精简优化（提示词构造 / 方案解析 / 用户确认后应用 + 快照 / 进度回执）离线回归。"""
import io
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import server  # noqa: E402


class MemoryOptimizeTests(unittest.TestCase):
    def setUp(self):
        self._orig = (server.HOME, server.MEMORY_DIR, server.SKILLS_DIR, server.subprocess.Popen, dict(server.MEM_OPT_JOB))
        self._tmp = tempfile.TemporaryDirectory()
        td = Path(self._tmp.name)
        server.HOME = td
        server.MEMORY_DIR = td / '.claude' / 'projects' / 'p' / 'memory'
        server.SKILLS_DIR = td / '.claude' / 'skills'
        server.MEMORY_DIR.mkdir(parents=True)
        (server.SKILLS_DIR / 'skill-a').mkdir(parents=True)
        (server.MEMORY_DIR / 'MEMORY.md').write_text('index', encoding='utf-8')
        (server.MEMORY_DIR / 'a.md').write_text('old A', encoding='utf-8')
        (server.MEMORY_DIR / 'b.md').write_text('old B', encoding='utf-8')
        (server.SKILLS_DIR / 'skill-a' / 'SKILL.md').write_text('old skill', encoding='utf-8')
        with server.MEM_OPT_LOCK:
            server.MEM_OPT_JOB.clear()
            server.MEM_OPT_JOB.update({'id': '', 'status': 'idle', 'started': 0, 'finished': 0, 'done': 0,
                                       'logs': [], 'result_text': '', 'result': None, 'error': '', 'proc': None, 'applied': None})

    def tearDown(self):
        (server.HOME, server.MEMORY_DIR, server.SKILLS_DIR, server.subprocess.Popen, old_job) = self._orig
        with server.MEM_OPT_LOCK:
            server.MEM_OPT_JOB.clear(); server.MEM_OPT_JOB.update(old_job)
        self._tmp.cleanup()

    def test_prompt_lists_files_and_is_readonly(self):
        prompt = server._mem_opt_prompt()
        self.assertIn(str(server.MEMORY_DIR / 'MEMORY.md'), prompt)
        self.assertIn(str(server.MEMORY_DIR / 'a.md'), prompt)
        self.assertIn(str(server.SKILLS_DIR / 'skill-a' / 'SKILL.md'), prompt)
        self.assertIn('只读', prompt)
        self.assertIn('"operations"', prompt)
        self.assertNotIn('token', prompt.lower())

    def test_parse_plan_code_fence_and_invalid(self):
        txt = '说明文字\n```json\n' + json.dumps({'summary': '有 1 处重复', 'suggestions': [{'type': 'merge', 'targets': ['a.md', 'b.md'], 'reason': '重复', 'proposal': '合并'}], 'operations': [{'op': 'write', 'path': '/x/a.md', 'content': 'A+B'}]}, ensure_ascii=False) + '\n```\n'
        plan = server._mem_opt_parse_plan(txt)
        self.assertEqual(plan['summary'], '有 1 处重复')
        self.assertEqual(plan['suggestions'][0]['type'], 'merge')
        self.assertEqual(plan['operations'][0]['op'], 'write')
        self.assertIsNone(server._mem_opt_parse_plan('没有 JSON'))
        self.assertIsNone(server._mem_opt_parse_plan('{"suggestions": "bad"}'))

    def test_allowed_path_validation(self):
        good = server._mem_opt_allowed_path(str(server.MEMORY_DIR / 'a.md'))
        self.assertEqual(good, (server.MEMORY_DIR / 'a.md').resolve())
        self.assertIsNone(server._mem_opt_allowed_path(str(server.MEMORY_DIR / 'x.txt')))
        self.assertIsNone(server._mem_opt_allowed_path('/etc/passwd'))
        self.assertIsNone(server._mem_opt_allowed_path(str(server.MEMORY_DIR / '..' / '..' / 'outside.md')))
        # 符号链接逃逸：memory/evil.md -> 外部文件
        out = server.HOME / 'outside.md'
        out.write_text('outside', encoding='utf-8')
        link = server.MEMORY_DIR / 'evil.md'
        try:
            link.symlink_to(out)
        except OSError:
            return
        self.assertIsNone(server._mem_opt_allowed_path(str(link)))

    def test_apply_requires_done_and_writes_with_snapshot(self):
        self.assertFalse(server._memory_optimize_apply({'job_id': 'j1'}).get('ok'))
        plan = {'summary': '合并', 'suggestions': [], 'operations': [
            {'op': 'write', 'path': str(server.MEMORY_DIR / 'a.md'), 'content': 'merged A+B'},
            {'op': 'delete', 'path': str(server.MEMORY_DIR / 'b.md'), 'content': ''},
            {'op': 'write', 'path': str(server.SKILLS_DIR / 'skill-a' / 'SKILL.md'), 'content': 'new skill'},
            {'op': 'write', 'path': '/etc/hosts', 'content': 'bad'},
            {'op': 'write', 'path': str(server.MEMORY_DIR / 'bad.txt'), 'content': 'bad'},
            {'op': 'delete', 'path': str(server.MEMORY_DIR / 'missing.md'), 'content': ''},
        ]}
        with server.MEM_OPT_LOCK:
            server.MEM_OPT_JOB.update({'id': 'j1', 'status': 'done', 'result': plan})
        r = server._memory_optimize_apply({'job_id': 'j1'})
        self.assertTrue(r.get('ok'), r)
        self.assertEqual(r.get('applied'), 4)
        self.assertEqual(r.get('total'), 4)   # 允许路径内 4 个（a/b/skill/missing）
        self.assertEqual((server.MEMORY_DIR / 'a.md').read_text(encoding='utf-8'), 'merged A+B')
        self.assertFalse((server.MEMORY_DIR / 'b.md').exists())
        self.assertEqual((server.SKILLS_DIR / 'skill-a' / 'SKILL.md').read_text(encoding='utf-8'), 'new skill')
        self.assertTrue(r.get('backup') and Path(r['backup']).is_dir())
        self.assertEqual((Path(r['backup']) / 'memory' / 'b.md').read_text(encoding='utf-8'), 'old B')
        self.assertEqual((Path(r['backup']) / 'skills' / 'skill-a' / 'SKILL.md').read_text(encoding='utf-8'), 'old skill')
        self.assertEqual(server.MEM_OPT_JOB.get('status'), 'applied')

    def test_start_reader_parses_stream_events_progress(self):
        plan = {'summary': '发现 1 处可合并', 'suggestions': [
            {'type': 'merge', 'targets': [str(server.MEMORY_DIR / 'a.md'), str(server.MEMORY_DIR / 'b.md')],
             'reason': '内容重复', 'proposal': '合并为 a.md'}],
            'operations': [{'op': 'write', 'path': str(server.MEMORY_DIR / 'a.md'), 'content': 'merged'}]}
        lines = [
            json.dumps({'type': 'system', 'subtype': 'init'}, ensure_ascii=False),
            json.dumps({'type': 'assistant', 'message': {'content': [
                {'type': 'tool_use', 'name': 'Read', 'input': {'file_path': str(server.MEMORY_DIR / 'a.md')}}]}}, ensure_ascii=False),
            json.dumps({'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': '正在比较 a.md 与 b.md'}]}}, ensure_ascii=False),
            json.dumps({'type': 'result', 'subtype': 'success', 'is_error': False,
                        'result': '```json\n' + json.dumps(plan, ensure_ascii=False) + '\n```'}, ensure_ascii=False),
        ]

        class FakeStdin:
            def __init__(self): self.buf = ''
            def write(self, s): self.buf += s
            def close(self): pass

        class FakeProc:
            def __init__(self):
                self.stdin = FakeStdin()
                self.stdout = io.StringIO('\n'.join(lines) + '\n')
                self.stderr = io.StringIO('')
                self._rc = None
            def poll(self): return self._rc
            def wait(self, timeout=None):
                self._rc = 0
                return 0
            def terminate(self): self._rc = -15

        holder = {}
        def fake_popen(cmd, **kw):
            p = FakeProc()
            holder['p'] = p; holder['cmd'] = cmd; holder['kw'] = kw
            return p
        server.subprocess.Popen = fake_popen
        r = server._memory_optimize_start({})
        self.assertTrue(r.get('ok'), r)
        # 等读取线程完成
        for _ in range(100):
            if server._memory_optimize_status().get('status') != 'running':
                break
            time.sleep(0.02)
        st = server._memory_optimize_status()
        self.assertEqual(st.get('status'), 'done', st)
        self.assertEqual(st['result']['summary'], '发现 1 处可合并')
        self.assertEqual(len(st['result']['suggestions']), 1)
        self.assertEqual(len(st['result']['operations']), 1)
        self.assertGreaterEqual(st.get('done'), 2)
        self.assertTrue(any('Read' in x for x in st.get('logs') or []))
        self.assertIn('--output-format', holder['cmd'])
        self.assertIn('stream-json', holder['cmd'])
        self.assertIn(str(server.MEMORY_DIR / 'a.md'), holder['p'].stdin.buf)
        self.assertNotIn('--dangerously-skip-permissions', holder['cmd'])

    def test_start_error_when_cli_missing(self):
        def fake_popen(cmd, **kw):
            raise FileNotFoundError('claude missing')
        server.subprocess.Popen = fake_popen
        r = server._memory_optimize_start({})
        self.assertFalse(r.get('ok'))
        self.assertEqual(server._memory_optimize_status().get('status'), 'error')


if __name__ == '__main__':
    unittest.main(verbosity=2)
