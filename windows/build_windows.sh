#!/bin/bash
# 在 Linux（x86_64）+ Wine 上交叉构建 Claude Helm Windows 版。
# 依赖：
#   - wine64（Ubuntu: apt install wine64；二进制通常在 /usr/lib/wine/wine64）
#   - script（util-linux；Wine 下跑 PyInstaller 必须套伪终端，否则 Python 会报 init_sys_streams）
#   - .NET SDK 8（官方安装包，需带 WindowsDesktop SDK，可交叉编译 WinForms/WebView2）
#   - Wine 前缀 C:\Python312 里有 Windows Python 3.12 embeddable + pip + pyinstaller + certifi
# 用法：WINEPREFIX=/path/to/prefix bash windows/build_windows.sh
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
WINE64="${WINE64:-/usr/lib/wine/wine64}"
export WINEPREFIX="${WINEPREFIX:-$HOME/.wine-helm}"
export WINEDEBUG="${WINEDEBUG:--all}"
VER="$(tr -d '[:space:]' < "$REPO/VERSION")"
BUILD_SRC="$WINEPREFIX/drive_c/helm-build/src"
OUT="$REPO/build/windows"
PKG="$OUT/ClaudeHelm-$VER-win-x64"

rm -rf "$BUILD_SRC" "$PKG"
mkdir -p "$BUILD_SRC" "$PKG"
cp "$REPO/server.py" "$REPO/VERSION" "$REPO/RELEASE_PUBKEY.pem" "$BUILD_SRC/"
cp -r "$REPO/static" "$REPO/vendor" "$BUILD_SRC/"
mkdir -p "$BUILD_SRC/dist" "$BUILD_SRC/work"

# 1) 服务端 ccview-server.exe（Windows x64，单文件）
CMD="$WINE64 C:/Python312/python.exe -m PyInstaller --noconfirm --clean --onefile --name ccview-server --distpath C:/helm-build/src/dist --workpath C:/helm-build/src/work --specpath C:/helm-build/src --add-data 'C:/helm-build/src/static;static' --add-data 'C:/helm-build/src/vendor;vendor' --add-data 'C:/helm-build/src/VERSION;.' --add-data 'C:/helm-build/src/RELEASE_PUBKEY.pem;.' --hidden-import certifi --collect-data certifi --hidden-import win_bridge --collect-all winpty C:/helm-build/src/server.py"
script -qec "$CMD" "$OUT/pyinstaller.log" >/dev/null 2>&1 || { echo "PyInstaller 构建失败，见 $OUT/pyinstaller.log"; exit 1; }
[ -s "$BUILD_SRC/dist/ccview-server.exe" ] || { echo "缺少 ccview-server.exe"; exit 1; }
cp "$BUILD_SRC/dist/ccview-server.exe" "$PKG/ccview-server.exe"
cp "$REPO/VERSION" "$PKG/VERSION"

# 2) 外壳 Claude Helm.exe（WinForms + WebView2，Windows 自包含单文件）
( cd "$REPO/windows" && dotnet publish HelmShell.csproj -c Release -r win-x64 --self-contained true -o "$PKG" )
rm -f "$PKG"/*.pdb "$PKG"/Microsoft.Web.WebView2*.xml

# 3) 打包 zip
( cd "$OUT" && python3 -m zipfile -c "Claude-Helm-$VER-win-x64.zip" "ClaudeHelm-$VER-win-x64" )
echo "OK: $PKG"
ls -l "$PKG"
