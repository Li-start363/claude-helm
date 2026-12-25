#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""后端常驻性回归测试：不打开网页、不做前端轮询，核验七项机制仍由后端进程独立完成。

覆盖：
  1. GET /api/windows —— 窗口列表 + 子代理 finished 后 1 分钟自动隐藏（按请求时刻计算，非前端定时器）
  2. 双层路由判定 + 8787 代理原样透传 + 「按当前模型打分」后台线程结果落盘
  3. 注入 / 失败回滚 / 撤销注入
  4. 端口身份保护（外部 switchkit / 非 switchkit 占用 → 停用双层路由并拒绝注入）
  5. /api/diagnostics 后端计算
  6. 定时任务：服务启动后由进程内调度线程到点经 UDS 投递（全程 0 次 HTTP 请求）
  7. 打分线程不依赖页面轮询；cron 星期字段 7=周日 修正回归

运行：python3 -I tests/test_headless_backend.py
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import server  # noqa: E402

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _project_key(home):
    return '-' + re.sub(r'[^A-Za-z0-9]+', '-', str(home).strip('/')).strip('-')


def _write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding='utf-8')


class _ServerProc:
    """以临时 HOME 启动真实 server.py 子进程（隔离 8765/8787，避免碰到本机正在运行的服务）。"""

    def __init__(self, home, proxy_port=None, port=None):
        self.home = Path(home)
        self.port = port or _free_port()
        self.proxy_port = proxy_port or _free_port()
        env = os.environ.copy()
        for k in ('http_proxy', 'https_proxy', 'all_proxy', 'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY'):
            env.pop(k, None)
        env['NO_PROXY'] = '127.0.0.1,localhost'
        env['HOME'] = str(self.home)
        if os.name == 'nt':
            env['USERPROFILE'] = str(self.home)
        env['CLAUDE_HELM_PROXY_PORT'] = str(self.proxy_port)
        env['CCVIEW_NO_OPEN'] = '1'
        for k in ('ANTHROPIC_MODEL', 'ANTHROPIC_BASE_URL', 'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_API_KEY'):
            env.pop(k, None)
        self.log_path = self.home / 'server_test.log'
        self._log = open(self.log_path, 'ab')
        self.proc = subprocess.Popen(
            [sys.executable, '-I', str(REPO / 'server.py'), '--port', str(self.port)],
            env=env, stdout=self._log, stderr=subprocess.STDOUT)

    def get(self, path, timeout=5):
        req = urllib.request.Request(f'http://127.0.0.1:{self.port}{path}')
        with _OPENER.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode('utf-8'))

    def post(self, path, payload=None, timeout=30):
        data = json.dumps(payload or {}).encode('utf-8')
        req = urllib.request.Request(f'http://127.0.0.1:{self.port}{path}', data=data,
                                     headers={'Content-Type': 'application/json'})
        with _OPENER.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode('utf-8'))

    def post_proxy(self, path, payload, timeout=10):
        data = json.dumps(payload).encode('utf-8')
        req = urllib.request.Request(f'http://127.0.0.1:{self.proxy_port}{path}', data=data,
                                     headers={'Content-Type': 'application/json'})
        with _OPENER.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode('utf-8'))

    def wait_ready(self, timeout=10):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                self.get('/api/diagnostics', timeout=1)
                return True
            except Exception as e:
                last = e
                if self.proc.poll() is not None:
                    break
                time.sleep(0.08)
        raise RuntimeError(f'server 未就绪: {last}; log={self.log_path.read_text(errors="ignore")[-800:]}')

    def stop(self):
        try:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=3)
        finally:
            try:
                self._log.close()
            except Exception:
                pass


