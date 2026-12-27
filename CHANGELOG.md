# 更新日志

## v1.3.17（2026-12-27 · 修复自动更新被本机热修卡死：旧版 App 签名失效不再拦截更新 + 签名自检提示）

- 修复：**本机热修过 App 内文件（如手动改 `static/app.js`、`style.css`）后，应用内更新永久失败（`backup_failed`），点重启仍回到旧版**——更新器备份旧 App 后用 `codesign --verify --deep --strict` 校验备份，热修会破坏 ad-hoc 签名封条（`sealed resource is missing or invalid`），备份校验必挂 → 中止并重开旧版（2026-12-25、12-27 本机多次实锤）。
- 改法：`verify_app` 拆成两类——**新包**继续严格验签（兄弟副本 / deferred 校验不变，验签失败仍拒绝换包）；**旧版 App 与备份副本**改按「版本 + bundle id + 文件内容逐文件比对（`diff -rq`）」校验，不再要求旧版签名完好（`verify_old_app` / `verify_identity`，更新器与 `restore_backup.sh` 同步改）；安装位签名失效时日志写明原因。
- 新增：**App 签名自检**——`/api/app/version` 返回 `signature_ok` / `signature_error`（`_app_signature_status`，codesign 结果缓存 300 秒），Contact me 页在签名失效时提示「本机 App 文件被本地改动过（代码签名失效）：自动更新仍可用；建议更新后以官方安装包覆盖或重新下载 DMG 重装」；上次更新失败的文案改为中文原因 + 错误码对照（`backup_failed` 等）。
- 测试：`tests/test_app_update.py` +8 共 57 项（旧 App 签名坏仍更新成功 / 签名坏时健康检查失败仍能回滚 / 新包签名坏仍拒绝换包 / 恢复脚本凭身份+内容恢复坏签名备份、版本不符拒绝 / 签名自检检出失效与正常 / 版本状态带出 `signature_ok` 且不阻断 `can_install`）；全量测试通过。

## v1.3.16（2026-12-27 · 定时任务「自动新开窗口执行 + 跑完自动关闭」：自定义定时任务新增可选开关）

- 新增：**自定义定时任务支持「每次自动新开窗口执行」**（`autoNewWindow`，创建/编辑弹窗可勾选）——到点不投递给任何既有窗口，而是**新建一个托管窗口**（名字=任务名-日期）执行任务内容；勾选后创建时可以不选执行窗口；不勾选则原行为不变（仍投递到所选固定窗口，未选窗口仍报「必须选择一个执行窗口」）。
- 新增：**「跑完自动关闭该窗口」**（`autoClose`，默认勾选，随 `autoNewWindow` 生效）：任务窗口跑完（running → waiting/done 后空闲连续 30 秒）自动关闭；用户中途手动关掉窗口→结束跟踪（不影响其它窗口），下次到点再自动新开；`needs_user` 的窗口不自动关、结束跟踪；跟踪记录存 `~/.config/claude-local-view/task_auto_windows.json`（7 天自动清理）。任务卡片显示「自动新开窗口 / 跑完自动关（或跑完保留）」徽章。
- 设计说明（**上下文接续不受影响**）：自动新开的任务窗口**不登记自动接续**（不调用 `_auto_register_new_window`），也不走 `send_to_session`（不占其它窗口的忙/排队/定时标记）；自动接续与阈值提醒只遍历 `cfg['windows']` 已登记集合（`_auto_continue_tick` / `_auto_remind_cycle` / `_auto_remind_rearm_locked` 均如此），回归测试断言未登记任务窗口（上下文 99%）不会被提醒/接续。
- 测试：新增 `tests/test_task_auto_window.py` 14 项（新建免窗口 / 常规仍需窗口 / 默认 autoClose / 编辑开关 / 到点走 spawn 不走 send / 常规任务仍走 send / spawn 失败记 error / spawn 成功登记且不登记自动接续 / watcher 空闲 30s 关闭 / autoClose=false 不关 / 用户关窗仅移除 / needs_user 不关 / 自动接续忽略未登记窗口）；全量 17 个测试文件通过。

## v1.3.15（2026-12-27 · 窗口折叠：左侧窗口可折叠收拢进「已折叠窗口」分组）

- 新增：**左侧窗口列表每项新增折叠按钮（▾）**——点 ▾ 把该窗口从主列表收拢进列表底部的「已折叠窗口 (N)」分组（分组默认收起，点分组头 ▸/▾ 展开/收起；分组内每项点 ▴ 取消折叠放回主列表）。折叠状态存在 `localStorage`（`helm_folded_wins_v1`，跨刷新保留；窗口关闭后自动清理失效项）。单点击/双击/菜单/关闭/上下文徽章逻辑不变。仅影响左侧窗口列表（总览页不改）。
- 落点：`static/app.js`（state.foldedWins/foldGroupOpen、isFoldedWin/_saveFoldedWins/setFoldWin、renderWindows 分组、click/dblclick 处理）＋ `static/style.css`（.wfold/.wfold-group/.wfold-head/.wfold-items）。本机已热补到已安装 App 的 `_internal/static`（备份 `~/.claude/snapshot-20261227-helm-fold/`）；正式发版需 build_release 重新打包。
- 测试：Playwright 真身冒烟（127.0.0.1:8765）：2 个窗口项各有折叠按钮 → 点 ▾ 出现「已折叠窗口」分组且 localStorage 写入 → 点分组头展开 → 点 ▴ 取消折叠回主列表、localStorage 清空。

## v1.3.14（2026-12-26 · MCP 开关 + 更新可延迟到下次退出：不打断当前窗口）

- 新增：**MCP 页每项增加开启/关闭开关**——关闭 = 从 `~/.claude.json` 的 `mcpServers`（或项目节点）摘除该 MCP 配置，并暂存完整定义到 `~/.config/claude-local-view/mcp_disabled.json`（改动前在 `~/.claude/snapshot-*-mcp-toggle/` 留备份）；开启 = 按原作用域（user / project）写回原位置并清掉停用记录。Claude Code 在会话启动时读取 MCP 配置，因此**只对新开窗口生效**：关闭后新开窗口不再加载该 MCP，已打开的窗口保持原样；页面提示文案写明这点。已停用的条目仍列在 MCP 页（标“已停用”），可随时再开启。
- 新增：**Contact me 更新新增“稍后更新（下次退出后生效）”**——把更新排进队列但**本次不重启**，当前托管窗口不受影响；下次退出 Claude Helm 后由更新器在后台完成原子换包并校验（不自动重开，3 天内未退出则安排自动失效）。原“立即重启并更新”行为不变。
- 变更：**立即更新的确认弹窗与提示文案更直白**——明确写出“更新会关闭运行中的托管窗口、正在进行的任务会中断，重启后需重新打开窗口”，并提示可取消后改用“稍后更新”；配置、会话历史与设置不受影响（对话历史可用 `--resume` 续接）。
- 测试：新增 `tests/test_mcp_toggle.py` 8 项（关闭摘除+暂存+列表已停用 / 开启按原配置写回 / project 级恢复回项目节点 / 幂等 / 非法与未知名称 / 快照备份 / 缺 ~/.claude.json 处理）；`tests/test_app_update.py` +2（defer 应用跳过活跃窗口确认并传 defer 标志；助手延迟模式换包校验成功且不启动新 App、清理暂存与旧包）共 49 项全过；全量 16 个测试文件通过。
## v1.3.13（2026-12-26 · 定时任务窗口归属守卫：别窗的定时任务/接力不再在本窗执行）

- 新增（漏洞修复）：**定时任务窗口归属守卫**——2026-12-26 实锤：窗口 B 用 Claude Code `CronCreate` 建的 durable 一次性“夜班接力”任务到点后被投到另一个空闲托管窗口（`~/.claude/scheduled_tasks.lock` 被该窗持有）并被直接执行，导致双窗同写同一任务状态、重复派发 GPT 任务等后果。现 Helm 启动托管窗口（视图窗口 + 原生终端窗口）时经 `--settings` 注入 UserPromptSubmit hook（随包脚本 `static/helm_sched_guard.py`）：收到的 prompt 若与 `~/.claude/scheduled_tasks.json` 中某条任务完全一致（空白归一化），且该任务 `createdBySessionId` 属于**另一个仍活动的窗口**（`~/.claude/sessions/<pid>.json` 有记录且 pid 存活，或 `createdByPid` 为活 claude 进程）→ `exit 2` 阻断本次提交并在窗口显示归属提示；同窗任务、创建窗已退出（每日情报/周评等全局任务、或自动接续替换后的继任窗）、普通用户输入一律放行。阻断记录写 `~/.config/claude-local-view/sched_guard.log`。不改 Claude Code 调度本体，不改 `~/.claude.json` 与用户 hooks。
- 测试：新增 `tests/test_sched_guard.py` 11 项（别窗活动阻断+提示+日志 / 同窗放行 / 创建窗已退出放行 / 无记录旧任务放行 / 普通输入放行 / 空白归一化 / 同 prompt 多条任务任一撞上即阻断 / 坏输入不炸 / `--settings` 注入结构 3 项）；真身冒烟：真实 Claude Code 2.1.337 带 Helm 注入的 `--settings` 跑异窗活动任务 prompt → UserPromptSubmit 被 hook 阻断、模型未被调用、guard 日志落盘。

## v1.3.12（2026-12-25 · 更新器联网超时放宽 + 重试：不再偶发「校验文件下载失败：请求超时」）

