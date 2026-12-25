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
from unittest import mock
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import server  # noqa: E402


class PendingQueueTests(unittest.TestCase):
    def setUp(self):
        self._orig = (server._managed_lookup, server._live_records_for_sid,
                      server._window_busy, server._deliver_now, server._ensure_pending_loop,
                      server.PENDING_CFG, server._transcript_progress_after, server._find_session_file)
        self.progress = {'v': False}
        server._transcript_progress_after = lambda sid, since: self.progress['v']
        server._find_session_file = lambda sid: None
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
         server.PENDING_CFG, server._transcript_progress_after, server._find_session_file) = self._orig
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
        server._pending_flush_tick()          # 忙且本步尚未推进：不投递
        self.assertEqual(self.calls, [])
        self.progress['v'] = True             # 回合中某一步完成（步骤边界）→ 自动插队首
        server._pending_flush_tick()
        self.assertEqual([c['text'] for c in self.calls], ['hello'])
        self.assertEqual([x['text'] for x in server._pending_all_pub()[0]['items']], ['world'])
        self.progress['v'] = False
        time.sleep(0.27)
        server._pending_flush_tick()          # 门闩未见到下一个边界：不连投下一条
        self.assertEqual([c['text'] for c in self.calls], ['hello'])
        self.progress['v'] = True
        server._pending_flush_tick()          # 下一个步骤边界 → 投 world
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
        self.progress['v'] = True             # 步骤边界到了 → 投出
        server._pending_flush_tick()
        self.assertEqual([c['text'] for c in self.calls], ['queued1'])
        self.assertEqual(self.calls[0]['msg_uuid'], r1.get('message_uuid'))

    def test_flush_one_sends_only_head_even_when_busy(self):
        server.send_to_session('S1', 'a', pid=555)
        server.send_to_session('S1', 'b', pid=555)
        r = server._pending_flush_one('S1', 555)
        self.assertTrue(r.get('ok'))
        self.assertEqual([c['text'] for c in self.calls], ['a'])
        self.assertEqual([x['text'] for x in r.get('pending') or []], ['b'])
        r2 = server._pending_flush_one('S1', 555)
        self.assertTrue(r2.get('ok'))
        self.assertEqual([c['text'] for c in self.calls], ['a', 'b'])
        self.assertEqual(r2.get('pending'), [])
        r3 = server._pending_flush_one('S1', 555)
        self.assertTrue(r3.get('ok'))
        self.assertIsNone(r3.get('sent'))

    def test_serial_gate_holds_next_item_until_window_moves(self):
        r1 = server.send_to_session('S1', 'a', pid=555)
        r2 = server.send_to_session('S1', 'b', pid=555)
        self.assertTrue(r1.get('queued') and r2.get('queued'))
        self.busy['v'] = False
        server._pending_flush_tick()                    # 空闲：投出 a，给 b 上门闩
        self.assertEqual([c['text'] for c in self.calls], ['a'])
        time.sleep(0.27)
        self.busy['v'] = True
        server._pending_flush_tick()                    # 回合中且无新边界：门闩保持，不投 b
        self.assertEqual([c['text'] for c in self.calls], ['a'])
        self.progress['v'] = True
        server._pending_flush_tick()                    # 步骤推进 → 放行 b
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

    def test_custom_dispatch_clears_immediately_after_seen_active_end(self):
        # 已看到任务在跑（running）后，回合结束即清标：短任务不必等 45 秒才消失
        with server.SCHED_DISPATCH_LOCK:
            server.SCHED_DISPATCH.clear()
        server._mark_scheduled_dispatch('S2', 777, '短任务')
        self.assertEqual(
            server._scheduled_active_label('S2', 777, {'turn_ended': False, 'last_ts': None}, 'running'),
            '短任务')
        with server.SCHED_DISPATCH_LOCK:
            server.SCHED_DISPATCH[('S2', '777')]['ts'] = time.time() - 20   # 距派发 20s（<45s 旧阈值）
        self.assertEqual(
            server._scheduled_active_label('S2', 777, {'turn_ended': True, 'last_ts': None}, 'waiting'), '')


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
                server.send_to_session = lambda sid, text, pid=None, calls=calls, **kw: calls.append(sid) or {'ok': True}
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
            with tempfile.TemporaryDirectory() as _td:
                _tp = Path(_td) / 'scheduled_tasks.json'
                _tp.write_text(json.dumps({'tasks': [{'id': 't1', 'prompt': '缓存隔离测试任务', 'cron': '0 9 * * *', 'createdAt': 1700000000}]}, ensure_ascii=False), encoding='utf-8')
                with mock.patch.object(server, '_native_tasks_path', lambda: _tp):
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

    def test_schedule_wakeup_meta_marks_window_as_scheduled(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 's.jsonl'
            rows = [
                {'type': 'user', 'timestamp': '2026-12-20T00:00:00Z', 'uuid': 'u1',
                 'message': {'role': 'user', 'content': [{'type': 'text', 'text': '普通聊天消息'}]}},
                {'type': 'assistant', 'timestamp': '2026-12-20T00:00:05Z',
                 'message': {'role': 'assistant', 'model': 'm', 'content': [{'type': 'text', 'text': '好的'}]}},
                {'type': 'user', 'timestamp': '2026-12-20T00:10:00Z', 'uuid': 'u2',
                 'isMeta': True, 'wakeupSource': 'schedule_wakeup', 'promptSource': 'system',
                 'message': {'role': 'user', 'content': '【夜班定时任务】先读状态文件再推进一步'}},
                {'type': 'assistant', 'timestamp': '2026-12-20T00:10:05Z',
                 'message': {'role': 'assistant', 'model': 'm', 'content': [{'type': 'text', 'text': '正在推进'}]}},
            ]
            p.write_text('\n'.join(json.dumps(x, ensure_ascii=False) for x in rows) + '\n', encoding='utf-8')
            with server._SCHED_TURN_LOCK:
                server._TURN_ORIGIN_CACHE.pop(str(p), None)
            act = server._transcript_activity(p)
            self.assertIn('夜班定时任务', act.get('sched_text') or '')
            self.assertIn('普通聊天消息', act.get('last_user_text') or '')
            self.assertIs(act.get('turn_ended'), False)
            lbl = server._scheduled_active_label('SX', 1, act, 'running')
            self.assertTrue(lbl, '定时任务唤醒期间窗口应标为定时任务')
            self.assertEqual(server._scheduled_active_label('SX', 1, act, 'waiting'), '')
            # 真人随后发消息 → 不再是定时任务
            with open(p, 'a', encoding='utf-8') as f:
                f.write(json.dumps({'type': 'user', 'timestamp': '2026-12-20T00:11:00Z', 'uuid': 'u3',
                                    'message': {'role': 'user', 'content': [{'type': 'text', 'text': '我发的新消息'}]}},
                                   ensure_ascii=False) + '\n')
            act2 = server._transcript_activity(p)
            self.assertEqual(act2.get('sched_text') or '', '')
            self.assertEqual(server._scheduled_active_label('SX', 1, act2, 'running'), '')
            # 回合结束 → 空闲窗口不标定时任务
            with open(p, 'a', encoding='utf-8') as f:
                f.write(json.dumps({'type': 'system', 'subtype': 'stop_hook_summary',
                                    'timestamp': '2026-12-20T00:11:05Z'}) + '\n')
            act3 = server._transcript_activity(p)
            self.assertIs(act3.get('turn_ended'), True)
            self.assertEqual(server._scheduled_active_label('SX', 1, act3, 'waiting'), '')

    def test_schedule_wakeup_found_beyond_tail_window(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'long.jsonl'
            rows = [
                {'type': 'user', 'timestamp': '2026-12-20T00:00:00Z', 'uuid': 'u1',
                 'message': {'role': 'user', 'content': [{'type': 'text', 'text': '开始夜班'}]}},
                {'type': 'assistant', 'timestamp': '2026-12-20T00:00:05Z',
                 'message': {'role': 'assistant', 'model': 'm', 'content': [{'type': 'text', 'text': '收到'}]}},
                {'type': 'user', 'timestamp': '2026-12-20T00:10:00Z', 'uuid': 'u2',
                 'isMeta': True, 'wakeupSource': 'schedule_wakeup', 'promptSource': 'system',
                 'message': {'role': 'user', 'content': '【夜班定时任务】先读状态文件再推进一步'}},
                {'type': 'assistant', 'timestamp': '2026-12-20T00:10:05Z',
                 'message': {'role': 'assistant', 'model': 'm', 'content': [{'type': 'tool_use', 'id': 't1', 'name': 'Bash', 'input': {}}]}},
            ]
            with open(p, 'w', encoding='utf-8') as f:
                for x in rows:
                    f.write(json.dumps(x, ensure_ascii=False) + '\n')
                for i in range(220):   # 约 550KB 工具结果，把唤醒消息挤出 256KB 尾部窗口
                    f.write(json.dumps({'type': 'user', 'timestamp': '2026-12-20T00:11:00Z',
                                        'message': {'role': 'user', 'content': [
                                            {'type': 'tool_result', 'tool_use_id': 't1',
                                             'content': 'x' * 2500}]}}, ensure_ascii=False) + '\n')
            self.assertGreater(p.stat().st_size, 262144 * 2)
            with server._SCHED_TURN_LOCK:
                server._TURN_ORIGIN_CACHE.pop(str(p), None)
            act = server._transcript_activity(p)
            self.assertEqual(act.get('last_user_text'), '')
            self.assertIn('夜班定时任务', act.get('sched_text') or '')
            self.assertTrue(server._scheduled_active_label('SX', 1, act, 'running'))
            self.assertEqual(server._scheduled_active_label('SX', 1, act, 'waiting'), '')


class BoundScheduledTasksTests(unittest.TestCase):
    def test_bound_scheduled_tasks_native_and_custom(self):
        native = [
            {'id': 't1', 'createdBySessionId': 'S1', 'createdByPid': 100, 'cron': '3,13,23,33,43,53 * * * *',
             'prompt': '【定时任务·双线论文2·2小时】读状态文件', 'createdInProject': '/proj'},
            {'id': 't2', 'createdBySessionId': 'OLD', 'createdByPid': 9, 'cron': '37 8 * * *',
             'prompt': '执行每日情报任务', 'createdInProject': '/proj'},
            {'id': 't3', 'createdBySessionId': 'X', 'createdByPid': 7, 'cron': '0 9 * * *',
             'prompt': '别的项目任务', 'createdInProject': '/other'},
        ]
        custom = [
            {'id': 'c1', 'title': '自定义任务', 'description': 'desc', 'cron': '*/5 * * * *',
             'windowSessionId': 'S1', 'windowPid': 100, 'enabled': True},
            {'id': 'c2', 'title': '停用任务', 'description': 'desc', 'cron': '* * * * *',
             'windowSessionId': 'S1', 'windowPid': 100, 'enabled': False},
        ]
        orig = (server._native_scheduled_tasks, server._custom_tasks_load, server._load_task_titles)
        server._native_scheduled_tasks = lambda: native
        server._custom_tasks_load = lambda: custom
        server._load_task_titles = lambda: {'t1': '双线论文2'}
        try:
            out = server._bound_scheduled_tasks('S1', 100, '/proj')
            ids = [x['id'] for x in out]
            self.assertEqual(set(ids), {'t1', 't2', 'c1'})
            self.assertNotIn('t3', ids)
            self.assertNotIn('c2', ids)
            d = {x['id']: x for x in out}
            self.assertTrue(d['t1']['direct'])
            self.assertEqual(d['t1']['label'], '双线论文2')
            self.assertEqual(d['t1']['kind_label'], '定时任务')
            self.assertFalse(d['t2']['direct'])
            self.assertEqual(d['t2']['kind_label'], '每日任务')
            self.assertEqual(d['c1']['source'], 'custom')
            self.assertEqual(out[0]['id'], 't1')
        finally:
            (server._native_scheduled_tasks, server._custom_tasks_load,
             server._load_task_titles) = orig

    def test_pid_reuse_guard_does_not_direct_bind_conflicting_session(self):
        native = [{'id': 't1', 'createdBySessionId': 'OTHER', 'createdByPid': 100,
                   'cron': '0 9 * * *', 'prompt': '别的会话任务', 'createdInProject': '/proj'}]
        orig = (server._native_scheduled_tasks, server._custom_tasks_load, server._load_task_titles)
        server._native_scheduled_tasks = lambda: native
        server._custom_tasks_load = lambda: []
        server._load_task_titles = lambda: {}
        try:
            out = server._bound_scheduled_tasks('S1', 100, '/other')
            self.assertEqual(out, [])
            # 同项目内仍作为项目关联出现，但 direct=False
            out2 = server._bound_scheduled_tasks('S1', 100, '/proj')
            self.assertEqual(len(out2), 1)
            self.assertFalse(out2[0]['direct'])
            self.assertFalse(server._native_task_in_scope(native[0], 'S1', '100'))
        finally:
            (server._native_scheduled_tasks, server._custom_tasks_load,
             server._load_task_titles) = orig

    def test_manual_scheduled_summary_direct_only_and_deadlines(self):
        native = [
            {'id': 't1', 'createdBySessionId': 'S1', 'createdByPid': 100, 'cron': '3,13,23,33,43,53 * * * *',
             'prompt': '【定时任务·双线论文2】硬停=2026-12-23 00:00 CST，D−R=2026-12-22 23:45 CST，按状态文件推进',
             'lastFiredAt': 1797950030000, 'createdAt': 1797948204000, 'maxAgeMs': 86400000},
            {'id': 't2', 'createdBySessionId': 'OTHER', 'createdByPid': 9, 'cron': '37 8 * * *',
             'prompt': '项目内别的任务', 'createdInProject': '/proj'},
        ]
        orig = (server._native_scheduled_tasks, server._load_task_titles, server._custom_tasks_load)
        server._native_scheduled_tasks = lambda: native
        server._load_task_titles = lambda: {'t1': '双线论文2'}
        server._custom_tasks_load = lambda: []
        try:
            sm = server._manual_scheduled_summary('S1', 100, '/proj')
            self.assertIn('任务ID=t1', sm)
            self.assertIn('双线论文2', sm)
            self.assertIn('D−R=2026-12-22 23:45', sm)
            self.assertIn('硬停=2026-12-23 00:00', sm)
            self.assertIn('不重复投递', sm)
            self.assertIn('不删除或重建 cron', sm)
            self.assertNotIn('t2', sm)
            self.assertNotIn('项目内别的任务', sm)
            self.assertLessEqual(len(sm), 1200)
            self.assertEqual(server._manual_scheduled_summary('S_NONE', 1, '/x'), '')
        finally:
            (server._native_scheduled_tasks, server._load_task_titles,
             server._custom_tasks_load) = orig

    def test_manual_scheduled_summary_over_limit_is_explicit(self):
        many = [{'id': 't%d' % i, 'createdBySessionId': 'S1', 'createdByPid': 100,
                 'cron': '0 9 * * *', 'prompt': '任务%02d ' % i + '很长说明' * 60} for i in range(20)]
        orig = (server._native_scheduled_tasks, server._load_task_titles, server._custom_tasks_load)
        server._native_scheduled_tasks = lambda: many
        server._load_task_titles = lambda: {}
        server._custom_tasks_load = lambda: []
        try:
            sm = server._manual_scheduled_summary('S1', 100, '/proj')
            self.assertIn('未展开', sm)
            self.assertLessEqual(len(sm), 1200)
        finally:
            (server._native_scheduled_tasks, server._load_task_titles,
             server._custom_tasks_load) = orig

    def test_bound_scheduled_tasks_survives_native_read_failure(self):
        orig_n, orig_c = server._native_scheduled_tasks, server._custom_tasks_load
        server._native_scheduled_tasks = lambda: (_ for _ in ()).throw(RuntimeError('boom'))
        server._custom_tasks_load = lambda: []
        try:
            self.assertEqual(server._bound_scheduled_tasks('S1', 100, '/proj'), [])
        finally:
            server._native_scheduled_tasks, server._custom_tasks_load = orig_n, orig_c


class ContinuationTruncationTests(unittest.TestCase):
    def _run(self, fake):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / 'S1.jsonl'
            f.write_text('{}\n', encoding='utf-8')
            orig = (server._find_session_file, server._parse_events,
                    server._llm_anthropic_call, server.list_windows)
            server._find_session_file = lambda sid: f
            server._parse_events = lambda path: {
                'events': [{'kind': 'text', 'role': 'user', 'text': '继续任务'}],
                'session': {'cwd': td, 'title': 't'}}
            server._llm_anthropic_call = fake
            server.list_windows = lambda: {'windows': []}
            try:
                return server._session_continuation('S1')
            finally:
                (server._find_session_file, server._parse_events,
                 server._llm_anthropic_call, server.list_windows) = orig

    def test_truncated_first_call_retries_with_larger_budget(self):
        calls = []

        def fake(messages, max_tokens=1200, timeout=60):
            calls.append(max_tokens)
            if max_tokens == 4000:
                return {'ok': True, 'text': '前半段被截', 'model': 'm', 'stop_reason': 'max_tokens'}
            return {'ok': True, 'text': '完整的提示词正文。', 'model': 'm', 'stop_reason': 'end_turn'}
        r = self._run(fake)
        self.assertTrue(r.get('ok'))
        self.assertEqual(r.get('source'), 'model')
        self.assertEqual(r.get('prompt'), '完整的提示词正文。')
        self.assertEqual(calls, [4000, 8000])

    def test_still_truncated_marks_warning_and_not_auto_source(self):
        def fake(messages, max_tokens=1200, timeout=60):
            txt = '短截断' if max_tokens == 4000 else '更长但仍被截断的正文'
            return {'ok': True, 'text': txt, 'model': 'm', 'stop_reason': 'max_tokens'}
        r = self._run(fake)
        self.assertEqual(r.get('source'), 'model_truncated')
        self.assertTrue(r.get('truncated'))
        self.assertTrue(r.get('warning'))
        self.assertIn('更长', r.get('prompt'))


    def test_unknown_or_missing_stop_reason_marks_unverified(self):
        for sr in ('', 'tool_use', 'weird_reason', None):
            def fake(messages, max_tokens=1200, timeout=60, _sr=sr):
                return {'ok': True, 'text': '一段正文', 'model': 'm', 'stop_reason': _sr}
            r = self._run(fake)
            self.assertEqual(r.get('source'), 'model_unverified', sr)
            self.assertTrue(r.get('unverified'))
            self.assertTrue(r.get('warning'))

    def test_empty_text_with_upgrade_retries(self):
        calls = []
        def fake(messages, max_tokens=1200, timeout=60):
            calls.append(max_tokens)
            if max_tokens == 4000:
                return {'ok': True, 'text': '', 'model': 'm', 'stop_reason': 'max_tokens'}
            return {'ok': True, 'text': '完整正文。', 'model': 'm', 'stop_reason': 'end_turn'}
        r = self._run(fake)
        self.assertEqual(r.get('source'), 'model')
        self.assertEqual(r.get('prompt'), '完整正文。')
        self.assertEqual(calls, [4000, 8000])

    def test_manual_include_sched_appends_summary_once(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / 'S1.jsonl'
            f.write_text('{}\n', encoding='utf-8')
            native = [{'id': 't1', 'createdBySessionId': 'S1', 'createdByPid': 100,
                       'cron': '0 9 * * *', 'prompt': 'D−R=2026-12-22 23:45 CST，硬停=2026-12-23 00:00 CST'}]
            orig = (server._find_session_file, server._parse_events, server._llm_anthropic_call,
                    server.list_windows, server._native_scheduled_tasks, server._load_task_titles,
                    server._custom_tasks_load)
            server._find_session_file = lambda sid: f
            server._parse_events = lambda path: {'events': [{'kind': 'text', 'role': 'user', 'text': '任务'}],
                                                 'session': {'cwd': td, 'title': 't'}}
            server._llm_anthropic_call = lambda messages, max_tokens=1200, timeout=60: {
                'ok': True, 'text': '请接续原任务。', 'model': 'm', 'stop_reason': 'end_turn'}
            server.list_windows = lambda: {'windows': [{'sessionId': 'S1', 'pid': 100, 'cwd': td}]}
            server._native_scheduled_tasks = lambda: native
            server._load_task_titles = lambda: {}
            server._custom_tasks_load = lambda: []
            try:
                r1 = server._session_continuation('S1', include_sched=True)
                self.assertIn('请接续原任务。', r1['prompt'])
                self.assertEqual(r1['prompt'].count('【定时任务接续约束'), 1)
                self.assertIn('D−R=2026-12-22 23:45', r1['prompt'])
                r2 = server._session_continuation('S1', include_sched=False)
                self.assertNotIn('【定时任务接续约束', r2['prompt'])
            finally:
                (server._find_session_file, server._parse_events, server._llm_anthropic_call,
                 server.list_windows, server._native_scheduled_tasks, server._load_task_titles,
                 server._custom_tasks_load) = orig


class CustomTaskKindTests(unittest.TestCase):
    def setUp(self):
        self._orig = (server.list_windows, server._custom_tasks_load, server._custom_tasks_save,
                      server.send_to_session, server._task_mechanism_text,
                      server.HOME, server.CUSTOM_TASKS, server.TASK_TITLES_CFG)
        self._tmp = tempfile.TemporaryDirectory()
        td = Path(self._tmp.name)
        server.HOME = td
        server.CUSTOM_TASKS = td / 'custom_tasks.json'
        server.TASK_TITLES_CFG = td / 'task_titles.json'
        self.store = []
        wins = [{'sessionId': 'S1', 'pid': 555, 'label': 'w'}]
        server.list_windows = lambda: {'windows': wins}
        server._custom_tasks_load = lambda: [dict(x) for x in self.store]
        server._custom_tasks_save = lambda tasks: self.store.__setitem__(slice(None), [dict(x) for x in tasks])
        self.sent = []
        server.send_to_session = lambda sid, text, pid=None, **kw: (self.sent.append((sid, text, pid)) or {'ok': True})
        self._real_mech_text = server._task_mechanism_text
        server._task_mechanism_text = lambda: '[[MECH-TEST]]'
        server._SCHED_FIRED_MEMO.clear()

    def tearDown(self):
        (server.list_windows, server._custom_tasks_load, server._custom_tasks_save,
         server.send_to_session, server._task_mechanism_text,
         server.HOME, server.CUSTOM_TASKS, server.TASK_TITLES_CFG) = self._orig
        server._SCHED_FIRED_MEMO.clear()
        self._tmp.cleanup()

    def _base(self, **kw):
        d = {'description': '做点事', 'windowSessionId': 'S1', 'windowPid': 555}
        d.update(kw)
        return d

    def test_kinds_daily_weekly_cron_and_inject_mechanism(self):
        t0 = 1797705000000
        r = server._custom_task_create(self._base(kind='once', startAt=t0, endAt=t0 + 3600000, inject_mechanism=True))
        self.assertTrue(r.get('ok'), r)
        self.assertEqual(r['composed'].count('[[MECH-TEST]]'), 1)
        t = self.store[-1]
        self.assertEqual((t['kind'], t['cron'], t['startAt'], t['endAt'], t['inject_mechanism']),
                         ('once', '', t0, t0 + 3600000, True))

        r = server._custom_task_create(self._base(kind='daily', time='08:37', inject_mechanism=False))
        self.assertTrue(r.get('ok'), r)
        self.assertNotIn('[[MECH-TEST]]', r['composed'])
        t = self.store[-1]
        self.assertEqual((t['kind'], t['cron'], t['time'], t['startAt'], t['endAt']), ('daily', '37 8 * * *', '08:37', None, None))

        r = server._custom_task_create(self._base(kind='weekly', weekday=5, time='18:07'))
        self.assertTrue(r.get('ok'), r)
        t = self.store[-1]
        self.assertEqual((t['kind'], t['cron'], t['weekday'], t['time']), ('weekly', '7 18 * * 5', 5, '18:07'))

        self.assertFalse(server._custom_task_create(self._base(kind='daily', time='25:00')).get('ok'))
        self.assertFalse(server._custom_task_create(self._base(kind='weekly', weekday=9, time='09:00')).get('ok'))
        self.assertFalse(server._custom_task_create(self._base(kind='once', startAt=t0, endAt=t0 - 1)).get('ok'))

    def test_once_fires_once_in_window_and_expires(self):
        now = datetime.datetime(2026, 12, 20, 10, 30, 0)
        ms = int(now.timestamp() * 1000)
        server._custom_task_create(self._base(kind='once', startAt=ms - 60000, endAt=ms + 3600000))
        server._custom_scheduler_tick(now)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.store, [], '一次性任务触发成功后自动移出活动列表')
        arch = server._task_archive_load()
        self.assertEqual(len(arch), 1)
        self.assertEqual((arch[0]['source'], arch[0]['kind']), ('custom', 'once'))
        self.assertTrue(arch[0]['task'].get('onceFired'))
        server._custom_scheduler_tick(now + datetime.timedelta(minutes=1))
        self.assertEqual(len(self.sent), 1, '一次性任务不得重复触发')
        # 窗口之外不触发
        self.store.clear(); self.sent.clear()
        server._custom_task_create(self._base(kind='once', startAt=ms + 600000, endAt=ms + 1200000))
        server._custom_scheduler_tick(now)
        self.assertEqual(len(self.sent), 0)
        self.assertEqual(len(self.store), 1, '未到窗口的一次性任务保留在活动列表')
        # 单次失败可在窗口内重试；成功后归档
        self.store.clear(); self.sent.clear()
        arch_before = len(server._task_archive_load())
        msgs = iter([{'ok': False, 'error': '窗口已不在运行'}, {'ok': True}])
        orig_send = server.send_to_session
        server.send_to_session = lambda sid, text, pid=None, **kw: (self.sent.append(text) or next(msgs))
        try:
            server._custom_task_create(self._base(kind='once', startAt=ms - 60000, endAt=ms + 3600000))
            server._custom_scheduler_tick(now)
            self.assertEqual(len(self.sent), 1)
            self.assertEqual(self.store[-1]['lastResult'], 'error')
            self.assertEqual(len(server._task_archive_load()), arch_before, '失败不归档')
            server._custom_scheduler_tick(now + datetime.timedelta(minutes=1))
            self.assertEqual(len(self.sent), 2)
            self.assertEqual(self.store, [])
            self.assertEqual(len(server._task_archive_load()), arch_before + 1)
            server._custom_scheduler_tick(now + datetime.timedelta(minutes=2))
            self.assertEqual(len(self.sent), 2)
        finally:
            server.send_to_session = orig_send

    def test_archive_auto_deleted_after_24h(self):
        now = datetime.datetime(2026, 12, 20, 10, 30, 0)
        ms = int(now.timestamp() * 1000)
        server._custom_task_create(self._base(kind='once', startAt=ms - 60000, endAt=ms + 3600000))
        server._custom_scheduler_tick(now)
        arch = server._task_archive_load()
        self.assertEqual(len(arch), 1)
        at = float(arch[0]['archivedAt'])
        self.assertEqual(len(server._task_archive_purge(now=at + 23 * 3600)), 1)
        self.assertEqual(server._task_archive_purge(now=at + server.TASK_ARCHIVE_TTL + 1), [])
        self.assertEqual(server._task_archive_load(), [])

    def test_manual_run_does_not_consume_once_window(self):
        now = datetime.datetime(2026, 12, 20, 10, 30, 0)
        ms = int(now.timestamp() * 1000)
        server._custom_task_create(self._base(kind='once', startAt=ms - 60000, endAt=ms + 3600000))
        tid = self.store[-1]['id']
        r = server._custom_task_run(tid)
        self.assertTrue(r.get('ok'), r)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(len(self.store), 1, '手动立即执行不消耗一次性调度')
        server._custom_scheduler_tick(now)
        self.assertEqual(len(self.sent), 2, '手动立即执行不消耗一次性调度')
        self.assertEqual(self.store, [], '调度器触发后才归档')
        server._custom_scheduler_tick(now + datetime.timedelta(minutes=1))
        self.assertEqual(len(self.sent), 2)

    def test_daily_and_weekly_scheduler(self):
        t = datetime.datetime(2026, 12, 20, 10, 30, 0)   # 周日
        server._custom_task_create(self._base(kind='daily', time='10:30'))
        server._custom_scheduler_tick(t)
        self.assertEqual(len(self.sent), 1)
        server._custom_scheduler_tick(t)
        self.assertEqual(len(self.sent), 1)
        server._custom_scheduler_tick(t + datetime.timedelta(minutes=1))
        self.assertEqual(len(self.sent), 1, '每天任务只在到点那一分钟触发')
        self.store.clear(); self.sent.clear()
        server._custom_task_create(self._base(kind='weekly', weekday=0, time='10:30'))  # 0=周日
        server._custom_scheduler_tick(t + datetime.timedelta(days=1))   # 周一：不触发
        self.assertEqual(len(self.sent), 0)
        server._custom_scheduler_tick(t + datetime.timedelta(days=7))   # 下周日：触发
        self.assertEqual(len(self.sent), 1)

    def test_mechanism_text_is_generic_without_gpt_roles(self):
        txt = self._real_mech_text()
        self.assertTrue(txt and ('自行推进' in txt or '任务状态文件' in txt))
        self.assertNotIn('GPT', txt)
        self.assertNotIn('gpt', txt.lower())
        self.assertNotIn('Codex', txt)


class TaskEditDeleteTests(unittest.TestCase):
    def setUp(self):
        self._orig_home = server.HOME
        self._orig_custom = server.CUSTOM_TASKS
        self._orig_titles = server.TASK_TITLES_CFG
        self._tmp = tempfile.TemporaryDirectory()
        td = Path(self._tmp.name)
        server.HOME = td
        server.CUSTOM_TASKS = td / 'custom_tasks.json'
        server.TASK_TITLES_CFG = td / 'task_titles.json'
        (td / '.claude').mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        server.HOME = self._orig_home
        server.CUSTOM_TASKS = self._orig_custom
        server.TASK_TITLES_CFG = self._orig_titles
        self._tmp.cleanup()

    def test_native_task_update_and_delete_with_snapshots(self):
        p = server.HOME / '.claude' / 'scheduled_tasks.json'
        p.write_text(json.dumps({'tasks': [
            {'id': 'n1', 'cron': '37 8 * * *', 'prompt': '旧内容', 'recurring': True, 'lastFiredAt': 123},
            {'id': 'n2', 'cron': '0 9 * * 1', 'prompt': '另一个', 'recurring': True},
        ]}, ensure_ascii=False), encoding='utf-8')
        r = server._native_task_update({'id': 'n1', 'prompt': '新内容：按步骤执行', 'title': '我的每日情报'})
        self.assertTrue(r.get('ok'), r)
        self.assertTrue(r.get('backup') and Path(r['backup']).is_file())
        d = json.loads(p.read_text(encoding='utf-8'))
        self.assertEqual(d['tasks'][0]['prompt'], '新内容：按步骤执行')
        self.assertEqual(d['tasks'][0]['cron'], '37 8 * * *')
        self.assertEqual(d['tasks'][0]['lastFiredAt'], 123)
        self.assertEqual(len(d['tasks']), 2)
        self.assertEqual(server._load_task_titles().get('n1'), '我的每日情报')
        # 列表输出带类型标记（每日/每周）与编辑后的标题
        orig_lw, orig_dc, orig_ct = server.list_windows, server._desktop_cached, server._custom_tasks_load
        server.list_windows = lambda: {'windows': []}
        server._desktop_cached = lambda *a, **k: None
        server._custom_tasks_load = lambda: []
        try:
            lst = server._tasks_list()
        finally:
            server.list_windows, server._desktop_cached, server._custom_tasks_load = orig_lw, orig_dc, orig_ct
        t1 = next(x for x in lst['tasks'] if x['id'] == 'n1')
        t2 = next(x for x in lst['tasks'] if x['id'] == 'n2')
        self.assertEqual((t1['kind'], t1['kind_label'], t1['title']), ('daily', '每日任务', '我的每日情报'))
        self.assertEqual((t2['kind'], t2['kind_label']), ('weekly', '每周任务'))
        # 仅改标题也应成功；空标题清掉覆盖
        r_t = server._native_task_update({'id': 'n1', 'prompt': '新内容：按步骤执行', 'title': '改过的标题'})
        self.assertTrue(r_t.get('ok'))
        self.assertEqual(server._load_task_titles().get('n1'), '改过的标题')
        r_t2 = server._native_task_update({'id': 'n1', 'prompt': '新内容：按步骤执行', 'title': ''})
        self.assertTrue(r_t2.get('ok'))
        self.assertNotIn('n1', server._load_task_titles())
        # 空内容拒绝
        self.assertFalse(server._native_task_update({'id': 'n1', 'prompt': '   '}).get('ok'))
        self.assertFalse(server._native_task_update({'id': 'missing', 'prompt': 'x'}).get('ok'))
        # 删除 n1（二次确认由前端 confirm；后端按 id 删除并快照）
        r_set = server._native_task_update({'id': 'n1', 'prompt': '新内容：按步骤执行', 'title': '将被删的标题'})
        self.assertTrue(r_set.get('ok'), r_set)
        self.assertIn('n1', server._load_task_titles())
        r2 = server._native_task_delete({'id': 'n1'})
        self.assertTrue(r2.get('ok'), r2)
        self.assertTrue(r2.get('backup') and Path(r2['backup']).is_file())
        d2 = json.loads(p.read_text(encoding='utf-8'))
        self.assertEqual([x['id'] for x in d2['tasks']], ['n2'])
        self.assertNotIn('n1', server._load_task_titles())
        self.assertFalse(server._native_task_delete({'id': 'n1'}).get('ok'))

    def test_native_one_shot_archived_then_purged_after_24h(self):
        now = time.time()
        p = server.HOME / '.claude' / 'scheduled_tasks.json'
        p.write_text(json.dumps({'tasks': [
            {'id': 'n-once', 'cron': '0 9 21 12 *', 'prompt': '一次性任务内容',
             'recurring': False, 'lastFiredAt': int((now - 60) * 1000)},
            {'id': 'n-pend', 'cron': '0 9 22 12 *', 'prompt': '尚未触发的一次性', 'recurring': False},
            {'id': 'n-daily', 'cron': '37 8 * * *', 'prompt': '每日任务', 'recurring': True,
             'lastFiredAt': int((now - 60) * 1000)},
            {'id': 'n-weekly', 'cron': '7 18 * * 5', 'prompt': '每周任务', 'recurring': True},
        ]}, ensure_ascii=False), encoding='utf-8')
        kept = server._one_shot_archive_sweep(now=now)
        d = json.loads(p.read_text(encoding='utf-8'))
        self.assertEqual([x['id'] for x in d['tasks']], ['n-pend', 'n-daily', 'n-weekly'])
        self.assertEqual([a['id'] for a in kept], ['n-once'])
        self.assertEqual((kept[0]['source'], kept[0]['kind'], kept[0]['title']), ('native', 'once', '一次性任务内容'))
        arch_file = server._task_archive_path()
        self.assertTrue(arch_file.is_file(), '原生一次性任务应写入归档文件')
        # 尚未触发的一次性任务保留且标记为一次性任务；每日/每周照常
        orig_lw, orig_dc = server.list_windows, server._desktop_cached
        server.list_windows = lambda: {'windows': []}
        server._desktop_cached = lambda *a, **k: None
        try:
            lst = server._tasks_list()
        finally:
            server.list_windows, server._desktop_cached = orig_lw, orig_dc
        self.assertEqual([x['id'] for x in lst['archived']], ['n-once'])
        self.assertAlmostEqual(lst['archived'][0]['deleteAt'], lst['archived'][0]['archivedAt'] + 86400, places=1)
        by_id = {x['id']: x for x in lst['tasks']}
        self.assertEqual((by_id['n-pend']['kind'], by_id['n-pend']['kind_label']), ('once', '一次性任务'))
        self.assertEqual((by_id['n-daily']['kind'], by_id['n-daily']['kind_label']), ('daily', '每日任务'))
        # 归档超过 24 小时自动删除
        self.assertEqual(server._one_shot_archive_sweep(now=now + server.TASK_ARCHIVE_TTL + 5), [])
        self.assertEqual(server._task_archive_load(), [])

    def test_native_task_kind_and_title_helpers(self):
        self.assertEqual(server._native_task_kind('37 8 * * *'), ('daily', '每日任务'))
        self.assertEqual(server._native_task_kind('7 18 * * 5'), ('weekly', '每周任务'))
        self.assertEqual(server._native_task_kind('0 */2 * * *'), ('cron', '定时任务'))
        self.assertEqual(server._native_task_kind(''), ('cron', '定时任务'))
        self.assertEqual(server._native_task_title('第一行标题\n第二行'), '第一行标题')
        self.assertEqual(server._native_task_title(''), '未命名任务')

    def test_custom_task_update_and_delete(self):
        tasks = [
            {'id': 'c1', 'title': '旧标题', 'description': '旧描述', 'resources': '', 'kind': 'once',
             'cron': '', 'startAt': 1, 'endAt': 2, 'inject_mechanism': False},
            {'id': 'c2', 'title': '另一个', 'description': 'x', 'kind': 'daily', 'cron': '0 9 * * *',
             'inject_mechanism': True},
        ]
        server._custom_tasks_save(tasks)
        r = server._custom_task_update({'id': 'c1', 'title': '新标题', 'description': '新描述',
                                        'resources': '允许联网', 'inject_mechanism': True})
        self.assertTrue(r.get('ok'), r)
        self.assertIn('新描述', r.get('composed') or '')
        self.assertIn('自行推进守则', r.get('composed') or '')
        cur = server._custom_tasks_load()
        t = next(x for x in cur if x['id'] == 'c1')
        self.assertEqual((t['title'], t['description'], t['resources'], t['inject_mechanism']),
                         ('新标题', '新描述', '允许联网', True))
        self.assertEqual((t['kind'], t['startAt'], t['endAt']), ('once', 1, 2))
        self.assertFalse(server._custom_task_update({'id': 'c1', 'description': '  '}).get('ok'))
        r2 = server._custom_task_delete({'id': 'c2'})
        self.assertTrue(r2.get('ok'), r2)
        self.assertEqual([x['id'] for x in server._custom_tasks_load()], ['c1'])
        self.assertFalse(server._custom_task_delete({'id': 'c2'}).get('ok'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
