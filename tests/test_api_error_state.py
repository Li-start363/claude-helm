#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""断网 / API Error 状态与消息渲染回归（离线）。

运行：python3 -I tests/test_api_error_state.py
"""
import json
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import server  # noqa: E402


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace('+00:00', 'Z')


class ApiErrorStateTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.p = Path(self.td.name) / 'session.jsonl'
        # 避免命中共用缓存
        server.ACTIVITY_CACHE.pop(self.p, None)
        server.DETAIL_CACHE.pop(self.p, None)

    def tearDown(self):
        server.ACTIVITY_CACHE.pop(self.p, None)
        server.DETAIL_CACHE.pop(self.p, None)
        self.td.cleanup()

    def _write(self, rows):
        self.p.write_text('\n'.join(json.dumps(x, ensure_ascii=False) for x in rows) + '\n', encoding='utf-8')

    def test_parse_events_marks_api_error_distinctly(self):
        rows = [
            {'type': 'user', 'timestamp': _iso(time.time() - 5), 'message': {'role': 'user', 'content': [{'type': 'text', 'text': 'hi'}]}},
            {'type': 'assistant', 'timestamp': _iso(time.time() - 2), 'isApiErrorMessage': True, 'error': 'server_error',
             'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': 'API Error: The response stopped arriving.'}]}},
        ]
        self._write(rows)
        res = server._parse_events(self.p)
        errs = [e for e in res['events'] if e.get('kind') == 'api_error']
        self.assertEqual(len(errs), 1)
        self.assertTrue(errs[0].get('is_error'))
        self.assertEqual(errs[0].get('error'), 'server_error')
        self.assertIn('API Error', errs[0].get('text'))
        self.assertEqual(res['counts'].get('api_error'), 1)
        # 不应被当成普通 text，防止前端只显示“正在思考”
        self.assertFalse([e for e in res['events'] if e.get('kind') == 'text' and e.get('role') == 'assistant'])

    def test_activity_api_error_and_turn_end(self):
        now = time.time()
        rows = [
            {'type': 'user', 'timestamp': _iso(now - 10), 'message': {'role': 'user', 'content': [{'type': 'text', 'text': 'hi'}]}},
            {'type': 'assistant', 'timestamp': _iso(now - 2), 'isApiErrorMessage': True,
             'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': 'API Error: 401'}]}},
            {'type': 'system', 'subtype': 'turn_duration', 'timestamp': _iso(now - 1.9)},
        ]
        self._write(rows)
        act = server._transcript_activity(self.p)
        self.assertTrue(act.get('api_error'))
        self.assertIs(act.get('turn_ended'), True)
        self.assertIn('API Error', act.get('api_error_text'))
        # 用户重新发消息后，错误标记应清除
        with open(self.p, 'a', encoding='utf-8') as f:
            f.write(json.dumps({'type': 'user', 'timestamp': _iso(now), 'message': {'role': 'user', 'content': [{'type': 'text', 'text': 'retry'}]}}) + '\n')
        act2 = server._transcript_activity(self.p)
        self.assertFalse(act2.get('api_error'))

    def test_classify_api_error_overrides_stale_busy(self):
        now = time.time()
        act = {'last_ts': _iso(now - 5), 'api_error': True, 'api_error_text': 'API Error: 401',
               'pending': [], 'pending_user': [], 'turn_ended': True}
        st, reason = server._classify_interactive('busy', act, None)
        self.assertEqual(st, 'waiting')
        self.assertIn('API 请求失败', reason)

    def test_classify_api_error_fresh_keeps_spinner_briefly(self):
        act = {'last_ts': _iso(time.time()), 'api_error': True, 'pending': [], 'pending_user': [], 'turn_ended': True}
        st, reason = server._classify_interactive('busy', act, None)
        self.assertEqual(st, 'running')

    def test_classify_stale_busy_turn_ended_without_api_error(self):
        now = time.time()
        act = {'last_ts': _iso(now - 5), 'api_error': False, 'pending': [], 'pending_user': [], 'turn_ended': True}
        st, reason = server._classify_interactive('busy', act, None)
        self.assertEqual(st, 'waiting')
        self.assertIn('回合已结束', reason)
        # 刚结束不到 2 秒仍按 running，避免状态文件更新滞后造成闪烁
        act2 = dict(act, last_ts=_iso(now))
        st2, _ = server._classify_interactive('busy', act2, None)
        self.assertEqual(st2, 'running')

    def test_parse_events_keeps_model_when_api_error(self):
        now = time.time()
        rows = [
            {'type': 'assistant', 'timestamp': _iso(now - 10), 'message': {'role': 'assistant', 'model': 'claude-x', 'content': [{'type': 'text', 'text': 'ok'}]}},
            {'type': 'assistant', 'timestamp': _iso(now - 2), 'isApiErrorMessage': True,
             'message': {'role': 'assistant', 'model': '<synthetic>', 'content': [{'type': 'text', 'text': 'API Error: timeout'}]}},
        ]
        self._write(rows)
        res = server._parse_events(self.p)
        # <synthetic> 不应覆盖真实模型
        self.assertEqual(res['session'].get('model'), 'claude-x')


if __name__ == '__main__':
    unittest.main(verbosity=2)