- 修复：**自动更新偶发「校验文件下载失败：联网检查失败：请求超时」**——更新检查（GitHub Release API）与校验清单/签名（`SHA256SUMS.txt`、`SHA256SUMS.txt.sig`）下载的 `_app_http_get` 单次总超时原为 8 秒；国内经系统代理到 GitHub 实测 4–9 秒波动，8 秒死线卡边界就会偶发超时（2026-12-25 本机连测 8.3 / 4.3 / 5.6 秒）。现单次超时放宽为 `APP_HTTP_TIMEOUT=30` 秒，并对超时/网络瞬断（`TimeoutError`/`OSError`）重试一次（`APP_HTTP_ATTEMPTS=2`，间隔 `APP_HTTP_RETRY_GAP=0.5` 秒，每次尝试独立计时）；403/429 走直连的既有回退不变。Contact me 页「检查更新」等待上限 15 秒→200 秒，覆盖重试耗时。
- 测试：`tests/test_app_update.py` 新增 3 项（超时后重试一次成功并等待；重试耗尽仍抛出；Release API / 校验清单 / 签名三处 fetch 均为 30 秒超时且重试次数=2）；该文件 47 项全过，全量测试通过。

## v1.3.11（2026-12-25 · 启动 PATH 补齐：托管窗口里的 MCP 不再 ENOENT 掉线）

- 修复：**从 Finder/launchd 启动 Helm 时，托管窗口里基于 `uvx`/`npx` 的 MCP 服务器全部连不上（掉线）**——GUI 进程 PATH 只有 `/usr/bin:/bin:/usr/sbin:/sbin`，视图窗口与原生终端窗口里的 claude 继承后找不到 `uvx`、`npx`（ENOENT），arxiv、playwright、tavily、mac-gui、peekaboo 等 MCP 启动即失败。`server.py` 启动时新增 `_augment_user_path()`：把已存在的用户工具目录（`~/.local/bin`、`/opt/homebrew/bin`、`/opt/homebrew/sbin`、`/usr/local/bin`、`~/.npm-global/bin`、`~/.nvm/versions/node/*/bin` 等）补进本进程 PATH，所有子进程自动继承；不改 `~/.claude.json`、不改用户配置。本次只改这一处。
- 测试：新增 `tests/test_boot_path.py` 3 项（import 后 PATH 含已有工具目录且无重复；最小 PATH 下幂等补齐且不补不存在目录；已安装时 `shutil.which` 能解析 `uvx`/`npx`）；全量测试通过。

## v1.3.10（2026-12-25 · 修复阈值提醒未提交 + 误报「终端里有未提交输入」）

- 修复：**阈值提醒写进 PTY 后没有提交**——Claude Code TUI 把一次性到达的长文本当粘贴，同包末尾的 `\r` 不触发提交，提醒文本停在输入框里等用户手动回车（2026-12-25 实证：12-24 起 4 次提醒里 3 次模型从未收到、1 次靠用户按回车才发出）。终端路径改为分两笔写：先写文本、间隔 `AUTO_REMIND_SUBMIT_GAP=0.3s`、再单独写 `\r`（真身探针：80ms 即够）；文本已写但回车未送达 → 记交付不确定并标脏输入（禁止重发、不替换带残留文本的窗口）；首字节前失败仍零提交可重试。`_managed_send` 终端分支（/compact、跨会话发消息）同步改为分两笔写。
- 修复：**误报「终端里有未提交输入」**——xterm.js 对 TUI 查询的协议应答（焦点报告 `\x1b[I`/`\x1b[O`、DA1/DA2 应答、DSR、DECRQM、OSC 颜色应答）与用户输入走同一条 onData 通道，被 `_term_input` 当成用户键入；点进/切走终端即标脏，挡住自动接续。新增 `_term_is_protocol_reply()` 白名单：纯协议应答照常转发给 PTY，但不改 `input_dirty`、不刷新 `last_input_at`；混有真实键入的照旧保守标脏。
- 新增：**自定义窗口标题随接续继承**——在总览里给窗口 ✎ 编辑过的标题，在「本窗接续 / 自动接续替换」（原生终端与视图窗口均含）后由新窗口沿用，不再退回自动生成标题；未编辑过标题的窗口照旧自动生成。「发送到新窗口」不继承。
- 测试：新增 term 提醒分两笔写 / 回车失败不确定且标脏 / 零提交不标脏 / 协议应答不标脏且混键入仍标脏 / 替换继承自定义标题（视图+终端）与无自定义标题不写 / ；auto_continue 184 项全过，全量 13 个测试文件通过。

## v1.3.9（2026-12-24 · 视图窗口纳入阈值提醒 + 自动接续文案精简 + 模块级 ?）

- 新增：**视图托管窗口纳入阈值提醒**——此前仅原生终端窗口生效。现视图窗口（`-p --input-format stream-json`）在忙窗达标时，Helm 经其 stdin 投递一条 stream-json user 消息（CLI 以 `queued_command` 在步骤边界吸收，不是用户输入行、不打断当前工具）；投递前复核 pid 与进程存活，写异常=交付不确定（禁止自动重发），进程退出/通道缺失=零提交（可重试）。
- 新增：提醒文案附**额度说明**——「本窗口最近 30 分钟已自动接续 X 次，上限 Y 次，还剩 Z 次；每次接续满 30 分钟后恢复对应额度」。
- 变更：自动接续页**文案精简**——明面只留一句话说明；标题旁新增 **?** 按钮，点击弹出完整机制说明（作用 / 阈值 / 阈值提醒 / 频率保护 / 参与范围 / 防循环 / 事件）。
- 变更：频率保护说明并入 ? 弹窗，明面只留「防失控：同一窗口最近 30 分钟最多自动接续 N 次；每次接续满 30 分钟后恢复 1 次额度」。
- 加固（GPT 复审整改）：视图 stdin 与用户消息共用逐进程写锁；提醒写入改为非阻塞 fd + 单调时钟截止的有界写（覆盖完整写入）；部分写入即标记该窗口输入通道 broken、后续写入一律拒绝（防残帧污染下一条消息）；普通用户消息恢复原文本流写入（不引入新的部分写路径）；拿到写锁后、写入前做完整提交前复核（开关/登记/事务标识/暂停/限频 + 实时窗口忙态/等待操作/草稿/待发/形态）；限频快照双重拦截；gen>=1 且接续后无助手活动的窗口不注入提醒（防止提醒诱导回复反过来解除 chain_paused）。
- 测试：补 uncertain 不重发 / zero_submit 冷却重试 / 形态不符 / 非零额度 / 满管道零提交 / 真实管道部分写入标记 broken 且后续拒绝 / queued_command 附件不计真实用户输入且不解锁 chain_paused / 接续后无进展不提醒（正向有进展放行）等回归。
- 实证（2026-12-24 真身测试）：隔离 HOME 下真实 CLI 忙窗（Bash sleep 中）经 stream-json stdin 注入 message，转录记录为 attachment(queued_command)（source_uuid=注入 uuid），非 user 行；工具未被中断（DONE 正常返回）；CLI result 的 user_message_uuids 含注入 uuid。
- 再加固（GPT v4 复审整改）：无法取得 stdin fd 的生产路径拒绝提交（不做无界回退）；恢复阻塞模式失败显式标记 broken；等待可写后的首字节前再复核一次（覆盖等待期间状态变化，关闭提醒/改档/暂停等一律零提交）；用户消息短写/写异常也标记 broken，后续提醒不得追加；补跨入口残帧隔离（broken 后重新查询再走 `_managed_send` 拒绝且对端无新增字节）、刷新异常 uncertain、首字节前复核取消、用户写失败阻断后续提醒等回归。
- 再加固（GPT v5 复审整改）：提交前复核后复查截止时间（慢复核不得越过截止再写）；提交前复核补事务身份（epoch/slot/generation）与实时用量/阈值复核；broken 通道在投递入口即拒绝（清晰报「已标记异常」）；补慢复核超时、身份/用量复核、跨入口 broken 拒绝等回归。
- 再加固（GPT v6 复审整改）：`os.write` 前统一复查单调时钟截止（视图每次写、终端复核后同样计入截止）；提交前复核改为「先耗时窗口查询、最后重读最新配置」两次校验（期间关闭提醒/调高阈值/事务身份变化一律零提交）；补查询期间关提醒/升档、epoch/slot 不符、终端慢复核超时等回归。
- 再加固（GPT v7 复审整改）：终端路径截止判断与视图统一为 `>=`；补「首块部分写出、第二轮可写但已过截止」的写前拦截回归（断言不再 os.write）与终端慢复核专属错误串断言。
- 测试：auto_continue 177 项全过；全量 13 个测试文件通过。

## v1.3.8（2026-12-24 · 阈值提醒 + 接续链防循环判据改造 + 频率可调）

- 新增：**阈值提醒**——自动接续页勾选项（默认勾选，仅原生终端窗口生效）：窗口上下文用量达到设定阈值且回合未结束时注入停等提醒，完成当前步后由自动接续接管。唯一发送判据=原始 token 整数精确比较 `used*100>=thr*limit`，绝不提前；含安全准入（暂停/定时任务/等待操作/输入草稿/shell/未知状态等不注入）、防重/重臂/冷却、崩溃恢复（交付不确定按已送达处理、禁止自动重发）、逐窗事务与事务标识校验。
- 修复：**接续一次后不再接续**——原防循环判据要求接续后必须有新的真实用户输入，无人值守长任务被永久停等。现改为：接续后有真实工作进展（最近一次接续后出现新助手回合）即放行再接续；只有「接续后毫无工作进展且无新用户输入」才暂停（防循环保留，在该窗口输入一句可立即恢复）。
- 新增：**频率上限可调**——自动接续页新增「频率保护」设置（每30分钟 1–12 次，默认由 2 放宽为 4）；提醒准入与接续判决共用同一限频函数；历史保留条数随上限扩展至 12。
- 修复：手动重试同时清提醒状态；事件流显示提醒类事件真实状态（不再显示为"失败"）；保存期间禁用勾选；提示文案限定原生终端适用范围。
- 新增：**关闭窗口二次确认**——任何状态、任何入口（列表小叉/右键菜单）关闭前均弹确认（此前静默等待窗口点小叉直接关闭，易误删），并注明会话转录保留可随时恢复。
- 测试：auto_continue 文件 149 项全过，全量 13 个测试文件通过。
- 补充（版本保持 1.3.8）：「频率保护」旁新增 ? 悬浮说明（上限/范围/达上限行为/自动恢复规则）；窗口状态文案由「30 分钟内已自动接续 2 次，已暂停」更正为「已达频率保护上限，暂不自动接续」。
- 已知限制（发布说明如实记录）：GPT 独立复审三轮对阈值提醒原生注入实现与接续链改造均给出「方向通过、暂不建议发版」意见，主要深水项为发送瞬间准入原子性、改档周期由配置驱动、提醒消息是否影响真实用户输入判定、空转回合与有效进展的区分等；本版按用户拍板发布，上述项列为已知限制并在后续版本继续整改。视图托管窗口（-p stream-json）不注入提醒（语义不符，记事件跳过）。


