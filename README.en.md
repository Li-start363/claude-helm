# Claude Helm

[中文](README.md) | **English**

![Claude Helm overview](docs/screenshot-overview.png)

![Claude Helm MCP catalog](docs/screenshot-mcp.png)

> A lightweight local cockpit for the Claude Code CLI: watch multiple sessions, send messages, continue/compact context, route models, manage scheduled tasks, MCP servers, memory and Skills — all in one native macOS window.

`Claude Helm` runs locally on your Mac (loopback only, `127.0.0.1:8765`). It does not replace Claude Code CLI; it visualizes and operates the sessions and configuration already on your machine. The macOS app uses a native WebKit window, and the same UI is also available at `http://127.0.0.1:8765`.

- **Local-first**: binds to `127.0.0.1` only, no account, no telemetry, no CDN assets.
- **Bring your own API**: uses your existing Claude Code configuration or providers / API keys you add in the app.
- **CLI under the hood**: reads `~/.claude` sessions, config, MCP and Skills; snapshots config files before writing, never modifies global `CLAUDE.md` or installs hooks automatically.

## Highlights

1. **Context management**: every window's context usage at a glance — progress bar + percentage, red `!` warning at ≥80%. Inline **Continue in new window / Clear-and-continue** generates the continuation prompt and opens a window, or run native `/compact` on in-app windows — no manual summarising. Subagent progress and background tasks sit on the same window card.
2. **Multi-window coordination in one place**: see every Claude Code window (running / waiting / needs your action), model and hooks status; message any chosen window from one place (stdin for in-app windows; targeted UDS cross-session delivery for existing terminal windows — never broadcast) with busy queueing, ordered delivery and Esc recall. **＋ New window** syncs models from your provider, has a folder picker for the working directory, and an optional dual-layer router. No more alt-tabbing between terminals.
3. **Scheduled tasks, memory, Skills and MCP, visualised**: task list plus **New daily / weekly task** with start/end date-time pickers and frequency (cron auto-generated, delivered to a chosen window; the window shows a running-scheduled-task state); MCP servers with descriptions and a one-click recommended catalog; browse memory and Skills; hooks-injection and heartbeat on the Mechanism page.
4. **A real input box — click anywhere to edit**: in a typical terminal, moving inside a line means arrow keys. Claude Helm's composer is a normal editable box: **click any character to place the caret**, drag/double-click to select, copy/paste, attach pasted images as part of the message; Enter sends, Shift+Enter newline, ↑/↓ history, Esc cancels / recalls undelivered messages.

Current version: **v1.1.0** — see [CHANGELOG.md](CHANGELOG.md).

## Screenshots

Screenshots use demo data (`demo-*`) and contain no real user information.

![Overview (White theme)](docs/screenshots/01-总览-白玉.png)
*Overview (White theme): windows, context usage, hooks status, subagents and background tasks*

![Chat pane (CLI replica, White theme)](docs/screenshots/02-会话-CLI复刻-白玉.png)
*Chat pane: Claude Code CLI-style output (White theme)*

![Chat pane (Night theme)](docs/screenshots/03-会话-墨夜主题.png)
*Chat pane: Night theme*

![Dual-layer router wizard](docs/screenshots/04-双层路由-三步向导.png)
*Routing → dual-layer router: three-step wizard and two-layer configuration*

![Scheduled task time picker](docs/screenshots/05-定时任务-时间选择器.png)
*New scheduled task: time-range / frequency picker generating cron*

![Contact me](docs/screenshots/06-Contact-作者与反馈.png)
*Contact me: author and feedback*

## Download (macOS Apple Silicon)