def _make_window(home, sid='sess-1', pid=None, project='proj', extra=None):
    """写一个「存活中的外部 CLI 会话」夹具：~/.claude/sessions/<pid>.json + 转录文件。"""
    home = Path(home)
    pid = pid or _sleep_proc()
    proj_dir = home / '.claude' / 'projects' / project
    proj_dir.mkdir(parents=True, exist_ok=True)
    transcript = proj_dir / f'{sid}.jsonl'
    with open(transcript, 'a', encoding='utf-8') as f:
        f.write(json.dumps({'type': 'user', 'cwd': '/tmp', 'timestamp': '2026-12-20T00:00:00Z',
                            'message': {'role': 'user', 'content': '后台常驻性测试'}}) + '\n')
        f.write(json.dumps({'type': 'assistant', 'cwd': '/tmp', 'timestamp': '2026-12-20T00:00:01Z',
                            'message': {'role': 'assistant', 'model': 'test-model',
                                        'content': [{'type': 'text', 'text': 'ok'}]}}) + '\n')
    rec = {'pid': pid, 'sessionId': sid, 'name': 'test-win', 'cwd': '/tmp', 'status': 'idle',
           'startedAt': '2026-12-20T00:00:00Z', 'updatedAt': int(time.time() * 1000)}
    if extra:
        rec.update(extra)
    _write_json(home / '.claude' / 'sessions' / f'{pid}.json', rec)
    return pid, proj_dir, transcript


def _make_subagent(proj_dir, sid, agent_id, finished=True, age_s=5, desc='测试子代理'):
    base = Path(proj_dir) / sid / 'subagents'
    base.mkdir(parents=True, exist_ok=True)
    meta = base / f'{agent_id}.meta.json'
    jsonl = base / f'{agent_id}.jsonl'
    _write_json(meta, {'description': desc, 'agentType': 'Explore', 'finished': finished})
    jsonl.write_text(json.dumps({'type': 'assistant', 'timestamp': '2026-12-20T00:00:01Z',
                                 'message': {'role': 'assistant',
                                             'content': [{'type': 'text', 'text': '子代理输出'}]}}) + '\n',
                     encoding='utf-8')
    ts = time.time() - age_s
    os.utime(meta, (ts, ts))
    return meta


_SLEEP_PROCS = {}


def _sleep_proc():
    """一个存活且不会自己退出的子进程，用来充当「运行中的 CLI 窗口 pid」。"""
    cmd = [sys.executable, '-c', 'import time; time.sleep(120)'] if os.name == 'nt' else ['/bin/sleep', '120']
    p = subprocess.Popen(cmd)
    _SLEEP_PROCS[p.pid] = p
    return p.pid


def _kill_pid(pid):
    p = _SLEEP_PROCS.pop(int(pid), None)
    if p is not None:
        try:
            p.terminate()
            p.wait(timeout=2)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
        return
    try:
        os.kill(int(pid), 15)
    except Exception:
        pass


class _StubLLM:
    """本地 OpenAI / Anthropic 双协议桩：记录每次请求，按模型/系统提示返回固定内容。"""

    def __init__(self):
        self.calls = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get('Content-Length') or 0)
                try:
                    body = json.loads(self.rfile.read(n).decode('utf-8') or '{}')
                except Exception:
                    body = {}
                model = str(body.get('model') or '')
                if self.path.endswith('/chat/completions'):
                    msgs = body.get('messages') or []
                    sys_txt = str((msgs[0] or {}).get('content') or '') if msgs else ''
                    user_txt = str((msgs[-1] or {}).get('content') or '') if msgs else ''
                    if '盲评裁判' in sys_txt:
                        content = '{"a": 90, "b": 80}'
                        kind = 'judge'
                    elif model.startswith('exe'):
                        content = '执行答案'
                        kind = 'exec'
                    else:
                        content = '【目标】完成函数\n【步骤】1. 实现求和'
                        kind = 'plan'
                    outer.calls.append({'path': self.path, 'model': model, 'kind': kind,
                                        'sys': sys_txt, 'user': user_txt[:80]})
                    out = {'choices': [{'message': {'role': 'assistant', 'content': content}}],
                           'usage': {'prompt_tokens': 11, 'completion_tokens': 7}}
                else:
                    sys_txt = json.dumps(body.get('system'), ensure_ascii=False)
                    outer.calls.append({'path': self.path, 'model': model, 'kind': 'forward',
                                        'sys': sys_txt, 'tools': body.get('tools')})
                    text = '执行层最终答案' if model.startswith('exe') else '决策层直答'
                    out = {'type': 'message', 'role': 'assistant', 'model': model,
                           'content': [{'type': 'text', 'text': text}],
                           'usage': {'input_tokens': 9, 'output_tokens': 5}}
                raw = json.dumps(out, ensure_ascii=False).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.port = _free_port()
        self.httpd = ThreadingHTTPServer(('127.0.0.1', self.port), H)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:
            pass