## v1.3.7（2026-12-23 · 原生终端信任页自动确认修复：等待输入就绪 + 方向键/回车分两次写入）

- 修复：**原生终端自动确认信任页仍停在「Quick safety check」页 / 误判 No, exit**——v1.3.6 的 `_term_auto_trust_watcher` 在确认页出现后立刻把 `\x1b[B\r` 一次写入。真机 PTY 探针（Claude Code 2.1.337）发现两处时序问题，且后果不同：
  1. **按键过早**（确认页出现 <0.3s 就发键）：高亮虽移到「Yes, I trust this folder」，回车却被判成「No, exit」，CLI 退出并报 `Claude Code didn't start because this folder isn't trusted`；
  2. **同 chunk 下发方向键+回车**：只移动高亮，回车不生效，确认页一直等待（用户截图即此状态，由 v1.3.6 的 `b'\x1b[B\r'` 造成）。
  现在 watcher 匹配到确认页后先 `AUTO_TRUST_READY_DELAY=0.6s` 等输入就绪，再写入 `\x1b[B`，等 `AUTO_TRUST_ARROW_GAP=0.4s` 后写入 `\r`。
- 验证：真机 PTY 探针（watcher 同节奏首见确认页 ~0.26s）——修复前 7/7 误判 `didn't start`（另打包端到端 3/3 同样卡住），修复后 ≥3/3 进入主界面；**打包产物端到端**（v1.3.7 构建出的 `ccview-server` 隔离 HOME + 端口 65499 `POST /api/term/new` 指向未信任目录）3/3 自动越过确认页进入主界面（`bypasspermissionson`）。
- 测试：`test_term_auto_trust_watcher_presses_yes_only_on_dialog` 断言两次写入 + 两个间隔（`AUTO_TRUST_READY_DELAY`、`AUTO_TRUST_ARROW_GAP`）；全量 13 个测试文件 275 项通过。

## v1.3.6（2026-12-23 · 原生终端默认信任：自动接续不再需要点「信任并继续」/ Yes Trust）

- 变更（用户令 2026-12-23 晚）：**原生终端默认允许信任**——新增 `TERM_TRUST_DEFAULT = True` 与 `_term_auto_trust_allowed(cwd)`；`_auto_eval_window` 的 `workspace_untrusted` 门、`_replace_window_with_prompt` 的 term+auto 防御、`_term_spawn` 的 `auto_trust` 判定统一改为默认放行。未信任目录的原生终端窗口起 CLI 后由 `_term_auto_trust_watcher` 自动确认 CLI 的「Quick safety check … trust this folder」确认页（等价用户手动选 Yes；不写 CLI 持久信任配置）。新建 `/api/term/new`、resume、自动接续替换的原生终端都覆盖；`TERM_TRUST_DEFAULT=False` 可恢复按目录同意（`trust_consents.json` + 「信任并继续」）的旧行为。
- 测试：`tests/test_auto_continue.py` 更新 3 项、新增 2 项（未信任目录默认放行 replace/eval；关闭默认时仍 blocked）；全量 13 文件 **275 项**通过。

## v1.3.5（2026-12-23 · UI 自测修复 + 定时任务状态 chip 及时清除）
- 修复：**侧栏窗口项的「🪝 钩子」徽章点击无效**——`#win-list` 的单击处理 `stopPropagation()` 把点击吃掉（只弹窗口内联菜单），document 层的「跳机制页」处理器收不到；现侧栏/总览的钩子徽章都会跳到「机制」tab，且不再同时打开窗口。
- 修复：**侧栏窗口双击打不开会话**——单击首次会把整张列表重渲染（菜单展开），第二次点击落在新 DOM 上，浏览器不再触发 `dblclick`；现第二次点击（`e.detail>=2`）直接打开该窗口并收起菜单。
- 本地自测：隔离 HOME + 独立端口（65400）+ Playwright/Chrome headless，9 个 tab、侧栏、弹窗、定时任务增改删、自动接续开关/阈值、路由/供应商弹窗、MCP 弹窗、记忆子页、会话字号、发送按钮等 58 项检查全过、0 控制台错误、0 非 2xx。
- 修复：**自定义定时任务的「定时任务」状态 chip 在短任务结束后残留**——投递提示原需 `age>45s` 才清（任务跑 <45s 时结束后仍显示最多 45 秒）；现记录 `seen_active`（确实看到窗口进入运行态），回合结束后立即清标。原生 `schedule_wakeup` 任务本来走 `active` 判定、结束即消失。
- 联动自测：新增 2 项回归（scheduled 状态挡自动接续→任务结束后恢复 ready；自定义任务 seen_active 后结束即清标）；全量 13 文件 **273 项**通过。UI 实测：定时任务执行中侧栏/总览 chip=定时任务、无旧常驻「⏱ 定时任务·已绑定」标签、state-dot=scheduled；追加回合结束+idle 后 chip 回「等待」、dot=waiting（0 报错）。

## v1.3.4（2026-12-23 · 原生终端自动接续修复 + 定时任务常驻标记移除）

- 修复：**新建窗口（尤其原生终端）刚登记就被自动接续轮询误清**——`_auto_continue_tick` 对 `cfg['windows']` 里在 `list_windows()` 找不到对应窗口的登记直接 pop；但 `list_windows()` 只读 `~/.claude/sessions/*.json`，而原生终端窗口启动时若停在「Quick safety check … trust this folder」确认页（家目录的信任只限当次会话、不落盘），在用户确认前不会写该文件（真机实测 68 秒后才确认）；3 秒轮询的 tick 随即把 `/api/term/new`（以及 `/api/session/new`、自动替换新窗）刚写入的登记清掉 → 窗口永久 `enrolled=false`，该窗口无法进入自动接续。现改为：`list_windows()` 暂未列出、但 `MANAGED` 中仍有 PID 一致的存活受管进程（`_managed_lookup`）时在 `AUTO_SPAWN_GRACE_SECONDS=300` 内保留登记，到点仍不可见则标 `paused_reason='startup_unseen'` 暂停（不静默删登记）；`_managed_lookup` 临时异常也不删登记；受管进程确认退出才清。
- 修复：**未信任目录的原生终端自动接续会卡在「信任此文件夹」确认页**——家目录的信任只限当次会话、不落盘；替换时 `_term_spawn(text=提示词)` 起的 CLI 会停在 `Quick safety check … trust this folder` 页等按键，无人值守永远不写转录 → 交付确认超时 `delivery_unknown`。现在**不代按、不自动确认信任**（安全边界留给用户）：`_auto_eval_window` / `_replace_window_with_prompt` 先用 `_claude_dir_trusted`（读 `~/.claude.json` 的 `projects[realpath(cwd)].hasTrustDialogAccepted`，读不到按未信任保守处理）预检，未信任的原生终端窗口返回 `workspace_untrusted` 并暂停该窗口、旧窗保留，自动接续页显示原因（用户先在该目录手动信任或改用视图窗口后可点「重试」）。已信任目录的原生终端自动接续不受影响（实测交付 1.1 秒）。
- 修复：**自动接续交付确认超时预算不足**——`AUTO_DELIVERY_TIMEOUT` 由 10 秒提高到 180 秒（实测快路径：已信任原生终端 ~1.1 秒、视图窗口 ~2.5 秒出转录；留长尾余量防止误判 `delivery_unknown`）。窗口形态保持不变：原生终端窗口替换走 `_term_spawn`（新窗仍为原生终端窗口），内部视图窗口走 `_spawn_managed` + `_managed_send`（新窗仍为视图窗口）。
- 修复：**槽位继承失败不再静默丢链**——旧窗已关闭但 `_auto_transfer_slot` 返回 None 时，为新窗口重建本批次登记并暂停（`paused_reason='slot_transfer_failed'` + failed 事件），自动接续页可见、可点「重试」；`_auto_register_new_window` 同一 PID 重复登记改为幂等（不刷新宽限起点/槽位/代次）；同 sid 不同 PID 不误继承（PID 不一致按旧登记清理）；tick 的 lookup 异常日志限频 ≥60 秒一条。
- 移除：**窗口常驻「⏱ 定时任务·已绑定 N·同项目 M」标记**（v1.3.3 新增）——同项目的每日/每周任务按 cwd 匹配所有窗口（`direct=false`），导致刚打开的普通会话也显示定时任务标记。现恢复为：只有窗口真正执行定时任务期间，状态 chip（`state=scheduled`，含用户手打任务文本与原生 `schedule_wakeup` 两种识别来源）才显示「定时任务」，任务结束自动消失；`list_windows().sched_tasks` 字段保留在 API（当前无 UI 消费）。自动接续页未纳入文案改为「当前窗口未纳入自动接续（可能尚未完成登记，或不属于本次开启批次…）」；新增原因 `workspace_untrusted` / `slot_transfer_failed` 文案。
- 新增：**自动接续页「信任并继续」按钮**——未信任目录的原生终端窗口行（`workspace_untrusted`）出现该按钮：点击后把用户对该目录的同意写入 `~/.config/claude-local-view/trust_consents.json`（`POST /api/auto_continue/trust`；**不写 Claude CLI 的 `~/.claude.json` 信任配置**），此后自动接续/替换该目录原生终端窗口时启用 `_term_auto_trust_watcher` 自动确认 CLI 的「Quick safety check … trust this folder」确认页（下移一项选 `Yes, I trust this folder` + 回车）；未点同意的目录仍按 `workspace_untrusted` 暂停、不代按。
- 修复：**定时任务「组合预览」窗口太小看不到**——`.compose-preview` 由 `max-height:140px` 改为 `min-height:180px; height:32vh; max-height:55vh; resize:vertical`（可向下拖动放大）。
- 测试：`tests/test_auto_continue.py` 新增 19 项（登记宽限/超宽限暂停幂等/lookup 异常不删/PID 不一致清理、延迟转录交付确认、信任目录判定/信任预检阻塞/信任通过、重复登记幂等、暂停不可见不自动恢复、槽位继承失败恢复、信任并继续同意/端点/watcher 按键/无同意被挡、交付超时下限等）；全量 13 个测试文件 271 项通过。

