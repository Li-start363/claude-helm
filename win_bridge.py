# -*- coding: utf-8 -*-
"""Claude Helm Windows 原生能力桥接层（仅在 Windows 使用）：
- 进程启动时间（FILETIME 字符串，与 Claude Code sessions/*.json 的 procStart 完全一致）
- 进程镜像与身份检测（判断是否为 claude CLI，不输出完整命令行，避免泄露凭据）
- 进程树终止、命名管道跨会话消息投递、ConPTY 伪终端封装
仅使用 ctypes / 标准库 + 可选依赖 pywinpty（打包时随 --collect-all winpty 一起内置）。
"""
import codecs
import ctypes
import ctypes.wintypes as wt
import json
import os
import subprocess
import time

IS_WIN = os.name == 'nt'

if IS_WIN:
    _K32 = ctypes.WinDLL('kernel32', use_last_error=True)
else:
    _K32 = None

_FILETIME_K = getattr(_K32, 'GetProcessTimes', None) if IS_WIN else None
if IS_WIN:
    _K32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    _K32.OpenProcess.restype = wt.HANDLE
    _K32.CloseHandle.argtypes = [wt.HANDLE]
    _K32.CloseHandle.restype = wt.BOOL
    _K32.GetProcessTimes.argtypes = [wt.HANDLE, ctypes.POINTER(wt.FILETIME), ctypes.POINTER(wt.FILETIME),
                                    ctypes.POINTER(wt.FILETIME), ctypes.POINTER(wt.FILETIME)]
    _K32.GetProcessTimes.restype = wt.BOOL
    _K32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    _K32.GetExitCodeProcess.restype = wt.BOOL
    _K32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    _K32.QueryFullProcessImageNameW.restype = wt.BOOL
    _K32.GetShortPathNameW.argtypes = [wt.LPCWSTR, wt.LPWSTR, wt.DWORD]
    _K32.GetShortPathNameW.restype = wt.DWORD


def _no_window_kwargs():
    return {'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0)} if IS_WIN else {}


def short_path(p):
    """返回不带空格的 8.3 短路径（pywinpty 拉 .cmd 时路径含空格会被 cmd 截断）。"""
    if not IS_WIN or not p:
        return p
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = _K32.GetShortPathNameW(str(p), buf, 1024)
        return buf.value if n else str(p)
    except Exception:
        return str(p)


def process_start_ft(pid):
    """进程内核启动 FILETIME 十进制字符串（实测与 sessions/<pid>.json 的 procStart 精确一致）。"""
    if not IS_WIN:
        return ''
    try:
        h = _K32.OpenProcess(0x1000, False, int(pid))
        if not h:
            return ''
        try:
            ct, et, kt, ut = wt.FILETIME(), wt.FILETIME(), wt.FILETIME(), wt.FILETIME()
            if not _K32.GetProcessTimes(h, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
                return ''
            return str((ct.dwHighDateTime << 32) | ct.dwLowDateTime)
        finally:
            _K32.CloseHandle(h)
    except Exception:
        return ''


def process_image_path(pid):
    if not IS_WIN:
        return ''
    try:
        h = _K32.OpenProcess(0x1000, False, int(pid))
        if not h:
            return ''
        try:
            buf = ctypes.create_unicode_buffer(1024)
            sz = wt.DWORD(1024)
            if _K32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz)):
                return buf.value
            return ''
        finally:
            _K32.CloseHandle(h)
    except Exception:
        return ''


def _pid_alive_win(pid):
    if not IS_WIN:
        return False
    try:
        pid = int(pid)
    except Exception:
        return False
    if pid <= 0:
        return False
    h = _K32.OpenProcess(0x1000, False, pid)
    if not h:
        return ctypes.get_last_error() == 5  # ACCESS_DENIED 表示存在但无权打开
    try:
        ec = wt.DWORD(0)
        if not _K32.GetExitCodeProcess(h, ctypes.byref(ec)):
            return False
        return ec.value == 259  # STILL_ACTIVE
    finally:
        _K32.CloseHandle(h)


import re
import threading

