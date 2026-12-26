#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""helm_sched_guard.py — Claude Helm 窗口归属守卫（2026-12-26，Windows 同步自 Mac v1.3.13）。

背景：Claude Code 的 durable 定时任务存在 ~/.claude/scheduled_tasks.json（含
createdBySessionId / createdByPid），同一项目多窗口时，到点的任务可能被投到
另一个空闲窗口（2026-12-26 实锤：窗口 B 的夜班接力 one-shot 被投到持
scheduled_tasks.lock 的别窗并被执行）。

本脚本由 Claude Helm 在托管窗口（视图窗口/原生终端）的 --settings hooks 中注入，
在 UserPromptSubmit 入口做归属守卫：
  · 收到的 prompt 与某条已登记定时任务完全相同（归一化空白后），
    且该任务的 createdBySessionId 属于**另一个仍活动的窗口**
    （~/.claude/sessions/<pid>.json 有记录且 pid 存活；或 createdByPid 是活 claude 进程）
    → exit 2 阻断（Claude Code 会拒绝本次提交并把 stderr 显示给用户）；
  · 同窗任务（创建窗=本窗）、创建窗已退出（每日情报/周评等全局任务、或自动接续
    替换后的继任窗）、以及普通用户输入 → exit 0 放行。

Windows 平台适配（重要）：
  · Windows 上 os.kill(pid, 0) 会调用 TerminateProcess 直接杀掉目标进程，绝不能用；
    这里用 Win32 OpenProcess + GetExitCodeProcess(STILL_ACTIVE) 只读判活。
  · 不依赖 /bin/ps 或 Microsoft Store 的 python3 占位程序；进程判断优先纯 ctypes 查镜像路径。
  · 脚本自身任何未预期异常一律 fail-open 返回 0，绝不误拦用户输入（只有明确匹配别窗活动任务才 exit 2）。