## v1.3.3（2026-12-22 · 定时任务常驻标记 + 自动接续纳入 + 接续提示词截断修复 + GPT 评审加固）

- 新增：**窗口常驻定时任务标记**——`list_windows()` 新增 `sched_tasks`（`_bound_scheduled_tasks`：原生任务按创建者 sid/pid 或项目 cwd 匹配、自定义任务按 windowSessionId/Pid 匹配，带 `direct` 直接/项目内区分）；左侧窗口项与总览窗口卡显示 `⏱ 定时任务` 常驻标签（hover 列出任务短名/类型/cron；有直接绑定显示直接任务数）——此前只有**正在执行**定时任务时状态 chip 才变蓝，空闲等待时看不到，用户无法确认该窗口已被识别为定时任务窗口。执行中的蓝色「定时任务」状态 chip 仍保留。
- 新增：**原生终端接续/resume 窗口也登记自动接续**——新增 `_auto_enroll_after_spawn`：`/api/term/new` 带 resume 与 `/api/term/resume` 成功后也登记（同一 sid 已登记则保留 slot_id/generation/recent_continues，仅换 pid/enrolled_at）；修复此前 resume 路径跳过登记导致 `enrolled=false`、整扇窗不参与自动接续的问题。
- 新增：**自动接续页手动「纳入自动接续」**——`POST /api/auto_continue/enroll`（`_auto_continue_enroll`，仅 Helm 托管窗口、经路由窗口拒绝、须开关已开启）+ 自动接续页未纳入窗口行按钮；旧窗口（如开关开启前的窗口）可手动登记。
- 修复：**接续提示词生成被截断（写到一半断句）**——`_llm_anthropic_call` 原先 `max_tokens=1400` 且丢弃 `stop_reason`；实测该模型返回 `content` 含 `thinking` 块、思考与正文共用 max_tokens 预算，1400 时 `stop_reason=max_tokens`、`output_tokens=1400`、正文在「计算机工程与应用（25–40%/」处断句，前端却当成功展示。现改为首次 `max_tokens=4000`，若 `stop_reason=='max_tokens'` 自动用 8000 重生成一次；仍截断则返回 `source='model_truncated'` + `truncated=True` + `warning`（自动接续不会使用非 `model` 来源；手动脉窗把 warning 显示在来源行）；`_llm_anthropic_call` 返回 `stop_reason/usage` 供判断；提示词要求补「必须完整写完，不要中途截断」。实测 4000 生成 1,551 字完整收尾、`stop_reason` 非 max_tokens。
- 加固（GPT 评审回执 `回执_20261222_ClaudeHelm接续提示词与定时任务保护.md` 7,885 B）：
  - 常驻标记区分**直接绑定**与**同项目继承**分别计数（`⏱ 定时任务·已绑定 N·同项目 M`，hover 分组）；`createdByPid` 增加 PID 复用护栏（任务已有明确 `createdBySessionId` 且与窗口冲突时不得只凭 PID 判直接绑定，涉及 `_native_task_in_scope` 与 `_bound_scheduled_tasks`）。
  - 接续提示词完整性收紧：`stop_reason` 正常结束白名单 `end_turn/stop_sequence/stop`，其余（缺失/未知/tool_use）标 `source='model_unverified'`+warning；仍截断标 `model_truncated`；空正文即使 `ok` 也升级预算重试；自动接续只接受 `source=='model'`（不通过完整性校验的提示词记失败不替换），手动弹窗显示 warning、复制需确认。
  - **手动接续提示词注入定时任务精简摘要**：`_manual_scheduled_summary(sid,pid,cwd)`（≤1200 字，后端按任务记录生成、直接绑定本窗口的任务才注入、同项目任务不串入；含任务ID/类型/归属/cron/`D−R`/`硬停`（从要求原文正则提取，缺失写未知）/上次触发/下次计划/状态 + 「到点前等待、不提前执行、不重复投递、不擅自收尾、不删或重建 cron」约束；超长显式列「未展开」不静默截断）；`/api/session/continuation` 传 `include_sched=True`，自动接续仍用完整版 `_auto_scheduled_context`，两处不重复。
  - 自动接续登记幂等：同 pid 重复 `_auto_enroll_after_spawn` 不再重置 `enrolled_at`；自动接续页自称「已纳入·待新回合」区分未满足新回合窗口。
- 测试：`tests/test_pending_and_task_window.py` 共 38 项、`tests/test_auto_continue.py` 共 82 项；全量 13 个测试文件通过。

## v1.3.2 Windows 预览版（2026-12-22 · x64 交叉构建 + 服务端跨平台适配）
- 隔离：**Windows 版与 macOS 版更新通道独立**——Windows 发布用单独 tag `windows-v*` 并标为 Pre-release（不占 macOS 的 `v*`、不进 `releases/latest`）；Windows 端 `/api/app/version` 不再请求 GitHub 发布接口，`/api/app/update/start|apply` 直接拒绝并提示到 Windows 专用发布页；前端 Contact 页显示 Windows 独立发布说明。

- 新增：**Windows 版构建链路与外壳**——`windows/HelmShell.csproj` + `windows/Program.cs`（WinForms + WebView2，拉起 `ccview-server.exe`、校验 `instance_token` 后加载 `http://127.0.0.1:8765`，托管 WebView2 用户数据到 `%LOCALAPPDATA%\ClaudeHelm\WebView2`，关闭时结束本实例服务）；`windows/build_windows.sh` 在 Linux x86_64 + Wine 上一次性构建 `Claude Helm.exe` + `ccview-server.exe` + zip（不需要 Windows 机器）。
- 修复：**server.py Windows 兼容**——`fcntl`/`pty`/`termios` 可选导入；`_pid_alive` 改用 `OpenProcess` + `GetExitCodeProcess`（Windows 上 `os.kill(pid, 0)` 会直接终止进程）；`_proc_terminate` Windows 走 `taskkill /T /F` 结束进程树（`.cmd` 包装的 CLI）；CLI 查找补 `%USERPROFILE%\.local\bin\claude.exe|cmd`、`%APPDATA%\npm\claude.cmd`；子进程 `CREATE_NO_WINDOW`；初始化引导 Windows 走 npm/PowerShell 安装脚本；`HOME_PROJECT_KEY` 改为逐字符替换以匹配 Windows 项目目录 `C--Users-xxx`；静态文件越界校验改用 `Path.is_relative_to`（原 `/` 前缀在 Windows 下导致首页 403）；`_app_version_state` 非 macOS 优先提示仅 macOS 支持应用内更新。
- 限制（Windows 预览版）：原生终端窗口（PTY）暂不可用（需另做 ConPTY，`_term_resume` 也会先拒绝避免误关窗口）；外部既有 CLI 窗口的关闭/中断/替换被拒绝（无法按启动时间复核身份）；跨会话 UDS 消息不可用；应用内更新仅 macOS。前端在 Windows 下隐藏「原生终端接续」菜单。
- 验证：macOS 全量 13 个测试文件通过；L40（Ubuntu 24.04 x86_64 + Wine 9.0）交叉构建成功，并在 Wine 下实测 `ccview-server.exe`：静态页/诊断/路由/任务/MCP/记忆/会话新建·发送·中断·关闭（模拟 CLI）；真实 Windows 上外壳与 WebView2 渲染【待核】。


## v1.3.2 补丁（2026-12-22 · 更新检查在系统代理限流下自动直连重试）

- 修复：**应用内检查更新报「GitHub API 访问受限（可能限流）」**——系统 HTTP 代理的出口 IP 被多用户共享，GitHub API 匿名额度（60 次/小时/IP）用尽时返回 403；同一 API 本机直连正常。现在 `_app_http_get` 在收到 HTTP 403/429 时自动绕过系统代理直连重试一次（`_app_open_url` 新增 `direct` 选项，使用 `ProxyHandler({})`）；其他错误不重试。本机实测更新接口可正常取到 Release 数据（3 个资产）。
- 测试：`tests/test_app_update.py` 新增 3 项（403 限流重试直连、404 不重试、direct 禁用代理），该文件 44 项通过。

## v1.3.1 补丁（2026-12-22 · 自动接续携带原生定时任务状态）

- 修复：**原生 Claude Code 定时任务的窗口归属**——此前只按 `createdBySessionId/createdByPid` 匹配；创建者会话退出后（两个真实任务由 12-14 会话 06f2d3fa / pid 3552 创建，12-22 10:25 实际在新会话 6879ba18 触发），绑定恒为空，「原生任务不自动接续」和「接续携带任务上下文」对真实任务都不生效。现在 `_native_tasks_for_window` 同时按 `createdInProject` 与窗口 `cwd` 匹配项目内任务；`_sched_busy_fresh` 的刚触发 10s 宽限与 `_auto_scheduled_context` 均按项目口径识别。
- 变更：**自动接续不再静态禁止原生定时任务窗口**——原生/自定义任务窗口在空闲等待下一次触发时可正常自动接续（用户 2026-12-22 令：每次接续都把定时任务状态加进接续提示词，任务就不丢）。正在执行中的任务仍由 `state=scheduled`、`_sched_busy_fresh`、`_auto_gate_claim` 互斥门拦截，不会被替换打断。
- 新增：**接续提示词里的定时任务状态字段**——原生任务：类型（每日/每周/一次性）、中文计划（每天 08:37 / 每周五 18:07）、时间窗（创建→到期、剩余小时）、上次触发、下次计划（按 cron 计算 + 距今）、还要做、最近进度（转录中上次定时任务执行的末条助手回复节选，未核实）；自定义任务同步补「还要做」。自动接续快照新增 `cwd` 并传给 `_auto_scheduled_context`。
- 测试：`tests/test_auto_continue.py` 77 项通过（新增项目绑定/上下文时间窗与进度/worker 携带 2 项，改写原原生阻止 2 项）；全量 13 个测试文件 **234 项通过**。

