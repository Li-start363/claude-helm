# Claude Helm

[中文](README.md) | [English](README.en.md)

![Claude Helm 总览](docs/screenshots/01-总览-白玉.png)

![Claude Helm 会话窗格](docs/screenshots/02-会话-CLI复刻-白玉.png)

> 轻巧的 Claude Code CLI 本机可视化工作台：多窗口巡视、会话接续/压缩、模型路由、定时任务、MCP 与记忆 / Skills，都收在一个本地窗口里。

Claude Helm 跑在你自己电脑上（`http://127.0.0.1:8765`；macOS App 原生窗口，浏览器打开同地址也可以）。它不替代 Claude Code CLI——直接读写你本机已有的 `~/.claude` 会话与配置：一屏看所有窗口在干什么，直接给窗口发消息，一键接续或压缩上下文，也能把请求分给「决策层 / 执行层」两个模型。

- **纯本机**：只监听 `127.0.0.1`，不上传数据、不需要账号，页面无 CDN 依赖。
- **用自己的 API**：沿用你的供应商配置 / API Key，可在「直通」里管理，也能只读导入 CC Switch。
- **不改你的 CLI**：写入前自动快照；不改全局 `CLAUDE.md`，不自动安装 hooks。

## 核心亮点

1. **上下文管理**：每个窗口的上下文用量进度条 + 百分比，≥80% 亮红色 `!`；卡片内联「新窗接续 / 清理后接续」生成接续提示词，或对视图内窗口直接跑原生 `/compact`。子代理与后台任务挂在同一张窗口卡上。
2. **多窗口一屏调配**：左栏看全部 Claude Code 窗口的状态、模型与钩子注入；在任意目标窗口发消息（视图内走 stdin，外部终端走定向 UDS，不广播），忙时排队、空闲投递、Esc 收回。
3. **定时任务 / 记忆 / Skills / MCP 全可视化**：一次性、每日、每周任务直接选时间自动生成 cron，到点发到指定窗口，可注入「自动任务推进守则」；MCP 推荐目录一键添加；记忆与 Skills 可浏览、可一键「精简优化」（确认后才改，写前全量快照）。
4. **输入框：鼠标点哪改哪**：点任意字符定位光标、拖选/双击选词、粘贴图片随消息发送；Enter 发送、Shift+Enter 换行、↑/↓ 历史、Esc 撤回。

当前版本：**v1.3.8**（原生终端信任页自动确认修复：方向键与回车拆两次写入，见 [CHANGELOG.md](CHANGELOG.md)）。

## 界面截图

演示数据（`demo-*`），无真实用户信息；顶部为总览与会话窗格，其余四张：

![会话窗格（墨夜主题）](docs/screenshots/03-会话-墨夜主题.png)
*会话窗格：墨夜主题*

![双层路由三步向导](docs/screenshots/04-双层路由-三步向导.png)
*路由 → 双层路由：三步向导*

![定时任务时间选择器](docs/screenshots/05-定时任务-时间选择器.png)
*定时任务：时间范围 / 频率选择器*

![Contact me](docs/screenshots/06-Contact-作者与反馈.png)
*Contact me 作者页*

## 下载安装（macOS Apple Silicon）

