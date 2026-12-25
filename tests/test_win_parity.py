#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Windows 与 Mac 功能对齐专项回归：
- Windows 独立更新通道（windows-v* 筛选、SHA256SUMS 交叉核对、安全解压、版本状态字段、确认令牌/暂存校验）
- Windows 跨进程 msvcrt 更新文件锁
- Windows PowerShell 更新器真机演练（临时目录 + 假 exe + 本地健康检查服务：成功替换 + 健康检查失败自动回滚）
- Windows 原生能力桥接（进程启动时间 FILETIME、claude.exe 身份、真实命名管道读写、真实 ConPTY 子进程）

运行：python -m unittest tests.test_win_parity -v
"""
import hashlib
import http.server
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
import zipfile
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import server  # noqa: E402


def _rel_obj(ver='1.3.9', tag=None, assets=None):
    tag = tag or f'windows-v{ver}'
    if assets is None:
        assets = [
            {'name': f'Claude-Helm-{ver}-win-x64.zip',
             'browser_download_url': f'https://github.com/Li-start363/claude-helm/releases/download/{tag}/Claude-Helm-{ver}-win-x64.zip',
             'size': 12345, 'digest': ''},
            {'name': 'SHA256SUMS-windows.txt',
             'browser_download_url': f'https://github.com/Li-start363/claude-helm/releases/download/{tag}/SHA256SUMS-windows.txt',
             'size': 90, 'digest': ''},
        ]
    return {'tag_name': tag, 'name': tag, 'body': 'win notes', 'html_url': f'https://github.com/Li-start363/claude-helm/releases/tag/{tag}',
            'published_at': '2026-12-25T00:00:00Z', 'prerelease': True, 'draft': False, 'assets': assets}


class WinReleaseLogicTests(unittest.TestCase):
    """纯逻辑测试（Windows 与 Linux 均可运行，不访问真实网络）。"""

    def test_parse_releases_picks_highest_windows_numeric(self):
        raw = [
            _rel_obj('9.9.9', tag='v9.9.9'),                       # mac tag 必须忽略
            dict(_rel_obj('99.0.0', tag='windows-v99.0.0'), draft=True),  # draft 必须忽略
            _rel_obj('1.3.2'),
            _rel_obj('1.3.10'),                                  # 数值比较 1.3.10 > 1.3.9
            _rel_obj('1.3.9'),
        ]
        rel = server._win_parse_releases(raw)
        self.assertIsNotNone(rel)
        self.assertEqual(rel['version'], '1.3.10')
        self.assertEqual(rel['tag'], 'windows-v1.3.10')
        self.assertEqual(len(rel['assets']), 2)

    def test_parse_releases_ignores_mac_and_untrusted_asset_hosts(self):
        assets = [
            {'name': 'Claude-Helm-1.3.9-win-x64.zip',
             'browser_download_url': 'https://evil.example.com/payload.zip', 'size': 10},
            {'name': 'Claude-Helm-1.3.9-win-x64.zip',
             'browser_download_url': 'https://github.com/Li-start363/claude-helm/releases/download/windows-v1.3.9/Claude-Helm-1.3.9-win-x64.zip',
             'size': 10},
        ]
        rel = server._win_parse_releases([_rel_obj('1.3.9', assets=assets), _rel_obj('1.3.8', tag='v1.3.8')])
        self.assertIsNotNone(rel)
        self.assertEqual(len(rel['assets']), 1)
        self.assertTrue(rel['assets'][0]['url'].startswith('https://github.com/'))
        self.assertIsNone(server._win_parse_releases([_rel_obj('1.3.8', tag='v1.3.8')]))

    @unittest.skipUnless(os.name == 'nt', 'Windows registry proxy test')
    def test_system_proxies_not_short_circuited_by_other_proxy_env(self):
        import winreg
        class FakeKey:
            def __enter__(self): return self
            def __exit__(self, *a): pass
        fake_vals = {'ProxyEnable': (1, 4), 'ProxyServer': ('127.0.0.1:7897', 1)}
        fake_reg = mock.Mock()
        fake_reg.HKEY_CURRENT_USER = winreg.HKEY_CURRENT_USER
        fake_reg.OpenKey.return_value = FakeKey()
        fake_reg.QueryValueEx.side_effect = lambda k, name: fake_vals[name]
        clean_env = {'SOME_TOOL_PROXY': 'https://other.example.com'}
        with mock.patch.dict(os.environ, clean_env, clear=True), \
             mock.patch.object(server, 'IS_WIN', True), \
             mock.patch.dict(sys.modules, {'winreg': fake_reg}):
            p = server._app_system_proxies()
        self.assertEqual(p.get('https'), 'http://127.0.0.1:7897')
        self.assertEqual(p.get('http'), 'http://127.0.0.1:7897')

    def test_asset_sha_falls_back_to_digest_when_sums_fails(self):
        rel = server._win_parse_releases([_rel_obj('1.3.9')])
        rel['assets'][0]['digest'] = 'sha256:' + ('d' * 64)
        with mock.patch.object(server, '_app_http_get', side_effect=TimeoutError('timed out')):
            _a, sha, _s, err = server._win_asset_and_sha(rel)
        self.assertEqual(sha, 'd' * 64)
        self.assertEqual(err, '')

    def test_asset_and_sha_sums_and_cross_check(self):
        rel = server._win_parse_releases([_rel_obj('1.3.9')])
        sha = 'a' * 64
        sums = f'{sha} *Claude-Helm-1.3.9-win-x64.zip\n'
        with mock.patch.object(server, '_app_http_get', return_value=sums.encode('utf-8')):
            asset, got_sha, _t, err = server._win_asset_and_sha(rel)
        self.assertIsNotNone(asset)
        self.assertEqual(got_sha, sha)
        self.assertEqual(err, '')

        # digest 与 SUMS 冲突必须拒绝
        rel2 = server._win_parse_releases([_rel_obj('1.3.9')])
        rel2['assets'][0]['digest'] = 'sha256:' + ('b' * 64)
        with mock.patch.object(server, '_app_http_get', return_value=sums.encode('utf-8')):
            _a, got2, _t2, err2 = server._win_asset_and_sha(rel2)
        self.assertEqual(got2, '')
        self.assertIn('不一致', err2)

        # SUMS 缺失该项时不允许安装
        with mock.patch.object(server, '_app_http_get', return_value=b'cc *other.zip\n'):
            _a, got3, _t3, err3 = server._win_asset_and_sha(rel)
        self.assertEqual(got3, '')
        self.assertTrue(err3)

    def test_safe_extract_zip_normal_and_traversal(self):
        tmp = Path(tempfile.mkdtemp(prefix='helm_zip_test_'))
        try:
            good_zip = tmp / 'good.zip'
            with zipfile.ZipFile(str(good_zip), 'w') as zf:
                zf.writestr('ClaudeHelm/Claude Helm.exe', b'exe')
                zf.writestr('ClaudeHelm/ccview-server.exe', b'srv')
                zf.writestr('ClaudeHelm/VERSION', '1.3.9\n')
            root = server._win_safe_extract_zip(good_zip, tmp / 'out_good')
            self.assertTrue((root / 'Claude Helm.exe').is_file())
            self.assertEqual(root.name, 'ClaudeHelm')

            evil_zip = tmp / 'evil.zip'
            with zipfile.ZipFile(str(evil_zip), 'w') as zf:
                zf.writestr('../escaped.txt', b'evil')
                zf.writestr('Claude Helm.exe', b'exe')
                zf.writestr('ccview-server.exe', b'srv')
                zf.writestr('VERSION', '1.3.9')
            with self.assertRaises(ValueError):
                server._win_safe_extract_zip(evil_zip, tmp / 'out_evil')
            self.assertFalse((tmp / 'escaped.txt').exists())

            bad_zip = tmp / 'incomplete.zip'
            with zipfile.ZipFile(str(bad_zip), 'w') as zf:
                zf.writestr('Claude Helm.exe', b'exe')
            with self.assertRaises(ValueError):
                server._win_safe_extract_zip(bad_zip, tmp / 'out_bad')
        finally:
            shutil.rmtree(str(tmp), ignore_errors=True)


class WinUpdateStateTests(unittest.TestCase):
    """在任意平台上以 IS_WIN=True 隔离测试 Windows 更新状态机（不发真实网络/进程）。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='helm_wupd_state_'))
        self.upd_dir = self.tmp / 'updates'
        self.upd_dir.mkdir(parents=True)
        self.install = self.tmp / 'install'
        self.install.mkdir()
        (self.install / 'Claude Helm.exe').write_bytes(b'old-exe')
        (self.install / 'ccview-server.exe').write_bytes(b'old-srv')
        (self.install / 'VERSION').write_text('1.3.8', encoding='utf-8')
        self._saved_upd = dict(server.APP_UPDATE)
        self._saved_dir = server.APP_UPDATES_DIR
        server.APP_UPDATES_DIR = self.upd_dir
        self.staged = self.upd_dir / 'staged' / 'win-1.3.9'
        self.staged.mkdir(parents=True)
        (self.staged / 'Claude Helm.exe').write_bytes(b'new-exe')
        (self.staged / 'ccview-server.exe').write_bytes(b'new-srv')
        (self.staged / 'VERSION').write_text('1.3.9', encoding='utf-8')

    def tearDown(self):
        with server.APP_UPDATE_LOCK:
            server.APP_UPDATE.clear()
            server.APP_UPDATE.update(self._saved_upd)
        server.APP_UPDATES_DIR = self._saved_dir
        server._app_release_lock()
        shutil.rmtree(str(self.tmp), ignore_errors=True)

    def _fake_win_env(self, can_frozen=True):
        fake_exe = str(self.install / 'ccview-server.exe')
        return mock.patch.object(server, 'IS_WIN', True), mock.patch.object(sys, 'frozen', can_frozen, create=True), \
            mock.patch.object(sys, 'executable', fake_exe)

    def test_version_state_app_mode_and_clean_disabled_reason(self):
        rel = server._win_parse_releases([_rel_obj('1.3.9')])
        asset = rel['assets'][0]
        m_iswin, m_frozen, m_exe = self._fake_win_env(True)
        with m_iswin, m_frozen, m_exe, \
             mock.patch.object(server, '_app_version', return_value='1.3.8'), \
             mock.patch.object(server, '_win_latest_release', return_value=(rel, '')), \
             mock.patch.object(server, '_win_asset_and_sha', return_value=(asset, 'c' * 64, 'sums', '')), \
             mock.patch.object(server, '_win_app_install_dir', return_value=self.install), \
             mock.patch.object(server, '_app_active_work_summary', return_value={'managed_windows': 0, 'pending_messages': 0, 'unknown': False}):
            st = server._app_version_state(force=True)
            self.assertTrue(st['ok'])
            self.assertEqual(st['latest_version'], '1.3.9')
            self.assertEqual(st['tag'], 'windows-v1.3.9')
            self.assertTrue(st['has_update'])
            self.assertEqual(st['mode'], 'app')
            self.assertTrue(st['can_install'])
            self.assertEqual(st['disabled_reason'], '')
            self.assertIn('update', st)

            # 源码模式：明确提示 zip，但绝不出现重复渲染红叉的旧文案
            with mock.patch.object(sys, 'frozen', False, create=True):
                st2 = server._app_version_state(force=False)
            self.assertFalse(st2['can_install'])
            self.assertIn('下载 zip', st2['disabled_reason'])
            self.assertNotIn('不支持应用内自动更新', st2['disabled_reason'])

    def test_apply_rejects_bad_token_version_expired_and_path(self):
        with mock.patch.object(server, 'IS_WIN', True), \
             mock.patch.object(server, '_win_app_install_dir', return_value=self.install), \
             mock.patch.object(server, '_app_version', return_value='1.3.8'), \
             mock.patch.object(server, '_app_snapshot_configs', return_value=str(self.upd_dir / 'backup' / 'cfg')), \
             mock.patch.object(server, '_app_active_work_summary', return_value={'managed_windows': 0, 'pending_messages': 0, 'unknown': False}):
            base = dict(phase='ready', version='1.3.9', staged_ts=time.time(), confirm_token='tokA',
                        confirm_expires=time.time() + 60, staged_app=str(self.staged), error='', message='ready')
            with server.APP_UPDATE_LOCK:
                server.APP_UPDATE.update(base)

            r1 = server._win_update_apply({'token': 'wrong', 'version': '1.3.9'})
            self.assertFalse(r1.get('ok'))
            r2 = server._win_update_apply({'token': 'tokA', 'version': '1.3.8'})
            self.assertFalse(r2.get('ok'))

            # 活跃工作未确认时拒绝
            with mock.patch.object(server, '_app_active_work_summary', return_value={'managed_windows': 2, 'pending_messages': 0, 'unknown': False}):
                r3 = server._win_update_apply({'token': 'tokA', 'version': '1.3.9'})
            self.assertFalse(r3.get('ok'))
            self.assertIn('运行中的托管窗口', r3.get('error') or '')

            # staged 过期拒绝并置 error
            with server.APP_UPDATE_LOCK:
                server.APP_UPDATE['staged_ts'] = time.time() - server.APP_STAGED_TTL - 10
            r4 = server._win_update_apply({'token': 'tokA', 'version': '1.3.9'})
            self.assertFalse(r4.get('ok'))
            self.assertIn('有效期', r4.get('error') or '')

            # staged 目录逃逸 staged 根目录拒绝
            with server.APP_UPDATE_LOCK:
                server.APP_UPDATE.update(dict(base, confirm_expires=time.time() + 60, staged_app=str(self.install)))
            r5 = server._win_update_apply({'token': 'tokA', 'version': '1.3.9'})
            self.assertFalse(r5.get('ok'))

    def test_worker_sha_mismatch_sets_error(self):
        with server.APP_UPDATE_LOCK:
            server.APP_UPDATE.update(phase='staging', version='1.3.9')
        asset = {'name': 'Claude-Helm-1.3.9-win-x64.zip', 'url': 'https://github.com/x.zip'}

        def fake_dl(a, dest, ver):
            Path(dest).write_bytes(b'not-a-valid-zip')
            return Path(dest)

        with mock.patch.object(server, '_app_download', side_effect=fake_dl), \
             mock.patch.object(server, '_app_sha256_file', return_value='0' * 64):
            server._win_update_worker('1.3.9', asset, 'a' * 64)
        self.assertEqual(server.APP_UPDATE.get('phase'), 'error')
        self.assertIn('SHA-256', server.APP_UPDATE.get('error') or '')
        self.assertFalse((self.upd_dir / 'download-1.3.9-win.zip.part').exists())

    def test_conpty_auto_remind_deliver_writes_via_conpty(self):
        written = []
        class P:
            is_conpty = True
            def write_pty(self, data):
                written.append(bytes(data))
                return True
        class TS:
            closed = False
            master_fd = None
            write_lock = threading.Lock()
            proc = P()
        ts = TS()
        minfo = {'pid': 4321, 'term': True, 'term_obj': ts}
        with mock.patch.object(server, '_managed_lookup', lambda sid: minfo), \
             mock.patch.object(server, '_auto_remind_prewrite_ok', lambda job: True), \
             mock.patch.object(server.time, 'sleep', lambda _s: None):
            r = server._auto_remind_deliver({'sid': 's1', 'pid': 4321, 'term': True, 'text': '继续任务'})
        self.assertTrue(r.get('ok'), r)
        self.assertEqual(r.get('via'), 'conpty')
        self.assertEqual(written, ['继续任务'.encode('utf-8'), b'\r'])

    def test_managed_send_term_splits_text_and_enter(self):
        class TS:
            closed = False
            input_dirty = True
            input_pending = '继续'
            last_input_at = 0.0
            writes = []
            def write(self, data):
                self.writes.append(bytes(data))
                return True
        ts = TS()
        ts.writes = []
        info = {'pid': 100, 'term': True, 'term_obj': ts}
        with mock.patch.object(server, '_managed_lookup', lambda sid: info), \
             mock.patch.object(server.time, 'sleep', lambda _s: None):
            r = server._managed_send('s1', '/compact 压缩上下文')
        self.assertTrue(r.get('ok'), r)
        self.assertEqual(ts.writes, ['/compact 压缩上下文'.encode('utf-8'), b'\r'])
        self.assertFalse(ts.input_dirty)
        self.assertEqual(ts.input_pending, '')

    def test_managed_send_term_enter_failure_marks_dirty(self):
        seq = {'n': 0}
        class TS:
            closed = False
            input_dirty = False
            last_input_at = 0.0
            def write(self, data):
                seq['n'] += 1
                return seq['n'] == 1
        ts = TS()
        info = {'pid': 100, 'term': True, 'term_obj': ts}
        with mock.patch.object(server, '_managed_lookup', lambda sid: info), \
             mock.patch.object(server.time, 'sleep', lambda _s: None):
            r = server._managed_send('s1', 'hello')
        self.assertFalse(r.get('ok'))
        self.assertEqual(r.get('code'), 'submit_failed')
        self.assertTrue(ts.input_dirty)

    def test_worker_success_builds_staged_and_ready(self):
        zpath = self.tmp / 'pkg.zip'
        with zipfile.ZipFile(str(zpath), 'w') as zf:
            zf.writestr('ClaudeHelm/Claude Helm.exe', b'new-exe')
            zf.writestr('ClaudeHelm/ccview-server.exe', b'new-srv')
            zf.writestr('ClaudeHelm/VERSION', '1.3.9\n')
        payload = zpath.read_bytes()
        sha = hashlib.sha256(payload).hexdigest()
        asset = {'name': 'Claude-Helm-1.3.9-win-x64.zip', 'url': 'https://github.com/x.zip'}

        def fake_dl(a, dest, ver):
            Path(dest).write_bytes(payload)
            return Path(dest)

        with mock.patch.object(server, '_app_download', side_effect=fake_dl):
            server._win_update_worker('1.3.9', asset, sha)
        self.assertEqual(server.APP_UPDATE.get('phase'), 'ready', server.APP_UPDATE.get('error'))
        self.assertEqual(server.APP_UPDATE.get('percent'), 100)
        st = server._app_update_state()
        self.assertTrue(st.get('confirm_token'))
        self.assertTrue((Path(st['staged_app']) / 'Claude Helm.exe').is_file())
        self.assertTrue((self.upd_dir / 'win_staged.json').is_file())