stdin: Claude Code hook JSON（session_id / prompt / ...）。
测试可用环境变量覆盖路径：HELM_SCHED_GUARD_TASKS / HELM_SCHED_GUARD_SESSIONS /
HELM_SCHED_GUARD_LOG。
"""
import glob
import json
import os
import re
import subprocess
import sys
import time

_IS_WIN = (os.name == 'nt')


def _ensure_utf8_io():
    for stream_name in ('stdin', 'stdout', 'stderr'):
        st = getattr(sys, stream_name, None)
        if st is not None and hasattr(st, 'reconfigure'):
            try:
                st.reconfigure(encoding='utf-8', errors='replace')
            except Exception:
                pass


def _tasks_path():
    return os.environ.get('HELM_SCHED_GUARD_TASKS') or os.path.expanduser('~/.claude/scheduled_tasks.json')


def _sessions_dir():
    return os.environ.get('HELM_SCHED_GUARD_SESSIONS') or os.path.expanduser('~/.claude/sessions')


def _log_path():
    return os.environ.get('HELM_SCHED_GUARD_LOG') or os.path.expanduser(
        '~/.config/claude-local-view/sched_guard.log')


def _norm(s):
    return re.sub(r'\s+', ' ', str(s or '')).strip()


def _pid_alive(pid):
    try:
        pid = int(pid)
        if pid <= 0:
            return False
        if _IS_WIN:
            # 严禁 os.kill(pid, 0)：Windows CPython 的 os.kill 对非 Ctrl 信号直接 TerminateProcess
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL('kernel32', use_last_error=True)
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            k32.GetExitCodeProcess.restype = wintypes.BOOL
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            k32.CloseHandle.restype = wintypes.BOOL
            h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return ctypes.get_last_error() == 5  # ERROR_ACCESS_DENIED：进程存在但无权打开
            try:
                code = wintypes.DWORD(0)
                if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                    return False
                return int(code.value) == 259  # STILL_ACTIVE
            finally:
                k32.CloseHandle(h)
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def _proc_image_name_win(pid):
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL
    h = k32.OpenProcess(0x1000, False, int(pid))
    if not h:
        return ''
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if not k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return ''
        return buf.value[:size.value] or ''
    finally:
        k32.CloseHandle(h)


def _proc_is_claude(pid):
    try:
        pid = int(pid)
        if pid <= 0:
            return False
        if _IS_WIN:
            img = _proc_image_name_win(pid)
            base = os.path.basename((img or '').replace('\\', '/')).lower()
            if base == 'claude.exe' or (base.startswith('claude') and base.endswith('.exe')
                                        and 'ccview' not in base and 'helm' not in base):
                return True
            if not base:
                return False
            # node/python 包装形式：只读查询命令行（不弹窗，4s 超时）
            sysroot = os.environ.get('SystemRoot', r'C:\Windows')
            ps_exe = os.path.join(sysroot, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
            ps_cmd = (
                "$p = Get-CimInstance Win32_Process -Filter \"ProcessId=%d\" -ErrorAction SilentlyContinue; "
                "if ($p) { [Console]::OutputEncoding=[Text.Encoding]::UTF8; $p.CommandLine }"
            ) % pid
            r = subprocess.run(
                [ps_exe if os.path.isfile(ps_exe) else 'powershell.exe',
                 '-NoProfile', '-NonInteractive', '-Command', ps_cmd],
                input='', capture_output=True, text=True, timeout=4,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            out = (r.stdout or '').lower()
            return 'claude' in out and 'ccview-server' not in out and 'helm_sched_guard' not in out
        out = subprocess.run(['/bin/ps', '-p', str(int(pid)), '-o', 'command='],
                             capture_output=True, text=True, timeout=3).stdout or ''
        return 'claude' in out.lower()
    except Exception:
        return False


def _live_sessions():
    """{sessionId: pid}：sessions 注册表里有记录且 pid 存活的会话。"""
    live = {}
    try:
        for f in glob.glob(os.path.join(_sessions_dir(), '*.json')):
            try:
                with open(f, encoding='utf-8-sig') as fp:
                    d = json.load(fp)
            except Exception:
                continue
            sid = str(d.get('sessionId') or '')
            pid = d.get('pid')
            if sid and pid and _pid_alive(pid):
                live.setdefault(sid, pid)
    except Exception:
        pass
    return live


def _creator_live(task):
    sid = str(task.get('createdBySessionId') or '')
    if not sid:
        return False, None
    live = _live_sessions()
    if sid in live:
        return True, live[sid]
    # 兜底：有些窗口不入 sessions 注册表；createdByPid 存活且是 claude 进程也算活动窗口
    pid = task.get('createdByPid')
    if pid and _pid_alive(pid) and _proc_is_claude(pid):
        return True, pid
    return False, None


def _log(line):
    try:
        p = _log_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'a', encoding='utf-8') as f:
            f.write(time.strftime('%Y-%m-%d %H:%M:%S ') + line + '\n')
    except Exception:
        pass


def _main_inner():
    try:
        d = json.load(sys.stdin)
    except Exception:
        return 0
    prompt = _norm(d.get('prompt'))
    sid = str(d.get('session_id') or '').strip()
    if not prompt or not sid:
        return 0
    try:
        with open(_tasks_path(), encoding='utf-8-sig') as fp:
            data = json.load(fp)
    except Exception:
        return 0
    tasks = data.get('tasks') if isinstance(data, dict) else data
    if not isinstance(tasks, list):
        return 0
    for t in tasks:
        if not isinstance(t, dict):
            continue
        if _norm(t.get('prompt')) != prompt:
            continue
        creator = str(t.get('createdBySessionId') or '')
        if not creator or creator == sid:
            continue
        live, lpid = _creator_live(t)
        if not live:
            continue
        tid = str(t.get('id') or '')
        msg = ('⛔ 窗口归属守卫（Claude Helm）：该定时任务属于另一活动窗口'
               f'（任务 {tid}，创建窗 {creator}，pid {lpid}）；本窗 {sid} 不执行。'
               '请回到创建它的窗口运行，或由用户在该窗手动处理。')
        print(msg, file=sys.stderr)
        _log(f'BLOCK tid={tid} owner={creator} owner_pid={lpid} this={sid}')
        return 2
    return 0


def main():
    try:
        return _main_inner()
    except Exception:
        # fail-open：守卫脚本自身异常绝不阻断用户正常输入
        return 0


if __name__ == '__main__':
    _ensure_utf8_io()
    sys.exit(main())
