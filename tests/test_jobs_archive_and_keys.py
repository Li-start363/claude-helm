#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""后台任务归档 + 路由 API Key 回填接口回归（2026-12-21 深夜补丁）。

覆盖：
  1. GET /api/windows：stopped 且超过 1 天的后台任务记录不再列出（与 done 同规则）
  2. POST /api/jobs/archive：把后台任务记录目录移入 job_archive（可恢复），列表随即消失；
     重复归档/非法 id 失败
  3. POST /api/providers/key：返回指定供应商已保存的完整 API Key（本机编辑弹窗回填）
  4. POST /api/route/layer_key：返回双层路由决策/执行层的 key 文本或路径
  5. 以上写接口拒绝跨源 Origin（403）

运行：python3 -I tests/test_jobs_archive_and_keys.py
"""
import json
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'tests'))
from test_headless_backend import _ServerProc  # noqa: E402


class JobsArchiveAndKeysTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='helm-jobs-test-')
        self.home = Path(self.tmp.name)
        now = time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime())
        job = self.home / '.claude' / 'jobs' / 'jobtest1'
        job.mkdir(parents=True)
        (job / 'state.json').write_text(json.dumps({
            'state': 'stopped', 'name': '测试记录', 'sessionId': 'x', 'updatedAt': now,
        }, ensure_ascii=False), encoding='utf-8')
        old = self.home / '.claude' / 'jobs' / 'oldstop1'
        old.mkdir(parents=True)
        (old / 'state.json').write_text(json.dumps({
            'state': 'stopped', 'name': '旧记录', 'updatedAt': '2020-01-01T00:00:00.000Z',
        }, ensure_ascii=False), encoding='utf-8')
        cfgdir = self.home / '.config' / 'claude-local-view'
        cfgdir.mkdir(parents=True)
        (cfgdir / 'direct.json').write_text(json.dumps({'providers': [{
            'id': 'p1', 'name': 'T', 'base_url': 'https://api.example.com',
            'api_key': 'sk-test-1234567890abcdef', 'model': 'm',
        }]}, ensure_ascii=False), encoding='utf-8')
        skdir = self.home / '.config' / 'switchkit'
        skdir.mkdir(parents=True)
        (skdir / 'dual.json').write_text(json.dumps({
            'decision': {'model': 'd', 'base_url': 'https://d.example', 'key_file': 'sk-dec-1234567890'},
            'execution': {'model': 'e', 'base_url': 'https://e.example', 'key_file': 'sk-exe-abcdef1234'},
            'proxy_mode': 'split',
        }), encoding='utf-8')
        self.srv = _ServerProc(self.home)
        self.srv.wait_ready()

    def tearDown(self):
        self.srv.stop()
        self.tmp.cleanup()

    def test_background_job_listing_and_archive(self):
        d = self.srv.get('/api/windows')
        bgs = [w for w in d['windows'] if w.get('kind') == 'background']
        self.assertEqual([w.get('id') for w in bgs], ['jobtest1'],
                         '超过 1 天的 stopped 记录应自动不列出')
        r = self.srv.post('/api/jobs/archive', {'id': 'jobtest1'})
        self.assertTrue(r.get('ok'), r)
        self.assertTrue(Path(r['archived_to']).is_dir())
        self.assertFalse((self.home / '.claude' / 'jobs' / 'jobtest1').exists())
        d2 = self.srv.get('/api/windows')
        self.assertEqual([w for w in d2['windows'] if w.get('kind') == 'background'], [])
        self.assertFalse(self.srv.post('/api/jobs/archive', {'id': 'jobtest1'}).get('ok'))
        self.assertFalse(self.srv.post('/api/jobs/archive', {'id': '../escape'}).get('ok'))

    def test_provider_and_route_layer_key_endpoints(self):
        r = self.srv.post('/api/providers/key', {'id': 'p1'})
        self.assertTrue(r.get('ok'))
        self.assertEqual(r.get('api_key'), 'sk-test-1234567890abcdef')
        self.assertFalse(self.srv.post('/api/providers/key', {'id': 'nope'}).get('ok'))
        r = self.srv.post('/api/route/layer_key', {'layer': 'decision'})
        self.assertTrue(r.get('ok'))
        self.assertEqual(r.get('key_file'), 'sk-dec-1234567890')
        self.assertEqual(self.srv.post('/api/route/layer_key', {'layer': 'execution'}).get('key_file'),
                         'sk-exe-abcdef1234')
        self.assertFalse(self.srv.post('/api/route/layer_key', {'layer': 'bad'}).get('ok'))

    def test_write_endpoints_reject_foreign_origin(self):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for path, body in (('/api/providers/key', {'id': 'p1'}),
                           ('/api/jobs/archive', {'id': 'jobtest1'})):
            req = urllib.request.Request(
                f'http://127.0.0.1:{self.srv.port}{path}',
                data=json.dumps(body).encode('utf-8'),
                headers={'Content-Type': 'application/json', 'Origin': 'http://evil.example'})
            with self.assertRaises(urllib.error.HTTPError) as cm:
                opener.open(req, timeout=5)
            self.assertEqual(cm.exception.code, 403, path)


if __name__ == '__main__':
    unittest.main()