1. Get `Claude-Helm-1.1.0-arm64.dmg` from [Releases](https://github.com/Li-start363/claude-helm/releases/tag/v1.1.0).
2. Open the DMG and drag **Claude Helm.app** to `Applications`.
3. First launch: if macOS warns about an unidentified developer, right-click the app → **Open** (or allow it in System Settings → Privacy & Security). The build is ad-hoc signed and not Apple-notarized.
4. Double-click **Claude Helm**: it starts the embedded server and opens a native desktop window (no browser tab). Closing the app stops the server.

Requirements: macOS 11+ (Apple Silicon / arm64 for the DMG), Claude Code CLI installed and signed in. The app bundles its own Python runtime. Intel Macs and Linux are not packaged yet. **A Windows version is also in development.**

## Fresh machine first launch
- **No Claude Code CLI installed**: Claude Helm automatically opens a first-run setup guide — optional prerequisites (Git / Node.js / npm, detected first; missing ones can be installed via Homebrew when selected) → automatic Claude Code CLI install (npm first, otherwise the official install script) → automatic basic config → a provider form (name / base URL / API key / model), with a progress bar, current step and concise live logs; failures offer retry or “later, manually”.
- **CLI already installed**: no setup guide — the app goes straight to the workbench.

With only Claude Code CLI installed (no custom hooks, providers, or memory), the app opens to a clean state: 0 windows, onboarding hints for any missing setup, empty History/Memory/Tasks lists, per-window hooks badge showing `钩子未配置` when no hooks are configured, and a 9-item MCP recommended catalog. Nothing is created or modified until you add a provider, open a new window, or explicitly use a feature.

## Features

### Sidebar and windows
- **Current windows / History** switch. Each window shows state (running / waiting / needs your action), responsibility, model, context usage bar (red `!` at ≥80%), tags (`in-app / router`, `in-app / direct`, `external`), subagent blocks.
- Click a window card to inline-expand its actions (pushes lower cards down):
  - Open session
  - Continue in new window (keep the current one running)
  - Clear/restart and continue (with confirmation)
  - Compact current session (`/compact` for in-app windows; hint for external terminal windows)
  - Close window (in-app windows only)
- **＋ New window** dialog: initial task (optional), model (synced from the active direct provider's `/models`), working directory (folder picker), use dual-layer router (unchecked by default), skip permission prompts (detected default).
- **Per-window hooks injection check** under every window's model/context row: `✓ 🪝 钩子注入成功 12/12` (based on real checks of registered hooks and script existence; red when missing; click to open Mechanism tab).

### Chat view
- Codex-like clean chat: user messages on the right with a clickable emoji avatar, Claude `✳` avatar on the left.
- Consecutive thinking/tool calls collapse into `执行过程 · N 步`; while running, a single line with spinner and `✳` shows `正在思考…` / `正在执行 Bash：…`.
- Bottom composer sends directly to the selected window:
  - in-app window: stdin (stream-json)
  - external terminal CLI window: UDS cross-session message addressed to that window's own socket + token
- Every send/compact/continuation checks `sessionId + pid`; if a session has multiple live processes, it refuses to guess.
- Subagent transcripts and edited-file list are viewable.

### Routing
- **Direct**: manage providers (name, note, base URL, API key, 1M-context flag, independent mapping for Sonnet/Opus/Fable/Haiku/Subagent). Import from CC Switch read-only or add manually. API key is masked; hover the input to reveal, leave to hide. `Use` writes `~/.claude/ccswitch-live/settings.json` (or `~/.claude/settings.json` env fallback) with an automatic snapshot; new windows pick it up.
- **Dual-layer routing**: inject role-separation/execution mechanism into `~/.config/claude-local-view/mechanism/`, sync the current channel to decision/execution layers, route through the in-process proxy `127.0.0.1:8787`. Decision/execution models can be fetched/selected independently. The app must stay running for routing to work; undo-injection is available.

### Tasks, MCP, Memory & Skills, Mechanism
- **Tasks**: list Claude Code scheduled tasks plus three custom kinds: **one-off** (pick a start → end date-time window; fires once inside it), **daily** (pick a time of day), **weekly** (pick weekday + time). Each can be sent to a selected window, and by default the prompt also includes the "autonomous scheduled-task" execution rules (state file, per-tick loop, failure fallback, red lines, unattended mode) — a small block in the dialog asks whether to inject those rules, with a one-time explainer and a "don't remind me again" checkbox. Each task card has ✎ Edit and Delete: native Claude Code tasks edit/delete their prompt in `~/.claude/scheduled_tasks.json` (with a snapshot backup), custom tasks edit title/description/resources/mechanism toggle; deleting always asks for confirmation first. The app must stay open for custom tasks to fire.
- **MCP**: shows configured MCP servers with running state and Chinese descriptions; refresh descriptions from GitHub (uses an available token from `GITHUB_TOKEN`/`GH_TOKEN`, `~/.config/claude-local-view/github_token`, or signed-in `gh`); recommended catalog with one-click add (snapshot before writing `~/.claude.json`).
- **Memory & Skills**: browse `MEMORY.md`, memory entries, and `SKILL.md` files. A **✨ 精简优化 (compact & optimize)** button runs a read-only check that reports redundancy and merge candidates with live progress; nothing changes until you confirm (second confirmation), then it applies the approved writes/merges/deletes after taking a full snapshot of memory and Skills (only `.md` files inside those directories are allowed).
- **Mechanism**: hooks table, heartbeat/active flags with plain-language explanation (an activation flag is only the latest trigger marker, not proof of running/success), docs, validation log.

### Page closed? The backend keeps running
The web UI is only a presentation layer (2-second polling for display). All mechanisms run in the backend process, so closing the browser tab or the macOS app window does not stop them: route decisions (in-process 8787 proxy reads `routes.json` / `dual.json` per request), direct scoring (background thread writes `routes.json`), injection/rollback, custom cron tasks (in-process scheduler thread delivers via stdin or Unix socket), the 1-minute subagent "just finished" expiry (computed at request time from file mtimes), `/api/windows`, `/api/diagnostics`, and port identity protection (startup check for `X-Switchkit-Impl: claude-helm`). Only user-triggered actions (spawn window, inject, start scoring, create task) need the page or a direct local API call; and if the backend process itself stops (quit the app / stop the terminal server), the 8787 proxy and scheduled tasks stop as well (missed runs are not replayed).

## Auto-update and releasing

- The **Contact me** page checks the latest GitHub Release (cached for 6 hours) and shows current vs. latest version. When an update is available, a red dot appears on the Contact me tab and a one-click update flow downloads the DMG, verifies `SHA256SUMS.txt`, checks the bundle with `codesign --verify --deep --strict`, and stages it.
- On restart, a detached helper waits for the old App to exit, pre-copies the new `.app` beside the old one and re-validates its signature/version/bundle ID, keeps an independent backup + `updates/restore_backup.sh`, swaps atomically with the bundled `helm-swap` (`renamex_np(RENAME_SWAP)`; no non-atomic fallback), launches by exact PID, and requires `/api/diagnostics` to report both the new `app_version` and `app_pid`. Otherwise it rolls back to the old App. Only `Claude Helm.app` is replaced; configs, sessions, history and WebView localStorage stay intact. Source-mode users are prompted to download a DMG or `git pull`.
- Release with `python3 scripts/build_release.py <version>` (runs the full test suite first) to build the App + DMG + `dist/SHA256SUMS.txt` + `dist/SHA256SUMS.txt.sig`; add `--publish` from `main` to commit `VERSION`, tag, push, and create the GitHub Release with all three assets. Keep the signing private key (`~/.config/claude-helm-release-signing-key.pem`, override with `CLAUDE_HELM_RELEASE_KEY`) backed up; the public key is pinned in `RELEASE_PUBKEY.pem`.

## Privacy and safety
- Loopback only; write APIs verify Host/Origin.
- Config writes create `~/.claude/snapshot-*-*` backups first; secrets are masked in API responses and stored in 600-mode files.
- No telemetry, no external server, no automatic deletion of sessions or memory.

## Run from source

```bash
git clone https://github.com/Li-start363/claude-helm.git
cd claude-helm
python3 -I server.py --port 8765
# open http://127.0.0.1:8765  (or use --open)
```

Requires Python 3.9+ (tested with 3.13 on macOS); standard library only (`certifi` optional for HTTPS).

## Known limitations
- macOS only (tested); DMG is Apple Silicon/arm64, ad-hoc signed and not notarized.
- External terminal windows cannot answer permission prompts from the web UI; sending requires `crossSessionInbound: accept`; `/compact` must be typed in the terminal for external windows.
- Dual-layer routing and custom scheduled tasks require the backend process to stay running; closing the browser tab does not affect them, and closing the macOS app window keeps the app (and backend) alive in the Dock until ⌘Q. Missed custom tasks are not replayed after the process stops.
- GitHub API is rate-limited when unauthenticated; the app reports this clearly and keeps cached descriptions.
- A fresh machine without hooks/MCP/memory shows friendly empty states; hooks injection badge reads `钩子未配置` until hooks are configured.

## Repository layout

```
claude-helm/
├── server.py              # local HTTP server + embedded routing proxy + scheduler
├── static/                # dependency-free frontend (HTML/CSS/JS)
├── vendor/                # switchkit (MIT) for dual-layer routing
├── macos/desktop.swift    # native WKWebView window wrapper
├── start.command          # source-mode macOS launcher
├── CHANGELOG.md
└── LICENSE
```

## License

MIT — see [LICENSE](LICENSE). `vendor/switchkit.py` is MIT; see `vendor/switchkit_LICENSE`.
