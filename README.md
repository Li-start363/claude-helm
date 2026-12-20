# Claude Helm

[中文](README.md) | [English](README.en.md)

![Claude Helm 总览](docs/screenshot-overview.png)

![Claude Helm MCP 推荐](docs/screenshot-mcp.png)

> 轻巧的 Claude Code CLI 本机可视化工作台：多窗口巡视、会话接续/压缩、模型路由、定时任务、MCP 与记忆 / Skills，都收在一个本地网页里。

`Claude Helm` 是一个跑在自己电脑上的本地运行台（默认 `http://127.0.0.1:8765`）。macOS App 使用原生桌面窗口承载界面（也可在浏览器访问同一地址）。它不替代 Claude Code CLI，而是把本机已有的 CLI 会话和配置“看得见、点得动”：左边栏同时看所有窗口在干什么，直接给窗口发消息，不用盯着终端；需要时一键做上下文接续或压缩；也可以把模型请求经过本机代理分到「决策层 / 执行层」两个模型。

- **纯本机回环**：服务只监听 `127.0.0.1`，不上传任何数据、不需要注册账号；页面资源无 CDN 依赖。
- **带自己的 API**：模型仍然用你自己的供应商配置 / API Key；自带「直通」供应商管理（可读取 CC Switch 数据，也可直接新增）。
- **底层还是 CLI**：读写的是 `~/.claude` 下的会话、配置、MCP、Skills；按需写入前自动留快照，不改全局 `CLAUDE.md`，不自动安装 hooks。

当前版本：**v1.0.0**（首个公开版本，详见 [CHANGELOG.md](CHANGELOG.md)）。

## 下载安装（macOS Apple Silicon）