## v1.3.1 补丁（2026-12-22 · ime-patch v3：WKWebView 回车提交丢字修复）

- 修复：**WKWebView 中文输入法下打英文再回车被吞**。2026-12-22 真机事件抓取确认 WebKit 提交顺序为 `compositionend(data='')` → `input(insertText, data='gpt')`（且 Enter 仍按住时 `_keyDownSeen=true`，xterm 原 `_inputEvent` 会丢弃该 insertText）；v2 把空 data 判为取消并清空 textarea，导致三个英文被吞。v3 在空 `compositionend` 时只挂一个 350ms 的 `pendingCommit`，由紧接的 `input(insertText)` 自己 `triggerDataEvent` 提交并清空 textarea；取消路径（Backspace/Esc 无后续 insertText）静默过期。未安装诊断脚本已移除。
- 测试：无头 Chrome 合成 WebKit 真实序列（`compositionend('')` → `input(insertText, composed:true)`）v2 复现丢字 `[]`、v3 得 `['gpt']`；v3 同时通过 Chrome 式提交（`compositionend('你好')`+回显）、取消、普通 insertText、中文整句提交+回车 4 个回归场景。真机 WKWebView 复测【待核】（需 ⌘R 后由用户复现确认）。


## v1.3.1 补丁（2026-12-22 · 定时任务接续 + GPT 评审加固 + 吉祥物）

- 新增：**自动接续携带定时任务状态恢复上下文**——自动接续提示词后附「定时任务状态恢复上下文（不是新的执行命令）」：自定义任务与原生任务的任务 ID、计划/时间窗（含开始/结束/剩余分钟与小时）、当前状态（已计划/已触发但完成状态未知/周期任务）、上次触发与结果、任务要求原文（4000 字上限并标注截断）、进度来源；明确等待未到时间、不重复已完成、无法确认则等待核实，禁止提前执行、重复执行、自行重建/改计划或扩大授权。一次性任务已触发但未到结束时间仍携带（已触发≠已完成）。
- 新增：**自定义定时任务绑定迁移**——窗口替换成功后把旧 sid/pid 绑定的自定义任务迁移到新窗口（原子写 + 写前快照；失败返回状态、记录 `pending_task_migration.json` 并暂停新槽位自动接续）；多代替换 lineage 根会话唯一跟随校验；原生 Claude Code 定时任务跨会话调度接管未证实 → 窗口绑定原生任务时保守禁止自动接续（保留旧进程），不再仅靠接续上下文兜底。
- 修复：**上轮 GPT 审计 P0 项**——互斥门改为逐 token 租约（sched token 24h、auto token 600s）与单调时钟；auto 权取得改为「锁内读门+投递代次 → 锁外现场复核 → 锁内校验代次并占用 → 占用后再复核」并在替换入口/关旧窗前校验所有权；auto 权在全局替换锁内取得避免锁等待耗尽租约；定时任务让行改为可恢复延期（保留原触发 key、20 秒等待超时后 10 分钟内同一次触发重试一次不重复执行）；关闭旧窗前的现场复核改为严格新鲜读取（状态记录/转录/原生任务/投递记录异常或缺失一律按「状态未知」拒绝关窗）。
- 修复：**Claude Code 吉祥物（Clawd）在 Helm 原生终端里显黑**——`_term_spawn` 的 PTY 环境设置 `TERM_PROGRAM=Apple_Terminal`（仅此一项，真实 CLI PTY 抓包证实走 `▗▖▘▝` 简化画法与橙色底，无 `48;2;0;0;0` 黑底块、仍 24-bit RGB）；`~/.local/bin/claude` shim 增加缺省回退（已有 TERM_PROGRAM 不改，不补版本号），新建原生终端窗口即生效。
- 测试：新增 `ScheduledGateTests` 16 项、`ScheduledContextTests` 6 项、`test_spawn_env_mimics_terminal_app_for_mascot` 等；全量 13 个测试文件 **232 项通过**。GPT 2026-12-22 整体方案评审回执（32,389 B）要求的 P0 中，除「真机 12 小时验收」外均已落地或改为保守拒绝；真实 CLI 吉祥物抓包已做，定时任务跨会话触发真机验收仍标【待核】。

## v1.3.1 补丁（2026-12-22 · 修复审计 P0-08）

- 修复：**定时任务与自动接续的窗口级原子互斥（审计 P0-08）**——新增 `SCHED_AUTO_GATE` 窗口级互斥门：定时任务投递（自定义任务调度器 / 手动立即执行）先取得 sched 权，自动接续在生成复核通过后、起新进程前取得 auto 权。定时任务已取得执行权时自动接续零派发（不建新窗、不关旧窗、不计失败）；自动接续已派发时定时任务短暂等待其事务结束后再投递，若原窗口已被同槽位替换则沿 `lineage` 跟随到新窗；等待超时则本次让行（`auto_continuation_in_flight`，不并发重复执行）。定时任务入队/被收回/投递失败均同步释放或保留互斥权。补强定时任务即时证据：自定义任务投出后 10s 过渡宽限、原生任务 `lastFiredAt` 刚触发的宽限、新旧交接各阶段（候选/生成/派发前/交付等待/关闭前）现场复核；关闭旧窗前若发现定时任务执行中则保留双方。新增 11 项回归（`ScheduledGateTests` + `ReplaceTests`），全套 219 项通过。

## v1.3.1 补丁（2026-12-22 凌晨）

- 新增：**「自动接续」模块**——顶部新增独立 tab：总开关 + 60%–90% 阈值滑块。开启后仅对之后新建的 Helm 窗口（视图托管 / 原生终端）登记自动接续；原窗口位置替换接续并保持原窗口形态、cwd/模型/权限，强制直连（不自动切换双层路由）。触发前校验原始状态 idle、回合结束、无未完成工具/待发消息/输入框草稿/PTY 未提交输入、无 API 错误/定时任务执行/路由注入、原始 token 严格达阈值、静默 10s、登记后新回合、自动接续链与 30 分钟频率保护；生成提示词后与替换前复核新鲜度；新进程须在转录中确认收到本次提示词才允许关闭旧窗；旧窗关闭只走精确受管关闭、超时不强杀、不回退外部终止；交付不确定/旧窗关闭失败/交接期间状态变化均保留双方并暂停该槽位、禁止自动回滚已接收的新窗；本地摘要兜底不自动接续。配置/状态原子写、写前快照、revision 乐观锁；新增 HTTP `GET/POST /api/auto_continue`、`POST /api/auto_continue/retry`、`POST /api/auto_continue/draft`；新增 `tests/test_auto_continue.py`（51 项离线回归，含隔离 HOME 真实 server 子进程 API 与快照/跨源测试），全套 207 项通过。
- 新增：**左侧栏自动接续状态条**——开关激活后左侧栏常驻显示「♻ 已自动开启 XX% 自动接续」，点击直达「自动接续」模块；关闭后自动隐藏。
- 改进：**原生终端不再弹出「输出历史有缺口」提示条**——按用户要求静默处理 `event: gap`（仅写浏览器控制台备查），避免首次挂载或环形缓冲滚动时反复提示；终端断线/退出/输入发送失败等其他提示保持不变。
- 边界：服务端 `server.py` 改动需重新构建 App 并重启后生效；当前运行实例/会话不被本轮改动中断。已实现但尚未做真实 CLI 大上下文真机验收（留维护窗口）。

## v1.3.1 补丁（2026-12-21 深夜）

- 变更：**左侧窗口列表不再展示后台任务**（用户令：左边不需要展示任何后台任务）——`renderWindows` 只列交互窗口，不再输出「后台任务」分组与「有 N 条后台任务记录未显示 / 恢复显示」行；后台任务记录仍保留在数据与总览页。
- 改进：**后台任务记录可以真正移除（归档）**——总览窗口卡 / 菜单里的「移除」对已停止/已完成的后台任务调用新接口 `POST /api/jobs/archive`，把 `~/.claude/jobs/<id>` 目录移入 `~/.config/claude-local-view/job_archive/`（不删原始文件，可恢复），列表里永久消失；仍在运行的任务仍只做列表隐藏。服务端同时把 `stopped` 记录与 `done` 一样纳入「超过 1 天不再列出」的自动过滤。
- 修复：**路由页 API Key 悬停显示 / 移开隐藏**——编辑已有供应商时先取回已保存的 API Key 填入密码框（默认小黑点；鼠标悬停显明文、移开或失焦恢复小黑点；`x` 关闭编辑弹窗时清空内存里的明文）；「双层路由」决策层/执行层的 API Key 输入框同样改为默认密码框、悬停显明文/移开恢复，并预填已保存的 key（无此行为时只是把占位符提示显示在密码框上）。新增本机回环 POST `POST /api/providers/key`、`POST /api/route/layer_key`（仅同源 POST，返回给本机页面、不写日志）。
- 边界：新增接口沿用 `_origin_ok` 同源校验（Host 必须为本机回环、Origin 与 Host 一致）；明文 Key 只在本机页面与已保存配置之间往返。

## v1.3.1 补丁（2026-12-21 晚）