@unittest.skipIf(os.name != 'nt', 'Windows 原生 Win32 / ConPTY 能力测试')
class WinNativeBridgeTests(unittest.TestCase):
    def test_process_start_ft_and_image_identity(self):
        import win_bridge
        tmp = Path(tempfile.mkdtemp(prefix='helmwb_'))
        procs = []
        try:
            fake_claude = tmp / 'claude.exe'
            shutil.copy2(sys.executable, fake_claude)
            # 1) 原生 claude.exe 主进程身份识别
            p1 = subprocess.Popen([str(fake_claude), '-c', 'import time; time.sleep(30)'],
                                  creationflags=subprocess.CREATE_NO_WINDOW)
            procs.append(p1)
            self.assertEqual(win_bridge.process_image_path(p1.pid).lower(), str(fake_claude).lower())
            self.assertTrue(win_bridge.is_claude_process(p1.pid))
            ft = win_bridge.process_start_ft(p1.pid)
            self.assertTrue(ft and ft.isdigit() and int(ft) > 10**17)

            # 2) 普通非 claude 进程不被误判
            p2 = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],
                                  creationflags=subprocess.CREATE_NO_WINDOW)
            procs.append(p2)
            self.assertFalse(win_bridge.is_claude_process(p2.pid))
        finally:
            for p in procs:
                try:
                    subprocess.run(['taskkill', '/PID', str(p.pid), '/T', '/F'], capture_output=True)
                    p.wait(timeout=5)
                except Exception:
                    pass
            shutil.rmtree(str(tmp), ignore_errors=True)

    def test_named_pipe_roundtrip_bytes(self):
        import win_bridge
        pipe_name = r'\\.\pipe\LOCAL\helm-test-' + str(time.time_ns())
        got = {}
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.CreateNamedPipeW.restype = wt.HANDLE
        k.CreateNamedPipeW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, ctypes.c_void_p]

        def srv():
            hp = k.CreateNamedPipeW(pipe_name, 3, 0, 1, 65536, 65536, 0, None)
            try:
                ok = k.ConnectNamedPipe(hp, None)
                if not ok and ctypes.get_last_error() != 535:
                    got['err'] = ctypes.get_last_error()
                    return
                buf = ctypes.create_string_buffer(65536)
                n = wt.DWORD(0)
                k.ReadFile(hp, buf, 65536, ctypes.byref(n), None)
                got['data'] = buf.raw[:n.value]
            finally:
                k.CloseHandle(hp)

        t = threading.Thread(target=srv)
        t.start()
        time.sleep(0.25)
        payload = '第一行\n第二行中文\n'.encode('utf-8')
        ok, err = win_bridge.named_pipe_send(pipe_name, payload, timeout_ms=2000)
        t.join(timeout=3)
        self.assertTrue(ok, err)
        self.assertEqual(got.get('data'), payload)

    def test_real_conpty_spawn_echo_and_resize(self):
        import win_bridge
        tmp = Path(tempfile.mkdtemp(prefix='helm-pty-'))
        try:
            script = tmp / 'claude.py'
            script.write_text(
                "import sys\nsys.stdout.write('PTY_READY\\r\\n'); sys.stdout.flush()\n"
                "for line in sys.stdin:\n"
                "    sys.stdout.write('GOT:' + line.strip() + '\\r\\n'); sys.stdout.flush()\n"
                "    if line.strip() == 'quit': break\n", encoding='utf-8')
            bat = tmp / 'claude.cmd'
            bat.write_text(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding='ascii')
            proc = win_bridge.spawn_conpty([str(bat)], cwd=str(tmp), env=os.environ, rows=40, cols=120)
            time.sleep(1.2)
            proc.write_pty('你好终端\r'.encode('utf-8'))
            time.sleep(0.8)
            out = proc.read_pty(65536).decode('utf-8', 'replace')
            proc.resize_pty(100, 30)
            proc.terminate()
            try:
                proc.close_pty()
            except Exception:
                pass
            self.assertIn('PTY_READY', out)
            self.assertIn('你好终端', out)
        finally:
            shutil.rmtree(str(tmp), ignore_errors=True)

    def test_msvcrt_cross_process_lock(self):
        home = Path(tempfile.mkdtemp(prefix='helm-lock-home-'))
        old_upd = server.APP_UPDATES_DIR
        try:
            server.APP_UPDATES_DIR = home / '.config' / 'claude-local-view' / 'updates'
            f = server._app_try_lock()
            self.assertIsNotNone(f)
            self.assertIsNotNone(server._app_try_lock())  # 本进程可重入

            code = (
                "import sys; sys.path.insert(0, sys.argv[1]); "
                "import server; "
                "f = server._app_try_lock(); print('LOCKED' if f is not None else 'FREE'); "
                "server._app_release_lock()"
            )
            env = os.environ.copy()
            env['USERPROFILE'] = str(home)
            env['HOME'] = str(home)
            try:
                r = subprocess.run([sys.executable, '-I', '-c', code, str(REPO)], capture_output=True,
                                   text=True, timeout=20, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
            finally:
                server._app_release_lock()
            self.assertIn('FREE', r.stdout)

            r2 = subprocess.run([sys.executable, '-I', '-c', code, str(REPO)], capture_output=True,
                                text=True, timeout=20, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertIn('LOCKED', r2.stdout)
        finally:
            server.APP_UPDATES_DIR = old_upd
            server._app_release_lock()
            shutil.rmtree(str(home), ignore_errors=True)


@unittest.skipIf(os.name != 'nt', 'Windows PowerShell 更新器真机替换/回滚测试')
class WinUpdaterScriptE2ETests(unittest.TestCase):
    """真实调用 _WIN_UPDATER_PS1 脚本在临时假安装目录执行：成功替换 + 失败自动回滚。"""

    @classmethod
    def setUpClass(cls):
        cls.build_tmp = Path(tempfile.mkdtemp(prefix='helm-csharp-'))
        csc = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'),
                           'Microsoft.NET', 'Framework64', 'v4.0.30319', 'csc.exe')
        cls.shell_src = cls.build_tmp / 'shell.cs'
        cls.shell_src.write_text(
            'using System.IO; using System.Reflection; class P { static void Main() { '
            'File.WriteAllText(Path.Combine(Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location), "started.flag"), "ok"); } }',
            encoding='ascii')
        cls.srv_src = cls.build_tmp / 'srv.cs'
        cls.srv_src.write_text(
            'using System.Threading; class Q { static void Main() { Thread.Sleep(15000); } }',
            encoding='ascii')
        cls.shell_bin = cls.build_tmp / 'Claude Helm.exe'
        cls.srv_bin = cls.build_tmp / 'ccview-server.exe'
        for src, out in ((cls.shell_src, cls.shell_bin), (cls.srv_src, cls.srv_bin)):
            r = subprocess.run([csc, '/nologo', '/target:exe', f'/out:{out}', str(src)],
                               capture_output=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
            assert r.returncode == 0, f'csc failed: {r.stdout} {r.stderr}'

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(str(cls.build_tmp), ignore_errors=True)

    def _make_tree(self, root, ver):
        root.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(self.shell_bin), str(root / 'Claude Helm.exe'))
        shutil.copy2(str(self.srv_bin), str(root / 'ccview-server.exe'))
        (root / 'VERSION').write_text(ver + '\n', encoding='utf-8')

    def _run_updater_once(self, health_version, expect_ok):
        root = Path(tempfile.mkdtemp(prefix='helm-upd-e2e-'))
        updates = root / 'updates'
        updates.mkdir(parents=True)
        install = root / 'install'
        staged = updates / 'staged' / 'win-1.3.9' / 'ClaudeHelm'
        backup = updates / 'backup' / 'win-install-test'
        self._make_tree(install, '1.3.8')
        self._make_tree(staged, '1.3.9')
        # staged 根也放一个标记文件，便于确认脚本复制的是目录内容
        (staged / 'BUILD_MARK').write_text('new-build', encoding='ascii')

        health = {'version': health_version}
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps({'ok': True, 'app_version': health['version']}).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def log_message(self, *a):
                pass
        srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()

        try:
            cfg = {
                'shellPid': 0, 'serverPid': 0,
                'installDir': str(install), 'stagedRoot': str(staged), 'backupDir': str(backup),
                'version': '1.3.9', 'port': port,
                'logPath': str(updates / 'win_update.log'),
                'resultPath': str(updates / 'last_apply.txt'),
            }
            ps1 = updates / 'helm_win_updater.ps1'
            cfgp = updates / 'cfg.json'
            ps1.write_bytes(server._WIN_UPDATER_PS1.encode('ascii'))
            cfgp.write_bytes(json.dumps(cfg, ensure_ascii=False).encode('utf-8'))
            ps_exe = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'),
                                 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
            r = subprocess.run([ps_exe, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(ps1),
                                '-ConfigPath', str(cfgp)],
                               capture_output=True, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
            # 用与 _app_read_last_apply 相同的解析方式读结果
            lines = (updates / 'last_apply.txt').read_text(encoding='utf-8-sig').splitlines()
            res = dict(line.split('=', 1) for line in lines if '=' in line)
            got_ver = (install / 'VERSION').read_text(encoding='utf-8').strip() if (install / 'VERSION').exists() else ''
            log_txt = (updates / 'win_update.log').read_text(encoding='utf-8', errors='ignore') if (updates / 'win_update.log').exists() else ''

            if expect_ok:
                self.assertEqual(r.returncode, 0, log_txt)
                self.assertEqual(res.get('ok'), '1', res)
                self.assertEqual(got_ver, '1.3.9')
                self.assertTrue((install / 'BUILD_MARK').is_file())
                self.assertTrue((install / 'started.flag').is_file(), 'Start-HelmShell 未拉起新 Claude Helm.exe')
                self.assertTrue(backup.is_dir(), '旧版本备份目录应保留')
                self.assertFalse(staged.exists(), '成功后 staged 目录应清理')
            else:
                self.assertEqual(r.returncode, 1, log_txt)
                self.assertEqual(res.get('ok'), '0', res)
                self.assertEqual(res.get('error'), 'health_check_timeout')
                self.assertEqual(res.get('rollback'), 'ok')
                self.assertEqual(got_ver, '1.3.8', '健康检查失败必须把旧目录恢复回来')
                self.assertFalse((install / 'BUILD_MARK').exists())
        finally:
            srv.shutdown()
            srv.server_close()
            try:
                shutil.rmtree(str(root), ignore_errors=True)
            except Exception:
                pass

    def test_updater_success_replaces_and_records(self):
        self._run_updater_once('1.3.9', True)

    def test_updater_rollback_on_health_timeout(self):
        # 健康检查 45 秒超时后回滚旧目录并重启旧程序
        self._run_updater_once('1.3.8', False)


import ctypes
import ctypes.wintypes as wt

class ManagedWindowIdentityTests(unittest.TestCase):
    """回归：Windows .cmd 包装导致根 pid 与内层会话 pid 不一致时的归属与 key 稳定性。"""

    def test_managed_pid_matches_root_child_and_rejects_other(self):
        info = {'pid': 43210, 'sid': 's-x', 'proc': type('FP', (), {'poll': lambda self: None})()}
        wb = mock.Mock()
        wb.pid_in_tree.side_effect = lambda root, target: root == 43210 and target == 54321
        with mock.patch.object(server, 'IS_WIN', True), mock.patch.object(server, '_win_bridge', return_value=wb):
            self.assertTrue(server._managed_pid_matches(info, 43210))
            self.assertTrue(server._managed_pid_matches(info, '54321'))
            self.assertFalse(server._managed_pid_matches(info, 99999))
            self.assertTrue(server._managed_pid_matches(info, None))
            self.assertFalse(server._managed_pid_matches(None, 54321))

    def test_list_windows_key_and_pid_stable_before_and_after_session_json(self):
        sid = '11112222-3333-4444-5555-666677778888'
        root_pid, inner_pid = 43210, 54321
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            sess_dir = base / 'sessions'
            sess_dir.mkdir()
            jobs_dir = base / 'jobs'
            jobs_dir.mkdir()
            proj_dir = base / 'projects' / '-tmp-proj'
            proj_dir.mkdir(parents=True)
            jsonl = proj_dir / (sid + '.jsonl')
            jsonl.write_text('{"type":"user"}\n', encoding='utf-8')
            (sess_dir / (str(inner_pid) + '.json')).write_text(
                json.dumps({'pid': inner_pid, 'sessionId': sid, 'status': 'idle',
                            'cwd': str(base), 'startedAt': 1700000000000, 'procStart': '12345'}),
                encoding='utf-8')

            fake_proc = type('FP', (), {'poll': lambda self: None})()
            mroot = {'pid': root_pid, 'sid': sid, 'proc': fake_proc, 'term': True,
                     'cwd': str(base), 'model': '', 'name': 't', 'started': 1700000000.0}

            common_patches = [
                mock.patch.object(server, 'SESS_DIR', sess_dir),
                mock.patch.object(server, 'JOBS_DIR', jobs_dir),
                mock.patch.object(server, '_pid_alive', return_value=True),
                mock.patch.object(server, '_find_session_file', return_value=jsonl),
                mock.patch.object(server, '_scan_meta', return_value={}),
                mock.patch.object(server, '_transcript_activity', return_value=None),
                mock.patch.object(server, '_list_subagents', return_value=[]),
                mock.patch.object(server, '_hooks_injection_status', return_value={'total': 0, 'ok': 0, 'missing': [], 'items': []}),
                mock.patch.object(server, '_scheduled_active_label', return_value=''),
                mock.patch.object(server, '_managed_pid_matches',
                                  side_effect=lambda info, p: str(p) in (str(info.get('pid')), str(inner_pid))),
                mock.patch.dict(server.MANAGED, {sid: mroot}, clear=True),
            ]
            for p in common_patches:
                p.start()
            try:
                # 正式态：sessions/<inner>.json 已存在，被识别为受管窗口
                wins_after = server.list_windows().get('windows', [])
                w_after = [w for w in wins_after if w.get('sessionId') == sid and w.get('kind') != 'background']
                self.assertEqual(len(w_after), 1)
                self.assertTrue(w_after[0]['managed'])
                self.assertTrue(w_after[0]['term'])
                self.assertEqual(w_after[0]['pid'], root_pid)
                self.assertEqual(w_after[0]['key'], f'{sid}:{root_pid}')
                self.assertTrue(w_after[0]['file_id'])
                self.assertTrue(w_after[0]['project_key'])
                key_after = 'i:' + w_after[0]['key']
            finally:
                for p in reversed(common_patches):
                    p.stop()

            # 合成态：sessions/*.json 尚未生成时 key 必须与正式态完全一致（否则前端 selectedWinKey 失配）
            common_patches2 = list(common_patches)
            common_patches2.append(mock.patch.object(server, 'SESS_DIR', base / 'empty_sessions'))
            for p in common_patches2:
                p.start()
            try:
                wins_before = server.list_windows().get('windows', [])
            finally:
                for p in reversed(common_patches2):
                    p.stop()
        w_before = [w for w in wins_before if w.get('sessionId') == sid and w.get('kind') != 'background']
        self.assertEqual(len(w_before), 1)
        self.assertTrue(w_before[0]['managed'])
        self.assertEqual(w_before[0]['pid'], root_pid)
        self.assertEqual(w_before[0]['key'], f'{sid}:{root_pid}')
        self.assertEqual('i:' + w_before[0]['key'], key_after)

    def test_win_bridge_command_line_matching_and_exclusions(self):
        import win_bridge
        cases = [
            (r'python.exe "C:\Users\x\AppData\Roaming\npm\node_modules\@anthropic-ai\claude-code\cli.py" --resume s', True),
            (r'"C:\tools\node.exe" C:\npm\claude-code\cli.js -p hi', True),
            (r'"C:\npm\claude.cmd" --external-hold', True),
            (r'python.exe C:\qa\mock_claude.py --external-hold', False),
            (r'"C:\Program Files\Claude Helm\ccview-server.exe" --port 8899', False),
            (r'claude.exe --resume abc', True),
        ]
        for img_cmd, expected in cases:
            exe = r'C:\Windows\System32\cmd.exe'
            if 'claude.exe' in img_cmd and not img_cmd.startswith('python'):
                exe = r'C:\tools\claude.exe'
            if 'node.exe' in img_cmd:
                exe = r'C:\nodejs\node.exe'
            with mock.patch.object(win_bridge, 'process_image_path', return_value=exe), \
                 mock.patch.object(win_bridge, '_command_line_bytes', return_value=img_cmd.encode('utf-8')):
                self.assertEqual(win_bridge._is_claude_process_uncached(1234), expected, img_cmd)

    def test_command_line_bytes_pure_win32_matches_self(self):
        if not server.IS_WIN:
            self.skipTest('Windows only')
        import win_bridge
        cmd = win_bridge.command_line_bytes(os.getpid()).decode('utf-8', 'ignore')
        self.assertIn('python', cmd.lower())


    def test_term_input_dirty_ignores_mouse_and_arrows_and_ctrl_c_clears(self):
        import base64
        sid = 'test-dirty-sid'

        class FakeTS:
            closed = False
            input_dirty = False
            input_pending = ''
            last_input_at = 0.0
            master_fd = None
            proc = type('PP', (), {'is_conpty': True})()
            def write(self, _b):
                return True

        ts = FakeTS()
        def feed(b):
            raw = b if isinstance(b, bytes) else b.encode('utf-8')
            return server._term_input(sid, base64.b64encode(raw).decode('ascii'))

        with mock.patch.dict(server.TERMS, {sid: ts}, clear=False):
            ts.last_input_at = 100.0
            # 鼠标 SGR 点击上报 + 方向键：不视为未提交输入，也不刷新静默计时
            self.assertTrue(feed(b'\x1b[<0;20;12M\x1b[<0;20;12m\x1b[A\x1b[D').get('ok'))
            self.assertFalse(ts.input_dirty)
            self.assertEqual(ts.last_input_at, 100.0)
            # 真正键入文字 → 脏
            self.assertTrue(feed('你好').get('ok'))
            self.assertTrue(ts.input_dirty)
            # 退格删掉两个汉字 → 清空不脏
            self.assertTrue(feed(b'\x7f\x7f').get('ok'))
            self.assertFalse(ts.input_dirty)
            # 键入 + 方向键 + Ctrl+C 同帧 → Ctrl+C 清空编辑态，不残留脏标记
            self.assertTrue(feed(b'\xe4\xb8\xad\x1b[C\x03').get('ok'))
            self.assertFalse(ts.input_dirty)
            # 输入英文后回车提交 → 清空
            self.assertTrue(feed(b'hello world').get('ok'))
            self.assertTrue(ts.input_dirty)
            self.assertTrue(feed(b'\r').get('ok'))
            self.assertFalse(ts.input_dirty)

    def test_term_deliver_initial_prompt_types_then_enter(self):
        sent = []
        class P:
            is_conpty = True
            def write_pty(self, b):
                sent.append(bytes(b))
                return True
        class TS:
            closed = False
            write_lock = threading.Lock()
            master_fd = None
            end = 100
            proc = P()
            input_dirty = True
            input_pending = 'x'
            last_input_at = 0.0
        ts = TS()
        with mock.patch.object(server, '_term_plain_tail', return_value='Claude Code ready > ' + 'x' * 50):
            r = server._term_deliver_initial_prompt(ts, '多行任务\n第二步中文')
        self.assertTrue(r.get('ok'), r)
        self.assertEqual(sent, ['多行任务\n第二步中文'.encode('utf-8'), b'\r'])
        self.assertFalse(ts.input_dirty)
        self.assertEqual(ts.input_pending, '')

    def test_proc_is_claude_delegates_on_windows(self):
        wb = mock.Mock()
        wb.is_claude_process.return_value = True
        with mock.patch.object(server, 'IS_WIN', True), mock.patch.object(server, '_win_bridge', return_value=wb):
            self.assertTrue(server._proc_is_claude(4321))
        wb2 = mock.Mock()
        wb2.is_claude_process.side_effect = RuntimeError('boom')
        with mock.patch.object(server, 'IS_WIN', True), mock.patch.object(server, '_win_bridge', return_value=wb2):
            self.assertFalse(server._proc_is_claude(4321))


if __name__ == '__main__':
    unittest.main(verbosity=2)

class CleanChildEnvTests(unittest.TestCase):
    """PyInstaller onefile 私有变量不得传给外部子进程/ConPTY/更新器子进程。"""

    def test_clean_child_env_strips_pyi_vars(self):
        src = {'PATH': 'C:\\Windows', 'CLAUDE_HELM_PORT': '12345',
               '_PYI_PARENT_PROCESS_LEVEL': '1', '_PYI_APPLICATION_HOME_DIR': 'C:\\Temp\\_MEIxxxx',
               '_PYI_ARCHIVE_FILE': 'x.exe', '_MEIPASS': 'C:\\Temp\\_MEIxxxx', '_PYI_SPLASH_IPC': 'abc'}
        out = server._clean_child_env(src)
        self.assertEqual(out['PATH'], 'C:\\Windows')
        self.assertEqual(out['CLAUDE_HELM_PORT'], '12345')
        for k in ('_PYI_PARENT_PROCESS_LEVEL', '_PYI_APPLICATION_HOME_DIR', '_PYI_ARCHIVE_FILE', '_MEIPASS', '_PYI_SPLASH_IPC'):
            self.assertNotIn(k, out)

    @unittest.skipUnless(os.name == 'nt', 'ConPTY only')
    def test_conpty_env_strips_pyi_and_python_vars(self):
        import win_bridge
        captured = {}

        class _FakePty:
            def __init__(self):
                pass

        class _FakeFactory:
            @staticmethod
            def spawn(argv, cwd=None, env=None, dimensions=None, backend=None):
                captured['env'] = env
                return _FakePty()

        fake_mod = {'PtyProcess': _FakeFactory, 'Backend': type('B', (), {'ConPTY': 1})()}
        src = {'PATH': 'C:\\Windows', '_PYI_PARENT_PROCESS_LEVEL': '1', '_MEIPASS': 'C:\\Temp\\_MEIxxxx',
               'PYTHONHOME': 'C:\\bad', 'PYTHONPATH': 'C:\\bad2'}
        with mock.patch.dict(win_bridge._WINPTY_CACHE, {'PtyProcess': _FakeFactory, 'Backend': type('B', (), {'ConPTY': 1})()}), \
                mock.patch.object(win_bridge, 'conpty_available', return_value=True), \
                mock.patch.object(win_bridge, 'short_path', side_effect=lambda p: p), \
                mock.patch('win_bridge.ConPtyProc', side_effect=lambda p: p):
            win_bridge.spawn_conpty(['cmd.exe'], env=src)
        self.assertEqual(captured['env']['PATH'], 'C:\\Windows')
        for k in ('_PYI_PARENT_PROCESS_LEVEL', '_MEIPASS', 'PYTHONHOME', 'PYTHONPATH'):
            self.assertNotIn(k, captured['env'])