class _DummyStateServer:
    """占住代理端口，按模式模拟：foreign（404）/ external（switchkit 无 helm 标识）/ helm（带标识）。"""

    def __init__(self, mode):
        self.mode = mode
        outer_mode = mode

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path != '/api/state':
                    self.send_response(404)
                    self.end_headers()
                    return
                if outer_mode == 'foreign':
                    raw = json.dumps({'hello': 'not-switchkit'}).encode('utf-8')
                else:
                    raw = json.dumps({'dual': {'decision': {}, 'execution': {}}}).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                if outer_mode == 'helm':
                    self.send_header('X-Switchkit-Impl', 'claude-helm')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.port = _free_port()
        self.httpd = ThreadingHTTPServer(('127.0.0.1', self.port), H)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:
            pass


class HeadlessCoreTests(unittest.TestCase):
    """无前端连接时：窗口列表 / 子代理 1 分钟过期 / 诊断 / 路由判定 / 打分 / 注入回滚。"""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix='helmh_', dir=tempfile.gettempdir()))
        self.pid = None
        self.srv = None

    def tearDown(self):
        if self.srv:
            self.srv.stop()
        if self.pid:
            _kill_pid(self.pid)
        shutil.rmtree(self.home, ignore_errors=True)

    def test_windows_and_subagent_expiry_are_backend_computed(self):
        self.pid, proj_dir, _ = _make_window(self.home, sid='sess-exp')
        _make_subagent(proj_dir, 'sess-exp', 'agent-fresh', finished=True, age_s=5, desc='刚完成')
        _make_subagent(proj_dir, 'sess-exp', 'agent-old', finished=True, age_s=120, desc='早已完成')
        _make_subagent(proj_dir, 'sess-exp', 'agent-run', finished=False, age_s=30, desc='在跑')
        _write_json(self.home / '.config' / 'claude-local-view' / 'prefs.json', {'mechanism_injected': True})
        self.srv = _ServerProc(self.home)
        self.srv.wait_ready()

        d = self.srv.get('/api/windows')
        win = next(w for w in d['windows'] if w.get('sessionId') == 'sess-exp')
        subs = win['subagents']
        active_ids = {s['id'] for s in subs['active']}
        recent_ids = {s['id'] for s in subs['recent']}
        self.assertIn('agent-run', active_ids)
        self.assertIn('agent-fresh', recent_ids)
        self.assertNotIn('agent-old', recent_ids, 'finished 超过 60 秒应不再显示（由后端按请求时刻判断）')
        fresh = next(s for s in subs['recent'] if s['id'] == 'agent-fresh')
        self.assertEqual(fresh['status'], 'done')

        # 不重启、无任何前端轮询：只把 meta mtime 拨到 61 秒前，再请求即自动隐藏
        meta = proj_dir / 'sess-exp' / 'subagents' / 'agent-fresh.meta.json'
        old = time.time() - 61
        os.utime(meta, (old, old))
        d2 = self.srv.get('/api/windows')
        win2 = next(w for w in d2['windows'] if w.get('sessionId') == 'sess-exp')
        self.assertEqual([s for s in win2['subagents']['recent'] if s['id'] == 'agent-fresh'], [])

        diag = self.srv.get('/api/diagnostics')
        items = {i['key']: i for i in diag['items']}
        self.assertTrue(items['proxy']['ok'], diag)
        self.assertTrue(items['inject']['ok'])
        self.assertIn('在线', items['proxy']['detail'])

    def test_route_decision_proxy_and_scoring_without_page(self):
        self.pid, _, _ = _make_window(self.home, sid='sess-route')
        stub = _StubLLM()
        dual_path = self.home / '.config' / 'switchkit' / 'dual.json'
        routes_path = self.home / '.config' / 'switchkit' / 'routes.json'
        dual = {
            'decision': {'model': 'dec-m', 'base_url': f'http://127.0.0.1:{stub.port}/v1', 'key_file': 'sk-test'},
            'execution': {'model': 'exe-m', 'base_url': f'http://127.0.0.1:{stub.port}/v1', 'key_file': 'sk-test'},
            'proxy_mode': 'split',
        }
        _write_json(dual_path, dual)
        _write_json(routes_path, {'ts': 'init', 'rows': [
            {'key': '代码', 'choice': 'ours', 'enabled': True, 'gain': 5, 'scored': True,
             'models': {'d': 'dec-m', 'e': 'exe-m'}}]})
        self.srv = _ServerProc(self.home)
        self.srv.wait_ready()
        try:
            # 1) 命中规则且分数有效 → 双层分工：决策层出规格 → 注入 system → 原样透传到执行层
            payload = {'model': 'claude-x', 'max_tokens': 100,
                       'messages': [{'role': 'user', 'content': '写一个 python 函数求两数之和'}]}
            r1 = self.srv.post_proxy('/v1/messages', payload)
            self.assertEqual(r1['content'][0]['text'], '执行层最终答案')
            kinds = [c for c in stub.calls if c['kind'] in ('plan', 'forward')]
            self.assertEqual([c['model'] for c in kinds], ['dec-m', 'exe-m'])
            self.assertIn('【决策层规格', kinds[1]['sys'])
            log_path = self.home / '.config' / 'switchkit' / 'dispatch_log.jsonl'
            rows = [json.loads(x) for x in log_path.read_text(encoding='utf-8').splitlines() if x.strip()]
            done = [x for x in rows if x.get('stage') in ('exec_done', 'pass_done')][-1]
            deadline = time.time() + 2
            while done.get('selected_route') != '双层分工' and time.time() < deadline:
                time.sleep(0.05)
                rows = [json.loads(x) for x in log_path.read_text(encoding='utf-8').splitlines() if x.strip()]
                done = [x for x in rows if x.get('stage') in ('exec_done', 'pass_done')][-1]
            self.assertEqual(done.get('selected_route'), '双层分工')
            self.assertEqual(done.get('actual_route'), '双层分工')
            self.assertEqual(done.get('decision_status'), 'ok')
            self.assertTrue(done.get('plan_injected'))

            # 2) 「按当前模型打分」：只 POST 一次，结果由后台线程自行写回 routes.json（不靠页面轮询）
            stub.calls.clear()
            sr = self.srv.post('/api/route/score')
            self.assertTrue(sr.get('ok'), sr)
            deadline = time.time() + 15
            scored = None
            while time.time() < deadline:
                try:
                    cur = json.loads(routes_path.read_text(encoding='utf-8'))
                except Exception:
                    cur = {}
                rows = cur.get('rows') or []
                if len(rows) == 5 and all(r.get('gain') is not None for r in rows):
                    scored = cur
                    break
                time.sleep(0.05)
            self.assertIsNotNone(scored, '打分线程未在无页面轮询下把结果写回 routes.json')
            self.assertTrue(all(r['models'] == {'d': 'dec-m', 'e': 'exe-m'} for r in scored['rows']))
            self.assertEqual(len([c for c in stub.calls if c['kind'] in ('plan', 'judge')]), 10)
            self.assertEqual(len([c for c in stub.calls if c['kind'] == 'exec']), 10)
            st = self.srv.get('/api/route/score_status')
            self.assertFalse(st['running'])
            self.assertEqual(st['done'], 20)
            rt = self.srv.get('/api/route')
            self.assertTrue(all(r['fresh'] and r['usable'] for r in rt['rules']), rt['rules'])

            # 3) 换执行层模型 → 分数立即过期（后端按当前配置判断）→ 走沿用原方式（只调执行层）
            dual['execution']['model'] = 'exe-m2'
            _write_json(dual_path, dual)
            stub.calls.clear()
            r2 = self.srv.post_proxy('/v1/messages', payload)
            self.assertEqual(r2['content'][0]['text'], '执行层最终答案')
            self.assertEqual([c['model'] for c in stub.calls if c['kind'] == 'forward'], ['exe-m2'])
            self.assertFalse([c for c in stub.calls if c['kind'] == 'plan'])
            rows = [json.loads(x) for x in log_path.read_text(encoding='utf-8').splitlines() if x.strip()]
            done2 = [x for x in rows if x.get('stage') in ('exec_done', 'pass_done')][-1]
            deadline = time.time() + 2
            while done2.get('selected_route') != '沿用原方式' and time.time() < deadline:
                time.sleep(0.05)  # 响应先于日志落盘，等后台线程写完
                rows = [json.loads(x) for x in log_path.read_text(encoding='utf-8').splitlines() if x.strip()]
                done2 = [x for x in rows if x.get('stage') in ('exec_done', 'pass_done')][-1]
            self.assertEqual(done2.get('selected_route'), '沿用原方式')
            self.assertEqual(done2.get('actual_route'), '直通执行层')
            rt2 = self.srv.get('/api/route')
            self.assertFalse(any(r['fresh'] for r in rt2['rules']))
        finally:
            stub.stop()

    def test_inject_rollback_and_undo(self):
        self.pid, _, _ = _make_window(self.home, sid='sess-inj')
        _write_json(self.home / '.claude' / 'ccswitch-live' / 'settings.json', {'env': {
            'ANTHROPIC_MODEL': 'test/model-x[1M]',
            'ANTHROPIC_BASE_URL': 'https://api.example.test',
            'ANTHROPIC_AUTH_TOKEN': 'sk-secret-test',
        }})
        dual_path = self.home / '.config' / 'switchkit' / 'dual.json'
        initial = {'decision': {'model': 'old-d'}, 'execution': {'model': 'old-e'}, 'proxy_mode': 'hold'}
        _write_json(dual_path, initial)
        mech_dir = self.home / '.config' / 'claude-local-view' / 'mechanism'
        mech_dir.parent.mkdir(parents=True, exist_ok=True)
        mech_dir.write_text('blocker', encoding='utf-8')  # 让写机制文件失败，验证回滚
        self.srv = _ServerProc(self.home)
        self.srv.wait_ready()

        r_fail = self.srv.post('/api/route/inject')
        self.assertFalse(r_fail.get('ok'), r_fail)
        self.assertIn('写机制文件失败', r_fail.get('error', ''))
        self.assertEqual(json.loads(dual_path.read_text(encoding='utf-8')), initial, '失败后 dual.json 必须回滚到注入前')
        prefs = json.loads((self.home / '.config' / 'claude-local-view' / 'prefs.json').read_text(encoding='utf-8')) \
            if (self.home / '.config' / 'claude-local-view' / 'prefs.json').is_file() else {}
        self.assertFalse(prefs.get('mechanism_injected'))

        mech_dir.unlink()
        r_ok = self.srv.post('/api/route/inject')
        self.assertTrue(r_ok.get('ok'), r_ok)
        cur = json.loads(dual_path.read_text(encoding='utf-8'))
        self.assertEqual(cur['proxy_mode'], 'split')
        self.assertEqual(cur['decision']['model'], 'test/model-x')
        self.assertEqual(cur['execution']['model'], 'test/model-x')
        self.assertEqual(cur['decision']['base_url'], 'https://api.example.test/v1')
        names = sorted(p.name for p in mech_dir.iterdir())
        self.assertEqual(len(names), 4, names)
        rt = self.srv.get('/api/route')
        self.assertTrue(rt['injected'])
        self.assertTrue(rt['router_default'])
        self.assertTrue(rt['proxy_ok'])

        r_undo = self.srv.post('/api/route/undo_inject')
        self.assertTrue(r_undo.get('ok'), r_undo)
        rt2 = self.srv.get('/api/route')
        self.assertFalse(rt2['injected'])
        self.assertFalse(rt2['router_default'])

    def test_port_identity_guard_refuses_wrong_occupant(self):
        self.pid, _, _ = _make_window(self.home, sid='sess-port')
        _write_json(self.home / '.claude' / 'ccswitch-live' / 'settings.json', {'env': {
            'ANTHROPIC_MODEL': 'test/model-x[1M]',
            'ANTHROPIC_BASE_URL': 'https://api.example.test',
            'ANTHROPIC_AUTH_TOKEN': 'sk-secret-test',
        }})
        expect = {
            'foreign': (False, 'foreign', '其他服务'),
            'external': (False, 'external', '独立版'),
            'helm': (True, 'helm', ''),
        }
        for mode, (ok, prov, err_part) in expect.items():
            dummy = _DummyStateServer(mode)
            srv = _ServerProc(self.home, proxy_port=dummy.port)
            try:
                srv.wait_ready()
                rt = srv.get('/api/route')
                self.assertEqual(bool(rt.get('proxy_ok')), ok, f'{mode}: {rt}')
                self.assertEqual(rt.get('proxy_provenance'), prov, mode)
                if err_part:
                    self.assertIn(err_part, rt.get('proxy_error') or '', mode)
                diag = srv.get('/api/diagnostics')
                pitem = next(i for i in diag['items'] if i['key'] == 'proxy')
                self.assertEqual(bool(pitem['ok']), ok, mode)
                if not ok:
                    r = srv.post('/api/route/inject')
                    self.assertFalse(r.get('ok'), f'{mode} 被占时不应允许注入')
                    self.assertIn('代理', r.get('error', ''), r)
                    # 占位期间不得把已授权车型写成 split
                    self.assertFalse((self.home / '.config' / 'switchkit' / 'dual.json').is_file()
                                     and json.loads((self.home / '.config' / 'switchkit' / 'dual.json')
                                                    .read_text(encoding='utf-8')).get('proxy_mode') == 'split')
            finally:
                srv.stop()
                dummy.stop()


