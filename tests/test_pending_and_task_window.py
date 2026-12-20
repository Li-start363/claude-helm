#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""待发送队列（忙时排队 / 空闲投递 / Esc 收回）与定时任务起止时间窗的离线回归。

运行：python3 -I tests/test_pending_and_task_window.py
"""
import datetime
import json
import sys
import os
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import server  # noqa: E402


class PendingQueueTests(unittest.TestCase):
    def setUp(self):
        self._orig = (server._managed_lookup, server._live_records_for_sid,
                      server._window_busy, server._deliver_now, server._ensure_pending_loop,
                      server.PENDING_CFG)
        self._tmp = tempfile.TemporaryDirectory()
        server.PENDING_CFG = Path(self._tmp.name) / 'pending_queue.json'
        self.busy = {'v': True}
        self.calls = []
        self.deliver_res = {'ok': True, 'via': 'stdin'}
        server._managed_lookup = lambda sid: {'pid': 555} if sid == 'S1' else None
        server._live_records_for_sid = lambda sid: []
        server._window_busy = lambda sid, pid=None: self.busy['v']
        server._ensure_pending_loop = lambda: None

        def deliver(sid, pid, text, images=None, msg_uuid=None):
            self.calls.append({'sid': sid, 'pid': pid, 'text': text, 'images': images,
                               'msg_uuid': msg_uuid})
            return dict(self.deliver_res)
        server._deliver_now = deliver
        with server.PENDING_LOCK:
            server.PENDING.clear()
            server._PENDING_INFLIGHT.clear()
            server._PENDING_GATES.clear()
            server._PENDING_LOADED = False
        with server._RECENT_LOCK:
            server._RECENT_SEND_IDS.clear()
        with server.SCHED_DISPATCH_LOCK:
            server.SCHED_DISPATCH.clear()

    def tearDown(self):
        (server._managed_lookup, server._live_records_for_sid,
         server._window_busy, server._deliver_now, server._ensure_pending_loop,
         server.PENDING_CFG) = self._orig
        with server.PENDING_LOCK:
            server.PENDING.clear()
            server._PENDING_INFLIGHT.clear()
            server._PENDING_GATES.clear()
            server._PENDING_LOADED = False
        with server._RECENT_LOCK:
            server._RECENT_SEND_IDS.clear()
        with server.SCHED_DISPATCH_LOCK:
            server.SCHED_DISPATCH.clear()
        self._tmp.cleanup()

    def test_busy_queues_then_flush_delivers_in_order(self):
        r1 = server.send_to_session('S1', 'hello', pid=555)
        r2 = server.send_to_session('S1', 'world', pid=555)
        self.assertTrue(r1.get('ok') and r1.get('queued'))
        self.assertTrue(r2.get('ok') and r2.get('queued'))
        self.assertEqual(r1.get('pending_count'), 1)
        self.assertEqual(r2.get('pending_count'), 2)
        self.assertEqual([x['text'] for x in server._pending_all_pub()[0]['items']], ['hello', 'world'])
        server._pending_flush_tick()          # 忙：不投递
        self.assertEqual(self.calls, [])
        self.busy['v'] = False
        server._pending_flush_tick()          # 空下来：本轮先投递队首
        self.assertEqual([c['text'] for c in self.calls], ['hello'])
        self.assertEqual([x['text'] for x in server._pending_all_pub()[0]['items']], ['world'])
        server._pending_flush_tick()          # 门闩未解除前不连投下一条（同窗口串行）
        self.assertEqual([c['text'] for c in self.calls], ['hello'])
        self.busy['v'] = True
        server._pending_flush_tick()          # 看到窗口进入忙态 → 解除门闩
        self.busy['v'] = False
        server._pending_flush_tick()
        self.assertEqual([c['text'] for c in self.calls], ['hello', 'world'])
        self.assertEqual(server._pending_all_pub(), [])

    def test_idle_sends_directly_without_queue(self):
        self.busy['v'] = False
        r = server.send_to_session('S1', 'now', pid=555)
        self.assertTrue(r.get('ok'))
        self.assertFalse(r.get('queued'))
        self.assertEqual([c['text'] for c in self.calls], ['now'])
        self.assertEqual(server._pending_all_pub(), [])

    def test_recall_returns_text_and_images_and_clears(self):
        imgs = [{'media_type': 'image/png', 'data': 'aGVsbG8='}]
        r = server.send_to_session('S1', '带图消息', pid=555, images=imgs)
        self.assertTrue(r.get('queued'))
        rec = server._pending_recall('S1', pid=555)
        self.assertTrue(rec.get('ok'))
        self.assertEqual([x['text'] for x in rec['items']], ['带图消息'])
        self.assertEqual(rec['items'][0]['images'], imgs)
        self.assertEqual(server._pending_all_pub(), [])
        rec2 = server._pending_recall('S1', pid=555)
        self.assertEqual(rec2['items'], [])

    def test_delivery_failure_marks_error_and_stops_retrying(self):
        server.send_to_session('S1', 'x', pid=555)
        self.busy['v'] = False
        self.deliver_res = {'ok': False, 'code': 'not_running', 'error': '窗口已不在运行'}
        server._pending_flush_tick()
        items = server._pending_all_pub()[0]['items']
        self.assertEqual(items[0].get('error'), '窗口已不在运行')
        self.calls.clear()
        server._pending_flush_tick()
        self.assertEqual(self.calls, [])
        self.assertEqual(len(server._pending_all_pub()), 1)
        rec = server._pending_recall('S1', pid=555)
        self.assertEqual([x['text'] for x in rec['items']], ['x'])


    def test_idle_send_carries_message_uuid_and_returns_it(self):
        self.busy['v'] = False
        r = server.send_to_session('S1', '带 uuid', pid=555, client_msg_id='cid12345abcd')
        self.assertTrue(r.get('ok'))
        self.assertEqual(r.get('item_id'), 'cid12345abcd')
        self.assertTrue(r.get('message_uuid'))
        self.assertEqual(self.calls[0]['msg_uuid'], r.get('message_uuid'))
        # 同一 client_msg_id 再发：幂等返回，不重复投递
        r2 = server.send_to_session('S1', '带 uuid', pid=555, client_msg_id='cid12345abcd')
        self.assertTrue(r2.get('ok') and r2.get('duplicate'))
        self.assertEqual(len(self.calls), 1)

    def test_queued_send_keeps_uuid_until_flushed(self):
        r1 = server.send_to_session('S1', 'queued1', pid=555)
        self.assertTrue(r1.get('queued'))
        self.assertTrue(r1.get('message_uuid'))
        server._pending_flush_tick()
        self.assertEqual(self.calls, [])
        self.busy['v'] = False
        server._pending_flush_tick()
        self.assertEqual([c['text'] for c in self.calls], ['queued1'])
        self.assertEqual(self.calls[0]['msg_uuid'], r1.get('message_uuid'))

    def test_serial_gate_holds_next_item_until_window_moves(self):
        r1 = server.send_to_session('S1', 'a', pid=555)
        r2 = server.send_to_session('S1', 'b', pid=555)
        self.assertTrue(r1.get('queued') and r2.get('queued'))
        self.busy['v'] = False
        server._pending_flush_tick()                    # 投出 a，给 b 上门闩
        self.assertEqual([c['text'] for c in self.calls], ['a'])
        server._pending_flush_tick()                    # 门闩未解除：不投 b
        self.assertEqual([c['text'] for c in self.calls], ['a'])
        self.busy['v'] = True
        server._pending_flush_tick()                    # 看到窗口进入忙态 → 门闩解除（本轮不投）
        self.assertEqual([c['text'] for c in self.calls], ['a'])
        self.busy['v'] = False
        server._pending_flush_tick()                    # 空闲后投 b
        self.assertEqual([c['text'] for c in self.calls], ['a', 'b'])
        self.assertEqual(server._pending_all_pub(), [])

    def test_custom_task_dispatch_marks_and_clears_scheduled_label(self):
        with server.SCHED_DISPATCH_LOCK:
            server.SCHED_DISPATCH.clear()
        server._mark_scheduled_dispatch('S1', 555, '每日情报任务')
        self.assertEqual(server._scheduled_active_label('S1', 555, None, 'running'), '每日情报任务')
        # 窗口仍在忙/回合未结束：保持标签
        self.assertEqual(
            server._scheduled_active_label('S1', 555, {'turn_ended': False, 'last_ts': None}, 'waiting'),
            '每日情报任务')
        # 窗口空闲且回合已结束 → 清除提示，避免之后误标
        with server.SCHED_DISPATCH_LOCK:
            server.SCHED_DISPATCH[('S1', '555')]['ts'] = time.time() - 120
        self.assertEqual(
            server._scheduled_active_label('S1', 555, {'turn_ended': True, 'last_ts': None}, 'waiting'), '')
        self.assertEqual(server._scheduled_active_label('S1', 555, None, 'waiting'), '')


class TaskWindowTests(unittest.TestCase):
    def test_task_in_window_minute_inclusive(self):
        now = datetime.datetime(2026, 12, 20, 10, 30, 0)
        ms = int(now.timestamp() * 1000)
        self.assertTrue(server._task_in_window({}, now))
        self.assertTrue(server._task_in_window({'startAt': ms - 60000, 'endAt': ms + 60000}, now))
        self.assertTrue(server._task_in_window({'startAt': ms, 'endAt': ms}, now))
        self.assertFalse(server._task_in_window({'startAt': ms + 60000, 'endAt': ms + 120000}, now))
        self.assertFalse(server._task_in_window({'startAt': ms - 120000, 'endAt': ms - 60000}, now))

    def test_custom_task_create_validates_window(self):
        now_ms = int(datetime.datetime(2026, 12, 20, 10, 30, 0).timestamp() * 1000)
        base = {'description': 'x', 'cron': '0 * * * *', 'windowSessionId': 'missing'}
        r1 = server._custom_task_create(dict(base, startAt=now_ms))
        self.assertFalse(r1.get('ok'))
        self.assertIn('同时提供', r1.get('error'))
        r2 = server._custom_task_create(dict(base, startAt=now_ms, endAt=now_ms - 1))
        self.assertFalse(r2.get('ok'))
        self.assertIn('结束时间', r2.get('error'))
        r3 = server._custom_task_create(dict(base, startAt='bad', endAt=now_ms))
        self.assertFalse(r3.get('ok'))
        self.assertIn('格式', r3.get('error'))

    def test_custom_task_create_persists_start_end(self):
        now_ms = int(datetime.datetime(2026, 12, 20, 10, 30, 0).timestamp() * 1000)
        saved = []
        orig = (server.list_windows, server._custom_tasks_load, server._custom_tasks_save)
        wins = [{'sessionId': 'S1', 'pid': 555, 'label': 'w'}]
        server.list_windows = lambda: {'windows': wins}
        server._custom_tasks_load = lambda: []
        server._custom_tasks_save = lambda tasks: saved.extend(tasks)
        try:
            r = server._custom_task_create({
                'description': '定时测试', 'cron': '30 * * * *', 'windowSessionId': 'S1', 'windowPid': 555,
                'startAt': now_ms, 'endAt': now_ms + 86400000,
            })
        finally:
            server.list_windows, server._custom_tasks_load, server._custom_tasks_save = orig
        self.assertTrue(r.get('ok'), r)
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].get('startAt'), now_ms)
        self.assertEqual(saved[0].get('endAt'), now_ms + 86400000)

    def test_scheduler_respects_start_end_window(self):
        now = datetime.datetime(2026, 12, 20, 10, 30, 0)
        now_ms = int(now.timestamp() * 1000)
        cases = [
            ({'startAt': now_ms - 60000, 'endAt': now_ms + 60000}, 1),
            ({'startAt': now_ms + 60000, 'endAt': now_ms + 120000}, 0),
            ({'startAt': now_ms - 120000, 'endAt': now_ms - 60000}, 0),
        ]
        orig = (server._custom_tasks_load, server._custom_tasks_save, server.send_to_session)
        try:
            for extra, expect in cases:
                store = [dict({'id': 'W', 'cron': '* * * * *', 'createdAt': 1234567890, 'enabled': True,
                               'windowSessionId': 'SW', 'windowPid': 1, 'description': 'w'}, **extra)]
                calls = []
                server._custom_tasks_load = lambda s=store: [dict(x) for x in s]
                server._custom_tasks_save = lambda tasks, s=store: s.__setitem__(slice(None), [dict(x) for x in tasks])
                server.send_to_session = lambda sid, text, pid=None, calls=calls: calls.append(sid) or {'ok': True}
                server._SCHED_FIRED_MEMO.clear()
                server._custom_scheduler_tick(now)
                self.assertEqual(len(calls), expect, (extra, calls))
        finally:
            server._custom_tasks_load, server._custom_tasks_save, server.send_to_session = orig
            server._SCHED_FIRED_MEMO.clear()


class DesktopCacheTests(unittest.TestCase):
    def test_desktop_derived_fields_do_not_block_requests(self):
        """桌面授权未决时（open 会卡住）：任务/机制接口只取后台缓存，直接返回默认值不阻塞。"""
        orig = (server._start_desktop_cache, dict(server._DESKTOP_CACHE), server._DESKTOP_CACHE_STARTED)
        server._start_desktop_cache = lambda: None
        with server._DESKTOP_CACHE_LOCK:
            server._DESKTOP_CACHE.update(task_state=None, decision_exec=None, docs=None)
        try:
            t0 = time.time()
            mech = server.list_mechanisms()
            tasks = server._tasks_list()
            dt = time.time() - t0
            self.assertLess(dt, 3.0)
            self.assertIsNone(mech.get('task_state'))
            self.assertEqual(mech.get('docs'), [])
            self.assertIsNone(mech.get('decision_exec'))
            self.assertIsNone(tasks.get('task_state'))
            self.assertTrue(tasks.get('tasks'))
        finally:
            server._start_desktop_cache = orig[0]
            with server._DESKTOP_CACHE_LOCK:
                server._DESKTOP_CACHE.clear()
                server._DESKTOP_CACHE.update(orig[1])
            server._DESKTOP_CACHE_STARTED = orig[2]


class ScheduledLabelTests(unittest.TestCase):
    def tearDown(self):
        with server.SCHED_DISPATCH_LOCK:
            server.SCHED_DISPATCH.clear()

    def test_transcript_activity_turn_ended_and_last_user_text(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 's.jsonl'
            rows = [
                {'type': 'user', 'timestamp': '2026-12-20T00:00:00Z', 'uuid': 'u1',
                 'message': {'role': 'user', 'content': [{'type': 'text', 'text': '执行每日情报任务：先读 docs'}]}},
                {'type': 'assistant', 'timestamp': '2026-12-20T00:00:05Z',
                 'message': {'role': 'assistant', 'model': 'm', 'content': [{'type': 'text', 'text': '好的'}]}},
            ]
            p.write_text('\n'.join(json.dumps(x, ensure_ascii=False) for x in rows) + '\n', encoding='utf-8')
            act = server._transcript_activity(p)
            self.assertIs(act.get('turn_ended'), False)
            self.assertIn('执行每日情报任务', act.get('last_user_text') or '')
            with open(p, 'a', encoding='utf-8') as f:
                f.write(json.dumps({'type': 'system', 'subtype': 'stop_hook_summary',
                                    'timestamp': '2026-12-20T00:00:06Z'}) + '\n')
            act2 = server._transcript_activity(p)
            self.assertIs(act2.get('turn_ended'), True)

    def test_native_scheduled_task_prompt_match(self):
        now = time.time()
        tasks = [{'id': 't1', 'createdBySessionId': 'S9', 'createdByPid': 999, 'cron': '37 8 * * *',
                  'prompt': '执行每日情报任务：先读 `规则库/每日情报任务_v1.md`',
                  'lastFiredAt': int(now * 1000)}]
        orig = server._native_scheduled_tasks
        server._native_scheduled_tasks = lambda: tasks
        try:
            iso = datetime.datetime.fromtimestamp(now - 30, datetime.timezone.utc).isoformat().replace('+00:00', 'Z')
            act = {'turn_ended': False,
                   'last_user_text': '执行每日情报任务：先读 `规则库/每日情报任务_v1.md` 按流程执行',
                   'last_user_ts': iso, 'last_ts': iso}
            lbl = server._scheduled_active_label('S9', 999, act, 'waiting')
            self.assertTrue(lbl.startswith('执行每日情报任务'), lbl)
            act2 = dict(act, last_user_text='普通聊天消息')
            self.assertEqual(server._scheduled_active_label('S9', 999, act2, 'waiting'), '')
            self.assertEqual(server._scheduled_active_label('S_OTHER', 123, act, 'waiting'), '')
        finally:
            server._native_scheduled_tasks = orig


if __name__ == '__main__':
    unittest.main(verbosity=2)
