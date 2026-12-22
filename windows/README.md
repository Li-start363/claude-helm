# Claude Helm Windows 版（预览，x64）

Windows 版由两部分组成，均在 **Linux x86_64 + Wine** 上交叉构建，不需要 Windows 开发机：

| 文件 | 说明 |
| --- | --- |
| `Claude Helm.exe` | WinForms + WebView2 外壳；拉起 `ccview-server.exe`、等 `/api/diagnostics` 本实例 token 就绪后在 WebView2 打开 `http://127.0.0.1:8765` |
| `ccview-server.exe` | PyInstaller 单文件服务（`server.py` + `static/` + `vendor/` + `VERSION` + 发布公钥） |
| `VERSION` | 版本号 |

## 构建

前提（一次）：

1. `apt install wine64 xvfb`（Wine 9；二进制在 `/usr/lib/wine/wine64`）
2. 官方 .NET SDK 8（含 `Microsoft.NET.Sdk.WindowsDesktop`，Ubuntu 自带包缺它）：
   `curl -fsSL https://dot.net/v1/dotnet-install.sh | bash -s -- --channel 8.0 --install-dir ~/dotnet`
3. Wine 前缀里装 Windows Python 3.12 embeddable + pip + `pyinstaller certifi` 到 `C:\Python312`
   （embedable zip 即可；python.org 的 `python-3.x-amd64.exe` 安装器是 32 位引导，纯 wine64 装不上）

然后：

```bash
PATH=~/dotnet:$PATH WINEPREFIX=~/wineprefix bash windows/build_windows.sh
```

产出 `build/windows/ClaudeHelm-<版本>-win-x64/` 与同名 `.zip`。

## 已做的跨平台适配（server.py）

- `fcntl` / `pty` / `termios` 改为可选导入；原生终端窗口在 Windows 返回明确错误（需另做 ConPTY）
- `_pid_alive` 用 `OpenProcess` + `GetExitCodeProcess`（Windows 上 `os.kill(pid, 0)` 会直接杀进程）
- `_proc_terminate` 在 Windows 走 `taskkill /T /F`（`.cmd` 包装的 CLI 需要连进程树结束）
- CLI 查找补 `%USERPROFILE%\.local\bin\claude.exe` / `claude.cmd`、`%APPDATA%\npm\claude.cmd` 等
- 静态文件目录越界校验改用 `Path.is_relative_to`（原 `'/'` 前缀在 Windows 反斜杠下恒 403）
- 项目记忆目录 key 改为逐字符替换（Windows `C:\Users\x` → `C--Users-x`，与 Claude Code 一致）
- 子进程加 `CREATE_NO_WINDOW`；初始化引导 Windows 走 npm 或 PowerShell 安装脚本
- 外部 CLI 进程的关闭/中断/替换：Windows 上拒绝并说明原因（无法按 `ps` 口径复核启动时间）

## 尚未验证 / 限制

- 未在真实 Windows 上运行过外壳（Wine 跑不了 .NET 8 单文件 + WebView2）；服务端 `ccview-server.exe` 已在 Wine 下实测：静态页、诊断、路由、任务、MCP、记忆、会话新建/发送/中断/关闭（用模拟 CLI）均通过。
- 原生终端窗口不可用；外部窗口的关闭/中断/替换不可用（外部窗口可只读查看）；跨会话 UDS 消息不可用。
- 应用内自动更新仅 macOS。

## 发布（独立通道）

Windows 版**不要**复用 macOS 的 `v<版本>` tag，也不要标为 Latest：

```bash
gh release create windows-v<版本> build/windows/Claude-Helm-<版本>-win-x64.zip \
  --prerelease --title "Claude Helm Windows v<版本>（预览版）" --notes-file <说明.md>
```

- macOS App 的更新检查读取 `releases/latest`（只取正式版）→ 独立的 `windows-v*` Pre-release 不会影响 macOS 更新，也不会被当成 macOS 安装包。
- Windows 端 `/api/app/version` 不请求 GitHub 发布接口，应用内更新入口直接关闭并指向 Windows 发布页（`releases?q=windows-v`）→ 不会连到 macOS 的更新包。

## 备选：GitHub Actions 原生 Windows 构建

`.github/workflows/windows-build.yml` 在 `windows-latest` 上构建同样的 zip（手动触发 `workflow_dispatch` 或推 `windows-v*` tag）；L40/Wine 不可用时用它出包。
