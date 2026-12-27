#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Claude Helm App 自动更新（Contact me 页）离线回归测试。

覆盖：版本比较 / Release 资产与 SHA-256（digest 与 SHA256SUMS.txt）/
下载与校验失败 / DMG 暂存版本与签名校验 / staged 恢复 / apply 启动更新器 /
更新 helper 成功替换与失败回滚 / `/api/app/version` HTTP 路由。

运行：python3 -I tests/test_app_update.py
"""
import hashlib
import io
import json
import os
import plistlib
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import server  # noqa: E402

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class _FakeResp:
    def __init__(self, data, headers=None):
        self._data = data
        self._pos = 0
        self.headers = headers or {'Content-Length': str(len(data))}

    def read(self, n=-1):
        if n is None or n < 0:
            out = self._data[self._pos:]
            self._pos = len(self._data)
            return out
        out = self._data[self._pos:self._pos + n]
        self._pos += len(out)
        return out

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _make_app(root, version, marker='', exe='ccview-desktop'):
    app = Path(root) / 'Claude Helm.app'
    (app / 'Contents' / 'MacOS').mkdir(parents=True, exist_ok=True)
    plist = {
        'CFBundleShortVersionString': version,
        'CFBundleVersion': version,
        'CFBundleExecutable': exe,
        'CFBundleIdentifier': 'com.li-start363.claude-helm',
    }
    (app / 'Contents' / 'Info.plist').write_bytes(plistlib.dumps(plist))
    (app / 'Contents' / 'MacOS' / exe).write_text('#!/bin/sh\n' + (marker or version) + '\n', encoding='utf-8')
    return app


def _release_payload(version='1.1.0', digest=True, checksum_assets=True, arch='arm64', sha='a' * 64, asset_url=None):
    assets = []
    asset = {
        'name': f'Claude-Helm-{version}-{arch}.dmg',
        'browser_download_url': asset_url or f'https://github.com/Li-start363/claude-helm/releases/download/v{version}/Claude-Helm-{version}-{arch}.dmg',
        'size': 12345,
    }
    if digest:
        asset['digest'] = 'sha256:' + sha
    assets.append(asset)
    if checksum_assets:
        for nm in ('SHA256SUMS.txt', 'SHA256SUMS.txt.sig'):
            assets.append({
                'name': nm,
                'browser_download_url': f'https://github.com/Li-start363/claude-helm/releases/download/v{version}/{nm}',
                'size': 100,
            })
    return {
        'tag_name': f'v{version}',
        'name': f'Claude Helm v{version}',
        'html_url': f'https://github.com/Li-start363/claude-helm/releases/tag/v{version}',
        'published_at': '2026-12-20T00:00:00Z',
        'assets': assets,
    }


def _http_mock(payload, sha='a' * 64, sig=b'FAKE-SIG'):
    ver = str(payload.get('tag_name') or '').lstrip('vV')
    arch = server._app_arch()
    dmg_name = f'Claude-Helm-{ver}-{arch}.dmg'

    def fake_get(url, timeout=8, headers=None, accept='application/json', max_bytes=None):
        u = str(url)
        if u.endswith('SHA256SUMS.txt.sig'):
            return sig
        if u.endswith('SHA256SUMS.txt'):
            return f'{sha}  {dmg_name}\n'.encode('utf-8')
        return json.dumps(payload).encode('utf-8')
    return fake_get


class _UpdateBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='helm-upd-test-'))
        self.updates = self.tmp / 'updates'
        self.app = _make_app(self.tmp / 'installed', '1.0.0', 'old')
        self._orig_updates = server.APP_UPDATES_DIR
        self._orig_api = server.APP_RELEASE_API
        server.APP_UPDATES_DIR = self.updates
        with server.APP_UPDATE_LOCK:
            server.APP_UPDATE.clear()
            server.APP_UPDATE.update({
                'phase': 'idle', 'version': '', 'percent': 0, 'downloaded': 0, 'total': 0,
                'message': '', 'error': '', 'asset_name': '', 'staged_app': '', 'staged_dir': '',
                'started_at': 0.0, 'finished_at': 0.0, 'from': '', 'config_backup': '',
            })
        with server._APP_LOCK:
            server._APP_RELEASE_CACHE.update({'rel': None, 'ts': 0.0})
            server._APP_SIG_CACHE.update({'path': '', 'ts': 0.0, 'ok': True, 'error': ''})
        server._APP_CHECKSUM_CACHE.clear()
        self.env = mock.patch.dict(os.environ, {
            'CLAUDE_HELM_APP_VERSION': '1.0.0',
            'CLAUDE_HELM_APP_BUNDLE': str(self.app),
            'CLAUDE_HELM_APP_PID': '999999',
        }, clear=False)
        self.env.start()
        self.machine = mock.patch.object(server.platform, 'machine', return_value='arm64')
        self.machine.start()
        self.frozen = mock.patch.object(server.sys, 'frozen', True, create=True)
        self.frozen.start()
        self.verify_sig = mock.patch.object(server, '_app_verify_checksum_signature', return_value=(True, ''))
        self.verify_sig.start()
        tool = self.app / 'Contents' / 'MacOS' / 'helm-swap'
        tool.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
        os.chmod(tool, 0o755)

    def tearDown(self):
        self.verify_sig.stop()
        self.frozen.stop()
        self.machine.stop()
        self.env.stop()
        server._app_release_lock()
        server.APP_UPDATES_DIR = self._orig_updates
        server.APP_RELEASE_API = self._orig_api
        with server._APP_LOCK:
            server._APP_RELEASE_CACHE.update({'rel': None, 'ts': 0.0})
            server._APP_SIG_CACHE.update({'path': '', 'ts': 0.0, 'ok': True, 'error': ''})
        server._APP_CHECKSUM_CACHE.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)


class AppVersionStateTests(_UpdateBase):
    def _state(self, payload, force=True, sha='a' * 64, sig=b'FAKE-SIG'):
        with mock.patch.object(server, '_app_http_get', side_effect=_http_mock(payload, sha, sig)):
            return server._app_version_state(force=force)

    def test_has_update_with_signed_checksum_and_asset_match(self):
        payload = _release_payload('1.1.0', sha='a' * 64)
        st = self._state(payload)
        self.assertTrue(st['has_update'])
        self.assertEqual(st['current_version'], '1.0.0')
        self.assertEqual(st['latest_version'], '1.1.0')
        self.assertEqual(st['asset_name'], 'Claude-Helm-1.1.0-arm64.dmg')
        self.assertEqual(st['sha256'], 'a' * 64)
        self.assertTrue(st['can_install'])
        self.assertEqual(st['disabled_reason'], '')

    def test_checksum_from_signed_sha256sums_asset(self):
        payload = _release_payload('1.2.3', digest=False, sha='b' * 64)
        st = self._state(payload, sha='b' * 64)
        self.assertTrue(st['has_update'])
        self.assertEqual(st['sha256'], 'b' * 64)
        self.assertTrue(st['can_install'])

    def test_missing_signature_asset_blocks_auto_install(self):
        payload = _release_payload('1.1.0')
        payload['assets'] = [a for a in payload['assets'] if a['name'] != 'SHA256SUMS.txt.sig']
        st = self._state(payload)
        self.assertTrue(st['has_update'])
        self.assertFalse(st['can_install'])
        self.assertIn('签名', st['disabled_reason'])

    def test_invalid_release_signature_blocks_auto_install(self):
        payload = _release_payload('1.1.0')
        self.verify_sig.stop()
        try:
            with mock.patch.object(server, '_app_verify_checksum_signature', return_value=(False, '发布签名校验失败')):
                with mock.patch.object(server, '_app_http_get', side_effect=_http_mock(payload)):
                    st = server._app_version_state(force=True)
        finally:
            self.verify_sig.start()
        self.assertTrue(st['has_update'])
        self.assertFalse(st['can_install'])
        self.assertIn('签名', st['disabled_reason'])

    def test_real_signature_verification_accepts_and_rejects_tamper(self):
        import base64
        if not shutil.which('openssl') and not Path('/usr/bin/openssl').is_file():
            self.skipTest('openssl unavailable')
        key = self.tmp / 'test_key.pem'
        pub = self.tmp / 'RELEASE_PUBKEY.pem'
        data = self.tmp / 'sums.txt'
        sig = self.tmp / 'sums.sig'
        r = subprocess.run(['/usr/bin/openssl', 'genrsa', '-out', str(key), '2048'],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = subprocess.run(['/usr/bin/openssl', 'rsa', '-in', str(key), '-pubout', '-out', str(pub)],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        data.write_text('abc  Claude-Helm-1.1.0-arm64.dmg\n', encoding='utf-8')
        r = subprocess.run(['/usr/bin/openssl', 'dgst', '-sha256', '-sign', str(key),
                            '-out', str(sig), str(data)], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.verify_sig.stop()
        try:
            with mock.patch.object(server, 'HERE', self.tmp):
                ok, err = server._app_verify_checksum_signature(data.read_bytes(), sig.read_bytes())
                self.assertTrue(ok, err)
                bad_sig = bytearray(sig.read_bytes())
                bad_sig[-1] ^= 0x01
                ok2, err2 = server._app_verify_checksum_signature(data.read_bytes(), bytes(bad_sig))
                self.assertFalse(ok2)
                self.assertIn('签名', err2)
                ok3, err3 = server._app_verify_checksum_signature(b'tampered\n', sig.read_bytes())
                self.assertFalse(ok3)
        finally:
            self.verify_sig.start()

    def test_untrusted_asset_host_filtered(self):
        payload = _release_payload('1.1.0', asset_url='https://evil.example/Claude-Helm-1.1.0-arm64.dmg')
        st = self._state(payload)
        self.assertTrue(st['has_update'])
        self.assertFalse(st['can_install'])
        self.assertEqual(st['asset_name'], '')

    def test_wrong_asset_name_not_selected(self):
        payload = _release_payload('1.1.0')
        payload['assets'][0]['name'] = 'Claude-Helm-1.1.0-other.dmg'
        st = self._state(payload)
        self.assertTrue(st['has_update'])
        self.assertFalse(st['can_install'])
        self.assertEqual(st['asset_name'], '')

    def test_no_checksum_blocks_auto_install(self):
        payload = _release_payload('1.1.0', checksum_assets=False)
        st = self._state(payload)
        self.assertTrue(st['has_update'])
        self.assertFalse(st['can_install'])
        self.assertIn('SHA256SUMS.txt', st['disabled_reason'])

    def test_source_mode_blocks_auto_install(self):
        payload = _release_payload('1.1.0')
        self.frozen.stop()
        try:
            with mock.patch.dict(os.environ, {'CLAUDE_HELM_APP_BUNDLE': ''}, clear=False):
                with mock.patch.object(server, '_app_http_get', side_effect=_http_mock(payload)):
                    st = server._app_version_state(force=True)
        finally:
            self.frozen.start()
        self.assertTrue(st['has_update'])
        self.assertEqual(st['mode'], 'source')
        self.assertFalse(st['can_install'])
        self.assertIn('源码运行', st['disabled_reason'])

    def test_no_update_when_current_equals_latest(self):
        payload = _release_payload('1.0.0')
        st = self._state(payload)
        self.assertFalse(st['has_update'])
        self.assertFalse(st['can_install'])

    def test_network_error_returns_error_and_blocks_install(self):
        with mock.patch.object(server, '_app_http_get', side_effect=OSError('offline')):
            st = server._app_version_state(force=True)
        self.assertFalse(st['has_update'])
        self.assertFalse(st['can_install'])
        self.assertIn('联网检查失败', st['error'])

    def test_release_and_checksum_fetches_use_relaxed_timeout(self):
        """更新检查 + 校验清单/签名都走 30 秒超时（不再 8 秒卡边界）。"""
        payload = _release_payload('1.1.0')
        seen = []
        inner = _http_mock(payload)

        def spy(url, timeout=8, **kw):
            seen.append(timeout)
            return inner(url, timeout=timeout, **kw)

        with mock.patch.object(server, '_app_http_get', side_effect=spy):
            st = server._app_version_state(force=True)
        self.assertTrue(st['can_install'])
        self.assertGreaterEqual(len(seen), 3)
        for t in seen:
            self.assertEqual(t, server.APP_HTTP_TIMEOUT)
        self.assertGreaterEqual(server.APP_HTTP_TIMEOUT, 30)
        self.assertEqual(server.APP_HTTP_ATTEMPTS, 2)

    def test_stale_cache_on_error_blocks_auto_install(self):
        payload = _release_payload('1.1.0')
        st1 = self._state(payload)
        self.assertTrue(st1['can_install'])
        with mock.patch.object(server, '_app_http_get', side_effect=OSError('offline')):
            st2 = server._app_version_state(force=True)
        self.assertTrue(st2['has_update'])
        self.assertFalse(st2['can_install'])
        self.assertTrue(('检查更新失败' in st2['disabled_reason']) or ('校验文件下载失败' in st2['disabled_reason']))
        self.assertGreater(st2['checked_at'], 0)

    def test_wrong_arch_asset_not_selected(self):
        payload = _release_payload('1.1.0', arch='x86_64')
        st = self._state(payload)
        self.assertTrue(st['has_update'])
        self.assertFalse(st['can_install'])
        self.assertIn('当前平台', st['disabled_reason'])


class DownloadAndStageTests(_UpdateBase):
    def _reset_update(self):
        with server.APP_UPDATE_LOCK:
            server.APP_UPDATE.update({
                'phase': 'idle', 'version': '', 'percent': 0, 'downloaded': 0, 'total': 0,
                'message': '', 'error': '', 'asset_name': '', 'staged_app': '', 'staged_dir': '',
                'started_at': 0.0, 'finished_at': 0.0, 'from': '', 'config_backup': '',
            })

    def test_worker_download_verify_and_stage_ready(self):
        data = b'fake-dmg-bytes'
        sha = hashlib.sha256(data).hexdigest()
        asset = {'name': 'Claude-Helm-1.1.0-arm64.dmg', 'url': 'https://github.com/Li-start363/claude-helm/releases/download/v1.1.0/x.dmg', 'size': len(data)}
        staged_holder = {}

        def fake_stage(dmg_path, version, staged_dir):
            staged_holder['dmg'] = Path(dmg_path).read_bytes()
            staged_holder['version'] = version
            app = _make_app(staged_dir, version, 'new')
            return app

        with mock.patch.object(server, '_app_open_url', return_value=_FakeResp(data)), \
             mock.patch.object(server, '_app_stage_from_dmg', side_effect=fake_stage):
            server._app_update_worker('1.1.0', asset, sha)
        st = server._app_update_state()
        self.assertEqual(st['phase'], 'ready')
        self.assertEqual(staged_holder['dmg'], data)
        self.assertEqual(staged_holder['version'], '1.1.0')
        self.assertTrue(Path(st['staged_app']).is_dir())
        self.assertTrue((self.updates / 'staged.json').is_file())
        self.assertFalse(list(self.updates.glob('*.part')))
        restored = server._app_update_state()
        self.assertEqual(restored['phase'], 'ready')

    def test_worker_rejects_bad_sha(self):
        data = b'tampered'
        asset = {'name': 'x.dmg', 'url': 'https://github.com/Li-start363/claude-helm/releases/download/v1.1.0/x.dmg', 'size': len(data)}
        with mock.patch.object(server, '_app_open_url', return_value=_FakeResp(data)), \
             mock.patch.object(server, '_app_stage_from_dmg') as stage:
            server._app_update_worker('1.1.0', asset, '0' * 64)
        st = server._app_update_state()
        self.assertEqual(st['phase'], 'error')
        self.assertIn('SHA-256 校验失败', st['error'])
        stage.assert_not_called()
        self.assertFalse(list(self.updates.glob('*.part')))


    def test_worker_rejects_untrusted_url_without_download(self):
        asset = {'name': 'x.dmg', 'url': 'https://evil.example/x.dmg', 'size': 1}
        with mock.patch.object(server, '_app_open_url') as uo:
            server._app_update_worker('1.1.0', asset, '0' * 64)
        st = server._app_update_state()
        self.assertEqual(st['phase'], 'error')
        self.assertIn('GitHub 域名', st['error'])
        uo.assert_not_called()

    def test_stage_validates_version_and_calls_codesign(self):
        calls = []
        src_app = _make_app(self.tmp / 'dmgroot', '1.1.0', 'new')

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            if cmd[0] == 'hdiutil' and cmd[1] == 'attach':
                mnt = Path(cmd[cmd.index('-mountpoint') + 1])
                shutil.copytree(src_app, mnt / 'Claude Helm.app')
                return subprocess.CompletedProcess(cmd, 0, '', '')
            if cmd[0] == 'ditto':
                shutil.copytree(cmd[1], cmd[2])
                return subprocess.CompletedProcess(cmd, 0, '', '')
            return subprocess.CompletedProcess(cmd, 0, '', '')

        dmg = self.tmp / 'fake.dmg'
        dmg.write_bytes(b'x')
        with mock.patch.object(server.subprocess, 'run', side_effect=fake_run):
            staged = server._app_stage_from_dmg(dmg, '1.1.0', self.updates / 'staged' / '1.1.0')
        self.assertTrue((staged / 'Contents' / 'Info.plist').is_file())
        self.assertTrue(any(Path(c[0]).name == 'codesign' and '--verify' in c for c in calls))
        self.assertTrue(any(c[0] == 'hdiutil' and c[1] == 'detach' for c in calls))
        # 版本不一致必须拒绝
        with mock.patch.object(server.subprocess, 'run', side_effect=fake_run):
            with self.assertRaises(ValueError):
                server._app_stage_from_dmg(dmg, '9.9.9', self.updates / 'staged' / '9.9.9')


    def test_stage_rejects_wrong_bundle_id(self):
        src_app = _make_app(self.tmp / 'dmgroot-bad', '1.1.0', 'new')
        info_path = src_app / 'Contents' / 'Info.plist'
        pl = plistlib.loads(info_path.read_bytes())
        pl['CFBundleIdentifier'] = 'com.evil.clone'
        info_path.write_bytes(plistlib.dumps(pl))
        def fake_run(cmd, **kwargs):
            if cmd[0] == 'hdiutil' and cmd[1] == 'attach':
                mnt = Path(cmd[cmd.index('-mountpoint') + 1])
                shutil.copytree(src_app, mnt / 'Claude Helm.app')
                return subprocess.CompletedProcess(cmd, 0, '', '')
            if cmd[0] == 'ditto':
                shutil.copytree(cmd[1], cmd[2])
                return subprocess.CompletedProcess(cmd, 0, '', '')
            return subprocess.CompletedProcess(cmd, 0, '', '')
        dmg = self.tmp / 'fake-bad.dmg'
        dmg.write_bytes(b'x')
        with mock.patch.object(server.subprocess, 'run', side_effect=fake_run):
            with self.assertRaises(ValueError) as cm:
                server._app_stage_from_dmg(dmg, '1.1.0', self.updates / 'staged' / '1.1.0')
        self.assertIn('应用标识', str(cm.exception))


    def test_stage_rejects_codesign_failure(self):
        src_app = _make_app(self.tmp / 'dmgroot-badsig', '1.1.0', 'new')

        def fake_run(cmd, **kwargs):
            if cmd[0] == 'hdiutil' and cmd[1] == 'attach':
                mnt = Path(cmd[cmd.index('-mountpoint') + 1])
                shutil.copytree(src_app, mnt / 'Claude Helm.app')
                return subprocess.CompletedProcess(cmd, 0, '', '')
            if cmd[0] == 'ditto':
                shutil.copytree(cmd[1], cmd[2])
                return subprocess.CompletedProcess(cmd, 0, '', '')
            if Path(cmd[0]).name == 'codesign':
                return subprocess.CompletedProcess(cmd, 1, '', 'bad signature')
            return subprocess.CompletedProcess(cmd, 0, '', '')

        dmg = self.tmp / 'fake-badsig.dmg'
        dmg.write_bytes(b'x')
        with mock.patch.object(server.subprocess, 'run', side_effect=fake_run):
            with self.assertRaises(ValueError) as cm:
                server._app_stage_from_dmg(dmg, '1.1.0', self.updates / 'staged' / '1.1.0')
        self.assertIn('签名校验失败', str(cm.exception))

    def test_start_rejects_when_no_update(self):
        payload = _release_payload('1.0.0', digest=True)
        with mock.patch.object(server, '_app_http_get',
                               return_value=json.dumps(payload).encode('utf-8')):
            res = server._app_update_start()
        self.assertFalse(res['ok'])
        self.assertIn('最新', res['error'])

    def _ready_state(self, staged_app, staged_dir, version='1.1.0'):
        with server.APP_UPDATE_LOCK:
            server.APP_UPDATE.update({
                'phase': 'ready', 'version': version, 'staged_app': str(staged_app),
                'staged_dir': str(staged_dir), 'percent': 100,
                'staged_ts': time.time(), 'asset_name': f'Claude-Helm-{version}-arm64.dmg',
                'sha256': 'a' * 64,
            })
        st = server._app_update_state()
        return st['confirm_token']

    def test_apply_requires_valid_token_and_version(self):
        self._reset_update()
        staged_dir = self.updates / 'staged' / '1.1.0'
        staged_app = _make_app(staged_dir, '1.1.0', 'new')
        token = self._ready_state(staged_app, staged_dir)
        with mock.patch.object(server, '_app_validate_bundle', return_value=True), \
             mock.patch.object(server, '_app_verify_staged_transaction', return_value=(True, '')):
            bad = server._app_update_apply({'token': 'wrong', 'version': '1.1.0'})
            self.assertFalse(bad['ok'])
            self.assertIn('确认', bad['error'])
            bad2 = server._app_update_apply({'token': token, 'version': '9.9.9'})
            self.assertFalse(bad2['ok'])
            self.assertIn('版本', bad2['error'])

    def test_apply_spawns_helper_with_safe_args(self):
        self._reset_update()
        staged_dir = self.updates / 'staged' / '1.1.0'
        staged_app = _make_app(staged_dir, '1.1.0', 'new')
        token = self._ready_state(staged_app, staged_dir)
        spawned = []
        with mock.patch.object(server, '_app_validate_bundle', return_value=True), \
             mock.patch.object(server, '_app_verify_staged_transaction', return_value=(True, '')), \
             mock.patch.object(server.subprocess, 'Popen', side_effect=lambda args, **kw: spawned.append((args, kw)) or None), \
             mock.patch.object(server, '_app_snapshot_configs', return_value=str(self.tmp / 'snap')):
            res = server._app_update_apply({'token': token, 'version': '1.1.0'})
        self.assertTrue(res['ok'], res)
        self.assertTrue(res['quit'])
        self.assertEqual(len(spawned), 1)
        args, kw = spawned[0]
        self.assertEqual(args[0], '/bin/sh')
        self.assertIn('pass_fds', kw)
        self.assertTrue(kw['pass_fds'])
        self.assertIn(str(staged_app), args)
        self.assertIn('1.1.0', args)
        self.assertTrue((self.updates / 'helm_updater.sh').is_file())
        self.assertTrue((self.updates / 'helm-swap').is_file())
        self.assertTrue((self.updates / 'restore_backup.sh').is_file())
        self.assertEqual(args[-3], str(self.updates / 'helm-swap'))
        self.assertEqual(args[-2], '8765')
        self.assertEqual(args[-1], '0')
        self.assertEqual(server._app_update_state()['phase'], 'applying')

    def test_apply_defer_skips_active_confirm_and_passes_flag(self):
        self._reset_update()
        staged_dir = self.updates / 'staged' / '1.1.0'
        staged_app = _make_app(staged_dir, '1.1.0', 'new')
        token = self._ready_state(staged_app, staged_dir)
        spawned = []
        with mock.patch.object(server, '_app_active_work_summary',
                               return_value={'managed_windows': 2, 'pending_messages': 1, 'unknown': False}), \
             mock.patch.object(server, '_app_validate_bundle', return_value=True), \
             mock.patch.object(server, '_app_verify_staged_transaction', return_value=(True, '')), \
             mock.patch.object(server.subprocess, 'Popen', side_effect=lambda args, **kw: spawned.append((args, kw)) or None), \
             mock.patch.object(server, '_app_snapshot_configs', return_value=str(self.tmp / 'snap')):
            res = server._app_update_apply({'token': token, 'version': '1.1.0', 'defer': True})
        self.assertTrue(res['ok'], res)
        self.assertFalse(res['quit'])
        self.assertTrue(res.get('defer'))
        self.assertEqual(len(spawned), 1)
        args, kw = spawned[0]
        self.assertEqual(args[-1], '1')
        self.assertEqual(server._app_update_state()['phase'], 'applying')
        self.assertTrue(server._app_update_state().get('deferred'))

    def test_apply_rejects_staged_outside_updates_dir(self):
        self._reset_update()
        outside = _make_app(self.tmp / 'outside', '1.1.0', 'new')
        token = self._ready_state(outside, outside.parent)
        res = server._app_update_apply({'token': token, 'version': '1.1.0'})
        self.assertFalse(res['ok'])
        self.assertIn('暂存', res['error'])

    def test_busy_states_reject_start_and_apply(self):
        self._reset_update()
        with server.APP_UPDATE_LOCK:
            server.APP_UPDATE['phase'] = 'downloading'
        res = server._app_update_start()
        self.assertFalse(res['ok'])
        self.assertIn('已有更新任务', res['error'])
        with server.APP_UPDATE_LOCK:
            server.APP_UPDATE['phase'] = 'applying'
        res2 = server._app_update_apply()
        self.assertFalse(res2['ok'])
        self.assertIn('正在应用', res2['error'])

    def test_apply_prunes_other_staged_and_keeps_newest_backup(self):
        self._reset_update()
        bdir = self.updates / 'backup'
        bdir.mkdir(parents=True, exist_ok=True)
        keep = bdir / 'Claude Helm.app.1.0.0-keep.bak'
        drop = bdir / 'Claude Helm.app.0.9.0-drop.bak'
        keep.mkdir(); drop.mkdir()
        os.utime(keep, (time.time(), time.time()))
        os.utime(drop, (time.time() - 1000, time.time() - 1000))
        other = self.updates / 'staged' / '0.9.9'
        other.mkdir(parents=True)
        staged_dir = self.updates / 'staged' / '1.1.0'
        staged_app = _make_app(staged_dir, '1.1.0', 'new')
        token = self._ready_state(staged_app, staged_dir)
        with mock.patch.object(server, '_app_validate_bundle', return_value=True), \
             mock.patch.object(server, '_app_verify_staged_transaction', return_value=(True, '')), \
             mock.patch.object(server.subprocess, 'Popen', side_effect=lambda args, **kw: None), \
             mock.patch.object(server, '_app_snapshot_configs', return_value=''):
            res = server._app_update_apply({'token': token, 'version': '1.1.0'})
        self.assertTrue(res['ok'], res)
        self.assertFalse(other.exists())
        self.assertTrue(keep.exists())
        self.assertFalse(drop.exists())

    def test_restore_ready_after_restart(self):
        data = b'x'
        sha = hashlib.sha256(data).hexdigest()
        asset = {'name': 'x.dmg', 'url': 'https://github.com/Li-start363/claude-helm/releases/download/v1.1.0/x.dmg', 'size': 1}
        with mock.patch.object(server, '_app_open_url', return_value=_FakeResp(data)), \
             mock.patch.object(server, '_app_stage_from_dmg',
                               side_effect=lambda d, v, sd: _make_app(sd, v, 'new')):
            server._app_update_worker('1.1.0', asset, sha)
        self._reset_update()
        st = server._app_update_state()
        self.assertEqual(st['phase'], 'ready')
        self.assertEqual(st['version'], '1.1.0')
        self.assertTrue(st.get('confirm_token'))


    def test_apply_rejects_expired_staged_update(self):
        self._reset_update()
        staged_dir = self.updates / 'staged' / '1.1.0'
        staged_app = _make_app(staged_dir, '1.1.0', 'new')
        token = self._ready_state(staged_app, staged_dir)
        with server.APP_UPDATE_LOCK:
            server.APP_UPDATE['staged_ts'] = time.time() - server.APP_STAGED_TTL - 1
        res = server._app_update_apply({'token': token, 'version': '1.1.0', 'confirm_active': True})
        self.assertFalse(res['ok'])
        self.assertTrue(('过期' in res['error']) or ('有效期' in res['error']))

    def test_staged_transaction_requires_manifest_and_dmg(self):
        self._reset_update()
        ok, err = server._app_verify_staged_transaction('1.1.0', 'Claude-Helm-1.1.0-arm64.dmg', 'a' * 64)
        self.assertFalse(ok)
        self.assertIn('清单', err)

    def test_prune_cleanup_skips_symlink_and_rejects_root(self):
        self.assertFalse(server._app_is_safe_subpath(self.updates, self.updates))
        sentinel = self.tmp / 'outside-sentinel'
        sentinel.mkdir()
        (sentinel / 'keep.txt').write_text('keep', encoding='utf-8')
        sroot = self.updates / 'staged'
        sroot.mkdir(parents=True)
        os.symlink(sentinel, sroot / '9.9.9')
        bad = sroot / '1.2.3'
        bad.mkdir()
        server._app_prune_updates('1.1.0')
        self.assertTrue((sentinel / 'keep.txt').is_file())
        self.assertFalse(bad.exists())

    def test_transaction_recovery_finalizes_valid_new_version(self):
        self.updates.mkdir(parents=True, exist_ok=True)
        (self.updates / 'staged' / '1.0.0').mkdir(parents=True)
        meta = {
            'version': 1, 'from': '0.9.0', 'to': '1.0.0',
            'app_path': str(self.app), 'backup_app': str(self.updates / 'backup' / 'Claude Helm.app.0.9.0.bak'),
            'ts': time.time(),
        }
        (self.updates / 'update_txn.json').write_text(json.dumps(meta), encoding='utf-8')
        (self.updates / 'update.log.txn').write_text('phase=swapping\n', encoding='utf-8')
        server._APP_RECOVERY_DONE = False
        with mock.patch.object(server, '_app_validate_bundle', return_value=True):
            server._app_recover_pending_txn()
        res = server._app_read_last_apply()
        self.assertEqual(res.get('ok'), '1')
        self.assertEqual(res.get('error'), 'recovered_after_interrupt')
        self.assertFalse((self.updates / 'update_txn.json').exists())
        self.assertFalse((self.updates / 'staged' / '1.0.0').exists())

    def test_recovery_does_not_turn_failed_rollback_into_success(self):
        self.updates.mkdir(parents=True, exist_ok=True)
        meta = {
            'version': 1, 'from': '0.9.0', 'to': '1.0.0',
            'app_path': str(self.app), 'backup_app': str(self.updates / 'backup' / 'Claude Helm.app.0.9.0.bak'),
            'ts': time.time(),
        }
        (self.updates / 'update_txn.json').write_text(json.dumps(meta), encoding='utf-8')
        (self.updates / 'update.log.txn').write_text('phase=rollback_failed\n', encoding='utf-8')
        server._APP_RECOVERY_DONE = False
        with mock.patch.object(server, '_app_validate_bundle', return_value=True):
            server._app_recover_pending_txn()
        res = server._app_read_last_apply()
        self.assertEqual(res.get('ok'), '0')
        self.assertEqual(res.get('rollback'), 'failed')
        self.assertIn('rollback_failed', res.get('error', ''))

    def test_cross_process_lock_blocks_second_acquirer(self):
        self.updates.mkdir(parents=True, exist_ok=True)
        lockfile = self.updates / 'update.lock'
        f = open(lockfile, 'a+')
        import fcntl
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            server._app_release_lock()
            self.assertIsNone(server._app_try_lock())
        finally:
            f.close()


class UpdaterHelperTests(_UpdateBase):
    def _run_helper(self, curl_mode, health_tries='2', health_ver='1.1.0', with_swap=True, defer=False,
                    seal_broken=False, new_seal_broken=False):
        shim = self.tmp / 'shim'
        shim.mkdir(parents=True, exist_ok=True)
        open_log = self.tmp / 'open.log'
        keeper = subprocess.Popen(['/bin/sleep', '60'])
        (shim / 'open').write_text(f'#!/bin/sh\necho "$@" >> "{open_log}"\nexit 0\n', encoding='utf-8')
        if curl_mode:
            body = json.dumps({'app_version': health_ver, 'app_pid': keeper.pid, 'items': []})
            (shim / 'curl').write_text(
                '#!/bin/sh\ncat <<\'JSON\'\n' + body + '\nJSON\nexit 0\n', encoding='utf-8')
        else:
            (shim / 'curl').write_text('#!/bin/sh\nexit 1\n', encoding='utf-8')
        if seal_broken and new_seal_broken:
            cs_body = '#!/bin/sh\necho "a sealed resource is missing or invalid" >&2\nexit 1\n'
        elif seal_broken:
            # 旧 App（安装位置/备份副本）签名坏；新包（helm-new 兄弟副本、staged）签名好
            cs_body = ('#!/bin/sh\ncase "$*" in *helm-new*|*staged*) exit 0;; esac\n'
                       'echo "file modified: static/style.css" >&2\nexit 1\n')
        elif new_seal_broken:
            cs_body = ('#!/bin/sh\ncase "$*" in *helm-new*) echo "invalid signature" >&2; exit 1;; esac\n'
                       'exit 0\n')
        else:
            cs_body = '#!/bin/sh\nexit 0\n'
        (shim / 'codesign').write_text(cs_body, encoding='utf-8')
        for n in ('open', 'curl', 'codesign'):
            os.chmod(shim / n, 0o755)
        installed_root = self.tmp / 'installed'
        installed_app = _make_app(installed_root, '1.0.0', 'old')
        staged_root = self.updates / 'staged' / '1.1.0'
        staged_app = _make_app(staged_root, '1.1.0', 'new')
        backup = self.updates / 'backup' / 'Claude Helm.app.1.0.0-ts.bak'
        log = self.updates / 'update.log'
        log.parent.mkdir(parents=True, exist_ok=True)
        result = self.updates / 'last_apply.txt'
        script = self.tmp / 'helper.sh'
        script.write_text(server.UPDATER_SH, encoding='utf-8')
        env = os.environ.copy()
        env['PATH'] = str(shim) + ':' + env.get('PATH', '')
        env['HELM_UPDATER_HEALTH_TRIES'] = health_tries
        swap_tool = ''
        if with_swap:
            swap_tool = str(self.tmp / 'fake-swap')
            Path(swap_tool).write_text(
                '#!/bin/sh\nset -eu\nif [ "$1" = "swap" ]; then\n'
                '  A="$2"; B="$3"; T="${A}.swap.$$"; mv "$A" "$T"; mv "$B" "$A"; mv "$T" "$B"; exit 0\n'
                'fi\nif [ "$1" = "launch" ]; then\n'
                f'  echo "$2" >> "{open_log}"; echo {keeper.pid}; exit 0\n'
                'fi\n'
                'if [ "$1" = "health" ]; then\n'
                '  body="$(curl -fsS "http://127.0.0.1:$2/api/diagnostics" 2>/dev/null)" || exit 1\n'
                '  printf \'%s\' "$body" | grep -Fq "app_version" || exit 1\n'
                '  printf \'%s\' "$body" | grep -Fq "$3" || exit 1\n'
                '  printf \'%s\' "$body" | grep -Fq "$4" || exit 1\n'
                '  exit 0\n'
                'fi\nexit 1\n', encoding='utf-8')
            os.chmod(swap_tool, 0o755)
        args = ['/bin/sh', str(script), '999999', '999998', str(installed_app), str(staged_app),
                str(backup), str(log), str(result), '1.0.0', '1.1.0', str(staged_root), swap_tool,
                '8765', '1' if defer else '0']
        try:
            r = subprocess.run(args, env=env, capture_output=True, text=True, timeout=20)
        finally:
            try:
                keeper.terminate(); keeper.wait(timeout=3)
            except Exception:
                try: keeper.kill()
                except Exception: pass
        txt = result.read_text(encoding='utf-8') if result.exists() else ''
        return r, installed_app, staged_app, backup, txt, open_log

    def test_helper_syntax(self):
        script = self.tmp / 'syntax.sh'
        script.write_text(server.UPDATER_SH, encoding='utf-8')
        r = subprocess.run(['/bin/sh', '-n', str(script)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_helper_success_replaces_and_keeps_backup(self):
        r, app, staged, backup, result, open_log = self._run_helper(curl_mode='ok')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('ok=1', result)
        self.assertIn('rollback=none', result)
        self.assertIn('new', (app / 'Contents' / 'MacOS' / 'ccview-desktop').read_text())
        self.assertTrue(backup.is_dir())
        self.assertIn('old', (backup / 'Contents' / 'MacOS' / 'ccview-desktop').read_text())
        self.assertFalse(staged.exists())
        self.assertIn(str(app), open_log.read_text())

    def test_helper_rolls_back_on_health_failure(self):
        r, app, staged, backup, result, open_log = self._run_helper(curl_mode=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('ok=0', result)
        self.assertIn('health_check_failed', result)
        self.assertIn('rollback=ok', result)
        self.assertIn('old', (app / 'Contents' / 'MacOS' / 'ccview-desktop').read_text())
        self.assertTrue(backup.is_dir())
        self.assertIn('old', (backup / 'Contents' / 'MacOS' / 'ccview-desktop').read_text())
        self.assertIn(str(app), open_log.read_text())

    def test_helper_rolls_back_on_wrong_version_health(self):
        r, app, staged, backup, result, open_log = self._run_helper(
            curl_mode='ok', health_ver='1.0.0')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('health_check_failed', result)
        self.assertIn('rollback=ok', result)
        self.assertIn('old', (app / 'Contents' / 'MacOS' / 'ccview-desktop').read_text())
        self.assertIn('new', (staged / 'Contents' / 'MacOS' / 'ccview-desktop').read_text())

    def test_helper_defer_swaps_without_launch(self):
        r, app, staged, backup, result, open_log = self._run_helper(curl_mode=False, defer=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('ok=1', result)
        self.assertIn('rollback=none', result)
        self.assertIn('new', (app / 'Contents' / 'MacOS' / 'ccview-desktop').read_text())
        self.assertTrue(backup.is_dir())
        self.assertIn('old', (backup / 'Contents' / 'MacOS' / 'ccview-desktop').read_text())
        self.assertFalse(staged.exists())
        self.assertFalse(open_log.exists() and str(app) in open_log.read_text())
        self.assertIn('deferred update: waiting', (self.updates / 'update.log').read_text()
                      if (self.updates / 'update.log').exists() else 'deferred update: waiting')

    def test_helper_updates_when_installed_app_signature_invalid(self):
        # 本机 App 被热修改动过 → 旧 App/备份副本签名失效，仍应完成更新（旧版按身份+内容校验）
        r, app, staged, backup, result, open_log = self._run_helper(curl_mode='ok', seal_broken=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('ok=1', result)
        self.assertIn('rollback=none', result)
        self.assertIn('new', (app / 'Contents' / 'MacOS' / 'ccview-desktop').read_text())
        self.assertTrue(backup.is_dir())
        self.assertIn('old', (backup / 'Contents' / 'MacOS' / 'ccview-desktop').read_text())
        self.assertFalse(staged.exists())
        log = (self.updates / 'update.log').read_text(encoding='utf-8')
        self.assertIn('code signature invalid', log)
        self.assertIn('update success', log)

    def test_helper_rolls_back_when_installed_app_signature_invalid(self):
        r, app, staged, backup, result, open_log = self._run_helper(curl_mode=False, seal_broken=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('health_check_failed', result)
        self.assertIn('rollback=ok', result)
        self.assertIn('old', (app / 'Contents' / 'MacOS' / 'ccview-desktop').read_text())
        self.assertTrue(backup.is_dir())
        self.assertIn('old', (backup / 'Contents' / 'MacOS' / 'ccview-desktop').read_text())

    def test_helper_still_rejects_new_app_bad_signature(self):
        # 放宽只针对旧版；新包签名坏了仍必须拒绝（不换包）
        r, app, staged, backup, result, open_log = self._run_helper(curl_mode='ok', new_seal_broken=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('staged_signature_invalid', result)
        self.assertIn('old', (app / 'Contents' / 'MacOS' / 'ccview-desktop').read_text())
        self.assertFalse(backup.exists())

    def test_helper_refuses_without_atomic_swap_tool(self):
        r, app, staged, backup, result, open_log = self._run_helper(curl_mode='ok', with_swap=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('swap_unavailable', result)
        self.assertIn('old', (app / 'Contents' / 'MacOS' / 'ccview-desktop').read_text())
        self.assertFalse(backup.exists())

    def test_swap_helper_binary_swaps_atomically(self):
        if not shutil.which('swiftc'):
            self.skipTest('swiftc unavailable')
        tool = self.tmp / 'helm-swap'
        r = subprocess.run(['swiftc', '-O', str(REPO / 'macos' / 'helm_swap.swift'), '-o', str(tool)],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        a, b = self.tmp / 'swap-a', self.tmp / 'swap-b'
        a.mkdir(); b.mkdir()
        (a / 'mark').write_text('new'); (b / 'mark').write_text('old')
        r1 = subprocess.run([str(tool), 'swap', str(a), str(b)], capture_output=True, text=True)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertEqual((a / 'mark').read_text(), 'old')
        self.assertEqual((b / 'mark').read_text(), 'new')
        r2 = subprocess.run([str(tool), str(a), str(b)], capture_output=True, text=True)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual((a / 'mark').read_text(), 'new')
        self.assertEqual((b / 'mark').read_text(), 'old')


class RestoreScriptTests(_UpdateBase):
    def test_restore_script_works_with_broken_seal_backup(self):
        # 备份的旧 App 签名坏（本机热修过）：恢复脚本不得依赖 codesign，应凭身份+内容校验完成恢复
        inst_root = self.tmp / 'restore-inst'
        app = _make_app(inst_root, '1.1.0', 'new')
        bak_root = self.tmp / 'restore-bak'
        bak = _make_app(bak_root, '1.0.0', 'old')
        swap = self.tmp / 'restore-swap'
        swap.write_text(
            '#!/bin/sh\nset -eu\nif [ "$1" = "swap" ]; then\n'
            '  A="$2"; B="$3"; T="${A}.swap.$$"; mv "$A" "$T"; mv "$B" "$A"; mv "$T" "$B"; exit 0\n'
            'fi\nexit 1\n', encoding='utf-8')
        os.chmod(swap, 0o755)
        shim = self.tmp / 'restore-shim'
        shim.mkdir(parents=True, exist_ok=True)
        open_log = self.tmp / 'restore-open.log'
        (shim / 'open').write_text(f'#!/bin/sh\necho "$@" >> "{open_log}"\nexit 0\n', encoding='utf-8')
        (shim / 'codesign').write_text('#!/bin/sh\nexit 1\n', encoding='utf-8')  # 永远失败：脚本不该调用它
        for n in ('open', 'codesign'):
            os.chmod(shim / n, 0o755)
        body = server._app_restore_script_text(swap, app, bak, '1.0.0')
        script = self.tmp / 'restore.sh'
        script.write_text(body, encoding='utf-8')
        syn = subprocess.run(['/bin/sh', '-n', str(script)], capture_output=True, text=True)
        self.assertEqual(syn.returncode, 0, syn.stderr)
        env = os.environ.copy()
        env['PATH'] = str(shim) + ':' + env.get('PATH', '')
        r = subprocess.run(['/bin/sh', str(script)], env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('old', (app / 'Contents' / 'MacOS' / 'ccview-desktop').read_text())
        self.assertTrue(bak.is_dir())
        self.assertIn(str(app), open_log.read_text())

    def test_restore_script_refuses_version_mismatch(self):
        inst_root = self.tmp / 'restore-inst2'
        app = _make_app(inst_root, '1.1.0', 'new')
        bak_root = self.tmp / 'restore-bak2'
        bak = _make_app(bak_root, '1.0.0', 'old')
        swap = self.tmp / 'restore-swap2'
        swap.write_text('#!/bin/sh\nexit 1\n', encoding='utf-8')
        os.chmod(swap, 0o755)
        body = server._app_restore_script_text(swap, app, bak, '0.9.0')
        script = self.tmp / 'restore2.sh'
        script.write_text(body, encoding='utf-8')
        r = subprocess.run(['/bin/sh', str(script)], capture_output=True, text=True, timeout=20)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('new', (app / 'Contents' / 'MacOS' / 'ccview-desktop').read_text())


class AppSignatureStatusTests(_UpdateBase):
    def _shim(self, rc):
        shim = self.tmp / 'sigshim'
        shim.mkdir(parents=True, exist_ok=True)
        (shim / 'codesign').write_text(
            f'#!/bin/sh\necho "file modified: static/style.css" >&2\nexit {rc}\n', encoding='utf-8')
        os.chmod(shim / 'codesign', 0o755)
        return shim

    def test_signature_invalid_detected(self):
        shim = self._shim(1)
        with mock.patch.dict(os.environ, {'PATH': str(shim) + ':' + os.environ.get('PATH', '')}):
            st = server._app_signature_status(force=True)
        self.assertFalse(st['ok'])
        self.assertTrue(st['checked'])
        self.assertIn('file modified', st['error'])

    def test_signature_valid_reports_ok(self):
        shim = self._shim(0)
        with mock.patch.dict(os.environ, {'PATH': str(shim) + ':' + os.environ.get('PATH', '')}):
            st = server._app_signature_status(force=True)
        self.assertTrue(st['ok'])
        self.assertEqual(st['error'], '')

    def test_version_state_surfaces_broken_signature_without_blocking_update(self):
        with mock.patch.object(server, '_app_signature_status',
                               return_value={'ok': False, 'error': 'sealed resource invalid', 'checked': True}):
            with mock.patch.object(server, '_app_http_get', side_effect=_http_mock(_release_payload('1.1.0'))):
                st = server._app_version_state(force=True)
        self.assertIs(st['signature_ok'], False)
        self.assertEqual(st['signature_error'], 'sealed resource invalid')
        # 签名坏只是提示，不阻断自动更新（can_install 与签名无关）
        self.assertTrue(st['can_install'])


class OriginValidationTests(unittest.TestCase):
    class _H:
        def __init__(self, host, origin=None):
            self.headers = {'Host': host}
            if origin is not None:
                self.headers['Origin'] = origin

    def test_loopback_same_origin_allowed(self):
        self.assertTrue(server._origin_ok(self._H('127.0.0.1:8765', 'http://127.0.0.1:8765')))
        self.assertTrue(server._origin_ok(self._H('127.0.0.1:8765')))
        self.assertTrue(server._origin_ok(self._H('localhost:8765', 'http://localhost:8765')))

    def test_spoofed_host_and_origin_rejected(self):
        self.assertFalse(server._origin_ok(self._H('127.0.0.1.evil.com:8765', 'http://127.0.0.1.evil.com:8765')))
        self.assertFalse(server._origin_ok(self._H('127.0.0.1:8765', 'http://127.0.0.1.evil.com:8765')))
        self.assertFalse(server._origin_ok(self._H('127.0.0.1:8765', 'http://127.0.0.1:9999')))
        self.assertFalse(server._origin_ok(self._H('127.0.0.1:8765', 'http://evil.com')))
        self.assertFalse(server._origin_ok(self._H('evil.com:8765')))
        self.assertFalse(server._origin_ok(self._H('127.0.0.1:8765', 'null')))


class AppVersionHttpTests(unittest.TestCase):
    def _free_port(self):
        s = socket.socket()
        s.bind(('127.0.0.1', 0))
        p = s.getsockname()[1]
        s.close()
        return p

    def test_http_app_version_route_uses_release_api(self):
        tmp = Path(tempfile.mkdtemp(prefix='helm-upd-http-'))
        payload = _release_payload('1.1.0', digest=True, checksum_assets=False)
        api_hits = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                api_hits.append(self.path)
                body = json.dumps(payload).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = ThreadingHTTPServer(('127.0.0.1', 0), H)
        api_port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        app = _make_app(tmp / 'installed', '1.0.0', 'old')
        port = self._free_port()
        env = os.environ.copy()
        for k in ('http_proxy', 'https_proxy', 'all_proxy', 'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY'):
            env.pop(k, None)
        env.pop('CLAUDE_HELM_PROXY_PORT', None)
        env['HOME'] = str(tmp)
        env['NO_PROXY'] = '127.0.0.1,localhost'
        env['CCVIEW_NO_OPEN'] = '1'
        env['CLAUDE_HELM_PROXY_PORT'] = str(self._free_port())
        env['CLAUDE_HELM_RELEASE_API_URL'] = f'http://127.0.0.1:{api_port}/releases/latest'
        env['CLAUDE_HELM_ALLOW_LOCAL_UPDATE_URL'] = '1'
        env['CLAUDE_HELM_APP_VERSION'] = '1.0.0'
        env['CLAUDE_HELM_APP_BUNDLE'] = str(app)
        env['CLAUDE_HELM_APP_PID'] = '999999'
        log = open(tmp / 'server.log', 'ab')
        proc = subprocess.Popen([sys.executable, '-I', str(REPO / 'server.py'), '--port', str(port)],
                                env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.time() + 12
            data = None
            while time.time() < deadline:
                try:
                    with _OPENER.open(f'http://127.0.0.1:{port}/api/app/version?force=1', timeout=3) as r:
                        data = json.loads(r.read().decode('utf-8'))
                    break
                except Exception:
                    time.sleep(0.15)
            self.assertIsNotNone(data, 'server did not start')
            self.assertEqual(data.get('current_version'), '1.0.0')
            self.assertEqual(data.get('latest_version'), '1.1.0')
            self.assertTrue(data.get('has_update'))
            self.assertEqual(data.get('mode'), 'source')
            self.assertFalse(data.get('can_install'))
            self.assertTrue(api_hits)
            # 非法路由/方法保护：GET 更新状态可用
            with _OPENER.open(f'http://127.0.0.1:{port}/api/app/update/status', timeout=3) as r:
                st = json.loads(r.read().decode('utf-8'))
            self.assertEqual(st.get('phase'), 'idle')
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
            srv.shutdown()
            srv.server_close()
            log.close()
            shutil.rmtree(tmp, ignore_errors=True)


class HttpProxyFallbackTests(unittest.TestCase):
    def test_http_get_retries_direct_on_rate_limit(self):
        import urllib.error
        calls = []
        url = 'https://api.github.com/repos/Li-start363/claude-helm/releases/latest'

        def fake_open(req, timeout=8, direct=False):
            calls.append((req.full_url, direct))
            if not direct:
                body = io.BytesIO(b'{"message":"API rate limit exceeded"}')
                raise urllib.error.HTTPError(req.full_url, 403, 'Forbidden', {}, body)
            return _FakeResp(b'{"ok": true}')

        with mock.patch.object(server, '_app_open_url', side_effect=fake_open):
            data = server._app_http_get(url, timeout=3)
        self.assertEqual(data, b'{"ok": true}')
        self.assertEqual(calls, [(url, False), (url, True)])

    def test_http_get_does_not_retry_direct_on_404(self):
        import urllib.error
        calls = []

        def fake_open(req, timeout=8, direct=False):
            calls.append(direct)
            raise urllib.error.HTTPError(req.full_url, 404, 'Not Found', {}, io.BytesIO(b'nope'))

        with mock.patch.object(server, '_app_open_url', side_effect=fake_open):
            with self.assertRaises(urllib.error.HTTPError):
                server._app_http_get('https://api.github.com/x', timeout=3)
        self.assertEqual(calls, [False])

    def test_http_get_retries_once_after_timeout(self):
        calls = []

        def fake_open(req, timeout=8, direct=False):
            calls.append(timeout)
            if len(calls) == 1:
                raise TimeoutError('请求超时')
            return _FakeResp(b'ok')

        with mock.patch.object(server, '_app_open_url', side_effect=fake_open), \
                mock.patch('time.sleep', return_value=None) as sl:
            data = server._app_http_get('https://api.github.com/repos/Li-start363/claude-helm/releases/latest')
        self.assertEqual(data, b'ok')
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], server.APP_HTTP_TIMEOUT)
        self.assertTrue(sl.called)

    def test_http_get_gives_up_after_last_retry(self):
        calls = []

        def fake_open(req, timeout=8, direct=False):
            calls.append(1)
            raise OSError('network unreachable')

        with mock.patch.object(server, '_app_open_url', side_effect=fake_open), \
                mock.patch('time.sleep', return_value=None):
            with self.assertRaises(OSError):
                server._app_http_get('https://api.github.com/x')
        self.assertEqual(len(calls), server.APP_HTTP_ATTEMPTS)

    def test_app_open_url_direct_disables_system_proxy(self):
        seen = []

        def fake_build(*handlers):
            seen.extend(handlers)

            class _Op:
                def open(self, req, timeout=None):
                    return _FakeResp(b'')
            return _Op()

        import urllib.request
        with mock.patch.object(urllib.request, 'build_opener', side_effect=fake_build):
            server._app_open_url(urllib.request.Request('https://api.github.com/x'), direct=True)
        self.assertTrue(any(isinstance(h, urllib.request.ProxyHandler) for h in seen))


if __name__ == '__main__':
    unittest.main(verbosity=2)