_IS_CLAUDE_CACHE = {}  # pid -> (expire_ts, bool)
_IS_CLAUDE_LOCK = threading.Lock()
_CLAUDE_BYTES_RE = re.compile(
    rb'(@anthropic-ai[/\\]claude-code|claude-code[/\\]cli\.js|[/\\"\s]claude(?:\.cmd|\.bat|\.exe|\.ps1|\.py)?(?:\s|"|\'|$))',
    re.IGNORECASE,
)


def is_claude_process(pid):
    """判断 PID 是否是 Claude Code CLI 进程（只看可执行名/命令行特征，绝不把命令行文本返回给调用方日志）。"""
    if not IS_WIN:
        return False
    try:
        pid = int(pid)
    except Exception:
        return False
    now = time.monotonic()
    with _IS_CLAUDE_LOCK:
        hit = _IS_CLAUDE_CACHE.get(pid)
        if hit and hit[0] > now:
            return hit[1]
    ans = _is_claude_process_uncached(pid)
    with _IS_CLAUDE_LOCK:
        if len(_IS_CLAUDE_CACHE) > 256:
            _IS_CLAUDE_CACHE.clear()
        _IS_CLAUDE_CACHE[pid] = (now + (5.0 if ans else 2.0), ans)
    return ans


def _is_claude_process_uncached(pid):
    img = process_image_path(pid)
    base = os.path.basename((img or '').replace('\\', '/')).lower()
    if not base:
        return False
    # 直接原生 claude.exe（实测 Windows Claude Code 2.1.x 主进程就是 claude.exe）
    if base == 'claude.exe' or (base.startswith('claude') and base.endswith('.exe') and 'ccview' not in base):
        return True
    if base in ('ccview-server.exe', 'claude helm.exe') or 'claude helm' in (img or '').lower():
        return False
    # 包装脚本（node.exe / cmd.exe / python.exe）通过命令行判定是否运行 claude 脚本
    cmd = _command_line_bytes(pid)
    if not cmd or b'ccview-server' in cmd or b'claude helm' in cmd:
        return False
    return bool(_CLAUDE_BYTES_RE.search(cmd))


class _UNICODE_STRING(ctypes.Structure):
    _fields_ = [('Length', wt.USHORT), ('MaximumLength', wt.USHORT), ('Buffer', ctypes.c_void_p)]


def command_line_bytes(pid):
    """公开只读辅助：优先 NtQueryInformationProcess 直接取命令行（不打印/不记日志）。"""
    return _command_line_bytes(int(pid))


