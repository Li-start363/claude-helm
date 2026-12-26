# 更新日志

## v1.3.13（2026-12-26 · Windows 同步 Mac：定时任务窗口归属守卫，杜绝多窗乱投执行）

- 同步 Mac v1.3.13 **定时任务窗口归属守卫**：定时任务（durable / CronCreate 夜班接力等）到点本应只在创建它的窗口执行，却可能被投到另一个持有 `scheduled_tasks.lock` 的空闲窗口执行。现 Windows 托管窗口（视图窗口 `_spawn_managed` + 原生终端窗口 `_term_spawn`）启动时经 `--settings` 注入 `UserPromptSubmit` hook（脚本 `static/helm_sched_guard.py` 随包分发）：prompt 与 `~/.claude/scheduled_tasks.json` 某条任务空白归一化后完全一致、且 `createdBySessionId` 属于**另一个仍活动窗口**（或 `createdByPid` 为活 claude 进程）→ `exit 2` 阻断本次提交并在窗口显示归属提示，同时写 `~/.config/claude-local-view/sched_guard.log`；同窗任务、创建窗已退出、普通输入一律放行。
- Windows 专项适配（不照搬 Mac 会造成严重事故的平台差异）：① 判活改用纯 Win32 `OpenProcess` + `GetExitCodeProcess(STILL_ACTIVE)`（Windows Python 的 `os.kill(pid, 0)` 会调用 `TerminateProcess` **把创建任务的目标进程杀掉**）；② hook 启动器不用指向微软商店占位的 `python3`，自动选择真实 Python（`py -3` / 本机 Python 安装目录），解释器与脚本路径统一用「正斜杠+双引号」包裹（实测 Claude Code Windows 默认用 Git Bash 执行 hook，未加引号反斜杠会被转义吞掉导致命令 127 未运行且被非阻断放行），兼容 Git Bash 与 cmd.exe，加 `-X utf8` 与脚本内 UTF-8 stdio；③ 进程命令行查询去掉 `/bin/ps`，改用 Win32 镜像路径与只读 CIM 查询；④ 打包版把守卫脚本原子同步到持久目录 `~/.config/claude-local-view/helm_sched_guard.py`，避免 onefile `_MEI` 目录清理后幸存终端找不到脚本导致 Python exit 2 误拦所有输入；⑤ 脚本内部异常 fail-open 返回 0，绝不误伤用户输入。
- 同步 Mac v1.3.12 **更新检查/校验超时放宽与重试**：`APP_HTTP_TIMEOUT=30`（原 8s/5s），超时或网络瞬断（`TimeoutError`/`OSError`）自动重试一次（`APP_HTTP_ATTEMPTS=2`，间隔 0.5s，每次独立计时，覆盖 Release API 与 `SHA256SUMS-windows.txt`）；前端「检查更新」等待上限 15s→200s。
- 说明：Mac v1.3.11 的 `_augment_user_path`（补 `/opt/homebrew` 等 Unix 路径）不适用 Windows，未照搬。
- 测试：新增 `tests/test_sched_guard.py`（含别窗阻断/同窗放行/死窗放行/防杀进程验证/cmd.exe 下注入命令串真实执行 2/0 退出码等 14 项）；`tests/test_app_update.py` 新增超时重试与 30s 超时断言；全量 Windows 单测、WSL 单测、真 Claude CLI hook 拦截实测与真身 ConPTY/打包冒烟验证。