class HeadlessSchedulerTests(unittest.TestCase):
    """定时任务：服务进程启动后由进程内调度线程到点投递，全程不打开页面、不发任何 HTTP 请求。"""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix='helmh_', dir=tempfile.gettempdir()))
        self.pid = None
        self.srv = None
        self.uds = None
        self.received = []
        self.ev = threading.Event()
        self._stop = threading.Event()
        self._sock = None

    def tearDown(self):
        self._stop.set()
        if self.srv:
            self.srv.stop()
        if self._sock:
            try:
                self._sock.close()
            except Exception:
                pass
        if self.pid:
            _kill_pid(self.pid)
        shutil.rmtree(self.home, ignore_errors=True)

    def _listen_winpipe(self, pipe_name):
        """Windows 命名管道模拟服务端：接收 _uds_send 经 win_bridge.named_pipe_send 写入的 auth+消息字节。"""
        import ctypes
        import ctypes.wintypes as wt
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.CreateNamedPipeW.restype = wt.HANDLE
        k.CreateNamedPipeW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, ctypes.c_void_p]
        k.ConnectNamedPipe.argtypes = [wt.HANDLE, ctypes.c_void_p]
        k.ReadFile.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
        k.DisconnectNamedPipe.argtypes = [wt.HANDLE]
        k.CloseHandle.argtypes = [wt.HANDLE]

        def loop():
            while not self._stop.is_set():
                hp = k.CreateNamedPipeW(pipe_name, 3, 0, 10, 65536, 65536, 0, None)
                if not hp or hp == wt.HANDLE(-1).value:
                    time.sleep(0.05)
                    continue
                try:
                    if not k.ConnectNamedPipe(hp, None) and ctypes.get_last_error() != 535:
                        continue
                    buf = bytearray()
                    while not self._stop.is_set():
                        chunk = ctypes.create_string_buffer(65536)
                        got = wt.DWORD(0)
                        ok = k.ReadFile(hp, chunk, 65536, ctypes.byref(got), None)
                        if got.value:
                            buf.extend(chunk.raw[:got.value])
                        if not ok:
                            break
                        # 客户端一次连接内写完所有字节后关闭
                    if buf:
                        text = bytes(buf).decode('utf-8', 'ignore')
                        self.received.append(text)
                        if '【定时任务】' in text:
                            self.ev.set()
                finally:
                    k.DisconnectNamedPipe(hp)
                    k.CloseHandle(hp)

        threading.Thread(target=loop, daemon=True).start()

    def _listen_uds(self, path):
        if not hasattr(socket, 'AF_UNIX'):
            self.skipTest('当前平台 socket 无 AF_UNIX，跳过 POSIX UDS 钩子用例')
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.bind(str(path))
        self._sock.listen(5)
        self._sock.settimeout(0.2)

        def loop():
            while not self._stop.is_set():
                try:
                    conn, _ = self._sock.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                buf = b''
                conn.settimeout(2)
                try:
                    while True:
                        try:
                            chunk = conn.recv(65536)
                        except socket.timeout:
                            break
                        if not chunk:
                            break
                        buf += chunk
                finally:
                    try:
                        conn.close()
                    except Exception:
                        pass
                self.received.append(buf.decode('utf-8', 'ignore'))
                if '【定时任务】' in self.received[-1]:
                    self.ev.set()

        threading.Thread(target=loop, daemon=True).start()

    def test_custom_task_fires_with_zero_http_requests(self):
        if os.name == 'nt':
            self.uds = r'\\.\pipe\LOCAL\helm-sched-test-' + str(time.time_ns())
            self._listen_winpipe(self.uds)
        else:
            self.uds = self.home / 'sched.sock'
            self._listen_uds(self.uds)
        self.pid, _, _ = _make_window(self.home, sid='sched-sid', extra={
            'messagingSocketPath': str(self.uds)})
        # 跨会话投递设置 + 逐窗口口令（_uds_send 读取 <pid>.*.key 的 peerToken）
        _write_json(self.home / '.claude' / 'settings.json', {'crossSessionInbound': 'accept'})
        _write_json(self.home / '.claude' / 'sessions' / f'{self.pid}.sock.key', {'peerToken': 'tok-test'})
        _write_json(self.home / '.config' / 'claude-local-view' / 'custom_tasks.json', {'tasks': [{
            'id': 'c-regress', 'title': '回归定时任务', 'cron': '* * * * *',
            'description': '无前端也要到点投递', 'resources': '',
            'windowSessionId': 'sched-sid', 'windowPid': self.pid, 'windowLabel': 'test-win',
            'createdAt': time.time() - 3600, 'enabled': True,
            'lastFiredAt': None, 'lastFiredKey': '', 'lastResult': None, 'lastError': None,
        }]})
        self.srv = _ServerProc(self.home)
        # 注意：从这里到断言之间不发任何 HTTP 请求（不模拟前端）
        got = self.ev.wait(timeout=35)
        self.assertTrue(got, f'后台调度线程未在 35 秒内投递；已收到={self.received!r}')
        msg = self.received[-1]
        self.assertIn('【定时任务】回归定时任务', msg)
        self.assertIn('无前端也要到点投递', msg)
        self.assertIn('"token":"tok-test"', msg)
        # 投递完成后服务端还要回写结果（先占用 sending，再回写 ok/error）；轮询文件直到落定
        t = None
        deadline = time.time() + 3
        while time.time() < deadline:
            try:
                tasks = json.loads((self.home / '.config' / 'claude-local-view' / 'custom_tasks.json')
                                   .read_text(encoding='utf-8'))['tasks']
                if tasks and tasks[0].get('lastResult') in ('ok', 'error'):
                    t = tasks[0]
                    break
            except Exception:
                pass
            time.sleep(0.05)
        self.assertIsNotNone(t, '任务结果未回写')
        self.assertEqual(t.get('lastResult'), 'ok')
        self.assertIsNone(t.get('lastError'))
        self.assertTrue(str(t.get('lastFiredKey') or '').startswith(time.strftime('%Y%m%d%H')))