def _command_line_bytes(pid):
    """纯 Win32 读取目标进程命令行（UTF-8 bytes），无需启动 PowerShell；失败再回退 PowerShell。"""
    try:
        pid = int(pid)
        h = _K32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if h:
            try:
                ntdll = ctypes.WinDLL('ntdll')
                ntdll.NtQueryInformationProcess.argtypes = [
                    wt.HANDLE, wt.ULONG, wt.LPVOID, wt.ULONG, ctypes.POINTER(wt.ULONG)]
                ntdll.NtQueryInformationProcess.restype = ctypes.c_long
                need = wt.ULONG(0)
                ntdll.NtQueryInformationProcess(h, 60, None, 0, ctypes.byref(need))  # 60 = ProcessCommandLineInformation
                size = int(need.value) if need.value and need.value < 65536 else 1024
                buf = (ctypes.c_ubyte * max(size, 256))()
                ret = wt.ULONG(0)
                st = ntdll.NtQueryInformationProcess(h, 60, buf, ctypes.sizeof(buf), ctypes.byref(ret))
                if st == 0:
                    us = _UNICODE_STRING.from_buffer_copy(bytes(buf[:ctypes.sizeof(_UNICODE_STRING)]))
                    if us.Buffer and us.Length and us.Length < 32768:
                        raw = ctypes.string_at(us.Buffer, us.Length)
                        return raw.decode('utf-16-le', 'ignore').encode('utf-8', 'ignore').lower()
            finally:
                _K32.CloseHandle(h)
    except Exception:
        pass
    try:
        ps = (
            "$p = Get-CimInstance Win32_Process -Filter \"ProcessId=%d\" -ErrorAction SilentlyContinue; "
            "if ($p) { [Console]::OutputEncoding=[Text.Encoding]::UTF8; $p.CommandLine }"
        ) % pid
        sysroot = os.environ.get('SystemRoot', r'C:\Windows')
        ps_exe = os.path.join(sysroot, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
        r = subprocess.run([ps_exe if os.path.isfile(ps_exe) else 'powershell.exe',
                            '-NoProfile', '-NonInteractive', '-Command', ps],
                           input=b'', capture_output=True, timeout=8, **_no_window_kwargs())
        return (r.stdout or b'').lower()
    except Exception:
        return b''


def terminate_tree(pid):
    """终止指定 PID 及其子进程树（Windows taskkill /T /F），返回是否成功下发终止。"""
    if not IS_WIN:
        return False
    try:
        r = subprocess.run(['taskkill', '/PID', str(int(pid)), '/T', '/F'],
                           capture_output=True, timeout=10, **_no_window_kwargs())
        if r.returncode == 0:
            return True
    except Exception:
        pass
    # 兜底：TerminateProcess（不含子树，但保底能停主进程）
    try:
        h = _K32.OpenProcess(0x0001, False, int(pid))  # PROCESS_TERMINATE
        if not h:
            return False
        try:
            ok = _K32.TerminateProcess(h, 1)
            return bool(ok)
        finally:
            _K32.CloseHandle(h)
    except Exception:
        return False


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [('dwSize', wt.DWORD), ('cntUsage', wt.DWORD), ('th32ProcessID', wt.DWORD),
                ('th32DefaultHeapID', ctypes.c_void_p), ('th32ModuleID', wt.DWORD),
                ('cntThreads', wt.DWORD), ('th32ParentProcessID', wt.DWORD),
                ('pcPriClassBase', wt.LONG), ('dwFlags', wt.DWORD), ('szExeFile', ctypes.c_wchar * 260)]


_TREE_CACHE = {'ts': 0.0, 'map': {}}


def _ppid_map():
    """Toolhelp32 快照返回 {pid: ppid}（0.8s 缓存），纯 ctypes 不拉子进程。"""
    if not IS_WIN:
        return {}
    now = time.monotonic()
    if now - _TREE_CACHE['ts'] < 0.8:
        return _TREE_CACHE['map']
    out = {}
    h = None
    try:
        _K32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
        _K32.CreateToolhelp32Snapshot.restype = wt.HANDLE
        _K32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
        _K32.Process32FirstW.restype = wt.BOOL
        _K32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
        _K32.Process32NextW.restype = wt.BOOL
        h = _K32.CreateToolhelp32Snapshot(0x00000002, 0)
        bad_h = ctypes.c_void_p(-1).value
        if h and h != bad_h:
            pe = _PROCESSENTRY32W()
            pe.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
            ok = _K32.Process32FirstW(h, ctypes.byref(pe))
            while ok:
                out[int(pe.th32ProcessID)] = int(pe.th32ParentProcessID)
                ok = _K32.Process32NextW(h, ctypes.byref(pe))
    except Exception:
        pass
    finally:
        if h and h != ctypes.c_void_p(-1).value:
            try:
                _K32.CloseHandle(h)
            except Exception:
                pass
    _TREE_CACHE['map'] = out
    _TREE_CACHE['ts'] = now
    return out


def pid_in_tree(root_pid, target_pid):
    """判断 target_pid 是否为 root_pid 本身或其在进程树中的子孙（应对 .cmd 包装进程派生 node/python 子进程）。"""
    try:
        rp, tp = int(root_pid), int(target_pid)
    except Exception:
        return False
    if rp <= 0 or tp <= 0:
        return False
    if rp == tp:
        return True
    m = _ppid_map()
    cur = tp
    for _ in range(8):
        parent = m.get(cur)
        if not parent:
            return False
        if parent == rp:
            return True
        cur = parent
    return False


def try_console_esc(pid):
    """向外部控制台进程发送 Esc 键（用于中断 Claude TUI 当前生成，不杀进程）。
    返回 (ok, error)。对 Windows Terminal ConPTY 伪控制台 AttachConsole 可能被系统拒绝，
    此时安全返回 False 由上层给出明确提示，绝不强杀目标进程。
    """
    if not IS_WIN:
        return False, '非 Windows 平台'
    k = _K32
    attached = False
    h_in = None
    try:
        k.FreeConsole()
        if not k.AttachConsole(wt.DWORD(int(pid))):
            return False, '目标窗口位于 Windows Terminal 伪控制台或无法附加（ConPTY 限制），请在对应终端内按 Esc 中断'
        attached = True
        k.CreateFileW.restype = ctypes.c_void_p
        k.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
        h = k.CreateFileW('CONIN$', 0x80000000 | 0x40000000, 3, None, 3, 0, None)
        if not h or h == 0xFFFFFFFFFFFFFFFF:
            return False, '无法打开目标控制台输入缓冲'
        h_in = h

        class KEY_EVENT_RECORD(ctypes.Structure):
            _fields_ = [('bKeyDown', wt.BOOL), ('wRepeatCount', wt.WORD), ('wVirtualKeyCode', wt.WORD),
                        ('wVirtualScanCode', wt.WORD), ('UnicodeChar', wt.WCHAR), ('dwControlKeyState', wt.DWORD)]

        class _U(ctypes.Union):
            _fields_ = [('KeyEvent', KEY_EVENT_RECORD), ('pad', ctypes.c_byte * 16)]

        class INPUT_RECORD(ctypes.Structure):
            _anonymous_ = ('u',)
            _fields_ = [('EventType', wt.WORD), ('u', _U)]

        def _mk(down):
            r = INPUT_RECORD()
            r.EventType = 0
            r.KeyEvent.bKeyDown = 1 if down else 0
            r.KeyEvent.wRepeatCount = 1
            r.KeyEvent.wVirtualKeyCode = 0x1B
            r.KeyEvent.wVirtualScanCode = 1
            r.KeyEvent.UnicodeChar = '\x1b'
            r.KeyEvent.dwControlKeyState = 0
            return r

        recs = (INPUT_RECORD * 2)(_mk(True), _mk(False))
        w = wt.DWORD(0)
        k.WriteConsoleInputW.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD)]
        k.WriteConsoleInputW.restype = wt.BOOL
        ok = k.WriteConsoleInputW(ctypes.c_void_p(h_in), recs, 2, ctypes.byref(w))
        if not ok or w.value == 0:
            return False, '发送 Esc 键到目标控制台失败'
        return True, ''
    except Exception as e:
        return False, f'控制台中断注入异常：{e}'
    finally:
        if h_in:
            try:
                k.CloseHandle(ctypes.c_void_p(h_in))
            except Exception:
                pass
        if attached:
            try:
                k.FreeConsole()
            except Exception:
                pass