1. 到 [Releases](https://github.com/Li-start363/claude-helm/releases/tag/v1.0.0) 下载 `Claude-Helm-1.0.0-arm64.dmg`。
2. 双击打开 DMG，把「Claude Helm.app」拖到 `Applications`。
3. 首次打开若提示“无法验证开发者”，请右键 App → 打开（或在 系统设置 → 隐私与安全性 中允许）；本地构建仅做了 ad-hoc 签名，未做 Apple 公证。
4. 双击 App：自动启动内置本地服务，并在**原生桌面窗口**（macOS WebKit，不跳转浏览器）打开界面。App 已内置 Python 运行时，无需额外安装 Python；但仍要求本机已安装并登录 **Claude Code CLI**。

> 目前 DMG 为 Apple Silicon（arm64）版本；Intel Mac 请用下方源码方式运行（Python 3.9+）。
>
> **Windows 版本也在制作中，敬请期待。**

---

## 特性

### 1. 左侧窗口总览 + 内联操作
- 「当前窗口 / 历史记录」切换；每张窗口卡显示：运行状态（运行中 / 静默等待 / 需要你操作）、负责内容、模型、上下文进度条与百分比（≥80% 在进度条右侧出现红色 `!`）、`视图·路由` / `视图·直连` / `外部` 标记；有子 Agent 时在窗口下方展开子代理块。
- 点击窗口在卡片**正下方内联展开**功能菜单（不悬浮，下方窗口顺延）：
  - 打开会话
  - 新窗接续（保留原窗）：自动生成接续提示词 → 新建窗口发送；当前窗口继续运行
  - 清理后接续（清空本窗 / 结束本窗进程）：生成提示词 → 清理当前窗口 → 填入提示词
  - 压缩当前会话（compact）：视图内窗口直接发送 Claude Code 原生 `/compact`（摘要历史、释放上下文，窗口不重启）；外部终端窗口提示到对应终端输入 `/compact`
  - 关闭窗口（仅视图内创建的窗口）
- 侧栏「＋ 新建窗口」：初始任务（可留空）、模型（自动同步当前直连供应商的模型列表）、工作目录（右侧 📁 打开目录浏览器点选，不用手输路径）、是否经双层路由（默认不勾）、是否跳过权限确认（按本机现状探测默认值）。总览页只保留窗口卡片，不再有重复的新建表单。
- 侧栏/总览的每个窗口卡片下方都带**该窗口的钩子注入检测徽标**（模型 + 上下文进度条下一行，如 `✓ 🪝 钩子注入成功 12/12`；逐个窗口按 settings.json 的 hooks 脚本真实检测，缺失时标红并列出缺项，点击进入机制页）。

### 2. 会话页（类 Codex 的聊天视图）
- 用户消息在右（可点击切换 emoji 头像，存 localStorage），Claude 在左（固定 `✳` 头像）。
- 连续的工具调用 / 思考折叠成 `✓ 执行过程 · N 步`（可展开看每一步）；运行中只显示一行带转圈与 `✳` 图标的动态提示，如 `正在思考…`、`正在执行 Bash：…`，不会把历史刷满屏。
- 底部输入框仿原生 CLI（`>` 提示框）：Enter 发送、Shift+Enter 换行、↑ / ↓ 翻已发送历史、发送中按 Esc 撤回（中止发送，文字留在输入框）、可直接粘贴图片（缩略图预览，随消息以 `image` 块发送；仅视图内窗口，外部窗口的跨会话消息只支持文字）：
  - 视图内窗口：写入该进程的 `stdin`（stream-json）。
  - 外部已打开的 CLI 窗口：通过该窗口自己的本机 Unix Socket（UDS）定向发送跨会话消息，不会广播给其它窗口；需要 `~/.claude/settings.json` 里允许跨会话投递（缺省时界面会出现「允许并发送」一键开启，修改前自动快照）。
- 每次发送都携带目标窗口的 `sessionId + pid`；同一个会话 ID 若存在多个存活进程时拒绝猜测并提示从左侧选定窗口，避免消息发错窗口。
- 消息接收态仿原生 CLI：发出的消息立刻在会话流末尾显示为灰色「待接收」行，被 Claude Code 真正接收后转为正常亮色（不显示「已发送，等待回复」等状态条）。Claude 忙时消息先在待发送队列中等待，窗口空闲后自动按序投递；按 **Esc**（输入框或会话区焦点均可）可把尚未投递的消息统一收回输入框（文本与图片）。
- 会话标题栏右侧 `A− / A+` 调节对话字号（11–20px，存 `localStorage`），只影响对话内容，顶部 Claude Code 版本与模型信息不变；会话区最右侧的竖条格子缩略条用绿色线段标出我们的消息位置与长度，点击可跳转。
- 支持查看子 Agent 转录、写过的文件列表。
- 返回会话可直接查看历史；未在运行的会话只读、不能误发消息。

### 3. 路由（直通 / 双层决策-执行）
- **直通**：管理多个模型供应商（名称、备注、请求地址、API Key、是否声明 1M 上下文、5 个角色独立模型映射）。
  - 可从 `~/.cc-switch/cc-switch.db` 只读导入已有 Claude 供应商，也可新建；供应商存在 `~/.config/claude-local-view/direct.json`（权限 600，不写 CC Switch 数据库）。
  - 「测试 / 编辑 / 使用」：编辑弹窗内「获取模型列表」查询该供应商 `/v1/models`（兼容 `/anthropic` 基址自动回退），支持总下拉 + 一键覆盖 5 角色 + 各自独立选择；API Key 默认圆点，鼠标悬停显示明文、移开恢复隐藏。
  - 「使用」将该供应商写入 `~/.claude/ccswitch-live/settings.json`（若目录存在；否则写入 `~/.claude/settings.json` 的 env），写前自动快照到 `~/.claude/snapshot-*-provider-apply/`；新窗口生效，已开窗口不受影响。
- **双层路由**：
  - 点「注入角色分离 / 执行机制」→ 弹窗介绍机制并二次确认 → 写入 `~/.config/claude-local-view/mechanism/`（机制说明 + 决策层/执行层提示词 + config）并同步当前通道到决策层/执行层、开启 split 模式、走内置代理 `127.0.0.1:8787`；可「撤销注入」。
  - 决策层 / 执行层可分别选择模型、API 地址与 Key、测试连接、获取模型列表；内置代理随本软件进程启动，**关闭软件后双层路由不可用**（界面有常驻警告）。
  - 说明：注入只写本工具的机制文档与路由配置，**不改全局 `CLAUDE.md`、不安装 hooks**；代理端口 8787 若被非 switchkit 服务占用，体检会标红并拒绝经路由建窗。
  - 透传方式：经双层路由的窗口，Claude Code 的 `/v1/messages` 请求**原样转发**到执行层（`tools`、完整历史 `messages`、`system`、`stream` 流式与 `tool_use` 块全部保留，只把 `model` 换成执行层模型）；「双层分工」时先由决策层对本次用户任务出一份规格（≤200 字）注入 `system`，再由执行层跑完整工具循环；「沿用原方式」只走执行层。接续新建的窗口默认直连。
  - 融合自 switchkit，源码在 `vendor/switchkit.py`（MIT，见 `vendor/switchkit_LICENSE`）。

### 4. 定时任务
- 显示 Claude Code 自带的定时任务（`~/.claude/scheduled_tasks.json`）及机制引用；支持立即执行（新建窗口加载真实 hooks / CLAUDE.md 后执行）。
- 「＋ 新增定时任务」：选择左侧执行窗口（必选）、直接选开始/结束日期与时间（时钟日历控件，自动生成 cron，无需手填格式）及频率、任务名称、任务描述、可选资源/环境（如“可用网络/GPT 可用”等），实时预览组合后的发送文本；只在起止时间范围内由本软件进程内调度线程到点发送到所选窗口。
- **依赖软件常驻**：软件关闭或电脑休眠时不会触发；任务记录保存在 `~/.config/claude-local-view/custom_tasks.json`。

### 5. MCP
- 列出 `~/.claude.json` 中已配置的 MCP 工具及其运行状态，卡片以中文说明呈现；「↻ 刷新描述」并行查询 GitHub 缓存说明到 `~/.config/claude-local-view/mcp_desc.json`。
- GitHub 请求自动使用可用 Token（环境变量 `GITHUB_TOKEN`/`GH_TOKEN`、`~/.config/claude-local-view/github_token`，或本机已登录的 `gh auth token`）；未登录遇到 403 限流时会明确提示原因并保留已有缓存说明。
- 「＋ 新增 MCP」为**推荐列表**：内置 9 个已知来源的常用 MCP（记忆知识图谱、分步推理、文件系统、网页抓取、时间、Playwright、Context7、Chrome DevTools、arXiv），显示说明、GitHub 星标、最近更新和安装命令；点「一键添加」自动写入 `~/.claude.json` 的 `mcpServers`（写前自动快照），已安装项自动标记。GitHub 元数据每 24 小时刷新并缓存。
- 仅接受白名单推荐项，不提供让用户直接手填任意命令的入口，降低误配风险。

### 6. 记忆与 Skills / 机制
- 「记忆与 Skills」合并页：直接查看 `MEMORY.md`、记忆条目正文、每个 Skill 的说明与全文。
- 「机制」页：中文列出本机 hooks 模块说明、触发时机、最近心跳与状态、激活标志解释（**激活标志只是最近触发过的打点记录，不代表正在运行或成功**）、机制文档与校验日志。

### 7. 关闭页面 / 窗口后后端仍常驻

界面只是展示层（每 2 秒轮询一次用于刷新），所有机制都在后端进程中运行，**关闭浏览器标签页或关闭 App 窗口不会让它们失效**：

- **路由判定**：8787 代理在进程内线程接收请求，每次按 `~/.config/switchkit/routes.json` 与 `dual.json` 现场判定；判定逻辑只调正则，不调用模型。
- **双层路由打分**：点「按当前模型打分」后由后端线程跑完 20 次对比并写回 `routes.json`；中途关页面不影响，重开页面可看到结果。
- **注入 / 撤销注入 / 失败回滚**：同步后端操作，写后读回校验，失败即回滚双端配置。
- **定时任务**：后端调度线程每 20 秒检查一次 cron，到点经窗口 stdin（视图内窗口）或 Unix Socket（外部窗口）投递。
- **子代理「刚完成」1 分钟隐藏**：不是定时器，后端每次响应 `/api/windows` 时按转录文件 mtime 现算。
- **窗口列表与诊断**：`/api/windows`、`/api/diagnostics` 每次请求实时从磁盘/进程状态计算；端口身份保护在启动时校验 8787 占用者（带 `X-Switchkit-Impl: claude-helm` 才复用）。

限制：① 需要用户点按钮/发请求的动作（新建窗口、注入、开始打分、新增定时任务）仍需打开页面或直接调本机 API；② 后端进程停止（退出 App / 停掉终端里的服务）后 8787 代理不可用、定时任务不会补跑；③ macOS App 关闭窗口后留在 Dock 后台（⌘Q 才退出并结束后端）。

---

## 在全新电脑上第一次打开是什么样？

如果你只在电脑上装了 Claude Code CLI、没有任何自定义 hooks / 供应商 / 记忆，打开 Claude Helm 时会看到：

- 左侧：`当前窗口 0`，顶部体检条（如缺 Claude CLI 会标红并提示安装；没有双层路由/供应商会有对应提示），不显示钩子徽标或显示 `🪝 钩子未配置`；
- 总览：`还没有打开的窗口：点左上「＋ 新建窗口」开始；或直接在终端运行 claude，已打开的 CLI 会话会自动出现在左侧列表`；
- 路由：直通页可从 CC Switch 只读导入或点「＋ 新增供应商」；双层路由默认未注入；
- MCP：已配置 MCP 为 0，点「＋ 新增 MCP」仍可看到 9 个推荐项；
- 记忆与 Skills / 定时 / 机制：对应为空或提示尚未检测到 hooks，这是新电脑的正常状态。

本软件不会替你安装 CLI、创建 hooks 或写入你的全局 `CLAUDE.md`；填入自己的供应商（或直接使用 CLI 已有登录态）并「＋ 新建窗口」即可开始。

## 环境要求

- **macOS 11+**（当前仅在此环境实测；DMG 为 Apple Silicon / arm64）；**Windows 版本也在制作中**；未验证 Linux
- 源码方式运行需要 **Python 3.9+**（在 macOS + Python 3.13 实测；仅用标准库；`certifi` 为可选依赖，用于 HTTPS 证书，缺省走系统证书）；DMG 中已内置 Python，无需安装
- 已安装并登录 **Claude Code CLI**（默认读取 `~/.local/bin/claude` 或 PATH 中的 `claude`）
- 可用的模型 API（通过 Claude Code 现有配置，或在本工具「路由 → 直通」中添加供应商）
- 可选：本机装有 CC Switch（可只读导入其供应商）

## 从源码运行

```bash
git clone https://github.com/Li-start363/claude-helm.git
cd claude-helm

# 启动（默认 127.0.0.1:8765）
python3 -I server.py --port 8765
# 浏览器打开 http://127.0.0.1:8765
```

macOS 也可以直接双击 `start.command`（等价于 `python3 -I server.py --port 8765`）。

启动后：
1. 看左侧体检条：`Claude CLI / 供应商 / 路由代理 / 双层机制 / 配置目录 / 钩子注入` 是否正常。
2. 点左侧「＋ 新建窗口」，填任务或留空，选好工作目录（📁），即可开始对话。
3. 已有终端里的 Claude Code 窗口会自动出现在左侧列表，可直接点开查看并发送消息。
4. 要接入自定义供应商：进「路由 → 直通」新增/编辑并点「使用」。
5. 要启用决策/执行双模型：进「路由 → 双层路由」点「注入角色分离 / 执行机制」。

> 提示：本工具是把本机 `~/.claude` 的会话与配置可视化封装；不会替你安装 Claude Code CLI，也不会绕过你的 API 计费。

## 数据与配置位置

| 路径 | 用途 |
|---|---|
| `~/.config/claude-local-view/direct.json` | 直通供应商列表（含 API Key，权限 600） |
| `~/.config/claude-local-view/prefs.json` | 界面偏好 / 是否已注入机制 |
| `~/.config/claude-local-view/custom_tasks.json` | 本视图自定义定时任务 |
| `~/.config/claude-local-view/mechanism/` | 注入的机制说明、决策/执行提示词、配置 |
| `~/.config/claude-local-view/mcp_desc.json`、`mcp_catalog_cache.json` | MCP 描述与 GitHub 元数据缓存 |
| `~/.config/switchkit/dual.json` 等 | 双层路由配置与日志（原 switchkit） |
| `~/.claude/snapshot-*-*/` | 修改配置前的自动备份快照 |

写入类操作都会先在 `~/.claude/snapshot-*` 留备份；本工具不会自动删除任何会话或记忆。

## 安全与隔离说明

- 服务只绑定 `127.0.0.1`；所有写接口校验 `Host` 与 `Origin`，非本机回环来源返回 403。
- 页面与接口不回显完整 API Key（列表里只返回脱敏值，编辑留空保留原 Key）。
- 跨窗口消息通过每个进程自己的 Unix Socket + 独立 token 定向发送；每次发送/压缩/接续都校验目标 `sessionId + pid`，同会话多进程时拒绝猜测，不会广播。
- 视图内新窗口会作为 Claude Code 子进程启动并接入同一会话列表；外部已有 CLI 进程只读监控，不注入代码。

## 已知边界 / 未覆盖

- 主要验证于 macOS；DMG 仅 Apple Silicon（arm64）、ad-hoc 签名未公证；未做 Intel / Windows / Linux 安装包与开机自启。原生桌面窗口使用系统 WebKit（WKWebView），不再打开浏览器标签页。
- 外部终端窗口的权限确认弹窗不能在网页里点击（CLI 限制）；网页发消息依赖跨会话投递设置；`/compact` 只能在外部终端手动输入。
- 外部窗口「清理后接续」会结束该 CLI 进程（转录保留，有二次确认）；视图内窗口关闭只结束其进程。
- 双层路由与自定义定时任务依赖**后端服务进程**持续运行；关闭浏览器页面/标签页不影响（页面只是展示层），macOS App 关闭窗口后仍在 Dock 后台运行（⌘Q 才退出）。进程停止后 8787 代理不可用（可切回直通直连），到点的自定义任务不会触发也不会补跑。
- 钩子注入状态只检查 `~/.claude/settings.json` 中已注册 hook 的脚本是否存在；心跳只代表最近一次触发记录，不保证每次执行成功。
- 接续提示词由当前通道模型生成，失败时回退本地摘要；会消耗一次普通模型请求。
- 接续（新窗接续 / 清理后接续）新建的窗口一律直连当前通道，不经双层路由。
- 供应商未提供可用 `/models` 接口时，新窗口模型下拉仅保留当前通道模型。
- 网页内工具执行安全仍由 Claude Code 自身权限设置决定；「跳过权限确认」默认按本机现状探测，请自行评估风险。

## 目录结构

```
claude-helm/
├── server.py              # 本地 HTTP 服务 + 内置路由代理 + 调度线程
├── static/
│   ├── index.html
│   ├── style.css
│   └── app.js
├── vendor/
│   ├── switchkit.py       # 双层决策/执行路由（MIT）
│   ├── exclude_map.json
│   └── switchkit_LICENSE
├── macos/desktop.swift    # macOS 原生窗口入口（WKWebView）
├── start.command          # macOS 快捷启动（源码运行）
├── CHANGELOG.md
└── LICENSE
```

## 许可与致谢

- 本项目代码采用 MIT License，见 [LICENSE](LICENSE)。
- `vendor/switchkit.py` 来自 switchkit（MIT），许可见 `vendor/switchkit_LICENSE`。
- 感谢 Claude Code CLI、CC Switch 以及开源社区提供的工具与思路。

---

*问题或建议欢迎提交 Issue / PR。*
