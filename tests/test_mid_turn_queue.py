#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回合中插入消息（mid-turn queue）离线回归：转录 queued_command 解析 + 步骤边界检测。

运行：python3 -I tests/test_mid_turn_queue.py
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import server  # noqa: E402


def _dump(rows):
    return '\n'.join(json.dumps(r, ensure_ascii=False) for r in rows) + '\n'


class ProgressAfterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'sid1.jsonl'

    def tearDown(self):
        self.tmp.cleanup()

    def _progress(self, since):
        with mock.patch.object(server, '_find_session_file', lambda sid: self.path):
            return server._transcript_progress_after('sid1', since)

    def test_attachment_and_enqueue_are_not_progress(self):
        rows = [
            {'type': 'queue-operation', 'operation': 'enqueue', 'timestamp': '2026-12-21T00:00:00Z'},
            {'type': 'attachment', 'attachment': {'type': 'queued_command', 'prompt': [{'type': 'text', 'text': 'x'}],
                                                  'source_uuid': 'u1'}},
        ]
        self.path.write_text(_dump(rows), encoding='utf-8')
        base = 0
        self.assertFalse(self._progress(base))

    def test_assistant_row_is_progress(self):
        self.path.write_text(_dump([{'type': 'attachment', 'attachment': {'type': 'queued_command'}}]) + '\n', encoding='utf-8')
        base = self.path.stat().st_size
        with open(self.path, 'a', encoding='utf-8') as f:
            f.write(json.dumps({'type': 'assistant', 'message': {'role': 'assistant', 'content': []}}) + '\n')
        self.assertTrue(self._progress(base))
        self.assertFalse(self._progress(self.path.stat().st_size))

    def test_queue_remove_is_progress(self):
        base_path = _dump([{'type': 'user', 'message': {'role': 'user', 'content': 'hi'}}])
        self.path.write_text(base_path, encoding='utf-8')
        base = self.path.stat().st_size
        with open(self.path, 'a', encoding='utf-8') as f:
            f.write(json.dumps({'type': 'queue-operation', 'operation': 'remove', 'reason': 'absorbed_mid_turn'}) + '\n')
        self.assertTrue(self._progress(base))


class QueuedCommandParseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_attachment_rendered_as_user_text_with_source_uuid(self):
        path = Path(self.tmp.name) / 'sidq.jsonl'
        rows = [
            {'type': 'user', 'uuid': 'u-msg1', 'timestamp': '2026-12-21T08:00:00Z',
             'message': {'role': 'user', 'content': [{'type': 'text', 'text': '第一条'}]}},
            {'type': 'attachment', 'uuid': 'u-att', 'timestamp': '2026-12-21T08:00:05Z',
             'attachment': {'type': 'queued_command', 'source_uuid': 'u-msg2',
                            'prompt': [{'type': 'text', 'text': '中途插入的消息'}]}},
            {'type': 'assistant', 'timestamp': '2026-12-21T08:00:09Z',
             'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': '收到'}]}},
        ]
        path.write_text(_dump(rows), encoding='utf-8')
        d = server._parse_events(path)
        users = [e for e in d['events'] if e.get('role') == 'user' and e.get('kind') == 'text']
        self.assertEqual([e.get('text') for e in users], ['第一条', '中途插入的消息'])
        self.assertEqual(users[1].get('uuid'), 'u-msg2')
        self.assertEqual(users[1].get('via'), 'queued')
        self.assertEqual(d['counts'].get('user_text'), 2)


if __name__ == '__main__':
    unittest.main()