def named_pipe_send(pipe_path, data, timeout_ms=2500):
    """向 Claude Code 在 Windows 创建的命名管道（\\\\.\\pipe\\...）写入跨会话消息字节。"""
    if not IS_WIN:
        return False, '非 Windows 平台'
    p = str(pipe_path or '')
    if not p.startswith('\\\\.\\pipe\\') and not p.startswith('\\\\?\\pipe\\'):
        return False, f'非命名管道路径：{p[:60]}'
    k = _K32
    k.WaitNamedPipeW.argtypes = [wt.LPCWSTR, wt.DWORD]
    k.WaitNamedPipeW.restype = wt.BOOL
    k.CreateFileW.restype = ctypes.c_void_p
    k.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
    k.WriteFile.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
    k.WriteFile.restype = wt.BOOL

    deadline = time.monotonic() + max(0.2, float(timeout_ms) / 1000.0)
    h = None
    last_err = 0
    while time.monotonic() < deadline:
        h = k.CreateFileW(p, 0x80000000 | 0x40000000, 0, None, 3, 0, None)
        if h and h != 0xFFFFFFFFFFFFFFFF:
            break
        h = None
        last_err = ctypes.get_last_error()
        # ERROR_PIPE_BUSY=231, ERROR_FILE_NOT_FOUND=2, ERROR_PATH_NOT_FOUND=3（管道刚启动尚未就绪）
        time.sleep(0.05)
    if h is None:
        return False, f'连接命名管道失败（WinError {last_err}）'
    try:
        total = 0
        view = memoryview(data)
        while total < len(view):
            chunk = view[total:total + 65536]
            buf = (ctypes.c_char * len(chunk)).from_buffer_copy(chunk)
            written = wt.DWORD(0)
            ok = k.WriteFile(ctypes.c_void_p(h), buf, len(chunk), ctypes.byref(written), None)
            if not ok or not written.value:
                return False, f'写入命名管道失败（WinError {ctypes.get_last_error()}）'
            total += written.value
        time.sleep(0.08)
        return True, ''
    except Exception as e:
        return False, f'命名管道写入异常：{e}'
    finally:
        try:
            k.CloseHandle(ctypes.c_void_p(h))
        except Exception:
            pass