- 修复：**执行中左侧窗口列表持续抖动**——`fetchWindows` 的结构签名此前含每轮都会变的 `mtime` / 上下文百分比 / 状态原因和每分钟时间桶，导致运行中每 2 秒整表重绘（状态点脉冲动画重启、DOM 重建）。现结构签名只含实际显示的结构字段；上下文百分比/进度条与总览卡片状态原因改为原地更新（`_patchWinVolatile` + `data-ctx-win` / `data-reason-win`），每分钟仅刷新总览相对时间；`fetchDiag` 同样做签名去重，不再每轮重写诊断条 DOM。
- 新增：**新建原生终端窗口启动进度**——弹窗内显示旋转指示 + 当前阶段 + 已等待秒数（启动原生终端进程 → 等待终端窗口就绪）；终端视图挂载后到首批输出前显示全屏启动遮罩（含已等待秒数），首批输出到达或进程退出即隐藏，免得看起来像卡死。
- 改进：**接续入口合并为一个**——窗口菜单与右键菜单里的「新窗接续 / 本窗接续」两项合并为「接续（生成提示词）…」，点开后在接续弹窗里再选「发送到新窗口」或「本窗接续…」（弹窗内两选项与清空本窗口/填入本窗口行为不变）。
- 边界：仅前端静态文件（`static/app.js`、`static/index.html`、`static/style.css`）改动，服务端接口与既有测试不变。

## v1.3.0（2026-12-21）

- 新增：**原生终端窗口（实验）**——新建窗口弹窗新增「原生终端窗口（实验）」勾选：在 Helm 会话页整块嵌一个真终端（后端用 Python 标准库 `pty` 起真 `claude` 交互式 TUI，前端 xterm.js 原样渲染终端字节流；画面/输入框/权限弹窗/斜杠菜单/spinner 都是 CLI 自己画的，不是「CLI 复刻」重绘）。支持新会话（`--session-id`）与 `claude --resume` 接续（窗口功能菜单「原生终端接续（实验）」：先结束原窗进程，再用真终端打开同一会话）；沿用供应商 / 模型 / 双层路由 / 跳过权限设置。
- 新增：**终端窗口的 I/O 端点与回放**——输出走 SSE `GET /api/term/stream`（HTTP/1.1 chunked，1 MB 环形缓冲先回放后实时推送，`Last-Event-ID` 续传，刷新页面可重放当前画面）；输入走 `POST /api/term/input`（base64 字节）、尺寸走 `POST /api/term/resize`（`TIOCSWINSZ` 跟随窗口缩放）；新建 `POST /api/term/new`、接续 `POST /api/term/resume`；关闭沿用既有 `/api/session/close`（进程回收）。xterm.js + addon-fit（MIT）vendor 于 `static/vendor/xterm/`，无 CDN 依赖。
- 新增：**窗口列表/总览标记「原生终端」**；终端窗口的「发送/中断」走终端语义（文本 + 回车写入 PTY，停止发 Ctrl+C）；窗口菜单支持对此类窗口直接关闭/收回。
- 新增：**新建窗口的「原生终端窗口（实验）」默认选项**——该勾选旁加「默认开启」勾选（存 `helm_nw_term_default`，与「经双层路由 / 跳过权限确认」默认项同一交互）：未设置过时默认开（打开新建窗口弹窗即自动勾选原生终端），取消「默认开启」即记住关闭。
- 改进：**待发消息按原生 CLI 方式「步骤间隙自动插入」（mid-turn 队列）**——此前窗口忙时发的消息要等整轮任务结束才投递；现在后端在回合进行中一旦检测到步骤边界（转录出现新的 assistant/user 行，或 CLI 吸收了上一条的 `queue-operation remove`）就把队首待发消息交给 CLI（CLI 原生以 `queued_command` 中途注入，在下一个工具结果后生效），逐条按边界插入，空闲时立即投递。转录解析器把 `attachment.queued_command` 还原为用户消息（uuid = 原消息 uuid），中途插入的消息在会话流中按吸收位置转亮显示。
- 改进：**输入框按键**——`↑/↓`：有未发出（待发）消息时先收回输入框编辑（再按继续走输入历史，两功能共用一个键）；`Esc`：把待发队列第一条未被接收的消息立即发出，再按一次发下一条（新增 `POST /api/session/queue/flush`）。输入框占位符与底部提示同步更新。
- 新增 `tests/test_mid_turn_queue.py`（4 项：queued_command 解析与 uuid、步骤边界检测）；`tests/test_pending_and_task_window.py` 按新语义更新并新增「Esc 逐条发」回归（28 项），全套 145 项通过。
- 修复：**会话页顶部横幅的 Claude Code 版本号不再写死 `v1.0.0`**——改为读取当前会话转录里的 CLI 版本（无转录版本时回退本机已装 CLI 版本），显示如 `Claude Code v2.1.337`；切换会话/子代理/占位页时同步刷新。
- 边界：原生终端窗口仅支持 macOS / Linux（Windows 需另做 ConPTY）；暂不支持图片消息；终端窗口内字号随全局对话字号，不单独可调。
- 新增 `tests/test_term_window.py`（17 项离线回归：输入/尺寸端点校验、SSE 头/回放/退出事件与 404、终端窗口发送/图片拒绝/Ctrl+C 中断、spawn 参数与平台校验），全套 140 项通过。

## v1.2.0（2026-12-21）

- 新增：**左侧窗口状态新增蓝色「定时任务」**——窗口正在执行定时任务（原生 Claude 定时任务唤醒 / 本视图自定义定时任务投递）时，侧栏、总览窗口卡与会话头显示蓝色「定时任务」状态（蓝点 + 蓝底徽标 + 蓝色边框）与任务短名；此前原生定时任务的唤醒消息是 `isMeta + wakeupSource=schedule_wakeup`，解析时被当作普通 meta 跳过，窗口只显示「运行中」，现在从转录正确识别（唤醒消息滑出 256KB 尾部窗口的长回合会向后回溯最多 8MB 并缓存本轮来源），真人发新消息或回合结束后自动恢复常规状态。
- 新增：**一次性定时任务执行后自动归档、24 小时后自动删除**——本视图一次性任务经调度器成功触发后自动从活动任务列表移除；原生 Claude 一次性任务（`recurring: false`）已触发后从 `~/.claude/scheduled_tasks.json` 移除（写前自动快照）。两者都写入 `~/.config/claude-local-view/task_archive.json`，在「定时任务」页显示「已归档的一次性任务」（标题、来源、执行/归档/自动删除时间），归档超过 24 小时自动清除；每日 / 每周任务、未触发的一次性任务与手动「立即执行」不受影响。原生一次性任务在任务卡上标记为「一次性任务」。
- 新增：`tests/test_pending_and_task_window.py` 新增 4 项回归（定时任务唤醒 meta 识别及长回合尾部回溯、一次性任务归档与 24 小时自动清除、原生一次性任务归档与快照、手动执行不消耗/不归档），全套 123 项通过。

## v1.1.0（2026-12-20）

