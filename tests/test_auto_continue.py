#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自动接续（Auto-Continue）离线回归：配置/纪元、触发安全判定、输入保护、替换事务、冲突与重试。

运行：python3 -I tests/test_auto_continue.py
"""
import base64
import json
import os
import subprocess
import sys
import select
import tempfile
import threading
import time
import unittest
import uuid
import datetime
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import server  # noqa: E402


class FakeProc:
    def __init__(self, pid=200, exits=True):
        self.pid = pid
        self.exited = False
        self.exits = exits
        self.terminated = False
        self.killed = False
        self.stdin = None
        self.stdout = None
        self.stderr = None

    def poll(self):
        return 0 if self.exited else None

    def terminate(self):
        self.terminated = True
        if self.exits:
            self.exited = True

    def kill(self):
        self.killed = True
        self.exited = True

    def wait(self, timeout=None):
        if self.exited:
            return 0
        if not self.exits:
            raise subprocess.TimeoutExpired(cmd='fake', timeout=timeout or 0)
        self.exited = True
        return 0


class FakeTerm:
    def __init__(self):
        self.closed = False
        self.writes = []
        self._rd, self.master_fd = os.pipe()   # (读端, 写端)：deliver 经写端 os.write
        self.write_lock = threading.Lock()
        self.input_dirty = False
        self.last_input_at = 0.0

    def write(self, data):
        if self.closed:
            return False
        self.writes.append(data)
        return True

    def drain_pipe(self):
        """读取经 os.write 直达主 fd 的字节（deliver 新路径），解码后返回文本列表。"""
        out = []
        try:
            os.set_blocking(self._rd, False)
            while True:
                try:
                    data = os.read(self._rd, 4096)
                except (BlockingIOError, OSError):
                    break
                if not data:
                    break
                out.append(data.decode('utf-8', 'replace'))
        except Exception:
            pass
        return out


def make_win(sid='s1', pid=100, **kw):
    now = time.time()
    w = {
        'kind': 'interactive', 'sessionId': sid, 'pid': pid, 'label': 'W-' + sid,
        'state': 'waiting', 'state_label': '等待', 'state_reason': '', 'raw_status': 'idle',
        'status': 'idle', 'waitingFor': None, 'shell_flag': False, 'api_error': False,
        'managed': True, 'term': False, 'via_router': False, 'cwd': '/tmp', 'model': 'm1',
        'context_used': 800000, 'context_limit': 1000000, 'context_pct': 80.0,
        'activity_ts': now - 30, 'opened_ts': now - 100, 'mtime': now - 30, 'size': 100,
        'key': sid + ':' + str(pid),
    }
    w.update(kw)
    return w


class AutoTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tdir = Path(self.tmp.name)
        self.old_cfg = server.AUTO_CONTINUE_CFG
        self.old_home = server.HOME
        server.AUTO_CONTINUE_CFG = self.tdir / 'auto_continue.json'
        server.HOME = self.tdir
        with server.AUTO_CONTINUE_LOCK:
            server.AUTO_CONTINUE_RUNTIME['active_key'] = ''
            server.AUTO_CONTINUE_RUNTIME['phase'] = {}
        with server.DRAFT_LOCK:
            server.DRAFT_STATE.clear()
        self.old_sess_rec = server._session_record_for
        server._session_record_for = lambda sid, pid=None: {
            'sessionId': str(sid), 'pid': int(pid) if pid not in (None, '') else 100,
            'status': 'idle', 'waitingFor': None}
        self._auto_reset()

    def tearDown(self):
        server.AUTO_CONTINUE_CFG = self.old_cfg
        server.HOME = self.old_home
        with server.AUTO_CONTINUE_LOCK:
            server.AUTO_CONTINUE_RUNTIME['active_key'] = ''
            server.AUTO_CONTINUE_RUNTIME['phase'] = {}
        with server.DRAFT_LOCK:
            server.DRAFT_STATE.clear()
        server._session_record_for = self.old_sess_rec
        self.tmp.cleanup()

    def _auto_reset(self):
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            self.assertEqual(cfg['enabled'], False)
            server.AUTO_CONTINUE_RUNTIME['active_key'] = ''
            server.AUTO_CONTINUE_RUNTIME['phase'] = {}

    def enable(self, threshold=80):
        r = server._auto_continue_set({'enabled': True, 'threshold': threshold})
        self.assertTrue(r.get('ok'), r)
        cfg = server._auto_cfg_read()
        self.assertTrue(cfg['enabled'])
        self.assertTrue(cfg['epoch'])
        return cfg

    def enroll(self, sid='s1', pid=100, term=False):
        ok = server._auto_register_new_window(sid, pid, term=term, origin='test')
        self.assertTrue(ok)
        # 回拨 enrolled_at，模拟“登记后已经过了一个新回合”
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            cfg['windows'][sid]['enrolled_at'] = time.time() - 60
            server._auto_cfg_write_locked(cfg)

    def transcript(self, sid='s1', state='idle', **kw):
        info = {'last_ts': time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime()),
                'pending': [], 'pending_user': [], 'model': 'm1', 'requested_model': None,
                'last_assistant_ts': time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(time.time() - 20)),
                'context_used': 800000, 'turn_ended': True, 'api_error': False,
                'last_user_text': '', 'last_user_ts': None, 'sched_text': '', 'sched_ts': None}
        info.update(kw)
        return info

    def patched_eval(self, w, rec, cfg, act, now=None, pending=False):
        with mock.patch.object(server, '_find_session_file', lambda sid: self.tdir / (sid + '.jsonl')), \
             mock.patch.object(server, '_transcript_activity', lambda p: act), \
             mock.patch.object(server, '_pending_has', lambda key: pending):
            f = self.tdir / (w['sessionId'] + '.jsonl')
            f.write_text('{}\n', encoding='utf-8')
            live = {w['sessionId']: [w]}
            return server._auto_eval_window(w, rec, cfg, time.time() if now is None else now, live)


class ConfigTests(AutoTestBase):
    def test_default_disabled(self):
        self.assertFalse(server._auto_continue_state()['config']['enabled'])

    def test_enable_creates_epoch_and_revision(self):
        before = server._auto_continue_state()['config']['revision']
        cfg = self.enable(75)
        self.assertEqual(cfg['threshold'], 75)
        self.assertNotEqual(cfg['epoch'], '')
        self.assertGreater(cfg['revision'], before)
        st = server._auto_continue_state()['config']
        self.assertTrue(st['enabled'])

    def test_threshold_validation(self):
        for bad in (59, 91, 60.5, '80', True, None):
            r = server._auto_continue_set({'threshold': bad})
            self.assertFalse(r.get('ok'), bad)
        for okv in (60, 90, 80):
            r = server._auto_continue_set({'threshold': okv})
            self.assertTrue(r.get('ok'), okv)
            self.assertEqual(r['config']['threshold'], okv)

    def test_enabled_type_validation(self):
        for bad in (1, 'true', None, 0):
            r = server._auto_continue_set({'enabled': bad})
            self.assertFalse(r.get('ok'), bad)

    def test_revision_conflict(self):
        server._auto_continue_set({'threshold': 70})
        rev = server._auto_continue_state()['config']['revision']
        r = server._auto_continue_set({'threshold': 85, 'revision': rev - 1})
        self.assertFalse(r.get('ok'))
        self.assertTrue(r.get('revision_conflict'))
        ok = server._auto_continue_set({'threshold': 85, 'revision': rev})
        self.assertTrue(ok.get('ok'))
        self.assertEqual(ok['config']['threshold'], 85)

    def test_disable_clears_epoch_and_slots(self):
        self.enable()
        self.enroll('s1', 100)
        r = server._auto_continue_set({'enabled': False})
        self.assertTrue(r.get('ok'))
        cfg = server._auto_cfg_read()
        self.assertFalse(cfg['enabled'])
        self.assertEqual(cfg['epoch'], '')
        self.assertEqual(cfg['windows'], {})

    def test_reenable_is_new_epoch(self):
        self.enable()
        e1 = server._auto_cfg_read()['epoch']
        self.enroll('s1', 100)
        server._auto_continue_set({'enabled': False})
        self.enable()
        e2 = server._auto_cfg_read()['epoch']
        self.assertNotEqual(e1, e2)
        self.assertEqual(server._auto_cfg_read()['windows'], {})

    def test_corrupt_or_bad_version_defaults_disabled(self):
        server.AUTO_CONTINUE_CFG.write_text('not-json', encoding='utf-8')
        self.assertFalse(server._auto_cfg_read()['enabled'])
        server.AUTO_CONTINUE_CFG.write_text(json.dumps({'version': 99, 'enabled': True, 'threshold': 60}), encoding='utf-8')
        self.assertFalse(server._auto_cfg_read()['enabled'])

    def test_enroll_only_when_enabled(self):
        self.assertFalse(server._auto_register_new_window('s1', 100))
        self.enable()
        self.assertTrue(server._auto_register_new_window('s1', 100))
        rec = server._auto_cfg_read()['windows']['s1']
        self.assertEqual(rec['pid'], 100)
        self.assertEqual(rec['generation'], 0)
        self.assertEqual(rec['epoch'], server._auto_cfg_read()['epoch'])


class EnrollManualTests(AutoTestBase):
    def test_enroll_after_spawn_preserves_slot_on_resume(self):
        self.enable(80)
        self.assertTrue(server._auto_register_new_window('s1', 100, term=True, origin='term_new'))
        old = server._auto_cfg_read()['windows']['s1']
        self.assertTrue(server._auto_enroll_after_spawn('s1', 200, term=True, origin='term_resume'))
        new = server._auto_cfg_read()['windows']['s1']
        self.assertEqual(new['pid'], 200)
        self.assertEqual(new['slot_id'], old['slot_id'])
        self.assertEqual(new['generation'], old['generation'])
        self.assertEqual(new['origin'], 'term_resume')

    def test_enroll_after_spawn_same_pid_is_idempotent(self):
        self.enable(80)
        self.assertTrue(server._auto_register_new_window('s1', 100, term=True, origin='term_new'))
        before = server._auto_cfg_read()['windows']['s1']['enrolled_at']
        time.sleep(0.02)
        self.assertTrue(server._auto_enroll_after_spawn('s1', 100, term=True, origin='term_resume'))
        after = server._auto_cfg_read()['windows']['s1']['enrolled_at']
        self.assertEqual(before, after)
        self.assertEqual(server._auto_cfg_read()['windows']['s1']['origin'], 'term_new')

    def test_enroll_after_spawn_requires_enabled(self):
        self.assertFalse(server._auto_enroll_after_spawn('s1', 100, term=True, origin='term_resume'))

    def test_manual_enroll_managed_window_and_reject_external(self):
        self.enable(80)
        win = {'kind': 'interactive', 'managed': True, 'sessionId': 's1', 'pid': 100,
               'term': True, 'via_router': False, 'label': 'w1'}
        orig_lw = server.list_windows
        server.list_windows = lambda: {'windows': [win]}
        try:
            d = server._auto_continue_enroll('s1', 100)
            self.assertTrue(d.get('ok'), d)
            self.assertEqual(server._auto_cfg_read()['windows']['s1']['pid'], 100)
            self.assertEqual(server._auto_cfg_read()['windows']['s1']['origin'], 'manual_enroll')
            row = next(r for r in d['windows'] if r['sessionId'] == 's1')
            self.assertTrue(row['enrolled'])
            server.list_windows = lambda: {'windows': [dict(win, managed=False)]}
            r2 = server._auto_continue_enroll('s1', 100)
            self.assertFalse(r2.get('ok'))
        finally:
            server.list_windows = orig_lw

    def test_manual_enroll_rejected_when_disabled(self):
        win = {'kind': 'interactive', 'managed': True, 'sessionId': 's1', 'pid': 100,
               'term': True, 'via_router': False, 'label': 'w1'}
        orig_lw = server.list_windows
        server.list_windows = lambda: {'windows': [win]}
        try:
            r = server._auto_continue_enroll('s1', 100)
            self.assertFalse(r.get('ok'))
            self.assertIn('开启', r.get('error') or '')
        finally:
            server.list_windows = orig_lw


class EvalTests(AutoTestBase):
    def _env(self, w, act=None, threshold=80):
        cfg = self.enable(threshold)
        self.enroll(w['sessionId'], w['pid'], term=bool(w.get('term')))
        rec = cfg['windows'].get(w['sessionId']) or server._auto_cfg_read()['windows'][w['sessionId']]
        return cfg, rec, act or self.transcript(w['sessionId'])

    def test_basic_ready(self):
        w = make_win()
        cfg, rec, act = self._env(w)
        ok, code, _ = self.patched_eval(w, rec, cfg, act)
        self.assertTrue(ok, code)

    def test_raw_threshold_strict(self):
        w = make_win(context_used=599999, context_limit=1000000, context_pct=60.0)
        cfg, rec, act = self._env(w, threshold=60)
        ok, code, _ = self.patched_eval(w, rec, cfg, act)
        self.assertFalse(ok)
        self.assertEqual(code, 'below')
        w2 = make_win(context_used=600000, context_limit=1000000, context_pct=60.0)
        ok2, code2, _ = self.patched_eval(w2, rec, cfg, act)
        self.assertTrue(ok2, code2)

    def test_scheduled_not_eligible(self):
        w = make_win(state='scheduled', state_label='定时任务')
        cfg, rec, act = self._env(w)
        ok, code, _ = self.patched_eval(w, rec, cfg, act)
        self.assertFalse(ok)
        self.assertEqual(code, 'scheduled')

    def test_scheduled_then_finished_allows_auto_continue(self):
        # 定时任务执行中不算候选；结束后（waiting/回合已结束）即可重新进入自动接续评估
        w = make_win(state='scheduled', state_label='定时任务')
        cfg, rec, act = self._env(w)
        ok, code, _ = self.patched_eval(w, rec, cfg, act)
        self.assertFalse(ok)
        self.assertEqual(code, 'scheduled')
        w2 = make_win(state='waiting')
        ok2, code2, _ = self.patched_eval(w2, rec, cfg, act)
        self.assertTrue(ok2, code2)
        self.assertEqual(code2, 'ready')

    def test_raw_status_must_be_idle(self):
        for raw in ('busy', '', None, 'shell'):
            w = make_win(raw_status=raw)
            cfg, rec, act = self._env(w)
            ok, code, _ = self.patched_eval(w, rec, cfg, act)
            self.assertFalse(ok, raw)
            self.assertEqual(code, 'raw_status')

    def test_needs_user_running_api_error_pending(self):
        cases = [
            (make_win(state='needs_user', raw_status='waiting'), 'state'),
            (make_win(state='running'), 'state'),
            (make_win(api_error=True), 'api_error'),
            (make_win(waitingFor='permission'), 'needs_user'),
        ]
        for w, want in cases:
            cfg, rec, act = self._env(w)
            ok, code, _ = self.patched_eval(w, rec, cfg, act)
            self.assertFalse(ok, want)
            self.assertEqual(code, want)
        w = make_win()
        cfg, rec, act = self._env(w)
        act2 = dict(act, pending=['Bash'])
        ok, code, _ = self.patched_eval(w, rec, cfg, act2)
        self.assertFalse(ok)
        self.assertEqual(code, 'pending')

    def test_external_background_routed(self):
        w = make_win(managed=False)
        cfg = self.enable(80)
        ok, code, _ = self.patched_eval(w, None, cfg, self.transcript())
        self.assertFalse(ok)
        self.assertEqual(code, 'external')
        wb = make_win(kind='background')
        ok, code, _ = self.patched_eval(wb, None, cfg, self.transcript())
        self.assertFalse(ok)
        self.assertEqual(code, 'background')
        wr = make_win(via_router=True)
        cfg2, rec2, act2 = self._env(wr)
        ok, code, _ = self.patched_eval(wr, rec2, cfg2, act2)
        self.assertFalse(ok)
        self.assertEqual(code, 'routed')

    def test_no_new_turn_blocks(self):
        w = make_win()
        cfg, rec, act = self._env(w)
        rec = dict(rec, enrolled_at=time.time() + 5)
        ok, code, _ = self.patched_eval(w, rec, cfg, act)
        self.assertFalse(ok)
        self.assertEqual(code, 'no_new_turn')

    def test_quiet_period(self):
        w = make_win(activity_ts=time.time() - 2)
        cfg, rec, act = self._env(w)
        ok, code, _ = self.patched_eval(w, rec, cfg, act)
        self.assertFalse(ok)
        self.assertEqual(code, 'quiet')

    def test_chain_paused_until_real_user_input(self):
        w = make_win()
        cfg, rec, act = self._env(w)
        rec['generation'] = 1
        ok, code, _ = self.patched_eval(w, rec, cfg, act)
        self.assertFalse(ok)
        self.assertEqual(code, 'chain_paused')
        user_ts = time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime())
        ok2, code2, _ = self.patched_eval(w, rec, cfg, dict(act, last_user_ts=user_ts))
        self.assertTrue(ok2, code2)

    def test_rate_limit_two_per_30min(self):
        w = make_win()
        cfg, rec, act = self._env(w)
        cfg['rate_limit'] = 2
        rec['recent_continues'] = [time.time() - 100, time.time() - 50]
        ok, code, _ = self.patched_eval(w, rec, cfg, act)
        self.assertFalse(ok)
        self.assertEqual(code, 'rate_limited')

    def test_rate_limit_configurable_allows_more_rounds(self):
        # 方案A：频率上限可调——上限4时，30分钟内2次不再拦截（长任务多轮接续）
        w = make_win()
        cfg, rec, act = self._env(w)
        cfg['rate_limit'] = 4
        rec['recent_continues'] = [time.time() - 100, time.time() - 50]
        ok, code, _ = self.patched_eval(w, rec, cfg, act)
        self.assertNotEqual(code, 'rate_limited')

    def test_rate_history_keep_covers_max_limit(self):
        # GPT复核P0-1：历史保留条数必须覆盖最大可设上限（12），且经真实规范化往返后限频仍生效
        self.assertGreaterEqual(server.AUTO_RECENT_KEEP, server.AUTO_RATE_LIMIT_MAX)
        r = server._auto_continue_set({'rate_limit': 12})
        self.assertTrue(r.get('ok'), r)
        w = make_win()
        cfg, rec, act = self._env(w)
        cfg = server._auto_cfg_read()          # 经真实读盘+规范化路径
        rec['recent_continues'] = [time.time() - 10 * i for i in range(12, 0, -1)]
        limited, cnt, lim = server._auto_rate_limited(rec, cfg, time.time())
        self.assertTrue(limited, '上限12、已有12条记录必须触发限频')
        self.assertEqual((cnt, lim), (12, 12))
        normed = server._auto_norm_cfg(dict(cfg, windows={'x': {'pid': 1, 'recent_continues': rec['recent_continues']}}))
        self.assertEqual(len(normed['windows']['x']['recent_continues']), 12, '规范化不得把历史截断到上限以下')

    def test_remind_rate_limit_uses_same_config(self):
        # GPT复核P0-2：提醒准入与接续判决共用统一限频——上限4已有2次不得拦提醒；上限2已有2次两条路径都拦
        w = make_win(raw_status='busy', state='busy', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000
        cfg, rec, act = self._env(w)
        cfg['enabled'] = True; cfg['epoch'] = 'e1'; cfg['rate_limit'] = 4
        rec['recent_continues'] = [time.time() - 100, time.time() - 50]
        limited, cnt, lim = server._auto_rate_limited(rec, cfg, time.time())
        self.assertFalse(limited, '上限4已有2次：限频判定必须放行')
        rec['recent_continues'] = [time.time() - 100, time.time() - 50]
        cfg['rate_limit'] = 2
        limited, cnt, lim = server._auto_rate_limited(rec, cfg, time.time())
        self.assertTrue(limited, '上限2已有2次：限频判定必须拦截')

    def test_rate_limit_set_and_validation(self):
        r = server._auto_continue_set({'rate_limit': 8})
        self.assertTrue(r.get('ok'), r)
        self.assertEqual(server._auto_cfg_read()['rate_limit'], 8)
        r = server._auto_continue_set({'rate_limit': 0})
        self.assertFalse(r.get('ok'))
        r = server._auto_continue_set({'rate_limit': 99})
        self.assertFalse(r.get('ok'))
        self.assertEqual(server._auto_cfg_read()['rate_limit'], 8)

    def test_chain_progress_allows_recontinue_without_user_input(self):
        # 方案A核心：接续后有真实工作进展（新助手回合晚于最近接续时间）→ 无新用户输入也允许再接续
        w = make_win()
        cfg, rec, act = self._env(w)
        rec['generation'] = 1
        rec['recent_continues'] = [time.time() - 300]
        asst_ts = time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(time.time() - 60))
        ok, code, txt = self.patched_eval(w, rec, cfg, dict(act, last_assistant_ts=asst_ts))
        self.assertNotEqual(code, 'chain_paused', '接续后有工作进展不得再暂停接续链')

    def test_chain_no_progress_still_pauses(self):
        # 防循环保留：接续后毫无新助手回合 → 仍暂停
        w = make_win()
        cfg, rec, act = self._env(w)
        rec['generation'] = 1
        rec['enrolled_at'] = time.time() - 600
        rec['recent_continues'] = [time.time() - 30]
        # 助手回合晚于登记（过 no_new_turn 门）但早于最近接续（接续后无进展）→ chain_paused
        asst_ts = time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(time.time() - 120))
        ok, code, _ = self.patched_eval(w, rec, cfg, dict(act, last_assistant_ts=asst_ts))
        self.assertFalse(ok)
        self.assertEqual(code, 'chain_paused')

    def test_attempts_and_backoff(self):
        w = make_win()
        cfg, rec, act = self._env(w)
        rec['attempts'] = 3
        ok, code, _ = self.patched_eval(w, rec, cfg, act)
        self.assertFalse(ok)
        self.assertEqual(code, 'failed')
        rec['attempts'] = 0
        rec['next_retry_at'] = time.time() + 30
        ok, code, _ = self.patched_eval(w, rec, cfg, act)
        self.assertFalse(ok)
        self.assertEqual(code, 'backoff')

    def test_draft_and_pending_queue_block(self):
        w = make_win()
        cfg, rec, act = self._env(w)
        server._auto_set_draft({'sessionId': 's1', 'pid': 100, 'hasDraft': True})
        ok, code, _ = self.patched_eval(w, rec, cfg, act)
        self.assertFalse(ok)
        self.assertEqual(code, 'draft')
        server._auto_set_draft({'sessionId': 's1', 'pid': 100, 'hasDraft': False})
        ok2, code2, _ = self.patched_eval(w, rec, cfg, act, pending=True)
        self.assertFalse(ok2)
        self.assertEqual(code2, 'pending_queue')

    def test_term_input_protocol_reply_not_dirty(self):
        # 2026-12-25 实证：Claude Code 启动即开 ?1004h 并查询 DA1；xterm.js 的焦点报告/DA/DSR/DECRQM/OSC
        # 应答走同一条 onData 通道，若当成用户键入就会误报「终端里有未提交输入」挡住自动接续
        ts = server.TermSession('s1', FakeProc(), 0)
        ts.write = lambda data: True
        with mock.patch.object(server, '_term_get', lambda sid: ts):
            for seq in ('\x1b[I', '\x1b[O', '\x1b[?1;2c', '\x1b[>0;276;0c', '\x1b[1;1R',
                        '\x1b[?2026;2$y', '\x1b]11;rgb:1a1a/1a1a/1a1a\x07'):
                r = server._term_input('s1', base64.b64encode(seq.encode('latin-1')).decode())
                self.assertTrue(r.get('ok'), seq)
                self.assertTrue(r.get('reply'), seq)
                self.assertFalse(ts.input_dirty, '协议应答不得标脏：%r' % seq)
                self.assertEqual(ts.last_input_at, 0.0, '协议应答不得刷新输入时间：%r' % seq)
            # 应答与真实键入混在一起 → 仍按用户键入保守处理
            r = server._term_input('s1', base64.b64encode(b'\x1b[Iabc').decode())
            self.assertTrue(r.get('ok'))
            self.assertFalse(r.get('reply'))
            self.assertTrue(ts.input_dirty, '混有真实键入必须标脏')
            self.assertTrue(server._term_input('s1', base64.b64encode(b'\r').decode()).get('ok'))
            self.assertFalse(ts.input_dirty)


    def test_term_input_tracking(self):
        ts = server.TermSession('s1', FakeProc(), 0)
        ts.write = lambda data: True
        with mock.patch.object(server, '_term_get', lambda sid: ts):
            w = make_win(term=True)
            cfg, rec, act = self._env(w)
            self.assertTrue(server._term_input('s1', base64.b64encode('abc'.encode()).decode()).get('ok'))
            self.assertTrue(ts.input_dirty)
            ok, code, _ = self.patched_eval(w, rec, cfg, act)
            self.assertFalse(ok)
            self.assertEqual(code, 'term_input')
            self.assertTrue(server._term_input('s1', base64.b64encode(b'\r').decode()).get('ok'))
            self.assertFalse(ts.input_dirty)
            ok2, code2, _ = self.patched_eval(w, rec, cfg, act)
            self.assertFalse(ok2)  # 刚回车，需静默期
            self.assertEqual(code2, 'term_quiet')

    def test_epoch_mismatch_not_enrolled(self):
        w = make_win()
        cfg, rec, act = self._env(w)
        rec['epoch'] = 'old-epoch'
        ok, code, _ = self.patched_eval(w, rec, cfg, act)
        self.assertFalse(ok)
        self.assertEqual(code, 'not_enrolled')


class ReplaceTests(AutoTestBase):
    def test_term_auto_untrusted_blocked_without_consent(self):
        # TERM_TRUST_DEFAULT=False（旧行为）：未信任且未点「信任并继续」→ 挡住
        self.enable(80); self.enroll('s1', 100, term=True)
        with mock.patch.object(server, '_claude_dir_trusted', lambda cwd: False), \
             mock.patch.object(server, 'TERM_TRUST_DEFAULT', False):
            res, proc, _, close_calls = self._run_replace(term=True, auto=True)
        self.assertFalse(res.get('ok'))
        self.assertEqual(res.get('code'), 'workspace_untrusted')
        self.assertEqual(close_calls, [])

    def test_term_auto_default_trust_replaces_without_consent(self):
        # 2026-12-23 用户令：TERM_TRUST_DEFAULT=True → 未信任目录默认放行（不需要点「信任并继续」）
        self.enable(80); self.enroll('s1', 100, term=True)
        with mock.patch.object(server, '_claude_dir_trusted', lambda cwd: False):
            res, proc, _, close_calls = self._run_replace(term=True, auto=True)
        self.assertTrue(res.get('ok'), res)
        self.assertEqual(res.get('term'), True)
        self.assertEqual(len(close_calls), 1)

    def test_term_auto_with_trust_consent_replaces(self):
        self.enable(80); self.enroll('s1', 100, term=True)
        with mock.patch.object(server, '_claude_dir_trusted', lambda cwd: False):
            self.assertTrue(server._auto_trust_consent_add('/tmp', label='s1'))
            res, proc, _, close_calls = self._run_replace(term=True, auto=True)
        self.assertTrue(res.get('ok'), res)
        self.assertEqual(res.get('term'), True)
        self.assertEqual(len(close_calls), 1)

    def test_slot_transfer_failure_registers_and_pauses_new_window(self):
        # P0-B：旧窗已关但槽位继承失败 → 为新窗口重建登记并暂停（可诊断、可重试），不静默丢链
        self.enable(80); self.enroll('s1', 100)
        with mock.patch.object(server, '_auto_transfer_slot', lambda *a, **k: None):
            res, proc, _, close_calls = self._run_replace(auto=True)
        self.assertTrue(res.get('ok'), res)
        self.assertEqual(len(close_calls), 1)
        cfg = server._auto_cfg_read()
        rec = cfg['windows'].get('new-s1')
        self.assertIsNotNone(rec)
        self.assertEqual(rec.get('paused_reason'), 'slot_transfer_failed')
        self.assertEqual(cfg['events'][-1]['status'], 'failed')

    def _managed_info(self, **kw):
        info = {'pid': 100, 'cwd': '/tmp', 'model': 'm1', 'name': 'win1', 'skip_perms': True,
                'term': False, 'via_router': False}
        info.update(kw)
        return info

    def _old_win(self, **kw):
        return make_win(**kw)

    def _run_replace(self, *, term=False, confirm=(True, ''), close_result=None, spawn_ok=True,
                     second_windows=None, auto=False, via_router=False):
        w = self._old_win(term=term)
        minfo = self._managed_info(term=term, via_router=via_router)
        term_obj = FakeTerm() if term else None
        if term:
            minfo['term_obj'] = term_obj
        proc = FakeProc(100)
        old_info = dict(minfo, proc=proc)
        new_info = {'pid': 201, 'proc': FakeProc(201), 'term': term, 'term_obj': FakeTerm() if term else None}
        windows_calls = {'n': 0}

        def list_windows():
            windows_calls['n'] += 1
            if second_windows is not None and windows_calls['n'] >= 2:
                return {'windows': second_windows}
            return {'windows': [w]}

        def spawn_managed(**kw):
            if not spawn_ok:
                return {'ok': False, 'error': 'spawn boom', 'code': 'spawn_failed'}
            return {'ok': True, 'sessionId': 'new-s1', 'pid': 201, 'cwd': kw.get('cwd')}

        def term_spawn(**kw):
            if not spawn_ok:
                return {'ok': False, 'error': 'term boom'}
            return {'ok': True, 'sessionId': 'new-s1', 'pid': 201, 'cwd': kw.get('cwd'), 'term': True}

        def lookup(sid):
            if sid == 's1':
                return old_info
            if sid == 'new-s1':
                return new_info
            return None

        close_calls = []

        def fake_term_get(sid):
            return new_info.get('term_obj') if sid == 'new-s1' else term_obj

        def close_owned(sid, pid, term_obj_=None):
            close_calls.append((sid, pid, term_obj_))
            if close_result:
                return close_result
            proc.terminate()
            return {'ok': True}

        with mock.patch.object(server, 'list_windows', list_windows), \
             mock.patch.object(server, '_managed_lookup', lookup), \
             mock.patch.object(server, '_spawn_preflight', lambda cwd, via: ''), \
             mock.patch.object(server, '_spawn_managed', spawn_managed), \
             mock.patch.object(server, '_term_spawn', term_spawn), \
             mock.patch.object(server, '_term_get', fake_term_get), \
             mock.patch.object(server, '_term_deliver_initial_prompt', lambda ts, prompt, **kw: {'ok': True}), \
             mock.patch.object(server, '_managed_send', lambda sid, text, **kw: {'ok': True, 'via': 'stdin'}), \
             mock.patch.object(server, '_auto_confirm_delivery', lambda sid, pid, prompt, timeout=None: confirm), \
             mock.patch.object(server, '_auto_close_owned', close_owned), \
             mock.patch.object(server, '_pending_has', lambda key: False):
            res = server._replace_window_with_prompt('s1', 100, '请接续测试任务', auto=auto)
        return res, proc, term_obj, close_calls

    def test_managed_success_preserves_settings_and_transfers_slot(self):
        self.enable(80)
        self.enroll('s1', 100)
        old_rec = server._auto_cfg_read()['windows']['s1']
        res, proc, _, close_calls = self._run_replace(auto=True)
        self.assertTrue(res.get('ok'), res)
        self.assertEqual(res.get('sessionId'), 'new-s1')
        self.assertEqual(proc.terminated, True)
        self.assertEqual(len(close_calls), 1)
        cfg = server._auto_cfg_read()
        self.assertNotIn('s1', cfg['windows'])
        self.assertIn('new-s1', cfg['windows'])
        nr = cfg['windows']['new-s1']
        self.assertEqual(nr['slot_id'], old_rec['slot_id'])
        self.assertEqual(nr['generation'], 1)
        self.assertEqual(nr['epoch'], old_rec['epoch'])
        self.assertEqual(nr['term'], False)

    def test_replace_migrates_custom_window_title(self):
        # 2026-12-25 用户令：总览里编辑的自定义标题在「本窗接续/自动接续替换」后跟随新窗口，不被自动生成标题覆盖
        self.enable(80)
        self.enroll('s1', 100)
        old_cfg = server.WINDOW_TITLES_CFG
        server.WINDOW_TITLES_CFG = self.tdir / 'window_titles.json'
        try:
            r = server._set_window_title({'sessionId': 's1', 'title': '论文2 投稿收尾'})
            self.assertTrue(r.get('ok'), r)
            res, proc, _, close_calls = self._run_replace(auto=True)
            self.assertTrue(res.get('ok'), res)
            titles = server._load_window_titles()
            self.assertEqual(titles.get('new-s1'), '论文2 投稿收尾')
            self.assertNotIn('s1', titles)
        finally:
            server.WINDOW_TITLES_CFG = old_cfg

    def test_term_replace_migrates_custom_window_title(self):
        self.enable(80)
        self.enroll('s1', 100, term=True)
        old_cfg = server.WINDOW_TITLES_CFG
        server.WINDOW_TITLES_CFG = self.tdir / 'window_titles.json'
        try:
            server._set_window_title({'sessionId': 's1', 'title': '窗口B 夜班'})
            res, proc, _, close_calls = self._run_replace(term=True, auto=True)
            self.assertTrue(res.get('ok'), res)
            self.assertEqual(server._load_window_titles().get('new-s1'), '窗口B 夜班')
        finally:
            server.WINDOW_TITLES_CFG = old_cfg

    def test_replace_without_custom_title_keeps_auto_title(self):
        # 没在总览里编辑过标题 → 替换后不写自定义标题（照旧自动生成）
        self.enable(80)
        self.enroll('s1', 100)
        old_cfg = server.WINDOW_TITLES_CFG
        server.WINDOW_TITLES_CFG = self.tdir / 'window_titles.json'
        try:
            res, proc, _, close_calls = self._run_replace(auto=True)
            self.assertTrue(res.get('ok'), res)
            self.assertEqual(server._load_window_titles(), {})
        finally:
            server.WINDOW_TITLES_CFG = old_cfg


    def test_term_success_keeps_term_and_termobj_identity(self):
        self.enable(80)
        self.enroll('s1', 100, term=True)
        res, proc, tobj, close_calls = self._run_replace(term=True)
        self.assertTrue(res.get('ok'), res)
        self.assertEqual(res.get('term'), True)
        self.assertEqual(close_calls[0][0], 's1')
        self.assertIs(close_calls[0][2], tobj)
        self.assertEqual(server._auto_cfg_read()['windows']['new-s1']['term'], True)

    def test_spawn_fail_keeps_old_and_no_close(self):
        self.enable(80); self.enroll('s1', 100)
        res, proc, _, close_calls = self._run_replace(spawn_ok=False)
        self.assertFalse(res.get('ok'))
        self.assertEqual(close_calls, [])
        self.assertFalse(proc.terminated)

    def test_delivery_unknown_keeps_both(self):
        self.enable(80); self.enroll('s1', 100)
        res, proc, _, close_calls = self._run_replace(confirm=(False, 'timeout'))
        self.assertFalse(res.get('ok'))
        self.assertEqual(res.get('code'), 'delivery_unknown')
        self.assertEqual(close_calls, [])
        self.assertFalse(proc.terminated)

    def test_close_conflict_keeps_both(self):
        self.enable(80); self.enroll('s1', 100)
        res, proc, _, close_calls = self._run_replace(close_result={'ok': False, 'code': 'close_timeout', 'error': '超时'})
        self.assertFalse(res.get('ok'))
        self.assertEqual(res.get('code'), 'close_conflict')
        self.assertEqual(len(close_calls), 1)
        self.assertIn('s1', server._auto_cfg_read()['windows'])

    def test_old_state_changed_after_delivery_conflict(self):
        self.enable(80); self.enroll('s1', 100)
        changed = [self._old_win(state='running', raw_status='busy', state_label='运行中')]
        res, proc, _, close_calls = self._run_replace(second_windows=changed)
        self.assertFalse(res.get('ok'))
        self.assertEqual(res.get('code'), 'conflict')
        self.assertEqual(close_calls, [])
        self.assertFalse(proc.terminated)

    def test_routed_auto_rejected(self):
        self.enable(80); self.enroll('s1', 100)
        res, proc, _, close_calls = self._run_replace(auto=True, via_router=True)
        self.assertFalse(res.get('ok'))
        self.assertEqual(res.get('code'), 'routed')
        self.assertEqual(close_calls, [])

    def test_old_window_scheduled_during_handoff_keeps_both(self):
        # P0-08：交付等待/关闭前旧窗口开始执行定时任务 → 不得关闭旧窗，双方保留
        self.enable(80); self.enroll('s1', 100)
        sched = [make_win(state='scheduled', state_label='定时任务')]
        res, proc, _, close_calls = self._run_replace(auto=True, second_windows=sched)
        self.assertFalse(res.get('ok'))
        self.assertEqual(res.get('code'), 'conflict')
        self.assertEqual(close_calls, [])
        self.assertFalse(proc.terminated)


class CloseOwnedTests(AutoTestBase):
    def test_missing_info_never_falls_back(self):
        with mock.patch.object(server, '_managed_lookup', lambda sid: None), \
             mock.patch.object(server, '_close_external') as m:
            r = server._auto_close_owned('s1', 100)
        self.assertFalse(r.get('ok'))
        self.assertEqual(r.get('code'), 'not_managed')
        m.assert_not_called()

    def test_pid_mismatch_rejected(self):
        info = {'pid': 100, 'proc': FakeProc(100)}
        with mock.patch.object(server, '_managed_lookup', lambda sid: info):
            r = server._auto_close_owned('s1', 999)
        self.assertEqual(r.get('code'), 'target_mismatch')
        self.assertFalse(info['proc'].terminated)

    def test_termobj_mismatch_rejected(self):
        info = {'pid': 100, 'proc': FakeProc(100), 'term': True, 'term_obj': FakeTerm()}
        with mock.patch.object(server, '_managed_lookup', lambda sid: info):
            r = server._auto_close_owned('s1', 100, FakeTerm())
        self.assertEqual(r.get('code'), 'target_mismatch')
        self.assertFalse(info['proc'].terminated)

    def test_timeout_does_not_kill(self):
        proc = FakeProc(100, exits=False)
        info = {'pid': 100, 'proc': proc}
        calls = {'n': 0}

        def lookup(sid):
            calls['n'] += 1
            return info
        with mock.patch.object(server, '_managed_lookup', lookup):
            r = server._auto_close_owned('s1', 100)
        self.assertFalse(r.get('ok'))
        self.assertEqual(r.get('code'), 'close_timeout')
        self.assertTrue(proc.terminated)
        self.assertFalse(proc.killed)

    def test_success_removes_managed(self):
        proc = FakeProc(100)
        info = {'pid': 100, 'proc': proc}
        with server.MANAGED_LOCK:
            server.MANAGED['s1'] = info
        try:
            with mock.patch.object(server, '_managed_lookup', lambda sid: info if sid == 's1' else None):
                r = server._auto_close_owned('s1', 100)
            self.assertTrue(r.get('ok'))
            with server.MANAGED_LOCK:
                self.assertNotIn('s1', server.MANAGED)
        finally:
            with server.MANAGED_LOCK:
                server.MANAGED.pop('s1', None)


class TickAndWorkerTests(AutoTestBase):
    def setUp(self):
        super().setUp()
        self.w = make_win()
        self.f = self.tdir / 's1.jsonl'
        self.f.write_text('{}\n', encoding='utf-8')

    def _patch_env(self, act=None):
        act = act or self.transcript('s1')
        self.enable(80)
        self.enroll('s1', 100)
        return act

    def test_tick_starts_one_worker_and_persists_inflight(self):
        act = self._patch_env()
        fake_threads = []

        class FT:
            def __init__(self, target=None, args=(), **kw):
                fake_threads.append((target, args, kw))
            def start(self):
                pass

        with mock.patch.object(server, 'list_windows', lambda: {'windows': [self.w]}), \
             mock.patch.object(server, '_find_session_file', lambda sid: self.f), \
             mock.patch.object(server, '_transcript_activity', lambda p: act), \
             mock.patch.object(server, '_managed_lookup', lambda sid: {'pid': 100, 'proc': FakeProc(100), 'cwd': '/tmp', 'model': 'm1', 'name': 'W', 'skip_perms': True, 'term': False}), \
             mock.patch.object(server, '_pending_has', lambda key: False), \
             mock.patch.object(server.threading, 'Thread', FT):
            r = server._auto_continue_tick()
            r2 = server._auto_continue_tick()
        self.assertTrue(r.get('started'), r)
        self.assertTrue(r2.get('busy'))
        self.assertEqual(len(fake_threads), 1)
        rec = server._auto_cfg_read()['windows']['s1']
        self.assertEqual(rec['in_flight']['phase'], 'generating')
        with server.AUTO_CONTINUE_LOCK:
            server.AUTO_CONTINUE_RUNTIME['active_key'] = ''
            server.AUTO_CONTINUE_RUNTIME['phase'] = {}

    def test_tick_skips_when_disabled_or_no_candidate(self):
        self.assertFalse(server._auto_continue_tick().get('started'))
        self._patch_env()
        w = make_win(state='running')
        with mock.patch.object(server, 'list_windows', lambda: {'windows': [w]}), \
             mock.patch.object(server, '_find_session_file', lambda sid: self.f), \
             mock.patch.object(server, '_transcript_activity', lambda p: self.transcript()):
            r = server._auto_continue_tick()
        self.assertFalse(r.get('started'))

    def test_interrupted_inflight_paused_on_restart(self):
        self.enable(80); self.enroll('s1', 100)
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            cfg['windows']['s1']['in_flight'] = {'phase': 'dispatching', 'started_at': server.AUTO_PROCESS_START - 5, 'turn_ts': 0}
            server._auto_cfg_write_locked(cfg)
        with mock.patch.object(server, 'list_windows', lambda: {'windows': [self.w]}):
            server._auto_continue_tick()
        rec = server._auto_cfg_read()['windows']['s1']
        self.assertEqual(rec['paused_reason'], 'interrupted')
        self.assertIsNone(rec['in_flight'])
        evs = server._auto_cfg_read()['events']
        self.assertEqual(evs[-1]['status'], 'conflict')

    def test_tick_keeps_fresh_enrollment_before_sessions_file_written(self):
        # 2026-12-23 真机竞态：刚 spawn 的窗口（原生终端/视图）~/.claude/sessions/<pid>.json 要数十秒后才出现，
        # 期间 list_windows() 看不到它；只要 MANAGED 里的进程仍存活且 PID 一致，登记不得被 tick 误清。
        self.enable(80)
        self.assertTrue(server._auto_register_new_window('s1', 100, term=True, origin='term_new'))
        with mock.patch.object(server, 'list_windows', lambda: {'windows': []}), \
             mock.patch.object(server, '_managed_lookup', lambda sid: {'pid': 100, 'proc': FakeProc(100), 'term': True}):
            r = server._auto_continue_tick()
        self.assertTrue(r.get('ok'))
        self.assertIn('s1', server._auto_cfg_read()['windows'])

    def test_tick_prunes_enrollment_when_managed_process_gone(self):
        self.enable(80)
        self.assertTrue(server._auto_register_new_window('s1', 100, term=True, origin='term_new'))
        with mock.patch.object(server, 'list_windows', lambda: {'windows': []}), \
             mock.patch.object(server, '_managed_lookup', lambda sid: None):
            server._auto_continue_tick()
        self.assertNotIn('s1', server._auto_cfg_read()['windows'])

    def test_delivery_timeout_covers_real_cli_cold_start(self):
        # 真机冷启动实测 ~70s 才写出转录；原 10s 会把已交付误判为 delivery_unknown
        self.assertGreaterEqual(server.AUTO_DELIVERY_TIMEOUT, 120.0)
        self.assertGreaterEqual(server.AUTO_SPAWN_GRACE_SECONDS, 180.0)

    def test_tick_spawn_grace_keeps_enrollment_at_68s(self):
        # 模拟真机 68 秒冷启动窗口：sessions 文件尚未出现但进程存活 → 保留登记、不暂停
        self.enable(80)
        self.assertTrue(server._auto_register_new_window('s1', 100, term=True, origin='term_new'))
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            cfg['windows']['s1']['enrolled_at'] = time.time() - 68.0
            server._auto_cfg_write_locked(cfg)
        alive = {'pid': 100, 'proc': FakeProc(100), 'term': True}
        with mock.patch.object(server, 'list_windows', lambda: {'windows': []}), \
             mock.patch.object(server, '_managed_lookup', lambda sid: alive):
            server._auto_continue_tick()
        rec = server._auto_cfg_read()['windows'].get('s1')
        self.assertIsNotNone(rec)
        self.assertEqual(rec.get('paused_reason') or '', '')

    def test_tick_pauses_enrollment_after_spawn_grace(self):
        # 超过宽限仍不在窗口列表：不静默删除，保留可诊断暂停态；重复 tick 不重复写事件
        self.enable(80)
        self.assertTrue(server._auto_register_new_window('s1', 100, term=True, origin='term_new'))
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            cfg['windows']['s1']['enrolled_at'] = time.time() - (server.AUTO_SPAWN_GRACE_SECONDS + 5)
            server._auto_cfg_write_locked(cfg)
        alive = {'pid': 100, 'proc': FakeProc(100), 'term': True}
        with mock.patch.object(server, 'list_windows', lambda: {'windows': []}), \
             mock.patch.object(server, '_managed_lookup', lambda sid: alive):
            server._auto_continue_tick()
            ev_n1 = len(server._auto_cfg_read()['events'])
            server._auto_continue_tick()
            ev_n2 = len(server._auto_cfg_read()['events'])
        rec = server._auto_cfg_read()['windows'].get('s1')
        self.assertIsNotNone(rec)
        self.assertEqual(rec.get('paused_reason'), 'startup_unseen')
        self.assertIn('超过', rec.get('last_error') or '')
        self.assertEqual(ev_n1, 1)
        self.assertEqual(ev_n2, ev_n1)

    def test_tick_lookup_exception_keeps_enrollment(self):
        # 查询临时异常不得当作“窗口消失”而删登记
        self.enable(80)
        self.assertTrue(server._auto_register_new_window('s1', 100, term=True, origin='term_new'))

        def boom(sid):
            raise RuntimeError('lookup boom')

        with mock.patch.object(server, 'list_windows', lambda: {'windows': []}), \
             mock.patch.object(server, '_managed_lookup', boom), \
             mock.patch.object(server, '_log_err', lambda *a, **k: None):
            server._auto_continue_tick()
        self.assertIn('s1', server._auto_cfg_read()['windows'])

    def _worker_common_patches(self, *, cont=None, verify=(True, ''), replace=None):
        cont = cont or {'ok': True, 'source': 'model', 'prompt': '请接续测试任务'}
        replace = replace or {'ok': True, 'sessionId': 'new-s1', 'pid': 201, 'term': False}
        snapshot = {'sid': 's1', 'pid': 100, 'key': 's1:100', 'label': 'W-s1', 'term': False,
                    'pct': 80.0, 'threshold': 80, 'epoch': server._auto_cfg_read()['epoch'],
                    'slot_id': 'slot1', 'gen': 0, 'enrolled_at': 0, 'size': 2,
                    'mtime_ns': 1, 'started_at': time.time(), 'last_asst': 1}
        return cont, replace, snapshot

    def test_worker_model_fail_local_fallback_not_auto_replaced(self):
        self.enable(80); self.enroll('s1', 100)
        cont, replace, snap = self._worker_common_patches(cont={'ok': True, 'source': 'local', 'prompt': 'local', 'warning': 'x'})
        with mock.patch.object(server, '_session_continuation', lambda sid: cont), \
             mock.patch.object(server, '_replace_window_with_prompt') as mrep, \
             mock.patch.object(server, '_auto_verify_snapshot', lambda s: (True, '')):
            r = server._auto_worker(snap)
        self.assertFalse(r.get('ok'))
        mrep.assert_not_called()
        rec = server._auto_cfg_read()['windows']['s1']
        self.assertEqual(rec['attempts'], 1)
        self.assertGreater(rec['next_retry_at'], time.time())

    def test_worker_success_records_event(self):
        self.enable(80); self.enroll('s1', 100)
        cont, replace, snap = self._worker_common_patches()
        with mock.patch.object(server, '_session_continuation', lambda sid: cont), \
             mock.patch.object(server, '_auto_verify_snapshot', lambda s: (True, '')), \
             mock.patch.object(server, '_replace_window_with_prompt', lambda sid, pid, prompt, auto=False, snapshot=None: replace):
            r = server._auto_worker(snap)
        self.assertTrue(r.get('ok'), r)
        evs = server._auto_cfg_read()['events']
        self.assertEqual(evs[-1]['status'], 'ok')
        self.assertEqual(evs[-1]['new_sid'], 'new-s1')

    def test_worker_stale_clears_inflight_no_failure(self):
        self.enable(80); self.enroll('s1', 100)
        cont, replace, snap = self._worker_common_patches()
        with mock.patch.object(server, '_session_continuation', lambda sid: cont), \
             mock.patch.object(server, '_auto_verify_snapshot', lambda s: (False, 'changed')), \
             mock.patch.object(server, '_replace_window_with_prompt') as mrep:
            r = server._auto_worker(snap)
        self.assertEqual(r.get('code'), 'stale')
        mrep.assert_not_called()
        rec = server._auto_cfg_read()['windows']['s1']
        self.assertEqual(rec['attempts'], 0)

    def test_worker_delivery_unknown_pauses_slot(self):
        self.enable(80); self.enroll('s1', 100)
        cont, replace, snap = self._worker_common_patches(replace={'ok': False, 'code': 'delivery_unknown', 'sessionId': 'new-s1', 'pid': 201, 'error': '未确认'})
        with mock.patch.object(server, '_session_continuation', lambda sid: cont), \
             mock.patch.object(server, '_auto_verify_snapshot', lambda s: (True, '')), \
             mock.patch.object(server, '_replace_window_with_prompt', lambda sid, pid, prompt, auto=False, snapshot=None: replace):
            r = server._auto_worker(snap)
        self.assertFalse(r.get('ok'))
        rec = server._auto_cfg_read()['windows']['s1']
        self.assertEqual(rec['paused_reason'], 'delivery_unknown')
        self.assertEqual(server._auto_cfg_read()['events'][-1]['status'], 'conflict')

    def test_retry_clears_pause_and_attempts(self):
        self.enable(80); self.enroll('s1', 100)
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            cfg['windows']['s1'].update({'attempts': 3, 'paused_reason': 'delivery_unknown', 'last_error': 'x'})
            server._auto_cfg_write_locked(cfg)
        r = server._auto_continue_retry('s1', 100)
        self.assertTrue(r.get('ok'))
        rec = server._auto_cfg_read()['windows']['s1']
        self.assertEqual(rec['attempts'], 0)
        self.assertEqual(rec['paused_reason'], '')

    def test_delivery_confirmation_matches_transcript(self):
        prompt = '请接续测试任务：核对  文件与下一步'
        f = self.tdir / 'new.jsonl'
        f.write_text(json.dumps({'type': 'user', 'timestamp': '2026-12-22T00:00:00.000Z',
                                 'message': {'role': 'user', 'content': [
            {'type': 'text', 'text': prompt}]}}, ensure_ascii=False) + '\n', encoding='utf-8')
        info = {'pid': 201, 'proc': FakeProc(201)}
        with mock.patch.object(server, '_managed_lookup', lambda sid: info), \
             mock.patch.object(server, '_find_session_file', lambda sid: f):
            ok, why, uts = server._auto_confirm_delivery('new-s1', 201, prompt, timeout=0.3)
        self.assertTrue(ok, why)
        self.assertGreater(uts, 0)
        with mock.patch.object(server, '_managed_lookup', lambda sid: info), \
             mock.patch.object(server, '_find_session_file', lambda sid: f):
            ok2, why2, _ = server._auto_confirm_delivery('new-s1', 201, '完全不同的提示词内容', timeout=0.1)
        self.assertFalse(ok2)

    def test_delivery_confirmation_waits_for_late_transcript(self):
        # 交付确认必须能等到转录稍后出现（模拟 CLI 冷启动后再写入）
        prompt = '请接续测试任务：延迟出现'
        f = self.tdir / 'late.jsonl'
        info = {'pid': 201, 'proc': FakeProc(201)}

        def writer():
            time.sleep(0.4)
            f.write_text(json.dumps({'type': 'user', 'timestamp': '2026-12-22T00:00:00.000Z',
                                     'message': {'role': 'user', 'content': [
                {'type': 'text', 'text': prompt}]}}, ensure_ascii=False) + '\n', encoding='utf-8')

        th = threading.Thread(target=writer)
        th.start()
        try:
            with mock.patch.object(server, '_managed_lookup', lambda sid: info), \
                 mock.patch.object(server, '_find_session_file', lambda sid: f):
                ok, why, uts = server._auto_confirm_delivery('new-s1', 201, prompt, timeout=3.0)
        finally:
            th.join()
        self.assertTrue(ok, why)
        self.assertGreater(uts, 0)

    def test_delivery_confirmation_process_exited(self):
        with mock.patch.object(server, '_managed_lookup', lambda sid: None):
            ok, why, _ = server._auto_confirm_delivery('new-s1', 201, '请接续', timeout=0.2)
        self.assertFalse(ok)
        self.assertEqual(why, 'process_exited')

    def test_transfer_slot_enrolled_before_prompt_ts(self):
        self.enable(80)
        self.enroll('s1', 100)
        # 固定小数位，避免 %S 截断把 assistant 秒级时间戳取整成 ≤ enrolled_at 的偶发误判
        prompt_ts = float(int(time.time()) - 1) + 0.2
        rec = server._auto_transfer_slot('s1', 100, 's2', 200, term=False, is_auto=True, user_ts=prompt_ts)
        self.assertLessEqual(rec['enrolled_at'], prompt_ts)
        self.assertEqual(rec['initial_user_ts'], prompt_ts)
        win = make_win(sid='s2', pid=200)
        act = self.transcript('s2', last_assistant_ts=time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(prompt_ts + 0.9)),
                              last_user_ts=time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(prompt_ts)))
        cfg = server._auto_cfg_read()
        # 助手回合晚于登记/提示词（过 no_new_turn 门）但早于最近接续时刻（接续后无进展）且无新用户消息 → chain_paused
        with mock.patch.object(server, '_find_session_file', lambda sid: self.tdir / (sid + '.jsonl')), \
             mock.patch.object(server, '_transcript_activity', lambda p: act), \
             mock.patch.object(server, '_pending_has', lambda key: False):
            (self.tdir / 's2.jsonl').write_text('{}\n', encoding='utf-8')
            ok, code, _ = server._auto_eval_window(win, rec, cfg, time.time(), {'s2': [win]})
        self.assertFalse(ok)
        self.assertEqual(code, 'chain_paused')

    def test_transfer_slot_manual_preserves_generation_auto_increments(self):
        self.enable(80)
        self.enroll('s1', 100)
        r1 = server._auto_transfer_slot('s1', 100, 's2', 200, term=False, is_auto=False)
        self.assertEqual(r1['generation'], 0)
        self.assertEqual(r1['slot_id'], server._auto_cfg_read()['windows']['s2']['slot_id'])
        r2 = server._auto_transfer_slot('s2', 200, 's3', 300, term=True, is_auto=True)
        self.assertEqual(r2['generation'], 1)
        self.assertEqual(len(r2['recent_continues']), 1)
        self.assertEqual(r2['term'], True)
        # 旧窗口未登记（开关前创建）→ 手动/自动都不产生新登记
        self.assertIsNone(server._auto_transfer_slot('nope', 1, 's4', 400, term=False, is_auto=True))
        self.assertNotIn('s4', server._auto_cfg_read()['windows'])

    def test_transcript_activity_last_assistant_ts(self):
        f = self.tdir / 'real.jsonl'
        lines = [
            json.dumps({'type': 'user', 'timestamp': '2026-12-21T10:00:00.000Z', 'message': {'role': 'user', 'content': 'hi'}}),
            json.dumps({'type': 'assistant', 'timestamp': '2026-12-21T10:00:05.000Z',
                        'message': {'role': 'assistant', 'model': 'm1', 'content': [{'type': 'text', 'text': 'ok'}],
                                    'usage': {'input_tokens': 10, 'cache_read_input_tokens': 90, 'cache_creation_input_tokens': 0}}}),
        ]
        f.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        act = server._transcript_activity(f)
        self.assertEqual(act['last_assistant_ts'], '2026-12-21T10:00:05.000Z')
        self.assertEqual(act['context_used'], 100)


class AutoHttpApiTests(unittest.TestCase):
    """隔离 HOME + 真实 server.py 子进程：GET/POST /api/auto_continue 持久化与参数校验。"""

    def setUp(self):
        sys.path.insert(0, str(REPO / 'tests'))
        from test_headless_backend import _ServerProc
        self.tmp = tempfile.TemporaryDirectory(prefix='helm-auto-http-')
        self.home = Path(self.tmp.name)
        self.srv = _ServerProc(self.home)
        self.srv.wait_ready()

    def tearDown(self):
        self.srv.stop()
        self.tmp.cleanup()

    def test_config_api_roundtrip_and_persistence(self):
        d = self.srv.get('/api/auto_continue')
        self.assertTrue(d.get('ok'))
        self.assertFalse(d['config']['enabled'])
        # 校验：非法阈值拒绝且不落盘
        for bad in ({'threshold': 59}, {'threshold': 91}, {'threshold': 70.5}, {'threshold': '80'}):
            r = self.srv.post('/api/auto_continue', bad)
            self.assertFalse(r.get('ok'), bad)
        r = self.srv.post('/api/auto_continue', {'enabled': True, 'threshold': 65})
        self.assertTrue(r.get('ok'), r)
        self.assertTrue(r['config']['enabled'])
        self.assertEqual(r['config']['threshold'], 65)
        self.assertTrue(r['config']['epoch'])
        # 再次 GET 仍持久化
        d2 = self.srv.get('/api/auto_continue')
        self.assertTrue(d2['config']['enabled'])
        self.assertEqual(d2['config']['threshold'], 65)
        cfgf = self.home / '.config' / 'claude-local-view' / 'auto_continue.json'
        self.assertTrue(cfgf.is_file())
        saved = json.loads(cfgf.read_text(encoding='utf-8'))
        self.assertEqual(saved['version'], server.AUTO_VERSION)
        self.assertEqual(saved['threshold'], 65)
        # 阈值更新（带 revision 乐观锁）
        rev = d2['config']['revision']
        r2 = self.srv.post('/api/auto_continue', {'threshold': 85, 'revision': rev - 1})
        self.assertFalse(r2.get('ok'))
        r3 = self.srv.post('/api/auto_continue', {'threshold': 85, 'revision': rev})
        self.assertTrue(r3.get('ok'), r3)
        self.assertEqual(r3['config']['threshold'], 85)
        # 写前快照生成
        snaps = list((self.home / '.claude').glob('snapshot-*-auto-continue/auto_continue.json'))
        self.assertTrue(snaps, '配置变动应留快照')
        # 关闭后清空纪元与登记
        r4 = self.srv.post('/api/auto_continue', {'enabled': False})
        self.assertTrue(r4.get('ok'))
        d5 = self.srv.get('/api/auto_continue')
        self.assertFalse(d5['config']['enabled'])
        self.assertEqual(d5['config']['epoch'], '')

    def test_draft_endpoint_validation(self):
        r = self.srv.post('/api/auto_continue/draft', {'sessionId': 's1', 'pid': 1, 'hasDraft': True})
        self.assertTrue(r.get('ok'), r)
        bad = self.srv.post('/api/auto_continue/draft', {'sessionId': 's1', 'pid': 1, 'hasDraft': 'yes'})
        self.assertFalse(bad.get('ok'))

    def test_cross_origin_rejected(self):
        import urllib.error
        import urllib.request
        port = self.srv.port
        req = urllib.request.Request(f'http://127.0.0.1:{port}/api/auto_continue',
                                     data=json.dumps({'enabled': True}).encode('utf-8'),
                                     headers={'Content-Type': 'application/json', 'Origin': 'http://evil.example'})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(cm.exception.code, 403)

    def test_retry_unknown_session_rejected(self):
        r = self.srv.post('/api/auto_continue/retry', {'sessionId': 'nope'})
        self.assertFalse(r.get('ok'))


class ScheduledGateTests(AutoTestBase):
    """P0-08 定时任务 ↔ 自动接续 窗口级互斥门回归。"""

    def setUp(self):
        super().setUp()
        with server.SCHED_AUTO_GATE_LOCK:
            server.SCHED_AUTO_GATE.clear()
        with server.SCHED_DISPATCH_LOCK:
            server.SCHED_DISPATCH.clear()
        with server.PENDING_LOCK:
            server.PENDING.clear()
            server._PENDING_INFLIGHT.clear()
            server._PENDING_GATES.clear()
            server._PENDING_LOADED = False
        with server._RECENT_LOCK:
            server._RECENT_SEND_IDS.clear()
        self.old_pending_cfg = server.PENDING_CFG
        server.PENDING_CFG = self.tdir / 'pending_queue.json'
        self.sent = []
        self.busy = False
        self.res = {'ok': True, 'via': 'stdin'}
        self.orig_fns = (server._managed_lookup, server._live_records_for_sid, server._window_busy,
                         server._deliver_now, server._ensure_pending_loop, server._find_session_file,
                         server._session_record_for, server._transcript_progress_after,
                         server._native_scheduled_tasks)
        base_info = lambda pid: {'pid': pid, 'cwd': '/tmp', 'model': 'm1', 'name': 'w',
                                 'skip_perms': True, 'term': False, 'via_router': False}
        server._managed_lookup = lambda sid: (base_info(100) if sid == 's1'
                                              else (base_info(201) if sid == 'new-s1' else None))
        server._live_records_for_sid = lambda sid: []
        server._window_busy = lambda sid, pid=None: self.busy
        server._deliver_now = lambda sid, pid_s, text, images=None, msg_uuid=None: (
            self.sent.append((sid, pid_s, text)) or dict(self.res))
        server._ensure_pending_loop = lambda: None
        server._find_session_file = lambda sid: None
        server._session_record_for = lambda sid, pid=None: {'sessionId': str(sid), 'pid': int(pid) if pid not in (None, '') else 100, 'status': 'idle', 'waitingFor': None}
        server._transcript_progress_after = lambda sid, since: True
        server._native_scheduled_tasks = lambda: []

    def tearDown(self):
        (server._managed_lookup, server._live_records_for_sid, server._window_busy,
         server._deliver_now, server._ensure_pending_loop, server._find_session_file,
         server._session_record_for, server._transcript_progress_after,
         server._native_scheduled_tasks) = self.orig_fns
        server.PENDING_CFG = self.old_pending_cfg
        with server.SCHED_AUTO_GATE_LOCK:
            server.SCHED_AUTO_GATE.clear()
        with server.SCHED_DISPATCH_LOCK:
            server.SCHED_DISPATCH.clear()
        with server.PENDING_LOCK:
            server.PENDING.clear()
            server._PENDING_INFLIGHT.clear()
            server._PENDING_GATES.clear()
            server._PENDING_LOADED = False
        super().tearDown()

    def _snap(self, cont=None, replace=None):
        cont = cont or {'ok': True, 'source': 'model', 'prompt': '请接续测试任务'}
        replace = replace or {'ok': True, 'sessionId': 'new-s1', 'pid': 201, 'term': False}
        snap = {'sid': 's1', 'pid': 100, 'key': 's1:100', 'label': 'W-s1', 'term': False,
                'pct': 80.0, 'threshold': 80, 'epoch': server._auto_cfg_read()['epoch'],
                'slot_id': 'slot1', 'gen': 0, 'enrolled_at': 0, 'size': 2,
                'mtime_ns': 1, 'started_at': time.time(), 'last_asst': 1}
        return cont, replace, snap

    def test_sched_claim_blocks_auto_claim(self):
        tok = server._sched_gate_sched_claim('s1', '夜班定时任务', wait=0)
        self.assertTrue(tok)
        tok2, why = server._auto_gate_claim('s1', 100)
        self.assertEqual(tok2, '')
        self.assertIn('定时任务', why)
        server._sched_gate_release('s1', tok)
        tok3, why3 = server._auto_gate_claim('s1', 100)
        self.assertTrue(tok3, why3)
        server._sched_gate_release('s1', tok3)
        self.assertNotIn('s1', server.SCHED_AUTO_GATE)

    def test_worker_aborts_when_scheduled_claim_held(self):
        self.enable(80); self.enroll('s1', 100)
        tok = server._sched_gate_sched_claim('s1', '夜班定时任务', wait=0)
        try:
            cont, replace, snap = self._snap()
            with mock.patch.object(server, '_session_continuation', lambda sid: cont), \
                 mock.patch.object(server, '_auto_verify_snapshot', lambda s: (True, '')), \
                 mock.patch.object(server, '_replace_window_with_prompt') as mrep:
                r = server._auto_worker(snap)
            self.assertFalse(r.get('ok'))
            self.assertEqual(r.get('code'), 'scheduled')
            mrep.assert_not_called()
            rec = server._auto_cfg_read()['windows']['s1']
            self.assertEqual(rec['attempts'], 0)
            self.assertIsNone(rec['in_flight'])
        finally:
            server._sched_gate_release('s1', tok)

    def test_worker_holds_gate_during_replace_and_releases(self):
        self.enable(80); self.enroll('s1', 100)
        cont, replace, snap = self._snap()
        seen = {}

        def fake_replace(sid, pid, prompt, auto=False, snapshot=None):
            with server.SCHED_AUTO_GATE_LOCK:
                seen['owner'] = (server.SCHED_AUTO_GATE.get('s1') or {}).get('owner')
            return replace

        with mock.patch.object(server, '_session_continuation', lambda sid: cont), \
             mock.patch.object(server, '_auto_verify_snapshot', lambda s: (True, '')), \
             mock.patch.object(server, '_replace_window_with_prompt', fake_replace):
            r = server._auto_worker(snap)
        self.assertTrue(r.get('ok'), r)
        self.assertEqual(seen.get('owner'), 'auto')
        self.assertNotIn('s1', server.SCHED_AUTO_GATE)

    def test_scheduled_send_yields_to_auto_dispatch_claim(self):
        tok, why = server._auto_gate_claim('s1', 100)
        self.assertTrue(tok, why)
        try:
            with mock.patch.object(server, 'SCHED_AUTO_CLAIM_WAIT', 0.15):
                r = server.send_to_session('s1', '夜班任务正文', pid=100, sched_label='夜班任务')
            self.assertFalse(r.get('ok'))
            self.assertEqual(r.get('code'), 'auto_continuation_in_flight')
            self.assertEqual(self.sent, [])
            self.assertEqual(server._pending_all_pub(), [])
        finally:
            server._sched_gate_release('s1', tok)
        r2 = server.send_to_session('s1', '夜班任务正文', pid=100, sched_label='夜班任务')
        self.assertTrue(r2.get('ok'), r2)
        self.assertEqual(self.sent, [('s1', '100', '夜班任务正文')])
        with server.SCHED_DISPATCH_LOCK:
            self.assertIn(('s1', '100'), server.SCHED_DISPATCH)
        self.assertNotIn('s1', server.SCHED_AUTO_GATE)
        # 刚投递（状态尚未翻成 running）的宽限期内，自动接续也不得派发
        tok3, why3 = server._auto_gate_claim('s1', 100)
        self.assertEqual(tok3, '')
        self.assertIn('定时任务', why3)

    def test_scheduled_send_queued_holds_gate_until_delivered(self):
        self.busy = True
        r = server.send_to_session('s1', '排队任务', pid=100, sched_label='夜班任务')
        self.assertTrue(r.get('ok') and r.get('queued'), r)
        self.assertTrue(server._sched_gate_sched_owner('s1'))
        self.assertEqual(self.sent, [])
        tok, why = server._auto_gate_claim('s1', 100)
        self.assertEqual(tok, '')
        self.assertIn('定时任务', why)
        self.busy = False
        server._pending_flush_tick()
        self.assertEqual(self.sent, [('s1', '100', '排队任务')])
        with server.SCHED_DISPATCH_LOCK:
            self.assertIn(('s1', '100'), server.SCHED_DISPATCH)
        self.assertEqual(server._sched_gate_sched_owner('s1'), '')
        self.assertEqual(server._pending_all_pub(), [])

    def test_recall_releases_scheduled_gate(self):
        self.busy = True
        r = server.send_to_session('s1', '排队任务', pid=100, sched_label='夜班任务')
        self.assertTrue(r.get('queued'))
        self.assertTrue(server._sched_gate_sched_owner('s1'))
        rec = server._pending_recall('s1', 100)
        self.assertTrue(rec.get('ok'))
        self.assertEqual(server._sched_gate_sched_owner('s1'), '')

    def test_follow_slot_to_new_window_after_auto_transfer(self):
        self.enable(80); self.enroll('s1', 100)
        rec = server._auto_transfer_slot('s1', 100, 'new-s1', 201, False, is_auto=True,
                                         user_ts=time.time())
        self.assertTrue(rec)
        old_lookup = server._managed_lookup
        server._managed_lookup = lambda sid: None if sid == 's1' else old_lookup(sid)
        self.assertEqual(server._sched_follow_window('s1', '100'), ('new-s1', '201'))
        r = server.send_to_session('s1', '夜班任务', pid=100, sched_label='夜班任务')
        self.assertTrue(r.get('ok'), r)
        self.assertEqual(self.sent, [('new-s1', '201', '夜班任务')])
        self.assertNotIn('s1', server.SCHED_AUTO_GATE)
        self.assertNotIn('new-s1', server.SCHED_AUTO_GATE)

    def test_old_state_ok_rejects_fresh_scheduled_dispatch(self):
        w = make_win(sid='s1', pid=100)
        server._mark_scheduled_dispatch('s1', 100, '夜班任务')
        with mock.patch.object(server, 'list_windows', lambda: {'windows': [w]}), \
             mock.patch.object(server, '_pending_has', lambda key: False):
            ok, why = server._auto_old_state_ok('s1', '100')
        self.assertFalse(ok)
        self.assertIn('定时任务', why)

    def test_eval_blocks_when_scheduled_claim_held(self):
        w = make_win(sid='s1', pid=100)
        cfg = self.enable(80)
        self.enroll('s1', 100)
        rec = cfg['windows'].get('s1') or server._auto_cfg_read()['windows']['s1']
        act = self.transcript('s1')
        tok = server._sched_gate_sched_claim('s1', '夜班任务', wait=0)
        try:
            with mock.patch.object(server, '_find_session_file', lambda sid: self.tdir / (sid + '.jsonl')), \
                 mock.patch.object(server, '_transcript_activity', lambda p: act), \
                 mock.patch.object(server, '_pending_has', lambda key: False):
                (self.tdir / 's1.jsonl').write_text('{}\n', encoding='utf-8')
                ok, code, _ = server._auto_eval_window(w, rec, cfg, time.time(), {'s1': [w]})
            self.assertFalse(ok)
            self.assertEqual(code, 'scheduled')
        finally:
            server._sched_gate_release('s1', tok)

    def test_native_fresh_fired_blocks_auto_claim(self):
        now = time.time()
        tasks = [{'id': 't1', 'createdBySessionId': 's1', 'createdByPid': 100,
                  'prompt': '【夜班巡检】先读状态文件', 'lastFiredAt': now}]
        server._native_scheduled_tasks = lambda: tasks
        tok, why = server._auto_gate_claim('s1', 100, since_ts=now - 1)
        self.assertEqual(tok, '')
        self.assertIn('定时任务', why)
        # 10s 刚触发宽限过后：原生任务不再静态阻止自动接续（任务状态改由接续提示词携带）
        tasks[0]['lastFiredAt'] = now - 60
        tok2, why2 = server._auto_gate_claim('s1', 100, since_ts=now - 1)
        self.assertTrue(tok2, why2)
        server._sched_gate_release('s1', tok2)
        # 项目匹配：创建者是别的会话/进程，但 createdInProject 与窗口 cwd 相同 → 刚触发同样阻止
        tasks[0].update({'createdBySessionId': 'other', 'createdByPid': 999,
                         'createdInProject': '/tmp', 'lastFiredAt': now})
        server._session_record_for = lambda sid, pid=None: {
            'sessionId': str(sid), 'pid': 100, 'status': 'idle', 'waitingFor': None, 'cwd': '/tmp'}
        tok3, why3 = server._auto_gate_claim('s1', 100, since_ts=now - 1)
        self.assertEqual(tok3, '')
        self.assertIn('定时任务', why3)

    def test_auto_gate_rejects_when_delivery_gen_changes_mid_check(self):
        orig = server._sched_busy_fresh
        def racing_check(sid, pid_s, since_ts=0.0, win=None, strict=False):
            server._sched_delivery_bump(str(sid))
            return ''
        server._sched_busy_fresh = racing_check
        try:
            tok, why = server._auto_gate_claim('s1', 100, since_ts=0)
        finally:
            server._sched_busy_fresh = orig
        self.assertEqual(tok, '')
        self.assertIn('复核期间', why)

    def test_sched_tokens_expire_per_token_not_whole_record(self):
        mono = time.monotonic()
        with server.SCHED_AUTO_GATE_LOCK:
            server.SCHED_AUTO_GATE['s1'] = {
                'owner': 'sched', 'label': '任务',
                'tokens': {'old': mono - server.SCHED_SCHED_TOKEN_TTL - 5, 'new': mono},
                'since': mono - server.SCHED_SCHED_TOKEN_TTL - 5}
        try:
            self.assertEqual(server._sched_gate_sched_owner('s1'), '任务')
            with server.SCHED_AUTO_GATE_LOCK:
                toks = dict((server.SCHED_AUTO_GATE.get('s1') or {}).get('tokens') or {})
            self.assertIn('new', toks)
            self.assertNotIn('old', toks)
            tok, why = server._auto_gate_claim('s1', 100)
            self.assertEqual(tok, '')
            self.assertIn('定时任务', why)
        finally:
            with server.SCHED_AUTO_GATE_LOCK:
                server.SCHED_AUTO_GATE.pop('s1', None)

    def test_auto_token_expiry_blocks_commit_check(self):
        tok = uuid.uuid4().hex[:12]
        with server.SCHED_AUTO_GATE_LOCK:
            server.SCHED_AUTO_GATE['s1'] = {
                'owner': 'auto', 'token': tok, 'label': '自动接续',
                'since': time.monotonic() - server.SCHED_AUTO_CLAIM_TTL - 1}
        try:
            self.assertFalse(server._auto_gate_owned('s1', tok))
            tok2, why2 = server._auto_gate_claim('s1', 100)
            self.assertTrue(tok2, why2)
            server._sched_gate_release('s1', tok2)
        finally:
            with server.SCHED_AUTO_GATE_LOCK:
                server.SCHED_AUTO_GATE.pop('s1', None)

    def test_eval_allows_native_scheduled_task_with_context(self):
        w = make_win(sid='s1', pid=100, cwd='/proj')
        cfg = self.enable(80); self.enroll('s1', 100)
        rec = server._auto_cfg_read()['windows']['s1']
        act = self.transcript('s1')
        now = time.time()
        orig = server._native_scheduled_tasks
        server._native_scheduled_tasks = lambda: [
            {'id': 'n1', 'createdBySessionId': 'other', 'createdByPid': 999,
             'createdInProject': '/proj', 'cron': '37 8 * * *', 'recurring': True,
             'createdAt': int((now - 86400) * 1000), 'lastFiredAt': int((now - 3600) * 1000),
             'prompt': '【每日情报】检查任务队列并推进下一步'}]
        try:
            with mock.patch.object(server, '_find_session_file', lambda sid: self.tdir / (sid + '.jsonl')), \
                 mock.patch.object(server, '_transcript_activity', lambda p: act), \
                 mock.patch.object(server, '_pending_has', lambda key: False):
                (self.tdir / 's1.jsonl').write_text('{}\n', encoding='utf-8')
                ok, code, txt = server._auto_eval_window(w, rec, cfg, time.time(), {'s1': [w]})
                ctx = server._auto_scheduled_context('s1', 100, cwd='/proj')
            self.assertTrue(ok, (code, txt))
            self.assertIn('每日情报', ctx)
            self.assertIn('37 8 * * *', ctx)
            self.assertIn('每天 08:37', ctx)
            self.assertIn('时间窗=', ctx)
            self.assertIn('下次计划=', ctx)
            self.assertIn('上次触发=', ctx)
            self.assertIn('还要做=', ctx)
        finally:
            server._native_scheduled_tasks = orig


    def test_old_state_ok_unknown_status_keeps_window(self):
        w = make_win(sid='s1', pid=100)
        orig = server._session_record_for
        server._session_record_for = lambda sid, pid=None: None
        try:
            with mock.patch.object(server, 'list_windows', lambda: {'windows': [w]}), \
                 mock.patch.object(server, '_pending_has', lambda key: False):
                ok, why = server._auto_old_state_ok('s1', '100')
            self.assertFalse(ok)
            self.assertIn('状态未知', why)
        finally:
            server._session_record_for = orig

    def test_follow_slot_multigeneration_lineage(self):
        self.enable(80); self.enroll('s1', 100)
        server._auto_transfer_slot('s1', 100, 'b', 200, False, is_auto=True, user_ts=time.time())
        server._auto_transfer_slot('b', 200, 'c', 300, False, is_auto=True, user_ts=time.time())
        old_lookup = server._managed_lookup
        server._managed_lookup = lambda sid: ({'pid': 300} if sid == 'c' else None)
        try:
            self.assertEqual(server._sched_follow_window('s1', '100'), ('c', '300'))
        finally:
            server._managed_lookup = old_lookup


class ScheduledContextTests(AutoTestBase):
    """自动接续携带定时任务要求/剩余时间/下一步（用户 2026-12-22 令）。"""

    def setUp(self):
        super().setUp()
        self.old_custom = server.CUSTOM_TASKS
        server.CUSTOM_TASKS = self.tdir / 'custom_tasks.json'
        with server.SCHED_AUTO_GATE_LOCK:
            server.SCHED_AUTO_GATE.clear()
        with server.SCHED_DISPATCH_LOCK:
            server.SCHED_DISPATCH.clear()

    def tearDown(self):
        server.CUSTOM_TASKS = self.old_custom
        with server.SCHED_AUTO_GATE_LOCK:
            server.SCHED_AUTO_GATE.clear()
        with server.SCHED_DISPATCH_LOCK:
            server.SCHED_DISPATCH.clear()
        super().tearDown()

    def _write_custom(self, tasks):
        server.CUSTOM_TASKS.parent.mkdir(parents=True, exist_ok=True)
        server.CUSTOM_TASKS.write_text(json.dumps({'tasks': tasks}, ensure_ascii=False), encoding='utf-8')

    def _task(self, **kw):
        now_ms = int(time.time() * 1000)
        t = {'id': 'T1', 'title': '12小时值守', 'kind': 'once',
             'description': '每 10 分钟检查一次进度，结果写入 夜班进度.md，未完成不要提前结束。',
             'windowSessionId': 's1', 'windowPid': 100, 'enabled': True,
             'startAt': now_ms - 60000, 'endAt': now_ms + 12 * 3600 * 1000,
             'cron': '', 'time': '', 'weekday': None, 'onceFired': False}
        t.update(kw)
        return t

    def test_context_contains_requirement_and_remaining_time(self):
        self._write_custom([self._task()])
        ctx = server._auto_scheduled_context('s1', 100)
        self.assertTrue(ctx, '应生成定时任务延续上下文')
        self.assertIn('定时任务状态恢复上下文', ctx)
        self.assertNotIn('必须继续执行', ctx)
        self.assertNotIn('重新建立', ctx)
        self.assertIn('12小时值守', ctx)
        self.assertIn('夜班进度.md', ctx)
        self.assertIn('剩余约', ctx)
        self.assertIn('小时', ctx)
        self.assertIn('结束=', ctx)

    def test_context_empty_for_unrelated_or_disabled_but_includes_fired_once(self):
        self._write_custom([self._task(windowSessionId='other')])
        self.assertEqual(server._auto_scheduled_context('s1', 100), '')
        self._write_custom([self._task(enabled=False)])
        self.assertEqual(server._auto_scheduled_context('s1', 100), '')
        # 已触发≠已完成：仍携带状态与剩余时间（GPT 评审 P0-01）
        self._write_custom([self._task(onceFired=True)])
        ctx = server._auto_scheduled_context('s1', 100)
        self.assertIn('已触发', ctx)
        self.assertIn('完成状态未知', ctx) if '完成状态未知' in ctx else self.assertIn('未知', ctx)

    def test_context_native_scheduled_task(self):
        tasks = [{'id': 'n1', 'createdBySessionId': 's1', 'createdByPid': 100, 'cron': '*/30 * * * *',
                  'recurring': True, 'prompt': '【夜间巡检】检查任务队列并推进下一步'}]
        orig = server._native_scheduled_tasks
        server._native_scheduled_tasks = lambda: tasks
        try:
            ctx = server._auto_scheduled_context('s1', 100)
        finally:
            server._native_scheduled_tasks = orig
        self.assertIn('夜间巡检', ctx)
        self.assertIn('检查任务队列并推进下一步', ctx)
        self.assertIn('*/30 * * * *', ctx)
        self.assertIn('来源=Claude Code 原生定时任务', ctx)
        self.assertIn('还要做=', ctx)

    def test_context_native_project_binding_progress_and_window(self):
        now = time.time()
        tasks = [{'id': 'n2', 'createdBySessionId': 'other-sess', 'createdByPid': 999,
                  'createdInProject': '/proj', 'cron': '37 8 * * *', 'recurring': True,
                  'createdAt': int((now - 2 * 86400) * 1000), 'maxAgeMs': 30 * 86400 * 1000,
                  'lastFiredAt': int((now - 3600) * 1000),
                  'prompt': '执行每日情报任务：产出 每日情报_YYYYMMDD.md'}]
        orig = server._native_scheduled_tasks
        server._native_scheduled_tasks = lambda: tasks
        transcript = self.tdir / 's1.jsonl'
        rows = [
            {'type': 'user', 'isMeta': True, 'wakeupSource': 'schedule_wakeup',
             'message': {'role': 'user', 'content': [{'type': 'text', 'text': '执行每日情报任务：产出 每日情报_YYYYMMDD.md'}]}},
            {'type': 'assistant', 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': '今日情报已完成：产出 每日情报_20261222.md，入池 1 条。'}]}},
            {'type': 'user', 'message': {'role': 'user', 'content': '另外帮我看看输入法'}},
            {'type': 'assistant', 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': '输入法后续回复不应计入任务进度'}]}},
        ]
        transcript.write_text('\n'.join(json.dumps(x, ensure_ascii=False) for x in rows) + '\n', encoding='utf-8')
        orig_find = server._find_session_file
        server._find_session_file = lambda sid: transcript
        try:
            self.assertEqual([t['id'] for t in server._native_tasks_for_window('s1', 100, cwd='/proj')], ['n2'])
            self.assertEqual(server._native_tasks_for_window('s1', 100, cwd='/other'), [])
            ctx = server._auto_scheduled_context('s1', 100, cwd='/proj')
        finally:
            server._native_scheduled_tasks = orig
            server._find_session_file = orig_find
        self.assertIn('每日情报任务', ctx)
        self.assertIn('37 8 * * *（每天 08:37）', ctx)
        self.assertIn('时间窗=开始', ctx)
        self.assertIn('到期', ctx)
        self.assertIn('上次触发=', ctx)
        self.assertIn('下次计划=', ctx)
        self.assertIn('最近进度', ctx)
        self.assertIn('今日情报已完成', ctx)
        self.assertNotIn('输入法后续回复不应计入任务进度', ctx)

    def test_migrate_custom_tasks_after_replacement(self):
        self._write_custom([self._task(), self._task(id='T2', windowSessionId='other')])
        res = server._auto_migrate_custom_tasks('s1', 100, 'new-s1', 201)
        self.assertTrue(res.get('ok'), res)
        self.assertEqual(res.get('changed'), 1)
        data = json.loads(server.CUSTOM_TASKS.read_text(encoding='utf-8'))
        rows = {t['id']: t for t in data['tasks']}
        self.assertEqual((rows['T1']['windowSessionId'], rows['T1']['windowPid']), ('new-s1', 201))
        self.assertEqual((rows['T2']['windowSessionId'], rows['T2']['windowPid']), ('other', 100))
        self.assertEqual(rows['T1']['cron'], '')

    def test_worker_appends_scheduled_context_to_prompt(self):
        self.enable(80); self.enroll('s1', 100)
        self._write_custom([self._task()])
        cont = {'ok': True, 'source': 'model', 'prompt': '基础接续提示：继续原任务'}
        replace = {'ok': True, 'sessionId': 'new-s1', 'pid': 201, 'term': False}
        snap = {'sid': 's1', 'pid': 100, 'key': 's1:100', 'label': 'W-s1', 'term': False,
                'pct': 80.0, 'threshold': 80, 'epoch': server._auto_cfg_read()['epoch'],
                'slot_id': 'slot1', 'gen': 0, 'enrolled_at': 0, 'size': 2,
                'mtime_ns': 1, 'started_at': time.time(), 'last_asst': 1}
        seen = {}

        def fake_replace(sid, pid, prompt, auto=False, snapshot=None):
            seen['prompt'] = prompt
            return replace

        with mock.patch.object(server, '_session_continuation', lambda sid: cont), \
             mock.patch.object(server, '_auto_verify_snapshot', lambda s: (True, '')), \
             mock.patch.object(server, '_replace_window_with_prompt', fake_replace):
            r = server._auto_worker(snap)
        self.assertTrue(r.get('ok'), r)
        p = seen.get('prompt') or ''
        self.assertTrue(p.startswith('基础接续提示：继续原任务'), p[:50])
        self.assertIn('定时任务状态恢复上下文', p)
        self.assertIn('夜班进度.md', p)
        self.assertIn('剩余约', p)

    def test_worker_appends_native_context_with_cwd(self):
        self.enable(80); self.enroll('s1', 100)
        orig = server._native_scheduled_tasks
        server._native_scheduled_tasks = lambda: [{
            'id': 'n2', 'createdBySessionId': 'other', 'createdByPid': 999,
            'createdInProject': '/proj', 'cron': '37 8 * * *', 'recurring': True,
            'prompt': '【每日情报】任务正文'}]
        cont = {'ok': True, 'source': 'model', 'prompt': '基础接续提示'}
        replace = {'ok': True, 'sessionId': 'new-s1', 'pid': 201, 'term': False}
        snap = {'sid': 's1', 'pid': 100, 'key': 's1:100', 'label': 'W-s1', 'term': False,
                'cwd': '/proj', 'pct': 80.0, 'threshold': 80, 'epoch': server._auto_cfg_read()['epoch'],
                'slot_id': 'slot1', 'gen': 0, 'enrolled_at': 0, 'size': 2,
                'mtime_ns': 1, 'started_at': time.time(), 'last_asst': 1}
        seen = {}

        def fake_replace(sid, pid, prompt, auto=False, snapshot=None):
            seen['prompt'] = prompt
            return replace

        try:
            with mock.patch.object(server, '_session_continuation', lambda sid: cont), \
                 mock.patch.object(server, '_auto_verify_snapshot', lambda s: (True, '')), \
                 mock.patch.object(server, '_replace_window_with_prompt', fake_replace):
                r = server._auto_worker(snap)
        finally:
            server._native_scheduled_tasks = orig
        self.assertTrue(r.get('ok'), r)
        p = seen.get('prompt') or ''
        self.assertTrue(p.startswith('基础接续提示'), p[:50])
        self.assertIn('定时任务状态恢复上下文', p)
        self.assertIn('【每日情报】任务正文', p)
        self.assertIn('每天 08:37', p)

    def test_scheduler_deferred_task_retries_same_trigger_once(self):
        self._write_custom([self._task(id='T9', kind='cron', cron='* * * * *',
                                       startAt=None, endAt=None, title='周期任务')])
        calls = []
        orig_send = server.send_to_session
        orig_sweep = server._one_shot_archive_sweep
        server._one_shot_archive_sweep = lambda: []
        def fake_send(sid, text, pid=None, sched_label=''):
            calls.append('send')
            if len(calls) == 1:
                return {'ok': False, 'code': 'auto_continuation_in_flight', 'error': '让行'}
            return {'ok': True, 'queued': False}
        server.send_to_session = fake_send
        try:
            now = datetime.datetime.now()
            server._custom_scheduler_tick(now)
            data = json.loads(server.CUSTOM_TASKS.read_text(encoding='utf-8'))
            self.assertEqual(data['tasks'][0].get('lastResult'), 'deferred')
            self.assertEqual(data['tasks'][0].get('deferredKey'), now.strftime('%Y%m%d%H%M'))
            self.assertFalse(data['tasks'][0].get('onceFired'))
            server._custom_scheduler_tick(now)   # 同一 key 重试
            self.assertEqual(calls, ['send', 'send'])
            data = json.loads(server.CUSTOM_TASKS.read_text(encoding='utf-8'))
            self.assertEqual(data['tasks'][0].get('lastResult'), 'ok')
            self.assertNotIn('deferredKey', data['tasks'][0])
        finally:
            server.send_to_session = orig_send
            server._one_shot_archive_sweep = orig_sweep


class TrustAndLifecycleTests(AutoTestBase):
    def test_claude_dir_trusted_reads_project_flag(self):
        # HOME 在 AutoTestBase 指向临时目录：按 ~/.claude.json projects[realpath].hasTrustDialogAccepted 判定
        proj = self.tdir / 'proj'; proj.mkdir()
        no = self.tdir / 'no'; no.mkdir()
        (self.tdir / '.claude.json').write_text(json.dumps({'projects': {
            os.path.realpath(str(proj)): {'hasTrustDialogAccepted': True},
            os.path.realpath(str(no)): {'hasTrustDialogAccepted': False},
        }}), encoding='utf-8')
        self.assertTrue(server._claude_dir_trusted(str(proj)))
        self.assertFalse(server._claude_dir_trusted(str(no)))
        self.assertFalse(server._claude_dir_trusted(str(self.tdir / 'missing')))
        # 配置文件损坏/缺失 → 保守按未信任
        (self.tdir / '.claude.json').write_text('{broken', encoding='utf-8')
        self.assertFalse(server._claude_dir_trusted(str(proj)))

    def test_eval_blocks_untrusted_term_window(self):
        # TERM_TRUST_DEFAULT=False（旧行为）才拦；默认已允许
        self.enable(80); self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, cwd=str(self.tdir))
        cfg = server._auto_cfg_read()
        act = self.transcript('s1')
        with mock.patch.object(server, '_claude_dir_trusted', lambda cwd: False), \
             mock.patch.object(server, 'TERM_TRUST_DEFAULT', False):
            ok, code, text = self.patched_eval(w, cfg['windows']['s1'], cfg, act)
        self.assertFalse(ok)
        self.assertEqual(code, 'workspace_untrusted')
        self.assertIn('信任', text)

    def test_eval_allows_untrusted_term_window_by_default(self):
        # 2026-12-23 用户令：默认允许 — 未信任目录/未点「信任并继续」也放行
        self.enable(80); self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, cwd=str(self.tdir))
        cfg = server._auto_cfg_read()
        act = self.transcript('s1')
        with mock.patch.object(server, '_claude_dir_trusted', lambda cwd: False):
            ok, code, text = self.patched_eval(w, cfg['windows']['s1'], cfg, act)
        self.assertTrue(ok, code)
        self.assertEqual(code, 'ready')

    def test_eval_allows_trusted_term_window_past_trust_check(self):
        self.enable(80); self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, cwd=str(self.tdir))
        cfg = server._auto_cfg_read()
        act = self.transcript('s1')
        with mock.patch.object(server, '_claude_dir_trusted', lambda cwd: True):
            ok, code, _ = self.patched_eval(w, cfg['windows']['s1'], cfg, act)
        self.assertTrue(ok, code)
        self.assertEqual(code, 'ready')

    def test_register_new_window_same_pid_idempotent_keeps_enrolled_at(self):
        self.enable(80)
        self.assertTrue(server._auto_register_new_window('s1', 100, term=True, origin='term_new'))
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            cfg['windows']['s1']['enrolled_at'] = 123.0
            server._auto_cfg_write_locked(cfg)
        self.assertTrue(server._auto_register_new_window('s1', 100, term=True, origin='again'))
        rec = server._auto_cfg_read()['windows']['s1']
        self.assertEqual(rec['enrolled_at'], 123.0)
        self.assertEqual(rec['origin'], 'term_new')

    def test_tick_prunes_when_managed_pid_mismatch(self):
        # 同 sid 但 MANAGED 的 PID 与登记不一致 → 不视为同一进程，清理旧登记
        self.enable(80)
        self.assertTrue(server._auto_register_new_window('s1', 100, term=True, origin='term_new'))
        with mock.patch.object(server, 'list_windows', lambda: {'windows': []}), \
             mock.patch.object(server, '_managed_lookup', lambda sid: {'pid': 999, 'proc': FakeProc(999), 'term': True}):
            server._auto_continue_tick()
        self.assertNotIn('s1', server._auto_cfg_read()['windows'])

    def test_paused_startup_unseen_not_silently_resumed_when_window_appears(self):
        self.enable(80); self.enroll('s1', 100, term=True)
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            cfg['windows']['s1'].update({'paused_reason': 'startup_unseen', 'last_error': '超过宽限不可见'})
            server._auto_cfg_write_locked(cfg)
        w = make_win('s1', 100, term=True, cwd='/tmp')
        cfg = server._auto_cfg_read()
        ok, code, text = server._auto_eval_window(w, cfg['windows']['s1'], cfg, time.time(), {'s1': [w]})
        self.assertFalse(ok)
        self.assertEqual(code, 'startup_unseen')
        self.assertIn('超过宽限不可见', text)
        # 手动重试才清除暂停
        r = server._auto_continue_retry('s1', 100)
        self.assertTrue(r.get('ok'))
        self.assertEqual(server._auto_cfg_read()['windows']['s1']['paused_reason'], '')

    def test_trust_consent_allows_untrusted_term_eval(self):
        # 未信任目录被 workspace_untrusted 挡住；用户点「信任并继续」记录同意后放行
        self.enable(80); self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, cwd=str(self.tdir))
        cfg = server._auto_cfg_read(); act = self.transcript('s1')
        with mock.patch.object(server, '_claude_dir_trusted', lambda cwd: False), \
             mock.patch.object(server, 'TERM_TRUST_DEFAULT', False):
            ok, code, _ = self.patched_eval(w, cfg['windows']['s1'], cfg, act)
            self.assertFalse(ok); self.assertEqual(code, 'workspace_untrusted')
            self.assertTrue(server._auto_trust_consent_add(str(self.tdir), label='s1'))
            ok2, code2, _ = self.patched_eval(w, cfg['windows']['s1'], cfg, act)
        self.assertTrue(ok2, code2)
        self.assertEqual(code2, 'ready')

    def test_auto_continue_trust_endpoint_records_consent(self):
        self.enable(80); self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, cwd=str(self.tdir))
        with mock.patch.object(server, 'list_windows', lambda: {'windows': [w]}):
            r = server._auto_continue_trust({'sessionId': 's1', 'pid': 100})
        self.assertTrue(r.get('ok'), r)
        self.assertTrue(server._auto_trust_consented(str(self.tdir)))
        w2 = make_win('s2', 200, term=False, cwd=str(self.tdir))
        with mock.patch.object(server, 'list_windows', lambda: {'windows': [w2]}):
            r2 = server._auto_continue_trust({'sessionId': 's2', 'pid': 200})
        self.assertFalse(r2.get('ok'))

    def test_term_auto_trust_watcher_presses_yes_only_on_dialog(self):
        class TS:
            def __init__(self, text=b''):
                self.cond = threading.Condition()
                self.buf = bytearray(text)
                self.closed = False
                self.writes = []
            def write(self, data):
                self.writes.append(bytes(data)); return True

        dialog = ('Quick safety check: Is this a project you created or one you trust?\n'
                  '\x1b[36m❯ No, exit\x1b[0m\n  Yes, I trust this folder\nEnter to confirm · Esc to cancel\n').encode('utf-8')
        ts = TS(dialog)
        sleeps = []
        with mock.patch.object(server.time, 'sleep', lambda s: sleeps.append(s)):
            server._term_auto_trust_watcher(ts, timeout=1.0)
        # 2026-12-23 真机探针：先等确认页输入就绪（过早发键会被判成 No, exit），箭头与回车再分两次写入
        self.assertEqual(ts.writes, [b'\x1b[B', b'\r'])
        self.assertEqual(sleeps, [server.AUTO_TRUST_READY_DELAY, server.AUTO_TRUST_ARROW_GAP])
        ts2 = TS('Cultivating… 正在思考中\n'.encode('utf-8'))
        server._term_auto_trust_watcher(ts2, timeout=0.5)
        self.assertEqual(ts2.writes, [])


class RemindTests(AutoTestBase):
    """阈值提醒（2026-12-24）：勾选项默认勾选、达标注入停等、防重/重臂/冷却、安全准入（GPT 发版评审整改回归）。"""

    def test_remind_default_checked(self):
        self.assertTrue(server._auto_continue_state()['config']['remind_enabled'])

    def test_norm_defaults_remind_true_for_legacy_cfg(self):
        cfg = server._auto_default_cfg()
        cfg.pop('remind_enabled', None)
        d = server._auto_norm_cfg(cfg)
        self.assertTrue(d['remind_enabled'])

    def test_norm_preserves_remind_fields(self):
        cfg = server._auto_default_cfg()
        cfg['enabled'] = True
        cfg['epoch'] = 'e1'
        cfg['windows'] = {'s1': {'pid': 1, 'term': True, 'reminded_at_pct': 85.0,
                                 'reminded_threshold': 80, 'reminded_ts': 123.0, 'remind_phase': 'sent'}}
        d = server._auto_norm_cfg(cfg)
        rec = d['windows']['s1']
        self.assertEqual(rec['reminded_threshold'], 80)
        self.assertEqual(rec['reminded_at_pct'], 85.0)
        self.assertEqual(rec['reminded_ts'], 123.0)
        self.assertEqual(rec['remind_phase'], 'sent')

    def test_norm_bad_remind_values_do_not_crash(self):
        cfg = server._auto_default_cfg()
        cfg['enabled'] = True
        cfg['epoch'] = 'e1'
        cfg['windows'] = {'s1': {'pid': 1, 'term': True, 'reminded_at_pct': 'oops',
                                 'reminded_threshold': 'x', 'reminded_ts': None, 'remind_phase': 7}}
        cfg['windows']['s2'] = {'pid': 2, 'term': True, 'reminded_at_pct': 'nan',
                                'reminded_threshold': 80, 'reminded_ts': float('inf')}
        d = server._auto_norm_cfg(cfg)
        rec = d['windows']['s1']
        self.assertIsNone(rec['reminded_at_pct'])
        self.assertIsNone(rec['reminded_threshold'])
        self.assertEqual(rec['reminded_ts'], 0.0)
        self.assertEqual(rec['remind_phase'], '7')
        rec2 = d['windows']['s2']
        self.assertIsNone(rec2['reminded_at_pct'])   # NaN 不得成为有效值
        self.assertEqual(rec2['reminded_ts'], 0.0)   # inf 不得成为有效值

    def test_set_remind_toggle_persists(self):
        r = server._auto_continue_set({'remind_enabled': False})
        self.assertTrue(r.get('ok'), r)
        self.assertFalse(server._auto_cfg_read()['remind_enabled'])
        self.assertFalse(server._auto_continue_state()['config']['remind_enabled'])
        r = server._auto_continue_set({'remind_enabled': True})
        self.assertTrue(r.get('ok'), r)
        self.assertTrue(server._auto_cfg_read()['remind_enabled'])
        r = server._auto_continue_set({'remind_enabled': 'yes'})
        self.assertFalse(r.get('ok'))

    def _blocking_select(self, target_fd, started_evt, gate_evt):
        """替换 select.select：目标 fd 的首次可写检测阻塞，模拟慢发送（deliver 经 select+os.write）。"""
        real = select.select
        state = {'blocked': False}
        def fake_select(r, w, x, t=None):
            if not state['blocked'] and w and w[0] == target_fd:
                state['blocked'] = True
                started_evt.set()
                gate_evt.wait(3.0)
            return real(r, w, x, t)
        return fake_select

    def _tick_with(self, wins, send_ok=True, act=None, lookup=None, term_objs=None):
        """term_objs: 可选 {sid: FakeTerm}，默认给每个窗口一个可写 FakeTerm；发送走 term_obj.write（身份绑定路径）。"""
        sent = []
        tr = self.tdir / 'tr.jsonl'
        tr.write_text('{}\n', encoding='utf-8')
        if act is None:
            act = {'pending': [], 'pending_user': [], 'last_assistant_ts': None, 'last_user_ts': None}
        if term_objs is None:
            term_objs = {}
            for w in wins:
                ts = FakeTerm()
                if not send_ok:
                    ts.closed = True    # 模拟终端已退出：zero_submit，可重试
                term_objs[w['sessionId']] = ts
        if lookup is None:
            lookup = lambda sid: {'term': True, 'pid': 100, 'term_obj': term_objs.get(sid)}
        with mock.patch.object(server, 'list_windows', lambda: {'windows': wins}), \
             mock.patch.object(server, '_managed_lookup', lookup), \
             mock.patch.object(server, '_find_session_file', lambda sid: tr), \
             mock.patch.object(server, '_transcript_activity', lambda p: act):
            r = server._auto_continue_tick()
        for sid, ts in term_objs.items():
            # 文本与回车分两笔写入（防 TUI 把长文本当粘贴不提交）：同一窗口的字节按序拼回一条
            txt = ''.join(ts.drain_pipe())
            if txt:
                sent.append((sid, txt))
            for data in getattr(ts, 'writes', []):
                sent.append((sid, data.decode('utf-8', 'replace')))
        return r, sent

    def test_remind_fires_once_for_busy_window(self):
        self.enable(80)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 1, r)
        self.assertEqual(sent[0][0], 's1')
        self.assertIn('阈值提醒', sent[0][1])
        self.assertIn('85%', sent[0][1])
        self.assertIn('80%', sent[0][1])
        self.assertIn('已自动接续 0 次', sent[0][1])   # 额度说明：本窗口最近 30 分钟计数
        self.assertIn('上限 4 次', sent[0][1])
        self.assertIn('还剩 4 次', sent[0][1])
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 0, '同档不得重复提醒')
        cfg = server._auto_cfg_read()
        self.assertTrue(any(e.get('status') == 'reminded' for e in cfg['events']))

    def test_term_remind_splits_text_and_enter(self):
        # 2026-12-25 真身实测：Claude Code TUI 把一次性到达的长文本当粘贴，同包末尾的 \r 不触发提交
        # （文本停在输入框里等用户手动回车）；提醒必须分两笔写：先文本、间隔、再单独 \r
        self.enable(80)
        self.enroll('s1', 100, term=True)
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            rec = cfg['windows']['s1']
            rec['remind_phase'] = 'sending'
            rec['remind_txid'] = 'tx1'
            rec['remind_threshold'] = 80
            server._auto_cfg_write_locked(cfg)
        cfg = server._auto_cfg_read(); rec = cfg['windows']['s1']
        ts = FakeTerm()
        job = {'sid': 's1', 'pid': '100', 'epoch': rec['epoch'], 'slot_id': rec['slot_id'],
               'generation': rec['generation'], 'thr': 80, 'pct': 85.0,
               'text': '⏸【阈值提醒·自动接续】测试文本' * 3, 'txid': 'tx1', 'term': True}
        calls = []
        orig = server._pty_write_bounded
        def rec_write(fd, data, deadline):
            calls.append((bytes(data), time.monotonic()))
            return orig(fd, data, deadline)
        with mock.patch.object(server, '_auto_remind_prewrite_ok', lambda j: True), \
             mock.patch.object(server, '_managed_lookup', lambda sid: {'term': True, 'pid': 100, 'term_obj': ts}), \
             mock.patch.object(server, '_pty_write_bounded', rec_write), \
             mock.patch.object(server, 'AUTO_REMIND_SUBMIT_GAP', 0.05):
            res = server._auto_remind_deliver(job)
        self.assertTrue(res.get('ok'), res)
        self.assertEqual(len(calls), 2, '必须文本与回车分两笔写')
        self.assertEqual(calls[0][0], job['text'].encode('utf-8'))
        self.assertEqual(calls[1][0], b'\r')
        self.assertGreaterEqual(calls[1][1] - calls[0][1], 0.04, '两笔之间必须留出粘贴判定窗口')
        self.assertEqual(''.join(ts.drain_pipe()), job['text'] + '\r')
        self.assertFalse(ts.input_dirty)

    def test_term_remind_enter_failure_uncertain_and_dirty(self):
        # 文本已进输入框但回车未送达：交付不确定（禁止重发），且必须标脏（防自动接续把带残留文本的窗口替换掉）
        self.enable(80)
        self.enroll('s1', 100, term=True)
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            rec = cfg['windows']['s1']
            rec['remind_phase'] = 'sending'
            rec['remind_txid'] = 'tx1'
            rec['remind_threshold'] = 80
            server._auto_cfg_write_locked(cfg)
        cfg = server._auto_cfg_read(); rec = cfg['windows']['s1']
        ts = FakeTerm()
        job = {'sid': 's1', 'pid': '100', 'epoch': rec['epoch'], 'slot_id': rec['slot_id'],
               'generation': rec['generation'], 'thr': 80, 'pct': 85.0,
               'text': '⏸【阈值提醒·自动接续】测试', 'txid': 'tx1', 'term': True}
        seq = {'n': 0}
        def fake_write(fd, data, deadline):
            seq['n'] += 1
            if seq['n'] == 1:
                return 'ok', len(data), ''
            return 'zero', 0, '终端缓冲在截止时间内不可写'
        with mock.patch.object(server, '_auto_remind_prewrite_ok', lambda j: True), \
             mock.patch.object(server, '_managed_lookup', lambda sid: {'term': True, 'pid': 100, 'term_obj': ts}), \
             mock.patch.object(server, '_pty_write_bounded', fake_write), \
             mock.patch.object(server, 'AUTO_REMIND_SUBMIT_GAP', 0.01):
            res = server._auto_remind_deliver(job)
        self.assertFalse(res.get('ok'))
        self.assertTrue(res.get('uncertain'))
        self.assertFalse(res.get('zero_submit'))
        self.assertTrue(ts.input_dirty, '文本留在输入框里必须标脏')

    def test_term_remind_text_zero_submit_retryable(self):
        # 文本首字节前就写不进：零提交（可重试），不得标脏
        self.enable(80)
        self.enroll('s1', 100, term=True)
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            rec = cfg['windows']['s1']
            rec['remind_phase'] = 'sending'
            rec['remind_txid'] = 'tx1'
            rec['remind_threshold'] = 80
            server._auto_cfg_write_locked(cfg)
        cfg = server._auto_cfg_read(); rec = cfg['windows']['s1']
        ts = FakeTerm()
        job = {'sid': 's1', 'pid': '100', 'epoch': rec['epoch'], 'slot_id': rec['slot_id'],
               'generation': rec['generation'], 'thr': 80, 'pct': 85.0,
               'text': '⏸【阈值提醒·自动接续】测试', 'txid': 'tx1', 'term': True}
        with mock.patch.object(server, '_auto_remind_prewrite_ok', lambda j: True), \
             mock.patch.object(server, '_managed_lookup', lambda sid: {'term': True, 'pid': 100, 'term_obj': ts}), \
             mock.patch.object(server, '_pty_write_bounded', lambda fd, data, deadline: ('zero', 0, '不可写')):
            res = server._auto_remind_deliver(job)
        self.assertFalse(res.get('ok'))
        self.assertTrue(res.get('zero_submit'))
        self.assertFalse(res.get('uncertain'))
        self.assertFalse(ts.input_dirty, '零提交不得标脏')


    def test_remind_disabled_no_send(self):
        self.enable(80)
        self.enroll('s1', 100, term=True)
        server._auto_continue_set({'remind_enabled': False})
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 0)

    class _PipeIn:
        """真实管道 stdin 替身：fileno() 指向真实写端，getvalue() 读空读端。"""
        def __init__(self, flush_error=None):
            self.r, self.w = os.pipe()
            self._flush_error = flush_error
        def fileno(self):
            return self.w
        def write(self, data):
            return os.write(self.w, data.encode())
        def flush(self):
            if self._flush_error:
                raise OSError(self._flush_error)
        def getvalue(self):
            out = b''
            try:
                os.set_blocking(self.r, False)
                while True:
                    d = os.read(self.r, 65536)
                    if not d:
                        break
                    out += d
            except (BlockingIOError, OSError):
                pass
            return out.decode('utf-8', 'replace')
        def close(self):
            try: os.close(self.r)
            except Exception: pass
            try: os.close(self.w)
            except Exception: pass

    def _tick_view_with(self, win, alive=True, pid=100, write_error=None):
        """视图托管窗口提醒通道：伪造一条常驻 -p stream-json 进程（真实管道 stdin）跑一次 tick。
        返回 (tick_result, stdin 对象)。"""
        class _P:
            def __init__(self):
                self.pid = pid
                self.stdin = self._mk()
                self._alive = alive
            def _mk(self):
                return RemindTests._PipeIn(flush_error=write_error)
            def poll(self):
                return None if self._alive else 0

        proc = _P()
        tr = self.tdir / 'tr_view.jsonl'
        tr.write_text('{}\n', encoding='utf-8')
        info = {'term': False, 'pid': pid, 'proc': proc}
        act = {'pending': [], 'pending_user': [], 'last_assistant_ts': None, 'last_user_ts': None}
        with mock.patch.object(server, 'list_windows', lambda: {'windows': [win]}), \
             mock.patch.object(server, '_managed_lookup', lambda sid: info), \
             mock.patch.object(server, '_find_session_file', lambda sid: tr), \
             mock.patch.object(server, '_transcript_activity', lambda p: act):
            r = server._auto_continue_tick()
        return r, proc.stdin

    def test_remind_view_window_delivered(self):
        # 2026-12-24 用户令：视图托管窗口也要收到阈值提醒（经 stream-json stdin 投 user 消息）
        self.enable(80)
        self.enroll('s1', 100, term=False)
        w = make_win('s1', 100, term=False, raw_status='busy', state='busy', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000
        r, stdin = self._tick_view_with(w)
        lines = [x for x in stdin.getvalue().splitlines() if x.strip()]
        self.assertEqual(len(lines), 1, r)
        payload = json.loads(lines[0])
        self.assertEqual(payload['type'], 'user')
        text = payload['message']['content'][0]['text']
        self.assertIn('阈值提醒', text)
        self.assertIn('85%', text)
        self.assertIn('80%', text)
        self.assertIn('上限 4 次', text)     # 额度说明：默认 4 次/30 分钟
        cfg = server._auto_cfg_read()
        self.assertTrue(any(e.get('status') == 'reminded' for e in cfg['events']))
        self.assertEqual(cfg['windows']['s1']['remind_phase'], 'sent')
        # 同档不重复
        r, stdin2 = self._tick_view_with(w)
        self.assertEqual(stdin2.getvalue(), '')

    def test_remind_view_write_error_uncertain(self):
        # 视图窗口 stdin 写入异常 → 交付不确定，按已送达处理、本档不重发
        self.enable(80)
        self.enroll('s1', 100, term=False)
        w = make_win('s1', 100, term=False, raw_status='busy', state='busy', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000
        r, _ = self._tick_view_with(w, write_error='boom')
        cfg = server._auto_cfg_read()
        self.assertTrue(any(e.get('status') == 'remind_uncertain' for e in cfg['events']))
        self.assertEqual(cfg['windows']['s1']['remind_phase'], 'uncertain')
        self.assertEqual(cfg['windows']['s1']['reminded_at_pct'], 0.0)

    def test_remind_view_process_dead_zero_submit(self):
        # 视图窗口进程已退出 → 可证明零提交，记失败（可重试）
        self.enable(80)
        self.enroll('s1', 100, term=False)
        w = make_win('s1', 100, term=False, raw_status='busy', state='busy', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000
        r, _ = self._tick_view_with(w, alive=False)
        cfg = server._auto_cfg_read()
        self.assertTrue(any(e.get('status') == 'remind_failed' for e in cfg['events']))
        self.assertEqual(cfg['windows']['s1']['remind_phase'], 'failed')

    def test_remind_view_identity_mismatch_aborts(self):
        self.enable(80)
        self.enroll('s1', 100, term=False)
        w = make_win('s1', 100, term=False, raw_status='busy', state='busy', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000
        r, _ = self._tick_view_with(w, pid=999)
        cfg = server._auto_cfg_read()
        self.assertTrue(any(e.get('status') == 'remind_failed' for e in cfg['events']))

    def test_remind_view_uncertain_no_resend_next_tick(self):
        # GPT 复审 2.2：写异常=uncertain → 同档后续 tick 不得重发
        self.enable(80)
        self.enroll('s1', 100, term=False)
        w = make_win('s1', 100, term=False, raw_status='busy', state='busy', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000
        r, _ = self._tick_view_with(w, write_error='boom')
        self.assertEqual(server._auto_cfg_read()['windows']['s1']['remind_phase'], 'uncertain')
        r, stdin2 = self._tick_view_with(w)
        self.assertEqual(stdin2.getvalue(), '', 'uncertain 档位不得重发')
        self.assertEqual(server._auto_cfg_read()['windows']['s1']['remind_phase'], 'uncertain')

    def test_managed_send_short_write_marks_broken(self):
        # GPT v4 P1-1/P1-5：用户消息短写 → 通道标记 broken，不得当成功
        class _ShortIn:
            def write(self, data):
                return 5
            def flush(self):
                pass
        proc = FakeProc(100); proc.stdin = _ShortIn()
        info = {'pid': 100, 'term': False, 'proc': proc}
        with mock.patch.object(server, '_managed_lookup', lambda sid: info):
            r = server._managed_send('s1', 'hello')
        self.assertFalse(r.get('ok'))
        self.assertEqual(r.get('code'), 'stdin_broken')
        self.assertTrue(info.get('stdin_broken'))

    def test_managed_send_after_broken_refuses_no_bytes(self):
        # GPT v4 P1-5 跨入口：broken 后重新查询进程再走 _managed_send，必须拒绝且对端无新增字节
        pin = RemindTests._PipeIn()
        proc = FakeProc(100); proc.stdin = pin
        info = {'pid': 100, 'term': False, 'proc': proc, 'stdin_broken': True}
        with mock.patch.object(server, '_managed_lookup', lambda sid: info):
            r = server._managed_send('s1', 'hello')
        self.assertFalse(r.get('ok'))
        self.assertEqual(r.get('code'), 'stdin_broken')
        self.assertEqual(pin.getvalue(), '', 'broken 通道不得有新增字节')
        pin.close()

    def test_user_write_failure_blocks_followup_reminder(self):
        # GPT v4 P1-5 反向隔离：用户消息写入异常后标记 broken → 自动提醒不得再追加
        class _BadIn:
            def write(self, data):
                raise OSError('broken pipe')
            def flush(self):
                pass
        proc = FakeProc(100); proc.stdin = _BadIn()
        info = {'pid': 100, 'term': False, 'proc': proc}
        with mock.patch.object(server, '_managed_lookup', lambda sid: info):
            r = server._managed_send('s1', 'hello')
        self.assertFalse(r.get('ok'))
        self.assertTrue(info.get('stdin_broken'))
        job = {'sid': 's1', 'pid': '100', 'txid': 'tx1', 'text': 'reminder', 'term': False}
        res = server._auto_remind_deliver_view(info, job)
        self.assertFalse(res.get('ok'))
        self.assertTrue(res.get('zero_submit'))
        self.assertIn('已标记异常', res.get('error') or '')

    def test_remind_view_flush_error_uncertain_and_broken(self):
        # GPT v4 P1-1：刷新异常 → uncertain + broken
        self.enable(80)
        self.enroll('s1', 100, term=False)
        w = make_win('s1', 100, term=False, raw_status='busy', state='busy', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000
        r, _ = self._tick_view_with(w, write_error='flush boom')
        cfg = server._auto_cfg_read()
        self.assertTrue(any(e.get('status') == 'remind_uncertain' for e in cfg['events']))

    def test_bounded_write_precheck_over_deadline_zero_submit(self):
        # GPT v5 P1-1：慢复核越过截止时间后不得再写入
        pin = RemindTests._PipeIn()
        proc = FakeProc(100); proc.stdin = pin
        minfo = {'proc': proc}
        def slow_ok():
            time.sleep(0.2)
            return True
        kind, detail = server._view_stdin_write_bounded(minfo, 'payload\n', 0.05, precheck=slow_ok)
        self.assertEqual(kind, 'zero_submit', detail)
        self.assertIn('超出截止时间', detail)
        self.assertEqual(pin.getvalue(), '', '不得写入任何字节')
        pin.close()

    def test_remind_prewrite_identity_and_usage(self):
        # GPT v5 P1-4：事务身份（epoch/slot/generation）与实时用量/阈值复核
        self.enable(80)
        self.enroll('s1', 100, term=True)
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            rec = cfg['windows']['s1']
            rec['remind_phase'] = 'sending'
            rec['remind_txid'] = 'tx1'
            rec['remind_threshold'] = 80
            server._auto_cfg_write_locked(cfg)
        cfg = server._auto_cfg_read()
        rec = cfg['windows']['s1']
        job = {'sid': 's1', 'pid': '100', 'epoch': rec['epoch'], 'slot_id': rec['slot_id'],
               'generation': rec['generation'], 'thr': 80, 'pct': 85.0, 'text': 'x', 'txid': 'tx1', 'term': True}
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy')
        w['context_used'] = 850000; w['context_limit'] = 1000000
        with mock.patch.object(server, 'list_windows', lambda: {'windows': [w]}):
            self.assertTrue(server._auto_remind_prewrite_ok(job))
            job_bad = dict(job, generation=int(rec['generation']) + 1)
            self.assertFalse(server._auto_remind_prewrite_ok(job_bad), 'generation 不符必须拒绝')
            w_low = dict(w, context_used=500000, context_limit=1000000)
            with mock.patch.object(server, 'list_windows', lambda: {'windows': [w_low]}):
                self.assertFalse(server._auto_remind_prewrite_ok(job), '当前用量低于阈值必须拒绝')

    def test_remind_prewrite_latest_config_wins(self):
        # GPT v6 P1-B：耗时窗口查询期间关闭提醒 → 最终配置复核必须拦住（零字节）
        self.enable(80)
        self.enroll('s1', 100, term=True)
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            rec = cfg['windows']['s1']
            rec['remind_phase'] = 'sending'
            rec['remind_txid'] = 'tx1'
            rec['remind_threshold'] = 80
            server._auto_cfg_write_locked(cfg)
        cfg = server._auto_cfg_read(); rec = cfg['windows']['s1']
        job = {'sid': 's1', 'pid': '100', 'epoch': rec['epoch'], 'slot_id': rec['slot_id'],
               'generation': rec['generation'], 'thr': 80, 'pct': 85.0, 'text': 'x', 'txid': 'tx1', 'term': True}
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy')
        w['context_used'] = 850000; w['context_limit'] = 1000000
        called = {'n': 0}
        def wins_side():
            called['n'] += 1
            if called['n'] == 1:
                server._auto_continue_set({'remind_enabled': False})   # 查询期间用户关闭提醒
            return {'windows': [w]}
        with mock.patch.object(server, 'list_windows', wins_side):
            self.assertFalse(server._auto_remind_prewrite_ok(job), '查询期间关闭提醒必须拦住')
        server._auto_continue_set({'remind_enabled': True})

    def test_remind_prewrite_threshold_raised_mid_call(self):
        # GPT v6 P1-B：查询期间把阈值升到 90 → 85% 用量不再达标，必须拦住
        self.enable(80)
        self.enroll('s1', 100, term=True)
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            rec = cfg['windows']['s1']
            rec['remind_phase'] = 'sending'
            rec['remind_txid'] = 'tx1'
            rec['remind_threshold'] = 80
            server._auto_cfg_write_locked(cfg)
        cfg = server._auto_cfg_read(); rec = cfg['windows']['s1']
        job = {'sid': 's1', 'pid': '100', 'epoch': rec['epoch'], 'slot_id': rec['slot_id'],
               'generation': rec['generation'], 'thr': 80, 'pct': 85.0, 'text': 'x', 'txid': 'tx1', 'term': True}
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy')
        w['context_used'] = 850000; w['context_limit'] = 1000000
        called = {'n': 0}
        def wins_side():
            called['n'] += 1
            if called['n'] == 1:
                server._auto_continue_set({'threshold': 90})
            return {'windows': [w]}
        with mock.patch.object(server, 'list_windows', wins_side):
            self.assertFalse(server._auto_remind_prewrite_ok(job), '查询期间升档必须拦住')
        server._auto_continue_set({'threshold': 80})

    def test_remind_prewrite_epoch_slot_mismatch(self):
        # GPT v6 P1-B：epoch / slot_id 独立不符测试
        self.enable(80)
        self.enroll('s1', 100, term=True)
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            rec = cfg['windows']['s1']
            rec['remind_phase'] = 'sending'
            rec['remind_txid'] = 'tx1'
            rec['remind_threshold'] = 80
            server._auto_cfg_write_locked(cfg)
        cfg = server._auto_cfg_read(); rec = cfg['windows']['s1']
        base = {'sid': 's1', 'pid': '100', 'epoch': rec['epoch'], 'slot_id': rec['slot_id'],
                'generation': rec['generation'], 'thr': 80, 'pct': 85.0, 'text': 'x', 'txid': 'tx1', 'term': True}
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy')
        w['context_used'] = 850000; w['context_limit'] = 1000000
        with mock.patch.object(server, 'list_windows', lambda: {'windows': [w]}):
            self.assertTrue(server._auto_remind_prewrite_ok(dict(base)))
            self.assertFalse(server._auto_remind_prewrite_ok(dict(base, epoch='other')), 'epoch 不符必须拒绝')
            self.assertFalse(server._auto_remind_prewrite_ok(dict(base, slot_id='other')), 'slot 不符必须拒绝')

    def test_term_prewrite_slow_over_deadline_zero_submit(self):
        # GPT v6 P1-A：原生终端慢复核越过截止时间 → 零提交
        self.enable(80)
        self.enroll('s1', 100, term=True)
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            rec = cfg['windows']['s1']
            rec['remind_phase'] = 'sending'
            rec['remind_txid'] = 'tx1'
            rec['remind_threshold'] = 80
            server._auto_cfg_write_locked(cfg)
        cfg = server._auto_cfg_read(); rec = cfg['windows']['s1']
        ts = FakeTerm()
        job = {'sid': 's1', 'pid': '100', 'epoch': rec['epoch'], 'slot_id': rec['slot_id'],
               'generation': rec['generation'], 'thr': 80, 'pct': 85.0, 'text': 'x', 'txid': 'tx1', 'term': True}
        def slow_ok(j):
            time.sleep(0.12)
            return True
        with mock.patch.object(server, '_managed_lookup', lambda sid: {'term': True, 'pid': 100, 'term_obj': ts}),              mock.patch.object(server, '_auto_remind_prewrite_ok', slow_ok),              mock.patch.object(server, 'AUTO_REMIND_SEND_TIMEOUT', 0.05):
            res = server._auto_remind_deliver(job)
        self.assertFalse(res.get('ok'))
        self.assertTrue(res.get('zero_submit'))
        self.assertIn('终端提交前复核耗时超出截止时间', res.get('error') or '')
        self.assertEqual(ts.drain_pipe(), [], '不得写入任何字节')

    def test_bounded_write_precheck_cancels_before_first_byte(self):
        # GPT v4 P1-4：等待可写后的提交前复核不通过 → 未写任何字节
        pin = RemindTests._PipeIn()
        proc = FakeProc(100); proc.stdin = pin
        minfo = {'proc': proc}
        kind, detail = server._view_stdin_write_bounded(minfo, 'payload\n', 1.0, precheck=lambda: False)
        self.assertEqual(kind, 'zero_submit', detail)
        self.assertEqual(pin.getvalue(), '', '复核不通过不得写入任何字节')
        pin.close()

    def test_remind_view_zero_submit_retry_after_cooldown(self):
        # GPT 复审 2.2：zero_submit（进程退出）记失败可重试；同档冷却期内不重试，过后可重新投递
        self.enable(80)
        self.enroll('s1', 100, term=False)
        w = make_win('s1', 100, term=False, raw_status='busy', state='busy', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000
        r, _ = self._tick_view_with(w, alive=False)
        cfg = server._auto_cfg_read()
        self.assertTrue(any(e.get('status') == 'remind_failed' for e in cfg['events']))
        r, stdin2 = self._tick_view_with(w)
        self.assertEqual(stdin2.getvalue(), '', '冷却期内不得重试')
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            cfg['windows']['s1']['reminded_ts'] = time.time() - 700.0
            server._auto_cfg_write_locked(cfg)
        r, stdin3 = self._tick_view_with(w)
        self.assertTrue(stdin3.getvalue().strip(), '冷却过后应可重新投递')

    def test_remind_view_channel_mismatch_aborts(self):
        # GPT 复审 4.1：窗口形态（term/视图）与登记不一致 → 取消注入
        self.enable(80)
        self.enroll('s1', 100, term=False)
        w = make_win('s1', 100, term=False, raw_status='busy', state='busy', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000
        tr = self.tdir / 'tr_ch.jsonl'; tr.write_text('{}\n', encoding='utf-8')
        fake_term = FakeTerm()
        info = {'term': True, 'pid': 100, 'term_obj': fake_term}
        act = {'pending': [], 'pending_user': [], 'last_assistant_ts': None, 'last_user_ts': None}
        with mock.patch.object(server, 'list_windows', lambda: {'windows': [w]}), \
             mock.patch.object(server, '_managed_lookup', lambda sid: info), \
             mock.patch.object(server, '_find_session_file', lambda sid: tr), \
             mock.patch.object(server, '_transcript_activity', lambda p: act):
            server._auto_continue_tick()
        self.assertEqual(fake_term.writes, [], '形态不一致不得写入')
        cfg = server._auto_cfg_read()
        self.assertTrue(any(e.get('status') == 'remind_failed' for e in cfg['events']))

    def test_remind_quota_shows_used_limit_left(self):
        # GPT 复审 3.3：非零历史 + 自定义上限的额度文案
        self.enable(80)
        self.enroll('s1', 100, term=True)
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            cfg['rate_limit'] = 2
            cfg['windows']['s1']['recent_continues'] = [time.time() - 100.0]
            server._auto_cfg_write_locked(cfg)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 1, r)
        self.assertIn('已自动接续 1 次', sent[0][1])
        self.assertIn('上限 2 次', sent[0][1])
        self.assertIn('还剩 1 次', sent[0][1])
        self.assertIn('每次接续满 30 分钟后恢复对应额度', sent[0][1])

    def test_remind_at_rate_limit_no_inject(self):
        # GPT 复审 4.2：达上限时提醒与接续共用限频 → 不注入
        self.enable(80)
        self.enroll('s1', 100, term=True)
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            cfg['rate_limit'] = 1
            cfg['windows']['s1']['recent_continues'] = [time.time() - 10.0]
            server._auto_cfg_write_locked(cfg)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 0, '达到频率上限不得注入提醒')

    def test_queued_command_attachment_not_real_user_input(self):
        # GPT 复审 1.4：CLI 以 attachment(queued_command) 吸收的提醒不是 user 行，不得计入真实用户输入
        f = self.tdir / 'queued.jsonl'
        lines = [
            json.dumps({'type': 'assistant', 'timestamp': '2026-12-24T10:00:05.000Z',
                        'message': {'role': 'assistant', 'model': 'm1', 'content': [{'type': 'text', 'text': 'working'}],
                                    'usage': {'input_tokens': 10, 'cache_read_input_tokens': 90, 'cache_creation_input_tokens': 0}}}),
            json.dumps({'type': 'attachment', 'timestamp': '2026-12-24T10:00:06.000Z',
                        'attachment': {'type': 'queued_command', 'prompt': [{'type': 'text', 'text': '阈值提醒……'}],
                                       'source_uuid': 'tx-1'}}),
        ]
        f.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        act = server._transcript_activity(f)
        self.assertIsNone(act['last_user_ts'], 'queued_command 附件不得被当作真实用户输入')
        self.assertEqual(act['last_assistant_ts'], '2026-12-24T10:00:05.000Z')

    def test_queued_command_does_not_unlock_chain_paused(self):
        # GPT 复审 1.4/4.x：带 queued_command 附件、但接续后无助手进展的窗口，不得因此解锁 chain_paused
        self.enable(80)
        self.enroll('s1', 100, term=True)
        now = time.time()
        iso = lambda t: time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(t))
        f = self.tdir / 'queued2.jsonl'
        lines = [
            json.dumps({'type': 'assistant', 'timestamp': iso(now - 30),
                        'message': {'role': 'assistant', 'model': 'm1', 'content': [{'type': 'text', 'text': 'old work'}],
                                    'usage': {'input_tokens': 10, 'cache_read_input_tokens': 90, 'cache_creation_input_tokens': 0}}}),
            json.dumps({'type': 'attachment', 'timestamp': iso(now - 20),
                        'attachment': {'type': 'queued_command', 'prompt': [{'type': 'text', 'text': '阈值提醒…'}],
                                       'source_uuid': 'tx-1'}}),
        ]
        f.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        act = server._transcript_activity(f)
        self.assertIsNone(act['last_user_ts'])
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            rec = cfg['windows']['s1']
            rec['enrolled_at'] = now - 300.0
            rec['generation'] = 1
            rec['recent_continues'] = [now - 10.0]    # 最后一次接续晚于最后助手消息 → 接续后无进展
            rec['initial_user_ts'] = now - 320.0
            server._auto_cfg_write_locked(cfg)
        w = make_win('s1', 100, term=True)
        ok, code, _ = self.patched_eval(w, rec, cfg, act)
        self.assertFalse(ok)
        self.assertEqual(code, 'chain_paused', '仅 queued_command 附件不得解锁 chain_paused')

    def test_remind_prewrite_recheck_blocks_changed_state(self):
        # GPT 复审 4.2：拿到写锁后、写入前的提交前复核
        self.enable(80)
        self.enroll('s1', 100, term=True)
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            rec = cfg['windows']['s1']
            rec['remind_phase'] = 'sending'
            rec['remind_txid'] = 'tx1'
            rec['remind_threshold'] = 80
            server._auto_cfg_write_locked(cfg)
        job = {'sid': 's1', 'pid': '100', 'epoch': server._auto_cfg_read()['epoch'],
               'thr': 80, 'pct': 85.0, 'text': 'x', 'txid': 'tx1', 'term': True}
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy')
        with mock.patch.object(server, 'list_windows', lambda: {'windows': [w]}):
            self.assertTrue(server._auto_remind_prewrite_ok(job))
            with server.AUTO_CONTINUE_LOCK:
                cfg = server._auto_cfg_read_locked()
                cfg['windows']['s1']['paused_reason'] = 'interrupted'
                server._auto_cfg_write_locked(cfg)
            self.assertFalse(server._auto_remind_prewrite_ok(job), '已暂停必须拦截')
            with server.AUTO_CONTINUE_LOCK:
                cfg = server._auto_cfg_read_locked()
                cfg['windows']['s1']['paused_reason'] = ''
                cfg['windows']['s1']['remind_txid'] = 'tx2'
                server._auto_cfg_write_locked(cfg)
            self.assertFalse(server._auto_remind_prewrite_ok(job), '事务标识不符必须拦截')
            with server.AUTO_CONTINUE_LOCK:
                cfg = server._auto_cfg_read_locked()
                cfg['windows']['s1']['remind_txid'] = 'tx1'
                server._auto_cfg_write_locked(cfg)
            w_wait = make_win('s1', 100, term=True, raw_status='busy', state='busy', waitingFor='permission')
            with mock.patch.object(server, 'list_windows', lambda: {'windows': [w_wait]}):
                self.assertFalse(server._auto_remind_prewrite_ok(job), '等待用户操作必须拦截')

    def test_remind_view_bounded_write_real_fd(self):
        # GPT 复审 1.2：真实 fd 上的有界写入：正常小消息可完整写出
        import io as _io
        rfd, wfd = os.pipe()
        class _S:
            def fileno(self):
                return wfd
            def write(self, data):
                return os.write(wfd, data.encode())
            def flush(self):
                pass
        proc = FakeProc(100)
        proc.stdin = _S()
        kind, detail = server._view_stdin_write_bounded({'proc': proc}, 'hello\n', 1.0)
        self.assertEqual(kind, 'ok', detail)
        os.close(wfd)
        self.assertEqual(os.read(rfd, 64), b'hello\n')
        os.close(rfd)

    def test_remind_view_bounded_write_full_pipe_zero_submit(self):
        # GPT 复审 1.2：管道满（CLI 不消费）时必须在截止时间内返回零提交，不阻塞
        import io as _io
        rfd, wfd = os.pipe()
        os.set_blocking(wfd, False)
        try:
            while True:
                os.write(wfd, b'x' * 4096)
        except BlockingIOError:
            pass
        class _S:
            def fileno(self):
                return wfd
            def write(self, data):
                return os.write(wfd, data.encode())
            def flush(self):
                pass
        proc = FakeProc(100)
        proc.stdin = _S()
        t0 = time.time()
        kind, detail = server._view_stdin_write_bounded({'proc': proc}, 'reminder\n', 0.2)
        self.assertEqual(kind, 'zero_submit', detail)
        self.assertLess(time.time() - t0, 2.0, '有界写入不得长时间阻塞')
        os.close(rfd); os.close(wfd)

    def test_bounded_write_deadline_blocks_second_chunk(self):
        # GPT v7 P1-A：首块已部分写出、第二轮 select 可写但已过截止 → 写前检查拦截（不再 os.write）
        pin = RemindTests._PipeIn()
        proc = FakeProc(100); proc.stdin = pin
        minfo = {'proc': proc}
        seq = [0.0, 0.01, 0.02, 0.05, 0.15]
        state = {'i': 0}
        def fake_mono():
            i = state['i']
            state['i'] = i + 1
            return seq[i] if i < len(seq) else seq[-1]
        writes = []
        def fake_write(fd, view):
            writes.append(len(bytes(view)))
            return 5   # 第一块只写 5 字节（部分写入）
        with mock.patch.object(server.time, 'monotonic', fake_mono), \
             mock.patch.object(server.select, 'select', lambda r, w, x, t=None: ([], list(w), [])), \
             mock.patch.object(server.os, 'write', fake_write):
            kind, detail = server._view_stdin_write_bounded(minfo, 'x' * 100, 0.1)
        self.assertEqual(kind, 'uncertain', detail)
        self.assertIn('超出截止时间', detail)
        self.assertTrue(minfo.get('stdin_broken'))
        self.assertEqual(len(writes), 1, '越过截止后不得再调用 os.write')
        pin.close()

    def test_remind_view_partial_write_marks_broken_and_blocks_next(self):
        # GPT v3 P1-5：部分写入后必须标记通道损坏，后续写入一律拒绝（不盲写残帧后的流）
        import io as _io
        rfd, wfd = os.pipe()
        os.set_blocking(wfd, False)
        try:
            while True:
                os.write(wfd, b'x' * 4096)
        except BlockingIOError:
            pass
        # 腾出一部分空间：大载荷只能写出一部分，随后管道再次写满 → 部分写入 → uncertain
        os.read(rfd, 16384)
        class _S:
            def fileno(self):
                return wfd
            def write(self, data):
                return os.write(wfd, data.encode())
            def flush(self):
                pass
        proc = FakeProc(100)
        proc.stdin = _S()
        minfo = {'proc': proc}
        kind, detail = server._view_stdin_write_bounded(minfo, 'y' * 200000, 0.3)
        self.assertEqual(kind, 'uncertain', detail)
        self.assertTrue(minfo.get('stdin_broken'), '部分写入后必须标记通道损坏')
        kind2, detail2 = server._view_stdin_write_bounded(minfo, 'z\n', 0.2)
        self.assertEqual(kind2, 'zero_submit', detail2)
        self.assertIn('已标记异常', detail2)
        os.close(rfd); os.close(wfd)

    def test_remind_gen1_no_progress_not_injected(self):
        # GPT v3 P1-3：gen>=1 且接续后无助手活动 → 视为无进展，不注入提醒（防循环链保持暂停）
        self.enable(80)
        self.enroll('s1', 100, term=True)
        now = time.time()
        iso = lambda t: time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(t))
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            rec = cfg['windows']['s1']
            rec['generation'] = 1
            rec['recent_continues'] = [now - 10.0]
            server._auto_cfg_write_locked(cfg)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000
        act = {'pending': [], 'pending_user': [], 'last_assistant_ts': iso(now - 30), 'last_user_ts': None}
        r, sent = self._tick_with([w], act=act)
        self.assertEqual(len(sent), 0, '接续后无进展的窗口不得注入提醒')

    def test_remind_gen1_progress_allowed(self):
        # 正向：接续后有助手活动（last_asst > last_cont）→ 允许提醒
        self.enable(80)
        self.enroll('s1', 100, term=True)
        now = time.time()
        iso = lambda t: time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(t))
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            rec = cfg['windows']['s1']
            rec['generation'] = 1
            rec['recent_continues'] = [now - 10.0]
            server._auto_cfg_write_locked(cfg)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000
        act = {'pending': [], 'pending_user': [], 'last_assistant_ts': iso(now - 5), 'last_user_ts': None}
        r, sent = self._tick_with([w], act=act)
        self.assertEqual(len(sent), 1, '有进展的接续链应允许提醒')

    def test_remind_skip_idle_waiting_window(self):
        self.enable(80)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True)   # 默认 idle/waiting、pct=80
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 0, '已安全停等的达标窗口走既有接续，不注入提醒')

    def test_remind_paused_window_not_reminded(self):
        # GPT 评审 P0：重启后被标 interrupted 的暂停窗口不得误注入
        self.enable(80)
        self.enroll('s1', 100, term=True)
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            cfg['windows']['s1']['paused_reason'] = 'interrupted'
            server._auto_cfg_write_locked(cfg)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 0, '已暂停的窗口不得注入提醒')

    def test_remind_scheduled_window_not_reminded(self):
        # GPT 评审 P0：正在执行定时任务的窗口不得被提醒打断
        self.enable(80)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, raw_status='busy', state='scheduled', context_pct=85.0)
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 0, '定时任务执行中的窗口不得注入提醒')

    def test_remind_waiting_for_user_not_reminded(self):
        # GPT 评审 P0：权限/信任确认等待中不得注入（Enter 可能误确认）
        self.enable(80)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy',
                     waitingFor='permission', context_pct=85.0)
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 0, '等待用户操作的窗口不得注入提醒')

    def test_remind_shell_window_not_reminded(self):
        # GPT 评审 P0：shell 态注入文本+回车=当命令执行，必须禁止
        self.enable(80)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy',
                     shell_flag=True, context_pct=85.0)
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 0, 'shell 状态不得注入提醒')

    def test_remind_draft_input_not_reminded(self):
        # GPT 评审 P0：输入框有未发送草稿时注入会拼接提交用户草稿
        self.enable(80)
        self.enroll('s1', 100, term=True)
        with server.DRAFT_LOCK:
            server.DRAFT_STATE[('s1', '100')] = {'has_draft': True, 'ts': time.time()}
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 0, '有未发送草稿时不得注入提醒')
        with server.DRAFT_LOCK:
            server.DRAFT_STATE.pop(('s1', '100'), None)

    def test_remind_pending_user_not_reminded(self):
        # 转录活动显示正在等待用户操作（确认页）时不得注入
        self.enable(80)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        act = {'pending': [], 'pending_user': [{'x': 1}], 'last_assistant_ts': None, 'last_user_ts': None}
        r, sent = self._tick_with([w], act=act)
        self.assertEqual(len(sent), 0)

    def test_remind_active_key_does_not_block_other_window(self):
        # GPT 评审 P1：接续事务占用（active_key）不得阻断其他窗口的提醒
        self.enable(80)
        self.enroll('s1', 100, term=True)
        with server.AUTO_CONTINUE_LOCK:
            server.AUTO_CONTINUE_RUNTIME['active_key'] = 'other:9'
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 1, '接续事务进行中，其他窗口仍应收到提醒')
        with server.AUTO_CONTINUE_LOCK:
            server.AUTO_CONTINUE_RUNTIME['active_key'] = ''

    def test_remind_rearm_after_drop(self):
        self.enable(80)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 1)
        w2 = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=50.0)
        w2['context_used'] = 500000; w2['context_limit'] = 1000000
        r, sent = self._tick_with([w2])
        self.assertEqual(len(sent), 0)
        w3 = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        w3['context_used'] = 850000; w3['context_limit'] = 1000000
        r, sent = self._tick_with([w3])
        self.assertEqual(len(sent), 1, '用量回落重臂后应可再次提醒（重臂=新周期，立即提醒为设计行为）')

    def test_remind_rearm_while_idle_waiting(self):
        # GPT 评审 P1：低用量发生在停等（idle+waiting）期间也必须重臂
        self.enable(80)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 1)
        w_idle = make_win('s1', 100, term=True, context_pct=50.0)   # idle+waiting 且用量回落
        w_idle['context_used'] = 500000; w_idle['context_limit'] = 1000000
        r, sent = self._tick_with([w_idle])
        self.assertEqual(len(sent), 0)
        w3 = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        r, sent = self._tick_with([w3])
        self.assertEqual(len(sent), 1, '停等期间的回落也必须完成重臂')

    def test_remind_rearm_when_remind_disabled(self):
        # GPT 评审：提醒关闭期间发生的回落也要重臂，否则重开后旧标记永久阻挡
        self.enable(80)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 1)
        server._auto_continue_set({'remind_enabled': False})
        w_low = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=50.0)
        w_low['context_used'] = 500000; w_low['context_limit'] = 1000000
        r, sent = self._tick_with([w_low])
        self.assertEqual(len(sent), 0)
        server._auto_continue_set({'remind_enabled': True})
        w3 = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        r, sent = self._tick_with([w3])
        self.assertEqual(len(sent), 1, '关闭期间的回落重臂后，重开应能再次提醒')

    def test_remind_threshold_change_retriggers(self):
        self.enable(80)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 1)
        r = server._auto_continue_set({'threshold': 60})
        self.assertTrue(r.get('ok'))
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 1, '阈值改档应重新提醒')

    def test_remind_cooldown_blocks_retry_until_window(self):
        self.enable(80)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        r, sent = self._tick_with([w], send_ok=False)
        self.assertEqual(len(sent), 0, '终端写入被拒：无提交发生，sent 为空但尝试已记录')
        cfg = server._auto_cfg_read()
        self.assertTrue(any(e.get('status') == 'remind_failed' for e in cfg['events']))
        r, sent = self._tick_with([w], send_ok=True)
        self.assertEqual(len(sent), 0, '同档失败后冷却期内不得重试')
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            cfg['windows']['s1']['reminded_ts'] = time.time() - 700.0
            server._auto_cfg_write_locked(cfg)
        r, sent = self._tick_with([w], send_ok=True)
        self.assertEqual(len(sent), 1, '冷却过后可重试')

    def test_remind_uncertain_crash_recovery_treated_as_delivered(self):
        # GPT 评审 P1：意图落盘后、结果落盘前崩溃 → 交付不确定，按已送达处理、本档不再重发
        self.enable(80)
        self.enroll('s1', 100, term=True)
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            cfg['windows']['s1'].update({'reminded_threshold': 80, 'reminded_at_pct': None,
                                         'remind_phase': 'sending', 'reminded_ts': time.time() - 700.0})
            server._auto_cfg_write_locked(cfg)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 0, '交付不确定的档位不得重发')
        cfg = server._auto_cfg_read()
        rec = cfg['windows']['s1']
        self.assertEqual(rec['remind_phase'], 'uncertain')
        self.assertEqual(rec['reminded_at_pct'], 0.0)
        self.assertTrue(any(e.get('status') == 'remind_uncertain' for e in cfg['events']))

    def test_remind_deliver_identity_mismatch_aborts(self):
        # GPT 评审 P0：准备与发送之间窗口身份变化（PID 不符/不再是原生终端）→ 取消注入
        self.enable(80)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        r, sent = self._tick_with([w], lookup=lambda sid: {'term': True, 'pid': 999})
        self.assertEqual(len(sent), 0, '身份不一致必须取消注入')
        cfg = server._auto_cfg_read()
        self.assertTrue(any(e.get('status') == 'remind_failed' for e in cfg['events']))

    def test_remind_ignores_in_flight_window(self):
        self.enable(80)
        self.enroll('s1', 100, term=True)
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            cfg['windows']['s1']['in_flight'] = {'phase': 'generating', 'started_at': time.time(), 'turn_ts': 0.0}
            server._auto_cfg_write_locked(cfg)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 0, '接续事务进行中的窗口不注入提醒')

    def test_remind_persist_fail_visible_and_no_send(self):
        # GPT 评审遗漏A：意图写盘失败必须可见（tick 返回错误）且不得注入
        self.enable(80)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        sent = []
        (self.tdir / 'tr2.jsonl').write_text('{}\n', encoding='utf-8')

        def fake_send(sid, text, images=None, msg_uuid=None):
            sent.append((sid, text))
            return {'ok': True, 'via': 'pty'}
        with mock.patch.object(server, 'list_windows', lambda: {'windows': [w]}), \
             mock.patch.object(server, '_managed_send', fake_send), \
             mock.patch.object(server, '_managed_lookup', lambda sid: {'term': True, 'pid': 100}), \
             mock.patch.object(server, '_find_session_file', lambda sid: self.tdir / 'tr2.jsonl'), \
             mock.patch.object(server, '_transcript_activity',
                               lambda p: {'pending': [], 'pending_user': []}), \
             mock.patch.object(server, '_auto_cfg_write_locked', lambda *a, **k: False):
            r = server._auto_continue_tick()
        self.assertEqual(len(sent), 0, '状态写盘失败时不得注入')
        self.assertIs(r.get('ok'), True, '提醒子系统故障不得阻断既有接续（错误另行记录）')
        self.assertEqual(len(sent), 0, '状态写盘失败时不得注入')
        # 写盘恢复后，下一 tick 正常注入
        (self.tdir / 'tr2.jsonl').write_text('{}\n', encoding='utf-8')
        r, sent2 = self._tick_with([w])
        self.assertEqual(len(sent2), 1)

    def test_remind_never_below_threshold(self):
        # 用户令(2026-12-24)：唯一判据=当前窗口上下文长度，未到设定阈值绝不发送（10%/50%/59.9% 都不发）
        self.enable(60)
        self.enroll('s1', 100, term=True)
        for pct in (10.0, 50.0, 59.9):
            w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=pct)
            w['context_used'] = int(pct * 10000)
            w['context_limit'] = 1000000
            r, sent = self._tick_with([w])
            self.assertEqual(len(sent), 0, '上下文 %s%% 低于设定阈值 60%%，不得发送' % pct)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=60.0)
        w['context_used'] = 600000
        w['context_limit'] = 1000000
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 1, '精确达到设定阈值(60%)才发送')

    def test_remind_no_early_send_from_rounding(self):
        # 显示值四舍五入到阈值（60.0%）但实际用量 59.96%：整数精确比较必须拦住，不许提前
        self.enable(60)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=60.0)
        w['context_used'] = 599600
        w['context_limit'] = 1000000
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 0, '实际 59.96% 未到 60% 阈值，显示值四舍五入不得触发提前发送')


    def test_remind_rearm_exact_15_boundary(self):
        # GPT 复审 P1：恰好回落15点必须重臂；回落不足15点不得重臂
        self.enable(80)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 1)
        # 恰好 65.0（=80-15）→ 应重臂
        w65 = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=65.0)
        w65['context_used'] = 650000; w65['context_limit'] = 1000000
        r, sent = self._tick_with([w65])
        self.assertEqual(len(sent), 0)
        w85 = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        w85['context_used'] = 850000; w85['context_limit'] = 1000000
        r, sent = self._tick_with([w85])
        self.assertEqual(len(sent), 1, '恰好回落15点已重臂，应可再次提醒')

    def test_remind_no_rearm_below_drop_boundary(self):
        # 回落不足15点（65.1）→ 不得重臂，同档不得再发
        self.enable(80)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 1)
        w651 = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=65.1)
        w651['context_used'] = 651000; w651['context_limit'] = 1000000
        r, sent = self._tick_with([w651])
        self.assertEqual(len(sent), 0)
        w2 = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        w2['context_used'] = 850000; w2['context_limit'] = 1000000
        r, sent = self._tick_with([w2])
        self.assertEqual(len(sent), 0, '未达重臂条件，同档不得再次发送')

    def test_remind_tier_round_trip_80_90_80(self):
        # GPT 复审 P1：改档往返=新周期，80→90→80 回到 80 时应重新提醒
        self.enable(80)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 1)
        server._auto_continue_set({'threshold': 90})   # 85 < 90：不发，旧档清空
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 0, '未到新档90，不得发送')
        server._auto_continue_set({'threshold': 80})   # 回到80：新周期，立即按80档提醒
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 1, '80→90→80 往返后应重新提醒')

    def test_remind_contradictory_pct_and_used_no_rearm_no_resend(self):
        # GPT 复审 N3：显示 pct 与原始计数矛盾时，重臂与发送同源（原始值），不得误清档/重复发送
        self.enable(80)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 1)
        w_bad = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=50.0)
        w_bad['context_used'] = 850000; w_bad['context_limit'] = 1000000   # 显示50%但原始85%矛盾
        r, sent = self._tick_with([w_bad])
        self.assertEqual(len(sent), 0, '矛盾数据不得触发误重臂后的重复发送')

    def test_remind_unknown_state_blocked(self):
        # GPT 复审 P0：状态字段缺失/为空 → 正向忙态确认不通过，不得注入
        self.enable(80)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, raw_status='', state='', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 0, '未知状态不得注入')

    def test_remind_write_exception_uncertain_no_retry(self):
        # GPT 复审 P1：写入抛异常=可能已提交 → 交付不确定，禁止自动重试
        self.enable(80)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000

        ts = FakeTerm()
        ts.master_fd = -1    # 坏 fd：select/os.write 抛异常 → 交付不确定
        r, sent = self._tick_with([w], term_objs={'s1': ts})
        self.assertEqual(len(sent), 0)
        cfg = server._auto_cfg_read()
        rec = cfg['windows']['s1']
        self.assertEqual(rec['remind_phase'], 'uncertain')
        self.assertTrue(any(e.get('status') == 'remind_uncertain' for e in cfg['events']))
        # 下一 tick 不得自动重试
        r, sent = self._tick_with([w], term_objs={'s1': FakeTerm()})
        self.assertEqual(len(sent), 0, '交付不确定后不得自动重发')

    def test_remind_write_timeout_uncertain(self):
        # GPT 复审 P1：PTY 写入阻塞必须有上限，超时按交付不确定，不无限拖住监控
        self.enable(80)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000
        ts = FakeTerm()
        held = threading.Event()
        release = threading.Event()

        def holder():
            with ts.write_lock:
                held.set()
                release.wait(2.0)
        th = threading.Thread(target=holder, daemon=True)
        th.start()
        self.assertTrue(held.wait(1.0))
        old_to = server.AUTO_REMIND_SEND_TIMEOUT
        server.AUTO_REMIND_SEND_TIMEOUT = 0.2
        t0 = time.time()
        try:
            r, sent = self._tick_with([w], term_objs={'s1': ts})
        finally:
            server.AUTO_REMIND_SEND_TIMEOUT = old_to
            release.set()
            th.join(1.0)
        elapsed = time.time() - t0
        self.assertLess(elapsed, 1.5, '写锁不可用必须在限时有界返回，不得悬挂')
        self.assertEqual(len(sent), 0, '写锁不可用=零提交，不得写入')
        cfg = server._auto_cfg_read()
        self.assertEqual(cfg['windows']['s1']['remind_phase'], 'failed', '零提交失败可冷却重试')
        self.assertTrue(any(e.get('status') == 'remind_failed' for e in cfg['events']))

    def test_remind_stale_admission_cancelled_mid_batch(self):
        # GPT 复审 N1：逐窗事务——A 发送阻塞期间 B 进入权限确认 → B 在自己的实时准入处被取消
        self.enable(80)
        self.enroll('s1', 100, term=True)
        self.enroll('s2', 101, term=True)
        w1 = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        w1['context_used'] = 850000; w1['context_limit'] = 1000000
        w2 = make_win('s2', 101, term=True, raw_status='busy', state='busy', context_pct=85.0)
        w2['context_used'] = 850000; w2['context_limit'] = 1000000
        started = threading.Event()
        gate = threading.Event()

        ts1, ts2 = FakeTerm(), FakeTerm()
        tr = self.tdir / 'tr.jsonl'
        tr.write_text('{}\n', encoding='utf-8')
        wins = [w1, w2]
        lookup = lambda sid: {'term': True, 'pid': (100 if sid == 's1' else 101),
                              'term_obj': (ts1 if sid == 's1' else ts2)}
        holder = {}
        def run():
            with mock.patch.object(server, 'list_windows', lambda: {'windows': wins}), \
                 mock.patch.object(server, '_managed_lookup', lookup), \
                 mock.patch.object(server, '_find_session_file', lambda sid: tr), \
                 mock.patch.object(server, '_transcript_activity', lambda p: {'pending': [], 'pending_user': []}), \
                 mock.patch.object(server.select, 'select', self._blocking_select(ts1.master_fd, started, gate)):
                holder['r'] = server._auto_continue_tick()
        th = threading.Thread(target=run)
        th.start()
        self.assertTrue(started.wait(3.0), 'A 的发送应已开始并阻塞')
        w2['waitingFor'] = 'permission'    # A 阻塞期间，B 进入权限确认
        gate.set()
        th.join(5.0)
        self.assertFalse(th.is_alive())
        self.assertEqual(len(ts1.drain_pipe()), 1, 'A 应已发送')
        self.assertEqual(len(ts2.drain_pipe()), 0, 'B 在实时准入已不通过，不得发送（旧快照不得直接发送）')

    def test_remind_disabled_mid_batch_cancels_rest(self):
        # GPT 复审 N1：A 发送期间用户关闭提醒 → 后续窗口的旧意图不再发送
        self.enable(80)
        self.enroll('s1', 100, term=True)
        self.enroll('s2', 101, term=True)
        w1 = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        w1['context_used'] = 850000; w1['context_limit'] = 1000000
        w2 = make_win('s2', 101, term=True, raw_status='busy', state='busy', context_pct=85.0)
        w2['context_used'] = 850000; w2['context_limit'] = 1000000
        started = threading.Event()
        gate = threading.Event()

        ts1, ts2 = FakeTerm(), FakeTerm()
        tr = self.tdir / 'tr.jsonl'
        tr.write_text('{}\n', encoding='utf-8')
        wins = [w1, w2]
        lookup = lambda sid: {'term': True, 'pid': (100 if sid == 's1' else 101),
                              'term_obj': (ts1 if sid == 's1' else ts2)}
        holder = {}
        def run():
            with mock.patch.object(server, 'list_windows', lambda: {'windows': wins}), \
                 mock.patch.object(server, '_managed_lookup', lookup), \
                 mock.patch.object(server, '_find_session_file', lambda sid: tr), \
                 mock.patch.object(server, '_transcript_activity', lambda p: {'pending': [], 'pending_user': []}), \
                 mock.patch.object(server.select, 'select', self._blocking_select(ts1.master_fd, started, gate)):
                holder['r'] = server._auto_continue_tick()
        th = threading.Thread(target=run)
        th.start()
        self.assertTrue(started.wait(3.0))
        server._auto_continue_set({'remind_enabled': False})   # A 发送期间关闭提醒（send 在锁外，可设置）
        gate.set()
        th.join(5.0)
        # v4 整改：首字节前再复核（等待可写期间状态变化）→ 已关闭提醒后，A 的未写出意图也被取消
        self.assertEqual(len(ts1.drain_pipe()), 0, '关闭提醒发生在首字节前，A 也不得再写出')
        self.assertEqual(len(ts2.drain_pipe()), 0, '用户关闭提醒后，后续窗口不得再发送')

    def test_remind_record_tx_conflict_no_write(self):
        # GPT 复审 N2：发送期间登记被替换（generation 变化）→ 旧结果不得写入新记录，且冲突留痕
        self.enable(80)
        self.enroll('s1', 100, term=True)
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        w['context_used'] = 850000; w['context_limit'] = 1000000
        started = threading.Event()
        gate = threading.Event()

        ts1 = FakeTerm()
        tr = self.tdir / 'tr.jsonl'
        tr.write_text('{}\n', encoding='utf-8')
        lookup = lambda sid: {'term': True, 'pid': 100, 'term_obj': ts1}
        holder = {}
        def run():
            with mock.patch.object(server, 'list_windows', lambda: {'windows': [w]}), \
                 mock.patch.object(server, '_managed_lookup', lookup), \
                 mock.patch.object(server, '_find_session_file', lambda sid: tr), \
                 mock.patch.object(server, '_transcript_activity', lambda p: {'pending': [], 'pending_user': []}), \
                 mock.patch.object(server.select, 'select', self._blocking_select(ts1.master_fd, started, gate)):
                holder['r'] = server._auto_continue_tick()
        th = threading.Thread(target=run)
        th.start()
        self.assertTrue(started.wait(3.0))
        with server.AUTO_CONTINUE_LOCK:
            cfg = server._auto_cfg_read_locked()
            cfg['windows']['s1']['generation'] = 99    # 模拟发送期间登记对象被替换
            server._auto_cfg_write_locked(cfg)
        gate.set()
        th.join(5.0)
        cfg = server._auto_cfg_read()
        rec = cfg['windows']['s1']
        self.assertEqual(rec['remind_phase'], 'sending', '旧结果不得写入被替换的新记录')
        self.assertIsNone(rec['reminded_at_pct'])
        self.assertTrue(any(e.get('status') == 'remind_conflict' for e in cfg['events']), '冲突必须留痕')

    def test_remind_no_send_when_raw_counts_unusable(self):
        # 用户硬约束(2026-12-24)+GPT 复审 P0：原始计数缺失/为零/非法时,即使显示值达标也绝不发送
        self.enable(60)
        self.enroll('s1', 100, term=True)
        # 场景1: 原始计数为零,显示值 60.0
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=60.0)
        w['context_used'] = 0; w['context_limit'] = 1000000
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 0, '原始计数为零:无法证明达阈值,不得发送')
        # 场景2: 原始计数缺失
        w2 = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=60.0)
        w2['context_used'] = None; w2['context_limit'] = None
        r, sent = self._tick_with([w2])
        self.assertEqual(len(sent), 0, '原始计数缺失:不得退回显示值发送')
        # 场景3: 原始上限非法
        w3 = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=60.0)
        w3['context_used'] = 600000; w3['context_limit'] = 0
        r, sent = self._tick_with([w3])
        self.assertEqual(len(sent), 0, '原始上限非法:不得发送')

    def test_remind_master_switch_off_no_send(self):
        # 提醒随自动接续总开关：总开关关闭则不监控也不提醒
        cfg = server._auto_default_cfg()
        cfg['enabled'] = True
        cfg['epoch'] = 'e1'
        cfg['windows'] = {'s1': {'pid': 100, 'term': True, 'epoch': 'e1', 'slot_id': 's1',
                                 'generation': 0, 'origin': 'test', 'enrolled_at': time.time() - 60,
                                 'initial_user_ts': 0.0, 'lineage': 's1', 'attempts': 0,
                                 'next_retry_at': 0.0, 'last_error': '', 'last_attempt_at': 0.0,
                                 'last_trigger_pct': None, 'last_trigger_turn_ts': 0.0,
                                 'recent_continues': [], 'paused_reason': '', 'in_flight': None,
                                 'reminded_at_pct': None, 'reminded_threshold': None, 'reminded_ts': 0.0}}
        with server.AUTO_CONTINUE_LOCK:
            server._auto_cfg_write_locked(cfg)
        server._auto_continue_set({'enabled': False})
        w = make_win('s1', 100, term=True, raw_status='busy', state='busy', context_pct=85.0)
        r, sent = self._tick_with([w])
        self.assertEqual(len(sent), 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