1. 到 [Releases](https://github.com/Li-start363/claude-helm/releases/tag/v1.3.7) 下载 `Claude-Helm-1.3.7-arm64.dmg`，打开把「Claude Helm.app」拖进 `Applications`。
2. 首次打开若提示「无法验证开发者」，右键 App → 打开（或到 系统设置 → 隐私与安全性 允许）；ad-hoc 签名，未公证。
3. 双击 App 即启动内置服务并打开原生窗口（已内置 Python；需本机已安装并登录 Claude Code CLI）。

> 仅 Apple Silicon（arm64）；Intel Mac 请从源码运行（Python 3.9+）。

## Windows（预览版，x64）

- 产物：`Claude Helm.exe`（WinForms + WebView2 外壳）+ `ccview-server.exe`（PyInstaller 单文件服务）+ `VERSION`；解压压缩包后双击 `Claude Helm.exe`（需系统自带/已装 Microsoft Edge WebView2 Runtime，Win10/11 一般已具备）。
- 构建：在 Linux x86_64 + Wine 上交叉构建，见 `windows/build_windows.sh` 与 `windows/README.md`（不需要 Windows 机器）。
- 独立发布通道：GitHub Release 用独立 tag `windows-v<版本>` 且标为 **Pre-release**（不占 macOS 的 `v<版本>`、不进 `releases/latest`）；Windows 端不查询/不支持应用内自动更新，与 macOS 更新通道完全分开。
- 当前限制：原生终端窗口（PTY）暂不支持（请用视图内托管窗口）；对外部既有终端窗口的关闭/中断/替换暂不支持（Windows 无法复核进程启动时间）；跨会话消息套接字暂不可用；应用内自动更新仅 macOS。

## 特性

- **窗口总览**：「当前窗口 / 历史记录」切换；窗口卡显示状态（运行中 / 静默等待 / 需要你操作）、模型、上下文进度、子代理与钩子注入徽标（按 `settings.json` 实际检测）。点卡片内联展开：打开会话、新窗接续、清理后接续、压缩会话（`/compact`）、关闭窗口。
- **＋ 新建窗口**：初始任务、模型（同步供应商模型列表）、目录选择器、可选双层路由、是否跳过权限确认（按本机探测定默认）。
- **会话页**：类 Codex 视图，工具/思考折叠为 `执行过程 · N 步`；消息有「待接收 → 已接收」态；每次发送/压缩/接续校验 `sessionId + pid`，同会话多进程时拒绝猜测；可看子代理转录与编辑过的文件；`A−/A+` 调字号，右侧缩略条标记消息位置。
- **路由**：**直通**管理多供应商（地址、Key 脱敏、1M 声明、5 角色独立模型），可只读导入 CC Switch；**双层路由**经内置 8787 代理把 `/v1/messages` 原样转发给执行层（保留 tools / 历史 / stream / tool_use），决策层先出 ≤200 字规格注入 system；关闭软件即失效，可一键撤销。融合 switchkit（MIT）。
- **定时任务**：显示 Claude Code 原生任务；自定义三类（一次性 / 每日 / 每周）选开始、结束时间自动生成 cron，投递到指定窗口；每张卡可编辑、删除（写前快照，删除二次确认）。
- **自动接续**：视图托管 / 原生终端窗口上下文达到阈值后自动接续（阈值 60–90% 可调）；**频率保护**限制同一窗口 30 分钟内的自动接续次数（默认 4 次，1–12 可调），达到上限后窗口照常使用，最早一次接续满 30 分钟后自动恢复，设置页内悬停 ? 可看说明。
- **MCP**：列出已配置 MCP 与状态、中文说明（GitHub 元数据缓存 24h，支持 Token）；推荐 9 个常用 MCP 一键添加，只接受白名单。
- **记忆与 Skills / 机制**：浏览 `MEMORY.md`、记忆条目与 Skills 全文；「✨ 精简优化」先用 CLI 只读分析，确认后才写入（写前全量快照）；机制页看 hooks 说明、心跳与校验日志。
- **关页面不掉线**：页面只是每 2 秒轮询的展示层，路由判定/打分/注入/定时调度都在后端进程；关标签页或 App 窗口不影响。macOS App 关窗后留在 Dock 后台（⌘Q 退出）。

## 全新电脑首次打开

- **没装 Claude Code CLI**：自动进入初始化引导（可选 Git/Node/npm → 自动装 CLI → 基础配置 → 填供应商），带进度条与日志，可重试或跳过。
- **已装 CLI**：直接进入工作台；空状态有对应提示。

## 环境要求

- macOS 11+（DMG 为 Apple Silicon / arm64）；Windows 10/11 x64（预览版，见上）；未验证 Linux
- 源码运行需 Python 3.9+（仅标准库，`certifi` 可选）；DMG 已内置 Python
- 已安装并登录 Claude Code CLI；可用模型 API（CLI 配置或「路由 → 直通」新增）；可选 CC Switch

## 从源码运行

```bash
git clone https://github.com/Li-start363/claude-helm.git
cd claude-helm
python3 -I server.py --port 8765   # 或双击 start.command
# 浏览器打开 http://127.0.0.1:8765
```

> 本工具只把本机 `~/.claude` 的会话与配置可视化，不替你安装 Claude Code CLI，也不绕过你的 API 计费。

## 数据与配置位置

| 路径 | 用途 |
|---|---|
| `~/.config/claude-local-view/direct.json` | 直通供应商（含 Key，权限 600） |
| `~/.config/claude-local-view/prefs.json` | 界面偏好 / 是否已注入机制 |
| `~/.config/claude-local-view/custom_tasks.json` | 自定义定时任务 |
| `~/.config/claude-local-view/mechanism/` | 注入的机制文档、提示词与配置 |
| `~/.config/claude-local-view/mcp_desc.json`、`mcp_catalog_cache.json` | MCP 说明与元数据缓存 |
| `~/.config/switchkit/dual.json` 等 | 双层路由配置与日志 |
| `~/.claude/snapshot-*-*/` | 写配置前的自动快照 |

不会自动删除任何会话或记忆。

## 应用自动更新与发版

- **应用内更新**：Contact me 页检查最新 Release（缓存 6h）；「立即更新」下载 DMG → 验 `SHA256SUMS.txt.sig` 签名与 SHA-256 → 核对版本/标识并 `codesign --verify` → 重启后 `helm-swap` 原子换位，失败自动回滚。只替换 `.app`，配置、会话与 localStorage 不变。
- **发版**：`python3 scripts/build_release.py 1.1.0`（先跑全量测试，构建 DMG 与 SHA256/签名）；`--publish` 在 `main` 上提交 VERSION、打 tag、推送并创建 Release（上传 dmg、`SHA256SUMS.txt`、`.sig` 三件）。发布私钥 `~/.config/claude-helm-release-signing-key.pem` **务必备份**；公钥在 `RELEASE_PUBKEY.pem`。

## 安全与隔离

- 只绑定 `127.0.0.1`；写接口校验 `Host`/`Origin`，非回环 403。
- API Key 只返回脱敏值，编辑留空保留原 Key；存 `direct.json`（600）。
- 跨窗口消息走各进程自己的 Unix Socket + 独立 token；发送/压缩/接续均校验 `sessionId + pid`，不广播。
- 外部已有 CLI 进程只读监控，不注入代码。

## 已知边界

- DMG 仅 macOS Apple Silicon，ad-hoc 签名未公证；Windows 预览版走 `windows/build_windows.sh` 交叉构建（未签名）；未做 Intel/Linux 安装包或开机自启。
- 外部终端窗口的权限弹窗网页里点不了；`/compact` 需在外部终端手动输入；「清理后接续」会结束该 CLI 进程（有二次确认）。
- 双层路由与自定义定时任务依赖后端进程；进程停止后代理不可用、错过的任务不补跑。App 关窗后留在 Dock（⌘Q 退出）。
- 钩子徽标只检测脚本存在；心跳只是最近一次触发记录，不代表每次成功。
- 接续提示词由当前通道模型生成，失败回退本地摘要；会消耗一次普通模型请求。接续新建窗口默认直连。
- 供应商无 `/models` 时，新窗口模型下拉只保留当前通道模型。

## 目录结构

```
claude-helm/
├── server.py              # 本地 HTTP 服务 + 路由代理 + 调度线程
├── static/                # 无依赖前端（HTML/CSS/JS）
├── vendor/switchkit.py    # 双层决策/执行路由（MIT）
├── macos/desktop.swift    # 原生 WKWebView 窗口 + 更新退出桥接
├── macos/helm_swap.swift  # 原子交换 / 精确 PID 启动（helm-swap）
├── scripts/build_release.py # 构建 App/DMG + SHA256 + Release
├── RELEASE_PUBKEY.pem     # 发布签名公钥
├── start.command          # macOS 源码启动
├── VERSION / CHANGELOG.md / LICENSE
```

## 许可

本项目 MIT，见 [LICENSE](LICENSE)；`vendor/switchkit.py` 为 MIT（`vendor/switchkit_LICENSE`）。问题或建议欢迎提 Issue / PR。