- 新增：**Contact me 页：Claude Helm 应用版本检测与自动更新**——读取 GitHub 最新 Release，显示当前/最新版本；发现新版本时 Contact me 页签出现红点，可「立即更新」：只接受白名单 GitHub 域名并逐跳校验重定向 → 下载到 `~/.config/claude-local-view/updates/` → 用内置公钥验证 `SHA256SUMS.txt.sig` 与 `SHA256SUMS.txt` → 挂载 DMG、校验版本/应用标识/`codesign --verify --deep --strict` → 暂存；确认后独立更新器等待旧 App 退出，把新 App 预复制到同卷并再次校验签名/版本/标识，独立备份旧包（含 `updates/restore_backup.sh`），用随包 `helm-swap` 的 `renamex_np(RENAME_SWAP)` 原子换位、以精确 PID 启动，核对 `/api/diagnostics` 的 `app_version` 与 `app_pid` 才判成功；失败自动换回旧版（`rollback=ok/failed` 如实上报）。不支持原子交换、缺少签名/校验值或校验失败时拒绝更新。只替换 `.app`，配置、会话与 WebView localStorage 不变；源码运行模式提示手动下载 / `git pull`。
- 修复：**断网 / 上游 API 错误时聊天窗可能一直显示“正在思考…”**——`_parse_events` 将 `isApiErrorMessage` 识别为独立错误消息（红色 API 请求失败样式）；`_classify_interactive` 在 session 状态滞后 `busy` 但转录已出现 API 错误/回合结束时转为等待并停止转圈；本地预览版高于发布通道时只显示“本地/预览版（发布通道最新 vX）”不提示更新。新增 `tests/test_api_error_state.py` 6 项回归。
- 新增：**更新安全加固**——`/api/app/update/apply` 强制一次性确认令牌 + 版本绑定 + 活跃窗口/待发消息/未知状态确认；`/api/app/quit` 仅允许应用阶段事务；写接口 `Host/Origin` 精确同源校验；Swift 壳校验服务实例 token、主框架与本机来源；最终安装前验签本地 `signed_checksums`、重算并用已签名 DMG 重新暂存校验；暂存有效期 24h；重启恢复核对中断事务（旧版/新版/异常）；清理严格限定 `updates` 直接子目录并拒绝符号链接；配置快照 `chmod 700` 失败即中止；下载/错误响应有总时限与尺寸上限；过期缓存不可自动安装；跨进程 flock 锁并传给 helper；不支持的原子交换直接拒绝；失败与恢复结果如实入 `last_apply.txt`。
- 新增：**独立发布签名**——`RELEASE_PUBKEY.pem` 内置公钥，`SHA256SUMS.txt.sig` 由发布私钥签名（私钥默认 `~/.config/claude-helm-release-signing-key.pem`，不进仓库）；App 安装前强制验签（openssl 不可用/签名不存在均拒绝）。
- 新增：`macos/desktop.swift` 传入 App 路径/版本/PID/服务实例 token，并注册 WKWebView `helm` 消息桥（仅信任主框架 + `127.0.0.1:8765`）；`VERSION` 统一版本号；`/api/diagnostics` 返回 `app_version` / `app_pid` / `instance_token`；新增 `macos/helm_swap.swift`（原子交换 + NSWorkspace 精确 PID 启动）。
- 新增：`tests/test_app_update.py`（41 项离线回归：版本比较、精确资产名、资产主机白名单、发布签名真实 OpenSSL 验签/篡改拒绝、SHA-256 校验、暂存版本/标识/签名校验、过期缓存与 24h 暂存过期拒绝、source/frozen 模式、确认令牌/版本/活跃工作拒绝、跨进程锁/清理与符号链接边界、初始事务恢复、回滚失败恢复不误报成功、helper 原子交换成功/健康失败回滚/版本不符回滚/缺原子工具拒绝、真实 OpenSSL 与真实签名 App 包验证、Origin 精确校验、`/api/app/version` HTTP 路由）；全套 119 项通过。
- 新增：**真实端到端验收与恢复脚本**——隔离 HOME/Applications/端口下真实构建 1.0.0 → 1.1.0 经 Swift App + 服务 + 签名发布包 + 原子交换 + `helm-swap health`（版本与 PID）+ 重启 1.1.0 成功（如 `updates/last_apply.txt` ok=1、旧 1.0.0 独立备份、staged 清理）；`updates/restore_backup.sh` 幂等恢复旧版并在备份损坏时拒绝；真实签名 App 包自动回滚通过。
- 新增：`scripts/build_release.py`（默认先跑全量测试；PyInstaller onedir + Swift 壳定向 macOS 11 + `helm-swap` + 签名校验 + DMG + 仅按本次实测产物生成 `SHA256SUMS.txt` 与 `SHA256SUMS.txt.sig`；`--publish` 仅允许 `main`，发布前预检 gh/私钥/工作区，标签冲突在提交前拒绝，推送后创建 GitHub Release 上传三件套）；补充 `macos/AppIcon.icns`、`macos/helm_swap.swift`、`RELEASE_PUBKEY.pem` 与 `VERSION`。
- 新增：**会话窗格「停止」按钮**——输入框「发送」左侧新增「停止」，当前窗口正在执行（运行中/执行定时任务）时可用；托管窗口通过 Claude Code stream-json 协议发送 `interrupt` 控制请求（不结束进程，之后可继续发消息），外部 CLI 窗口在身份复核（pid + 启动时间 + 命令行）通过后发送 SIGINT。
- 新增：**左侧窗口「窗口功能」菜单补上「关闭窗口」**——外部 CLI 窗口的窗口功能菜单此前只有 4 项（打开会话 / 新窗接续 / 本窗接续 / 压缩当前会话），现在也含「关闭窗口」：复核进程身份后发送 SIGTERM，确认退出才算成功（会话转录保留）；托管窗口关闭逻辑不变。
- 新增：**Contact me 页：Claude Code CLI 版本检测与更新**——自动检测本机 CLI 版本并与 npm registry 最新版比对（缓存 6 小时）；发现新版本时在该页提示「发现新版本 … 是否更新？」（「立即更新」经二次确认后执行 `claude update` 并展示输出；「暂不」记住忽略该版本），顶栏 Contact me 页签出现红点提示。
- 新增：`tests/test_session_controls_and_cli_version.py`（16 项离线回归：托管/外部窗口停止、外部窗口关闭与身份拒绝、版本比较/联网失败/缺失 CLI、`claude update` 成功与失败）。
- 新增：**首次使用初始化**——打开时先检测本机是否已安装 Claude Code CLI：已安装直接进入正常界面；未安装则显示初始化引导（4 步：可选前置组件 → 自动安装 Claude Code CLI → 自动基础配置 → 填写 API 与供应商）。进度区有进度条、当前步骤、百分比与精简日志（实时滚动）；前置组件（Git / Node.js / npm）先检测，缺失且勾选的可用 Homebrew 自动装、无 Homebrew 时提示手动；CLI 优先用 npm 安装，否则走官方安装脚本；安装后自动建立配置目录并重新检测版本，随后弹出供应商表单（名称 / 请求地址 / API Key / 模型），保存并应用后进入工作台（可跳过，稍后在路由页配置）；失败显示错误与「重试 / 稍后手动处理」。
- 新增：**记忆与 Skills 一键「精简优化」**——在「记忆与 Skills」页新增「✨ 精简优化」按钮（带 `优化` 标志）：点击后用本机 Claude Code CLI 只读分析当前记忆与 Skills 的冗余 / 重复 / 可融合处；弹窗实时显示优化进度（已用时间、步骤数、最近查看/分析日志）；完成后展示总结、优化建议列表与将修改的文件清单；**用户二次确认**（「确认应用优化」→ 是否确定应用优化？）后才写入/合并/删除，修改前自动快照到 `~/.claude/snapshot-*-memory-optimize/`（`memory/` + `skills/` 全量备份）；仅允许修改记忆目录与 Skills 目录内的 `.md` 文件，越界路径与符号链接逃逸一律拒绝；支持取消优化。
- 新增：**定时任务卡支持编辑与删除**——每张任务卡新增「✎ 编辑」「删除」：原生 Claude Code 任务可编辑**任务标题**（存 `~/.config/claude-local-view/task_titles.json`）与任务内容（prompt 写回 `~/.claude/scheduled_tasks.json`，写前自动快照 `snapshot-*-task-edit`/`snapshot-*-task-delete`）；本视图自定义任务可编辑标题/描述/资源/「注入守则」勾选。原生任务卡新增**类型标记**（每日任务 / 每周任务 / 定时任务，按 cron 判定）并显示任务标题；自定义任务标记统一为「每日任务 / 每周任务 / 一次性任务」。删除一律弹二次确认「是否确定删除定时任务「…」？」并按 id 清理标题记录。
- 优化：**定时任务分为三类（一次性 / 每日 / 每周）**——「＋ 新增定时任务」= 一次性任务，只选「开始日期时间 → 结束日期时间」，在时间窗内触发一次（不设频率；窗口内失败可重试，成功后不再重复，过期显示「已过期」）；「＋ 每日任务」= 选每天触发时间（HH:MM）；「＋ 每周任务」= 选星期几 + 时间（HH:MM）。后端新增 `kind` 字段与一次性调度逻辑，任务卡分别显示一次性/每日/每周、已执行/已过期与「机制已注入」标记。
- 新增：**定时任务可注入「定时/自动任务自行推进守则」**——任务弹窗里新增默认勾选的小块「注入『定时/自动任务自行推进守则』」：勾上后，发给窗口的任务内容会自动附带定时执行机制（任务状态文件 / 每 tick 决策环 / 失败降级 / 红线 / 无人值守；内置通用版守则，面向所有用户、不含任何 GPT/外部工具角色），组合预览同步显示；第一次点击该块会弹小窗解释机制是什么，可勾「以后都不再提醒」（`localStorage` 持久化）。
- 改进：**会话消息接收态（仿原生 Claude Code 窗格）**——发出的消息立刻在会话流末尾以灰色（`待接收`）显示；等 Claude Code 真正接收（转录里出现该用户消息行）后自动转为正常亮色。不显示「已发送，等待回复」等状态文字，也不加输入框上方的消息堆积框。Claude 忙时消息先进入后端待发送队列，窗口空闲后按先后顺序自动投递；按 **Esc**（焦点在输入框、会话区或发送按钮都可以）可把尚未投递的消息（含粘贴图片）统一收回输入框重新编辑。
- 新增：**会话窗格字号调节**——会话标题右侧 `A− 13 A+`（11–20px，`localStorage` 持久化）。只影响对话内容（消息、思考、工具过程、折叠执行组），顶部 Claude Code 版本 / 模型 / 元信息与输入框保持原字号；改字号后右侧缩略条自动重算。
- 新增：**会话右侧绿色缩略条**——竖条带格子刻度，按内容中的位置与长度用绿色线段标出我们发出的消息（待接收态为半透明绿），点击轨道可按比例跳转到会话对应位置。
- 修复：总览窗口卡点击「✎ 编辑」后，再点标题编辑框会误跳进会话页；现在编辑态内点击只编辑标题，不再触发打开会话。
- 升级：**新增定时任务改为直接选日期与时间**——弹窗内直接选「开始日期时间 / 结束日期时间」（`datetime-local`）与频率，自动生成 cron 规则并显示可读范围（不再要求手填 cron 格式，cron 输入框改为只读汇总）；后端新增 `startAt` / `endAt` 时间窗（分钟对齐、含结束分钟），调度器只在窗口内触发，任务卡显示定时范围与「已过期」标记；旧任务无起止时间仍持续有效。
- 新增：定时任务页新增 **「＋ 每日任务」/「＋ 每周任务」** 快捷按钮：分别预填「每天 09:00」与「每周一 09:00」的起止日期时间与频率，仍可改任意日期时间后再保存。
- 新增：**左侧窗口列表可折叠**（侧栏右上角 `‹` / 折叠后 `›`，状态记在 `localStorage`）。
- 改进：**左侧窗口顺序固定按打开时间（先开后开）排列**，不再随运行状态或最近活动来回跳动；后台任务固定排在交互窗口之后。
- 新增：窗口状态「**执行定时任务**」——自定义定时任务投递到某窗口、或原生 Claude 定时任务正在该会话中运行时，窗口卡/侧栏显示该状态与任务名，完成后自动恢复。
- 改进：窗口处于「需要你操作」时不再把新消息扣在待发送队列；只在窗口确实在跑上一轮（running）时排队，避免回复永久发不出去。
- 修复：**任务页 / 机制页不再因「桌面」文件夹授权未决而卡住**——之前这两个接口同步读取 `~/Desktop/gpt_handoff/...`，重装或重签名后 macOS 弹出「想访问桌面文件夹」授权框未被点击时，`open()` 会一直阻塞，整页空白（任务/机制请求一直不返回）。现在桌面相关内容改由后台线程每 15 秒刷新缓存（任务运行状态、机制文档、决策/回执列表），接口只取缓存立即返回；授权点「允许」后最多 15 秒自动补齐。App 启动时即发起授权检查，授权框在启动时就会提示。
- 新增：`tests/test_onboarding.py`（5 项离线回归：缺 CLI 判定初始化 / 已装 CLI 不进初始化 / 模拟 npm 安装 + 自动配置 / 无 npm·curl 报错 / Homebrew 装前置组件）。
- 新增：`tests/test_memory_optimize.py`（6 项离线回归：只读提示词含全部文件路径且不提议 token / 方案 JSON 解析 / 越界路径与符号链接拒绝 / 应用修改+快照+仅限 .md / 流式事件进度解析 / CLI 缺失报错）。
- 新增：`tests/test_pending_and_task_window.py`（**23 项**离线回归：忙时排队与空闲投递、单窗口串行门闩、待发送收回文本与图片、uuid 透传与 client_msg_id 幂等、投递失败标记、定时时间窗与创建校验、调度器窗口校验、定时任务执行状态、转录回合结束判定、桌面缓存不阻塞、一次性/每日/每周任务 kinds、一次性只触发一次、失败窗口内重试、手动立即执行不消耗一次性调度、守则注入文本、原生/自定义任务编辑与删除+快照）。
- 修复：**关闭窗口不再退出 Claude Helm App**。此前 `applicationShouldTerminateAfterLastWindowClosed=true`，关掉窗口会直接结束内置服务进程，8787 双层路由与自定义定时任务随之停掉。现在关窗后 App 留在 Dock 后台运行（后端照常工作），点 Dock 图标或菜单「窗口 → 打开主窗口（⌘0）」重新打开；只有 ⌘Q / 菜单「退出 Claude Helm」才结束服务进程。
- 修复：原生 App 启动时不再额外弹出默认浏览器标签页（向内置服务传 `CCVIEW_NO_OPEN=1`）。
- 修复：自定义定时任务 cron 星期字段 `7`（周日）此前被当成「每天」匹配；现按 0/7=周日、1–6=周一至周六解析，并支持区间（如 `1-7`、`5-7`）与步长。
- 新增：`CLAUDE_HELM_PROXY_PORT` 环境变量可覆盖内置代理端口（默认 8787，供隔离测试用）。
- 新增：后端常驻性回归测试 `tests/test_headless_backend.py`（8 项）与审计记录 `docs/后端常驻性审计_20261220.md`：不开页面、不做前端轮询，验证窗口列表 / 子代理 1 分钟过期 / 路由判定与透传 / 按当前模型打分 / 注入回滚与撤销 / 端口身份保护 / 诊断 / 定时任务 UDS 投递全部由后端进程独立完成。
- 修复：**双层路由（8787 代理）改为原样透传**。此前 `/v1/messages`、`/v1/chat/completions`、`/v1/responses` 适配器「只转文本，工具调用不转」——只取最后一条用户文本、丢掉 `tools`/`system`/历史/`stream`，合成一个纯文本响应返回，导致经双层路由的 Claude Code 窗口无法调用任何工具（回复里只有一段 `<tool_use>` 文字）。现在整个请求原样转发到执行层（只改 `model` 并换成该层 Key），SSE 流式与 `tool_use` 块原样回传；「双层分工」时先由决策层出一份规格注入 `system`，再由执行层跑完整工具循环；「沿用原方式」只走执行层。
- 修复：接续（新窗接续 / 清理后接续）新建的窗口不再自动继承「经双层路由」——此前注入双层路由后 `router_default=true` 会让接续窗口默认经 8787，接上旧代理就无法执行工具。接续新窗一律直连。
- 其它：`/v1/messages/*`（如 `count_tokens`）同样透传到执行层；运行台日志记录透传的 token 数与工具调用标记。
- 新增：**输入框仿原生 CLI**——`>` 提示框样式；Enter 发送 / Shift+Enter 换行；↑ / ↓ 翻已发送历史（光标在首/末行时触发，编辑后重置）；发送中按 Esc 撤回（中止发送，文字留在输入框）；可**粘贴图片**（缩略图预览、可移除），随消息以 Anthropic `image` 块发给视图内窗口（外部终端窗口的跨会话消息仅支持文字）；已发历史存 `localStorage`（最多 200 条）。
- 生命周期加固：见下方「v1.0.0 生命周期加固补丁」。

