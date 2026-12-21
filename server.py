#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Claude Helm
- 本机可视化工作台：只读 ~/.claude 会话转录展示；仅在用户操作时写配置（写前留快照）
- 只用 Python 标准库；默认只监听 127.0.0.1:8765
用法: python3 -I server.py [--port 8765]
"""
import argparse
import base64
import errno
import fcntl
import hashlib
import json
import os
import platform
import plistlib
import pty
import re
import struct
import sys
import tempfile
import termios
import time
import threading
import subprocess
import uuid
import socket
import shutil
import signal
import sqlite3
import shlex
import importlib.util
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, unquote, parse_qs

HOME = Path.home()
PROJECTS = HOME / '.claude' / 'projects'
SESS_DIR = HOME / '.claude' / 'sessions'
JOBS_DIR = HOME / '.claude' / 'jobs'
HOOKS_DIR = HOME / '.claude' / 'hooks'
SETTINGS_PATH = HOME / '.claude' / 'settings.json'
HERE = Path(getattr(sys, '_MEIPASS', str(Path(__file__).resolve().parent)))
STATIC = HERE / 'static'
VENDOR = HERE / 'vendor'
def _find_claude_bin():
    cands = [
        HOME / '.local' / 'bin' / 'claude',
        Path('/opt/homebrew/bin/claude'),
        Path('/usr/local/bin/claude'),
        HOME / '.npm-global' / 'bin' / 'claude',
        HOME / '.local' / 'share' / 'claude' / 'bin' / 'claude',
    ]
    try:
        nvm = HOME / '.nvm' / 'versions' / 'node'
        if nvm.is_dir():
            for d in sorted(nvm.iterdir(), reverse=True):
                cands.append(d / 'bin' / 'claude')
    except Exception:
        pass
    for c in cands:
        try:
            if c.is_file():
                return str(c)
        except Exception:
            continue
    w = shutil.which('claude')
    if w:
        return w
    return 'claude'


CLAUDE_BIN = _find_claude_bin()
HOME_PROJECT_KEY = '-' + re.sub(r'[^A-Za-z0-9]+', '-', str(HOME).strip('/')).strip('-')
MEMORY_DIR = PROJECTS / HOME_PROJECT_KEY / 'memory'
try:
    SWITCHKIT_PORT = int(os.environ.get('CLAUDE_HELM_PROXY_PORT') or 8787)
except ValueError:
    SWITCHKIT_PORT = 8787
SERVER_PORT = 8765
DIRECT_CFG = HOME / '.config' / 'claude-local-view' / 'direct.json'
PREFS_CFG = HOME / '.config' / 'claude-local-view' / 'prefs.json'
CCSWITCH_DB = HOME / '.cc-switch' / 'cc-switch.db'
LIVE_SETTINGS = HOME / '.claude' / 'ccswitch-live' / 'settings.json'
MCP_DESC_CACHE = HOME / '.config' / 'claude-local-view' / 'mcp_desc.json'
WINDOW_TITLES_CFG = HOME / '.config' / 'claude-local-view' / 'window_titles.json'
PENDING_CFG = HOME / '.config' / 'claude-local-view' / 'pending_queue.json'
TASK_TITLES_CFG = HOME / '.config' / 'claude-local-view' / 'task_titles.json'
TITLE_LOCK = threading.Lock()
MCP_CATALOG_CACHE = HOME / '.config' / 'claude-local-view' / 'mcp_catalog_cache.json'
MCP_BUILTIN_DESC = {
    'tavily': '联网搜索与网页内容抓取（Tavily API），给模型查资料用。',
    'mac-gui': '操作 macOS 桌面应用与界面（激活窗口、点击、输入等）。',
    'arxiv': '检索、下载并读取 arXiv 论文。',
    'peekaboo': '截屏与 macOS 界面视觉操作（GUI 自动化）。',
    'playwright': '浏览器自动化（打开网页、点击、填表、截图与页面分析）。',
}
SKILLS_DIR = HOME / '.claude' / 'skills'
CUSTOM_TASKS = HOME / '.config' / 'claude-local-view' / 'custom_tasks.json'

MANAGED = {}            # sid -> {proc, pid, cwd, model, name, started, stdout_tail, stderr_tail}
MANAGED_LOCK = threading.Lock()
SWITCHKIT = None
PROXY_STATE = {'ok': False, 'error': '未启动', 'port': SWITCHKIT_PORT, 'provenance': ''}

META_CACHE = {}
DETAIL_CACHE = {}
ACTIVITY_CACHE = {}
_TURN_ORIGIN_CACHE = {}     # 转录路径 -> {'kind': 'sched'|'human', 'text', 'ts', 'size'}；长回合唤醒/真人消息滑出尾部窗口时沿用
_SCHED_TURN_LOCK = threading.Lock()
LOCK = threading.Lock()
INTERACTIVE_TOOLS = {'AskUserQuestion', 'ExitPlanMode'}   # 卡住等用户操作的交互工具
STATE_LABELS = {'running': '运行中', 'waiting': '静默等待', 'needs_user': '需要你操作',
                'scheduled': '定时任务', 'done': '已完成', 'unknown': '未知'}
STATE_PRIORITY = {'needs_user': 0, 'scheduled': 1, 'running': 2, 'waiting': 3, 'done': 4, 'unknown': 5}
MAX_TEXT = 30000
MAX_THINK = 24000
MAX_RESULT = 30000
MAX_INPUT = 20000

BAD_TYPES = {'api-request-blob', 'api-request', 'api-request-shape', 'api-request-route',
             'mode', 'file-history-snapshot', 'file-history-delta', 'queue-operation',
             'atis-latch', 'tools-used', 'last-prompt', 'attachment'}


def _clip(s, n):
    if s is None:
        return ''
    s = str(s)
    return s if len(s) <= n else s[:n] + f'\n…（截断，共 {len(s)} 字符）'


def _read_jsonl_lines(path):
    with open(path, 'r', encoding='utf-8', errors='ignore') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except Exception:
                continue


def _scan_meta(path, st):
    key = (path, st.st_mtime_ns, st.st_size)
    with LOCK:
        if path in META_CACHE and META_CACHE[path][0] == key:
            return META_CACHE[path][1]
    cwd = title = first_user = None
    sidechain = False
    last_ts = None
    try:
        with open(path, 'rb') as f:
            head = f.read(65536).decode('utf-8', 'ignore')
            if st.st_size > 65536:
                f.seek(max(0, st.st_size - 32768))
                tail = f.read().decode('utf-8', 'ignore')
            else:
                tail = ''
    except Exception:
        head = tail = ''
    for chunk, is_tail in ((head, False), (tail, True)):
        for raw in chunk.splitlines():
            try:
                o = json.loads(raw)
            except Exception:
                continue
            if not cwd and o.get('cwd'):
                cwd = o['cwd']
            if o.get('type') == 'ai-title' and o.get('aiTitle'):
                title = o['aiTitle']
            if o.get('isSidechain'):
                sidechain = True
            if o.get('timestamp'):
                last_ts = o['timestamp']
            if (not is_tail) and (not first_user) and o.get('type') == 'user' and not o.get('isMeta'):
                c = (o.get('message') or {}).get('content')
                cand = None
                if isinstance(c, str):
                    cand = c.strip()
                elif isinstance(c, list):
                    for b in c:
                        if isinstance(b, dict) and b.get('type') == 'text':
                            cand = (b.get('text') or '').strip()
                            break
                if cand and not cand.startswith('<'):
                    first_user = cand.replace('\n', ' ')[:100]
    meta = {
        'cwd': cwd,
        'title': title or first_user or path.stem[:8],
        'ts': last_ts,
        'sidechain': sidechain,
    }
    with LOCK:
        META_CACHE[path] = (key, meta)
    return meta


def list_sessions():
    rows = []
    if not PROJECTS.is_dir():
        return rows
    for proj in PROJECTS.iterdir():
        if not proj.is_dir():
            continue
        for f in proj.glob('*.jsonl'):
            try:
                st = f.stat()
            except OSError:
                continue
            if st.st_size <= 0:
                continue
            m = _scan_meta(f, st)
            rows.append({
                'id': f.stem,
                'file': f.name,
                'project_key': proj.name,
                'project_path': m.get('cwd') or proj.name,
                'title': m.get('title') or f.stem[:8],
                'mtime': st.st_mtime,
                'size': st.st_size,
                'sidechain': bool(m.get('sidechain')),
                'ts': m.get('ts'),
            })
    rows.sort(key=lambda r: r['mtime'], reverse=True)
    return rows


def _parse_events(path):
    st = path.stat()
    key = (st.st_mtime_ns, st.st_size)
    with LOCK:
        if path in DETAIL_CACHE and DETAIL_CACHE[path][0] == key:
            return DETAIL_CACHE[path][1]
    events = []
    tool_by_id = {}
    artifacts = []
    seen_art = set()
    title = None
    cwd = None
    version = None
    git_branch = None
    counts = {'user_text': 0, 'assistant_text': 0, 'thinking': 0, 'tools': 0, 'tool_error': 0, 'api_error': 0}
    ts_first = None
    ts_last = None
    last_model = None
    last_requested_model = None
    last_used = None
    for o in _read_jsonl_lines(path):
        typ = o.get('type')
        if o.get('cwd') and not cwd:
            cwd = o['cwd']
        if o.get('version') and not version:
            version = o['version']
        if o.get('gitBranch') and not git_branch:
            git_branch = o['gitBranch']
        if typ == 'ai-title' and o.get('aiTitle'):
            title = o['aiTitle']
        if o.get('timestamp'):
            ts_last = o['timestamp']
            if ts_first is None:
                ts_first = o['timestamp']
        if typ == 'attachment':
            # 回合进行中插入的用户消息：CLI 以 attachment(queued_command) 形式记在吸收位置（不是 user 行）
            att = o.get('attachment')
            if isinstance(att, dict) and att.get('type') == 'queued_command':
                pr = att.get('prompt')
                parts = []
                if isinstance(pr, list):
                    for b in pr:
                        if isinstance(b, dict) and b.get('type') == 'text' and isinstance(b.get('text'), str) and b.get('text').strip():
                            parts.append(b['text'])
                elif isinstance(pr, str):
                    parts.append(pr)
                qtxt = '\n'.join(parts).strip()
                if qtxt:
                    events.append({'role': 'user', 'kind': 'text', 'text': _clip(qtxt, MAX_TEXT),
                                   'ts': o.get('timestamp'), 'uuid': str(att.get('source_uuid') or ''),
                                   'via': 'queued'})
                    counts['user_text'] += 1
            continue
        if typ not in ('assistant', 'user'):
            continue
        msg = o.get('message')
        if not isinstance(msg, dict):
            continue
        content = msg.get('content')
        if typ == 'assistant':
            blocks = content if isinstance(content, list) else ([{'type': 'text', 'text': content}] if isinstance(content, str) else [])
            if o.get('isApiErrorMessage'):
                texts = []
                for b in blocks:
                    if isinstance(b, dict) and b.get('type') == 'text':
                        t = b.get('text') or ''
                        if t.strip():
                            texts.append(t)
                raw_err = '\n'.join(texts).strip() or 'API 请求失败'
                err_field = o.get('error')
                if isinstance(err_field, dict):
                    err_code = str(err_field.get('type') or err_field.get('message') or err_field.get('code') or '')[:80]
                else:
                    err_code = str(err_field or '')[:80]
                events.append({'role': 'assistant', 'kind': 'api_error', 'text': _clip(raw_err, MAX_TEXT),
                               'error': err_code, 'is_error': True, 'ts': o.get('timestamp')})
                counts['api_error'] += 1
                continue
            if msg.get('model'):
                last_model = msg.get('model')
            if o.get('requestedModel'):
                last_requested_model = o.get('requestedModel')
            u = msg.get('usage')
            if isinstance(u, dict):
                used = (u.get('input_tokens') or 0) + (u.get('cache_read_input_tokens') or 0) + (u.get('cache_creation_input_tokens') or 0)
                if used:
                    last_used = used
            for b in blocks:
                if not isinstance(b, dict):
                    continue
                bt = b.get('type')
                if bt == 'text':
                    txt = b.get('text') or ''
                    if txt.strip():
                        events.append({'role': 'assistant', 'kind': 'text', 'text': _clip(txt, MAX_TEXT), 'ts': o.get('timestamp')})
                        counts['assistant_text'] += 1
                elif bt == 'thinking':
                    txt = b.get('thinking') or b.get('text') or ''
                    if txt.strip():
                        events.append({'role': 'assistant', 'kind': 'thinking', 'text': _clip(txt, MAX_THINK),
                                       'chars': len(txt), 'ts': o.get('timestamp')})
                        counts['thinking'] += 1
                elif bt == 'tool_use':
                    inp = b.get('input') if isinstance(b.get('input'), dict) else {}
                    ev = {
                        'role': 'assistant', 'kind': 'tool', 'id': b.get('id'), 'name': b.get('name') or '?',
                        'input': inp, 'input_json': _clip(json.dumps(inp, ensure_ascii=False, indent=2), MAX_INPUT),
                        'result': None, 'is_error': False, 'ts': o.get('timestamp'),
                    }
                    tool_by_id[ev['id']] = ev
                    events.append(ev)
                    counts['tools'] += 1
                    if ev['name'] in ('Write', 'Edit', 'MultiEdit', 'NotebookEdit'):
                        fp = inp.get('file_path') or inp.get('notebook_path')
                        if fp and fp not in seen_art:
                            seen_art.add(fp)
                            artifacts.append({'path': fp, 'tools': [ev['name']]})
                        elif fp:
                            for a in artifacts:
                                if a['path'] == fp and ev['name'] not in a['tools']:
                                    a['tools'].append(ev['name'])
        else:  # user
            is_meta = bool(o.get('isMeta'))
            blocks = content if isinstance(content, list) else ([{'type': 'text', 'text': content}] if isinstance(content, str) else [])
            normal_blocks = []
            for b in blocks:
                if not isinstance(b, dict):
                    continue
                if b.get('type') == 'text':
                    txt = b.get('text') or ''
                    m_peer = re.search(r'<cross-session-message[^>]*>\s?(.*?)\s?</cross-session-message>', txt, re.S)
                    if m_peer:
                        body = (m_peer.group(1) or '').strip()
                        if body:
                            events.append({'role': 'user', 'kind': 'text', 'text': _clip(body, MAX_TEXT),
                                           'ts': o.get('timestamp'), 'via': 'view', 'uuid': o.get('uuid') or ''})
                            counts['user_text'] += 1
                        continue
                if not is_meta:
                    normal_blocks.append(b)
            if is_meta:
                continue
            for b in normal_blocks:
                bt = b.get('type')
                if bt == 'tool_result':
                    tid = b.get('tool_use_id')
                    rc = b.get('content')
                    if isinstance(rc, list):
                        rc = '\n'.join(x.get('text', '') if isinstance(x, dict) else str(x) for x in rc)
                    ev = tool_by_id.get(tid)
                    if ev is not None:
                        ev['result'] = _clip(rc if rc is not None else '', MAX_RESULT)
                        ev['is_error'] = bool(b.get('is_error'))
                        if ev['is_error']:
                            counts['tool_error'] += 1
                    else:
                        events.append({'role': 'user', 'kind': 'tool_result_orphan',
                                       'text': _clip(rc if rc is not None else '', MAX_RESULT),
                                       'is_error': bool(b.get('is_error'))})
                elif bt == 'text':
                    txt = (b.get('text') or '').strip()
                    if txt:
                        events.append({'role': 'user', 'kind': 'text', 'text': _clip(txt, MAX_TEXT),
                                       'ts': o.get('timestamp'), 'uuid': o.get('uuid') or ''})
                        counts['user_text'] += 1
    meta = _scan_meta(path, st)
    res = {
        'session': {
            'id': path.stem, 'file': path.name, 'title': title or meta.get('title') or path.stem[:8],
            'cwd': cwd or meta.get('cwd'), 'project_path': cwd or meta.get('cwd') or path.parent.name,
            'mtime': st.st_mtime, 'size': st.st_size, 'version': version, 'gitBranch': git_branch,
            'ts_first': ts_first, 'ts_last': ts_last,
            'model': last_model or last_requested_model, 'requested_model': last_requested_model,
            'context_used': last_used,
            'context_limit': _context_limit(last_model or last_requested_model),
            'context_pct': (round(min(100.0, last_used * 100.0 / _context_limit(last_model or last_requested_model)), 1)
                            if last_used and _context_limit(last_model or last_requested_model) else None),
        },
        'counts': counts,
        'artifacts': artifacts,
        'events': events,
    }
    with LOCK:
        DETAIL_CACHE[path] = (key, res)
        if len(DETAIL_CACHE) > 6:
            # 简单 LRU：丢最早插入的
            old = next(iter(DETAIL_CACHE))
            if old != path:
                DETAIL_CACHE.pop(old, None)
    return res



def _pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:
        return False


def _iso_age(s):
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s).replace('Z', '+00:00'))
        return (datetime.now(timezone.utc) - dt).total_seconds()
    except Exception:
        return None


def _find_session_file(sid):
    if not sid:
        return None
    for f in PROJECTS.glob('*/' + sid + '.jsonl'):
        if f.is_file():
            return f
    return None


def _event_user_text(content):
    """从 user 消息 content（字符串或块列表）取纯文本；tool_result 不算。"""
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ''
    texts = []
    for b in content:
        if isinstance(b, dict) and b.get('type') == 'text':
            t = b.get('text')
            if isinstance(t, str) and t.strip():
                texts.append(t)
    return ' '.join(texts).strip()


def _find_last_turn_origin(path, size, max_bytes=8 * 1024 * 1024):
    """尾部窗口看不到本回合起点时，向上回溯找最近一条真人消息 / 定时任务唤醒（有上限）。"""
    try:
        read_from = max(0, size - max_bytes)
        with open(path, 'rb') as f:
            f.seek(read_from)
            data = f.read()
        lines = data.decode('utf-8', 'ignore').splitlines()
        if read_from > 0 and lines:
            lines = lines[1:]
        for raw in reversed(lines):
            try:
                o = json.loads(raw)
            except Exception:
                continue
            if o.get('type') != 'user':
                continue
            content = (o.get('message') or {}).get('content')
            if o.get('isMeta'):
                if o.get('wakeupSource') == 'schedule_wakeup':
                    txt = _event_user_text(content)
                    if txt:
                        return {'kind': 'sched', 'text': txt[:2000], 'ts': o.get('timestamp')}
                continue
            txt = _event_user_text(content)
            if txt:
                return {'kind': 'human', 'text': txt[:2000], 'ts': o.get('timestamp')}
    except Exception:
        pass
    return None


def _tail_chunk(path, max_bytes=262144):
    """读取文件尾部并按行拆开；若截断则丢掉第一行（可能不完整）。"""
    st = path.stat()
    with open(path, 'rb') as f:
        if st.st_size > max_bytes:
            f.seek(st.st_size - max_bytes)
            data = f.read()
        else:
            data = f.read()
    lines = data.decode('utf-8', 'ignore').splitlines()
    if st.st_size > max_bytes and lines:
        lines = lines[1:]
    return lines


def _transcript_activity(path):
    """从会话 JSONL 尾部推断：最后一条活动时间 / 未返回结果的工具调用 / 是否在等用户操作。
    只认「最后一条含 tool_use 的 assistant 消息」里尚未拿到结果、且其后没有新用户文本的调用，
    防旧轮次取消/中断留下的未配对 tool_use 造成误报。"""
    try:
        st = path.stat()
    except OSError:
        return None
    key = (st.st_mtime_ns, st.st_size)
    with LOCK:
        if path in ACTIVITY_CACHE and ACTIVITY_CACHE[path][0] == key:
            return ACTIVITY_CACHE[path][1]
    results = set()
    last_tool_uses = []          # 最后一条含 tool_use 的 assistant 消息
    user_text_after = False      # 该消息之后是否出现新的用户文本（文本/命令/图片等非 tool_result）
    last_ts = None
    last_model = None
    requested_model = None
    last_used = None
    turn_ended = None            # 尾段最后一条事件是否为回合结束标记
    last_user_text = ''
    last_user_ts = None
    sched_text = ''              # 最近一次定时任务唤醒（meta schedule_wakeup）的 prompt
    sched_ts = None
    api_error_ts = None
    api_error_text = ''
    for raw in _tail_chunk(path):
        try:
            o = json.loads(raw)
        except Exception:
            continue
        if o.get('timestamp'):
            last_ts = o.get('timestamp')
        typ = o.get('type')
        if typ == 'system':
            if o.get('subtype') in ('stop_hook_summary', 'turn_duration'):
                turn_ended = True
            continue
        if typ not in ('assistant', 'user'):
            continue
        turn_ended = False
        msg = o.get('message') or {}
        content = msg.get('content')
        if isinstance(content, str):
            content = [{'type': 'text', 'text': content}]
        if not isinstance(content, list):
            continue
        if typ == 'assistant':
            if o.get('isApiErrorMessage'):
                api_error_ts = o.get('timestamp') or '1'
                _txts = [str(b.get('text') or '') for b in content
                         if isinstance(b, dict) and b.get('type') == 'text' and str(b.get('text') or '').strip()]
                api_error_text = '\n'.join(_txts).strip()[:500] or 'API 请求失败'
                continue
            api_error_ts = None
            api_error_text = ''
            if msg.get('model'):
                last_model = msg.get('model')
            if o.get('requestedModel'):
                requested_model = o.get('requestedModel')
            u = msg.get('usage')
            if isinstance(u, dict):
                used = (u.get('input_tokens') or 0) + (u.get('cache_read_input_tokens') or 0) + (u.get('cache_creation_input_tokens') or 0)
                if used:
                    last_used = used
            tus = [(b.get('id'), b.get('name') or '?') for b in content
                   if isinstance(b, dict) and b.get('type') == 'tool_use']
            if tus:
                last_tool_uses = tus
                user_text_after = False
        else:
            if o.get('isMeta'):
                # Claude Code 定时任务唤醒是 isMeta + wakeupSource=schedule_wakeup；普通 meta 仍忽略
                if o.get('wakeupSource') == 'schedule_wakeup':
                    wtxts = [str(b.get('text') or '') for b in content
                             if isinstance(b, dict) and b.get('type') == 'text' and str(b.get('text') or '').strip()]
                    if wtxts:
                        sched_text = ' '.join(wtxts)[:2000]
                        sched_ts = o.get('timestamp')
                continue
            api_error_ts = None
            api_error_text = ''
            texts = []
            for b in content:
                if not isinstance(b, dict):
                    continue
                if b.get('type') == 'tool_result':
                    results.add(b.get('tool_use_id'))
                elif b.get('type') in ('text', 'image', 'document'):
                    txt = b.get('text')
                    if b.get('type') == 'text' and isinstance(txt, str) and txt.strip():
                        texts.append(txt)
                    if b.get('type') != 'text' or (isinstance(txt, str) and txt.strip()):
                        user_text_after = True
            if texts:
                last_user_text = ' '.join(texts)[:2000]
                last_user_ts = o.get('timestamp')
                sched_text = ''      # 真人发了新消息 → 本轮不再算定时任务
                sched_ts = None
    tail_origin = 'sched' if sched_text else ('human' if last_user_text else '')
    ckey = str(path)
    with _SCHED_TURN_LOCK:
        cached = _TURN_ORIGIN_CACHE.get(ckey)
        if isinstance(cached, dict) and isinstance(cached.get('size'), int) and st.st_size < cached['size']:
            _TURN_ORIGIN_CACHE.pop(ckey, None)   # 文件被截断/替换 → 旧缓存作废
            cached = None
        if tail_origin:
            _TURN_ORIGIN_CACHE[ckey] = {
                'kind': tail_origin,
                'text': sched_text if tail_origin == 'sched' else last_user_text,
                'ts': sched_ts if tail_origin == 'sched' else last_user_ts,
                'size': st.st_size,
            }
            if len(_TURN_ORIGIN_CACHE) > 200:
                for k in list(_TURN_ORIGIN_CACHE)[:80]:
                    _TURN_ORIGIN_CACHE.pop(k, None)
        elif cached:
            cached['size'] = st.st_size
            if cached.get('kind') == 'sched':
                sched_text = cached.get('text') or ''
                sched_ts = cached.get('ts')
        else:
            origin = _find_last_turn_origin(path, st.st_size)
            if origin:
                _TURN_ORIGIN_CACHE[ckey] = dict(origin, size=st.st_size)
                if origin.get('kind') == 'sched':
                    sched_text = origin.get('text') or ''
                    sched_ts = origin.get('ts')
    pending = []
    if last_tool_uses and not user_text_after:
        pending = [name for tid, name in last_tool_uses if tid not in results]
    info = {
        'last_ts': last_ts,
        'pending': pending,
        'pending_user': [n for n in pending if n in INTERACTIVE_TOOLS],
        'model': last_model, 'requested_model': requested_model,
        'context_used': last_used,
        'turn_ended': turn_ended,
        'api_error': bool(api_error_ts),
        'api_error_ts': api_error_ts,
        'api_error_text': api_error_text,
        'last_user_text': last_user_text,
        'last_user_ts': last_user_ts,
        'sched_text': sched_text,
        'sched_ts': sched_ts,
    }
    with LOCK:
        ACTIVITY_CACHE[path] = (key, info)
        if len(ACTIVITY_CACHE) > 40:
            old = next(iter(ACTIVITY_CACHE))
            if old != path:
                ACTIVITY_CACHE.pop(old, None)
    return info


def _iso_to_epoch(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace('Z', '+00:00')).timestamp()
    except Exception:
        return None


def _epoch_any(v):
    """把 epoch 毫秒/秒或 ISO 时间串统一成秒（窗口固定排序用）。"""
    if v in (None, '') or isinstance(v, bool):
        return None
    try:
        if isinstance(v, (int, float)):
            x = float(v)
        else:
            s = str(v).strip()
            try:
                x = float(s)
            except Exception:
                return _iso_to_epoch(s)
        if x != x or x in (float('inf'), float('-inf')):
            return None
        return x / 1000.0 if x > 1e11 else x
    except Exception:
        return None


def _window_order_key(w):
    """左侧窗口固定顺序：交互窗口在前、后台任务在后；各自按「打开时间」升序（先开后开固定不变）。
    只依赖打开时间与稳定标识（pid/key），绝不依赖运行状态/活动时间/转录 mtime。"""
    kind = 0 if w.get('kind') != 'background' else 1
    ts = w.get('opened_ts')
    pid = w.get('pid')
    try:
        pidn = int(pid)
    except Exception:
        pidn = 0
    return (kind, 0 if ts is not None else 1, float(ts) if ts is not None else 0.0,
            pidn, str(w.get('key') or w.get('id') or ''))


# ---- 定时任务执行中的展示状态（不改变队列判定；只给窗口状态一个准确标签）----
SCHED_DISPATCH = {}        # (sid, pid_s) -> {'label': str, 'ts': float}
SCHED_DISPATCH_LOCK = threading.Lock()
SCHED_LABEL_MAX_AGE = 6 * 3600
_SCHED_TASKS_CACHE = {'key': None, 'tasks': []}


def _task_short_label(text):
    s = re.sub(r'\s+', ' ', str(text or '')).strip()
    if not s:
        return ''
    m = re.match(r'^【([^】]{1,40})】(.*)$', s)
    if m:
        head = m.group(1).strip()
        rest = m.group(2).strip()
        # 自定义任务首行是「【定时任务】标题」这类通用头 → 取后面；定时任务自带标题（如【夜班定时任务…】）→ 用括号内标题
        s = rest if (not head or head in ('定时任务', '任务描述', '可用资源', '可用资源 / 环境')) else head
    if not s:
        return ''
    return s[:24] + ('…' if len(s) > 24 else '')


def _native_scheduled_tasks():
    p = HOME / '.claude' / 'scheduled_tasks.json'
    try:
        st = p.stat()
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        return []
    if _SCHED_TASKS_CACHE.get('key') == key:
        return _SCHED_TASKS_CACHE.get('tasks') or []
    try:
        d = json.loads(p.read_text(encoding='utf-8'))
        tasks = [t for t in ((d.get('tasks') if isinstance(d, dict) else []) or []) if isinstance(t, dict)]
    except Exception:
        tasks = []
    _SCHED_TASKS_CACHE['key'] = key
    _SCHED_TASKS_CACHE['tasks'] = tasks
    return tasks


def _mark_scheduled_dispatch(sid, pid, label, ts=None):
    """记下「这个窗口刚收到一条定时任务」——list_windows 用它把状态显示为「执行定时任务」。"""
    sid = str(sid or '')
    label = str(label or '').strip()[:60]
    if not sid or not label:
        return
    now = ts or time.time()
    key = (sid, str(pid if pid not in (None, '') else ''))
    with SCHED_DISPATCH_LOCK:
        SCHED_DISPATCH[key] = {'label': label, 'ts': now}
        if len(SCHED_DISPATCH) > 80:
            for k in list(SCHED_DISPATCH):
                if now - float(SCHED_DISPATCH[k].get('ts') or 0) > SCHED_LABEL_MAX_AGE:
                    SCHED_DISPATCH.pop(k, None)


def _scheduled_active_label(sid, pid, act, st):
    """窗口正在执行定时任务时的任务短标签；没有可靠证据返回 ''。
    证据：窗口状态 running，或转录尾部显示当前回合尚未结束（状态文件可能滞后）。
    自定义任务按投递记录匹配；原生 Claude 定时任务按最近用户消息与任务 prompt 匹配。"""
    sid = str(sid or '')
    pid_s = str(pid if pid not in (None, '') else '')
    now = time.time()
    turn_open = bool(act) and act.get('turn_ended') is False
    last_age = _iso_age((act or {}).get('last_ts')) if act else None
    recent_open = turn_open and (last_age is None or last_age < 600)
    active = (st == 'running') or recent_open
    label = ''
    with SCHED_DISPATCH_LOCK:
        hint = SCHED_DISPATCH.get((sid, pid_s)) or SCHED_DISPATCH.get((sid, ''))
        if hint:
            age = now - float(hint.get('ts') or 0)
            if age > SCHED_LABEL_MAX_AGE:
                SCHED_DISPATCH.pop((sid, pid_s), None)
                SCHED_DISPATCH.pop((sid, ''), None)
            elif active:
                label = hint.get('label') or ''
            elif (st in ('waiting', 'done') and (not act or act.get('turn_ended') is True) and age > 45) \
                    or (not act and age > 300):
                # 已经看到窗口空闲且回合确实结束：清掉提示，避免之后误标
                SCHED_DISPATCH.pop((sid, pid_s), None)
                SCHED_DISPATCH.pop((sid, ''), None)
    if label:
        return label
    if not active or not act:
        return ''
    sched = re.sub(r'\s+', ' ', str(act.get('sched_text') or '')).strip()
    lut = re.sub(r'\s+', ' ', str(act.get('last_user_text') or '')).strip()
    if not sched and not lut:
        return ''
    sched_ts = _epoch_any(act.get('sched_ts'))
    lut_ts = _epoch_any(act.get('last_user_ts'))
    try:
        for t in _native_scheduled_tasks():
            t_sid = str(t.get('createdBySessionId') or '')
            t_pid = str(t.get('createdByPid') or '')
            if not ((t_sid and t_sid == sid) or (t_pid and t_pid == pid_s)):
                continue
            fired = _epoch_any(t.get('lastFiredAt'))
            if fired is not None and now - fired > SCHED_LABEL_MAX_AGE:
                continue
            prompt = re.sub(r'\s+', ' ', str(t.get('prompt') or '')).strip()
            if not prompt:
                continue
            matched = False
            if sched and sched.startswith(prompt[:40]):
                if sched_ts is None or fired is None or sched_ts >= fired - 180:
                    matched = True
            if not matched and lut and lut.startswith(prompt[:40]):
                if lut_ts is None or fired is None or lut_ts >= fired - 180:
                    matched = True
            if matched:
                return _task_short_label(prompt or t.get('id') or '定时任务')
    except Exception as e:
        _log_err('scheduled label', e)
    if sched:
        # 唤醒消息本身就是最可靠证据（含 session-only / 一次性原生任务，未必在 scheduled_tasks.json 里）
        return _task_short_label(sched) or '定时任务'
    return ''



def _subagent_tail(jf):
    """子代理转录尾部的最后动作（一句话），用于窗口下方子代理块展示。"""
    out = {'last_ts': None, 'last': ''}
    try:
        if not jf.is_file() or jf.stat().st_size <= 0:
            return out
        lines = _tail_chunk(jf, 131072)
    except OSError:
        return out
    for raw in lines:
        try:
            o = json.loads(raw)
        except Exception:
            continue
        if o.get('timestamp'):
            out['last_ts'] = o.get('timestamp')
        if o.get('type') != 'assistant':
            continue
        content = (o.get('message') or {}).get('content')
        if not isinstance(content, list):
            continue
        for b in content:
            if not isinstance(b, dict):
                continue
            if b.get('type') == 'tool_use':
                nm = b.get('name') or '?'
                inp = b.get('input') if isinstance(b.get('input'), dict) else {}
                hint = ''
                if nm == 'Bash':
                    hint = str(inp.get('command') or '').split('\n')[0][:70]
                elif nm in ('Read', 'Write', 'Edit', 'MultiEdit'):
                    hint = str(inp.get('file_path') or '')
                elif nm in ('Task', 'Agent'):
                    hint = str(inp.get('description') or inp.get('subagent_type') or '')
                elif nm in ('WebFetch', 'WebSearch'):
                    hint = str(inp.get('url') or inp.get('query') or '')
                elif nm.startswith('mcp__'):
                    hint = nm.replace('mcp__', '')[:50]
                out['last'] = ('调用 ' + nm + (' · ' + hint if hint else ''))[:140]
            elif b.get('type') == 'text':
                t = (b.get('text') or '').strip()
                if t:
                    out['last'] = t.replace('\n', ' ')[:140]
    return out


def _list_subagents(session_id, project_key=None):
    """枚举某会话下的子代理（~/.claude/projects/<proj>/<sid>/subagents/agent-*.jsonl + meta）。
    可信度分层：finished=false→active(确认)；无 finished 且 120s 内有更新→probing(推测)；
    无 finished 且 15 分钟内→uncertain；finished=true 且 60 秒内→done（完成时间取 meta mtime，超过 1 分钟不再显示「刚完成」）。"""
    empty = {'active': [], 'recent': []}
    if not session_id:
        return empty
    base = None
    if project_key:
        cand = PROJECTS / project_key / session_id / 'subagents'
        if cand.is_dir():
            base = cand
    if base is None:
        for cand in PROJECTS.glob('*/' + session_id + '/subagents'):
            if cand.is_dir():
                base = cand
                break
    if base is None:
        return empty
    now = time.time()
    active, recent = [], []
    try:
        metas = sorted(base.glob('*.meta.json'))
    except OSError:
        return empty
    for mf in metas:
        stem = mf.name[:-len('.meta.json')]
        try:
            meta = json.loads(mf.read_text(encoding='utf-8'))
        except Exception:
            meta = {}
        jf = base / (stem + '.jsonl')
        try:
            meta_st = mf.stat()
            jst = jf.stat() if jf.is_file() else meta_st
        except OSError:
            continue
        meta_mtime = meta_st.st_mtime
        activity_mtime = max(jst.st_mtime, meta_mtime)
        age = max(0.0, now - activity_mtime)
        finished = meta.get('finished')
        if finished is False:
            st, cert = 'active', 'confirmed'
        elif finished is True:
            st, cert = ('done', 'confirmed') if now - meta_mtime <= 60 else (None, None)
        elif age <= 120:
            st, cert = 'probing', 'inferred'
        elif age <= 900:
            st, cert = 'uncertain', 'inferred'
        else:
            st, cert = None, None
        if st is None:
            continue
        tail = _subagent_tail(jf) if jf.is_file() else {'last_ts': None, 'last': ''}
        item = {
            'id': stem,
            'description': meta.get('description') or meta.get('agentType') or stem,
            'agentType': meta.get('agentType') or '',
            'model': meta.get('model') or '',
            'spawnDepth': meta.get('spawnDepth') or 1,
            'toolUseId': meta.get('toolUseId') or '',
            'status': st, 'certainty': cert, 'active': st in ('active', 'probing'),
            'mtime': activity_mtime, 'jsonl_mtime': jst.st_mtime, 'meta_mtime': meta_mtime,
            'age_s': round(age, 1), 'size': jst.st_size,
            'lastTs': tail.get('last_ts'), 'last': tail.get('last') or '',
        }
        if st in ('active', 'probing'):
            active.append(item)
        else:
            recent.append(item)
    active.sort(key=lambda x: x['mtime'], reverse=True)
    recent.sort(key=lambda x: x['mtime'], reverse=True)
    return {'active': active, 'recent': recent[:6]}


WAITING_FOR_LABELS = {
    'input needed': '等待你输入 / 回答问题',
    'dialog open': '有对话框等你处理',
    'worker request': '等待处理 worker 请求',
    'sandbox request': '等待沙箱权限请求',
}


def _classify_interactive(raw_status, act, waiting_for=None):
    """判定顺序：明确等待证据(waiting / waitingFor) → 当前状态(busy/shell/idle)
    → 经核对的转录兜底(未返回 AskUserQuestion/ExitPlanMode) → unknown（保留原值）。"""
    pending_user = (act or {}).get('pending_user') or []
    pending = (act or {}).get('pending') or []
    rs = (raw_status or '').lower()
    last_age = _iso_age((act or {}).get('last_ts')) if act else None
    api_err = bool((act or {}).get('api_error'))
    if api_err and not waiting_for and not pending_user and (last_age is None or last_age >= 1.5):
        return 'waiting', 'API 请求失败（可能断网或上游服务异常），请检查网络后重试'
    if rs == 'waiting':
        wf = waiting_for or 'input needed'
        return 'needs_user', WAITING_FOR_LABELS.get(wf, '等待你操作：' + wf)
    if waiting_for and rs != 'busy':
        return 'needs_user', WAITING_FOR_LABELS.get(waiting_for, '等待你操作：' + waiting_for)
    if rs == 'busy':
        if act and act.get('turn_ended') is True and last_age is not None and last_age >= 2:
            return 'waiting', '会话状态 busy 滞后，转录回合已结束'
        why = '会话 busy'
        if waiting_for:
            why += f'（waitingFor 残留：{waiting_for}）'
        if pending:
            why += ' · 正在执行 ' + ', '.join(pending[:2])
        return 'running', why
    if rs == 'idle' and api_err:
        return 'waiting', 'API 请求失败（可能断网或上游服务异常），请检查网络后重试'
    if rs == 'shell':
        return 'running', '会话处于 shell 状态（后台命令是否仍在执行未确认）'
    if rs == 'idle':
        if pending_user:
            return 'needs_user', '等待你回应：' + ' / '.join(pending_user[:2]) + '（转录兜底）'
        return 'waiting', '会话 idle · 静默等待下一条输入'
    return 'unknown', '未识别状态：' + (raw_status or '空') + (f' · waitingFor={waiting_for}' if waiting_for else '')


def _classify_job(d):
    raw = (d.get('state') or '').lower()
    inflight = d.get('inFlight') or {}
    tasks = (inflight.get('tasks') or 0) + (inflight.get('queued') or 0)
    if raw == 'done':
        return 'done', '后台任务已完成'
    if raw in ('error', 'failed'):
        return 'unknown', '后台任务 ' + raw
    if tasks > 0 or raw in ('running', 'active', 'queued', 'pending', 'in_progress'):
        return 'running', f'后台任务 {raw or "running"}' + (f' · {tasks} 个进行中' if tasks else '')
    return 'waiting', '后台任务 ' + (raw or '?')


def _load_window_titles():
    try:
        if WINDOW_TITLES_CFG.is_file():
            d = json.loads(WINDOW_TITLES_CFG.read_text(encoding='utf-8'))
            if isinstance(d, dict):
                return {str(k): str(v) for k, v in d.items() if isinstance(k, str) and isinstance(v, str) and v.strip()}
    except Exception:
        pass
    return {}


def _save_window_titles(titles):
    try:
        WINDOW_TITLES_CFG.parent.mkdir(parents=True, exist_ok=True)
        tmp = str(WINDOW_TITLES_CFG) + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(titles, f, ensure_ascii=False, indent=2)
        os.replace(tmp, str(WINDOW_TITLES_CFG))
    except Exception as e:
        _log_err('save_window_titles', e)


def _set_window_title(d):
    sid = str(d.get('sessionId') or '').strip()
    if not sid:
        return {'ok': False, 'error': '缺少窗口 sessionId'}
    title = d.get('title')
    if not isinstance(title, str):
        return {'ok': False, 'error': '标题类型不合法'}
    title = re.sub(r'\s+', ' ', title).strip()[:80]
    with TITLE_LOCK:
        titles = _load_window_titles()
        if title:
            titles[sid] = title
        else:
            titles.pop(sid, None)
        _save_window_titles(titles)
    return {'ok': True, 'sessionId': sid, 'title': title}


def list_windows():
    """当前打开的窗口：交互会话(~/.claude/sessions) + 活跃/近期后台任务(jobs)。只读。
    每个窗口附带 state/state_label/state_reason 与 active 子代理列表。"""
    now = time.time()
    wins = []
    hooks_check = _hooks_injection_status()
    with MANAGED_LOCK:
        managed_pids = {v.get('pid'): v for v in MANAGED.values() if v.get('proc') is not None and v['proc'].poll() is None}
    if SESS_DIR.is_dir():
        for f in sorted(SESS_DIR.glob('*.json')):
            try:
                d = json.loads(f.read_text(encoding='utf-8'))
            except Exception:
                continue
            if not isinstance(d, dict):
                continue
            pid = d.get('pid')
            if not pid or not _pid_alive(pid):
                continue
            sid = d.get('sessionId') or ''
            sf = _find_session_file(sid)
            try:
                st_file = sf.stat() if sf else None
                meta = _scan_meta(sf, st_file) if (sf and st_file) else {}
                act = _transcript_activity(sf) if sf else None
                mtime = st_file.st_mtime if st_file else None
                size = st_file.st_size if st_file else 0
            except Exception as e:
                meta, act, mtime, size = {}, None, None, 0
                _log_err('list_windows session file', e)
            raw_status = d.get('status') or 'idle'
            waiting_for = d.get('waitingFor') or None
            st, reason = _classify_interactive(raw_status, act, waiting_for)
            sched_lbl = _scheduled_active_label(sid, pid, act, st)
            if sched_lbl:
                st, reason = 'scheduled', '正在执行定时任务：' + sched_lbl
            updated_ms = d.get('updatedAt')
            updated_ts = updated_ms / 1000.0 if isinstance(updated_ms, (int, float)) else None
            opened_ts = _epoch_any(d.get('startedAt'))
            last_ts = _iso_to_epoch((act or {}).get('last_ts'))
            activity_ts = max([x for x in (mtime, updated_ts, last_ts) if x is not None], default=None)
            subs = _list_subagents(sid, sf.parent.name if sf else None)
            minfo = managed_pids.get(pid)
            model = (act or {}).get('model') or (act or {}).get('requested_model') or (minfo.get('model') if minfo else '') or ''
            limit = _context_limit(model)
            used = (act or {}).get('context_used')
            pct = round(min(100.0, used * 100.0 / limit), 1) if (used and limit) else None
            wins.append({
                'kind': 'interactive', 'label': d.get('name') or sid[:8],
                'key': (str(sid) + ':' + str(pid)) if sid else str(pid),
                'sessionId': sid, 'pid': pid,
                'status': raw_status, 'waitingFor': waiting_for,
                'shell_flag': (raw_status or '').lower() == 'shell',
                'state': st, 'state_label': STATE_LABELS.get(st, st),
                'state_reason': reason, 'api_error': bool((act or {}).get('api_error')),
                'cwd': d.get('cwd') or '', 'startedAt': d.get('startedAt'),
                'updatedAt': updated_ms, 'updated_ts': updated_ts, 'opened_ts': opened_ts,
                'title': meta.get('title') or (minfo.get('name') if minfo else '') or d.get('name') or sid[:8],
                'responsibility': meta.get('title') or meta.get('first_user') or (minfo.get('name') if minfo else '') or d.get('name') or '',
                'project_key': sf.parent.name if sf else None,
                'file_id': sf.stem if sf else None,
                'mtime': mtime, 'size': size, 'activity_ts': activity_ts,
                'managed': bool(minfo),
                'term': bool(minfo.get('term')) if minfo else False,
                'via_router': bool(minfo.get('via_router')) if minfo else False,
                'model': model, 'context_used': used, 'context_limit': limit, 'context_pct': pct,
                'hooks': dict(hooks_check),
                'subagents': subs,
            })
    if JOBS_DIR.is_dir():
        for jd in sorted(JOBS_DIR.iterdir()):
            sf = jd / 'state.json'
            if not sf.is_file():
                continue
            try:
                d = json.loads(sf.read_text(encoding='utf-8'))
            except Exception:
                continue
            if not isinstance(d, dict):
                continue
            state = d.get('state') or ''
            age = _iso_age(d.get('updatedAt'))
            if state == 'done' and (age is None or age > 86400):
                continue
            sid = d.get('sessionId') or ''
            pj = _find_session_file(sid)
            try:
                pj_st = pj.stat() if pj else None
                meta = _scan_meta(pj, pj_st) if (pj and pj_st) else {}
                mtime = pj_st.st_mtime if pj_st else None
                pj_size = pj_st.st_size if pj_st else 0
            except Exception as e:
                meta, mtime, pj_size = {}, None, 0
                _log_err('list_windows job file', e)
            intent = (d.get('intent') or '').strip().split('\n')[0][:140]
            st, reason = _classify_job(d)
            updated_ts = _iso_to_epoch(d.get('updatedAt'))
            opened_ts = _epoch_any(d.get('startedAt')) or _epoch_any(d.get('createdAt'))
            if opened_ts is None:
                try:
                    stt = sf.stat()
                    opened_ts = getattr(stt, 'st_birthtime', None) or stt.st_ctime
                except Exception:
                    opened_ts = None
            subs = _list_subagents(sid, pj.parent.name if pj else None)
            wins.append({
                'kind': 'background', 'id': jd.name, 'key': jd.name,
                'label': d.get('name') or jd.name,
                'sessionId': sid, 'status': state or 'unknown',
                'state': st, 'state_label': STATE_LABELS.get(st, st), 'state_reason': reason,
                'cwd': d.get('cwd') or '', 'startedAt': None, 'updatedAt': d.get('updatedAt'),
                'updated_ts': updated_ts, 'opened_ts': opened_ts,
                'title': d.get('name') or d.get('detail') or '',
                'responsibility': d.get('detail') or intent,
                'job_detail': d.get('detail') or '', 'in_flight': d.get('inFlight') or {},
                'job_intent': (d.get('intent') or '')[:400],
                'job_created': d.get('createdAt') or '',
                'job_backend': d.get('backend') or '',
                'job_template': d.get('template') or '',
                'project_key': pj.parent.name if pj else None,
                'file_id': pj.stem if pj else None,
                'mtime': mtime, 'size': pj_size,
                'activity_ts': updated_ts, 'pid': None,
                'hooks': dict(hooks_check),
                'subagents': subs,
            })
    # 后台任务若与某个交互窗口同 sessionId，标出关联（只并列展示，不算成第二个窗口）
    by_sid = {w.get('sessionId'): w.get('label') for w in wins if w.get('kind') == 'interactive' and w.get('sessionId')}
    for w in wins:
        if w.get('kind') == 'background':
            w['linked_label'] = by_sid.get(w.get('sessionId'))
    wins.sort(key=_window_order_key)
    n_inter = sum(1 for w in wins if w.get('kind') == 'interactive')
    n_bg = sum(1 for w in wins if w.get('kind') == 'background')
    try:
        titles = _load_window_titles()
    except Exception:
        titles = {}
    for w in wins:
        sidv = w.get('sessionId')
        if sidv and sidv in titles:
            w['custom_title'] = titles[sidv]
            w['title'] = titles[sidv]
            w['responsibility'] = titles[sidv]
    return {'windows': wins, 'interactive_count': n_inter, 'background_count': n_bg,
            'pending': _pending_all_pub(), 'ts': now}


def _beat_info(stem):
    bf = HOOKS_DIR / '.beat' / stem
    if not bf.is_file():
        return None
    try:
        txt = bf.read_text(encoding='utf-8', errors='ignore').strip().splitlines()[-1]
    except Exception:
        return None
    parts = txt.split()
    ts = parts[0] if parts else ''
    exit_code = None
    end = None
    for x in parts[1:]:
        if x.startswith('exit='):
            try:
                exit_code = int(x[5:])
            except Exception:
                pass
        if x.startswith('end='):
            end = x[4:]
    age_min = None
    try:
        dt = datetime.fromisoformat(ts)
        age_min = round((datetime.now() - dt).total_seconds() / 60.0, 1)
    except Exception:
        pass
    # 状态口径(已核 ~/.claude/hooks 源码)：active=15 分钟内成功且 end=yes；idle=成功但超 15 分钟无心跳
    #（低频未触发，不等于失效）；error=非零退出；unknown=心跳文件存在但解析不到 exit；
    # no_end_mark=exit=0 但 end!=yes（实核：writing-mech-card / mech-decide-flag / longtask-schedule-guard
    # 三个脚本从未调用 _beat_ok，属正常旧写法，不能当成超时/异常）。
    if exit_code is None:
        status = 'unknown'
    elif exit_code != 0:
        status = 'error'
    elif end != 'yes':
        status = 'no_end_mark'
    elif age_min is not None and age_min <= 15:
        status = 'active'
    else:
        status = 'idle'
    return {'ts': ts, 'exit': exit_code, 'end': end, 'age_min': age_min, 'status': status}


def _parse_cmd_script(cmd):
    for tok in str(cmd or '').replace('"', ' ').replace("'", ' ').split():
        if tok.endswith('.sh') or tok.endswith('.py'):
            return os.path.expanduser(tok)
    return ''


def _hooks_injection_status():
    """逐窗口可复用的真实检测：读取 settings.json 的 hooks，验证每个 hook 脚本是否存在。"""
    out = {'total': 0, 'ok': 0, 'injected': False, 'missing': [], 'items': [], 'checked_at': time.time()}
    try:
        settings = json.loads(SETTINGS_PATH.read_text(encoding='utf-8'))
        hk = settings.get('hooks') or {}
        for ev, arr in hk.items():
            for grp in arr or []:
                for h in (grp.get('hooks') or []):
                    sp = _parse_cmd_script(h.get('command', ''))
                    ok = bool(sp and os.path.isfile(sp))
                    name = os.path.basename(sp) if sp else (str(h.get('command') or '')[:60] or 'unknown')
                    out['total'] += 1
                    if ok:
                        out['ok'] += 1
                    else:
                        out['missing'].append(name)
                    out['items'].append({'event': ev, 'script': name, 'ok': ok})
        out['injected'] = out['total'] > 0 and out['ok'] == out['total']
    except Exception as e:
        out['error'] = str(e)[:120]
    return out


def _md_title(path):
    try:
        with open(path, 'r', encoding='utf-8', errors='ignore') as f:
            for _ in range(6):
                line = f.readline()
                if not line:
                    break
                t = line.strip().lstrip('#').strip()
                if t:
                    return t[:120]
    except OSError:
        pass
    return ''


def _decision_exec():
    """决策层 / 执行层：只展示有实据的字段，不做时间配对猜测。"""
    dd = HOME / 'Desktop' / 'gpt_handoff'
    packages, receipts = [], []
    if dd.is_dir():
        for f in sorted(dd.glob('决策包_*.md'), key=lambda p: p.stat().st_mtime, reverse=True)[:8]:
            try:
                st = f.stat()
            except OSError:
                continue
            suffix = f.name[len('决策包_'):]
            rcp = dd / ('回执_' + suffix)
            packages.append({
                'name': f.name, 'path': str(f), 'mtime': st.st_mtime, 'size': st.st_size,
                'title': _md_title(f),
                'counterpart': rcp.name if rcp.is_file() else None,
            })
        for f in sorted(dd.glob('回执_*.md'), key=lambda p: p.stat().st_mtime, reverse=True)[:8]:
            try:
                st = f.stat()
            except OSError:
                continue
            suffix = f.name[len('回执_'):]
            pkg = dd / ('决策包_' + suffix)
            receipts.append({
                'name': f.name, 'path': str(f), 'mtime': st.st_mtime, 'size': st.st_size,
                'title': _md_title(f),
                'counterpart': pkg.name if pkg.is_file() else None,
            })
    jobs = []
    if JOBS_DIR.is_dir():
        for jd in JOBS_DIR.iterdir():
            sf = jd / 'state.json'
            if not sf.is_file():
                continue
            try:
                d = json.loads(sf.read_text(encoding='utf-8'))
            except Exception:
                continue
            state = d.get('state') or ''
            age = _iso_age(d.get('updatedAt'))
            if state == 'done' and (age is None or age > 86400):
                continue
            updated_ts = _iso_to_epoch(d.get('updatedAt'))
            inflight = d.get('inFlight') or {}
            jobs.append({
                'id': jd.name, 'name': d.get('name') or jd.name,
                'state': state or 'unknown', 'detail': (d.get('detail') or '')[:140],
                'updatedAt': d.get('updatedAt'), 'updated_ts': updated_ts,
                'tasks': (inflight.get('tasks') or 0) + (inflight.get('queued') or 0),
                'sessionId': d.get('sessionId') or '',
            })
    jobs.sort(key=lambda j: j.get('updated_ts') or 0, reverse=True)
    return {
        'dir': str(dd),
        'packages': packages, 'receipts': receipts, 'jobs': jobs[:5],
        'pair_note': '仅按文件名精确配对（决策包_<后缀> ↔ 回执_<后缀>）；未匹配=未关联，不做时间猜测',
    }


# ---- 桌面文件读取不阻塞请求 ----
# macOS 对「桌面」文件夹有 TCC 授权：未授权/授权框未点击时 open() 会一直卡住。
# 所有读到 ~/Desktop（经 gpt_handoff 软链）的内容都放后台线程缓存，HTTP 请求只取上次结果，
# 这样任务页/机制页在等待授权时也能立即打开，授权通过后自动补齐。
_DESKTOP_CACHE = {'task_state': None, 'decision_exec': None, 'docs': None, 'ts': 0}
_DESKTOP_CACHE_LOCK = threading.Lock()
_DESKTOP_CACHE_STARTED = False


def _desktop_docs_snapshot():
    docs = []
    for name, rel, desc in [
        ('CLAUDE.md', '~/CLAUDE.md', '项目索引 / 常用约定'),
        ('写作机制卡', '~/.claude/hooks/写作机制卡.md', '写作机制五层'),
        ('写作硬门清单', '~/.claude/hooks/写作机制卡_硬门清单.md', '外发前硬门'),
        ('每日情报/周评', '~/Desktop/gpt_handoff/规则库/每日情报任务_v1.md', '每日情报 + 周评流程'),
        ('累犯榜', '~/Desktop/gpt_handoff/规则库/累犯榜.md', '累犯加权'),
        ('R1 唯一校验器', '~/.claude/hooks/gpt_pkg_validate.py', 'GPT 任务书包首三段校验'),
        ('GPT 闸门契约', '~/.claude/hooks/gpt_gate_contracts.json', '非任务书调用登记'),
    ]:
        pp = Path(os.path.expanduser(rel))
        if pp.is_file():
            st = pp.stat()
            docs.append({'name': name, 'path': str(pp), 'desc': desc, 'exists': True,
                         'size': st.st_size, 'mtime': st.st_mtime})
        else:
            docs.append({'name': name, 'path': str(pp), 'desc': desc, 'exists': False})
    return docs


def _desktop_load_once():
    out = {'task_state': None, 'decision_exec': None, 'docs': None}
    try:
        out['task_state'] = json.loads((HOME / 'Desktop' / 'gpt_handoff' / '每日情报' / '.task_state.json').read_text(encoding='utf-8'))
    except Exception:
        pass
    try:
        out['decision_exec'] = _decision_exec()
    except Exception:
        pass
    try:
        out['docs'] = _desktop_docs_snapshot()
    except Exception:
        pass
    return out


def _start_desktop_cache():
    global _DESKTOP_CACHE_STARTED
    with _DESKTOP_CACHE_LOCK:
        if _DESKTOP_CACHE_STARTED:
            return
        _DESKTOP_CACHE_STARTED = True

    def loop():
        while True:
            try:
                res = _desktop_load_once()
                if any(v is not None for v in res.values()):
                    with _DESKTOP_CACHE_LOCK:
                        _DESKTOP_CACHE.update(res)
                        _DESKTOP_CACHE['ts'] = time.time()
            except Exception as e:
                _log_err('desktop cache loop', e)
            time.sleep(15)
    threading.Thread(target=loop, daemon=True).start()


def _desktop_cached(key, default=None):
    _start_desktop_cache()
    with _DESKTOP_CACHE_LOCK:
        v = _DESKTOP_CACHE.get(key)
    return default if v is None else v


HOOK_META = {
    'session-health': ('会话健康体检', '会话启动时检查各 hooks 是否存活/心跳是否正常，只在异常时提示'),
    'task-due-guard': ('到期任务补跑提醒', '会话启动时检查每日情报/周评是否到期或错过，只提醒、不自动跑'),
    'context-status': ('状态栏上下文显示', '状态栏显示当前上下文用量百分比'),
    'context-warn': ('上下文用量提醒', '上下文接近上限时提醒你落盘/重开窗口'),
    'preplan-remind': ('事前方案提醒', '非平凡任务先出自己的执行方案再动手'),
    'writing-mech-card': ('写作机制卡注入', '写稿/改稿类任务自动加载写作机制卡'),
    'mech-decide-flag': ('机制状态框注入', '非平凡任务在回复开头注入机制状态框'),
    'direction-guard': ('方向三问守卫', '方向类任务提醒先过三问（闸门校准/换轴/资源门）'),
    'longtask-schedule-guard': ('长任务守则注入', '定时/自动任务注入自行推进与决策点守则'),
    'gpt-task-guard': ('GPT 任务执行守卫', '执行 GPT 下发的任务清单期间注入约束'),
    'gpt-package-guard': ('GPT 任务书包首守卫', '拦截缺少「包首三段」的 GPT 创作/评审任务书'),
    'guard-training': ('上机/训练守卫', '工具调用前拦截涉及上机/训练的危险动作'),
    'stop-remind-landfile': ('收尾落盘提醒', '每轮结束提醒把产物落盘并给出路径/字节数'),
}
EVENT_CN = {'SessionStart': '会话启动', 'UserPromptSubmit': '你发送消息时', 'PreToolUse': '工具调用前',
            'PostToolUse': '工具调用后', 'Stop': '回合结束时', 'SubagentStop': '子代理结束时',
            'Notification': '通知时', 'PreCompact': '压缩上下文前', 'SessionEnd': '会话结束时'}


def list_mechanisms():
    now = time.time()
    hooks = []
    try:
        settings = json.loads((HOME / '.claude' / 'settings.json').read_text(encoding='utf-8'))
        hk = settings.get('hooks') or {}
        for ev, arr in hk.items():
            for grp in arr or []:
                matcher = grp.get('matcher') or ''
                for h in grp.get('hooks') or []:
                    cmd = h.get('command', '')
                    sp = _parse_cmd_script(cmd)
                    stem = Path(sp).stem if sp else ''
                    beat = _beat_info(stem) if stem else None
                    stem_base = Path(sp).stem if sp else ''
                    cn, desc = HOOK_META.get(stem_base, (stem_base or '未命名模块', '（暂无中文说明）'))
                    hooks.append({
                        'event': ev, 'event_cn': EVENT_CN.get(ev, ev), 'matcher': matcher, 'cmd': cmd, 'script': sp,
                        'name_cn': cn, 'desc': desc,
                        'script_exists': bool(sp and os.path.isfile(sp)), 'timeout': h.get('timeout'),
                        'beat': beat,
                    })
    except Exception:
        pass
    # 激活标志
    flags = []
    for name in ('.mech_active', '.longtask_active', '.exec_active'):
        fp = HOOKS_DIR / name
        if not fp.is_file():
            continue
        raw = fp.read_text(encoding='utf-8', errors='ignore').strip()
        ts = None
        val = raw
        if '|' in raw:
            a, b = raw.split('|', 1)
            ts, val = a, b
        age_s = None
        try:
            age_s = round(now - float(ts), 1)
        except Exception:
            pass
        threshold = 7200 if name == '.mech_active' else 86400
        val_clean = val.strip()
        linked_file = None
        mpath = re.match(r'^((?:~|/)[^\s]*?\.(?:md|json|txt|py|sh|jsonl))', val_clean)
        if mpath:
            lp = Path(os.path.expanduser(mpath.group(1)))
            try:
                lst = lp.stat()
                linked_file = {'path': str(lp), 'exists': lp.is_file(),
                               'size': lst.st_size if lp.is_file() else 0, 'mtime': lst.st_mtime}
            except OSError:
                linked_file = {'path': str(lp), 'exists': False}
        active = bool(age_s is not None and age_s <= threshold)
        flag_meta = {
            '.mech_active': ('写作/决策机制激活标志', '2 小时窗口（最近触发过写作/决策类机制）'),
            '.longtask_active': ('长任务守则激活标志', '24 小时窗口（最近触发过长任务守则）'),
            '.exec_active': ('GPT 任务执行激活标志', '24 小时窗口（最近触发过 GPT 任务执行）'),
        }.get(name, (name, '24 小时窗口'))
        flags.append({
            'file': name, 'name_cn': flag_meta[0], 'raw': raw[:200], 'value': val_clean[:160],
            'age_s': age_s, 'active': active,
            'note': flag_meta[1],
            'linked_file': linked_file,
            'flag_only': active,   # 仅有激活标志，执行情况未确认（除非另有 jobs 证据）
            'explain': {
                '.mech_active': '2 小时内「写作/决策」类 UserPrompt 机制被触发过（最后一次触发的打点，不代表正在执行）',
                '.longtask_active': '24 小时内「长任务守则」机制被触发过（最后一次触发的打点，不代表任务成功）',
                '.exec_active': '24 小时内「GPT 任务执行」机制被触发过（最后一次触发的打点）',
            }.get(name, '对应机制最近被触发的打点（不代表正在执行或已成功）'),
        })
    # 定时任务
    tasks = []
    try:
        st = json.loads((HOME / '.claude' / 'scheduled_tasks.json').read_text(encoding='utf-8'))
        for t in st.get('tasks', []):
            tasks.append({
                'id': t.get('id'), 'cron': t.get('cron'), 'recurring': bool(t.get('recurring')),
                'prompt': (t.get('prompt') or '')[:150], 'lastFiredAt': t.get('lastFiredAt'),
                'createdBySessionId': t.get('createdBySessionId'),
            })
    except Exception:
        pass
    task_state = _desktop_cached('task_state', None)
    docs = _desktop_cached('docs', [])
    valid_log = None
    vl = HOOKS_DIR / '.gpt_pkg_validate.log'
    if vl.is_file():
        try:
            last = vl.read_text(encoding='utf-8', errors='ignore').strip().splitlines()[-1]
            valid_log = {'lines': len(vl.read_text(encoding='utf-8', errors='ignore').splitlines()),
                         'last': last[:250], 'size': vl.stat().st_size}
        except Exception:
            pass
    return {'ts': now, 'hooks': hooks, 'flags': flags, 'tasks': tasks,
            'task_state': task_state, 'docs': docs, 'valid_log': valid_log,
            'decision_exec': _desktop_cached('decision_exec', None)}

# ============ v2：交互、路由、MCP、记忆、定时任务 ============

def _context_limit(model_hint=''):
    try:
        s = json.loads((HOME / '.claude' / 'ccswitch-live' / 'settings.json').read_text(encoding='utf-8'))
        v = (s.get('env') or {}).get('CLAUDE_CODE_MAX_CONTEXT_TOKENS')
        if v is not None and str(v).strip().isdigit():
            return int(str(v).strip())
    except Exception:
        pass
    if model_hint and '[1m]' in str(model_hint).lower():
        return 1000000
    return 200000


# ---- 跨会话投递设置（~/.claude/settings.json 的 crossSessionInbound；改前留快照）----
def _cross_session_mode():
    try:
        d = json.loads(SETTINGS_PATH.read_text(encoding='utf-8'))
        return d.get('crossSessionInbound') or 'default'
    except Exception:
        return 'default'


def _set_cross_session(value):
    if value not in ('accept', 'default', 'hold', 'refuse'):
        return {'ok': False, 'error': 'invalid value'}
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding='utf-8')) if SETTINGS_PATH.is_file() else {}
    except Exception as e:
        return {'ok': False, 'error': f'读取 settings.json 失败: {e}'}
    backup = ''
    try:
        bdir = HOME / '.claude' / f'snapshot-{time.strftime("%Y%m%d-%H%M%S")}-crosssession'
        bdir.mkdir(parents=True, exist_ok=True)
        (bdir / 'settings.json').write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        backup = str(bdir / 'settings.json')
    except Exception:
        pass
    data['crossSessionInbound'] = value
    try:
        SETTINGS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    except Exception as e:
        return {'ok': False, 'error': f'写入 settings.json 失败: {e}'}
    return {'ok': True, 'value': value, 'backup': backup}


# ---- 视图内托管窗口（claude -p --input-format stream-json 常驻进程）----
def _active_provider_env():
    """为视图内新窗口构造 CLI 可用的环境变量（独立于用户是否装了 CC Switch）。"""
    try:
        data = _direct_store()
        provs = [x for x in (data.get('providers') or []) if x.get('base_url') and x.get('model')]
    except Exception:
        provs = []
    ch = _current_channel_full()
    pick = None
    if provs:
        for x in provs:
            if ch.get('base_url') and str(x.get('base_url') or '').rstrip('/') == str(ch['base_url']).rstrip('/') and                (not ch.get('model') or str(x.get('model') or '') == str(ch['model'])):
                pick = x
                break
        if pick is None:
            pick = provs[0]
    if pick:
        env = {}
        base = str(pick.get('base_url') or '').strip()
        key = str(pick.get('api_key') or '').strip()
        main = str(pick.get('model') or '').strip()
        any_1m = bool(pick.get('support_1m')) or any((pick.get('role_1m') or {}).values())
        def w1(v):
            v = str(v or '').strip()
            if not v:
                return v
            if any_1m:
                return v if re.search(r'\[1m\]$', v, re.I) else v + '[1M]'
            return re.sub(r'\[1m\]$', '', v, flags=re.I)
        if base:
            env['ANTHROPIC_BASE_URL'] = base
        if key:
            env['ANTHROPIC_AUTH_TOKEN'] = key
        if main:
            env['ANTHROPIC_MODEL'] = w1(main)
        roles = pick.get('role_models') or {}
        for rk, envk in (('sonnet', 'ANTHROPIC_DEFAULT_SONNET_MODEL'), ('opus', 'ANTHROPIC_DEFAULT_OPUS_MODEL'),
                         ('fable', 'ANTHROPIC_DEFAULT_FABLE_MODEL'), ('haiku', 'ANTHROPIC_DEFAULT_HAIKU_MODEL'),
                         ('subagent', 'CLAUDE_CODE_SUBAGENT_MODEL')):
            if roles.get(rk):
                env[envk] = w1(roles[rk])
        if any_1m:
            env['CLAUDE_CODE_MAX_CONTEXT_TOKENS'] = '1000000'
        return env
    env = {}
    if ch.get('base_url'):
        env['ANTHROPIC_BASE_URL'] = ch['base_url']
    if ch.get('token'):
        env['ANTHROPIC_AUTH_TOKEN'] = ch['token']
    if ch.get('model'):
        env['ANTHROPIC_MODEL'] = ch['model']
    return env


def _default_skip_perms():
    try:
        out = subprocess.run(['ps', '-axo', 'command'], capture_output=True, text=True, timeout=3).stdout
        return ('claude' in out and '--dangerously-skip-permissions' in out)
    except Exception:
        return False


def _proxy_ok():
    return bool(PROXY_STATE.get('ok'))


def _log_err(where, exc):
    """把服务端异常写入 ~/.config/claude-local-view/errors.log（静默失败，>1MB 轮转）。"""
    try:
        p = HOME / '.config' / 'claude-local-view' / 'errors.log'
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            if p.is_file() and p.stat().st_size > 1000000:
                os.replace(str(p), str(p) + '.1')
        except Exception:
            pass
        with open(p, 'a', encoding='utf-8') as f:
            f.write('%s [%s] %s: %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), where, type(exc).__name__, exc))
    except Exception:
        pass


def _spawn_preflight(cwd, via_router):
    """启动/替换窗口前的可用性检查；返回空串=通过。"""
    if not cwd or not os.path.isdir(str(cwd)):
        return f'工作目录不存在或不可用：{cwd}'
    if via_router and not _proxy_ok():
        return f'路由代理不可用：{PROXY_STATE.get("error") or "8787 未就绪"}，无法创建经双层路由的窗口'
    if not (os.path.isfile(CLAUDE_BIN) or shutil.which(CLAUDE_BIN)):
        return f'找不到 Claude CLI：{CLAUDE_BIN}'
    return ''


def _reap_proc(proc, timeout=2.0):
    """结束子进程并确认退出；返回 {ok, error}。不要在持锁时调用。"""
    try:
        if proc is None:
            return {'ok': False, 'error': '无进程对象'}
        if proc.poll() is not None:
            try:
                for f in (proc.stdin, proc.stdout, proc.stderr):
                    if f is not None:
                        f.close()
            except Exception:
                pass
            return {'ok': True}
        try:
            proc.terminate()
        except Exception as e:
            return {'ok': False, 'error': f'终止信号发送失败: {e}'}
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except Exception as e:
                return {'ok': False, 'error': f'强制结束失败: {e}'}
            try:
                proc.wait(timeout=2.0)
            except Exception:
                return {'ok': False, 'error': '强制结束后进程仍未退出'}
        except Exception as e:
            return {'ok': False, 'error': f'等待进程退出失败: {e}'}
        try:
            for f in (proc.stdin, proc.stdout, proc.stderr):
                if f is not None:
                    f.close()
        except Exception:
            pass
        if proc.poll() is None:
            return {'ok': False, 'error': '进程退出未确认'}
        return {'ok': True}
    except Exception as e:
        return {'ok': False, 'error': str(e)}


def _managed_lookup(sid):
    """取仍存活的托管窗口记录；若进程已退出则顺手移除死记录（返回 None），避免遮蔽同 SID 外部窗口。"""
    with MANAGED_LOCK:
        info = MANAGED.get(sid)
    if info is None:
        return None
    try:
        dead = info.get('proc') is None or info['proc'].poll() is not None
    except Exception:
        dead = True
    if dead:
        with MANAGED_LOCK:
            if MANAGED.get(sid) is info:
                MANAGED.pop(sid, None)
        try:
            if info.get('proc') is not None and info['proc'].stdin is not None:
                info['proc'].stdin.close()
        except Exception:
            pass
        return None
    return info


def _discard_managed(sid):
    """从 MANAGED 摘除记录并回收其进程（spawn 失败回滚用）。"""
    with MANAGED_LOCK:
        info = MANAGED.pop(sid, None)
    if not info:
        return {'ok': True}
    return _reap_proc(info.get('proc'))


def _proc_start_utc(pid):
    """进程启动时间（UTC / C locale，与 ~/.claude/sessions 记录的 procStart 同格式）。"""
    try:
        r = subprocess.run(['/bin/ps', '-p', str(int(pid)), '-o', 'lstart='],
                           capture_output=True, text=True, timeout=3,
                           env={**os.environ, 'TZ': 'UTC', 'LC_ALL': 'C'})
        if r.returncode != 0:
            return ''
        return ' '.join((r.stdout or '').split())
    except Exception:
        return ''


def _proc_is_claude(pid):
    try:
        r = subprocess.run(['/bin/ps', '-p', str(int(pid)), '-o', 'args='],
                           capture_output=True, text=True, timeout=3)
        return 'claude' in (r.stdout or '').lower()
    except Exception:
        return False


def _verify_external_pid(rec, sid, pid_s, expected_start=None):
    """终止外部 CLI 进程前复核身份；返回空串=通过，否则返回拒绝原因。"""
    try:
        pid = int(str(pid_s))
    except Exception:
        return 'PID 不合法'
    if pid <= 1 or pid == os.getpid():
        return '拒绝对系统/自身进程执行终止'
    if str(rec.get('sessionId') or '') != str(sid):
        return '会话记录与目标不一致'
    if str(rec.get('pid')) != str(pid):
        return '进程记录与目标 PID 不一致'
    if not _pid_alive(pid):
        return '目标进程已不在运行'
    if not _proc_is_claude(pid):
        return '目标进程不是 claude CLI 进程'
    start = _proc_start_utc(pid)
    want = str(expected_start if expected_start is not None else rec.get('procStart') or '')
    want = ' '.join(want.split())
    if not want or not start:
        return '缺少进程启动时间，无法确认身份（拒绝终止）'
    if start != want:
        return '进程启动时间与记录不符（可能 PID 已被复用，拒绝终止）'
    return ''


def _spawn_managed(text=None, cwd=None, model=None, name=None, via_router=False, skip_perms=None):
    if text is not None and not isinstance(text, str):
        return {'ok': False, 'error': '任务文本类型不合法'}
    if model is not None and not isinstance(model, str):
        return {'ok': False, 'error': '模型参数类型不合法'}
    if name is not None and not isinstance(name, str):
        return {'ok': False, 'error': '窗口名称类型不合法'}
    sid = str(uuid.uuid4())
    cwd = str(cwd) if cwd else str(HOME)
    if not os.path.isdir(cwd):
        cwd = str(HOME)
    cmd = [CLAUDE_BIN, '-p', '--input-format', 'stream-json', '--output-format', 'stream-json',
           '--verbose', '--session-id', sid]
    if skip_perms is None:
        skip_perms = _default_skip_perms()
    if skip_perms:
        cmd += ['--dangerously-skip-permissions']
    if model:
        cmd += ['--model', str(model)]
    if name:
        cmd += ['-n', str(name)]
    env = os.environ.copy()
    cli_env = _active_provider_env()
    if via_router and not _proxy_ok():
        return {'ok': False, 'error': f'路由代理不可用：{PROXY_STATE.get("error") or "8787 未就绪"}，无法创建经双层路由的窗口'}
    if not (os.path.isfile(CLAUDE_BIN) or shutil.which(CLAUDE_BIN)):
        return {'ok': False, 'error': f'找不到 Claude CLI：{CLAUDE_BIN}'}
    if via_router:
        # 仅本子进程：把 Anthropic 协议端点指到内置 switchkit 代理（决策/执行双层由路由层决定）
        cli_env['ANTHROPIC_BASE_URL'] = f'http://127.0.0.1:{SWITCHKIT_PORT}'
        env['ANTHROPIC_BASE_URL'] = f'http://127.0.0.1:{SWITCHKIT_PORT}'
    if cli_env:
        cmd += ['--settings', json.dumps({'env': cli_env}, ensure_ascii=False)]
    try:
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, bufsize=1, encoding='utf-8', errors='replace')
    except Exception as e:
        return {'ok': False, 'error': f'启动 CLI 失败: {e}'}
    info = {'sid': sid, 'proc': proc, 'pid': proc.pid, 'cwd': cwd, 'model': model or '',
            'name': name or '', 'via_router': bool(via_router), 'skip_perms': bool(skip_perms),
            'started': time.time(), 'out_tail': [], 'err_tail': []}
    try:
        with MANAGED_LOCK:
            MANAGED[sid] = info
            # 清理已退出的旧条目（注意：不能在推导式外引用推导式变量）
            stale = [k for k, x in MANAGED.items()
                     if k != sid and x['proc'].poll() is not None and time.time() - x.get('started', 0) > 60]
            for k in stale:
                MANAGED.pop(k, None)

        def drain(stream, buf):
            try:
                for line in stream:
                    buf.append(line.rstrip('\n')[:300])
                    if len(buf) > 30:
                        del buf[:-30]
            except Exception as e:
                if not isinstance(e, ValueError):
                    _log_err('drain', e)
        threading.Thread(target=drain, args=(proc.stdout, info['out_tail']), daemon=True).start()
        threading.Thread(target=drain, args=(proc.stderr, info['err_tail']), daemon=True).start()
        if text:
            res = _managed_send(sid, text)
            if not res.get('ok'):
                _discard_managed(sid)
                return {'ok': False, 'error': res.get('error') or res.get('code') or '首条消息发送失败',
                        'stage': 'send_first', 'rolled_back': True}
        return {'ok': True, 'sessionId': sid, 'pid': proc.pid, 'cwd': cwd}
    except Exception as e:
        # Popen 之后的任何失败：回滚子进程与登记，避免留下半成品窗口
        try:
            _discard_managed(sid)
        except Exception:
            pass
        _log_err('spawn_managed', e)
        return {'ok': False, 'error': f'创建窗口后初始化失败: {e}', 'rolled_back': True}


def _clean_images(images):
    """校验前端传来的图片：[{media_type, data(base64)}]；不合法/过大的丢弃。"""
    out = []
    if not isinstance(images, list):
        return out
    for im in images[:8]:
        if not isinstance(im, dict):
            continue
        mt = str(im.get('media_type') or '').strip().lower()
        data = str(im.get('data') or '').strip()
        if not re.fullmatch(r'image/[a-z0-9.+-]+', mt) or not data or len(data) > 8 * 1024 * 1024:
            continue
        out.append({'media_type': mt, 'data': data})
    return out


# ---- 原生终端窗口（实验，2026-12-21）：在 PTY 里跑真 claude 交互式 CLI，前端 xterm.js 原样渲染 ----
# 与 headless 托管窗口（-p stream-json）并存：MANAGED 里多记 term=True + term_obj；会话转录照常写 ~/.claude。
TERM_RING_MAX = 1024 * 1024      # 输出回放缓冲上限（字节）
TERMS = {}                        # sid -> TermSession
TERMS_LOCK = threading.Lock()


class TermSession:
    """一个 PTY 终端窗口的会话状态：输出环形缓冲 + 条件变量通知 SSE 订阅者。"""

    def __init__(self, sid, proc, master_fd, cwd='', model='', name=''):
        self.sid = sid
        self.proc = proc
        self.pid = getattr(proc, 'pid', None)
        self.master_fd = master_fd
        self.cwd = cwd
        self.model = model or ''
        self.name = name or ''
        self.started = time.time()
        self.buf = bytearray()
        self.base = 0                 # buf[0] 的绝对偏移
        self.end = 0                  # 累计收到字节数
        self.closed = False
        self.exit_code = None
        self.cond = threading.Condition()
        self.write_lock = threading.Lock()   # 同一 PTY 的写入串行化 + 与关闭互斥

    def append(self, data):
        with self.cond:
            self.buf.extend(data)
            self.end += len(data)
            if len(self.buf) > TERM_RING_MAX:
                cut = len(self.buf) - TERM_RING_MAX
                del self.buf[:cut]
                self.base += cut
            self.cond.notify_all()

    def write(self, data):
        """完整写入全部字节（循环处理短写/中断）；失败或已关闭返回 False。"""
        if not isinstance(data, (bytes, bytearray, memoryview)):
            return False
        if not data:
            return True
        view = memoryview(data)
        with self.write_lock:
            if self.closed:
                return False
            fd = self.master_fd
            total = 0
            try:
                while total < len(view):
                    try:
                        n = os.write(fd, view[total:])
                    except InterruptedError:
                        continue
                    if not n or n < 0:
                        return False
                    total += n
                return total == len(view)
            except OSError:
                return False

    def mark_closed(self, code=None):
        """读线程收尾：置关闭态、记录退出码并关闭 master fd（与写互斥，防 fd 复用）。"""
        with self.write_lock:
            with self.cond:
                first = not self.closed
                if first:
                    self.closed = True
                    self.exit_code = code
            if first:
                try:
                    os.close(self.master_fd)
                except OSError:
                    pass
                try:
                    self.master_fd = -1
                except Exception:
                    pass
                with self.cond:
                    self.cond.notify_all()


def _term_reader(ts):
    """读线程：把 PTY 输出塞进环形缓冲并唤醒订阅者；进程退出后收尾。"""
    fd = ts.master_fd
    try:
        while True:
            try:
                data = os.read(fd, 65536)
            except OSError as e:
                if e.errno == errno.EINTR:
                    continue
                break
            if not data:
                break
            ts.append(data)
    except Exception as e:
        _log_err('term reader', e)
    finally:
        code = None
        try:
            code = ts.proc.wait(timeout=2)
        except Exception:
            pass
        if hasattr(ts, 'mark_closed'):
            ts.mark_closed(code)
        else:
            with ts.cond:
                ts.closed = True
                ts.exit_code = code
                ts.cond.notify_all()
            try:
                os.close(fd)
            except Exception:
                pass


def _term_get(sid):
    with TERMS_LOCK:
        return TERMS.get(sid)


def _term_spawn(text=None, cwd=None, model=None, name=None, via_router=False, skip_perms=None, resume_sid=None):
    """在 PTY 里起真 claude（交互式）：新会话用 --session-id，接续用 --resume。"""
    if text is not None and not isinstance(text, str):
        return {'ok': False, 'error': '任务文本类型不合法'}
    if model is not None and not isinstance(model, str):
        return {'ok': False, 'error': '模型参数类型不合法'}
    if name is not None and not isinstance(name, str):
        return {'ok': False, 'error': '窗口名称类型不合法'}
    if not (sys.platform == 'darwin' or sys.platform.startswith('linux')):
        return {'ok': False, 'error': '原生终端窗口暂只支持 macOS / Linux（Windows 需另做 ConPTY）'}
    resume_sid = str(resume_sid or '').strip() or None
    if resume_sid and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,80}', resume_sid):
        return {'ok': False, 'error': '会话 ID 不合法'}
    sid = resume_sid or str(uuid.uuid4())
    cwd = str(cwd) if cwd else str(HOME)
    if not os.path.isdir(cwd):
        cwd = str(HOME)
    pre = _spawn_preflight(cwd, via_router)
    if pre:
        return {'ok': False, 'error': pre}
    cmd = [CLAUDE_BIN]
    if resume_sid:
        cmd += ['--resume', resume_sid]
    else:
        cmd += ['--session-id', sid]
    if skip_perms is None:
        skip_perms = _default_skip_perms()
    if skip_perms:
        cmd += ['--dangerously-skip-permissions']
    if model:
        cmd += ['--model', str(model)]
    if name:
        cmd += ['-n', str(name)]
    if text and text.strip():
        cmd.append(text.strip())
    env = os.environ.copy()
    cli_env = _active_provider_env()
    if via_router:
        if not _proxy_ok():
            return {'ok': False, 'error': f'路由代理不可用：{PROXY_STATE.get("error") or "8787 未就绪"}，无法创建经双层路由的窗口'}
        cli_env['ANTHROPIC_BASE_URL'] = f'http://127.0.0.1:{SWITCHKIT_PORT}'
        env['ANTHROPIC_BASE_URL'] = f'http://127.0.0.1:{SWITCHKIT_PORT}'
    if cli_env:
        cmd += ['--settings', json.dumps({'env': cli_env}, ensure_ascii=False)]
    env['TERM'] = 'xterm-256color'
    env['COLORTERM'] = 'truecolor'
    env.setdefault('LANG', 'en_US.UTF-8')
    try:
        master_fd, slave_fd = pty.openpty()
    except Exception as e:
        return {'ok': False, 'error': f'创建 PTY 失败: {e}'}
    try:
        fcntl.ioctl(master_fd, termios.TIOCSWINSZ, struct.pack('HHHH', 40, 120, 0, 0))
    except Exception:
        pass

    def _preexec():
        try:
            os.setsid()
        except Exception:
            pass
        try:
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)
        except Exception:
            pass

    try:
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=slave_fd, stdout=slave_fd, stderr=slave_fd,
                                close_fds=True, preexec_fn=_preexec)
    except Exception as e:
        for fd in (master_fd, slave_fd):
            try:
                os.close(fd)
            except Exception:
                pass
        return {'ok': False, 'error': f'启动终端 CLI 失败: {e}'}
    try:
        os.close(slave_fd)
    except Exception:
        pass
    ts = TermSession(sid, proc, master_fd, cwd=cwd, model=model, name=name or '')
    info = {'sid': sid, 'proc': proc, 'pid': proc.pid, 'cwd': cwd, 'model': model or '', 'name': name or '',
            'via_router': bool(via_router), 'skip_perms': bool(skip_perms), 'started': time.time(),
            'out_tail': [], 'err_tail': [], 'term': True, 'term_obj': ts}
    with MANAGED_LOCK:
        MANAGED[sid] = info
    with TERMS_LOCK:
        TERMS[sid] = ts
    threading.Thread(target=_term_reader, args=(ts,), daemon=True).start()
    return {'ok': True, 'sessionId': sid, 'pid': proc.pid, 'cwd': cwd, 'term': True}


def _term_resume(sid, pid=None):
    """把现有会话接续到原生终端窗口：先结束当前窗口进程（若有），再 claude --resume 起 PTY。"""
    sid = str(sid or '').strip()
    if not sid:
        return {'ok': False, 'error': '缺少会话 ID'}
    pid_s = '' if pid in (None, '') else str(pid)
    rec = _session_record_for(sid, pid_s or None)
    cwd = (rec or {}).get('cwd') or ''
    live = [w for w in (list_windows().get('windows') or [])
            if w.get('sessionId') == sid and w.get('kind') != 'background' and (not pid_s or str(w.get('pid')) == pid_s)]
    if live:
        w = live[0]
        cwd = cwd or w.get('cwd') or ''
        r = close_session(sid, w.get('pid') if w.get('pid') is not None else None)
        if not r.get('ok'):
            return {'ok': False, 'error': '结束原窗口失败：' + str(r.get('error') or r.get('code'))}
    if not cwd:
        cwd = str(HOME)
    res = _term_spawn(resume_sid=sid, cwd=cwd)
    if res.get('ok'):
        res['resumed'] = sid
    return res


def _term_input(sid, data_b64):
    ts = _term_get(str(sid or ''))
    if ts is None:
        return {'ok': False, 'code': 'not_found', 'error': '终端窗口不存在'}
    if ts.closed:
        return {'ok': False, 'code': 'not_running', 'error': '终端进程已退出'}
    try:
        raw = base64.b64decode(str(data_b64 or ''), validate=True)
    except Exception:
        return {'ok': False, 'error': '输入编码不合法'}
    if not raw or len(raw) > 262144:
        return {'ok': False, 'error': '输入为空或过大'}
    if not ts.write(raw):
        return {'ok': False, 'code': 'not_running', 'error': '写入终端失败'}
    return {'ok': True}


def _term_resize(sid, cols, rows):
    ts = _term_get(str(sid or ''))
    if ts is None:
        return {'ok': False, 'code': 'not_found', 'error': '终端窗口不存在'}
    try:
        cols = max(20, min(400, int(cols)))
        rows = max(5, min(200, int(rows)))
    except Exception:
        return {'ok': False, 'error': '终端尺寸不合法'}
    if ts.closed:
        return {'ok': True, 'closed': True}
    try:
        fcntl.ioctl(ts.master_fd, termios.TIOCSWINSZ, struct.pack('HHHH', rows, cols, 0, 0))
    except Exception as e:
        return {'ok': False, 'error': f'设置终端尺寸失败: {e}'}
    return {'ok': True, 'cols': cols, 'rows': rows}


def _managed_send(sid, text, images=None, msg_uuid=None):
    if not isinstance(text, str):
        return {'ok': False, 'error': '消息文本类型不合法'}
    info = _managed_lookup(sid)
    if not info:
        return {'ok': False, 'code': 'not_running', 'error': '窗口进程不在运行'}
    if info.get('term'):
        if images:
            return {'ok': False, 'code': 'images_text_only', 'error': '原生终端窗口暂不支持图片消息'}
        ts = info.get('term_obj')
        if ts is None or ts.closed or not ts.write((text + '\r').encode('utf-8')):
            return {'ok': False, 'code': 'not_running', 'error': '终端窗口已退出'}
        return {'ok': True, 'via': 'pty', 'message_uuid': str(msg_uuid) if msg_uuid else ''}
    blocks = []
    if text.strip():
        blocks.append({'type': 'text', 'text': text})
    for im in _clean_images(images):
        blocks.append({'type': 'image', 'source': {'type': 'base64', 'media_type': im['media_type'], 'data': im['data']}})
    if not blocks:
        return {'ok': False, 'error': '消息为空'}
    # 流式输入支持调用方给定 uuid：CLI 会把它写进转录里的用户消息行，前端据此精确对账（未接收灰 → 接收亮）
    mu = str(msg_uuid) if msg_uuid else str(uuid.uuid4())
    payload = {'type': 'user', 'uuid': mu, 'message': {'role': 'user', 'content': blocks}}
    try:
        info['proc'].stdin.write(json.dumps(payload, ensure_ascii=False) + '\n')
        info['proc'].stdin.flush()
    except Exception as e:
        return {'ok': False, 'error': str(e)}
    return {'ok': True, 'via': 'stdin', 'message_uuid': mu}


def _live_records_for_sid(sid):
    out = []
    if not sid or not SESS_DIR.is_dir():
        return out
    for f in sorted(SESS_DIR.glob('*.json')):
        try:
            d = json.loads(f.read_text(encoding='utf-8'))
        except Exception:
            continue
        if not isinstance(d, dict):
            continue
        if d.get('sessionId') == sid and _pid_alive(d.get('pid')):
            out.append(d)
    return out


def _find_live_record_by_sid(sid, pid=None):
    recs = _live_records_for_sid(sid)
    if pid not in (None, ''):
        recs = [r for r in recs if str(r.get('pid')) == str(pid)]
    if len(recs) == 1:
        return recs[0]
    if len(recs) > 1:
        # 不猜：同一 sessionId 有多个存活进程时，调用方必须指定 pid（或先让用户选定窗口）
        return None
    return None


def _uds_send(rec, text):
    sock_path = rec.get('messagingSocketPath') or ''
    pid = rec.get('pid')
    if not sock_path or not os.path.exists(sock_path):
        return {'ok': False, 'code': 'no_socket', 'error': '该窗口没有可用的消息套接字'}
    token = ''
    for kf in sorted(SESS_DIR.glob(f'{pid}.*.key')):
        try:
            token = json.loads(kf.read_text(encoding='utf-8')).get('peerToken') or ''
            if token:
                break
        except Exception:
            continue
    if not token:
        return {'ok': False, 'code': 'no_token', 'error': '读取窗口口令失败'}
    content = '<cross-session-message> ' + text + ' </cross-session-message>'
    msg = {'msgV': 1, 'msg_id': str(uuid.uuid4()), 'type': 'user',
           'message': {'role': 'user', 'content': content}, 'priority': 'next'}
    auth_line = json.dumps({'type': 'auth', 'token': token}, separators=(',', ':')) + '\n'
    data = (auth_line + json.dumps(msg, ensure_ascii=False) + '\n').encode('utf-8')
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(3)
    try:
        s.connect(sock_path)
        s.sendall(data)
        time.sleep(0.08)
    except Exception as e:
        return {'ok': False, 'code': 'send_error', 'error': f'发送失败: {e}'}
    finally:
        try:
            s.close()
        except Exception:
            pass
    return {'ok': True, 'via': 'uds'}


# ---- 待发送队列：服务端持久化 + 忙时排队 + 单窗口串行投递 + Esc 统一收回 ----
# 状态：queued（等窗口空闲）→ delivering（本次写传输中）→ 成功后移出；失败/未知保留并标记 error。
PENDING_LOCK = threading.Lock()
PENDING = {}                  # (sessionId, pid_str) -> [{'id','text','images','ts','msg_uuid','state','error'}]
_PENDING_INFLIGHT = set()     # 正在投递中的 key（防止投递与收回/下一轮打架）
_PENDING_GATES = {}           # key -> {'ts','mtime'}：上一条刚投出，等窗口动起来/转录更新后才放行下一条
_PENDING_STARTED = False
_PENDING_START_LOCK = threading.Lock()
_PENDING_LOADED = False
_RECENT_LOCK = threading.Lock()
_RECENT_SEND_IDS = {}         # client_msg_id -> {'ts','result'}（重复提交幂等）
_CMID_RE = re.compile(r'^[A-Za-z0-9_-]{8,64}$')


def _pending_key(sid, pid):
    return (str(sid or ''), str(pid if pid not in (None, '') else ''))


def _pending_save_locked():
    try:
        PENDING_CFG.parent.mkdir(parents=True, exist_ok=True)
        data = {'tasks': [{'sessionId': k[0], 'pid': k[1],
                           'items': [dict(it) for it in v]} for k, v in PENDING.items() if v]}
        tmp = str(PENDING_CFG) + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        try:
            os.chmod(tmp, 0o600)
        except Exception:
            pass
        os.replace(tmp, str(PENDING_CFG))
    except Exception as e:
        _log_err('pending_save', e)


def _pending_load_locked():
    global _PENDING_LOADED
    if _PENDING_LOADED:
        return
    _PENDING_LOADED = True
    try:
        if not PENDING_CFG.is_file():
            return
        d = json.loads(PENDING_CFG.read_text(encoding='utf-8'))
    except Exception as e:
        _log_err('pending_load', e)
        return
    for grp in (d.get('tasks') or []) if isinstance(d, dict) else []:
        if not isinstance(grp, dict):
            continue
        key = _pending_key(grp.get('sessionId') or '', grp.get('pid') or '')
        items = []
        for it in (grp.get('items') or []):
            if not isinstance(it, dict) or not it.get('id'):
                continue
            row = {'id': str(it.get('id')), 'text': str(it.get('text') or ''),
                   'images': [x for x in (it.get('images') or []) if isinstance(x, dict)],
                   'ts': it.get('ts') or time.time(), 'msg_uuid': str(it.get('msg_uuid') or ''),
                   'sched_label': str(it.get('sched_label') or ''),
                   'state': 'queued', 'error': it.get('error')}
            if it.get('state') == 'delivering':
                # 上次退出时正在写传输：结果未知，绝不自动重发，保留给用户核对/收回
                row['state'] = 'unknown'
                row['error'] = row.get('error') or '上次投递结果未知，未自动重发'
            elif it.get('error'):
                row['state'] = 'error'
            if row['error']:
                row['state'] = 'error'
            items.append(row)
        if items:
            PENDING.setdefault(key, []).extend(items)


def _pending_public_items(items):
    out = []
    for it in items or []:
        row = {'id': it.get('id'), 'text': it.get('text') or '', 'ts': it.get('ts'),
               'n_images': len(it.get('images') or []),
               'message_uuid': it.get('msg_uuid') or ''}
        if it.get('error'):
            row['error'] = it['error']
        out.append(row)
    return out


def _pending_list_pub(key):
    with PENDING_LOCK:
        _pending_load_locked()
        return _pending_public_items(PENDING.get(key) or [])


def _pending_all_pub():
    with PENDING_LOCK:
        _pending_load_locked()
        snapshot = [(k, list(v)) for k, v in PENDING.items() if v]
    return [{'sessionId': sid, 'pid': pid_s, 'items': _pending_public_items(items)}
            for (sid, pid_s), items in snapshot]


def _pending_has(key):
    with PENDING_LOCK:
        _pending_load_locked()
        return bool(PENDING.get(key))


def _session_record_for(sid, pid=None):
    """取目标窗口自己的 ~/.claude/sessions 记录：有 pid 直接读对应文件，否则按 sessionId 唯一匹配。"""
    if pid not in (None, ''):
        try:
            f = SESS_DIR / (str(pid) + '.json')
            d = json.loads(f.read_text(encoding='utf-8'))
            if isinstance(d, dict) and str(d.get('sessionId') or '') == str(sid or '') and _pid_alive(d.get('pid')):
                return d
        except Exception:
            pass
        return None
    return _find_live_record_by_sid(sid, None)


def _window_busy(sid, pid=None):
    """窗口是否正在处理上一轮 / 等你回应。是 → 新消息先留在待发送队列，等空闲再投递给 CLI。"""
    rec = _session_record_for(sid, pid)
    if not rec:
        return False
    sf = _find_session_file(sid)
    act = None
    try:
        if sf and sf.is_file():
            act = _transcript_activity(sf)
    except Exception:
        act = None
    st, _ = _classify_interactive(rec.get('status') or 'idle', act, rec.get('waitingFor') or None)
    # 只在窗口确实忙着处理上一轮时排队；「等你操作」时用户的消息应直接放行（否则可能永远发不出去）
    return st == 'running'


def _transcript_mtime(sid):
    try:
        sf = _find_session_file(sid)
        return sf.stat().st_mtime if sf and sf.is_file() else 0
    except Exception:
        return 0


def _transcript_progress_after(sid, since_size):
    """转录在 since_size 之后是否出现「步骤推进」行（assistant / user 行，或 CLI 吸收中途消息的 queue-operation remove）。
    用于判断：上一条已投出的消息是否已被消化到边界，可以自动放行下一条待发（回合中 = 步骤间隙插入）。"""
    try:
        sf = _find_session_file(sid)
        if not sf:
            return False
        st = sf.stat()
        if st.st_size <= int(since_size or 0):
            return False
        if int(since_size or 0) < 0:
            return False
        with open(sf, 'rb') as f:
            f.seek(int(since_size or 0))
            data = f.read(256 * 1024)
    except Exception:
        return False
    for raw in data.decode('utf-8', 'ignore').splitlines():
        try:
            o = json.loads(raw)
        except Exception:
            continue
        typ = o.get('type')
        if typ in ('assistant', 'user'):
            return True
        if typ == 'queue-operation' and o.get('operation') == 'remove':
            return True
    return False


def _pending_enqueue(key, text, imgs, msg_uuid=None, item_id=None):
    try:
        sf = _find_session_file(key[0])
        base_size = sf.stat().st_size if sf and sf.is_file() else 0
    except Exception:
        base_size = 0
    item = {'id': str(item_id) if item_id else uuid.uuid4().hex, 'text': text,
            'images': list(imgs or []), 'ts': time.time(), 'base_size': base_size,
            'msg_uuid': str(msg_uuid) if msg_uuid else '', 'state': 'queued', 'error': None}
    with PENDING_LOCK:
        _pending_load_locked()
        PENDING.setdefault(key, []).append(item)
        _pending_save_locked()
    _ensure_pending_loop()
    return item


def _pending_recall(sid, pid=None):
    """把该窗口所有尚未投递的消息一次性收回（返回完整文本与图片，供输入框恢复）。
    投递中的项不 pop、不假装成功；结果未知的项原样返回供核对。"""
    sid = str(sid or '')
    key = None
    if pid not in (None, ''):
        key = _pending_key(sid, pid)
    elif sid:
        with PENDING_LOCK:
            _pending_load_locked()
            cands = [k for k, v in PENDING.items() if k[0] == sid and v]
        if len(cands) == 1:
            key = cands[0]
        elif len(cands) > 1:
            return {'ok': False, 'code': 'ambiguous', 'error': '该会话有多个窗口存在待发送消息，无法确定收回哪个'}
    if not key:
        return {'ok': True, 'items': [], 'pending': []}
    deadline = time.time() + 1.5
    while time.time() < deadline:
        with PENDING_LOCK:
            if key not in _PENDING_INFLIGHT:
                break
        time.sleep(0.02)
    with PENDING_LOCK:
        if key in _PENDING_INFLIGHT:
            return {'ok': False, 'code': 'busy', 'error': '消息正在投递，请稍后再按 Esc 收回'}
        _pending_load_locked()
        # 只收回未进入写传输的项；结果未知(error)的也一并交回供核对
        cur = PENDING.get(key) or []
        keep, got = [], []
        for it in cur:
            if it.get('state') == 'delivering':
                keep.append(it)
            else:
                got.append(it)
        if keep:
            PENDING[key] = keep
        else:
            PENDING.pop(key, None)
        _pending_save_locked()
        if not keep:
            _PENDING_GATES.pop(key, None)
    out = [{'id': it['id'], 'text': it.get('text') or '', 'ts': it.get('ts'),
            'images': [dict(x) for x in (it.get('images') or [])]} for it in got]
    res = {'ok': True, 'items': out, 'pending': _pending_list_pub(key) if keep else []}
    if keep:
        res['error'] = '部分消息正在投递，未收回'
    return res


def _deliver_now(sid, pid_s, text, images=None, msg_uuid=None):
    """按目标窗口类型投递：视图内窗口写 stdin；外部窗口走自己的 UDS。"""
    minfo = _managed_lookup(sid)
    if minfo is not None and str(minfo.get('pid')) == str(pid_s):
        if msg_uuid:
            return _managed_send(sid, text, images, msg_uuid=msg_uuid)
        return _managed_send(sid, text, images)
    recs = [r for r in _live_records_for_sid(sid) if str(r.get('pid')) == str(pid_s)]
    if not recs:
        return {'ok': False, 'code': 'not_running', 'error': '窗口已不在运行'}
    if images:
        return {'ok': False, 'code': 'images_text_only', 'error': '外部终端窗口的跨会话消息只支持文字；图片请发给视图内窗口'}
    if _cross_session_mode() != 'accept':
        return {'ok': False, 'code': 'needs_cross_session_setting', 'error': '需要先在设置里允许跨会话消息自动投递'}
    return _uds_send(recs[0], text)


def _pending_flush_tick():
    """把堆积的待发消息按先后逐条投出（投递成功即移出待发队列，转录里出现对应消息行后前端转亮）。
    空闲时立即投；**回合进行中**则等到「步骤边界」（转录出现新的 assistant/user 行，或 CLI 吸收了上一条
    的 queue-operation remove）再插下一条——像原生 CLI 的 mid-turn 注入，而不是等整轮任务结束才收。"""
    with PENDING_LOCK:
        _pending_load_locked()
        keys = [k for k, v in PENDING.items() if v]
    for key in keys:
        sid, pid_s = key
        with PENDING_LOCK:
            items = PENDING.get(key)
            if not items or key in _PENDING_INFLIGHT or items[0].get('error'):
                continue
            gate = _PENDING_GATES.get(key)
            it0 = dict(items[0])
            _PENDING_INFLIGHT.add(key)
        try:
            busy = _window_busy(sid, pid_s)
            if gate is not None:
                elapsed = time.time() - float(gate.get('ts') or 0)
                if busy and not _transcript_progress_after(sid, int(gate.get('size') or 0)):
                    continue                              # 回合中还没到下一个步骤边界：等
                if elapsed < 0.25:
                    continue
                _PENDING_GATES.pop(key, None)
            elif busy and not _transcript_progress_after(sid, int(it0.get('base_size') or 0)):
                continue                                  # 忙时入队：等到本步结束（步骤边界）再插入
            with PENDING_LOCK:
                cur = PENDING.get(key) or []
                if not cur:
                    continue
                tgt = cur[0]
                if tgt.get('error'):
                    continue
                tgt['state'] = 'delivering'
                it = dict(tgt)
                _pending_save_locked()
            sf = _find_session_file(sid)
            try:
                size0 = sf.stat().st_size if sf and sf.is_file() else 0
            except Exception:
                size0 = 0
            res = _deliver_now(sid, pid_s, it.get('text') or '', (it.get('images') or None),
                               msg_uuid=it.get('msg_uuid') or None)
            if res.get('ok'):
                with PENDING_LOCK:
                    cur = PENDING.get(key)
                    if cur:
                        cur[:] = [x for x in cur if x.get('id') != it.get('id')]
                        if not cur:
                            PENDING.pop(key, None)
                    _pending_save_locked()
                _PENDING_GATES[key] = {'ts': time.time(), 'size': size0}
                if it.get('sched_label'):
                    _mark_scheduled_dispatch(sid, pid_s, it.get('sched_label'))
            elif res.get('code') == 'needs_cross_session_setting':
                with PENDING_LOCK:
                    for x in (PENDING.get(key) or []):
                        if x.get('id') == it.get('id'):
                            x['state'] = 'queued'
                    _pending_save_locked()
            else:
                with PENDING_LOCK:
                    for x in (PENDING.get(key) or []):
                        if x.get('id') == it.get('id'):
                            x['error'] = res.get('error') or res.get('code') or '投递失败'
                            x['state'] = 'error'
                    _pending_save_locked()
        finally:
            with PENDING_LOCK:
                _PENDING_INFLIGHT.discard(key)


def _pending_flush_one(sid, pid=None):
    """Esc：立刻发出该窗口待发队列的第一条（不等待空闲/步骤边界；回合中交给 CLI 自己排队吸收）。"""
    sid = str(sid or '')
    key = None
    if pid not in (None, ''):
        key = _pending_key(sid, pid)
    elif sid:
        with PENDING_LOCK:
            _pending_load_locked()
            cands = [k for k, v in PENDING.items() if k[0] == sid and v]
        if len(cands) == 1:
            key = cands[0]
        elif len(cands) > 1:
            return {'ok': False, 'code': 'ambiguous', 'error': '该会话有多个窗口存在待发送消息，无法确定发哪一条'}
    if not key:
        return {'ok': True, 'sent': None, 'pending': []}
    deadline = time.time() + 1.5
    while time.time() < deadline:
        with PENDING_LOCK:
            if key not in _PENDING_INFLIGHT:
                break
        time.sleep(0.02)
    it = None
    head_bad = ''
    with PENDING_LOCK:
        if key in _PENDING_INFLIGHT:
            return {'ok': False, 'code': 'busy', 'error': '消息正在投递，请稍后再试'}
        _pending_load_locked()
        cur = PENDING.get(key) or []
        if cur:
            if cur[0].get('state') == 'delivering':
                return {'ok': False, 'code': 'busy', 'error': '消息正在投递，请稍后再试'}
            if cur[0].get('error'):
                head_bad = str(cur[0].get('error') or '投递失败')
            else:
                cur[0]['state'] = 'delivering'
                it = dict(cur[0])
                _pending_save_locked()
    if head_bad:
        return {'ok': False, 'code': 'head_error', 'error': '队首待发消息投递失败（可先用 ↑ 收回或重发）：' + head_bad,
                'pending': _pending_list_pub(key)}
    if it is None:
        return {'ok': True, 'sent': None, 'pending': _pending_list_pub(key)}
    sf = _find_session_file(key[0])
    try:
        size0 = sf.stat().st_size if sf and sf.is_file() else 0
    except Exception:
        size0 = 0
    res = _deliver_now(key[0], key[1], it.get('text') or '', (it.get('images') or None),
                       msg_uuid=it.get('msg_uuid') or None)
    with PENDING_LOCK:
        if res.get('ok'):
            cur = PENDING.get(key)
            if cur:
                cur[:] = [x for x in cur if x.get('id') != it.get('id')]
                if not cur:
                    PENDING.pop(key, None)
            _pending_save_locked()
        elif res.get('code') == 'needs_cross_session_setting':
            for x in (PENDING.get(key) or []):
                if x.get('id') == it.get('id'):
                    x['state'] = 'queued'
            _pending_save_locked()
        else:
            for x in (PENDING.get(key) or []):
                if x.get('id') == it.get('id'):
                    x['error'] = res.get('error') or res.get('code') or '投递失败'
                    x['state'] = 'error'
            _pending_save_locked()
    pend = _pending_list_pub(key)
    if res.get('ok'):
        _PENDING_GATES[key] = {'ts': time.time(), 'size': size0}
        if it.get('sched_label'):
            _mark_scheduled_dispatch(key[0], key[1], it.get('sched_label'))
        return {'ok': True, 'sent': {'id': it.get('id'), 'message_uuid': res.get('message_uuid') or it.get('msg_uuid') or ''},
                'pending': pend}
    return {'ok': False, 'error': res.get('error') or res.get('code') or '投递失败', 'pending': pend}


def _pending_init():
    with PENDING_LOCK:
        _pending_load_locked()
        has = any(PENDING.values())
    if has:
        _ensure_pending_loop()


def _ensure_pending_loop():
    global _PENDING_STARTED
    with _PENDING_START_LOCK:
        if _PENDING_STARTED:
            return
        _PENDING_STARTED = True

    def loop():
        while True:
            try:
                _pending_flush_tick()
            except Exception as e:
                _log_err('pending_queue loop', e)
            time.sleep(0.25)

    threading.Thread(target=loop, daemon=True).start()


def _recent_send_get(cmid):
    if not cmid:
        return None
    with _RECENT_LOCK:
        e = _RECENT_SEND_IDS.get(cmid)
        if e and time.time() - e.get('ts', 0) <= 600:
            return dict(e.get('result') or {})
        if e:
            _RECENT_SEND_IDS.pop(cmid, None)
    return None


def _recent_send_put(cmid, res):
    if not cmid or not isinstance(res, dict):
        return
    with _RECENT_LOCK:
        _RECENT_SEND_IDS[cmid] = {'ts': time.time(),
                                  'result': {k: v for k, v in res.items() if k != 'duplicate'}}
        while len(_RECENT_SEND_IDS) > 500:
            try:
                _RECENT_SEND_IDS.pop(next(iter(_RECENT_SEND_IDS)))
            except Exception:
                break


def send_to_session(sid, text, pid=None, images=None, client_msg_id=None):
    if not isinstance(text, str):
        return {'ok': False, 'error': '消息文本类型不合法'}
    sid = str(sid or '')
    text = text.strip()
    imgs = _clean_images(images)
    if not text and not imgs:
        return {'ok': False, 'error': '消息为空'}
    if not sid:
        return {'ok': False, 'error': '缺少目标窗口'}
    cmid = str(client_msg_id or '').strip()
    if not _CMID_RE.match(cmid):
        cmid = ''
    if cmid:
        prev = _recent_send_get(cmid)
        if prev is not None:
            prev['duplicate'] = True
            return prev
    minfo = _managed_lookup(sid)
    recs = _live_records_for_sid(sid)
    cand_pids = set()
    if minfo and minfo.get('pid') is not None:
        cand_pids.add(str(minfo.get('pid')))
    for r in recs:
        cand_pids.add(str(r.get('pid')))
    pid_s = '' if pid in (None, '') else str(pid)
    target_pid = ''
    target_managed = False
    if pid_s:
        if minfo is not None and str(minfo.get('pid')) == pid_s:
            target_pid = pid_s
            target_managed = True
        else:
            recs2 = [r for r in recs if str(r.get('pid')) == pid_s]
            if not recs2:
                return {'ok': False, 'code': 'target_mismatch', 'error': '目标窗口进程与当前选中的窗口不一致，已取消发送'}
            if imgs:
                return {'ok': False, 'code': 'images_text_only', 'error': '外部终端窗口的跨会话消息只支持文字；图片请发给视图内窗口'}
            if _cross_session_mode() != 'accept':
                return {'ok': False, 'code': 'needs_cross_session_setting',
                        'error': '需要先在设置里允许跨会话消息自动投递'}
            target_pid = pid_s
    else:
        if minfo is not None and len(cand_pids) <= 1:
            target_pid = str(minfo.get('pid')) if minfo.get('pid') is not None else ''
            target_managed = True
        elif len(cand_pids) > 1:
            return {'ok': False, 'code': 'ambiguous',
                    'error': '该会话有多个运行中的窗口进程，无法确定发送对象；请从左侧选择具体窗口后重试'}
        elif not recs:
            return {'ok': False, 'code': 'not_running', 'error': '该会话窗口未在运行'}
        else:
            if imgs:
                return {'ok': False, 'code': 'images_text_only', 'error': '外部终端窗口的跨会话消息只支持文字；图片请发给视图内窗口'}
            if _cross_session_mode() != 'accept':
                return {'ok': False, 'code': 'needs_cross_session_setting',
                        'error': '需要先在设置里允许跨会话消息自动投递'}
            target_pid = str(recs[0].get('pid'))
    key = _pending_key(sid, target_pid)
    # 重复提交（同 client_msg_id）：若还在队列里，直接返回原项，不重复入队
    with PENDING_LOCK:
        _pending_load_locked()
        cur_items = PENDING.get(key) or []
        dup = next((x for x in cur_items if cmid and x.get('id') == cmid), None)
    if dup is not None:
        pub = _pending_list_pub(key)
        out = {'ok': True, 'queued': True, 'item_id': dup['id'], 'pending': pub,
               'pending_count': len(pub), 'duplicate': True}
        if dup.get('msg_uuid'):
            out['message_uuid'] = dup['msg_uuid']
        _recent_send_put(cmid, out)
        return out
    msg_uuid = str(uuid.uuid4()) if target_managed else ''
    item_id = cmid or uuid.uuid4().hex
    # 正在处理或已有堆积 → 先入队，等窗口空闲自动投递；期间按 Esc 可统一收回输入框
    if _pending_has(key) or _window_busy(sid, target_pid):
        item = _pending_enqueue(key, text, imgs, msg_uuid=msg_uuid, item_id=item_id)
        pub = _pending_list_pub(key)
        out = {'ok': True, 'queued': True, 'item_id': item['id'], 'pending': pub, 'pending_count': len(pub)}
        if msg_uuid:
            out['message_uuid'] = msg_uuid
        _recent_send_put(cmid, out)
        return out
    res = _deliver_now(sid, target_pid, text, imgs or None, msg_uuid=(msg_uuid or None))
    if isinstance(res, dict) and res.get('ok'):
        res = dict(res)
        res['queued'] = False
        res['item_id'] = item_id
        if msg_uuid:
            res['message_uuid'] = res.get('message_uuid') or msg_uuid
        _recent_send_put(cmid, res)
    return res


def _close_external(sid, pid=None):
    """关闭外部 CLI 窗口：复核 pid + 启动时间 + 命令行后发 SIGTERM，确认退出才算成功（会话转录保留）。"""
    recs = _live_records_for_sid(sid)
    pid_s = '' if pid in (None, '') else str(pid)
    if pid_s:
        recs = [r for r in recs if str(r.get('pid')) == pid_s]
    if len(recs) > 1:
        return {'ok': False, 'code': 'ambiguous', 'error': '该会话有多个运行中的窗口进程，请从左侧选择具体窗口后重试'}
    if not recs:
        return {'ok': False, 'code': 'not_found', 'error': '窗口不存在或不在运行'}
    if not pid_s:
        return {'ok': False, 'code': 'pid_required', 'error': '关闭外部窗口必须明确指定窗口 PID（请从左侧窗口菜单重试）'}
    rec = recs[0]
    err = _verify_external_pid(rec, sid, pid_s)
    if err:
        return {'ok': False, 'code': 'identity_mismatch', 'error': '已拒绝关闭外部窗口：' + err}
    tpid = int(rec.get('pid'))
    try:
        os.kill(tpid, signal.SIGTERM)
    except Exception as e:
        return {'ok': False, 'code': 'close_failed', 'error': f'结束外部窗口进程失败：{e}'}
    alive = True
    for _ in range(30):
        if not _pid_alive(tpid):
            alive = False
            break
        time.sleep(0.1)
    if alive:
        return {'ok': False, 'code': 'close_failed', 'error': '外部窗口进程未在限定时间内退出'}
    return {'ok': True, 'external': True}


def close_session(sid, pid=None):
    info = _managed_lookup(sid)
    if not info:
        ts = _term_get(str(sid or ''))
        if ts is not None:
            if pid not in (None, '') and str(ts.pid) != str(pid):
                return {'ok': False, 'code': 'target_mismatch', 'error': '目标窗口进程与当前选中的窗口不一致，已取消'}
            if ts.closed:
                with MANAGED_LOCK:
                    MANAGED.pop(sid, None)
                return {'ok': True, 'term': True}
        return _close_external(sid, pid)
    if pid not in (None, '') and str(info.get('pid')) != str(pid):
        return {'ok': False, 'code': 'target_mismatch', 'error': '目标窗口进程与当前选中的窗口不一致，已取消'}
    r = _reap_proc(info.get('proc'))
    if not r.get('ok'):
        return {'ok': False, 'code': 'close_failed', 'error': f'旧窗口未能确认退出：{r.get("error")}'}
    with MANAGED_LOCK:
        MANAGED.pop(sid, None)
    return {'ok': True}


def interrupt_session(sid, pid=None):
    """停止当前正在执行的工作：托管窗口发 stream-json interrupt 控制请求（不杀进程）；外部 CLI 窗口发 SIGINT。"""
    sid = str(sid or '')
    if not sid:
        return {'ok': False, 'error': '缺少目标窗口'}
    pid_s = '' if pid in (None, '') else str(pid)
    info = _managed_lookup(sid)
    if info is not None:
        if pid_s and str(info.get('pid')) != pid_s:
            return {'ok': False, 'code': 'target_mismatch', 'error': '目标窗口进程与当前选中的窗口不一致，已取消'}
        if info.get('term'):
            ts = info.get('term_obj')
            if ts is not None and ts.write(b'\x03'):
                return {'ok': True, 'via': 'pty-ctrl-c'}
            return {'ok': False, 'code': 'interrupt_failed', 'error': '发送 Ctrl+C 失败'}
        proc = info.get('proc')
        try:
            req_id = 'int-' + uuid.uuid4().hex[:12]
            payload = {'type': 'control_request', 'request_id': req_id,
                       'request': {'subtype': 'interrupt'}}
            proc.stdin.write(json.dumps(payload) + '\n')
            proc.stdin.flush()
        except Exception as e:
            return {'ok': False, 'code': 'interrupt_failed', 'error': f'发送停止请求失败：{e}'}
        return {'ok': True, 'via': 'control_request', 'request_id': req_id}
    recs = _live_records_for_sid(sid)
    if pid_s:
        recs = [r for r in recs if str(r.get('pid')) == pid_s]
    if len(recs) > 1:
        return {'ok': False, 'code': 'ambiguous', 'error': '该会话有多个运行中的窗口进程，请从左侧选择具体窗口后重试'}
    if not recs:
        return {'ok': False, 'code': 'not_running', 'error': '窗口进程不在运行，没有正在执行的工作'}
    if not pid_s:
        return {'ok': False, 'code': 'pid_required', 'error': '停止外部窗口必须明确指定窗口 PID（请从左侧窗口菜单重试）'}
    rec = recs[0]
    err = _verify_external_pid(rec, sid, pid_s)
    if err:
        return {'ok': False, 'code': 'identity_mismatch', 'error': '已拒绝向外部窗口发送停止信号：' + err}
    try:
        os.kill(int(rec.get('pid')), signal.SIGINT)
    except Exception as e:
        return {'ok': False, 'code': 'interrupt_failed', 'error': f'向外部窗口发送停止信号失败：{e}'}
    return {'ok': True, 'via': 'signal'}

# ---- MCP ----
_GH_TOKEN_CACHE = [None]


def _github_token():
    """可选 GitHub Token：env / 配置文件 / 已登录的 gh CLI（只在本机内存使用，不返回给前端）。"""
    if _GH_TOKEN_CACHE[0] is not None:
        return _GH_TOKEN_CACHE[0]
    tok = ''
    for k in ('GITHUB_TOKEN', 'GH_TOKEN'):
        v = str(os.environ.get(k) or '').strip()
        if v:
            tok = v
            break
    if not tok:
        tf = HOME / '.config' / 'claude-local-view' / 'github_token'
        try:
            if tf.is_file():
                tok = tf.read_text(encoding='utf-8').strip().splitlines()[0].strip()
        except Exception:
            pass
    if not tok:
        cands = []
        w = shutil.which('gh')
        if w:
            cands.append(w)
        for x in ('/opt/homebrew/bin/gh', '/usr/local/bin/gh'):
            if x not in cands and os.path.isfile(x):
                cands.append(x)
        for exe in cands:
            try:
                r = subprocess.run([exe, 'auth', 'token'], capture_output=True, text=True, timeout=3)
                t = (r.stdout or '').strip().splitlines()
                if r.returncode == 0 and t and t[0].strip():
                    tok = t[0].strip()
                    break
            except Exception:
                continue
    _GH_TOKEN_CACHE[0] = tok
    return tok


def _github_get_json(url, timeout=8):
    import urllib.request
    import urllib.error
    import ssl
    headers = {'User-Agent': 'claude-helm', 'Accept': 'application/vnd.github+json'}
    tok = _github_token()
    if tok:
        headers['Authorization'] = 'Bearer ' + tok
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except Exception:
        pass
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        rem = ''
        try:
            rem = str(e.headers.get('X-RateLimit-Remaining') or '')
        except Exception:
            pass
        if e.code in (403, 429):
            if rem == '0':
                raise RuntimeError('GitHub API 限流（403，当前未登录额度已用尽）：请稍后重试，或把 GitHub Token 写入 ~/.config/claude-local-view/github_token')
            raise RuntimeError(f'GitHub API 限流/拒绝访问（HTTP {e.code}）：请稍后重试')
        raise RuntimeError(f'GitHub API HTTP {e.code}')


def _mcp_desc_cache_load():
    try:
        d = json.loads(MCP_DESC_CACHE.read_text(encoding='utf-8'))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _mcp_desc_cache_save(d):
    try:
        MCP_DESC_CACHE.parent.mkdir(parents=True, exist_ok=True)
        MCP_DESC_CACHE.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding='utf-8')
    except Exception:
        pass


def _mcp_query_for(s):
    for a in (s.get('args') or []):
        a = str(a or '').strip()
        if not a or a.startswith('-'):
            continue
        base = a.split('/')[-1].split('@')[0]
        if len(base) < 3 or base in ('mcp', 'server'):
            continue
        return base
    return (s.get('name') or '') + ' mcp'


def _mcp_builtin_for(s):
    nm = (s.get('name') or '').lower()
    if nm in MCP_BUILTIN_DESC:
        return MCP_BUILTIN_DESC[nm]
    hay = (nm + ' ' + ' '.join(str(a) for a in (s.get('args') or [])) + ' ' + str(s.get('command') or '')).lower()
    for k, v in MCP_BUILTIN_DESC.items():
        if k in hay:
            return v
    return ''


def _mcp_read_servers():
    cjf = HOME / '.claude.json'
    if not cjf.is_file():
        return {}, {}, None
    try:
        cj = json.loads(cjf.read_text(encoding='utf-8'))
    except Exception as e:
        return None, None, f'读不到 ~/.claude.json: {e}'
    if not isinstance(cj, dict):
        return {}, {}, None
    proj = (cj.get('projects') or {}).get(str(HOME)) or {}
    servers = {}
    for name, cfg in (cj.get('mcpServers') or {}).items():
        if not isinstance(cfg, dict):
            continue
        servers[name] = {'name': name, 'scope': 'user', 'type': cfg.get('type') or ('stdio' if cfg.get('command') else 'http'),
                         'command': cfg.get('command') or '', 'args': cfg.get('args') or [],
                         'url': cfg.get('url') or '', 'disabled': False}
    for name, cfg in (proj.get('mcpServers') or {}).items():
        if isinstance(cfg, dict) and name not in servers:
            servers[name] = {'name': name, 'scope': 'project', 'type': cfg.get('type') or ('stdio' if cfg.get('command') else 'http'),
                             'command': cfg.get('command') or '', 'args': cfg.get('args') or [],
                             'url': cfg.get('url') or '', 'disabled': False}
    return cj, servers, None


def _mcp_list():
    cj, servers, err = _mcp_read_servers()
    if err:
        return {'servers': [], 'error': err}
    proj = (cj.get('projects') or {}).get(str(HOME)) or {}
    disabled = set(proj.get('disabledMcpjsonServers') or [])
    psout = ''
    try:
        psout = subprocess.run(['ps', '-axo', 'command'], capture_output=True, text=True, timeout=4).stdout
    except Exception:
        pass
    cache = _mcp_desc_cache_load()
    for s in servers.values():
        toks = []
        for a in s.get('args') or []:
            a = str(a)
            if a.startswith('-') or len(a) < 4:
                continue
            toks.append(a.replace('@latest', ''))
            base = a.split('/')[-1].replace('@latest', '')
            if base:
                toks.append(base)
        if s.get('command'):
            toks.append(str(s.get('command')))
        hit = any(t and t in psout for t in toks)
        s['running'] = bool(hit)
        s['disabled'] = s['name'] in disabled
        s['active'] = s['running'] and not s['disabled']
        q = _mcp_query_for(s)
        builtin = _mcp_builtin_for(s)
        gh = (cache.get(q) or {})
        desc = builtin or str(gh.get('description') or '')
        src = ('内置' + (' + GitHub' if gh.get('repo') else '')) if builtin else ('GitHub' if gh.get('description') else '')
        s['desc'] = desc
        s['desc_source'] = src
        s['repo'] = gh.get('repo') or ''
        s['query'] = q
    out = sorted(servers.values(), key=lambda x: (not x.get('running'), x['name']))
    return {'servers': out, 'count': len(out), 'running': sum(1 for x in out if x.get('running')), 'ts': time.time()}


def _mcp_refresh():
    cj, servers, err = _mcp_read_servers()
    if err:
        return {'ok': False, 'error': err}
    cache = _mcp_desc_cache_load()
    results = []

    def lookup(name, q):
        try:
            import urllib.parse
            cached = cache.get(q) or {}
            repo = str(cached.get('repo') or '').strip()
            if repo:
                d = _github_get_json('https://api.github.com/repos/' + repo, timeout=8)
                cache[q] = {'description': d.get('description') or '', 'repo': d.get('full_name') or repo,
                            'url': d.get('html_url') or cached.get('url') or '', 'ts': time.time()}
                results.append({'name': name, 'ok': True, 'repo': cache[q]['repo'], 'desc': cache[q]['description']})
                return
            url = 'https://api.github.com/search/repositories?per_page=1&q=' + urllib.parse.quote(q)
            d = _github_get_json(url, timeout=8)
            items = d.get('items') or []
            if items:
                it = items[0]
                cache[q] = {'description': it.get('description') or '', 'repo': it.get('full_name') or '',
                            'url': it.get('html_url') or '', 'ts': time.time()}
                results.append({'name': name, 'ok': True, 'repo': cache[q]['repo'], 'desc': cache[q]['description']})
            else:
                results.append({'name': name, 'ok': False, 'error': 'GitHub 无结果'})
        except Exception as e:
            results.append({'name': name, 'ok': False, 'error': str(e)[:180]})

    threads = []
    for s in servers.values():
        q = _mcp_query_for(s)
        t = threading.Thread(target=lookup, args=(s['name'], q))
        t.start()
        threads.append(t)
    for t in threads:
        t.join(timeout=8)
    _mcp_desc_cache_save(cache)
    return {'ok': True, 'results': results, 'ts': time.time()}


def _mcp_add(d):
    name = str(d.get('name') or '').strip()
    cmd = str(d.get('command') or '').strip()
    if not re.fullmatch(r'[A-Za-z0-9._-]{1,40}', name or ''):
        return {'ok': False, 'error': '名称只能包含字母数字._-（1-40 字符）'}
    if not cmd:
        return {'ok': False, 'error': '命令不能为空'}
    args_raw = d.get('args')
    if isinstance(args_raw, str):
        try:
            args = shlex.split(args_raw)
        except Exception:
            args = args_raw.split()
    elif isinstance(args_raw, list):
        args = [str(x) for x in args_raw]
    else:
        args = []
    cjf = HOME / '.claude.json'
    cj = {}
    if cjf.is_file():
        try:
            cj = json.loads(cjf.read_text(encoding='utf-8'))
        except Exception as e:
            return {'ok': False, 'error': f'读不到 ~/.claude.json: {e}'}
        if not isinstance(cj, dict):
            cj = {}
    mcp = cj.setdefault('mcpServers', {})
    existed = name in mcp
    mcp[name] = {'type': 'stdio', 'command': cmd, 'args': args, 'env': (mcp.get(name) or {}).get('env') or {}}
    backup = ''
    try:
        if cjf.is_file():
            bdir = HOME / '.claude' / f'snapshot-{time.strftime("%Y%m%d-%H%M%S")}-mcp-add'
            bdir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(cjf), str(bdir / 'claude.json'))
            backup = str(bdir / 'claude.json')
    except Exception:
        pass
    try:
        (HOME / '.claude.json').write_text(json.dumps(cj, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    except Exception as e:
        return {'ok': False, 'error': f'写入失败: {e}'}
    return {'ok': True, 'name': name, 'updated': existed, 'backup': backup}


# ---- MCP 推荐目录（精选已知来源；GitHub 元数据 24h 缓存） ----
MCP_RECOMMENDED = [
    {'id': 'memory', 'name': 'memory', 'title': '记忆知识图谱',
     'desc': '官方 MCP：保存跨会话的实体与关系知识图谱，让 Claude 记住项目事实与偏好。',
     'repo': 'modelcontextprotocol/servers', 'package': '@modelcontextprotocol/server-memory',
     'command': 'npx', 'args': ['-y', '@modelcontextprotocol/server-memory']},
    {'id': 'sequential-thinking', 'name': 'sequential-thinking', 'title': '分步推理',
     'desc': '官方 MCP：提供可修订的分步思考工具，适合拆解复杂问题与方案检查。',
     'repo': 'modelcontextprotocol/servers', 'package': '@modelcontextprotocol/server-sequential-thinking',
     'command': 'npx', 'args': ['-y', '@modelcontextprotocol/server-sequential-thinking']},
    {'id': 'filesystem', 'name': 'filesystem', 'title': '文件系统',
     'desc': '官方 MCP：在授权目录内读写、检索文件；默认授权主目录 ~（可在 ~/.claude.json 改路径）。',
     'repo': 'modelcontextprotocol/servers', 'package': '@modelcontextprotocol/server-filesystem',
     'command': 'npx', 'args': ['-y', '@modelcontextprotocol/server-filesystem'], 'dir_arg': True},
    {'id': 'fetch', 'name': 'fetch', 'title': '网页抓取',
     'desc': '官方 MCP：抓取网页并转成 Markdown 文本，便于阅读文档与资料。',
     'repo': 'modelcontextprotocol/servers', 'package': 'mcp-server-fetch',
     'command': 'uvx', 'args': ['mcp-server-fetch']},
    {'id': 'time', 'name': 'time', 'title': '时间与时区',
     'desc': '官方 MCP：查询当前时间与不同时区换算，避免日期计算出错。',
     'repo': 'modelcontextprotocol/servers', 'package': 'mcp-server-time',
     'command': 'uvx', 'args': ['mcp-server-time']},
    {'id': 'playwright', 'name': 'playwright', 'title': 'Playwright 浏览器自动化',
     'desc': '微软官方 MCP：打开网页、点击、填表、截图与页面分析（无头模式）。',
     'repo': 'microsoft/playwright-mcp', 'package': '@playwright/mcp',
     'command': 'npx', 'args': ['-y', '@playwright/mcp@latest', '--headless']},
    {'id': 'context7', 'name': 'context7', 'title': 'Context7 文档检索',
     'desc': 'Upstash 出品：按库名检索最新官方文档片段，减少过时 API 写法。',
     'repo': 'upstash/context7', 'package': '@upstash/context7-mcp',
     'command': 'npx', 'args': ['-y', '@upstash/context7-mcp']},
    {'id': 'chrome-devtools', 'name': 'chrome-devtools', 'title': 'Chrome DevTools',
     'desc': 'Google 官方 MCP：控制 Chrome 做性能追踪、DOM/网络检查与页面调试。',
     'repo': 'ChromeDevTools/chrome-devtools-mcp', 'package': 'chrome-devtools-mcp',
     'command': 'npx', 'args': ['-y', 'chrome-devtools-mcp@latest']},
    {'id': 'arxiv', 'name': 'arxiv', 'title': 'arXiv 论文检索',
     'desc': '按关键词检索、下载并读取 arXiv 论文，适合查文献。',
     'repo': 'blazickjp/arxiv-mcp-server', 'package': 'arxiv-mcp-server',
     'command': 'uvx', 'args': ['arxiv-mcp-server']},
]


def _mcp_catalog_cache_load():
    try:
        d = json.loads(MCP_CATALOG_CACHE.read_text(encoding='utf-8'))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _mcp_catalog_cache_save(d):
    try:
        MCP_CATALOG_CACHE.parent.mkdir(parents=True, exist_ok=True)
        MCP_CATALOG_CACHE.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding='utf-8')
    except Exception:
        pass


def _mcp_catalog_gh(force=False):
    cache = _mcp_catalog_cache_load()
    now = time.time()
    repos = sorted({e['repo'] for e in MCP_RECOMMENDED})
    fresh = all(isinstance(cache.get(r), dict) and (now - float(cache[r].get('ts') or 0) < 86400) for r in repos)
    if fresh and not force:
        return cache, '', False
    errors = []

    def fetch(repo):
        try:
            d = _github_get_json('https://api.github.com/repos/' + repo, timeout=8)
            cache[repo] = {
                'stars': d.get('stargazers_count'),
                'description': d.get('description') or '',
                'pushed_at': d.get('pushed_at') or '',
                'archived': bool(d.get('archived')),
                'html_url': d.get('html_url') or ('https://github.com/' + repo),
                'ts': now,
            }
        except Exception as e:
            errors.append(repo + ': ' + str(e)[:140])

    threads = []
    for repo in repos:
        t = threading.Thread(target=fetch, args=(repo,))
        t.start()
        threads.append(t)
    for t in threads:
        t.join(timeout=9)
    _mcp_catalog_cache_save(cache)
    return cache, '；'.join(errors), True


def _mcp_catalog_state(force=False):
    cache, gh_error, refreshed = _mcp_catalog_gh(force=force)
    cj, servers, err = _mcp_read_servers()
    servers = servers or {}
    blobs = []
    for nm, cfg in servers.items():
        blob = (str(nm) + ' ' + str(cfg.get('command') or '') + ' ' + ' '.join(str(a) for a in (cfg.get('args') or []))).lower()
        blobs.append((nm, blob))
    items = []
    for e in MCP_RECOMMENDED:
        meta = cache.get(e['repo']) if isinstance(cache.get(e['repo']), dict) else {}
        pkg = e['package'].lower()
        installed_as = ''
        for nm, blob in blobs:
            if pkg in blob:
                installed_as = nm
                break
        args = list(e['args']) + (['~'] if e.get('dir_arg') else [])
        items.append({
            'id': e['id'], 'name': e['name'], 'title': e['title'], 'desc': e['desc'],
            'repo': e['repo'], 'package': e['package'], 'command': e['command'], 'args': args,
            'repo_url': meta.get('html_url') or ('https://github.com/' + e['repo']),
            'stars': meta.get('stars'), 'gh_desc': meta.get('description') or '',
            'pushed_at': meta.get('pushed_at') or '', 'archived': bool(meta.get('archived')),
            'gh_ts': meta.get('ts'),
            'installed': bool(installed_as), 'installed_as': installed_as,
            'name_conflict': (e['name'] in servers and not installed_as),
        })
    ts_list = [float(i['gh_ts']) for i in items if i.get('gh_ts')]
    return {'ok': True, 'items': items, 'refreshed': refreshed, 'gh_error': gh_error,
            'gh_checked_at': max(ts_list) if ts_list else None,
            'servers_error': err or '', 'ts': time.time()}


def _mcp_add_catalog(d):
    cid = str(d.get('id') or '').strip()
    e = next((x for x in MCP_RECOMMENDED if x['id'] == cid), None)
    if not e:
        return {'ok': False, 'error': '未知的推荐 MCP'}
    cj, servers, err = _mcp_read_servers()
    if err:
        return {'ok': False, 'error': err}
    pkg = e['package'].lower()
    for nm, cfg in (servers or {}).items():
        blob = (str(nm) + ' ' + str(cfg.get('command') or '') + ' ' + ' '.join(str(a) for a in (cfg.get('args') or []))).lower()
        if pkg in blob:
            return {'ok': True, 'already': True, 'name': nm, 'id': cid}
    if e['name'] in (servers or {}):
        return {'ok': False, 'error': f'已存在同名 MCP（{e["name"]}），但与推荐项不同，请先处理同名项'}
    args = list(e['args']) + ([str(HOME)] if e.get('dir_arg') else [])
    res = _mcp_add({'name': e['name'], 'command': e['command'], 'args': args})
    if res.get('ok'):
        res['id'] = cid
    return res


# ---- 记忆 ----
def _memory_dir():
    d = MEMORY_DIR
    if (d / 'MEMORY.md').is_file() or d.is_dir():
        return d
    for cand in PROJECTS.glob('*/memory'):
        if (cand / 'MEMORY.md').is_file():
            return cand
    return d


def _memory_index():
    d = _memory_dir()
    items = []
    if d.is_dir():
        for f in sorted(d.glob('*.md')):
            if f.name == 'MEMORY.md':
                continue
            try:
                st = f.stat()
                text = f.read_text(encoding='utf-8', errors='ignore')[:5000]
            except OSError:
                continue
            name, desc, typ = f.stem, '', ''
            body = text
            m = re.match(r'^---\s*\n(.*?)\n---\s*\n?(.*)$', text, re.S)
            if m:
                fm, body = m.group(1), m.group(2)
                nm = re.search(r'^name:\s*(.+)$', fm, re.M)
                ds = re.search(r'^description:\s*(.+)$', fm, re.M)
                tp = re.search(r'type:\s*(\w+)', fm)
                if nm:
                    name = nm.group(1).strip().strip('"\'')
                if ds:
                    desc = ds.group(1).strip().strip('"\'')
                if tp:
                    typ = tp.group(1)
            items.append({'file': f.name, 'name': name, 'description': desc, 'type': typ,
                          'mtime': st.st_mtime, 'size': st.st_size, 'preview': body.strip()[:260]})
    items.sort(key=lambda x: x['mtime'], reverse=True)
    idx = ''
    idxp = d / 'MEMORY.md'
    if idxp.is_file():
        idx = idxp.read_text(encoding='utf-8', errors='ignore')[:20000]
    skills = _skills_index()
    return {'dir': str(d), 'index': idx, 'items': items, 'count': len(items), 'skills': skills, 'skill_count': len(skills), 'ts': time.time()}


def _memory_item(fname):
    if not re.fullmatch(r'[A-Za-z0-9._-]+\.md', fname or '') or '..' in fname:
        return {'error': 'bad name'}
    f = _memory_dir() / fname
    if not f.is_file():
        return {'error': 'not found'}
    try:
        st = f.stat()
        return {'file': fname, 'path': str(f), 'size': st.st_size, 'mtime': st.st_mtime,
                'content': f.read_text(encoding='utf-8', errors='ignore')[:20000]}
    except OSError as e:
        return {'error': str(e)}


# ---- 定时任务 ----
def _extract_refs(text):
    refs = []
    for m in re.finditer(r'(?:~/|/Users/|/Desktop/|/tmp/|/private/tmp/)[^\s`"\'()（）,，。;；]+?\.(?:md|py|sh|json|txt)', text or ''):
        raw = m.group(0).rstrip('.,;:')
        ep = os.path.expanduser(raw)
        if any(x['path'] == ep for x in refs):
            continue
        r = {'raw': raw, 'path': ep, 'exists': os.path.isfile(ep)}
        if r['exists']:
            try:
                st = os.stat(ep)
                r['size'] = st.st_size
                r['mtime'] = st.st_mtime
            except OSError:
                pass
        refs.append(r)
    return refs


def _skill_frontmatter(text):
    name, desc = '', ''
    m = re.match(r'^---\s*\n(.*?)\n---\s*\n?(.*)$', text or '', re.S)
    body = text or ''
    if m:
        fm, body = m.group(1), m.group(2)
        nm = re.search(r'^name:\s*(.+)$', fm, re.M)
        ds = re.search(r'^description:\s*(.+)$', fm, re.M)
        if nm:
            name = nm.group(1).strip().strip('"\'')
        if ds:
            desc = ds.group(1).strip().strip('"\'')
    return name, desc, body


def _skills_index():
    out = []
    if SKILLS_DIR.is_dir():
        for d in sorted(SKILLS_DIR.iterdir()):
            f = d / 'SKILL.md'
            if not (d.is_dir() and f.is_file()):
                continue
            try:
                st = f.stat()
                text = f.read_text(encoding='utf-8', errors='ignore')[:4000]
            except OSError:
                continue
            nm, ds, body = _skill_frontmatter(text)
            out.append({'name': nm or d.name, 'dir': d.name, 'description': ds,
                        'preview': re.sub(r'\s+', ' ', body).strip()[:260],
                        'mtime': st.st_mtime, 'size': st.st_size})
    return out


def _skill_item(name):
    if not re.fullmatch(r'[A-Za-z0-9._-]+', name or '') or '..' in name:
        return {'error': 'bad name'}
    f = SKILLS_DIR / name / 'SKILL.md'
    if not f.is_file():
        return {'error': 'not found'}
    try:
        st = f.stat()
        return {'name': name, 'file': str(f), 'size': st.st_size, 'mtime': st.st_mtime,
                'content': f.read_text(encoding='utf-8', errors='ignore')[:20000]}
    except OSError as e:
        return {'error': str(e)}


# ---- 首次使用初始化（未安装 Claude Code CLI 时引导自动安装 + 配置）----
ONBOARD_LOCK = threading.Lock()
ONBOARD_STEPS = ['检查环境', '安装前置组件', '安装 Claude Code CLI', '自动配置', '填写 API 与供应商']
ONBOARD_JOB = {'id': '', 'status': 'idle', 'progress': 0, 'step_index': 0, 'step': '', 'logs': [],
               'error': '', 'started': 0, 'finished': 0}


def _cli_detect():
    b = _find_claude_bin()
    ok = bool(b and (os.path.isfile(b) or shutil.which(b)))
    ver = ''
    if ok:
        try:
            r = subprocess.run([b, '--version'], capture_output=True, text=True, timeout=8)
            lines = (r.stdout or r.stderr or '').strip().splitlines()
            ver = lines[0][:80] if lines else ''
        except Exception:
            pass
    return {'found': ok, 'bin': b if ok else '', 'version': ver}


def _cmd_ver(cmd):
    path = shutil.which(cmd) or ''
    ver = ''
    if path:
        try:
            r = subprocess.run([path, '--version'], capture_output=True, text=True, timeout=6)
            lines = (r.stdout or r.stderr or '').strip().splitlines()
            ver = lines[0][:80] if lines else ''
        except Exception:
            pass
    names = {'git': 'Git', 'node': 'Node.js', 'npm': 'npm', 'brew': 'Homebrew'}
    return {'id': cmd, 'name': names.get(cmd, cmd), 'installed': bool(path), 'path': path, 'version': ver}


# ---- Claude Code CLI 版本检测与更新（Contact me 页）----
CLI_LATEST_URL = 'https://registry.npmjs.org/@anthropic-ai/claude-code/latest'
CLI_VER_TTL = 6 * 3600          # 最新版本号缓存 6 小时
CLI_INSTALLED_TTL = 60          # 本机版本号缓存 60 秒
CLI_UPDATE_TIMEOUT = 180
_CLI_VER_LOCK = threading.Lock()
_CLI_VER_CACHE = {'installed': '', 'installed_ts': 0.0, 'latest': '', 'latest_ts': 0.0}
_CLI_UPDATE_LOCK = threading.Lock()


def _semver_tuple(v):
    m = re.search(r'(\d+)\.(\d+)\.(\d+)', str(v or ''))
    if not m:
        return None
    return tuple(int(x) for x in m.groups())


def _cli_installed_version(force=False):
    now = time.time()
    with _CLI_VER_LOCK:
        if not force and _CLI_VER_CACHE.get('installed') and now - _CLI_VER_CACHE.get('installed_ts', 0.0) < CLI_INSTALLED_TTL:
            return _CLI_VER_CACHE['installed']
    ver = _cli_detect().get('version') or ''
    with _CLI_VER_LOCK:
        _CLI_VER_CACHE['installed'] = ver
        _CLI_VER_CACHE['installed_ts'] = now
    return ver


def _cli_latest_version(force=False):
    """从 npm registry 取 Claude Code 最新版本号；失败时返回上次缓存（若有）。"""
    now = time.time()
    with _CLI_VER_LOCK:
        cached = _CLI_VER_CACHE.get('latest') or ''
        if not force and cached and now - _CLI_VER_CACHE.get('latest_ts', 0.0) < CLI_VER_TTL:
            return cached, ''
    ver, err = '', ''
    try:
        import urllib.request
        import ssl
        ctx = ssl.create_default_context()
        try:
            import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except Exception:
            pass
        req = urllib.request.Request(CLI_LATEST_URL, headers={'User-Agent': 'claude-helm', 'Accept': 'application/json'})
        with urllib.request.urlopen(req, timeout=8, context=ctx) as r:
            d = json.loads(r.read().decode('utf-8', 'replace'))
        ver = str((d or {}).get('version') or '').strip()
        if _semver_tuple(ver) is None:
            ver, err = '', '版本号解析失败'
    except Exception as e:
        err = f'联网检查失败：{e}'
    with _CLI_VER_LOCK:
        if ver:
            _CLI_VER_CACHE['latest'] = ver
            _CLI_VER_CACHE['latest_ts'] = now
            return ver, ''
        old = _CLI_VER_CACHE.get('latest') or ''
    if old:
        return old, err
    return '', err


def _cli_version_state(force=False):
    b = _find_claude_bin()
    found = bool(b and (os.path.isfile(b) or shutil.which(b)))
    inst = _cli_installed_version(force=force) if found else ''
    latest, err = _cli_latest_version(force=force) if found else ('', '')
    inst_v, latest_v = _semver_tuple(inst), _semver_tuple(latest)
    return {
        'ok': found, 'found': found, 'bin': b if found else '',
        'installed': inst, 'installed_version': '.'.join(map(str, inst_v)) if inst_v else '',
        'latest': latest, 'latest_version': '.'.join(map(str, latest_v)) if latest_v else '',
        'has_update': bool(inst_v and latest_v and latest_v > inst_v),
        'error': ('' if found else '未检测到 Claude Code CLI') or err,
        'checked_at': time.time(),
    }


def _cli_update():
    """执行 `claude update` 更新 CLI；全程只允许一个更新任务。"""
    if not _CLI_UPDATE_LOCK.acquire(blocking=False):
        return {'ok': False, 'error': '已有更新正在进行，请稍候'}
    try:
        b = _find_claude_bin()
        if not (b and (os.path.isfile(b) or shutil.which(b))):
            return {'ok': False, 'error': '未检测到 Claude Code CLI'}
        before = _cli_installed_version(force=True)
        try:
            r = subprocess.run([b, 'update'], capture_output=True, text=True, timeout=CLI_UPDATE_TIMEOUT)
        except subprocess.TimeoutExpired:
            return {'ok': False, 'error': f'更新超时（超过 {CLI_UPDATE_TIMEOUT} 秒）', 'before': before}
        except Exception as e:
            return {'ok': False, 'error': f'无法执行更新：{e}', 'before': before}
        out = ((r.stdout or '') + (('\n' + r.stderr) if (r.stderr or '').strip() else '')).strip()
        out = out[-2000:]
        with _CLI_VER_LOCK:
            _CLI_VER_CACHE['installed'] = ''
            _CLI_VER_CACHE['installed_ts'] = 0.0
            _CLI_VER_CACHE['latest_ts'] = 0.0
        after = _cli_installed_version(force=True)
        if r.returncode != 0:
            return {'ok': False, 'error': out or f'更新失败（退出码 {r.returncode}）',
                    'before': before, 'after': after, 'output': out}
        return {'ok': True, 'before': before, 'after': after, 'output': out, 'state': _cli_version_state(force=True)}
    finally:
        _CLI_UPDATE_LOCK.release()


# ---- Claude Helm App 版本检测与自动更新（Contact me 页）----
APP_VERSION_FALLBACK = '1.0.0'
APP_REPO = 'Li-start363/claude-helm'
APP_RELEASES_PAGE = 'https://github.com/Li-start363/claude-helm/releases'
APP_RELEASE_API = os.environ.get('CLAUDE_HELM_RELEASE_API_URL') or (
    'https://api.github.com/repos/Li-start363/claude-helm/releases/latest')
APP_VER_TTL = 6 * 3600
APP_CHECKSUM_TTL = 3600
APP_CONFIRM_TTL = 3600
APP_STAGED_TTL = 24 * 3600
APP_JSON_MAX = 2 * 1024 * 1024
APP_DOWNLOAD_MAX = 512 * 1024 * 1024
APP_DOWNLOAD_TOTAL_TIMEOUT = 300
APP_UPDATE_TIMEOUT = 30
APP_BUNDLE_ID = 'com.li-start363.claude-helm'
APP_UPDATES_DIR = HOME / '.config' / 'claude-local-view' / 'updates'
APP_UPDATE_LOCK = threading.RLock()
APP_UPDATE = {
    'phase': 'idle', 'version': '', 'percent': 0, 'downloaded': 0, 'total': 0,
    'message': '', 'error': '', 'asset_name': '', 'staged_app': '', 'staged_dir': '',
    'started_at': 0.0, 'finished_at': 0.0, 'from': '', 'config_backup': '',
    'confirm_token': '', 'confirm_expires': 0.0, 'sha256': '', 'staged_ts': 0.0,
}
_APP_LOCK = threading.Lock()
_APP_RELEASE_CACHE = {'rel': None, 'ts': 0.0}
_APP_CHECKSUM_CACHE = {}
_APP_UPDATE_THREAD = None

UPDATER_SH = r'''#!/bin/sh
# Claude Helm updater helper. Runs detached; waits for the old App to exit,
# prepares + validates the new .app beside the old one, makes an independent
# backup of the old .app, swaps atomically via helm-swap (renamex_np), launches
# by exact PID, verifies the new server's app_version + app_pid, and rolls back
# on failure. Refuses to touch the installed App if atomic swap is unavailable.
set -u
APP_PID="$1"; SERVER_PID="$2"; APP_PATH="$3"; STAGED_APP="$4"
BACKUP_APP="$5"; LOG="$6"; RESULT="$7"; OLD_VER="$8"; NEW_VER="$9"; STAGED_DIR="${10:-}"; SWAP_TOOL="${11:-}"; HEALTH_PORT="${12:-8765}"
if ! exec >>"$LOG" 2>&1; then exec >/dev/null 2>&1; fi
log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }
write_result() {
  _ok="$1"; _err="$2"; _rb="${3:-none}"
  _tmp="$RESULT.tmp.$$"
  {
    printf 'ok=%s\n' "$_ok"
    printf 'error=%s\n' "$_err"
    printf 'rollback=%s\n' "$_rb"
    printf 'from=%s\n' "$OLD_VER"
    printf 'to=%s\n' "$NEW_VER"
    printf 'ts=%s\n' "$(date +%s)"
    printf 'backup=%s\n' "$BACKUP_APP"
  } > "$_tmp" 2>/dev/null && mv "$_tmp" "$RESULT" 2>/dev/null || true
}
write_txn() {
  _txn="$LOG.txn"
  printf '%s\n' "$1" > "$_txn.tmp.$$" 2>/dev/null && mv "$_txn.tmp.$$" "$_txn" 2>/dev/null || true
}
wait_gone() {
  _pid="$1"; _tries="$2"; _i=0
  [ -z "$_pid" ] && return 0
  while kill -0 "$_pid" 2>/dev/null; do
    _i=$((_i + 1))
    [ "$_i" -ge "$_tries" ] && return 1
    sleep 0.2
  done
  return 0
}
relaunch_old() {
  if [ -d "$APP_PATH" ]; then
    open "$APP_PATH" >/dev/null 2>&1 || true
  fi
}
APP_PARENT="$(dirname "$APP_PATH")"
APP_BASE="$(basename "$APP_PATH")"
SIBLING="$APP_PARENT/.$APP_BASE.helm-new-$$"
cleanup_sibling() { rm -rf "$SIBLING" 2>/dev/null || true; }
health_ok() {
  [ -n "$SWAP_TOOL" ] && [ -x "$SWAP_TOOL" ] || return 1
  "$SWAP_TOOL" health "$HEALTH_PORT" "$NEW_VER" "$NEW_PID" >/dev/null 2>&1
}
kill_pid_exact() {
  _kp="$1"
  [ -n "$_kp" ] || return 0
  kill -TERM "$_kp" 2>/dev/null || true
  if ! wait_gone "$_kp" 10; then
    kill -KILL "$_kp" 2>/dev/null || true
    wait_gone "$_kp" 5 || true
  fi
}
rollback_new() {
  # 只在原子交换成功后调用：此时 APP_PATH=新 App，SIBLING=旧 App。
  kill_pid_exact "$NEW_PID"
  NEW_PID=""
  if [ "$ATOMIC" = "1" ] && [ -n "$SWAP_TOOL" ] && [ -x "$SWAP_TOOL" ] \
     && "$SWAP_TOOL" swap "$APP_PATH" "$SIBLING" >/dev/null 2>&1; then
    # 换回后：APP_PATH=旧 App，SIBLING=失败的新 App
    if verify_app "$APP_PATH" "$OLD_VER"; then
      rm -rf "$SIBLING" 2>/dev/null || true
      return 0
    fi
    log "rollback restored path but old app verification failed"
    return 1
  fi
  log "atomic rollback failed; old backup remains at $BACKUP_APP"
  return 1
}
verify_app() {
  _va="$1"; _vwant="$2"
  [ -d "$_va" ] || return 1
  codesign --verify --deep --strict "$_va" >/dev/null 2>&1 || return 1
  _gv="$(defaults read "$_va/Contents/Info" CFBundleShortVersionString 2>/dev/null || true)"
  _gi="$(defaults read "$_va/Contents/Info" CFBundleIdentifier 2>/dev/null || true)"
  [ "$_gv" = "$_vwant" ] && [ "$_gi" = "com.li-start363.claude-helm" ]
}
log "updater start old=$OLD_VER new=$NEW_VER app_pid=$APP_PID server_pid=$SERVER_PID"
log "app=$APP_PATH staged=$STAGED_APP backup=$BACKUP_APP swap_tool=$SWAP_TOOL"
if [ ! -d "$STAGED_APP" ]; then
  log "staged app missing; abort"
  write_result 0 "staged_missing" none
  relaunch_old
  exit 1
fi
if [ ! -d "$APP_PATH" ]; then
  log "installed app path missing; abort"
  write_result 0 "app_missing" none
  exit 1
fi
if [ -z "$SWAP_TOOL" ] || [ ! -x "$SWAP_TOOL" ]; then
  log "helm-swap missing; refusing non-atomic update"
  write_result 0 "swap_unavailable" none
  relaunch_old
  exit 1
fi
write_txn "phase=waiting_old_exit"
if ! wait_gone "$APP_PID" 50; then
  log "app still alive after 10s; sending TERM"
  kill -TERM "$APP_PID" 2>/dev/null || true
  if ! wait_gone "$APP_PID" 25; then
    log "app still alive after TERM; sending KILL"
    kill -KILL "$APP_PID" 2>/dev/null || true
    wait_gone "$APP_PID" 10 || true
  fi
fi
if ! wait_gone "$APP_PID" 5; then
  log "old app did not exit; abort before modifying files"
  write_result 0 "old_app_not_stopped" none
  exit 1
fi
if ! wait_gone "$SERVER_PID" 25; then
  log "server still alive; sending TERM"
  kill -TERM "$SERVER_PID" 2>/dev/null || true
  if ! wait_gone "$SERVER_PID" 25; then
    kill -KILL "$SERVER_PID" 2>/dev/null || true
    wait_gone "$SERVER_PID" 10 || true
  fi
fi
if ! wait_gone "$SERVER_PID" 5; then
  log "old server did not exit; abort before modifying files"
  write_result 0 "old_server_not_stopped" none
  relaunch_old
  exit 1
fi
log "old processes stopped"
write_txn "phase=preparing_new"
cleanup_sibling
if ! ditto "$STAGED_APP" "$SIBLING" 2>/dev/null; then
  log "prepare sibling failed; old app untouched"
  cleanup_sibling
  write_result 0 "prepare_sibling_failed" none
  relaunch_old
  exit 1
fi
if ! codesign --verify --deep --strict "$SIBLING" >/dev/null 2>&1; then
  log "prepared sibling signature invalid; old app untouched"
  cleanup_sibling
  write_result 0 "staged_signature_invalid" none
  relaunch_old
  exit 1
fi
SIB_VER="$(defaults read "$SIBLING/Contents/Info" CFBundleShortVersionString 2>/dev/null || true)"
SIB_ID="$(defaults read "$SIBLING/Contents/Info" CFBundleIdentifier 2>/dev/null || true)"
if [ "$SIB_VER" != "$NEW_VER" ] || [ "$SIB_ID" != "com.li-start363.claude-helm" ]; then
  log "prepared sibling identity mismatch ver=$SIB_VER id=$SIB_ID; abort"
  cleanup_sibling
  write_result 0 "staged_identity_invalid" none
  relaunch_old
  exit 1
fi
xattr -dr com.apple.quarantine "$SIBLING" >/dev/null 2>&1 || true
log "new app prepared and validated at $SIBLING"
write_txn "phase=backing_up_old"
mkdir -p "$(dirname "$BACKUP_APP")" 2>/dev/null || true
rm -rf "$BACKUP_APP" 2>/dev/null || true
if ! ditto "$APP_PATH" "$BACKUP_APP" 2>/dev/null || ! verify_app "$BACKUP_APP" "$OLD_VER"; then
  log "independent backup of old app failed or invalid; abort"
  cleanup_sibling
  write_result 0 "backup_failed" none
  relaunch_old
  exit 1
fi
write_txn "phase=swapping"
ATOMIC=0
if ! "$SWAP_TOOL" swap "$SIBLING" "$APP_PATH" >/dev/null 2>&1; then
  log "atomic swap failed; old app untouched"
  cleanup_sibling
  write_result 0 "swap_failed" none
  relaunch_old
  exit 1
fi
ATOMIC=1
# 交换成功后：APP_PATH=新 App，SIBLING=旧 App，BACKUP_APP=旧 App 独立副本
xattr -dr com.apple.quarantine "$APP_PATH" >/dev/null 2>&1 || true
log "atomic swap succeeded"
write_txn "phase=launching_new"
NEW_PID="$("$SWAP_TOOL" launch "$APP_PATH" 2>/dev/null || true)"
case "$NEW_PID" in
  ''|*[!0-9]*)
    log "launch new app failed (pid=$NEW_PID); rolling back"
    if rollback_new; then
      write_txn "phase=rolled_back"
      write_result 0 "launch_failed" ok
      relaunch_old
    else
      write_txn "phase=rollback_failed"
      write_result 0 "launch_failed_rollback_failed" failed
      if verify_app "$BACKUP_APP" "$OLD_VER"; then open "$BACKUP_APP" >/dev/null 2>&1 || true; fi
    fi
    exit 1
    ;;
esac
log "new app launched pid=$NEW_PID"
OK=0
TRIES="${HELM_UPDATER_HEALTH_TRIES:-30}"
i=0
while [ "$i" -lt "$TRIES" ]; do
  if health_ok && kill -0 "$NEW_PID" 2>/dev/null; then
    sleep 0.8
    if health_ok && kill -0 "$NEW_PID" 2>/dev/null; then
      OK=1
      break
    fi
  fi
  i=$((i + 1))
  sleep 0.5
done
if [ "$OK" = "1" ]; then
  log "new app healthy (version $NEW_VER pid $NEW_PID); update success"
  rm -rf "$SIBLING" 2>/dev/null || true
  write_txn "phase=done"
  # 成功提交后保留本次备份，清理更早备份副本
  BACKUP_DIR="$(dirname "$BACKUP_APP")"
  for _ob in "$BACKUP_DIR"/Claude\ Helm.app.*.bak; do
    [ "$_ob" = "$BACKUP_APP" ] && continue
    if [ -d "$_ob" ] && [ ! -L "$_ob" ]; then rm -rf "$_ob" 2>/dev/null || true; fi
  done
  write_result 1 "" none
  UPDATES_DIR="$(dirname "$LOG")"
  EXPECTED_STAGED="$UPDATES_DIR/staged/$NEW_VER"
  if [ -n "$STAGED_DIR" ] && [ "$STAGED_DIR" = "$EXPECTED_STAGED" ] \
     && [ -d "$UPDATES_DIR/staged" ] && [ ! -L "$UPDATES_DIR/staged" ] \
     && [ -d "$STAGED_DIR" ] && [ ! -L "$STAGED_DIR" ]; then
    rm -rf "$STAGED_DIR" 2>/dev/null || true
  fi
  exit 0
fi
log "health check failed; rolling back"
write_txn "phase=rolling_back"
if rollback_new; then
  write_txn "phase=rolled_back"
  write_result 0 "health_check_failed" ok
  relaunch_old
else
  write_txn "phase=rollback_failed"
  write_result 0 "health_check_failed_rollback_failed" failed
  if verify_app "$BACKUP_APP" "$OLD_VER"; then open "$BACKUP_APP" >/dev/null 2>&1 || true; fi
fi
exit 1
'''


def _app_read_plist(path):
    with open(path, 'rb') as f:
        return plistlib.load(f) or {}


def _app_sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            b = f.read(1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _app_ssl_context():
    import ssl
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except Exception:
        pass
    return ctx


def _app_version():
    v = (os.environ.get('CLAUDE_HELM_APP_VERSION') or '').strip()
    if v:
        return v.lstrip('vV')
    for cand in (HERE / 'VERSION', Path(__file__).resolve().parent / 'VERSION'):
        try:
            if cand.is_file():
                raw = cand.read_text(encoding='utf-8').strip().split()[0]
                if _semver_tuple(raw):
                    return raw.lstrip('vV')
        except Exception:
            pass
    return APP_VERSION_FALLBACK


def _app_bundle_path():
    if not getattr(sys, 'frozen', False):
        return ''
    p = (os.environ.get('CLAUDE_HELM_APP_BUNDLE') or '').strip()
    if p:
        try:
            pp = Path(p).resolve()
            if pp.is_dir() and pp.suffix == '.app' and not pp.is_symlink():
                return str(pp)
        except Exception:
            pass
    try:
        cur = Path(sys.executable).resolve()
        for par in [cur.parent] + list(cur.parents):
            if par.suffix == '.app' and par.is_dir() and not par.is_symlink():
                return str(par)
            if par.name == 'Contents' and par.parent.suffix == '.app' and par.parent.is_dir():
                return str(par.parent)
    except Exception:
        pass
    return ''


def _app_pid():
    raw = (os.environ.get('CLAUDE_HELM_APP_PID') or '').strip()
    if raw.isdigit():
        return int(raw)
    if (os.environ.get('CLAUDE_HELM_APP_BUNDLE') or '').strip() and getattr(sys, 'frozen', False):
        try:
            return os.getppid()
        except Exception:
            return 0
    return 0


def _app_arch():
    m = (platform.machine() or '').lower()
    if m in ('arm64', 'aarch64'):
        return 'arm64'
    if m in ('x86_64', 'amd64'):
        return 'x86_64'
    return m or 'unknown'


def _app_is_safe_subpath(path, base):
    try:
        rp = Path(path).resolve()
        rb = Path(base).resolve()
        return rp != rb and rb in rp.parents
    except Exception:
        return False


def _app_safe_write_bytes(path, data, mode=0o600):
    p = Path(path)
    if p.is_symlink():
        p.unlink()
    if p.exists() and not p.is_file():
        raise ValueError('更新写入目标不是普通文件')
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, 'O_NOFOLLOW'):
        flags |= os.O_NOFOLLOW
    fd = os.open(str(p), flags, mode)
    with os.fdopen(fd, 'wb') as f:
        f.write(data)
    try:
        os.chmod(p, mode)
    except Exception as e:
        raise ValueError(f'无法设置更新文件权限：{e}')


def _app_safe_write_text(path, text, mode=0o600):
    _app_safe_write_bytes(path, str(text).encode('utf-8'), mode)


def _app_ensure_updates_dir():
    if APP_UPDATES_DIR.is_symlink():
        raise ValueError('更新目录异常（符号链接），已拒绝操作')
    APP_UPDATES_DIR.mkdir(parents=True, exist_ok=True)


def _app_make_redirect_handler():
    import urllib.request

    class _RH(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not _app_url_allowed(newurl):
                raise ValueError('重定向地址不在允许的 GitHub 域名内')
            return super().redirect_request(req, fp, code, msg, headers, newurl)
    return _RH()


def _app_open_url(req, timeout=8):
    import urllib.request
    handlers = [_app_make_redirect_handler()]
    if str(req.full_url).startswith('https://'):
        handlers.append(urllib.request.HTTPSHandler(context=_app_ssl_context()))
    opener = urllib.request.build_opener(*handlers)
    return opener.open(req, timeout=timeout)


def _app_http_get(url, timeout=8, headers=None, accept='application/json', max_bytes=APP_JSON_MAX):
    import urllib.request
    hdrs = {
        'User-Agent': f'claude-helm/{_app_version()}',
        'Accept': accept,
    }
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    deadline = time.monotonic() + float(timeout)
    chunks = []
    total = 0
    with _app_open_url(req, timeout=timeout) as r:
        while True:
            if time.monotonic() > deadline:
                raise TimeoutError('请求超时')
            chunk = r.read(64 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > int(max_bytes):
                raise ValueError(f'响应过大（超过 {max_bytes} 字节）')
            chunks.append(chunk)
    return b''.join(chunks)


def _app_http_error_text(e):
    code = getattr(e, 'code', None)
    body = ''
    try:
        body = e.read(1024).decode('utf-8', 'replace')
    except Exception:
        pass
    low = body.lower()
    if code == 403 and ('rate limit' in low or 'api rate' in low):
        return 'GitHub API 访问受限（可能限流），请稍后重试或前往发布页'
    if code == 404:
        return '仓库还没有已发布的 Release，请前往发布页查看'
    if code in (301, 302, 307, 308):
        return '下载地址重定向异常，请前往发布页手动下载'
    msg = str(e)
    if code:
        msg = f'HTTP {code}'
    return f'联网检查失败：{msg}'


APP_ALLOWED_HOSTS = {
    'api.github.com', 'github.com', 'objects.githubusercontent.com',
    'release-assets.githubusercontent.com',
}


def _app_url_allowed(url):
    try:
        p = urlparse(str(url or ''))
        host = (p.hostname or '').lower()
        if p.scheme == 'https' and (host in APP_ALLOWED_HOSTS or host.endswith('.githubusercontent.com')):
            return True
        if (os.environ.get('CLAUDE_HELM_ALLOW_LOCAL_UPDATE_URL') == '1'
                and p.scheme == 'http' and host in ('127.0.0.1', 'localhost')):
            return True
    except Exception:
        pass
    return False


def _app_normalize_release(raw):
    if not isinstance(raw, dict):
        raise ValueError('Release 数据格式错误')
    tag = str(raw.get('tag_name') or '').strip()
    ver = tag.lstrip('vV')
    if not re.fullmatch(r'\d+\.\d+\.\d+', ver):
        raise ValueError('Release 版本号无法解析')
    assets = []
    for a in (raw.get('assets') or []):
        if not isinstance(a, dict):
            continue
        url = str(a.get('browser_download_url') or a.get('url') or '')
        if url and not _app_url_allowed(url):
            continue
        assets.append({
            'name': str(a.get('name') or ''),
            'url': url,
            'size': int(a.get('size') or 0),
            'digest': str(a.get('digest') or ''),
        })
    html_url = str(raw.get('html_url') or APP_RELEASES_PAGE)
    if not _app_url_allowed(html_url):
        html_url = APP_RELEASES_PAGE
    return {
        'version': ver, 'tag': tag,
        'html_url': html_url,
        'name': str(raw.get('name') or ''),
        'body': str(raw.get('body') or '')[:1500],
        'published_at': str(raw.get('published_at') or ''),
        'assets': assets,
    }


def _app_latest_release(force=False):
    now = time.time()
    cache_file = APP_UPDATES_DIR / 'latest_release.json'
    with _APP_LOCK:
        rel = _APP_RELEASE_CACHE.get('rel')
        ts = float(_APP_RELEASE_CACHE.get('ts') or 0.0)
    if (not force) and rel and (now - ts) < APP_VER_TTL:
        return rel, ''
    disk_rel, disk_ts = None, 0.0
    if (not force) and (now - ts) >= APP_VER_TTL:
        try:
            d = json.loads(cache_file.read_text(encoding='utf-8'))
            if isinstance(d.get('release'), dict) and d.get('ts'):
                disk_rel, disk_ts = d['release'], float(d['ts'])
        except Exception:
            pass
        if disk_rel and (now - disk_ts) < APP_VER_TTL:
            with _APP_LOCK:
                _APP_RELEASE_CACHE.update({'rel': disk_rel, 'ts': disk_ts})
            return disk_rel, ''
    err = ''
    if not _app_url_allowed(APP_RELEASE_API):
        return None, 'Release API 地址不在允许的 GitHub/测试本机白名单内'
    try:
        raw = json.loads(_app_http_get(APP_RELEASE_API, timeout=8,
                                       accept='application/vnd.github+json').decode('utf-8', 'replace'))
        rel = _app_normalize_release(raw)
        ts = time.time()
        with _APP_LOCK:
            _APP_RELEASE_CACHE.update({'rel': rel, 'ts': ts})
        try:
            APP_UPDATES_DIR.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps({'release': rel, 'ts': ts}, ensure_ascii=False), encoding='utf-8')
        except Exception:
            pass
        return rel, ''
    except Exception as e:
        err = _app_http_error_text(e)
    with _APP_LOCK:
        stale = _APP_RELEASE_CACHE.get('rel')
    if stale:
        return stale, err
    if not disk_rel and cache_file.is_file():
        try:
            d = json.loads(cache_file.read_text(encoding='utf-8'))
            if isinstance(d.get('release'), dict) and d.get('ts'):
                with _APP_LOCK:
                    _APP_RELEASE_CACHE.update({'rel': d['release'], 'ts': float(d['ts'])})
                return d['release'], err
        except Exception:
            pass
    if disk_rel:
        with _APP_LOCK:
            _APP_RELEASE_CACHE.update({'rel': disk_rel, 'ts': disk_ts})
        return disk_rel, err
    return None, err


def _app_arch_matches(name, arch):
    low = (name or '').lower()
    if not low.endswith('.dmg'):
        return False
    if 'claude' not in low and 'helm' not in low:
        return False
    if 'universal' in low:
        return True
    if arch == 'arm64':
        return 'arm64' in low or 'aarch64' in low
    if arch == 'x86_64':
        return any(x in low for x in ('x86_64', 'x64', 'amd64', 'intel'))
    return arch in low


def _app_pick_asset(rel):
    if not rel:
        return None
    ver = str(rel.get('version') or '')
    arch = _app_arch()
    expected = f'Claude-Helm-{ver}-{arch}.dmg'
    exact = [a for a in (rel.get('assets') or [])
             if a.get('url') and (a.get('name') or '') == expected]
    if len(exact) == 1:
        return exact[0]
    return None


def _app_sha_from_digest(asset):
    m = re.search(r'sha256:([0-9a-fA-F]{64})', str((asset or {}).get('digest') or ''))
    return m.group(1).lower() if m else ''


def _app_verify_checksum_signature(checksum_bytes, sig_bytes):
    if not checksum_bytes or not sig_bytes:
        return False, '缺少校验文件或签名文件'
    pub = HERE / 'RELEASE_PUBKEY.pem'
    if not pub.is_file():
        return False, '缺少内置发布公钥'
    openssl = shutil.which('openssl') or '/usr/bin/openssl'
    if not os.path.isfile(openssl):
        return False, '缺少签名校验工具 openssl'
    try:
        with tempfile.TemporaryDirectory(prefix='helm-verify-') as td:
            tdp = Path(td)
            (tdp / 'sums.txt').write_bytes(checksum_bytes)
            (tdp / 'sums.sig').write_bytes(sig_bytes)
            r = subprocess.run([openssl, 'dgst', '-sha256', '-verify', str(pub),
                                '-signature', str(tdp / 'sums.sig'), str(tdp / 'sums.txt')],
                               capture_output=True, text=True, timeout=10)
            out = ((r.stdout or '') + (r.stderr or '')).strip()
            if r.returncode == 0 and 'Verified OK' in out:
                return True, ''
            return False, '发布签名校验失败'
    except Exception as e:
        return False, f'发布签名校验异常：{e}'


def _app_parse_sums_sha(text, name):
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.match(r'^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$', line)
        if m and (m.group(2).strip() == name or m.group(2).strip().endswith('/' + name)):
            return m.group(1).lower()
        m2 = re.match(r'^(.+?)\s*[: ]\s*([0-9a-fA-F]{64})\s*$', line)
        if m2 and m2.group(1).strip() == name:
            return m2.group(2).lower()
    return ''


def _app_signed_manifest(rel, asset):
    """验证并返回发布者签名的校验清单中的安装包摘要与原始清单/签名。"""
    if not rel or not asset:
        return '', b'', b'', '缺少安装包信息'
    assets = rel.get('assets') or []
    name = str(asset.get('name') or '')
    chk = next((a for a in assets if (a.get('name') or '') == 'SHA256SUMS.txt' and a.get('url')), None)
    if not chk:
        return '', b'', b'', '发布包缺少 SHA256SUMS.txt 校验清单'
    sig = next((a for a in assets if (a.get('name') or '') == 'SHA256SUMS.txt.sig' and a.get('url')), None)
    if not sig:
        return '', b'', b'', '发布包缺少 SHA256SUMS.txt.sig 发布签名'
    for a in (chk, sig):
        if not _app_url_allowed(a.get('url') or ''):
            return '', b'', b'', '校验文件下载地址不在允许的 GitHub 域名内'
    cache_key = f"{rel.get('version') or ''}|{chk['url']}|{sig['url']}"
    now = time.time()
    cached = _APP_CHECKSUM_CACHE.get(cache_key)
    if not cached or (now - float(cached.get('ts') or 0)) > APP_CHECKSUM_TTL:
        try:
            raw_chk = _app_http_get(chk['url'], timeout=8, accept='application/octet-stream',
                                    max_bytes=APP_JSON_MAX)
            raw_sig = _app_http_get(sig['url'], timeout=8, accept='application/octet-stream',
                                    max_bytes=1024 * 1024)
        except Exception as e:
            return '', b'', b'', f'校验文件下载失败：{_app_http_error_text(e)}'
        ok, verr = _app_verify_checksum_signature(raw_chk, raw_sig)
        if not ok:
            return '', b'', b'', verr
        cached = {'text': raw_chk.decode('utf-8', 'replace'), 'chk': raw_chk, 'sig': raw_sig, 'ts': now}
        _APP_CHECKSUM_CACHE[cache_key] = cached
    raw_chk = cached.get('chk') or (cached.get('text') or '').encode('utf-8')
    raw_sig = cached.get('sig') or b''
    text = cached.get('text') or raw_chk.decode('utf-8', 'replace')
    sha = _app_parse_sums_sha(text, name)
    if not sha:
        return '', raw_chk, raw_sig, f'校验清单中未找到 {name} 的摘要'
    dsha = _app_sha_from_digest(asset)
    if dsha and dsha != sha:
        return '', raw_chk, raw_sig, '安装包摘要与已签名校验清单不一致'
    return sha, raw_chk, raw_sig, ''


def _app_checksum_for(rel, asset):
    sha, _chk, _sig, err = _app_signed_manifest(rel, asset)
    return sha, err


def _app_validate_bundle(app_path, version):
    app = Path(app_path)
    if app.is_symlink() or not app.is_dir():
        raise ValueError('应用包路径无效或为符号链接')
    info_path = app / 'Contents' / 'Info.plist'
    if info_path.is_symlink() or not info_path.is_file():
        raise ValueError('应用包缺少 Info.plist')
    info = _app_read_plist(info_path)
    got = str(info.get('CFBundleShortVersionString') or '').strip().lstrip('vV')
    if not re.fullmatch(r'\d+\.\d+\.\d+', got) or _semver_tuple(got) != _semver_tuple(version):
        raise ValueError(f'安装包版本不匹配（期望 {version}，包内 {got or "未知"}）')
    if str(info.get('CFBundleIdentifier') or '') != APP_BUNDLE_ID:
        raise ValueError(f'安装包应用标识不匹配（包内 {info.get("CFBundleIdentifier") or "缺失"}）')
    exe_name = str(info.get('CFBundleExecutable') or '')
    if not exe_name or exe_name.startswith('/') or '..' in exe_name:
        raise ValueError('应用包可执行文件名不合法')
    exe = app / 'Contents' / 'MacOS' / exe_name
    if exe.is_symlink() or not exe.is_file():
        raise ValueError('安装包缺少可执行文件')
    codesign = shutil.which('codesign') or '/usr/bin/codesign'
    if not os.path.isfile(codesign):
        raise ValueError('缺少代码签名校验工具 codesign，已拒绝更新')
    try:
        rc = subprocess.run([codesign, '--verify', '--deep', '--strict', str(app)],
                            capture_output=True, text=True, timeout=90)
    except Exception as e:
        raise ValueError(f'无法执行代码签名校验：{e}')
    if rc.returncode != 0:
        msg = ((rc.stderr or '') + (rc.stdout or '')).strip()[:240]
        raise ValueError('新版本代码签名校验失败：' + (msg or f'退出码 {rc.returncode}'))
    return True


def _app_active_work_summary():
    managed = 0
    pending = 0
    unknown = False
    try:
        with MANAGED_LOCK:
            for info in MANAGED.values():
                proc = info.get('proc')
                if proc is not None and proc.poll() is None:
                    managed += 1
    except Exception:
        unknown = True
    try:
        with PENDING_LOCK:
            pending = sum(len(v or []) for v in PENDING.values())
    except Exception:
        unknown = True
    return {'managed_windows': managed, 'pending_messages': pending, 'unknown': unknown}


def _app_read_last_apply():
    try:
        p = APP_UPDATES_DIR / 'last_apply.txt'
        if not p.is_file():
            return None
        out = {}
        for line in p.read_text(encoding='utf-8', errors='ignore').splitlines():
            if '=' in line:
                k, v = line.split('=', 1)
                out[k.strip()] = v.strip()
        return out or None
    except Exception:
        return None


def _app_version_state(force=False):
    if force:
        _APP_CHECKSUM_CACHE.clear()
    cur = _app_version()
    mode = 'app' if _app_bundle_path() else 'source'
    rel, err = _app_latest_release(force=force)
    latest = (rel or {}).get('version') or ''
    cur_v, lat_v = _semver_tuple(cur), _semver_tuple(latest)
    has_update = bool(cur_v and lat_v and lat_v > cur_v)
    asset, sha, reason, asset_err = None, '', '', ''
    if rel:
        asset = _app_pick_asset(rel)
        if not asset:
            reason = f'最新版本没有适用于当前平台（{_app_arch()}）的安装包，请前往发布页下载'
        else:
            sha, asset_err = _app_checksum_for(rel, asset)
            if not sha:
                reason = asset_err or '发布包缺少 SHA-256 校验值，无法自动更新，请前往发布页手动下载'
    if not reason and mode != 'app':
        reason = '源码运行模式不支持应用内整包更新；请 git pull 或前往发布页下载安装包'
    if not reason and sys.platform != 'darwin':
        reason = '仅 macOS 桌面 App 支持应用内更新，请前往发布页下载'
    fresh = bool(rel) and not err
    if not reason and err:
        reason = f'检查更新失败：{err}'
    can_install = bool(has_update and asset and sha and not reason and fresh)
    channel_ahead = bool(cur_v and lat_v and cur_v > lat_v)
    with _APP_LOCK:
        fetched_ts = float(_APP_RELEASE_CACHE.get('ts') or 0.0)
    out = {
        'ok': bool(rel),
        'app_version': cur, 'current_version': cur,
        'latest_version': latest, 'latest': latest,
        'has_update': has_update,
        'channel_ahead': channel_ahead,
        'tag': (rel or {}).get('tag') or '',
        'release_url': (rel or {}).get('html_url') or APP_RELEASES_PAGE,
        'release_name': (rel or {}).get('name') or '',
        'published_at': (rel or {}).get('published_at') or '',
        'asset_name': (asset or {}).get('name') or '',
        'asset_size': int((asset or {}).get('size') or 0),
        'sha256': sha or '',
        'mode': mode,
        'platform': _app_arch(),
        'installed_bundle': _app_bundle_path(),
        'can_install': can_install,
        'disabled_reason': reason,
        'error': err or '',
        'checked_at': fetched_ts or time.time(),
        'checked_now': time.time(),
        'update': _app_update_state(),
        'last_apply': _app_read_last_apply(),
        'active_work': _app_active_work_summary(),
    }
    return out


def _app_snapshot_configs(ts_tag):
    """更新前给用户配置做配置快照；失败则中止更新（不静默继续）。"""
    dst = APP_UPDATES_DIR / 'backup' / f'config-{ts_tag}'
    try:
        dst.mkdir(parents=True, exist_ok=True)
        os.chmod(dst, 0o700)
        pairs = [
            (HOME / '.config' / 'claude-local-view', dst / 'claude-local-view'),
            (HOME / '.config' / 'switchkit', dst / 'switchkit'),
        ]
        for src, target in pairs:
            if not src.is_dir():
                continue
            if src.name == 'claude-local-view':
                shutil.copytree(src, target, dirs_exist_ok=True,
                                ignore=shutil.ignore_patterns('updates', '__pycache__', 'errors.log'))
            else:
                shutil.copytree(src, target, dirs_exist_ok=True,
                                ignore=shutil.ignore_patterns('__pycache__'))
        return str(dst)
    except Exception:
        shutil.rmtree(dst, ignore_errors=True)
        raise


def _app_update_restore_locked():
    """App 重启后若上次已下载并校验好 staged App，恢复「ready」状态。"""
    if APP_UPDATE.get('phase') not in ('idle', ''):
        return
    try:
        sf = APP_UPDATES_DIR / 'staged.json'
        if not sf.is_file() or sf.is_symlink():
            return
        d = json.loads(sf.read_text(encoding='utf-8'))
        ver = str(d.get('version') or '').lstrip('vV')
        if not re.fullmatch(r'\d+\.\d+\.\d+', ver):
            try:
                sf.unlink()
            except Exception:
                pass
            return
        staged_dir = APP_UPDATES_DIR / 'staged' / ver
        staged_app = staged_dir / 'Claude Helm.app'
        cur_v, new_v = _semver_tuple(_app_version()), _semver_tuple(ver)
        ts = float(d.get('ts') or 0.0)
        expired = (time.time() - ts) > APP_STAGED_TTL
        if (not cur_v or not new_v or new_v <= cur_v or expired
                or staged_dir.is_symlink() or staged_app.is_symlink()
                or not staged_app.is_dir()
                or not _app_is_safe_subpath(staged_dir, APP_UPDATES_DIR / 'staged')
                or not _app_is_safe_subpath(staged_app, staged_dir)):
            try:
                sf.unlink()
            except Exception:
                pass
            if expired and _app_is_safe_subpath(staged_dir, APP_UPDATES_DIR / 'staged'):
                shutil.rmtree(staged_dir, ignore_errors=True)
            return
        info = _app_read_plist(staged_app / 'Contents' / 'Info.plist')
        if (str(info.get('CFBundleIdentifier') or '') != 'com.li-start363.claude-helm'
                or _semver_tuple(str(info.get('CFBundleShortVersionString') or '')) != new_v):
            try:
                sf.unlink()
            except Exception:
                pass
            return
        APP_UPDATE.update({
            'phase': 'ready', 'version': ver, 'percent': 100,
            'message': '已下载并通过校验', 'error': '',
            'asset_name': str(d.get('asset_name') or ''),
            'staged_app': str(staged_app), 'staged_dir': str(staged_dir),
            'sha256': str(d.get('sha256') or ''), 'staged_ts': ts,
            'from': _app_version(), 'finished_at': ts or time.time(),
        })
    except Exception:
        pass


def _app_update_state():
    with APP_UPDATE_LOCK:
        _app_update_restore_locked()
        now = time.time()
        if APP_UPDATE.get('phase') == 'ready':
            if (not APP_UPDATE.get('confirm_token')
                    or float(APP_UPDATE.get('confirm_expires') or 0) < now):
                APP_UPDATE['confirm_token'] = uuid.uuid4().hex
                APP_UPDATE['confirm_expires'] = now + APP_CONFIRM_TTL
        else:
            APP_UPDATE['confirm_token'] = ''
            APP_UPDATE['confirm_expires'] = 0.0
        return dict(APP_UPDATE)


def _app_download(asset, dest, version):
    import urllib.request
    url = str((asset or {}).get('url') or '')
    if not _app_url_allowed(url):
        raise ValueError('安装包下载地址不在允许的 GitHub 域名内')
    total = int((asset or {}).get('size') or 0)
    with APP_UPDATE_LOCK:
        APP_UPDATE.update({'phase': 'downloading', 'version': version, 'downloaded': 0,
                           'total': total, 'percent': 0, 'message': '正在下载安装包…',
                           'error': '', 'started_at': time.time(), 'finished_at': 0.0,
                           'from': _app_version(), 'asset_name': (asset or {}).get('name') or ''})
    req = urllib.request.Request(url, headers={
        'User-Agent': f'claude-helm/{_app_version()}',
        'Accept': 'application/octet-stream',
    })
    deadline = time.monotonic() + APP_DOWNLOAD_TOTAL_TIMEOUT
    downloaded = 0
    last_pct = 0.0
    if dest.is_symlink():
        raise ValueError('下载目标路径异常（符号链接）')
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, 'O_NOFOLLOW'):
        flags |= os.O_NOFOLLOW
    with _app_open_url(req, timeout=APP_UPDATE_TIMEOUT) as r:
        cl = r.headers.get('Content-Length')
        if cl and not total:
            try:
                total = int(cl)
            except Exception:
                pass
        fd = os.open(str(dest), flags, 0o600)
        with os.fdopen(fd, 'wb') as f:
            while True:
                if time.monotonic() > deadline:
                    raise TimeoutError('下载超时（总计超过 300 秒）')
                chunk = r.read(64 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                downloaded += len(chunk)
                if downloaded > APP_DOWNLOAD_MAX:
                    raise ValueError('安装包尺寸异常（超过 512MB）')
                now = time.time()
                if now - last_pct >= 0.12:
                    last_pct = now
                    pct = int(min(88, downloaded * 88.0 / total)) if total else 5
                    with APP_UPDATE_LOCK:
                        APP_UPDATE.update({'downloaded': downloaded, 'total': total or downloaded,
                                           'percent': pct})
    with APP_UPDATE_LOCK:
        APP_UPDATE.update({'downloaded': downloaded, 'total': total or downloaded,
                           'percent': 88 if total else 5})


def _app_stage_from_dmg(dmg_path, version, staged_dir):
    """挂载只读 DMG → 校验版本/签名 → ditto 到暂存目录；绝不改动旧 App。"""
    if staged_dir.is_symlink():
        raise ValueError('暂存目录异常（符号链接）')
    if staged_dir.exists():
        shutil.rmtree(staged_dir, ignore_errors=True)
    staged_dir.mkdir(parents=True, exist_ok=True)
    mnt = Path(tempfile.mkdtemp(prefix='mount-', dir=str(APP_UPDATES_DIR)))
    try:
        r = subprocess.run(['hdiutil', 'attach', '-nobrowse', '-readonly', '-noautoopen',
                            '-mountpoint', str(mnt), str(dmg_path)],
                           capture_output=True, text=True, timeout=90)
        if r.returncode != 0:
            msg = ((r.stderr or '') + (r.stdout or '')).strip()[:240]
            raise ValueError('挂载安装包失败：' + (msg or f'退出码 {r.returncode}'))
        src = mnt / 'Claude Helm.app'
        if not src.is_dir():
            apps = [p for p in mnt.iterdir() if p.suffix == '.app' and p.is_dir()]
            if len(apps) == 1:
                src = apps[0]
            else:
                raise ValueError('安装包内未找到 Claude Helm.app')
        _app_validate_bundle(src, version)
        dst = staged_dir / 'Claude Helm.app'
        r = subprocess.run(['ditto', str(src), str(dst)],
                           capture_output=True, text=True, timeout=180)
        if r.returncode != 0:
            msg = ((r.stderr or '') + (r.stdout or '')).strip()[:240]
            raise ValueError('复制新版本失败：' + (msg or f'退出码 {r.returncode}'))
        _app_validate_bundle(dst, version)
        try:
            subprocess.run(['xattr', '-dr', 'com.apple.quarantine', str(dst)],
                           capture_output=True, text=True, timeout=30)
        except Exception:
            pass
        return dst
    finally:
        try:
            rd = subprocess.run(['hdiutil', 'detach', str(mnt), '-force'],
                                capture_output=True, text=True, timeout=30)
            if rd.returncode != 0:
                _log_err('app_update_detach', RuntimeError(((rd.stderr or '') + (rd.stdout or ''))[:200]))
        except Exception as e:
            _log_err('app_update_detach', e)
        try:
            if mnt.exists():
                shutil.rmtree(mnt, ignore_errors=True)
        except Exception:
            pass


def _app_update_worker(version, asset, sha256_expected):
    tmp = APP_UPDATES_DIR / f'download-{version}-{int(time.time())}.dmg.part'
    staged_dir = APP_UPDATES_DIR / 'staged' / version
    verified_dmg = APP_UPDATES_DIR / f'verified-{version}.dmg'
    try:
        _app_ensure_updates_dir()
        _app_download(asset, tmp, version)
        with APP_UPDATE_LOCK:
            APP_UPDATE.update({'phase': 'staging', 'percent': 92, 'message': '正在校验安装包…'})
        actual = _app_sha256_file(tmp)
        if actual.lower() != str(sha256_expected).lower():
            raise ValueError(f'SHA-256 校验失败（期望 {str(sha256_expected)[:12]}…，实际 {actual[:12]}…）')
        if verified_dmg.is_symlink():
            verified_dmg.unlink()
        os.replace(str(tmp), str(verified_dmg))
        try:
            os.chmod(verified_dmg, 0o600)
        except Exception:
            pass
        with APP_UPDATE_LOCK:
            APP_UPDATE.update({'phase': 'staging', 'percent': 95, 'message': '正在解包并校验签名…'})
        staged_app = _app_stage_from_dmg(verified_dmg, version, staged_dir)
        ts_now = time.time()
        meta = {
            'version': version, 'staged_app': str(staged_app), 'staged_dir': str(staged_dir),
            'asset_name': (asset or {}).get('name') or '',
            'sha256': sha256_expected, 'dmg_path': str(verified_dmg), 'ts': ts_now,
        }
        _app_safe_write_text(APP_UPDATES_DIR / 'staged.json',
                             json.dumps(meta, ensure_ascii=False), 0o600)
        with APP_UPDATE_LOCK:
            APP_UPDATE.update({
                'phase': 'ready', 'percent': 100,
                'message': '已下载并通过校验，可重启更新',
                'error': '', 'staged_app': str(staged_app), 'staged_dir': str(staged_dir),
                'sha256': sha256_expected, 'staged_ts': ts_now, 'finished_at': time.time(),
            })
    except Exception as e:
        with APP_UPDATE_LOCK:
            APP_UPDATE.update({'phase': 'error', 'error': str(e),
                               'message': '更新准备失败', 'finished_at': time.time()})
        for p in (tmp, verified_dmg, staged_dir):
            try:
                if p.is_symlink() or p.is_file():
                    p.unlink()
                elif p.is_dir():
                    shutil.rmtree(p, ignore_errors=True)
            except Exception:
                pass
        _app_release_lock()


def _app_update_start(version=None):
    global _APP_UPDATE_THREAD
    with APP_UPDATE_LOCK:
        if APP_UPDATE.get('phase') in ('downloading', 'staging', 'applying'):
            return {'ok': False, 'error': '已有更新任务正在进行，请稍候', 'update': dict(APP_UPDATE)}
        _app_update_restore_locked()
        if APP_UPDATE.get('phase') == 'ready':
            want = str(version or APP_UPDATE.get('version') or '').lstrip('vV')
            if not want or want == APP_UPDATE.get('version'):
                return {'ok': True, 'already_ready': True, 'update': dict(APP_UPDATE)}
        if not _app_bundle_path():
            return {'ok': False, 'error': '源码运行模式不支持应用内整包更新；请 git pull 或到发布页下载安装包',
                    'update': _app_update_state()}
    st = _app_version_state(force=True)
    if st.get('error'):
        return {'ok': False, 'error': '检查更新失败，已取消（不使用过期缓存）：' + str(st.get('error')), 'state': st}
    latest = st.get('latest_version') or ''
    if not latest:
        return {'ok': False, 'error': '未找到可用的 Release', 'state': st}
    if version and str(version).lstrip('vV') != latest:
        return {'ok': False, 'error': f'目标版本与最新 Release 不一致（最新 {latest}）', 'state': st}
    if not st.get('has_update'):
        return {'ok': False, 'error': '当前已是最新版本', 'state': st}
    if not st.get('can_install'):
        return {'ok': False, 'error': st.get('disabled_reason') or '当前无法自动更新', 'state': st}
    rel, rel_err = _app_latest_release(force=False)
    if rel_err or not rel:
        return {'ok': False, 'error': '最新 Release 信息不可用：' + (rel_err or '空'), 'state': st}
    asset = _app_pick_asset(rel)
    sha, chk_bytes, sig_bytes, sha_err = _app_signed_manifest(rel, asset) if (rel and asset) else ('', b'', b'', '缺少安装包')
    if not (asset and sha):
        return {'ok': False, 'error': sha_err or '缺少安装包或校验值', 'state': st}
    lock = _app_try_lock()
    if not lock:
        return {'ok': False, 'error': '另一个更新事务正在进行，请稍候', 'update': _app_update_state()}
    try:
        _app_ensure_updates_dir()
        _app_safe_write_bytes(APP_UPDATES_DIR / 'signed_checksums.txt', chk_bytes, 0o600)
        _app_safe_write_bytes(APP_UPDATES_DIR / 'signed_checksums.txt.sig', sig_bytes, 0o600)
    except Exception as e:
        _app_release_lock()
        return {'ok': False, 'error': f'无法保存签名校验清单：{e}', 'state': st}
    with APP_UPDATE_LOCK:
        if APP_UPDATE.get('phase') in ('downloading', 'staging', 'applying'):
            return {'ok': False, 'error': '已有更新任务正在进行，请稍候', 'update': dict(APP_UPDATE)}
        APP_UPDATE.update({
            'phase': 'downloading', 'version': latest, 'percent': 0,
            'downloaded': 0, 'total': int(asset.get('size') or 0),
            'message': '准备下载…', 'error': '', 'asset_name': asset.get('name') or '',
            'staged_app': '', 'staged_dir': '', 'started_at': time.time(),
            'finished_at': 0.0, 'from': _app_version(), 'config_backup': '',
            'sha256': sha, 'staged_ts': 0.0,
        })
        t = threading.Thread(target=_app_update_worker, args=(latest, asset, sha),
                             daemon=True, name='helm-app-updater')
        _APP_UPDATE_THREAD = t
        t.start()
    return {'ok': True, 'update': dict(APP_UPDATE), 'state': st}


_APP_FLOCK_FILE = None


def _app_try_lock():
    global _APP_FLOCK_FILE
    if _APP_FLOCK_FILE is not None:
        return _APP_FLOCK_FILE
    try:
        import fcntl
    except Exception:
        return None
    try:
        if APP_UPDATES_DIR.is_symlink():
            return None
        APP_UPDATES_DIR.mkdir(parents=True, exist_ok=True)
        f = open(APP_UPDATES_DIR / 'update.lock', 'a+')
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return None
        _APP_FLOCK_FILE = f
        return f
    except Exception:
        return None


def _app_release_lock():
    global _APP_FLOCK_FILE
    f = _APP_FLOCK_FILE
    _APP_FLOCK_FILE = None
    if f not in (None, True):
        try:
            f.close()
        except Exception:
            pass


def _app_prune_updates(keep_version):
    """只清理本应用在 updates/staged 与 updates/backup 下生成的严格子目录（保留最近 1 份旧备份与 2 份配置快照）。"""
    try:
        if APP_UPDATES_DIR.is_symlink():
            return
        updates_root = APP_UPDATES_DIR.resolve()
        if updates_root.name != 'updates':
            return
        staged_root = APP_UPDATES_DIR / 'staged'
        if staged_root.is_dir() and not staged_root.is_symlink():
            sr = staged_root.resolve()
            if sr.parent != updates_root:
                return
            for d in list(staged_root.iterdir()):
                if (d.is_dir() and not d.is_symlink() and d.parent == staged_root
                        and re.fullmatch(r'\d+\.\d+\.\d+', d.name)
                        and d.name != str(keep_version)
                        and _app_is_safe_subpath(d, staged_root) and d.resolve().parent == sr):
                    shutil.rmtree(d, ignore_errors=True)
        bdir = APP_UPDATES_DIR / 'backup'
        if bdir.is_dir() and not bdir.is_symlink():
            br = bdir.resolve()
            if br.parent != updates_root:
                return
            apps = []
            for p in bdir.iterdir():
                if (p.is_dir() and not p.is_symlink() and p.parent == bdir
                        and p.name.startswith('Claude Helm.app.') and p.name.endswith('.bak')
                        and _app_is_safe_subpath(p, bdir) and p.resolve().parent == br):
                    apps.append(p)
            apps.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            for p in apps[1:]:
                shutil.rmtree(p, ignore_errors=True)
            configs = []
            for p in bdir.iterdir():
                if (p.is_dir() and not p.is_symlink() and p.parent == bdir
                        and re.fullmatch(r'config-\d{8}-\d{6}', p.name)
                        and _app_is_safe_subpath(p, bdir) and p.resolve().parent == br):
                    configs.append(p)
            configs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            for p in configs[2:]:
                shutil.rmtree(p, ignore_errors=True)
    except Exception:
        pass


def _app_verify_staged_transaction(version, asset_name, sha_expected):
    """最终安装前：验签本地清单、重算并核对已保存 DMG、从该 DMG 重新暂存并校验 App。"""
    if not re.fullmatch(r'\d+\.\d+\.\d+', str(version or '')):
        return False, '版本号格式无效'
    expected_name = f'Claude-Helm-{version}-{_app_arch()}.dmg'
    if asset_name and asset_name != expected_name:
        return False, '暂存资产名与版本/架构不匹配'
    chk_path = APP_UPDATES_DIR / 'signed_checksums.txt'
    sig_path = APP_UPDATES_DIR / 'signed_checksums.txt.sig'
    for p in (chk_path, sig_path):
        if p.is_symlink() or not p.is_file():
            return False, '缺少签名校验清单或签名文件'
    try:
        chk_bytes = chk_path.read_bytes()
        sig_bytes = sig_path.read_bytes()
    except Exception as e:
        return False, f'读取签名校验清单失败：{e}'
    ok, verr = _app_verify_checksum_signature(chk_bytes, sig_bytes)
    if not ok:
        return False, verr
    signed_sha = _app_parse_sums_sha(chk_bytes.decode('utf-8', 'replace'), expected_name)
    if not signed_sha:
        return False, f'签名校验清单中没有 {expected_name}'
    if sha_expected and str(sha_expected).lower() != signed_sha:
        return False, '暂存摘要与签名校验清单不一致'
    dmg_path = APP_UPDATES_DIR / f'verified-{version}.dmg'
    if dmg_path.is_symlink() or not dmg_path.is_file():
        return False, '缺少已校验的安装包 DMG，请重新下载更新'
    try:
        if _app_sha256_file(dmg_path).lower() != signed_sha:
            return False, '已保存安装包 DMG 的 SHA-256 与签名清单不一致，请重新下载'
    except Exception as e:
        return False, f'读取安装包 DMG 失败：{e}'
    staged_dir = APP_UPDATES_DIR / 'staged' / version
    try:
        _app_stage_from_dmg(dmg_path, version, staged_dir)
        _app_validate_bundle(staged_dir / 'Claude Helm.app', version)
    except Exception as e:
        return False, f'从已签名 DMG 重新暂存失败：{e}'
    return True, ''


def _app_txn_paths():
    return APP_UPDATES_DIR / 'update_txn.json', APP_UPDATES_DIR / 'update.log.txn'


def _app_read_txn_phase():
    try:
        _meta, pf = _app_txn_paths()
        if not pf.is_file() or pf.is_symlink():
            return ''
        for line in pf.read_text(encoding='utf-8', errors='ignore').splitlines():
            if line.startswith('phase='):
                return line.split('=', 1)[1].strip()
    except Exception:
        pass
    return ''


def _app_clear_txn():
    for p in _app_txn_paths():
        try:
            if p.is_symlink() or p.is_file():
                p.unlink()
        except Exception:
            pass


_APP_RECOVERY_DONE = False


def _app_recover_pending_txn():
    """启动时核对上次中断的更新事务；只有在拿不到 helper 的更新锁（无活跃更新器）时才处理。"""
    global _APP_RECOVERY_DONE
    if _APP_RECOVERY_DONE:
        return
    meta_path = APP_UPDATES_DIR / 'update_txn.json'
    if not meta_path.is_file() or meta_path.is_symlink():
        _APP_RECOVERY_DONE = True
        return
    lock = _app_try_lock()
    if not lock:
        return
    try:
        meta = json.loads(meta_path.read_text(encoding='utf-8'))
        phase = _app_read_txn_phase()
        cur_bundle = _app_bundle_path()
        app_path = Path(str(meta.get('app_path') or ''))
        if not cur_bundle or not app_path.is_dir() or Path(cur_bundle).resolve() != app_path.resolve():
            return
        from_v = str(meta.get('from') or '')
        to_v = str(meta.get('to') or '')
        backup = Path(str(meta.get('backup_app') or ''))
        backup_safe = str(backup) if _app_is_safe_subpath(backup, APP_UPDATES_DIR / 'backup') else ''
        inst = ''
        try:
            info = _app_read_plist(app_path / 'Contents' / 'Info.plist')
            inst = str(info.get('CFBundleShortVersionString') or '').strip().lstrip('vV')
        except Exception:
            pass
        if phase == 'done':
            _app_clear_txn()
            return
        rollback_phase = (phase.startswith('rollback') or phase == 'rolled_back')
        if inst == to_v and re.fullmatch(r'\d+\.\d+\.\d+', to_v) and not rollback_phase:
            try:
                _app_validate_bundle(app_path, to_v)
                ok = True
            except Exception as e:
                ok = False
                _app_safe_write_text(
                    APP_UPDATES_DIR / 'last_apply.txt',
                    f'ok=0\nerror=recovery_required_{str(e)[:60]}\nrollback=failed\nfrom={from_v}\nto={to_v}\nts={int(time.time())}\nbackup={backup_safe}\n', 0o600)
            if ok:
                _app_safe_write_text(
                    APP_UPDATES_DIR / 'last_apply.txt',
                    f'ok=1\nerror=recovered_after_interrupt\nrollback=none\nfrom={from_v}\nto={to_v}\nts={int(time.time())}\nbackup={backup_safe}\n', 0o600)
                sd = APP_UPDATES_DIR / 'staged' / to_v
                if sd.is_dir() and not sd.is_symlink() and _app_is_safe_subpath(sd, APP_UPDATES_DIR / 'staged'):
                    shutil.rmtree(sd, ignore_errors=True)
                try:
                    vd = APP_UPDATES_DIR / f'verified-{to_v}.dmg'
                    if vd.is_file() and not vd.is_symlink():
                        vd.unlink()
                except Exception:
                    pass
            _app_clear_txn()
            return
        if inst == to_v and rollback_phase:
            _app_safe_write_text(
                APP_UPDATES_DIR / 'last_apply.txt',
                f'ok=0\nerror=rollback_failed_recovery_required\nrollback=failed\nfrom={from_v}\nto={to_v}\nts={int(time.time())}\nbackup={backup_safe}\n', 0o600)
            _app_clear_txn()
            return
        if inst == from_v:
            _app_clear_txn()
            return
        _app_safe_write_text(
            APP_UPDATES_DIR / 'last_apply.txt',
            f'ok=0\nerror=recovery_required_version_mismatch\nrollback=failed\nfrom={from_v}\nto={to_v}\nts={int(time.time())}\nbackup={backup_safe}\n', 0o600)
        _app_clear_txn()
    except Exception:
        pass
    finally:
        _app_release_lock()
        _APP_RECOVERY_DONE = True


def _app_restore_script_text(swap_tool, app_path, backup_app, old_ver):
    return (
        '#!/bin/sh\nset -u\n'
        f'SWAP={shlex.quote(str(swap_tool))}\n'
        f'APP={shlex.quote(str(app_path))}\n'
        f'BAK={shlex.quote(str(backup_app))}\n'
        f'OLD_VER={shlex.quote(str(old_ver))}\n'
        'verify_app() {\n'
        '  _va="$1"; _vwant="$2"\n'
        '  [ -d "$_va" ] || return 1\n'
        '  codesign --verify --deep --strict "$_va" >/dev/null 2>&1 || return 1\n'
        '  _gv="$(defaults read "$_va/Contents/Info" CFBundleShortVersionString 2>/dev/null || true)"\n'
        '  _gi="$(defaults read "$_va/Contents/Info" CFBundleIdentifier 2>/dev/null || true)"\n'
        '  [ "$_gv" = "$_vwant" ] && [ "$_gi" = "com.li-start363.claude-helm" ]\n'
        '}\n'
        'if ! verify_app "$BAK" "$OLD_VER"; then echo "备份缺失、损坏或版本不符，拒绝恢复" >&2; exit 1; fi\n'
        'if verify_app "$APP" "$OLD_VER"; then echo "当前已为旧版本，无需恢复"; open "$APP" >/dev/null 2>&1 || true; exit 0; fi\n'
        'PARENT="$(dirname "$APP")"; BASE="$(basename "$APP")"; TMP="$PARENT/.$BASE.restore-$$"\n'
        'rm -rf "$TMP" 2>/dev/null || true\n'
        'if ! ditto "$BAK" "$TMP" 2>/dev/null || ! verify_app "$TMP" "$OLD_VER"; then rm -rf "$TMP" 2>/dev/null || true; echo "恢复副本创建或校验失败" >&2; exit 1; fi\n'
        'if [ -d "$APP" ]; then\n'
        '  if [ -x "$SWAP" ] && "$SWAP" swap "$TMP" "$APP" >/dev/null 2>&1; then\n'
        '    if ! verify_app "$APP" "$OLD_VER"; then echo "换回后校验失败" >&2; exit 1; fi\n'
        '    rm -rf "$TMP" 2>/dev/null || true\n'
        '  else rm -rf "$TMP" 2>/dev/null || true; echo "原子恢复失败（缺少 helm-swap 或换位失败）" >&2; exit 1; fi\n'
        'else\n'
        '  if ! mv "$TMP" "$APP" 2>/dev/null; then ditto "$TMP" "$APP" 2>/dev/null || { rm -rf "$TMP" 2>/dev/null || true; echo "恢复旧版失败" >&2; exit 1; }; rm -rf "$TMP" 2>/dev/null || true; fi\n'
        '  if ! verify_app "$APP" "$OLD_VER"; then echo "恢复后校验失败" >&2; exit 1; fi\n'
        'fi\n'
        'open "$APP" >/dev/null 2>&1 || true\n'
        'exit 0\n'
    )


def _app_update_apply(d=None):
    d = d if isinstance(d, dict) else {}
    token = str(d.get('token') or '')
    want_ver = str(d.get('version') or '').lstrip('vV')
    with APP_UPDATE_LOCK:
        if APP_UPDATE.get('phase') == 'applying':
            return {'ok': False, 'error': '正在应用更新，请稍候', 'update': dict(APP_UPDATE)}
        _app_update_restore_locked()
        if APP_UPDATE.get('phase') != 'ready':
            return {'ok': False, 'error': '没有已下载并校验完成的新版本', 'update': dict(APP_UPDATE)}
        if (not token or token != APP_UPDATE.get('confirm_token')
                or float(APP_UPDATE.get('confirm_expires') or 0) < time.time()):
            return {'ok': False, 'error': '更新确认已失效，请重新确认更新', 'update': _app_update_state()}
        version = str(APP_UPDATE.get('version') or '')
        if not want_ver or want_ver != version:
            return {'ok': False, 'error': '确认的版本缺失或与暂存版本不一致，请重新检查更新', 'update': _app_update_state()}
        if (time.time() - float(APP_UPDATE.get('staged_ts') or 0.0)) > APP_STAGED_TTL:
            with APP_UPDATE_LOCK:
                APP_UPDATE.update({'phase': 'error', 'error': '暂存更新已过期，请重新检查更新',
                                   'message': '更新已过期', 'staged_app': '', 'staged_dir': ''})
            return {'ok': False, 'error': '暂存更新已超过 24 小时有效期，请重新检查更新', 'update': _app_update_state()}
        staged_dir = APP_UPDATES_DIR / 'staged' / version
        staged_app = staged_dir / 'Claude Helm.app'
        bundle = _app_bundle_path()
        if not bundle:
            return {'ok': False, 'error': '当前不是 macOS App 运行模式，无法自动安装', 'update': dict(APP_UPDATE)}
        if (staged_dir.is_symlink() or staged_app.is_symlink() or not staged_app.is_dir()
                or not _app_is_safe_subpath(staged_dir, APP_UPDATES_DIR / 'staged')
                or not _app_is_safe_subpath(staged_app, staged_dir)):
            with APP_UPDATE_LOCK:
                APP_UPDATE.update({'phase': 'error', 'error': '暂存的更新包不存在或路径异常，请重新下载',
                                   'message': '更新失败'})
            return {'ok': False, 'error': '暂存的更新包不存在或路径异常，请重新检查更新', 'update': dict(APP_UPDATE)}
        try:
            ok_tx, tx_err = _app_verify_staged_transaction(
                version, str(APP_UPDATE.get('asset_name') or ''), str(APP_UPDATE.get('sha256') or ''))
            if not ok_tx:
                raise ValueError(tx_err)
            _app_validate_bundle(staged_app, version)
            cur_v, new_v = _semver_tuple(_app_version()), _semver_tuple(version)
            if not (new_v and cur_v and new_v > cur_v):
                raise ValueError('暂存版本号无效或不是升级版本')
        except Exception as e:
            with APP_UPDATE_LOCK:
                APP_UPDATE.update({'phase': 'error', 'error': str(e), 'message': '更新失败'})
            return {'ok': False, 'error': str(e), 'update': _app_update_state()}
        app_path = Path(bundle)
        try:
            inst_info = _app_read_plist(app_path / 'Contents' / 'Info.plist')
            inst_v = _semver_tuple(str(inst_info.get('CFBundleShortVersionString') or ''))
            cur_v = _semver_tuple(_app_version())
            if str(inst_info.get('CFBundleIdentifier') or '') != APP_BUNDLE_ID or inst_v != cur_v:
                raise ValueError('安装位置上的 App 与当前运行版本不一致（可能已被移动或替换），已取消更新；请重新打开 App 再试')
        except Exception as e:
            return {'ok': False, 'error': str(e), 'update': _app_update_state()}
        if not os.access(str(app_path.parent), os.W_OK):
            return {'ok': False,
                    'error': f'没有写入 {app_path.parent} 的权限；请把 Claude Helm 移到可写目录，或到发布页手动下载安装',
                    'update': _app_update_state()}
        swap_src = app_path / 'Contents' / 'MacOS' / 'helm-swap'
        if swap_src.is_symlink() or not swap_src.is_file() or not os.access(str(swap_src), os.X_OK):
            return {'ok': False, 'error': '缺少更新交换工具（helm-swap），已取消更新；请手动重新安装新版 App',
                    'update': dict(APP_UPDATE)}
        pid = _app_pid()
        if not pid:
            return {'ok': False, 'error': '无法定位 Claude Helm App 进程；请手动退出 App 后再打开完成更新',
                    'update': dict(APP_UPDATE)}
        work = _app_active_work_summary()
        if (work.get('unknown') or work.get('managed_windows') or work.get('pending_messages')) and not d.get('confirm_active'):
            if work.get('unknown'):
                msg = '暂时无法确认当前活跃窗口/待发消息状态；更新可能中断它们，请确认后重试'
            else:
                msg = f'当前有 {work["managed_windows"]} 个运行中的托管窗口、{work["pending_messages"]} 条待发消息；更新会中断它们，请确认后重试'
            return {'ok': False, 'error': msg, 'active_work': work, 'update': _app_update_state()}
        lock = _app_try_lock()
        if not lock:
            return {'ok': False, 'error': '另一个更新事务正在进行，请稍候', 'update': _app_update_state()}
        APP_UPDATE.update({'phase': 'applying', 'percent': 100,
                           'message': '正在准备重启并安装…', 'error': '',
                           'confirm_token': '', 'confirm_expires': 0.0})
    try:
        _app_ensure_updates_dir()
        ts_tag = time.strftime('%Y%m%d-%H%M%S')
        backup_dir = APP_UPDATES_DIR / 'backup'
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_app = backup_dir / f'Claude Helm.app.{_app_version()}-{ts_tag}.bak'
        snap = _app_snapshot_configs(ts_tag)
        _app_prune_updates(version)
        swap_tool = ''
        cand = app_path / 'Contents' / 'MacOS' / 'helm-swap'
        dst_tool = APP_UPDATES_DIR / 'helm-swap'
        if dst_tool.is_symlink():
            dst_tool.unlink()
        shutil.copyfile(cand, dst_tool)
        os.chmod(dst_tool, 0o700)
        swap_tool = str(dst_tool)
        helper = APP_UPDATES_DIR / 'helm_updater.sh'
        _app_safe_write_text(helper, UPDATER_SH, 0o700)
        log_path = APP_UPDATES_DIR / 'update.log'
        result_path = APP_UPDATES_DIR / 'last_apply.txt'
        # 写一份独立恢复入口，供极端情况下（App 无法启动）在终端恢复备份
        restore_sh = APP_UPDATES_DIR / 'restore_backup.sh'
        restore_body = _app_restore_script_text(swap_tool, app_path, backup_app, _app_version())
        _app_safe_write_text(restore_sh, restore_body, 0o700)
        args = ['/bin/sh', str(helper), str(pid), str(os.getpid()), str(app_path),
                str(staged_app), str(backup_app), str(log_path), str(result_path),
                _app_version(), version, str(staged_dir), swap_tool, str(SERVER_PORT)]
        popen_kwargs = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
        fd = lock.fileno() if (lock is not True and hasattr(lock, 'fileno')) else None
        if fd is not None:
            popen_kwargs['pass_fds'] = (fd,)
        with APP_UPDATE_LOCK:
            APP_UPDATE.update({'config_backup': snap})
        meta_path, phase_path = _app_txn_paths()
        _app_safe_write_text(meta_path, json.dumps({
            'version': 1, 'from': _app_version(), 'to': version,
            'app_path': str(app_path), 'backup_app': str(backup_app),
            'asset_name': str(APP_UPDATE.get('asset_name') or ''),
            'sha256': str(APP_UPDATE.get('sha256') or ''),
            'ts': time.time(),
        }, ensure_ascii=False), 0o600)
        _app_safe_write_text(phase_path, 'phase=prepared\n', 0o600)
        proc = subprocess.Popen(args, **popen_kwargs)
        if proc is not None:
            try:
                time.sleep(0.15)
                if proc.poll() is not None:
                    res = _app_read_last_apply() or {}
                    raise RuntimeError('更新器提前退出：' + (str(res.get('error') or '未知原因')))
            except Exception:
                _app_release_lock()
                raise
            # 把跨进程锁交给 helper 继承（关闭父进程副本后，helper 仍持有）
            if fd is not None:
                global _APP_FLOCK_FILE
                _APP_FLOCK_FILE = None
                try:
                    lock.close()
                except Exception:
                    pass
        else:
            _app_release_lock()
        return {'ok': True, 'quit': True, 'update': _app_update_state(),
                'message': '更新器已启动，Claude Helm 即将退出并重新打开'}
    except Exception as e:
        _app_release_lock()
        _app_clear_txn()
        with APP_UPDATE_LOCK:
            APP_UPDATE.update({'phase': 'ready', 'message': '准备更新失败，可重试',
                               'error': f'启动更新器失败：{e}'})
        return {'ok': False, 'error': f'启动更新器失败：{e}', 'update': _app_update_state()}


def _app_quit():
    if APP_UPDATE.get('phase') != 'applying':
        return {'ok': False, 'error': '当前没有处于应用阶段的更新事务，拒绝退出请求'}
    pid = _app_pid()
    if not pid:
        return {'ok': False, 'error': '未找到 Claude Helm App 进程；请手动退出并重新打开应用'}
    def _do():
        time.sleep(0.35)
        try:
            os.kill(pid, signal.SIGTERM)
        except Exception:
            pass
    threading.Thread(target=_do, daemon=True).start()
    return {'ok': True, 'message': 'Claude Helm 即将退出'}


def _onboard_prereqs():
    return [_cmd_ver('git'), _cmd_ver('node'), _cmd_ver('npm')]


def _onboard_public():
    with ONBOARD_LOCK:
        j = dict(ONBOARD_JOB)
        j['logs'] = list(j.get('logs') or [])[-20:]
    return j


def _onboarding_status():
    cli = _cli_detect()
    try:
        ch = _current_channel_full()
    except Exception:
        ch = {}
    arch = ''
    try:
        arch = os.uname().machine
    except Exception:
        pass
    return {'needs_onboarding': not cli['found'], 'cli': cli,
            'prereqs': _onboard_prereqs(), 'brew': bool(shutil.which('brew')),
            'provider_configured': bool(ch.get('model') and ch.get('base_url')),
            'job': _onboard_public(), 'steps': ONBOARD_STEPS,
            'platform': {'os': 'macOS' if sys.platform == 'darwin' else sys.platform, 'arch': arch},
            'ts': time.time()}


def _onboard_log(msg, progress=None, step_index=None, step=None):
    with ONBOARD_LOCK:
        if msg:
            logs = ONBOARD_JOB.get('logs') or []
            logs.append(str(msg))
            if len(logs) > 40:
                del logs[:-40]
            ONBOARD_JOB['logs'] = logs
        if progress is not None:
            ONBOARD_JOB['progress'] = max(0, min(100, int(progress)))
        if step_index is not None:
            ONBOARD_JOB['step_index'] = int(step_index)
        if step is not None:
            ONBOARD_JOB['step'] = step


def _onboard_run(cmd, timeout=600):
    p = subprocess.Popen(cmd, cwd=str(HOME), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, bufsize=1, encoding='utf-8', errors='replace')
    out = []
    try:
        for line in p.stdout:
            line = line.strip()
            if line:
                out.append(line)
                if len(out) > 80:
                    out = out[-80:]
                _onboard_log('  ' + line[:160])
        rc = p.wait(timeout=timeout)
    except Exception:
        try:
            p.kill()
        except Exception:
            pass
        raise
    return rc, '\n'.join(out)


def _onboarding_start(d=None):
    d = d if isinstance(d, dict) else {}
    with ONBOARD_LOCK:
        if ONBOARD_JOB.get('status') == 'running':
            return {'ok': True, 'id': ONBOARD_JOB.get('id'), 'running': True}
        pre = d.get('prereqs') if isinstance(d.get('prereqs'), list) else []
        pre = [str(x) for x in pre if str(x) in ('git', 'node', 'npm')]
        jid = uuid.uuid4().hex[:10]
        ONBOARD_JOB.update({'id': jid, 'status': 'running', 'progress': 2, 'step_index': 0,
                            'step': ONBOARD_STEPS[0], 'logs': ['开始初始化…'], 'error': '',
                            'started': time.time(), 'finished': 0})
    threading.Thread(target=_onboarding_worker, args=(jid, pre), daemon=True).start()
    return {'ok': True, 'id': jid, 'running': True}


def _onboarding_worker(jid, prereqs):
    global CLAUDE_BIN

    def fail(msg):
        with ONBOARD_LOCK:
            if ONBOARD_JOB.get('id') != jid:
                return
            ONBOARD_JOB['status'] = 'error'
            ONBOARD_JOB['error'] = msg
            ONBOARD_JOB['finished'] = time.time()
            ONBOARD_JOB['logs'].append('失败：' + msg)

    try:
        _onboard_log('检查本机环境…', 5, 0, ONBOARD_STEPS[0])
        if prereqs:
            _onboard_log('准备安装前置组件：' + '、'.join(prereqs), 12, 1, ONBOARD_STEPS[1])
            brew = shutil.which('brew')
            for i, pid in enumerate(prereqs):
                pct = 12 + int(20 * (i + 1) / max(1, len(prereqs)))
                if shutil.which(pid):
                    _onboard_log(pid + ' 已存在，跳过', pct, 1, ONBOARD_STEPS[1])
                    continue
                if not brew:
                    _onboard_log('未找到 Homebrew，无法自动安装 ' + pid + '（可手动安装后重试）', pct, 1, ONBOARD_STEPS[1])
                    continue
                formula = 'node' if pid in ('node', 'npm') else pid
                _onboard_log('使用 Homebrew 安装 ' + formula + '…', pct, 1, ONBOARD_STEPS[1])
                rc, _ = _onboard_run([brew, 'install', formula])
                _onboard_log(('已安装 ' if rc == 0 else '安装未成功（退出码 %s）' % rc) + formula, pct, 1, ONBOARD_STEPS[1])
        _onboard_log('检查 Claude Code CLI…', 35, 2, ONBOARD_STEPS[2])
        cli = _cli_detect()
        if not cli['found']:
            npm = shutil.which('npm')
            curl = shutil.which('curl')
            bashp = shutil.which('bash') or '/bin/bash'
            if npm:
                _onboard_log('正在通过 npm 安装 @anthropic-ai/claude-code…', 40, 2, ONBOARD_STEPS[2])
                rc, outp = _onboard_run([npm, 'install', '-g', '@anthropic-ai/claude-code'])
            elif curl:
                _onboard_log('正在运行官方安装脚本安装 Claude Code CLI…', 40, 2, ONBOARD_STEPS[2])
                rc, outp = _onboard_run([bashp, '-lc', 'curl -fsSL https://claude.ai/install.sh | bash'])
            else:
                fail('未找到 npm 或 curl，无法自动安装 Claude Code CLI，请手动安装后重试')
                return
            _onboard_log('安装命令结束（退出码 %s），重新检测 CLI…' % rc, 70, 2, ONBOARD_STEPS[2])
            cli = _cli_detect()
            if not cli['found']:
                tail = (outp or '').strip().splitlines()[-1][:200] if outp else ''
                fail('自动安装后仍未检测到 claude 命令' + ('：' + tail if tail else ''))
                return
        else:
            _onboard_log('已检测到 Claude Code CLI：' + (cli.get('bin') or ''), 70, 2, ONBOARD_STEPS[2])
        _onboard_log('自动完成基础配置…', 78, 3, ONBOARD_STEPS[3])
        try:
            (HOME / '.claude').mkdir(parents=True, exist_ok=True)
            (HOME / '.config' / 'claude-local-view').mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        if cli.get('bin'):
            CLAUDE_BIN = cli['bin']
        ver = cli.get('version') or ''
        _onboard_log('Claude Code CLI 就绪' + ((' · ' + ver) if ver else ''), 88, 3, ONBOARD_STEPS[3])
        with ONBOARD_LOCK:
            if ONBOARD_JOB.get('id') != jid:
                return
            ONBOARD_JOB.update({'status': 'done', 'progress': 100, 'step_index': 4, 'step': ONBOARD_STEPS[4],
                                'finished': time.time()})
            ONBOARD_JOB['logs'].append('安装与基础配置完成，请填写 API 与供应商。')
    except Exception as e:
        fail('初始化异常：%s' % e)


# ---- 记忆 / Skills 精简优化（本地 CLI 只读分析 → 出建议 → 用户确认后应用）----
MEM_OPT_LOCK = threading.Lock()
MEM_OPT_JOB = {
    'id': '', 'status': 'idle', 'started': 0, 'finished': 0, 'done': 0,
    'logs': [], 'result_text': '', 'result': None, 'error': '', 'proc': None, 'applied': None,
}


def _mem_opt_inventory():
    md = _memory_dir()
    mem_files = sorted(str(p) for p in md.glob('*.md')) if md.is_dir() else []
    skill_files = []
    if SKILLS_DIR.is_dir():
        for d in sorted(SKILLS_DIR.iterdir()):
            f = d / 'SKILL.md'
            if d.is_dir() and f.is_file():
                skill_files.append(str(f))
    return mem_files, skill_files


def _mem_opt_prompt():
    mem_files, skill_files = _mem_opt_inventory()
    mem_dir = str(_memory_dir())
    sk_dir = str(SKILLS_DIR)
    lines = [
        '你是「记忆与 Skills 精简优化」助手。请只读分析本机的记忆文件与 Skills，找出冗余、重复、冲突以及可融合、可精简的地方，并给出可执行的优化方案。',
        '【重要约束】只读分析：只能使用 Read / Glob / Grep / LS 等只读工具，禁止写入、修改或删除任何文件，禁止运行 Bash 命令，禁止联网。',
        '记忆目录：' + mem_dir,
        '记忆文件（含索引 MEMORY.md）：',
    ]
    lines += ['- ' + x for x in mem_files] or ['（无）']
    lines += ['Skills 目录：' + sk_dir + '（每个子目录一个 Skill，核心文件是 SKILL.md）', 'Skills 文件：']
    lines += ['- ' + x for x in skill_files] or ['（无）']
    lines += [
        '任务：',
        '1) 逐项检查记忆条目之间、Skills 之间、以及记忆与 Skills 之间是否有重复、高度相似、可合并、可压缩、可删除或相互冲突的内容；',
        '2) 只对有明确依据的冗余给出建议，不要为凑数硬拆；没有就留空；',
        '3) 给出最终可执行的修改方案：只在确有必要时给出 operations（write 必须提供修改后的完整文件内容；delete 只在确认合并/移除后给出）；',
        '4) operations 的 path 必须使用上面列出的绝对路径；不要修改未列出的文件；',
        '5) 保留原文件的有效信息与 frontmatter，合并时不要丢关键细节；',
        '【输出格式】只输出一个 JSON 对象（可放在 ```json 代码块中），不要输出其它解释文字：',
        '{"summary":"一句话总结","suggestions":[{"type":"merge|shorten|dedupe|move","targets":["文件路径"],"reason":"依据","proposal":"具体建议"}],"operations":[{"op":"write","path":"绝对路径","content":"完整新内容"},{"op":"delete","path":"绝对路径"}]}',
    ]
    return '\n'.join(lines)


def _mem_opt_parse_plan(text):
    if not isinstance(text, str) or not text.strip():
        return None
    t = text.strip()
    m = re.search(r'```(?:json)?\s*(\{.*\})\s*```', t, re.S)
    if m:
        t = m.group(1)
    obj = None
    try:
        obj = json.loads(t)
    except Exception:
        i, j = t.find('{'), t.rfind('}')
        if i >= 0 and j > i:
            try:
                obj = json.loads(t[i:j + 1])
            except Exception:
                obj = None
    if not isinstance(obj, dict):
        return None
    sugg = obj.get('suggestions')
    ops = obj.get('operations')
    if sugg is None:
        sugg = []
    if ops is None:
        ops = []
    if not isinstance(sugg, list) or not isinstance(ops, list):
        return None
    out_s = []
    for it in sugg[:40]:
        if not isinstance(it, dict):
            continue
        tg = it.get('targets') or []
        if isinstance(tg, str):
            tg = [tg]
        out_s.append({'type': str(it.get('type') or 'suggest')[:20],
                      'targets': [str(x) for x in (tg if isinstance(tg, list) else [])][:12],
                      'reason': str(it.get('reason') or '')[:600],
                      'proposal': str(it.get('proposal') or '')[:1200]})
    out_o = []
    for op in ops[:50]:
        if not isinstance(op, dict):
            continue
        k = str(op.get('op') or '').strip().lower()
        pth = str(op.get('path') or '').strip()
        if k in ('write', 'delete') and pth:
            out_o.append({'op': k, 'path': pth, 'content': str(op.get('content') or '')})
    return {'summary': str(obj.get('summary') or '')[:1000], 'suggestions': out_s, 'operations': out_o}


def _mem_opt_allowed_path(raw):
    try:
        if not raw or '..' in Path(str(raw)).parts:
            return None
        p = Path(str(raw)).expanduser()
        if not p.is_absolute():
            return None
        rp = p.resolve()
        ok = False
        for root in (_memory_dir().resolve(), SKILLS_DIR.resolve()):
            try:
                rp.relative_to(root)
                ok = True
                break
            except Exception:
                continue
        if not ok or rp.suffix.lower() != '.md':
            return None
        return rp
    except Exception:
        return None


def _mem_opt_log(msg):
    msg = re.sub(r'\s+', ' ', str(msg or '')).strip()
    if not msg:
        return
    if len(msg) > 140:
        msg = msg[:140] + '…'
    with MEM_OPT_LOCK:
        logs = MEM_OPT_JOB.get('logs') or []
        if not logs or logs[-1] != msg:
            logs.append(msg)
            if len(logs) > 40:
                del logs[:-40]
            MEM_OPT_JOB['logs'] = logs
        MEM_OPT_JOB['done'] = (MEM_OPT_JOB.get('done') or 0) + 1


def _mem_opt_reader(job_id, proc):
    stderr_txt = ''
    try:
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except Exception:
                _mem_opt_log(line[:140])
                continue
            typ = o.get('type')
            if typ == 'assistant':
                msg = o.get('message') or {}
                for b in (msg.get('content') or []):
                    if not isinstance(b, dict):
                        continue
                    if b.get('type') == 'tool_use':
                        inp = b.get('input') or {}
                        arg = inp.get('file_path') or inp.get('path') or inp.get('pattern') or inp.get('query') or ''
                        _mem_opt_log('查看：' + str(b.get('name') or '工具') + (' ' + str(arg) if arg else ''))
                    elif b.get('type') == 'text':
                        txt = str(b.get('text') or '').strip()
                        if txt:
                            _mem_opt_log(txt)
            elif typ == 'result':
                txt = o.get('result')
                if isinstance(txt, list):
                    txt = ''.join(x.get('text', '') for x in txt if isinstance(x, dict))
                with MEM_OPT_LOCK:
                    MEM_OPT_JOB['result_text'] = txt if isinstance(txt, str) else ''
                    if o.get('is_error'):
                        MEM_OPT_JOB['error'] = str(o.get('subtype') or '优化进程返回错误')
    except Exception:
        pass
    try:
        if proc.stderr is not None:
            stderr_txt = proc.stderr.read() or ''
    except Exception:
        pass
    rc = proc.wait()
    with MEM_OPT_LOCK:
        if MEM_OPT_JOB.get('id') != job_id or MEM_OPT_JOB.get('status') == 'cancelled':
            return
        res_text = MEM_OPT_JOB.get('result_text') or ''
        plan = _mem_opt_parse_plan(res_text)
        MEM_OPT_JOB['finished'] = time.time()
        if plan is not None and not MEM_OPT_JOB.get('error'):
            MEM_OPT_JOB['result'] = plan
            MEM_OPT_JOB['status'] = 'done'
        else:
            MEM_OPT_JOB['status'] = 'error'
            if not MEM_OPT_JOB.get('error'):
                MEM_OPT_JOB['error'] = ('优化进程退出码 %s' % rc) + (('：' + stderr_txt.strip()[-300:]) if stderr_txt.strip() else '') if rc != 0 else '未解析到优化建议结果'
            if not res_text.strip() and stderr_txt.strip():
                MEM_OPT_JOB['result_text'] = stderr_txt.strip()[-1500:]


def _memory_optimize_start(d=None):
    with MEM_OPT_LOCK:
        proc = MEM_OPT_JOB.get('proc')
        if MEM_OPT_JOB.get('status') == 'running' and proc is not None and proc.poll() is None:
            return {'ok': True, 'id': MEM_OPT_JOB.get('id'), 'running': True}
        job_id = uuid.uuid4().hex[:10]
        MEM_OPT_JOB.update({'id': job_id, 'status': 'running', 'started': time.time(), 'finished': 0,
                            'done': 0, 'logs': ['开始检查记忆与 Skills…'], 'result_text': '',
                            'result': None, 'error': '', 'proc': None, 'applied': None})
    cmd = [CLAUDE_BIN, '-p', '--output-format', 'stream-json', '--verbose']
    try:
        proc = subprocess.Popen(cmd, cwd=str(HOME), env=os.environ.copy(), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1,
                                encoding='utf-8', errors='replace')
    except Exception as e:
        with MEM_OPT_LOCK:
            MEM_OPT_JOB.update({'status': 'error', 'error': '无法启动优化进程：%s' % e, 'finished': time.time()})
        return {'ok': False, 'error': '无法启动优化进程：%s' % e}
    with MEM_OPT_LOCK:
        MEM_OPT_JOB['proc'] = proc
    try:
        proc.stdin.write(_mem_opt_prompt())
        proc.stdin.close()
    except Exception:
        pass
    threading.Thread(target=_mem_opt_reader, args=(job_id, proc), daemon=True).start()
    return {'ok': True, 'id': job_id, 'status': 'running', 'running': True}


def _memory_optimize_status():
    with MEM_OPT_LOCK:
        j = MEM_OPT_JOB
        proc = j.get('proc')
        alive = bool(proc is not None and proc.poll() is None)
        started = j.get('started') or 0
        finished = j.get('finished') or 0
        elapsed = round((finished or time.time()) - started, 1) if started else 0
        out = {'id': j.get('id'), 'status': j.get('status'), 'started': started, 'finished': finished,
               'elapsed': elapsed, 'done': j.get('done') or 0, 'logs': list((j.get('logs') or [])[-12:]),
               'result': j.get('result'), 'error': j.get('error') or '', 'applied': j.get('applied'),
               'alive': alive}
        if j.get('status') in ('error',):
            out['raw'] = (j.get('result_text') or '')[:4000]
        return out


def _memory_optimize_cancel():
    with MEM_OPT_LOCK:
        if MEM_OPT_JOB.get('status') != 'running':
            return {'ok': True, 'status': MEM_OPT_JOB.get('status')}
        proc = MEM_OPT_JOB.get('proc')
        MEM_OPT_JOB['status'] = 'cancelled'
        MEM_OPT_JOB['finished'] = time.time()
        try:
            if proc is not None and proc.poll() is None:
                proc.terminate()
        except Exception:
            pass
    return {'ok': True, 'status': 'cancelled'}


def _memory_optimize_apply(d):
    with MEM_OPT_LOCK:
        jid = str(d.get('job_id') or '')
        if jid and MEM_OPT_JOB.get('id') != jid:
            return {'ok': False, 'error': '优化任务已变化，请查看最新结果'}
        if MEM_OPT_JOB.get('status') != 'done' or not MEM_OPT_JOB.get('result'):
            return {'ok': False, 'error': '没有可应用的优化结果'}
        ops = list((MEM_OPT_JOB.get('result') or {}).get('operations') or [])
    if not ops:
        return {'ok': False, 'error': '没有需要应用的修改'}
    valid = []
    for op in ops:
        rp = _mem_opt_allowed_path(op.get('path') or '')
        if rp is None:
            continue
        if op.get('op') == 'write':
            c = op.get('content')
            if isinstance(c, str) and len(c) <= 2_000_000:
                valid.append({'op': 'write', 'path': rp, 'content': c})
        elif op.get('op') == 'delete':
            valid.append({'op': 'delete', 'path': rp})
    if not valid:
        return {'ok': False, 'error': '优化方案中的修改路径均不在允许范围（记忆 / Skills 目录）内'}
    snap = ''
    try:
        bdir = HOME / '.claude' / ('snapshot-%s-memory-optimize' % time.strftime('%Y%m%d-%H%M%S'))
        bdir.mkdir(parents=True, exist_ok=True)
        if _memory_dir().is_dir():
            shutil.copytree(_memory_dir(), bdir / 'memory', dirs_exist_ok=True)
        if SKILLS_DIR.is_dir():
            shutil.copytree(SKILLS_DIR, bdir / 'skills', dirs_exist_ok=True)
        snap = str(bdir)
    except Exception as e:
        return {'ok': False, 'error': '快照失败，未应用修改：%s' % e}
    applied = 0
    failed = []
    for op in valid:
        try:
            if op['op'] == 'write':
                op['path'].parent.mkdir(parents=True, exist_ok=True)
                op['path'].write_text(op['content'], encoding='utf-8')
            elif op['path'].is_file():
                op['path'].unlink()
            applied += 1
        except Exception as e:
            failed.append('%s：%s' % (op['path'].name, e))
    res = {'ok': applied > 0, 'applied': applied, 'total': len(valid), 'backup': snap, 'failed': failed}
    with MEM_OPT_LOCK:
        MEM_OPT_JOB['applied'] = res
        if applied > 0:
            MEM_OPT_JOB['status'] = 'applied'
    return res


# ---- 本视图定时任务（发给指定窗口）----
CTASK_LOCK = threading.Lock()
TASK_ARCHIVE_TTL = 24 * 3600          # 一次性任务归档保留 24 小时，超时自动删除
ARCHIVE_LOCK = threading.Lock()


def _task_archive_path():
    return CUSTOM_TASKS.parent / 'task_archive.json'


def _task_archive_load():
    try:
        p = _task_archive_path()
        if not p.is_file():
            return []
        d = json.loads(p.read_text(encoding='utf-8'))
        items = d.get('archive') if isinstance(d, dict) else d
        return [x for x in (items or []) if isinstance(x, dict)]
    except Exception:
        return []


def _task_archive_save(items):
    try:
        p = _task_archive_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + '.tmp')
        tmp.write_text(json.dumps({'archive': items}, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(tmp, p)
    except Exception as e:
        _log_err('task archive save', e)


def _task_archive_add(record, now=None):
    now = time.time() if now is None else float(now)
    with ARCHIVE_LOCK:
        items = _task_archive_load()
        items.append(record)
        items = [x for x in items if now - float(x.get('archivedAt') or 0) < TASK_ARCHIVE_TTL]
        _task_archive_save(items)


def _task_archive_purge(now=None):
    now = time.time() if now is None else float(now)
    with ARCHIVE_LOCK:
        items = _task_archive_load()
        kept = [x for x in items if now - float(x.get('archivedAt') or 0) < TASK_ARCHIVE_TTL]
        if len(kept) != len(items):
            _task_archive_save(kept)
        return kept


def _custom_tasks_load():
    try:
        d = json.loads(CUSTOM_TASKS.read_text(encoding='utf-8'))
        return d.get('tasks', []) if isinstance(d, dict) else []
    except Exception:
        return []


def _custom_tasks_save(tasks):
    try:
        CUSTOM_TASKS.parent.mkdir(parents=True, exist_ok=True)
        CUSTOM_TASKS.write_text(json.dumps({'tasks': tasks}, ensure_ascii=False, indent=2), encoding='utf-8')
    except Exception:
        pass


def _cron_field_match(field, value, min_v, max_v):
    field = str(field or '*').strip()
    for part in field.split(','):
        part = part.strip()
        if not part:
            continue
        m = re.match(r'^(\*|\d+(?:-\d+)?)(?:/(\d+))?$', part)
        if not m:
            return False
        step = int(m.group(2)) if m.group(2) else 1
        base = m.group(1)
        if base == '*':
            lo, hi = min_v, max_v
        elif '-' in base:
            a, b = base.split('-', 1)
            lo, hi = int(a), int(b)
        else:
            lo = hi = int(base)
        if lo <= value <= hi and (value - lo) % step == 0:
            return True
    return False


def _cron_valid(expr):
    parts = str(expr or '').strip().split()
    if len(parts) != 5:
        return False
    lims = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]
    for part, (lo, hi) in zip(parts, lims):
        for tok in part.split(','):
            if not re.fullmatch(r'(\*|\d+(?:-\d+)?)(?:/\d+)?', tok.strip()):
                return False
            try:
                mm = re.match(r'^(\*|\d+(?:-\d+)?)(?:/(\d+))?$', tok.strip())
                base = mm.group(1)
                step = int(mm.group(2) or '1')
                if step <= 0:
                    return False
                if base == '*':
                    continue
                if '-' in base:
                    a, b = map(int, base.split('-'))
                    if a < lo or b > hi or a > b:
                        return False
                else:
                    v = int(base)
                    if v < lo or v > hi:
                        return False
            except Exception:
                return False
    return True


def _cron_dow_match(field, wd):
    """星期字段（0 与 7 都表示周日，1–6 为周一至周六；支持 * / 步长 / a-b 区间 / 逗号列表）。"""
    def _norm(v):
        return 0 if v == 7 else v
    for part in str(field or '*').strip().split(','):
        part = part.strip()
        if not part:
            continue
        m = re.match(r'^(\*|\d+(?:-\d+)?)(?:/(\d+))?$', part)
        if not m:
            return False
        step = int(m.group(2)) if m.group(2) else 1
        if step <= 0:
            return False
        base = m.group(1)
        if base == '*':
            vals = range(0, 7, step)
        elif '-' in base:
            a, b = map(int, base.split('-', 1))
            if a < 0 or b > 7 or a > b:
                return False
            vals = range(a, b + 1, step)
        else:
            v = int(base)
            if v < 0 or v > 7:
                return False
            vals = [v]
        if any(_norm(v) == wd for v in vals):
            return True
    return False


def _cron_match(expr, dt):
    parts = str(expr or '').strip().split()
    if len(parts) != 5:
        return False
    minute, hour, dom, month, dow = parts
    wd = (dt.weekday() + 1) % 7          # 0=Sunday
    dow_ok = _cron_dow_match(dow, wd)
    return (_cron_field_match(minute, dt.minute, 0, 59)
            and _cron_field_match(hour, dt.hour, 0, 23)
            and _cron_field_match(dom, dt.day, 1, 31)
            and _cron_field_match(month, dt.month, 1, 12)
            and dow_ok)


_TASK_MECHANISM_TEXT = """【定时/自动任务自行推进守则】
1 任务状态文件：每个定时任务建/读任务专属状态文件（目标·结束时间·判据·next_action·已完成·阻塞·last_tick·红线），它是唯一事实源。
2 时钟：现在 ≥ 结束时间 → 写收尾、删 cron、停；未到 → 按 next_action 推进。
3 每 tick 决策环：读状态 → 收产物复检（三要素；禁信 *_DONE）→ 只认预登记验收增量/有效工作量/超误差指标改善/有效排除/阻塞解除为实质进展 → 定下一步 → 只执行一步 → 写回状态。
4 自行判断与调整：判据先于结果；概率不是唯一杀线（杀线=预注册证据信号）；连续两轮无实质进展 → 换法或停；重大岔路按保守默认处理并标注【代理裁决·待用户复核】；失败信号与降级预案先行。
5 红线：不投稿 / 不外发 / 不花钱 / 不删数据 / 不自动关机；外部动作只提案；资源门（找老师/要数据前先穷尽公共资源）。
6 省上下文：状态文件保持小；大文件派子 agent；日志只 tail / grep。
7 无人值守：定时任务期不等待拍板；口径/选择按保守默认并标注【代理裁决·待用户复核】；红线只提案不执行；结论与待办写留档文件。
8 动态调整·决策点：每 tick 对照目标/状态/成本调整计划；实质进展只认预登记验收增量/有效工作量/超误差指标改善/有效排除/阻塞解除 5 类；连续无进展/失败/返工/预算阈值 → 强制决策（原法须新证据/换法须改条件/降级/停；必留痕；降级不算原目标通过）；到点强制收尾。"""


def _task_mechanism_text():
    """定时任务注入用的通用执行守则（面向所有用户；不读取本机 hook，不含任何 GPT/外部工具角色）。"""
    return _TASK_MECHANISM_TEXT


def _parse_hhmm(s):
    m = re.fullmatch(r'(\d{1,2}):(\d{2})', str(s or '').strip())
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        return None
    return h, mi


def _compose_task_text(task):
    title = str(task.get('title') or '').strip()
    desc = str(task.get('description') or '').strip()
    res = str(task.get('resources') or '').strip()
    parts = []
    parts.append('【定时任务】' + (title or '未命名任务'))
    parts.append('【任务描述】\n' + desc)
    if res:
        parts.append('【可用资源 / 环境】\n' + res)
    if task.get('inject_mechanism'):
        parts.append(_task_mechanism_text())
    return '\n\n'.join(parts)


def _ms_num(v):
    if v in (None, '') or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except Exception:
        return None
    if x != x or x in (float('inf'), float('-inf')):
        return None
    return int(x)


def _task_in_window(task, now=None):
    """定时任务的起止时间窗口（按分钟对齐；含开始分钟与结束分钟）。无起止时间的旧任务视为全程有效。"""
    start = task.get('startAt')
    end = task.get('endAt')
    if start in (None, '') and end in (None, ''):
        return True
    try:
        if isinstance(now, datetime):
            now_ms = int(now.timestamp() * 1000)
        elif isinstance(now, (int, float)):
            now_ms = int(now * 1000)
        else:
            now_ms = int(time.time() * 1000)
    except Exception:
        now_ms = int(time.time() * 1000)
    now_min = now_ms - (now_ms % 60000)
    try:
        if start not in (None, '') and now_min < int(float(start)):
            return False
        if end not in (None, '') and now_min > int(float(end)):
            return False
    except Exception:
        return True
    return True


def _custom_task_create(d):
    desc = str(d.get('description') or '').strip()
    kind = str(d.get('kind') or '').strip().lower()
    cron = str(d.get('cron') or '').strip()
    sid = str(d.get('windowSessionId') or '').strip()
    title = str(d.get('title') or '').strip()
    res = str(d.get('resources') or '').strip()
    inject = bool(d.get('inject_mechanism'))
    if not desc:
        return {'ok': False, 'error': '定时任务描述不能为空'}
    if not kind:
        kind = 'cron' if cron else 'once'
    time_s = ''
    weekday = None
    start_ms = None
    end_ms = None
    if kind == 'once':
        has_s = d.get('startAt') not in (None, '')
        has_e = d.get('endAt') not in (None, '')
        if not (has_s and has_e):
            return {'ok': False, 'error': '一次性任务需要同时选择开始和结束日期时间'}
        start_ms = _ms_num(d.get('startAt'))
        end_ms = _ms_num(d.get('endAt'))
        if start_ms is None or end_ms is None:
            return {'ok': False, 'error': '开始/结束时间格式不合法'}
        if end_ms <= start_ms:
            return {'ok': False, 'error': '结束时间必须晚于开始时间'}
        cron = ''
    elif kind in ('daily', 'weekly'):
        hm = _parse_hhmm(d.get('time'))
        if not hm:
            return {'ok': False, 'error': '请选择触发时间（HH:MM）'}
        hh, mi = hm
        time_s = '%02d:%02d' % (hh, mi)
        if kind == 'daily':
            cron = '%d %d * * *' % (mi, hh)
        else:
            try:
                weekday = int(d.get('weekday'))
            except Exception:
                weekday = None
            if weekday is None or not (0 <= weekday <= 6):
                return {'ok': False, 'error': '请选择星期（0=周日 … 6=周六）'}
            cron = '%d %d * * %d' % (mi, hh, weekday)
        start_ms = None
        end_ms = None
    elif kind == 'cron':
        if not cron:
            return {'ok': False, 'error': '定时规则不能为空'}
        if not _cron_valid(cron):
            return {'ok': False, 'error': 'cron 格式应为 5 段：分 时 日 月 周'}
        has_s = d.get('startAt') not in (None, '')
        has_e = d.get('endAt') not in (None, '')
        if has_s != has_e:
            return {'ok': False, 'error': '开始时间与结束时间需同时提供'}
        start_ms = _ms_num(d.get('startAt'))
        end_ms = _ms_num(d.get('endAt'))
        if has_s and (start_ms is None or end_ms is None):
            return {'ok': False, 'error': '开始/结束时间格式不合法'}
        if has_s and end_ms <= start_ms:
            return {'ok': False, 'error': '结束时间必须晚于开始时间'}
    else:
        return {'ok': False, 'error': '未知任务类型'}
    if not sid:
        return {'ok': False, 'error': '必须选择一个执行窗口'}
    pid = d.get('windowPid')
    pid_s = str(pid) if pid not in (None, '') else ''
    wins = list_windows().get('windows') or []
    matches = [x for x in wins if x.get('sessionId') == sid and (not pid_s or str(x.get('pid')) == pid_s)]
    if len(matches) > 1:
        return {'ok': False, 'code': 'ambiguous', 'error': '该会话有多个运行中的窗口进程，请从左栏重新选择具体窗口'}
    w = matches[0] if matches else None
    if not w:
        return {'ok': False, 'error': '所选窗口当前不在运行'}
    task = {
        'id': 'c' + uuid.uuid4().hex[:8], 'title': title or desc.split('\n')[0][:40],
        'kind': kind, 'cron': cron, 'time': time_s, 'weekday': weekday,
        'description': desc, 'resources': res,
        'startAt': start_ms, 'endAt': end_ms,
        'inject_mechanism': inject,
        'windowSessionId': sid, 'windowPid': w.get('pid'), 'windowLabel': w.get('label') or '',
        'createdAt': time.time(), 'enabled': True,
        'lastFiredAt': None, 'lastFiredKey': '', 'lastResult': None, 'lastError': None,
    }
    with CTASK_LOCK:
        tasks = _custom_tasks_load()
        tasks.append(task)
        _custom_tasks_save(tasks)
    return {'ok': True, 'id': task['id'], 'composed': _compose_task_text(task)}


def _snapshot_task_file(path, tag):
    try:
        if path.is_file():
            bdir = HOME / '.claude' / ('snapshot-%s-%s' % (time.strftime('%Y%m%d-%H%M%S'), tag))
            bdir.mkdir(parents=True, exist_ok=True)
            dst = bdir / path.name
            dst.write_bytes(path.read_bytes())
            return str(dst)
    except Exception:
        pass
    return ''


def _native_tasks_path():
    return HOME / '.claude' / 'scheduled_tasks.json'


def _load_task_titles():
    try:
        if TASK_TITLES_CFG.is_file():
            d = json.loads(TASK_TITLES_CFG.read_text(encoding='utf-8'))
            if isinstance(d, dict):
                return {str(k): str(v) for k, v in d.items() if isinstance(k, str) and isinstance(v, str) and v.strip()}
    except Exception:
        pass
    return {}


def _save_task_titles(titles):
    try:
        TASK_TITLES_CFG.parent.mkdir(parents=True, exist_ok=True)
        tmp = TASK_TITLES_CFG.with_name(TASK_TITLES_CFG.name + '.tmp')
        tmp.write_text(json.dumps(titles, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(tmp, TASK_TITLES_CFG)
    except Exception:
        pass


def _native_task_kind(cron):
    """按 cron 表达式给原生任务一个类型标记：每日任务 / 每周任务 / 定时任务。"""
    parts = str(cron or '').strip().split()
    if len(parts) == 5 and re.fullmatch(r'\d+', parts[0]) and re.fullmatch(r'\d+', parts[1]) \
            and parts[2] == '*' and parts[3] == '*':
        if parts[4] == '*':
            return 'daily', '每日任务'
        return 'weekly', '每周任务'
    return 'cron', '定时任务'


def _native_task_title(prompt):
    line = (str(prompt or '').strip().splitlines() or [''])[0].strip()
    return line[:40] if line else '未命名任务'


def _native_task_update(d):
    """编辑原生 Claude Code 定时任务的内容（prompt）与显示标题；写前快照。"""
    tid = str(d.get('id') or '').strip()
    prompt = d.get('prompt')
    if not tid:
        return {'ok': False, 'error': '缺少任务 id'}
    if not isinstance(prompt, str) or not prompt.strip():
        return {'ok': False, 'error': '任务内容不能为空'}
    p = _native_tasks_path()
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
    except Exception as e:
        return {'ok': False, 'error': '读取定时任务文件失败：%s' % e}
    tasks = data.get('tasks') if isinstance(data, dict) else None
    if not isinstance(tasks, list):
        return {'ok': False, 'error': '任务文件格式异常'}
    t = next((x for x in tasks if isinstance(x, dict) and str(x.get('id')) == tid), None)
    if t is None:
        return {'ok': False, 'error': '任务不存在'}
    changed_prompt = t.get('prompt') != prompt
    backup = ''
    if changed_prompt:
        backup = _snapshot_task_file(p, 'task-edit')
        t['prompt'] = prompt
        try:
            tmp = p.with_name(p.name + '.tmp')
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
            os.replace(tmp, p)
        except Exception as e:
            return {'ok': False, 'error': '写入失败：%s' % e}
    title_changed = False
    if 'title' in d and d.get('title') is not None:
        title = re.sub(r'\s+', ' ', str(d.get('title') or '')).strip()[:80]
        titles = _load_task_titles()
        old = titles.get(tid, '')
        if title:
            titles[tid] = title
        else:
            titles.pop(tid, None)
        if titles.get(tid, '') != old:
            title_changed = True
            _save_task_titles(titles)
    if not changed_prompt and not title_changed:
        return {'ok': True, 'id': tid, 'unchanged': True}
    return {'ok': True, 'id': tid, 'backup': backup}


def _native_task_delete(d):
    """删除原生 Claude Code 定时任务（写入 ~/.claude/scheduled_tasks.json；写前快照）。"""
    tid = str(d.get('id') or '').strip()
    if not tid:
        return {'ok': False, 'error': '缺少任务 id'}
    p = _native_tasks_path()
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
    except Exception as e:
        return {'ok': False, 'error': '读取定时任务文件失败：%s' % e}
    tasks = data.get('tasks') if isinstance(data, dict) else None
    if not isinstance(tasks, list):
        return {'ok': False, 'error': '任务文件格式异常'}
    idx = next((i for i, x in enumerate(tasks) if isinstance(x, dict) and str(x.get('id')) == tid), -1)
    if idx < 0:
        return {'ok': False, 'error': '任务不存在'}
    backup = _snapshot_task_file(p, 'task-delete')
    removed = tasks.pop(idx)
    try:
        tmp = p.with_name(p.name + '.tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(tmp, p)
    except Exception as e:
        return {'ok': False, 'error': '写入失败：%s' % e}
    titles = _load_task_titles()
    if tid in titles:
        titles.pop(tid, None)
        _save_task_titles(titles)
    return {'ok': True, 'id': tid, 'title': removed.get('id'), 'backup': backup}


def _custom_task_update(d):
    """编辑本视图自定义定时任务的文本（title/description/resources/inject_mechanism 任意子集）。"""
    tid = str(d.get('id') or '').strip()
    if not tid:
        return {'ok': False, 'error': '缺少任务 id'}
    with CTASK_LOCK:
        tasks = _custom_tasks_load()
        t = next((x for x in tasks if isinstance(x, dict) and str(x.get('id')) == tid), None)
        if t is None:
            return {'ok': False, 'error': '任务不存在'}
        if 'title' in d and d.get('title') is not None:
            title = str(d.get('title') or '').strip()
            t['title'] = title or str(t.get('description') or '').split('\n')[0][:40] or '未命名任务'
        if 'description' in d:
            desc = str(d.get('description') or '').strip()
            if not desc:
                return {'ok': False, 'error': '任务描述不能为空'}
            t['description'] = desc
        if 'resources' in d and d.get('resources') is not None:
            t['resources'] = str(d.get('resources') or '').strip()
        if 'inject_mechanism' in d:
            t['inject_mechanism'] = bool(d.get('inject_mechanism'))
        _custom_tasks_save(tasks)
        composed = _compose_task_text(t)
    return {'ok': True, 'id': tid, 'composed': composed}


def _custom_task_delete(d):
    """删除本视图自定义定时任务（写前快照）。"""
    tid = str(d.get('id') or '').strip()
    if not tid:
        return {'ok': False, 'error': '缺少任务 id'}
    with CTASK_LOCK:
        tasks = _custom_tasks_load()
        idx = next((i for i, x in enumerate(tasks) if isinstance(x, dict) and str(x.get('id')) == tid), -1)
        if idx < 0:
            return {'ok': False, 'error': '任务不存在'}
        try:
            if CUSTOM_TASKS.is_file():
                bdir = CUSTOM_TASKS.parent / ('snapshot-%s-custom-tasks' % time.strftime('%Y%m%d-%H%M%S'))
                bdir.mkdir(parents=True, exist_ok=True)
                (bdir / CUSTOM_TASKS.name).write_bytes(CUSTOM_TASKS.read_bytes())
        except Exception:
            pass
        removed = tasks.pop(idx)
        _custom_tasks_save(tasks)
    return {'ok': True, 'id': tid, 'title': removed.get('title') or ''}


def _note_task_sent(task, res):
    """定时任务文本成功发出后：直接投递 → 记窗口提示；还在队列里 → 给队列项打标（投出时再记）。"""
    if not isinstance(res, dict) or not res.get('ok'):
        return
    label = _task_short_label(task.get('title') or task.get('description') or task.get('id'))
    if not label:
        return
    if res.get('queued'):
        iid = str(res.get('item_id') or '')
        if not iid:
            return
        with PENDING_LOCK:
            _pending_load_locked()
            for items in PENDING.values():
                for x in items:
                    if str(x.get('id')) == iid:
                        x['sched_label'] = label
            _pending_save_locked()
    else:
        _mark_scheduled_dispatch(task.get('windowSessionId') or '', task.get('windowPid'), label)


def _custom_task_run(task_id):
    with CTASK_LOCK:
        tasks = _custom_tasks_load()
        t = next((x for x in tasks if x.get('id') == task_id), None)
        t = dict(t) if t else None
    if not t:
        return {'ok': False, 'error': '任务不存在'}
    text = _compose_task_text(t)
    res = send_to_session(t.get('windowSessionId') or '', text, pid=t.get('windowPid'))
    _note_task_sent(t, res)
    fired = time.time()
    with CTASK_LOCK:
        tasks = _custom_tasks_load()
        cur = next((x for x in tasks if x.get('id') == task_id), None)
        if cur is not None:
            cur['lastFiredAt'] = fired
            cur['lastResult'] = 'ok' if res.get('ok') else 'error'
            cur['lastError'] = None if res.get('ok') else (res.get('error') or res.get('code'))
            _custom_tasks_save(tasks)
    out = {'ok': bool(res.get('ok')), 'via': res.get('via'), 'result': res}
    if not res.get('ok'):
        out['error'] = res.get('error') or res.get('code')
    return out


_SCHED_STARTED = False
_SCHED_START_LOCK = threading.Lock()
_SCHED_FIRED_MEMO = {}


def _custom_task_claim(tid, key):
    """原子占用本轮触发：任务仍存在、启用、本分钟未触发过才写入占用标记并落盘。"""
    with CTASK_LOCK:
        tasks = _custom_tasks_load()
        t = next((x for x in tasks if x.get('id') == tid), None)
        if not t or not t.get('enabled', True):
            return None
        if t.get('lastFiredKey') == key:
            return None
        if t.get('kind') == 'once' and t.get('onceFired'):
            return None
        t['lastFiredKey'] = key
        t['lastFiredAt'] = time.time()
        t['lastResult'] = 'sending'
        t['lastError'] = None
        task = dict(t)
        _custom_tasks_save(tasks)
        return task


def _custom_task_finish(tid, key, res):
    with CTASK_LOCK:
        tasks = _custom_tasks_load()
        t = next((x for x in tasks if x.get('id') == tid), None)
        if not t:
            return
        if t.get('lastFiredKey') != key:
            return  # 已被新一轮覆盖，不回写旧结果
        t['lastFiredAt'] = time.time()
        t['lastResult'] = 'ok' if res.get('ok') else 'error'
        t['lastError'] = None if res.get('ok') else (res.get('error') or res.get('code'))
        if t.get('kind') == 'once' and res.get('ok'):
            t['onceFired'] = True   # 仅调度器成功投递才算一次性完成（手动「立即执行」不消耗本次额度）
        _custom_tasks_save(tasks)


def _archive_custom_once(tid, now=None):
    """把已由调度器成功触发的一次性自定义任务从活动列表移入归档（归档保留 24 小时）。"""
    now = time.time() if now is None else float(now)
    removed = None
    with CTASK_LOCK:
        tasks = _custom_tasks_load()
        idx = next((i for i, x in enumerate(tasks)
                    if isinstance(x, dict) and str(x.get('id')) == str(tid)), -1)
        if idx < 0:
            return False
        t = tasks[idx]
        if (t.get('kind') or '') != 'once' or not t.get('onceFired'):
            return False
        removed = tasks.pop(idx)
        _custom_tasks_save(tasks)
    if removed is None:
        return False
    _task_archive_add({
        'source': 'custom', 'id': removed.get('id'), 'title': removed.get('title') or '',
        'kind': 'once', 'firedAt': removed.get('lastFiredAt'), 'archivedAt': now,
        'task': removed,
    }, now=now)
    return True


def _archive_native_oneshots(now=None):
    """原生 Claude 一次性任务（recurring=false）已触发过的：从 scheduled_tasks.json 移除并归档。"""
    now = time.time() if now is None else float(now)
    p = _native_tasks_path()
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
    except Exception:
        return 0
    tasks = data.get('tasks') if isinstance(data, dict) else None
    if not isinstance(tasks, list):
        return 0
    done = [t for t in tasks if isinstance(t, dict) and t.get('recurring') is False
            and t.get('lastFiredAt') not in (None, '')]
    if not done:
        return 0
    backup = _snapshot_task_file(p, 'task-archive')
    done_ids = {id(t) for t in done}
    kept = [t for t in tasks if id(t) not in done_ids]
    try:
        tmp = p.with_name(p.name + '.tmp')
        data['tasks'] = kept
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(tmp, p)
    except Exception as e:
        _log_err('native one-shot archive write', e)
        return 0
    titles = _load_task_titles()
    titles_changed = False
    for t in done:
        tid = str(t.get('id') or '')
        title = titles.get(tid) or _native_task_title(t.get('prompt') or '')
        _task_archive_add({
            'source': 'native', 'id': tid, 'title': title, 'kind': 'once',
            'firedAt': _epoch_any(t.get('lastFiredAt')), 'archivedAt': now,
            'backup': backup, 'task': t,
        }, now=now)
        if tid and tid in titles:
            titles.pop(tid, None)
            titles_changed = True
    if titles_changed:
        _save_task_titles(titles)
    return len(done)


def _one_shot_archive_sweep(now=None):
    """一次性任务归档清扫：已触发的一次性任务移入归档；归档超过 24 小时自动删除。"""
    now = time.time() if now is None else float(now)
    try:
        with CTASK_LOCK:
            done_custom = [x.get('id') for x in _custom_tasks_load()
                           if isinstance(x, dict) and (x.get('kind') or '') == 'once' and x.get('onceFired')]
        for tid in done_custom:
            _archive_custom_once(tid, now=now)
    except Exception as e:
        _log_err('archive custom sweep', e)
    try:
        _archive_native_oneshots(now=now)
    except Exception as e:
        _log_err('archive native sweep', e)
    try:
        return _task_archive_purge(now=now)
    except Exception as e:
        _log_err('archive purge', e)
        return []


def _custom_scheduler_tick(now=None):
    """跑一轮调度：逐任务异常隔离、先占用后投递、只回写本轮实际执行的任务。"""
    now = now or datetime.now()
    key = now.strftime('%Y%m%d%H%M')
    with CTASK_LOCK:
        tasks = [dict(x) for x in _custom_tasks_load()]
    for snapshot in tasks:
        tid = snapshot.get('id')
        try:
            if not tid or not snapshot.get('enabled', True):
                continue
            if snapshot.get('lastFiredKey') == key or _SCHED_FIRED_MEMO.get(tid) == key:
                continue
            kind = snapshot.get('kind') or 'cron'
            if kind == 'once':
                # 一次性任务：开始～结束之间只触发一次；已成功/投递中不再触发，失败可在窗口内重试
                if snapshot.get('onceFired'):
                    continue
                if not _task_in_window(snapshot, now):
                    continue
            else:
                if not _task_in_window(snapshot, now):
                    continue
                if not _cron_match(snapshot.get('cron') or '', now):
                    continue
            task = _custom_task_claim(tid, key)
            if not task:
                continue
            _SCHED_FIRED_MEMO[tid] = key
            text = _compose_task_text(task)
            res = send_to_session(task.get('windowSessionId') or '', text, pid=task.get('windowPid'))
            _note_task_sent(task, res)
            _custom_task_finish(tid, key, res)
        except Exception as e:
            _log_err(f'custom_scheduler task={tid}', e)
            continue
    try:
        _one_shot_archive_sweep()
    except Exception as e:
        _log_err('custom_scheduler archive sweep', e)
    if len(_SCHED_FIRED_MEMO) > 500:
        for k in list(_SCHED_FIRED_MEMO)[:200]:
            _SCHED_FIRED_MEMO.pop(k, None)


def _start_custom_scheduler():
    global _SCHED_STARTED
    with _SCHED_START_LOCK:
        if _SCHED_STARTED:
            return
        _SCHED_STARTED = True
        try:
            _one_shot_archive_sweep()
        except Exception as e:
            _log_err('start archive sweep', e)

    def loop():
        while True:
            try:
                _custom_scheduler_tick()
            except Exception as e:
                _log_err('custom_scheduler loop', e)
            time.sleep(20)
    threading.Thread(target=loop, daemon=True).start()

def _tasks_list():
    archived = _one_shot_archive_sweep()
    tasks = []
    try:
        d = json.loads(_native_tasks_path().read_text(encoding='utf-8'))
        tasks = d.get('tasks') or []
    except Exception:
        tasks = []
    state = _desktop_cached('task_state', None)
    hooks = []
    for h in ('task-due-guard.sh', 'longtask-schedule-guard.sh', 'preplan-remind.sh'):
        p = HOOKS_DIR / h
        hooks.append({'name': h, 'exists': p.is_file()})
    out = []
    titles = _load_task_titles()
    for t in tasks:
        prompt = t.get('prompt') or ''
        if t.get('recurring') is False:
            k_kind, k_label = 'once', '一次性任务'
        else:
            k_kind, k_label = _native_task_kind(t.get('cron'))
        out.append({
            'id': t.get('id'), 'cron': t.get('cron'), 'recurring': bool(t.get('recurring')),
            'kind': k_kind, 'kind_label': k_label,
            'title': titles.get(str(t.get('id'))) or _native_task_title(prompt),
            'prompt': prompt, 'lastFiredAt': t.get('lastFiredAt'),
            'createdAt': t.get('createdAt'), 'createdInProject': t.get('createdInProject'),
            'maxAgeMs': t.get('maxAgeMs'), 'refs': _extract_refs(prompt),
        })
    custom = []
    wins = list_windows().get('windows') or []
    live_sids = {w.get('sessionId') for w in wins if w.get('sessionId')}
    for t in _custom_tasks_load():
        it = dict(t)
        it['composed'] = _compose_task_text(t)
        it['window_alive'] = bool(t.get('windowSessionId') in live_sids or t.get('windowSessionId') in MANAGED)
        custom.append(it)
    arch = []
    for a in archived:
        try:
            at = float(a.get('archivedAt') or 0)
        except Exception:
            at = 0.0
        arch.append({
            'source': a.get('source') or 'custom', 'id': a.get('id') or '',
            'title': a.get('title') or '', 'kind': a.get('kind') or 'once',
            'firedAt': a.get('firedAt'), 'archivedAt': at,
            'deleteAt': at + TASK_ARCHIVE_TTL,
        })
    return {'tasks': out, 'custom': custom, 'archived': arch, 'task_state': state, 'hooks': hooks,
            'mechanism_text': _task_mechanism_text(), 'ts': time.time()}


TASK_RUNS = {}


def _run_task(task_id):
    try:
        d = json.loads((HOME / '.claude' / 'scheduled_tasks.json').read_text(encoding='utf-8'))
        tasks = d.get('tasks') or []
    except Exception:
        tasks = []
    task = next((t for t in tasks if t.get('id') == task_id), None)
    if not task:
        return {'ok': False, 'error': '任务不存在'}
    prompt = task.get('prompt') or ''
    if not prompt.strip():
        return {'ok': False, 'error': '任务 prompt 为空'}
    with MANAGED_LOCK:
        prev = TASK_RUNS.get(task_id)
        if prev and prev in MANAGED and MANAGED[prev]['proc'].poll() is None:
            return {'ok': False, 'code': 'already_running', 'sessionId': prev,
                    'error': '该任务已有运行中的实例'}
        res = _spawn_managed(text=prompt, cwd=task.get('createdInProject') or str(HOME),
                             name='定时-' + task_id)
        if res.get('ok') and res.get('sessionId'):
            TASK_RUNS[task_id] = res['sessionId']
    return res


def _read_doc(path):
    if not path:
        return {'error': 'missing path'}
    ep = Path(os.path.expanduser(str(path))).resolve()
    try:
        ep.relative_to(HOME.resolve())
    except Exception:
        return {'error': '路径不在主目录内'}
    if not ep.is_file():
        return {'error': '文件不存在'}
    try:
        st = ep.stat()
        if st.st_size > 2_000_000:
            return {'error': '文件过大'}
        return {'path': str(ep), 'name': ep.name, 'size': st.st_size, 'mtime': st.st_mtime,
                'content': ep.read_text(encoding='utf-8', errors='ignore')[:20000]}
    except Exception as e:
        return {'error': str(e)}


# ---- 决策/执行双层路由（复用 vendor/switchkit.py）----
def _load_switchkit():
    global SWITCHKIT
    if SWITCHKIT is not None:
        return SWITCHKIT
    try:
        spec = importlib.util.spec_from_file_location('view_switchkit', VENDOR / 'switchkit.py')
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        SWITCHKIT = m
    except Exception:
        SWITCHKIT = None
    return SWITCHKIT


def _start_switchkit_server():
    m = _load_switchkit()
    if not m:
        return

    class GuardedHandler(m.Handler):
        def end_headers(self):
            try:
                self.send_header('X-Switchkit-Impl', 'claude-helm')
            except Exception:
                pass
            super().end_headers()

        def do_POST(self):
            if not _origin_ok(self):
                self.send_response(403)
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            return super().do_POST()

    def run():
        try:
            srv = ThreadingHTTPServer(('127.0.0.1', SWITCHKIT_PORT), GuardedHandler)
            srv.daemon_threads = True
            PROXY_STATE.update(ok=True, error='', provenance='helm')
            srv.serve_forever()
        except OSError:
            # 端口被占用：只信任带 helm 标识的内置实例；外部独立版/未知服务一律不自动路由
            try:
                import urllib.request
                with urllib.request.urlopen(f'http://127.0.0.1:{SWITCHKIT_PORT}/api/state', timeout=1.5) as r:
                    impl = (r.headers.get('X-Switchkit-Impl') or '').strip()
                    d = json.loads(r.read())
                is_sk = isinstance(d, dict) and isinstance(d.get('dual'), dict)
                if is_sk and impl == 'claude-helm':
                    PROXY_STATE.update(ok=True, error='', provenance='helm')
                elif is_sk:
                    PROXY_STATE.update(ok=False, provenance='external',
                                       error=f'{SWITCHKIT_PORT} 端口被独立版/其他 switchkit 实例占用（未确认实例身份与兼容性），已停用双层路由；请关闭该实例后重启 Claude Helm')
                else:
                    PROXY_STATE.update(ok=False, provenance='foreign',
                                       error=f'{SWITCHKIT_PORT} 被其他服务占用（非 switchkit）')
            except Exception:
                PROXY_STATE.update(ok=False, provenance='unknown',
                                   error=f'{SWITCHKIT_PORT} 被其他服务占用（无法确认是不是 switchkit）')
        except Exception as e:
            PROXY_STATE.update(ok=False, provenance='error', error=str(e)[:120])
    threading.Thread(target=run, daemon=True).start()


def _current_channel_full():
    """当前通道完整信息（含明文 token，仅服务端内部使用）：ccswitch-live → 环境变量 → 直通供应商。"""
    out = {'model': '', 'base_url': '', 'token': '', 'source': ''}
    try:
        env = json.loads(LIVE_SETTINGS.read_text(encoding='utf-8')).get('env') or {}
    except Exception:
        env = {}
    def pick(k):
        return str(env.get(k) or '').strip()
    model = pick('ANTHROPIC_MODEL')
    base = pick('ANTHROPIC_BASE_URL')
    tok = pick('ANTHROPIC_AUTH_TOKEN') or pick('ANTHROPIC_API_KEY')
    src = 'ccswitch-live' if (model and base and tok) else ''
    if not (model and base and tok):
        em = str(os.environ.get('ANTHROPIC_MODEL') or '').strip()
        eb = str(os.environ.get('ANTHROPIC_BASE_URL') or '').strip()
        et = str(os.environ.get('ANTHROPIC_AUTH_TOKEN') or os.environ.get('ANTHROPIC_API_KEY') or '').strip()
        if em:
            model = model or em
        if eb:
            base = base or eb
        if et:
            tok = tok or et
        if (em or eb) and not src:
            src = 'env'
    if not (model and base and tok):
        try:
            data = _direct_store()
            provs = [x for x in (data.get('providers') or []) if x.get('base_url') and x.get('model')]
            cand = None
            for x in provs:
                if x.get('api_key') and base and str(x.get('base_url') or '').rstrip('/') == base.rstrip('/'):
                    cand = x
                    break
            if cand is None:
                for x in provs:
                    if x.get('api_key'):
                        cand = x
                        break
            if cand:
                model = model or str(cand.get('model') or '')
                base = base or str(cand.get('base_url') or '')
                tok = tok or str(cand.get('api_key') or '')
                src = src or ('provider:' + str(cand.get('name') or ''))
        except Exception:
            pass
    out.update(model=model, base_url=base, token=tok, source=src)
    return out


def _channel_info():
    """当前通道的展示用脱敏信息（ccswitch-live → 环境变量 → 直通供应商）。"""
    p = LIVE_SETTINGS
    full = _current_channel_full()
    out = {'model': full['model'], 'base_url': full['base_url'], 'source': full['source'],
           'models': [], 'token_masked': _mask_secret(full['token']), 'exists': p.is_file(),
           'source_file': str(p)}
    vals = []
    env = {}
    try:
        env = json.loads(p.read_text(encoding='utf-8')).get('env') or {}
    except Exception:
        pass
    for k in ('ANTHROPIC_MODEL', 'ANTHROPIC_DEFAULT_FABLE_MODEL', 'ANTHROPIC_DEFAULT_OPUS_MODEL',
              'ANTHROPIC_DEFAULT_SONNET_MODEL', 'ANTHROPIC_DEFAULT_HAIKU_MODEL'):
        v = env.get(k)
        if v and v not in vals:
            vals.append(v)
    if not vals and out['model']:
        vals = [out['model']]
    out['models'] = vals
    return out


def _route_state():
    m = _load_switchkit()
    out = {'ok': bool(m), 'proxy_url': f'http://127.0.0.1:{SWITCHKIT_PORT}/v1',
           'proxy_root': f'http://127.0.0.1:{SWITCHKIT_PORT}',
           'decision': {}, 'execution': {}, 'proxy_mode': 'split',
           'datalist': [], 'rules': [], 'rules_error': '', 'log': [], 'channel': _channel_info(),
           'router_default': bool(_read_prefs().get('router_default')),
           'injected': bool(_read_prefs().get('mechanism_injected')),
           'proxy_ok': _proxy_ok(), 'proxy_error': PROXY_STATE.get('error') or '',
           'proxy_provenance': PROXY_STATE.get('provenance') or '', 'score': {}}
    if not m:
        out['error'] = 'switchkit 模块加载失败'
        return out

    def _mask(cfg):
        cfg = dict(cfg or {})
        k = str(cfg.get('key_file') or '')
        cfg['key_file_set'] = bool(k)
        cfg['key_file_masked'] = ((k[:4] + '…' + k[-4:]) if len(k) > 10 else ('***' if k else ''))
        cfg.pop('key_file', None)
        return cfg
    try:
        dual = m.load_dual()
        out['decision'] = _mask(dual.get('decision'))
        out['execution'] = _mask(dual.get('execution'))
        out['proxy_mode'] = dual.get('proxy_mode') or 'split'
    except Exception as e:
        out['error'] = str(e)
    models = []
    try:
        prof = json.loads((m.CFG / 'profiles.json').read_text(encoding='utf-8'))
        for v in (prof.values() if isinstance(prof, dict) else []):
            for x in (v.get('models') or []) if isinstance(v, dict) else []:
                if x not in models:
                    models.append(x)
    except Exception:
        pass
    for lay in ('decision', 'execution'):
        mm = out[lay].get('model') if isinstance(out[lay], dict) else ''
        if mm and mm not in models:
            models.append(mm)
    ch = out.get('channel') or {}
    for mm in ([ch.get('model')] + list(ch.get('models') or [])):
        if not mm:
            continue
        for cand in (mm, re.sub(r'\[[^\]]*\]$', '', str(mm))):
            if cand and cand not in models:
                models.append(cand)
    out['datalist'] = models
    try:
        rec = json.loads((m.CFG / 'routes.json').read_text(encoding='utf-8'))
        rows = rec.get('rows') or []
        if not isinstance(rows, list):
            rows = []
        rlist = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            enabled = bool(r.get('enabled', True))
            try:
                fresh = bool(m._score_fresh(r))
            except Exception:
                fresh = False
            choice = r.get('choice')
            usable = bool(choice == 'ours' and enabled and fresh)
            rlist.append({'key': r.get('key'), 'choice': choice, 'gain': r.get('gain'),
                          'enabled': enabled, 'fresh': fresh, 'usable': usable,
                          'scored': r.get('gain') is not None,
                          'bound': r.get('models') if isinstance(r.get('models'), dict) else None})
        out['rules'] = rlist
    except FileNotFoundError:
        out['rules_error'] = ''
    except Exception as e:
        out['rules_error'] = str(e)[:120]
    try:
        rows = m.read_jsonl(m.DLOG, 300)
        terminal = [x for x in rows if isinstance(x, dict) and x.get('stage') in ('exec_done', 'pass_done')]
        out['log'] = list(reversed(terminal[-12:]))
    except Exception:
        pass
    try:
        init = getattr(m, 'INIT', {}) or {}
        out['score'] = {k: init.get(k) for k in ('running', 'done', 'total', 'line', 'ts')}
    except Exception:
        out['score'] = {}
    return out


def _route_save(payload):
    m = _load_switchkit()
    if not m:
        return {'ok': False, 'error': 'switchkit 不可用'}
    try:
        cur = m.load_dual()
        for lay in ('decision', 'execution'):
            src = payload.get(lay) or {}
            dst = cur.setdefault(lay, {})
            for k in ('model', 'base_url'):
                if k in src:
                    dst[k] = str(src.get(k) or '').strip()
            if src.get('key_file'):
                dst['key_file'] = str(src.get('key_file') or '').strip()
        pm = payload.get('proxy_mode')
        if pm in ('split', 'decision', 'execution'):
            cur['proxy_mode'] = pm
        try:
            m.CFG.mkdir(parents=True, exist_ok=True)
            if m.DUAL.is_file():
                shutil.copy2(str(m.DUAL), str(m.DUAL) + '.bak-' + time.strftime('%Y%m%d-%H%M%S'))
        except Exception:
            pass
        m.save_dual(cur)
        return {'ok': True}
    except Exception as e:
        return {'ok': False, 'error': str(e)}


# ---- 直通供应商（CC Switch 风格列表 + 编辑）----
def _mask_secret(k):
    k = str(k or '')
    if not k:
        return ''
    return (k[:4] + '…' + k[-4:]) if len(k) > 10 else '***'


def _read_prefs():
    try:
        return json.loads(PREFS_CFG.read_text(encoding='utf-8'))
    except Exception:
        return {}


def _write_prefs(d):
    try:
        PREFS_CFG.parent.mkdir(parents=True, exist_ok=True)
        PREFS_CFG.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding='utf-8')
    except Exception:
        pass


def _ccswitch_import():
    """从 CC Switch SQLite（只读）导入 claude 供应商。"""
    out = []
    if not CCSWITCH_DB.is_file():
        return out
    try:
        con = sqlite3.connect('file:' + str(CCSWITCH_DB) + '?mode=ro', uri=True)
        con.row_factory = sqlite3.Row
        rows = con.execute("SELECT id,name,website_url,notes,settings_config FROM providers WHERE app_type='claude' ORDER BY sort_index, created_at").fetchall()
        con.close()
    except Exception:
        return out
    for r in rows:
        name = str(r['name'] or '').strip()
        if not name or name.startswith('⚠'):
            continue
        try:
            sc = json.loads(r['settings_config'] or '{}')
        except Exception:
            continue
        env = sc.get('env') or {}
        base = str(env.get('ANTHROPIC_BASE_URL') or '').strip()
        key = str(env.get('ANTHROPIC_AUTH_TOKEN') or env.get('ANTHROPIC_API_KEY') or '').strip()
        if not base and name != 'Claude Official':
            continue
        if name == 'Claude Official' and not base:
            base = 'https://api.anthropic.com'
        main = str(env.get('ANTHROPIC_MODEL') or sc.get('model') or '').strip()
        roles = {
            'sonnet': str(env.get('ANTHROPIC_DEFAULT_SONNET_MODEL') or main),
            'opus': str(env.get('ANTHROPIC_DEFAULT_OPUS_MODEL') or main),
            'fable': str(env.get('ANTHROPIC_DEFAULT_FABLE_MODEL') or main),
            'haiku': str(env.get('ANTHROPIC_DEFAULT_HAIKU_MODEL') or main),
            'subagent': str(env.get('CLAUDE_CODE_SUBAGENT_MODEL') or main),
        }
        role_1m = {rk: ('[1m]' in str(rv).lower()) for rk, rv in roles.items()}
        out.append({
            'id': str(r['id']), 'name': name, 'note': str(r['notes'] or ''),
            'website': str(r['website_url'] or ''), 'base_url': base, 'api_key': key,
            'model': main, 'role_models': roles, 'role_1m': role_1m,
            'support_1m': bool(env.get('CLAUDE_CODE_MAX_CONTEXT_TOKENS') or '[1m]' in main.lower()),
            'source': 'cc-switch',
        })
    return out


def _live_env():
    try:
        s = json.loads(LIVE_SETTINGS.read_text(encoding='utf-8'))
        return s, (s.get('env') or {})
    except Exception:
        return {}, {}


def _direct_store():
    data = None
    if DIRECT_CFG.is_file():
        try:
            data = json.loads(DIRECT_CFG.read_text(encoding='utf-8'))
        except Exception:
            data = None
    if not isinstance(data, dict) or not isinstance(data.get('providers'), list) or not data.get('providers'):
        provs = _ccswitch_import()
        if not provs:
            _, env = _live_env()
            if env.get('ANTHROPIC_MODEL'):
                main = str(env.get('ANTHROPIC_MODEL'))
                provs = [{
                    'id': 'current', 'name': '当前通道', 'note': '', 'website': '',
                    'base_url': str(env.get('ANTHROPIC_BASE_URL') or ''),
                    'api_key': str(env.get('ANTHROPIC_AUTH_TOKEN') or env.get('ANTHROPIC_API_KEY') or ''),
                    'model': main,
                    'role_models': {
                        'sonnet': str(env.get('ANTHROPIC_DEFAULT_SONNET_MODEL') or main),
                        'opus': str(env.get('ANTHROPIC_DEFAULT_OPUS_MODEL') or main),
                        'fable': str(env.get('ANTHROPIC_DEFAULT_FABLE_MODEL') or main),
                        'haiku': str(env.get('ANTHROPIC_DEFAULT_HAIKU_MODEL') or main),
                        'subagent': str(env.get('CLAUDE_CODE_SUBAGENT_MODEL') or main),
                    },
                    'support_1m': True, 'source': 'live',
                }]
        data = {'providers': provs}
        try:
            DIRECT_CFG.parent.mkdir(parents=True, exist_ok=True)
            DIRECT_CFG.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        except Exception:
            pass
    return data


def _providers_state():
    data = _direct_store()
    _, env = _live_env()
    live_base = str(env.get('ANTHROPIC_BASE_URL') or '').rstrip('/')
    live_model = str(env.get('ANTHROPIC_MODEL') or '')
    live_key = str(env.get('ANTHROPIC_AUTH_TOKEN') or env.get('ANTHROPIC_API_KEY') or '')
    out = []
    active_id = None
    for p in data.get('providers', []):
        k = str(p.get('api_key') or '')
        active = bool(live_base and str(p.get('base_url') or '').rstrip('/') == live_base and k and k == live_key and str(p.get('model') or '') == live_model)
        if active:
            active_id = p.get('id')
        out.append({
            'id': p.get('id'), 'name': p.get('name') or '', 'note': p.get('note') or '',
            'website': p.get('website') or '', 'base_url': p.get('base_url') or '',
            'key_set': bool(k), 'key_masked': _mask_secret(k),
            'model': p.get('model') or '', 'role_models': p.get('role_models') or {},
            'role_1m': p.get('role_1m') or {},
            'support_1m': bool(p.get('support_1m')), 'source': p.get('source') or 'local',
            'active': active,
        })
    return {'providers': out, 'active_id': active_id, 'live': {'base_url': live_base, 'model': live_model, 'key_masked': _mask_secret(live_key)}, 'ts': time.time()}


def _provider_models(payload):
    """查询某个供应商 API 的可用模型列表（/v1/models）。"""
    import ssl
    import urllib.request
    pid = str(payload.get('id') or '')
    if not pid and not str(payload.get('base_url') or '').strip():
        try:
            pid = str(_providers_state().get('active_id') or '')
        except Exception:
            pid = ''
    p = None
    if pid:
        data = _direct_store()
        p = next((x for x in (data.get('providers') or []) if x.get('id') == pid), None)
    base = str(payload.get('base_url') or (p or {}).get('base_url') or '').strip().rstrip('/')
    key = str(payload.get('api_key') or (p or {}).get('api_key') or '').strip()
    if not base or not key:
        try:
            ch = _current_channel_full()
            base = base or str(ch.get('base_url') or '').strip().rstrip('/')
            key = key or str(ch.get('token') or '').strip()
        except Exception:
            pass
    if not base:
        return {'ok': False, 'error': '请求地址为空'}
    if not key:
        return {'ok': False, 'error': '缺少 API Key'}
    prov_name = str((p or {}).get('name') or '')
    bases = [base]
    if base.endswith('/anthropic'):
        bases.append(base[:-len('/anthropic')].rstrip('/'))
    urls = []
    for b in bases:
        if not b:
            continue
        u1 = b + ('/models' if b.endswith('/v1') else '/v1/models')
        if u1 not in urls:
            urls.append(u1)
        if not b.endswith('/v1'):
            u2 = b + '/models'
            if u2 not in urls:
                urls.append(u2)
    last = ''
    for url in urls:
        for hdr in ({'Authorization': 'Bearer ' + key}, {'x-api-key': key, 'anthropic-version': '2023-06-01'}):
            try:
                req = urllib.request.Request(url, headers={'User-Agent': 'claude-helm', **hdr})
                ctx = ssl.create_default_context()
                try:
                    import certifi
                    ctx = ssl.create_default_context(cafile=certifi.where())
                except Exception:
                    pass
                with urllib.request.urlopen(req, timeout=20, context=ctx) as r:
                    d = json.loads(r.read())
                arr = d.get('data') or d.get('models') or (d if isinstance(d, list) else [])
                ids = []
                for x in arr:
                    if isinstance(x, dict):
                        mid = x.get('id') or x.get('name') or x.get('model')
                    else:
                        mid = str(x)
                    if mid and mid not in ids:
                        ids.append(str(mid))
                if ids:
                    ids.sort()
                    return {'ok': True, 'models': ids, 'count': len(ids), 'provider_id': pid or '',
                            'provider_name': prov_name, 'base_url': base}
                last = '响应里没有模型列表'
            except Exception as e:
                last = str(e)[:120]
    return {'ok': False, 'error': last or '获取模型列表失败'}


def _provider_save(payload):
    data = _direct_store()
    provs = data.get('providers') or []
    pid = str(payload.get('id') or '').strip() or ('p' + uuid.uuid4().hex[:8])
    cur = next((x for x in provs if x.get('id') == pid), None)
    if cur is None:
        cur = {'id': pid, 'api_key': '', 'source': 'local'}
        provs.append(cur)
    for k in ('name', 'note', 'website', 'base_url', 'model'):
        if k in payload:
            cur[k] = str(payload.get(k) or '').strip()
    if payload.get('api_key'):
        cur['api_key'] = str(payload.get('api_key')).strip()
    if isinstance(payload.get('role_models'), dict):
        r = cur.get('role_models') or {}
        for rk in ('sonnet', 'opus', 'fable', 'haiku', 'subagent'):
            v = str(payload['role_models'].get(rk) or '').strip()
            r[rk] = v
        cur['role_models'] = r
    if isinstance(payload.get('role_1m'), dict):
        r1 = cur.get('role_1m') or {}
        for rk in ('sonnet', 'opus', 'fable', 'haiku', 'subagent'):
            if rk in payload['role_1m']:
                r1[rk] = bool(payload['role_1m'].get(rk))
        cur['role_1m'] = r1
    if 'support_1m' in payload:
        cur['support_1m'] = bool(payload.get('support_1m'))
    if not cur.get('name'):
        return {'ok': False, 'error': '名称不能为空'}
    try:
        data['providers'] = provs
        DIRECT_CFG.parent.mkdir(parents=True, exist_ok=True)
        DIRECT_CFG.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        try:
            os.chmod(DIRECT_CFG, 0o600)
        except Exception:
            pass
    except Exception as e:
        return {'ok': False, 'error': str(e)}
    return {'ok': True, 'id': pid}


def _provider_apply(pid):
    data = _direct_store()
    p = next((x for x in (data.get('providers') or []) if x.get('id') == pid), None)
    if not p:
        return {'ok': False, 'error': '供应商不存在'}
    if not p.get('base_url'):
        return {'ok': False, 'error': '请求地址为空'}
    try:
        live, env = _live_env()
        if not isinstance(live, dict):
            live = {}
        use_ccswitch = LIVE_SETTINGS.parent.is_dir()
        target_file = LIVE_SETTINGS if use_ccswitch else SETTINGS_PATH
        if not use_ccswitch:
            try:
                live = json.loads(SETTINGS_PATH.read_text(encoding='utf-8')) if SETTINGS_PATH.is_file() else {}
            except Exception:
                live = {}
            env = dict(live.get('env') or {})
        backup = ''
        try:
            bdir = HOME / '.claude' / f'snapshot-{time.strftime("%Y%m%d-%H%M%S")}-provider-apply'
            bdir.mkdir(parents=True, exist_ok=True)
            if target_file.is_file():
                shutil.copy2(str(target_file), str(bdir / 'settings.json'))
                backup = str(bdir / 'settings.json')
        except Exception:
            pass
        env = dict(env)
        main = str(p.get('model') or '')
        roles = p.get('role_models') or {}
        any_1m = bool(p.get('support_1m')) or any((p.get('role_1m') or {}).values())

        def _with1m(v):
            v = str(v or '').strip()
            if not v:
                return v
            if any_1m:
                return v if re.search(r'\[1m\]$', v, re.I) else v + '[1M]'
            return re.sub(r'\[1m\]$', '', v, flags=re.I)
        env['ANTHROPIC_BASE_URL'] = str(p.get('base_url') or '').strip()
        if p.get('api_key'):
            env['ANTHROPIC_AUTH_TOKEN'] = str(p.get('api_key'))
            if env.get('ANTHROPIC_API_KEY'):
                env['ANTHROPIC_API_KEY'] = str(p.get('api_key'))
        if main:
            mainv = _with1m(main)
            env['ANTHROPIC_MODEL'] = mainv
            live['model'] = mainv
        for rk, envk in (('sonnet', 'ANTHROPIC_DEFAULT_SONNET_MODEL'), ('opus', 'ANTHROPIC_DEFAULT_OPUS_MODEL'),
                         ('fable', 'ANTHROPIC_DEFAULT_FABLE_MODEL'), ('haiku', 'ANTHROPIC_DEFAULT_HAIKU_MODEL'),
                         ('subagent', 'CLAUDE_CODE_SUBAGENT_MODEL')):
            if roles.get(rk):
                env[envk] = _with1m(roles[rk])
        if any_1m:
            env['CLAUDE_CODE_MAX_CONTEXT_TOKENS'] = '1000000'
        live['env'] = env
        target_file.parent.mkdir(parents=True, exist_ok=True)
        target_file.write_text(json.dumps(live, ensure_ascii=False, indent=2), encoding='utf-8')
        try:
            import os as _os
            _os.chmod(target_file, 0o600)
        except Exception:
            pass
        return {'ok': True, 'id': pid, 'name': p.get('name'), 'backup': backup, 'target': str(target_file),
                'note': '新开窗口生效，已开窗口不变'}
    except Exception as e:
        return {'ok': False, 'error': str(e)}


def _provider_test(payload):
    """用最小请求测试供应商连通性（Anthropic Messages 格式）。"""
    import ssl
    import urllib.request
    pid = str(payload.get('id') or '')
    data = _direct_store()
    p = next((x for x in (data.get('providers') or []) if x.get('id') == pid), None)
    if not p:
        return {'ok': False, 'error': '供应商不存在'}
    base = str(p.get('base_url') or '').rstrip('/')
    if not base:
        return {'ok': False, 'error': '请求地址为空'}
    key = str(p.get('api_key') or '')
    if not key:
        return {'ok': False, 'error': '未配置 API Key'}
    model = re.sub(r'\[[^\]]*\]$', '', str(p.get('model') or '').strip())
    if not model:
        return {'ok': False, 'error': '未配置模型'}
    url = base + ('/messages' if base.endswith('/v1') else '/v1/messages')
    body = json.dumps({'model': model, 'max_tokens': 8, 'messages': [{'role': 'user', 'content': '只回复OK'}]}).encode()
    req = urllib.request.Request(url, data=body, headers={
        'content-type': 'application/json', 'x-api-key': key,
        'anthropic-version': '2023-06-01', 'authorization': 'Bearer ' + key,
    })
    t0 = time.time()
    try:
        ctx = ssl.create_default_context()
        try:
            import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except Exception:
            pass
        with urllib.request.urlopen(req, timeout=30, context=ctx) as r:
            d = json.loads(r.read())
        txt = ''
        for b in (d.get('content') or []):
            if isinstance(b, dict) and b.get('type') == 'text':
                txt = b.get('text') or ''
                break
        return {'ok': True, 'ms': int((time.time() - t0) * 1000), 'text': txt[:40], 'model': d.get('model') or model}
    except Exception as e:
        body = ''
        code = getattr(e, 'code', None)
        try:
            body = e.read().decode('utf-8', 'ignore')[:200]
        except Exception:
            pass
        return {'ok': False, 'ms': int((time.time() - t0) * 1000), 'error': str(e)[:120], 'status': code, 'detail': body}


MECH_DIR = HOME / '.config' / 'claude-local-view' / 'mechanism'


def _diagnostics():
    items = []
    try:
        claude_ok = bool(CLAUDE_BIN and (os.path.isfile(CLAUDE_BIN) or shutil.which(CLAUDE_BIN)))
    except Exception:
        claude_ok = False
    items.append({'key': 'cli', 'ok': claude_ok, 'label': 'Claude CLI',
                  'detail': CLAUDE_BIN if claude_ok else '未找到 claude（请先安装 Claude Code CLI）'})
    ch = _current_channel_full()
    items.append({'key': 'provider', 'ok': bool(ch.get('model') and ch.get('base_url')), 'label': '供应商',
                  'detail': ((ch.get('source') or '') + ' · ' + (ch.get('model') or '未配置')).strip(' ·')})
    proxy_ok = bool(PROXY_STATE.get('ok'))
    proxy_detail = (f'{SWITCHKIT_PORT} 在线' if proxy_ok else (PROXY_STATE.get('error') or f'{SWITCHKIT_PORT} 离线（需本软件运行）'))
    items.append({'key': 'proxy', 'ok': proxy_ok, 'label': '路由代理', 'detail': proxy_detail})
    inj = bool(_read_prefs().get('mechanism_injected'))
    items.append({'key': 'inject', 'ok': inj, 'label': '双层机制',
                  'detail': '已注入' if inj else '未注入（可在路由页一键注入）'})
    try:
        cfgdir = HOME / '.config' / 'claude-local-view'
        cfgdir.mkdir(parents=True, exist_ok=True)
        writable = os.access(cfgdir, os.W_OK)
    except Exception:
        writable = False
    items.append({'key': 'storage', 'ok': writable, 'label': '配置目录', 'detail': str(HOME / '.config' / 'claude-local-view')})
    hooks_info = {'total': 0, 'ok': 0, 'items': []}
    try:
        hs = json.loads(HOME.joinpath('.claude', 'settings.json').read_text(encoding='utf-8')).get('hooks') or {}
        for ev, arr in hs.items():
            for grp in arr or []:
                for h in (grp.get('hooks') or []):
                    sp = _parse_cmd_script(h.get('command', ''))
                    ok = bool(sp and os.path.isfile(sp))
                    hooks_info['total'] += 1
                    if ok:
                        hooks_info['ok'] += 1
                    hooks_info['items'].append({'event': ev, 'script': os.path.basename(sp) if sp else (h.get('command') or '')[:60], 'ok': ok})
    except Exception:
        pass
    return {'items': items, 'hooks': hooks_info, 'skip_perms_default': _default_skip_perms(),
            'app_version': _app_version(), 'app_pid': _app_pid(),
            'instance_token': os.environ.get('CLAUDE_HELM_INSTANCE_TOKEN') or '',
            'ok': all(i['ok'] for i in items if i['key'] in ('cli', 'provider')), 'ts': time.time()}


def _undo_inject():
    pf = _read_prefs()
    pf['router_default'] = False
    pf['mechanism_injected'] = False
    pf.pop('injected_at', None)
    _write_prefs(pf)
    return {'ok': True, 'router_default': False, 'injected': False}


def _inject_route():
    """一键注入：把决策/执行双层机制的配置、提示词与说明写入本机（不动全局 CLAUDE.md）。
    写前检查代理可用；任何一步失败回滚本次改动的 dual 配置，且不设置注入标记。"""
    ch = _current_channel_full()
    m = _load_switchkit()
    if not m:
        return {'ok': False, 'error': 'switchkit 不可用'}
    if not (ch.get('model') and ch.get('base_url')):
        return {'ok': False, 'error': '未找到当前通道配置：请先在「直通」里选择或新增一个供应商（含模型 / 请求地址 / API Key）'}
    if not _proxy_ok():
        return {'ok': False, 'error': f'路由代理未就绪（8787）：{PROXY_STATE.get("error") or "未启动"}，已取消注入'}
    prev_dual = None
    try:
        prev_dual = m.load_dual()
    except Exception:
        prev_dual = None
    prev_prefs = _read_prefs()

    def _rollback_dual():
        if prev_dual is not None:
            try:
                m.save_dual(prev_dual)
            except Exception:
                pass
    r = _sync_route_channel()
    if not r.get('ok'):
        _rollback_dual()
        return r
    try:
        cur = m.load_dual()
        cur['proxy_mode'] = 'split'
        m.save_dual(cur)
        back = m.load_dual()
        if str(back.get('proxy_mode')) != 'split':
            raise RuntimeError('写入后读回模式不是 split')
    except Exception as e:
        _rollback_dual()
        return {'ok': False, 'error': f'写入双层模式失败：{e}'}
    wrote = []
    injected_at = time.strftime('%Y-%m-%d %H:%M:%S')
    try:
        MECH_DIR.mkdir(parents=True, exist_ok=True)
        decide = getattr(m, 'DECIDE_SYS', '') or ('你是决策层：先想后写。输出结构化执行规格，分四块：【目标】一句话；【前置】需要什么；【步骤】编号列出每步一句；【验收】怎么算完成。不写成品正文，≤200 字。')
        execute = getattr(m, 'EXEC_SYS', '') or '你是执行层：严格按给定规格完成任务，不改规格、不自由发挥。直接输出成品。'
        files = {
            '决策层提示词.md': '# 决策层提示词\n\n' + decide + '\n',
            '执行层提示词.md': '# 执行层提示词\n\n' + execute + '\n',
            '机制说明.md': (
                '# 角色分离 / 执行机制（由 Claude Helm注入）\n\n'
                '- 决策层：先产出结构化执行规格（目标 / 前置 / 步骤 / 验收，≤200 字）。\n'
                '- 执行层：严格按规格完成任务，不自由发挥。\n'
                '- 分流：本软件内置路由代理（http://127.0.0.1:8787）识别任务类型并按处理规则决定走「双层分工」或「沿用原方式」。\n'
                '- 生效条件：保持本软件运行（代理在进程内）；新建窗口勾选/默认「经双层路由」，或把工具 base_url 指向代理；处理规则需「按当前模型打分」后才会走双层分工。\n'
                '- 已写入：双层路由配置（决策层/执行层模型与端点）、本说明与两份提示词；未修改你的全局 CLAUDE.md。\n'
            ),
            'config.json': json.dumps({
                'injected_at': injected_at, 'model': r.get('model'), 'base_url': r.get('base_url'),
                'proxy_url': f'http://127.0.0.1:{SWITCHKIT_PORT}/v1', 'proxy_mode': 'split', 'router_default': True,
            }, ensure_ascii=False, indent=2),
        }
        for name, content in files.items():
            fp = MECH_DIR / name
            fp.write_text(content, encoding='utf-8')
            wrote.append(str(fp))
    except Exception as e:
        _rollback_dual()
        return {'ok': False, 'error': f'写机制文件失败: {e}'}
    try:
        pf = dict(prev_prefs or {})
        pf['router_default'] = True
        pf['mechanism_injected'] = True
        pf['injected_at'] = injected_at
        _write_prefs(pf)
    except Exception as e:
        _rollback_dual()
        try:
            _write_prefs(prev_prefs)
        except Exception:
            pass
        return {'ok': False, 'error': f'写入偏好设置失败: {e}'}
    return {'ok': True, 'model': r.get('model'), 'base_url': r.get('base_url'),
            'proxy_url': f'http://127.0.0.1:{SWITCHKIT_PORT}/v1', 'router_default': True,
            'wrote': wrote,
            'steps': ['读取当前通道模型与 API', '写入决策层 / 执行层配置', '开启双层分工 + 新窗口默认经双层路由', '写入机制说明与两份提示词'],
            'note': '配置已写入，新窗口默认经过路由代理。当前处理规则若未打分/已过期，请到「路由 → 双层路由 → 按当前模型打分」，打分后才会走双层分工。'}


def _sync_route_channel():
    """把当前通道的模型/端点/key 填入决策层与执行层（写前备份 dual.json）。"""
    ch = _current_channel_full()
    m = _load_switchkit()
    if not ch.get('model'):
        return {'ok': False, 'error': '未找到当前通道模型：请先在「直通」里选择或新增供应商'}
    if not m:
        return {'ok': False, 'error': 'switchkit 不可用'}
    model = re.sub(r'\[[^\]]*\]$', '', str(ch.get('model')).strip())
    base = str(ch.get('base_url') or '').rstrip('/')
    if base and not re.search(r'/v\d+$', base):
        base = base + '/v1'
    tok = str(ch.get('token') or '')
    try:
        cur = m.load_dual()
        for lay in ('decision', 'execution'):
            dst = cur.setdefault(lay, {})
            dst['model'] = model
            dst['base_url'] = base
            if tok:
                dst['key_file'] = tok
        try:
            m.CFG.mkdir(parents=True, exist_ok=True)
            if m.DUAL.is_file():
                shutil.copy2(str(m.DUAL), str(m.DUAL) + '.bak-' + time.strftime('%Y%m%d-%H%M%S'))
        except Exception:
            pass
        m.save_dual(cur)
        try: os.chmod(m.DUAL, 0o600)
        except Exception: pass
        return {'ok': True, 'model': model, 'base_url': base, 'key_saved': bool(tok)}
    except Exception as e:
        return {'ok': False, 'error': str(e)}


def _http_list_models(base, key):
    import ssl
    import urllib.request
    base = str(base or '').strip().rstrip('/')
    key = str(key or '').strip()
    if not base:
        return {'ok': False, 'error': 'API 地址为空'}
    if not key:
        return {'ok': False, 'error': '缺少 API Key'}
    urls = [base + ('/models' if base.endswith('/v1') else '/v1/models')]
    if not base.endswith('/v1'):
        urls.append(base + '/models')
    last = ''
    for url in urls:
        for hdr in ({'Authorization': 'Bearer ' + key}, {'x-api-key': key, 'anthropic-version': '2023-06-01'}):
            try:
                req = urllib.request.Request(url, headers={'User-Agent': 'claude-helm', **hdr})
                ctx = ssl.create_default_context()
                try:
                    import certifi
                    ctx = ssl.create_default_context(cafile=certifi.where())
                except Exception:
                    pass
                with urllib.request.urlopen(req, timeout=20, context=ctx) as r:
                    d = json.loads(r.read())
                arr = d.get('data') or d.get('models') or (d if isinstance(d, list) else [])
                ids = []
                for x in arr:
                    mid = (x.get('id') or x.get('name') or x.get('model')) if isinstance(x, dict) else str(x)
                    if mid and str(mid) not in ids:
                        ids.append(str(mid))
                if ids:
                    ids.sort()
                    return {'ok': True, 'models': ids, 'count': len(ids)}
                last = '响应里没有模型列表'
            except Exception as e:
                last = str(e)[:120]
    return {'ok': False, 'error': last or '获取模型列表失败'}


def _route_layer_models(payload):
    layer = str(payload.get('layer') or 'decision')
    layer = {'dec': 'decision', 'exe': 'execution'}.get(layer, layer)
    if layer not in ('decision', 'execution'):
        return {'ok': False, 'error': 'bad layer'}
    m = _load_switchkit()
    cur = {}
    if m:
        try:
            cur = m.load_dual().get(layer) or {}
        except Exception:
            cur = {}
    base = str(payload.get('base_url') or cur.get('base_url') or '').strip()
    key = str(payload.get('api_key') or '').strip()
    if not key and m and cur.get('key_file'):
        try:
            key = m.read_key(cur.get('key_file')) or ''
        except Exception:
            key = ''
    return _http_list_models(base, key)


def _route_ping(layer):
    m = _load_switchkit()
    if not m:
        return {'ok': False, 'error': 'switchkit 不可用'}
    layer = {'dec': 'decision', 'exe': 'execution'}.get(str(layer or ''), layer)
    if layer not in ('decision', 'execution'):
        return {'ok': False, 'error': 'bad layer'}
    try:
        cfg = m.load_dual().get(layer, {})
        r = m.call_layer(layer, cfg, '', '只回复两个字：通了', 'PING')
        return {'ok': not r.get('error'), 'layer': layer, 'model': cfg.get('model', ''),
                'content': (r.get('content') or '')[:200], 'error': r.get('error'), 'sec': r.get('sec')}
    except Exception as e:
        return {'ok': False, 'error': str(e)}


_SCORE_LOCK = threading.Lock()


def _route_score_state():
    m = _load_switchkit()
    init = dict(getattr(m, 'INIT', {}) or {}) if m else {}
    return {'ok': bool(m), 'running': bool(init.get('running')), 'done': int(init.get('done') or 0),
            'total': int(init.get('total') or 0), 'line': str(init.get('line') or ''),
            'ts': str(init.get('ts') or '')}


def _route_score_start():
    m = _load_switchkit()
    if not m:
        return {'ok': False, 'error': 'switchkit 不可用'}
    if not _proxy_ok():
        return {'ok': False, 'error': '路由代理不可用'}
    try:
        if (getattr(m, 'INIT', {}) or {}).get('running'):
            return {'ok': False, 'error': '打分正在进行中，请等待完成'}
    except Exception:
        pass
    if _SCORE_LOCK.locked():
        return {'ok': False, 'error': '打分正在进行中，请等待完成'}
    try:
        m.INIT.update(running=True, done=0, total=20, line='准备中…', t0=time.time())
    except Exception:
        pass

    def run():
        with _SCORE_LOCK:
            try:
                res = m.api_init_rules()
                if isinstance(res, dict) and not res.get('ok', True):
                    _log_err('route_score', RuntimeError(str(res)[:200]))
            except Exception as e:
                _log_err('route_score', e)
                try:
                    m.INIT.update(running=False, line='打分失败：' + str(e)[:100])
                except Exception:
                    pass
    threading.Thread(target=run, daemon=True).start()
    return {'ok': True, 'started': True, 'note': '已开始按当前模型打分（五类，约 20 次调用，2–5 分钟）'}


def _origin_ok(handler):
    """写接口防跨站：Host 必须是精确的本机回环主机；带 Origin 时必须与 Host 同源（host:port 一致）。"""
    try:
        from urllib.parse import urlsplit
        host_raw = (handler.headers.get('Host') or '').strip().lower()
        if not host_raw:
            return False
        hp = urlsplit('//' + host_raw)
        hostname = (hp.hostname or '').lower()
        if hostname not in ('127.0.0.1', 'localhost', '::1'):
            return False
        origin = handler.headers.get('Origin')
        if origin:
            op = urlsplit(origin)
            if op.scheme != 'http' or op.username or op.password:
                return False
            if (op.hostname or '').lower() not in ('127.0.0.1', 'localhost', '::1'):
                return False
            if (op.netloc or '').lower() != host_raw:
                return False
        return True
    except Exception:
        return False


def _llm_anthropic_call(messages, max_tokens=1200, timeout=60):
    import ssl
    import urllib.request
    env = {}
    try:
        env = (json.loads(LIVE_SETTINGS.read_text(encoding='utf-8')).get('env') or {})
    except Exception:
        pass
    ch = _channel_info()
    base = str(env.get('ANTHROPIC_BASE_URL') or ch.get('base_url') or '').rstrip('/')
    key = str(env.get('ANTHROPIC_AUTH_TOKEN') or env.get('ANTHROPIC_API_KEY') or '')
    model = re.sub(r'\[[^\]]*\]$', '', str(env.get('ANTHROPIC_MODEL') or ch.get('model') or '').strip())
    if not (base and key and model):
        return {'ok': False, 'error': '当前通道缺少 API 配置'}
    url = base + ('/messages' if base.endswith('/v1') else '/v1/messages')
    body = json.dumps({'model': model, 'max_tokens': max_tokens, 'messages': messages,
                       'system': '你是 Claude Code 会话接续助手。'}, ensure_ascii=False).encode()
    req = urllib.request.Request(url, data=body, headers={
        'content-type': 'application/json', 'x-api-key': key,
        'anthropic-version': '2023-06-01', 'authorization': 'Bearer ' + key})
    try:
        ctx = ssl.create_default_context()
        try:
            import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except Exception:
            pass
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            d = json.loads(r.read())
        txt = ''.join(b.get('text', '') for b in (d.get('content') or []) if isinstance(b, dict) and b.get('type') == 'text').strip()
        if not txt:
            return {'ok': False, 'error': '模型返回空内容'}
        return {'ok': True, 'text': txt, 'model': d.get('model') or model}
    except Exception as e:
        detail = ''
        try:
            detail = e.read().decode('utf-8', 'ignore')[:200]
        except Exception:
            pass
        return {'ok': False, 'error': (str(e)[:120] + (' ' + detail if detail else ''))}


def _session_continuation(sid):
    sf = _find_session_file(sid)
    wins = list_windows().get('windows') or []
    w = next((x for x in wins if x.get('sessionId') == sid), None)
    if not sf:
        return {'ok': False, 'error': '找不到该窗口的会话转录'}
    try:
        d = _parse_events(sf)
    except Exception as e:
        return {'ok': False, 'error': str(e)}
    evs = d.get('events') or []
    cwd = (w or {}).get('cwd') or (d.get('session') or {}).get('cwd') or ''
    title = (d.get('session') or {}).get('title') or (w or {}).get('responsibility') or ''
    ctx_pct = (w or {}).get('context_pct')
    lines = []
    total = 0
    for ev in evs[-140:]:
        k = ev.get('kind')
        if k == 'text' and ev.get('role') == 'user':
            t = '[用户] ' + re.sub(r'\s+', ' ', str(ev.get('text') or ''))[:500]
        elif k == 'text' and ev.get('role') == 'assistant':
            t = '[助手] ' + re.sub(r'\s+', ' ', str(ev.get('text') or ''))[:700]
        elif k == 'thinking':
            continue
        elif k == 'tool':
            inp = ev.get('input') or {}
            hint = ''
            for key in ('command', 'file_path', 'path', 'query', 'url', 'description', 'prompt'):
                if isinstance(inp.get(key), str):
                    hint = inp[key][:120].replace('\n', ' ')
                    break
            if not hint:
                try:
                    hint = json.dumps(inp, ensure_ascii=False)[:120]
                except Exception:
                    hint = ''
            t = '[工具:' + str(ev.get('name') or '?') + '] ' + hint + (' ✗错误' if ev.get('is_error') else '')
        else:
            continue
        if total + len(t) > 9000:
            break
        lines.append(t)
        total += len(t)
    digest = '\n'.join(lines)
    if not digest.strip():
        return {'ok': False, 'error': '该会话暂无可用于生成接续提示词的对话内容'}
    meta = f'窗口任务：{title}\n工作目录：{cwd}\n上下文用量：{ctx_pct if ctx_pct is not None else "?"}%'
    ask = (
        '下面是一个 Claude Code 会话的最近记录。请为它写一段「接续提示词」，用于在新的 Claude Code 窗口里接着当前工作干。\n'
        '要求：\n1. 用第一人称「请接续…」或中性任务书形式，中文；\n'
        '2. 包含：任务目标 / 已完成与关键结论 / 关键文件或命令 / 接下来要做的事 / 约束与红线；\n'
        '3. 只输出提示词正文，不要寒暄、不要解释，300-800 字左右，信息要能直接让新窗口上手。\n\n'
        + meta + '\n\n=== 会话片段 ===\n' + digest + '\n=== 片段结束 ===\n'
    )
    res = _llm_anthropic_call([{'role': 'user', 'content': ask}], max_tokens=1400, timeout=90)
    if res.get('ok') and res.get('text'):
        return {'ok': True, 'prompt': res['text'].strip(), 'source': 'model', 'model': res.get('model'), 'context_pct': ctx_pct}
    # 本地兜底：抽取最近用户请求与助手结论拼成接续提示词
    last_user = next((re.sub(r'\s+', ' ', str(e.get('text') or ''))[:400] for e in reversed(evs) if e.get('kind') == 'text' and e.get('role') == 'user'), '')
    last_asst = next((re.sub(r'\s+', ' ', str(e.get('text') or ''))[:500] for e in reversed(evs) if e.get('kind') == 'text' and e.get('role') == 'assistant'), '')
    files = []
    for e in evs[-120:]:
        if e.get('kind') == 'tool':
            inp = e.get('input') or {}
            fp = inp.get('file_path') or inp.get('path')
            if fp and fp not in files:
                files.append(fp)
    fallback = (f'请接续上一段 Claude Code 会话。\n\n【原任务 / 窗口】{title}\n【工作目录】{cwd}\n'
                f'【上下文用量】{ctx_pct if ctx_pct is not None else "?"}%\n\n'
                f'【最近一次用户要求】\n{last_user or "（见会话记录）"}\n\n'
                f'【最近助手进展】\n{last_asst or "（无文本回复）"}\n\n'
                + (('【涉及的文件】\n' + '\n'.join('- ' + f for f in files[:12]) + '\n\n') if files else '')
                + '请在此基础上继续推进，不要重复已完成的工作；先核对当前状态，再继续执行。')
    return {'ok': True, 'prompt': fallback, 'source': 'local', 'warning': res.get('error'),
            'context_pct': ctx_pct}


def _list_dirs(path):
    raw = str(path or '').strip()
    home = str(HOME)
    p = os.path.abspath(os.path.expanduser(raw)) if raw else home
    if not os.path.isdir(p):
        p = home
    dirs = []
    try:
        with os.scandir(p) as it:
            for e in it:
                try:
                    if e.name.startswith('.'):
                        continue
                    if e.is_dir(follow_symlinks=True):
                        dirs.append({'name': e.name, 'path': os.path.join(p, e.name)})
                except Exception:
                    continue
    except Exception as ex:
        return {'ok': False, 'error': f'无法读取该目录：{ex}', 'path': p, 'home': home}
    dirs.sort(key=lambda x: x['name'].lower())
    parent = os.path.dirname(p)
    if parent == p:
        parent = ''
    return {'ok': True, 'path': p, 'parent': parent, 'home': home,
            'desktop': str(HOME / 'Desktop'), 'dirs': dirs[:600], 'ts': time.time()}


def _session_compact(sid, pid=None):
    info = _managed_lookup(sid)
    if info is not None and pid not in (None, '') and str(info.get('pid')) != str(pid):
        return {'ok': False, 'code': 'target_mismatch', 'error': '目标窗口进程与当前选中的窗口不一致，已取消'}
    if not info:
        if _live_records_for_sid(sid):
            return {'ok': False, 'code': 'external',
                    'error': '外部 CLI 窗口无法从视图代发斜杠命令：请在对应终端窗口输入 /compact（若不需要保留对话，也可用「本窗接续」）'}
        return {'ok': False, 'code': 'not_running', 'error': '窗口进程不在运行'}
    res = _managed_send(sid, '/compact')
    if res.get('ok'):
        res['compacting'] = True
    return res


def _continuation_apply(d):
    sid = str(d.get('sessionId') or '')
    pid = d.get('pid')
    pid_s = str(pid) if pid not in (None, '') else ''
    raw_prompt = d.get('prompt')
    if not isinstance(raw_prompt, str):
        return {'ok': False, 'error': '接续提示词类型不合法'}
    prompt = raw_prompt.strip()
    mode = str(d.get('mode') or '')
    if not prompt:
        return {'ok': False, 'error': '接续提示词为空'}
    wins = list_windows().get('windows') or []
    matches = [x for x in wins if x.get('sessionId') == sid and (not pid_s or str(x.get('pid')) == pid_s)]
    if len(matches) > 1:
        return {'ok': False, 'code': 'ambiguous', 'error': '该会话有多个运行中的窗口进程，请从左侧选择具体窗口后重试'}
    w = matches[0] if matches else None
    if not w:
        return {'ok': False, 'error': '找不到目标窗口'}
    minfo = _managed_lookup(sid)
    if minfo is not None and pid_s and str(minfo.get('pid')) != pid_s:
        return {'ok': False, 'code': 'target_mismatch', 'error': '目标窗口进程与当前选中的窗口不一致，已取消'}
    if mode == 'replace':
        if minfo is not None:
            cwd = minfo.get('cwd') or w.get('cwd') or str(HOME)
            model = minfo.get('model') or None
            # 接续新建的窗口一律直连（不经双层路由）：8787 的 switchkit 适配器只转文本、
            # 不转 tools/tool_use，经路由的窗口无法执行工具；与「新窗口默认不勾经双层路由」一致。
            via = False
            name = minfo.get('name') or None
            # 保持原窗口的权限设置；先完成前置检查，再启动新窗成功后才关闭旧窗
            skip = minfo.get('skip_perms')
            pre = _spawn_preflight(cwd, via)
            if pre:
                return {'ok': False, 'error': pre, 'stage': 'preflight'}
            res = _spawn_managed(text=None, cwd=cwd, model=model, name=name,
                                 via_router=via, skip_perms=skip)
            if not res.get('ok'):
                return res
            new_sid = res['sessionId']
            sres = _managed_send(new_sid, prompt)
            if not sres.get('ok'):
                _discard_managed(new_sid)
                return {'ok': False, 'error': '新窗口启动成功但接续提示词发送失败：' +
                        str(sres.get('error') or sres.get('code'))}
            cr = close_session(sid)
            if not cr.get('ok'):
                return {'ok': False, 'code': 'old_close_failed', 'sessionId': new_sid,
                        'error': '新窗口已接续，但旧窗口未能关闭：' + str(cr.get('error') or cr.get('code'))}
            res['replaced'] = sid
            return res
        # 外部 CLI 窗口：复核进程身份后结束该会话进程（保留转录），在原工作目录新建承载接续提示词的窗口
        recs = _live_records_for_sid(sid)
        if pid_s:
            recs = [r for r in recs if str(r.get('pid')) == pid_s]
        if len(recs) > 1:
            return {'ok': False, 'code': 'ambiguous', 'error': '该会话有多个运行中的窗口进程，无法确定要结束哪一个'}
        if not recs:
            return {'ok': False, 'code': 'not_running', 'error': '窗口进程不在运行'}
        if not pid_s:
            return {'ok': False, 'code': 'pid_required', 'error': '替换外部窗口必须明确指定窗口 PID，已取消（请从左侧重新选择窗口）'}
        rec = recs[0]
        tpid = rec.get('pid')
        id_err = _verify_external_pid(rec, sid, pid_s)
        if id_err:
            return {'ok': False, 'code': 'identity_mismatch', 'error': '已拒绝终止外部窗口进程：' + id_err}
        cwd = w.get('cwd') or rec.get('cwd') or str(HOME)
        via = False  # 接续新窗一律直连（见 replace 分支注释）
        pre = _spawn_preflight(cwd, via)
        if pre:
            return {'ok': False, 'error': pre, 'stage': 'preflight'}
        res = _spawn_managed(text=None, cwd=cwd, model=None,
                             name='续-' + str(w.get('label') or '')[:24], via_router=via)
        if not res.get('ok'):
            return res
        new_sid = res['sessionId']
        id_err2 = _verify_external_pid(rec, sid, pid_s)
        if id_err2:
            _discard_managed(new_sid)
            return {'ok': False, 'code': 'identity_mismatch', 'error': '已拒绝终止外部窗口进程：' + id_err2}
        try:
            os.kill(int(tpid), 15)
        except Exception as e:
            _discard_managed(new_sid)
            return {'ok': False, 'error': f'结束外部窗口进程失败: {e}'}
        alive = True
        for _ in range(25):
            if not _pid_alive(tpid):
                alive = False
                break
            time.sleep(0.1)
        if alive:
            _discard_managed(new_sid)
            return {'ok': False, 'error': '外部窗口进程未在限定时间内退出，已取消替换（新窗口已回收）'}
        sres = _managed_send(new_sid, prompt)
        if not sres.get('ok'):
            _discard_managed(new_sid)
            return {'ok': False, 'error': '接续提示词发送失败：' + str(sres.get('error') or sres.get('code'))}
        res['replaced'] = sid
        res['killed_external'] = True
        return res
    if mode == 'new_window':
        cwd = w.get('cwd') or (minfo.get('cwd') if minfo else None) or str(HOME)
        via = False  # 接续新窗一律直连（见 replace 分支注释）
        pre = _spawn_preflight(cwd, via)
        if pre:
            return {'ok': False, 'error': pre, 'stage': 'preflight'}
        res = _spawn_managed(text=prompt, cwd=cwd, model=None, name=None, via_router=via)
        if res.get('ok'):
            res['from'] = sid
        return res
    return {'ok': False, 'error': '未知 mode'}

class Handler(BaseHTTPRequestHandler):
    server_version = 'CCLocalView/0.1'

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype='application/json; charset=utf-8'):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode('utf-8')
        elif isinstance(body, str):
            body = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def _term_sse(self, sid, since):
        """原生终端输出流（SSE）：先回放环形缓冲，再实时推送；进程退出发 event: exit。"""
        ts = _term_get(sid)
        if ts is None:
            self._send(404, {'error': 'term window not found'})
            return
        try:
            cur = max(0, int(str(since).strip()))
        except Exception:
            cur = 0
        self.protocol_version = 'HTTP/1.1'
        self.close_connection = True
        try:
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Accel-Buffering', 'no')
            self.send_header('Transfer-Encoding', 'chunked')
            self.end_headers()
        except Exception:
            return

        def _chunk(payload):
            if not payload:
                return
            self.wfile.write(('%x\r\n' % len(payload)).encode('ascii') + payload + b'\r\n')
            self.wfile.flush()

        try:
            while True:
                with ts.cond:
                    gap_from = cur
                    if cur < ts.base:
                        cur = ts.base
                    gap_to = cur
                    if cur < ts.end:
                        chunk = bytes(ts.buf[cur - ts.base:])
                        cur = ts.end
                    else:
                        chunk = None
                    closed = ts.closed
                    code = ts.exit_code
                if gap_to > gap_from:
                    _chunk(('event: gap\ndata: %s\n\n' % json.dumps({'from': gap_from, 'to': gap_to, 'dropped': gap_to - gap_from})).encode('ascii'))
                if chunk:
                    _chunk(('id: %d\ndata: %s\n\n' % (cur, base64.b64encode(chunk).decode('ascii'))).encode('ascii'))
                    continue
                if closed:
                    break
                with ts.cond:
                    if ts.end <= cur and not ts.closed:
                        ts.cond.wait(15)
                    more = ts.end > cur or ts.closed
                if not more:
                    _chunk(b': ping\n\n')
            _chunk(('event: exit\ndata: %s\n\n' % (code if code is not None else '')).encode('ascii'))
            self.wfile.write(b'0\r\n\r\n')
            self.wfile.flush()
        except Exception:
            pass

    def do_GET(self):
        try:
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            if path == '/api/term/stream':
                qs = parse_qs(parsed.query)
                since = (qs.get('since') or [''])[0] or (self.headers.get('Last-Event-ID') or '')
                self._term_sse((qs.get('sid') or [''])[0], since)
                return
            if path == '/api/sessions':
                self._send(200, {'sessions': list_sessions(), 'ts': time.time()})
                return
            if path == '/api/windows':
                self._send(200, list_windows())
                return
            if path == '/api/mechanisms':
                self._send(200, list_mechanisms())
                return
            if path == '/api/route':
                self._send(200, _route_state())
                return
            if path == '/api/route/score_status':
                self._send(200, _route_score_state())
                return
            if path == '/api/providers':
                self._send(200, _providers_state())
                return
            if path == '/api/mcp':
                self._send(200, _mcp_list())
                return
            if path == '/api/mcp/catalog':
                qs = parse_qs(parsed.query)
                self._send(200, _mcp_catalog_state(force=((qs.get('refresh') or [''])[0] in ('1', 'true'))))
                return
            if path == '/api/memory':
                self._send(200, _memory_index())
                return
            if path.startswith('/api/skill/'):
                self._send(200, _skill_item(unquote(path[len('/api/skill/'):])))
                return
            if path.startswith('/api/memory/'):
                self._send(200, _memory_item(unquote(path[len('/api/memory/'):])))
                return
            if path == '/api/onboarding/status':
                self._send(200, _onboarding_status())
                return
            if path == '/api/tasks':
                self._send(200, _tasks_list())
                return
            if path == '/api/doc':
                qs = parse_qs(parsed.query)
                self._send(200, _read_doc((qs.get('path') or [''])[0]))
                return
            if path == '/api/settings/cross_session':
                self._send(200, {'value': _cross_session_mode()})
                return
            if path == '/api/diagnostics':
                self._send(200, _diagnostics())
                return
            if path == '/api/cli/version':
                qs = parse_qs(parsed.query)
                self._send(200, _cli_version_state(force=((qs.get('force') or [''])[0] in ('1', 'true'))))
                return
            if path == '/api/app/version':
                qs = parse_qs(parsed.query)
                self._send(200, _app_version_state(force=((qs.get('force') or [''])[0] in ('1', 'true'))))
                return
            if path == '/api/app/update/status':
                _st = _app_update_state()
                _st['active_work'] = _app_active_work_summary()
                self._send(200, _st)
                return
            if path == '/api/fs/dirs':
                qs = parse_qs(parsed.query)
                self._send(200, _list_dirs((qs.get('path') or [''])[0]))
                return
            if path.startswith('/api/subagent/'):
                rest = path[len('/api/subagent/'):]
                parts = rest.split('/')
                if len(parts) != 3 or not all(
                        re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', p) and '..' not in p for p in parts):
                    self._send(400, {'error': 'bad subagent path'})
                    return
                pk, sid, aid = parts
                base = PROJECTS / pk / sid / 'subagents'
                jf = base / (aid + '.jsonl')
                if not jf.is_file():
                    self._send(404, {'error': 'subagent not found'})
                    return
                meta = {}
                mf = base / (aid + '.meta.json')
                if mf.is_file():
                    try:
                        meta = json.loads(mf.read_text(encoding='utf-8'))
                    except Exception:
                        meta = {}
                res = _parse_events(jf)
                res['subagent'] = {
                    'id': aid,
                    'agentType': meta.get('agentType') or '',
                    'description': meta.get('description') or '',
                    'model': meta.get('model') or '',
                    'spawnDepth': meta.get('spawnDepth') or 1,
                    'toolUseId': meta.get('toolUseId') or '',
                    'finished': meta.get('finished'),
                    'parent_session': sid, 'project_key': pk,
                }
                self._send(200, res)
                return
            if path.startswith('/api/session/'):
                rest = path[len('/api/session/'):]
                parts = rest.split('/', 1)
                if len(parts) != 2 or not all(re.fullmatch(r'[A-Za-z0-9._-]+', p) for p in parts):
                    self._send(400, {'error': 'bad session path'})
                    return
                pk, sid = parts
                f = PROJECTS / pk / (sid + '.jsonl')
                if not f.is_file():
                    self._send(404, {'error': 'session not found'})
                    return
                self._send(200, _parse_events(f))
                return
            # static
            if path == '/':
                rel = 'index.html'
            elif path.startswith('/static/'):
                rel = path[len('/static/'):]
            else:
                self._send(404, {'error': 'not found'})
                return
            target = (STATIC / rel).resolve()
            if not str(target).startswith(str(STATIC.resolve()) + '/') and target != STATIC.resolve():
                self._send(403, {'error': 'forbidden'})
                return
            if not target.is_file():
                self._send(404, {'error': 'not found'})
                return
            ctype = 'text/html; charset=utf-8' if target.suffix == '.html' else \
                    'application/javascript; charset=utf-8' if target.suffix == '.js' else \
                    'text/css; charset=utf-8' if target.suffix == '.css' else 'application/octet-stream'
            self._send(200, target.read_bytes(), ctype)
        except BrokenPipeError:
            pass
        except Exception as e:
            try:
                self._send(500, {'error': str(e)})
            except Exception:
                pass


    def _read_body(self):
        try:
            n = int(self.headers.get('Content-Length') or 0)
            raw = self.rfile.read(n) if n > 0 else b''
            return json.loads(raw.decode('utf-8') or '{}') if raw else {}
        except Exception:
            return {}

    def do_POST(self):
        try:
            if not _origin_ok(self):
                self._send(403, {'ok': False, 'error': 'forbidden origin'})
                return
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            d = self._read_body()
            if path == '/api/session/new':
                _sp = d.get('skip_perms')
                self._send(200, _spawn_managed(text=d.get('text'), cwd=d.get('cwd'), model=d.get('model'),
                                                name=d.get('name'), via_router=bool(d.get('via_router')),
                                                skip_perms=(bool(_sp) if _sp is not None else None)))
                return
            if path == '/api/term/new':
                _sp = d.get('skip_perms')
                self._send(200, _term_spawn(text=d.get('text'), cwd=d.get('cwd'), model=d.get('model'),
                                            name=d.get('name'), via_router=bool(d.get('via_router')),
                                            skip_perms=(bool(_sp) if _sp is not None else None),
                                            resume_sid=d.get('resume')))
                return
            if path == '/api/term/resume':
                self._send(200, _term_resume(d.get('sessionId') or '', d.get('pid')))
                return
            if path == '/api/term/input':
                self._send(200, _term_input(d.get('sid') or '', d.get('data') or ''))
                return
            if path == '/api/term/resize':
                self._send(200, _term_resize(d.get('sid') or '', d.get('cols'), d.get('rows')))
                return
            if path == '/api/session/send':
                self._send(200, send_to_session(d.get('sessionId') or '', d.get('text') or '', pid=d.get('pid'),
                                                images=d.get('images'), client_msg_id=d.get('client_msg_id')))
                return
            if path == '/api/session/queue/recall':
                self._send(200, _pending_recall(d.get('sessionId') or '', pid=d.get('pid')))
                return
            if path == '/api/session/queue/flush':
                self._send(200, _pending_flush_one(d.get('sessionId') or '', pid=d.get('pid')))
                return
            if path == '/api/open_url':
                self._send(200, _open_external_url(d))
                return
            if path == '/api/window/title':
                self._send(200, _set_window_title(d))
                return
            if path == '/api/session/close':
                self._send(200, close_session(d.get('sessionId') or '', pid=d.get('pid')))
                return
            if path == '/api/session/interrupt':
                self._send(200, interrupt_session(d.get('sessionId') or '', pid=d.get('pid')))
                return
            if path == '/api/cli/update':
                self._send(200, _cli_update())
                return
            if path == '/api/app/update/start':
                self._send(200, _app_update_start(d.get('version')))
                return
            if path == '/api/app/update/apply':
                self._send(200, _app_update_apply(d))
                return
            if path == '/api/app/quit':
                self._send(200, _app_quit())
                return
            if path == '/api/session/continuation':
                self._send(200, _session_continuation(d.get('sessionId') or ''))
                return
            if path == '/api/session/continuation/apply':
                self._send(200, _continuation_apply(d))
                return
            if path == '/api/session/compact':
                self._send(200, _session_compact(d.get('sessionId') or '', pid=d.get('pid')))
                return
            if path == '/api/settings/cross_session':
                self._send(200, _set_cross_session(d.get('value') or ''))
                return
            if path == '/api/tasks/run':
                self._send(200, _run_task(d.get('id') or ''))
                return
            if path == '/api/tasks/custom/create':
                self._send(200, _custom_task_create(d))
                return
            if path == '/api/tasks/custom/run':
                self._send(200, _custom_task_run(d.get('id') or ''))
                return
            if path == '/api/tasks/update':
                self._send(200, _native_task_update(d))
                return
            if path == '/api/tasks/delete':
                self._send(200, _native_task_delete(d))
                return
            if path == '/api/tasks/custom/update':
                self._send(200, _custom_task_update(d))
                return
            if path == '/api/tasks/custom/delete':
                self._send(200, _custom_task_delete(d))
                return
            if path == '/api/onboarding/start':
                self._send(200, _onboarding_start(d))
                return
            if path == '/api/memory/optimize/start':
                self._send(200, _memory_optimize_start(d))
                return
            if path == '/api/memory/optimize/status':
                self._send(200, _memory_optimize_status())
                return
            if path == '/api/memory/optimize/apply':
                self._send(200, _memory_optimize_apply(d))
                return
            if path == '/api/memory/optimize/cancel':
                self._send(200, _memory_optimize_cancel())
                return
            if path == '/api/mcp/refresh':
                self._send(200, _mcp_refresh())
                return
            if path == '/api/mcp/add':
                self._send(200, _mcp_add(d))
                return
            if path == '/api/mcp/add_catalog':
                self._send(200, _mcp_add_catalog(d))
                return
            if path == '/api/route/config':
                self._send(200, _route_save(d))
                return
            if path == '/api/route/ping':
                self._send(200, _route_ping(d.get('layer') or ''))
                return
            if path == '/api/route/sync_channel':
                self._send(200, _sync_route_channel())
                return
            if path == '/api/route/layer_models':
                self._send(200, _route_layer_models(d))
                return
            if path == '/api/route/score':
                self._send(200, _route_score_start())
                return
            if path == '/api/route/inject':
                self._send(200, _inject_route())
                return
            if path == '/api/route/undo_inject':
                self._send(200, _undo_inject())
                return
            if path == '/api/providers/save':
                self._send(200, _provider_save(d))
                return
            if path == '/api/providers/use':
                self._send(200, _provider_apply(d.get('id') or ''))
                return
            if path == '/api/providers/test':
                self._send(200, _provider_test(d))
                return
            if path == '/api/providers/models':
                self._send(200, _provider_models(d))
                return
            self._send(404, {'error': 'not found'})
        except BrokenPipeError:
            pass
        except Exception as e:
            try:
                self._send(500, {'error': str(e)})
            except Exception:
                pass


def _open_external_url(d):
    url = str(d.get('url') or '').strip()
    if not re.fullmatch(r'https://github\.com/[A-Za-z0-9._/-]*', url):
        return {'ok': False, 'error': '只允许打开 GitHub 链接'}
    try:
        _open_browser(url)
        return {'ok': True}
    except Exception as e:
        return {'ok': False, 'error': str(e)}


def _open_browser(url):
    try:
        import webbrowser
        webbrowser.open(url)
    except Exception:
        pass


def _say(msg):
    try:
        if sys.stdout is not None:
            print(msg, flush=True)
    except Exception:
        pass


def main():
    try:
        import faulthandler, signal
        faulthandler.register(signal.SIGUSR1)   # 排障：kill -USR1 <pid> 把各线程 Python 栈打到 stderr(server.log)
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=8765)
    ap.add_argument('--open', action='store_true', help='启动后自动在默认浏览器打开界面')
    a = ap.parse_args()
    global SERVER_PORT
    SERVER_PORT = int(a.port)
    want_open = bool(a.open or (getattr(sys, 'frozen', False) and not os.environ.get('CCVIEW_NO_OPEN')))
    base_url = f'http://127.0.0.1:{a.port}'
    try:
        srv = ThreadingHTTPServer(('127.0.0.1', a.port), Handler)
    except OSError as e:
        # 端口已被占用：若已有本软件在运行，则直接打开它的页面；否则报错
        if want_open:
            try:
                import urllib.request
                with urllib.request.urlopen(base_url + '/api/diagnostics', timeout=1.5) as r:
                    if r.status == 200:
                        _open_browser(base_url)
                        return
            except Exception:
                pass
        _say(f'无法监听 127.0.0.1:{a.port}：{e}')
        raise SystemExit(1)
    srv.daemon_threads = True
    _start_switchkit_server()
    _start_custom_scheduler()
    _pending_init()
    _start_desktop_cache()
    _app_recover_pending_txn()
    _say(f'Claude Helm v{_app_version()} → {base_url}')
    if want_open:
        def _delayed_open():
            time.sleep(0.6)
            _open_browser(base_url)
        threading.Thread(target=_delayed_open, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
