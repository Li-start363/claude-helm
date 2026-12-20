#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""构建 Claude Helm macOS App 与 DMG，生成 SHA-256 校验文件，可选发布 GitHub Release。

用法：
  python3 scripts/build_release.py [版本号] [--publish] [--notes-file FILE]

示例：
  python3 scripts/build_release.py 1.1.0
  python3 scripts/build_release.py 1.1.0 --publish --notes-file CHANGELOG.md

输出：
  dist/Claude-Helm-<版本>-<arch>.dmg
  dist/SHA256SUMS.txt          （App 自动更新会读取该资产做 SHA-256 校验）
  dist/SHA256SUMS.txt.sig      （用发布私钥签名的 SHA256SUMS.txt；App 用内置公钥验签）

发布私钥默认在 ~/.config/claude-helm-release-signing-key.pem（可用环境变量
CLAUDE_HELM_RELEASE_KEY 指定）；公钥固定在仓库 RELEASE_PUBKEY.pem 并打包进 App。
App 更新检测读取 GitHub Releases `latest` 的 tag 作为最新版本；
上传 Release 资产（DMG + SHA256SUMS.txt + SHA256SUMS.txt.sig）后，旧版本即可检测到升级。
"""
import argparse
import hashlib
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DIST = REPO / 'dist'
BUILD = REPO / 'build' / 'release'
APP_REPO = 'Li-start363/claude-helm'
PUBKEY_FILE = REPO / 'RELEASE_PUBKEY.pem'
DEFAULT_KEY = Path.home() / '.config' / 'claude-helm-release-signing-key.pem'


def run(cmd, cwd=None, check=True, capture=False, env=None):
    print('$', ' '.join(str(x) for x in cmd), flush=True)
    r = subprocess.run([str(x) for x in cmd], cwd=str(cwd or REPO), env=env,
                       capture_output=capture, text=True)
    if check and r.returncode != 0:
        if capture:
            sys.stderr.write((r.stdout or '') + (r.stderr or ''))
        raise SystemExit(f'命令失败（退出码 {r.returncode}）：{" ".join(str(x) for x in cmd)}')
    return r


def arch_name():
    m = (platform.machine() or '').lower()
    if m in ('arm64', 'aarch64'):
        return 'arm64'
    if m in ('x86_64', 'amd64'):
        return 'x86_64'
    raise SystemExit(f'不支持的 CPU 架构：{m}')


def read_version():
    try:
        return (REPO / 'VERSION').read_text(encoding='utf-8').strip().split()[0]
    except Exception:
        return '1.0.0'


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def build_app(version, arch, out_app):
    if out_app.exists():
        shutil.rmtree(out_app)
    contents = out_app / 'Contents'
    macos_dir = contents / 'MacOS'
    res_dir = contents / 'Resources'
    server_dir = res_dir / 'server'
    macos_dir.mkdir(parents=True, exist_ok=True)
    res_dir.mkdir(parents=True, exist_ok=True)

    # 1) PyInstaller onedir：server.py + static + vendor + VERSION
    py_work = BUILD / 'pyinstaller'
    py_dist = BUILD / 'pydist'
    if py_dist.exists():
        shutil.rmtree(py_dist)
    py_work.mkdir(parents=True, exist_ok=True)
    run([
        sys.executable, '-m', 'PyInstaller',
        '--noconfirm', '--clean', '--onedir',
        '--name', 'ccview-server',
        '--distpath', py_dist,
        '--workpath', py_work / 'work',
        '--specpath', py_work,
        '--add-data', f'{REPO / "static"}{os.pathsep}static',
        '--add-data', f'{REPO / "vendor"}{os.pathsep}vendor',
        '--add-data', f'{REPO / "VERSION"}{os.pathsep}.',
        '--add-data', f'{PUBKEY_FILE}{os.pathsep}.',
        '--hidden-import', 'certifi',
        '--collect-data', 'certifi',
        str(REPO / 'server.py'),
    ])
    built_server = py_dist / 'ccview-server'
    if not (built_server / 'ccview-server').is_file():
        raise SystemExit('PyInstaller 产物缺少 ccview-server')
    shutil.copytree(built_server, server_dir)

    target = f'{arch}-apple-macos11.0'
    # 2) Swift 原生壳（显式目标 macOS 11，避免默认编成构建机新系统版本）
    swift_bin = macos_dir / 'ccview-desktop'
    run(['swiftc', '-target', target, '-O', '-framework', 'Cocoa', '-framework', 'WebKit',
         str(REPO / 'macos' / 'desktop.swift'), '-o', str(swift_bin)])

    # 2b) 原子交换 / 精确启动小工具（更新器使用）
    swap_src = REPO / 'macos' / 'helm_swap.swift'
    if not swap_src.is_file():
        raise SystemExit('缺少 macos/helm_swap.swift')
    swap_bin = macos_dir / 'helm-swap'
    run(['swiftc', '-target', target, '-O', str(swap_src), '-o', str(swap_bin)])

    # 3) Info.plist
    plist = {
        'CFBundleDisplayName': 'Claude Helm',
        'CFBundleExecutable': 'ccview-desktop',
        'CFBundleIconFile': 'AppIcon.icns',
        'CFBundleIdentifier': 'com.li-start363.claude-helm',
        'CFBundleInfoDictionaryVersion': '6.0',
        'CFBundleName': 'Claude Helm',
        'CFBundlePackageType': 'APPL',
        'CFBundleShortVersionString': version,
        'CFBundleVersion': version,
        'LSApplicationCategoryType': 'public.app-category.developer-tools',
        'LSMinimumSystemVersion': '11.0',
        'NSAppTransportSecurity': {'NSAllowsLocalNetworking': True},
        'NSHighResolutionCapable': True,
        'NSPrincipalClass': 'NSApplication',
    }
    with open(contents / 'Info.plist', 'wb') as f:
        plistlib.dump(plist, f)
    (contents / 'PkgInfo').write_text('APPL????', encoding='utf-8')

    # 4) 图标
    icon = REPO / 'macos' / 'AppIcon.icns'
    if icon.is_file():
        shutil.copy2(icon, res_dir / 'AppIcon.icns')
    elif Path('/Applications/Claude Helm.app/Contents/Resources/AppIcon.icns').is_file():
        shutil.copy2('/Applications/Claude Helm.app/Contents/Resources/AppIcon.icns',
                     res_dir / 'AppIcon.icns')

    # 5) ad-hoc 签名 + 严格校验
    run(['codesign', '--force', '--deep', '--sign', '-', str(out_app)])
    run(['codesign', '--verify', '--deep', '--strict', str(out_app)])
    return out_app


def sign_checksum(checksum_path, require=False):
    key = Path(os.environ.get('CLAUDE_HELM_RELEASE_KEY') or DEFAULT_KEY).expanduser()
    if not key.is_file():
        msg = f'未找到发布签名私钥：{key}（可用 CLAUDE_HELM_RELEASE_KEY 指定）；无法生成 SHA256SUMS.txt.sig'
        if require:
            raise SystemExit(msg)
        print('⚠ ' + msg)
        return None
    if not PUBKEY_FILE.is_file():
        raise SystemExit(f'缺少仓库公钥文件：{PUBKEY_FILE}')
    if not Path('/usr/bin/openssl').is_file():
        raise SystemExit('缺少 /usr/bin/openssl')
    derived = run(['/usr/bin/openssl', 'rsa', '-in', str(key), '-pubout'],
                  capture=True, check=False)
    # run() with check=False still returns; validate
    if derived.returncode != 0:
        raise SystemExit('读取发布私钥失败：' + ((derived.stderr or derived.stdout or '').strip()[:200]))
    if derived.stdout.strip() != PUBKEY_FILE.read_text(encoding='utf-8').strip():
        raise SystemExit('发布私钥与仓库 RELEASE_PUBKEY.pem 不匹配；拒绝签名（请核对密钥）')
    sig = checksum_path.with_name(checksum_path.name + '.sig')
    if sig.exists():
        sig.unlink()
    run(['/usr/bin/openssl', 'dgst', '-sha256', '-sign', str(key), '-out', str(sig), str(checksum_path)])
    v = run(['/usr/bin/openssl', 'dgst', '-sha256', '-verify', str(PUBKEY_FILE),
             '-signature', str(sig), str(checksum_path)], capture=True, check=False)
    if v.returncode != 0 or 'Verified OK' not in ((v.stdout or '') + (v.stderr or '')):
        raise SystemExit('签名自检失败：' + ((v.stdout or '') + (v.stderr or '')).strip()[:200])
    print(f'   SHA256SUMS.txt.sig: {sig}')
    return sig


def build_dmg(version, arch, app, out_dmg):
    stage = BUILD / 'dmg-stage'
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    run(['ditto', str(app), str(stage / 'Claude Helm.app')])
    os.symlink('/Applications', stage / 'Applications')
    (stage / '安装说明.txt').write_text(
        f'Claude Helm v{version}（macOS {arch} · 原生桌面窗口）\n\n'
        '安装：把「Claude Helm.app」拖到 Applications 文件夹。\n'
        '首次打开：若系统提示“无法验证开发者”，请右键 App → 打开，或到 系统设置 → 隐私与安全性 中允许。\n\n'
        '双击后会在原生桌面窗口中打开界面，并自动启动内置本地服务（127.0.0.1:8765）。\n'
        '关闭窗口不会退出：App 留在 Dock 后台继续运行（内置 8787 路由代理、定时任务调度继续工作），'
        '点 Dock 图标或菜单「窗口 → 打开主窗口（⌘0）」重新打开。\n'
        '真正退出请用 ⌘Q 或菜单「退出 Claude Helm」——退出后内置服务停止，双层路由与定时任务不再工作。\n\n'
        '自动更新：在 App 的「Contact me」页查看 Claude Helm 版本并一键更新；更新只替换 App，'
        '配置、会话与历史记录不受影响。\n\n'
        '运行要求：\n'
        f'- macOS 11+（{arch}）\n'
        '- 已安装并登录 Claude Code CLI（默认 ~/.local/bin/claude 或 PATH 中）\n'
        '- Python 服务与运行时已打包进 App，无需单独安装；模型 API 使用你自己的配置\n',
        encoding='utf-8')
    if out_dmg.exists():
        out_dmg.unlink()
    run(['hdiutil', 'create', '-volname', 'Claude Helm', '-srcfolder', str(stage),
         '-ov', '-format', 'UDZO', str(out_dmg)])
    return out_dmg


def _publish_precheck():
    if not shutil.which('gh'):
        raise SystemExit('未找到 gh CLI；已取消 --publish（未提交/未推送）')
    branch = run(['git', 'rev-parse', '--abbrev-ref', 'HEAD'], capture=True).stdout.strip()
    if branch != 'main':
        raise SystemExit(f'--publish 只允许在 main 分支执行（当前分支：{branch}）')
    key = Path(os.environ.get('CLAUDE_HELM_RELEASE_KEY') or DEFAULT_KEY).expanduser()
    if not key.is_file():
        raise SystemExit(f'未找到发布签名私钥：{key}（可用 CLAUDE_HELM_RELEASE_KEY 指定）')
    raw_status = run(['git', 'status', '--porcelain'], capture=True).stdout
    st = [line for line in raw_status.splitlines() if line.strip()]
    allowed = {'VERSION'}
    dirty = []
    for line in st:
        path = line[3:].strip()
        if path.startswith('"') and path.endswith('"'):
            path = path[1:-1]
        if path not in allowed:
            dirty.append(path)
    if dirty:
        raise SystemExit('工作区存在未提交改动，请先提交后再发布：' + ', '.join(dirty))
    return raw_status


def publish_release(version, dmg, checksum_file, sig_file, notes_file=None, prechecked_status=None):
    if not shutil.which('gh'):
        raise SystemExit('未找到 gh CLI；已取消 --publish（未提交/未推送）')
    if not sig_file or not Path(sig_file).is_file():
        raise SystemExit('缺少 SHA256SUMS.txt.sig，已取消 --publish')
    branch = run(['git', 'rev-parse', '--abbrev-ref', 'HEAD'], capture=True).stdout.strip()
    if branch != 'main':
        raise SystemExit(f'--publish 只允许在 main 分支执行（当前分支：{branch}）')
    raw_status = run(['git', 'status', '--porcelain'], capture=True).stdout
    st = [line for line in raw_status.splitlines() if line.strip()]
    allowed = {'VERSION'}
    dirty = []
    for line in st:
        path = line[3:].strip()
        if path.startswith('"') and path.endswith('"'):
            path = path[1:-1]
        if path not in allowed:
            dirty.append(path)
    if dirty:
        raise SystemExit('工作区存在未提交改动，请先提交后再发布：' + ', '.join(dirty))
    tag = f'v{version}'
    exists = run(['git', 'tag', '-l', tag], capture=True).stdout.strip()
    if exists:
        tag_commit = run(['git', 'rev-list', '-n', '1', tag], capture=True).stdout.strip()
        head_commit = run(['git', 'rev-parse', 'HEAD'], capture=True).stdout.strip()
        version_dirty = any(line[3:].strip() == 'VERSION' for line in st)
        if version_dirty or tag_commit != head_commit:
            raise SystemExit(f'标签 {tag} 已存在（指向 {tag_commit[:12]}）；当前 HEAD {head_commit[:12]}，VERSION改动={version_dirty}；拒绝在提交前修改发布状态')
        print(f'已存在标签 {tag} 且指向当前 HEAD，跳过创建')
    if st:
        run(['git', 'add', 'VERSION'])
        run(['git', 'commit', '-m', f'chore(release): v{version}'])
    if not exists:
        run(['git', 'tag', '-a', tag, '-m', f'Claude Helm {tag}'])
    run(['git', 'push', 'origin', 'main'])
    run(['git', 'push', 'origin', f'refs/tags/{tag}'])

    cmd = ['gh', 'release', 'create', tag, str(dmg), str(checksum_file), str(sig_file),
           '--repo', APP_REPO, '--title', f'Claude Helm v{version}']
    if notes_file:
        cmd += ['--notes-file', str(notes_file)]
    else:
        cmd += ['--generate-notes']
    run(cmd)


def main():
    ap = argparse.ArgumentParser(description='Build Claude Helm macOS app/DMG and optionally publish a GitHub Release')
    ap.add_argument('version', nargs='?', default=read_version())
    ap.add_argument('--publish', action='store_true', help='提交 VERSION、打 tag、推送并创建 GitHub Release')
    ap.add_argument('--notes-file', default='', help='Release notes 文件路径（默认 --generate-notes）')
    ap.add_argument('--skip-checks', action='store_true', help='跳过构建前 py_compile 检查')
    ap.add_argument('--skip-tests', action='store_true', help='跳过构建前全量回归测试')
    a = ap.parse_args()

    if sys.platform != 'darwin':
        raise SystemExit('只能在 macOS 上构建 Claude Helm App')
    version = str(a.version).strip().lstrip('vV')
    if not re.fullmatch(r'\d+\.\d+\.\d+', version):
        raise SystemExit(f'版本号必须是 X.Y.Z：{a.version}')
    arch = arch_name()
    for tool in ('swiftc', 'codesign', 'hdiutil', 'ditto'):
        if not shutil.which(tool):
            raise SystemExit(f'缺少构建工具：{tool}')
    if not a.skip_checks:
        run([sys.executable, '-m', 'py_compile', str(REPO / 'server.py')])
    if not a.skip_tests:
        tests = sorted((REPO / 'tests').glob('test_*.py'))
        if not tests:
            raise SystemExit('没有找到 tests/test_*.py')
        for f in tests:
            run([sys.executable, '-I', str(f)])

    if a.publish:
        _publish_precheck()
    DIST.mkdir(parents=True, exist_ok=True)
    BUILD.mkdir(parents=True, exist_ok=True)
    (REPO / 'VERSION').write_text(version + '\n', encoding='utf-8')

    app = build_app(version, arch, BUILD / 'app' / 'Claude Helm.app')
    dmg_name = f'Claude-Helm-{version}-{arch}.dmg'
    dmg = DIST / dmg_name
    build_dmg(version, arch, app, dmg)
    sha = sha256_file(dmg)
    checksum = DIST / 'SHA256SUMS.txt'
    # 仅写入本次实际构建并重新计算摘要的产物；不继承历史乱入条目
    checksum.write_text(f'{sha}  {dmg_name}\n', encoding='utf-8')
    sig = sign_checksum(checksum, require=a.publish)
    print(f'\n✅ 构建完成')
    print(f'   App:     {app}')
    print(f'   DMG:     {dmg}（{dmg.stat().st_size} B）')
    print(f'   SHA-256: {sha}')
    print(f'   校验文件: {checksum}')
    if sig:
        print(f'   签名文件: {sig}')
    if a.publish:
        publish_release(version, dmg, checksum, sig, a.notes_file or None)
    else:
        print('\n下一步发布（GitHub Release）：')
        print(f'  1) 更新 VERSION/README/CHANGELOG 并提交推送')
        print(f'  2) python3 scripts/build_release.py {version} --publish')


if __name__ == '__main__':
    main()