# ---- ConPTY（pywinpty）封装 ----
_WINPTY_CACHE = {'checked': False, 'ok': False, 'PtyProcess': None, 'Backend': None}


def conpty_available():
    if not IS_WIN:
        return False
    if _WINPTY_CACHE['checked']:
        return bool(_WINPTY_CACHE['ok'])
    _WINPTY_CACHE['checked'] = True
    try:
        from winpty import PtyProcess
        from winpty.enums import Backend
        _WINPTY_CACHE.update({'ok': True, 'PtyProcess': PtyProcess, 'Backend': Backend})
        return True
    except Exception:
        return False


class ConPtyProc:
    """把 pywinpty.PtyProcess 包装成 subprocess.Popen 兼容接口（供 MANAGED / _reap_proc / TermSession 使用）。"""

    is_conpty = True

    def __init__(self, ptyproc):
        self._pty = ptyproc
        self.pid = int(ptyproc.pid)
        self.stdin = None
        self.stdout = None
        self.stderr = None
        self._exit_code = None
        self._dec = codecs.getincrementaldecoder('utf-8')('replace')
        self._wlock = None

    @property
    def exitstatus(self):
        return self.poll()

    def poll(self):
        if self._exit_code is not None:
            return self._exit_code
        try:
            if self._pty.isalive():
                return None
            code = getattr(self._pty, 'exitstatus', None)
            if code is None:
                try:
                    code = self._pty.pty.get_exitstatus()
                except Exception:
                    code = 0
            self._exit_code = int(code) if isinstance(code, int) else 0
            return self._exit_code
        except Exception:
            return self._exit_code if self._exit_code is not None else 0

    def wait(self, timeout=None):
        deadline = None if timeout is None else (time.monotonic() + float(timeout))
        while True:
            rc = self.poll()
            if rc is not None:
                return rc
            if deadline is not None and time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(['ConPTY', str(self.pid)], timeout)
            time.sleep(0.05)

    def terminate(self):
        terminate_tree(self.pid)
        try:
            self._pty.terminate()
        except Exception:
            pass

    def kill(self):
        terminate_tree(self.pid)
        try:
            self._pty.kill()
        except Exception:
            pass

    def write_pty(self, data):
        if self.closed_flag() or not data:
            return False
        try:
            text = self._dec.decode(bytes(data))
            if text:
                self._pty.write(text)
            return True
        except Exception:
            return False

    def read_pty(self, size=65536):
        return self._pty.fileobj.recv(size)

    def resize_pty(self, cols, rows):
        self._pty.setwinsize(int(rows), int(cols))
        return True

    def closed_flag(self):
        try:
            return self.poll() is not None
        except Exception:
            return True

    def close_pty(self):
        try:
            self._pty.fileobj.close()
        except Exception:
            pass
        try:
            self._pty.close()
        except Exception:
            pass


def spawn_conpty(argv, cwd=None, env=None, rows=40, cols=120):
    """启动 ConPTY 子进程。对 .cmd/.bat 使用 8.3 短路径规避 pywinpty 批处理空格与 JSON 引号缺陷（已实测）。"""
    if not conpty_available():
        raise RuntimeError('pywinpty / ConPTY 组件不可用')
    clean_env = {}
    src_env = env if isinstance(env, dict) else os.environ
    for k, v in src_env.items():
        if k is None or v is None:
            continue
        ku = str(k).upper()
        if ku.startswith('_PYI_') or ku.startswith('_MEIPASS') or ku in ('PYTHONHOME', 'PYTHONPATH'):
            continue
        clean_env[str(k)] = str(v)
    av = [str(x) for x in argv]
    if av and av[0].lower().endswith(('.cmd', '.bat')):
        av[0] = short_path(os.path.abspath(av[0]))
    ptyproc = _WINPTY_CACHE['PtyProcess'].spawn(
        av, cwd=cwd or os.getcwd(), env=clean_env,
        dimensions=(int(rows), int(cols)), backend=_WINPTY_CACHE['Backend'].ConPTY,
    )
    return ConPtyProc(ptyproc)