## v1.0.0（2026-12-19）首个公开版本

### 核心
- 本机 Web 可视化工作台（默认 `http://127.0.0.1:8765`）；纯 Python 标准库 + 无前端依赖。
- 左侧多窗口总览：运行状态、任务摘要、模型、上下文进度与 ≥80% 预警、子代理块；窗口内联功能菜单。
- 会话页：类 Codex 聊天流、emoji 用户头像、Claude `✳` 头像、折叠执行过程 `执行过程 · N 步`、运行中单行动态提示（`正在思考…` / `正在执行 Bash：…`）。
- 视图内窗口：通过 stdin（stream-json）收发，支持 `/compact`、新窗接续、清理后接续、关闭。
- 外部 CLI 窗口：只读监控 + 通过 UDS 定向跨会话发消息（逐窗口 token，带 `sessionId + pid` 精确校验）。
- 接续提示词：由当前通道模型总结会话生成，失败本地摘要兜底。
- 路由：直通供应商管理（导入 CC Switch / 新增 / 测试 / 编辑 / 使用，模型列表、5 角色映射、1M 声明、快照）、双层决策/执行路由（内置 8787 代理、机制注入/撤销、模型列表、测试）。
- 定时任务：读取 Claude Code 定时任务 + 新增自定义 cron 任务（进程内调度，发送到指定窗口）。
- MCP：状态与中文描述、GitHub 描述刷新、9 项推荐目录一键添加（写前快照）。
- 记忆与 Skills 合并查看；机制页（hooks 表、心跳、激活标志说明）。
- 侧栏体检条、钩子注入状态 `🪝 N/N`、新窗口工作目录目录选择器、新建模型列表跟随当前直连供应商。

### 安全与隔离
- 仅监听回环地址；写接口校验 Host/Origin。
- 所有配置修改前自动快照；密钥脱敏、关键文件权限 600。
- 发送/接续/压缩校验目标窗口 `sessionId + pid`；同会话多窗口时不猜测、不广播。
- 不修改全局 `CLAUDE.md`；不自动安装 hooks；不删除任何会话/记忆。

### 安装包
- 提供 macOS Apple Silicon DMG：`Claude-Helm-1.0.0-arm64.dmg`；App 内置 Python 服务，双击后在系统原生桌面窗口（WKWebView）中打开界面，不跳转浏览器。
- 每个窗口卡片下方显示独立的钩子注入检测结果（如 `✓ 🪝 钩子注入成功 12/12`）。

### 全新电脑体验
- 修复未运行过 Claude Code（没有 `~/.claude/projects` / `~/.claude.json`）时启动失败；缺失时自动按空状态对待。
- 无 hooks 时窗口卡片显示 `🪝 钩子未配置`；总览/机制页提供空状态引导。
- README 增加中英截图与「全新电脑第一次打开是什么样」说明；新增 `README.en.md`。

### 已知限制
- 仅在 macOS 实测；无打包安装器；未适配 Windows/Linux。
- 外部窗口权限确认无法从网页操作；外部 `/compact` 需终端手动输入。
- 双层路由与自定义定时任务依赖本软件常驻运行。

## v1.0.0 生命周期加固补丁（2026-12-19）

- 修复新建窗口/接续报 `name 'v' is not defined`（死托管记录清理的推导式作用域 bug）。
- 新建/接续/替换：启动失败回滚、前置可用性检查、替换失败保留旧窗、保留 skip_perms。
- 关闭窗口：确认进程退出后才删登记，失败返回错误不虚报成功；支持 pid 校验。
- 外部窗口替换：强制 pid + 进程身份复核（启动时间 / claude 命令行），不通过即拒绝终止。
- 定时任务：逐任务异常隔离、先占用后投递、只回写实际执行项、启动防重复。
- 输入与读取加固；新增 `tests/test_lifecycle.py`（14 项离线回归）。

## 2026-12-19 样式主题与 CLI 会话复刻

- 新增 3 套界面主题（A 白玉 / B 墨夜 / C 暖纸），右上角切换并记住选择；全部界面颜色改为主题变量。
- 会话窗格改为 Claude Code CLI 复刻样式（横幅、❯/⏺/⎿、终端输入区、底部快捷键提示），跟随主题配色。
- 总览窗口卡片标题旁新增「✎ 编辑」，可改窗口标题并持久化（`~/.config/claude-local-view/window_titles.json`，接口 `/api/window/title`）。
- 「清理后接续」更名为「本窗接续」。

### 2026-12-19 追加

- 定时任务「定时规则（cron）」右侧新增 🕒 按钮：选择起止时间与频率（每小时 / 每 30 / 15 / 5 分钟）自动生成 cron。
- 新增 Contact me 页面（作者 Li-start363 / GitHub / 仓库 / Issues 反馈入口）；顶栏「记忆与Skills」右侧新增入口，侧栏左下角也有入口。
- 路由 → 双层路由：注入机制后右侧可勾选「需要调试」并点「打开调试台」，在应用内打开 switchkit 运行台界面调试双层路由。
- 修复双层路由「测试连接 / 获取模型」按钮层名映射（dec/exe → decision/execution）。

## 2026-12-19 双层路由调试闭环（GPT 评审后整改）

- 路由 → 双层路由改为三步状态向导：① 配置两层模型 → ② 验证处理规则（可用类数/未打分或过期提示）→ ③ 验证实际请求。
- 新增「按当前模型打分」按钮（确认后后台跑 switchkit 五类对比打分，带进度与完成刷新；等价于调试台「按当前模型打分(试跑对比)」）。
- 规则状态按真实分流条件判定（choice=ours + enabled + fresh），显示未打分 / 已过期 / 已停用；读取失败单独报错。
- 最近路由拆分「规则选择 / 实际执行 / 状态」；vendor 终态日志新增 selected_route / actual_route / decision_status / plan_injected / fallback_reason，决策失败或空规格不再显示成双层成功。
- 8787 端口身份保护：仅信任带 helm 标识的内置实例；外部独立版/未知服务占用时停用双层路由并提示。
- 注入流程：先校验代理可用，写后读回校验 split 模式；任一步失败回滚双端配置，不再残留「已注入」状态。
- 子代理「刚完成」状态 1 分钟后自动隐藏（原 15 分钟）。
- 与独立版 switchkit 共用 ~/.config/switchkit 的提示。