class ScoringAndCronUnitTests(unittest.TestCase):
    """进程内单元：打分线程独立跑完/失败收口；cron 星期 7=周日。"""

    def test_scoring_thread_runs_and_finishes_without_requests(self):
        marker = Path(tempfile.mkdtemp(prefix='helmh_', dir=tempfile.gettempdir())) / 'scored.flag'
        orig_load, orig_proxy, orig_log = server._load_switchkit, server._proxy_ok, server._log_err

        class Fake:
            INIT = {'running': False, 'done': 0, 'total': 20, 'line': '', 't0': 0, 'ts': ''}

            def api_init_rules(self):
                self.INIT.update(running=True, done=0, total=20, line='运行中', t0=time.time())
                time.sleep(0.25)
                self.INIT.update(done=20, line='完成 ✓')
                marker.write_text('done')
                self.INIT['running'] = False
                return {'ok': True}

        fake = Fake()
        try:
            server._load_switchkit = lambda: fake
            server._proxy_ok = lambda: True
            r = server._route_score_start()
            self.assertTrue(r.get('ok') and r.get('started'), r)
            deadline = time.time() + 3
            while time.time() < deadline and not marker.is_file():
                time.sleep(0.02)
            self.assertTrue(marker.is_file())
            time.sleep(0.05)
            st = server._route_score_state()
            self.assertFalse(st['running'])
            self.assertEqual(st['done'], 20)
            self.assertEqual(st['line'], '完成 ✓')
            self.assertFalse(server._SCORE_LOCK.locked())
        finally:
            server._load_switchkit, server._proxy_ok, server._log_err = orig_load, orig_proxy, orig_log
            shutil.rmtree(marker.parent, ignore_errors=True)

    def test_scoring_failure_releases_running_flag(self):
        orig_load, orig_proxy, orig_log = server._load_switchkit, server._proxy_ok, server._log_err

        class Fake:
            INIT = {'running': False, 'done': 0, 'total': 20, 'line': '', 't0': 0, 'ts': ''}

            def api_init_rules(self):
                raise RuntimeError('boom')

        fake = Fake()
        try:
            server._load_switchkit = lambda: fake
            server._proxy_ok = lambda: True
            server._log_err = lambda *a: None
            r = server._route_score_start()
            self.assertTrue(r.get('ok'), r)
            deadline = time.time() + 3
            while time.time() < deadline:
                st = server._route_score_state()
                if not st['running'] and '失败' in st['line']:
                    break
                time.sleep(0.02)
            st = server._route_score_state()
            self.assertFalse(st['running'])
            self.assertIn('打分失败', st['line'])
        finally:
            server._load_switchkit, server._proxy_ok, server._log_err = orig_load, orig_proxy, orig_log

    def test_cron_dow_seven_is_sunday_only(self):
        # 2026-12-20 是周日，2026-12-21 是周一
        sun = datetime(2026, 12, 20, 9, 0)
        mon = datetime(2026, 12, 21, 9, 0)
        self.assertTrue(server._cron_match('0 9 * * 7', sun))
        self.assertFalse(server._cron_match('0 9 * * 7', mon), 'dow=7 只能是周日，不能每天都匹配')
        self.assertTrue(server._cron_match('0 9 * * 0', sun))
        self.assertTrue(server._cron_match('0 9 * * 1-7', mon))
        self.assertTrue(server._cron_match('0 9 * * 1-7', sun))
        self.assertTrue(server._cron_match('0 9 * * 5-7', sun))
        self.assertFalse(server._cron_match('0 9 * * 5-7', mon))
        self.assertTrue(server._cron_match('0 9 * * *', mon))
        self.assertTrue(server._cron_match('0 9 * * 0,6', sun))
        self.assertFalse(server._cron_match('0 9 * * 0,6', mon))


if __name__ == '__main__':
    unittest.main(verbosity=2)
