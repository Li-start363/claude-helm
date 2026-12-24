# Claude Helm

[中文](README.md) | **English**

![Claude Helm overview](docs/screenshots/01-总览-白玉.png)

![Claude Helm chat pane](docs/screenshots/02-会话-CLI复刻-白玉.png)

> A lightweight local cockpit for the Claude Code CLI: watch multiple sessions, continue/compact context, route models, manage scheduled tasks, MCP servers, memory and Skills — all in one local window.

Claude Helm runs on your own Mac (`http://127.0.0.1:8765`; native macOS app window, same UI in the browser). It does not replace Claude Code CLI — it visualises and operates the sessions and config already on your machine: see every window's state at a glance, message any window directly, continue or compact context in one click, and split requests between a decision model and an execution model.

- **Local-first**: binds to `127.0.0.1` only, no account, no telemetry, no CDN assets.
- **Bring your own API**: uses your existing provider config / API keys; manage providers in **Direct**, or import read-only from CC Switch.
- **Leaves your CLI alone**: snapshots before writes; never touches global `CLAUDE.md` or auto-installs hooks.

## Highlights

1. **Context management**: context usage bar + percentage per window, red `!` at ≥80%; inline **Continue in new window / Clear-and-continue** builds the continuation prompt, or run native `/compact` on in-app windows. Subagents and background tasks sit on the same window card.
2. **All windows in one place**: see state, model and hooks status of every Claude Code window; message any chosen window (stdin for in-app, targeted UDS for external terminals — never broadcast) with busy queueing, ordered delivery and Esc recall.
3. **Tasks / memory / Skills / MCP, visualised**: one-off, daily and weekly tasks with date-time pickers and auto-generated cron, delivered to a chosen window, optionally with the autonomous-task rules injected; one-click MCP recommended catalog; browse memory and Skills, plus a one-click **compact & optimize** (writes only after confirmation, with a full snapshot first).
4. **A real input box — click anywhere to edit**: click any character to place the caret, drag/double-click to select, paste images with the message; Enter sends, Shift+Enter newline, ↑/↓ history, Esc cancels.

Current version: **v1.3.7** — see [CHANGELOG.md](CHANGELOG.md).

## Screenshots

Demo data (`demo-*`), no real user information. The top two show the overview and chat pane; the other four:

![Chat pane (Night theme)](docs/screenshots/03-会话-墨夜主题.png)
*Chat pane: Night theme*

![Dual-layer router wizard](docs/screenshots/04-双层路由-三步向导.png)
*Routing → dual-layer router: three-step wizard*

![Scheduled task time picker](docs/screenshots/05-定时任务-时间选择器.png)
*Scheduled task: time-range / frequency picker*

![Contact me](docs/screenshots/06-Contact-作者与反馈.png)
*Contact me*

## Download (macOS Apple Silicon)

1. Grab `Claude-Helm-1.3.7-arm64.dmg` from [Releases](https://github.com/Li-start363/claude-helm/releases/tag/v1.3.7) and drag **Claude Helm.app** into `Applications`.
2. If macOS warns about an unidentified developer, right-click the app → **Open** (or allow it in System Settings → Privacy & Security). Ad-hoc signed, not notarized.
3. Double-click the app: it starts the embedded server and opens a native window (Python is bundled; Claude Code CLI must be installed and signed in).

> Apple Silicon (arm64) only; on Intel Macs run from source (Python 3.9+). **A Windows version is in development.**

## Features

- **Window overview**: Current windows / History switch; cards show state (running / waiting / needs your action), model, context usage, subagents and a per-window hooks badge (real check against `settings.json`). Click a card to inline-expand: open, continue in a new window, clear-and-continue, compact (`/compact`), close.
- **＋ New window**: initial task, model (synced from the provider), folder picker, optional dual-layer router, skip-permission-prompts (detected default).
- **Chat view**: Codex-like view; thinking/tool calls collapse into `执行过程 · N 步`; messages show pending → received; every send/compact/continue checks `sessionId + pid` and refuses to guess when a session has multiple live processes; subagent transcripts and edited files; `A−/A+` font size and a side minimap for message positions.
- **Routing**: **Direct** manages providers (base URL, masked key, 1M flag, per-role models), read-only import from CC Switch; **dual-layer** forwards `/v1/messages` through the built-in 8787 proxy untouched (tools, history, stream, tool_use) to the execution model, with a ≤200-word spec from the decision model injected into `system`. Stops when the app stops; one-click undo. Based on switchkit (MIT).
- **Scheduled tasks**: lists Claude Code native tasks; custom one-off / daily / weekly tasks with start/end time pickers auto-generating cron, delivered to a chosen window; edit or delete per card (snapshot first, confirm on delete).
- **Auto-continue**: view-hosted / native-terminal windows continue automatically once context usage reaches the threshold (60–90% adjustable); **rate guard** caps auto-continues per window per 30 minutes (default 4, 1–12 configurable) — at the cap the window keeps running and auto-continue resumes automatically as the earliest continue ages past 30 minutes; hover the ? in settings for details.
- **MCP**: configured servers with state and descriptions (GitHub metadata cached 24h, token-aware); 9 recommended MCPs with one-click add, whitelist only.
- **Memory & Skills / Mechanism**: browse `MEMORY.md`, memory entries and Skills; **✨ 精简优化** analyses read-only via CLI and writes only after confirmation (full snapshot first); Mechanism page shows hooks docs, heartbeat and validation log.
- **Close the page, keep running**: the UI is a 2-second polling layer — routing, scoring, injection and scheduling live in the backend process. Closing the browser tab or the app window doesn't stop them; the macOS app stays in the Dock until ⌘Q.

## Fresh machine first launch

- **No Claude Code CLI**: opens a first-run guide (optional Git/Node/npm → auto-install CLI → basic config → provider form) with progress and logs; can retry or skip.
- **CLI present**: straight to the workbench; empty states show hints.

## Requirements

- macOS 11+ (DMG is Apple Silicon / arm64); Windows in development; Linux untested
- Source mode needs Python 3.9+ (stdlib only, `certifi` optional); the DMG bundles Python
- Claude Code CLI installed and signed in; a working model API (CLI config or **Routing → Direct**); CC Switch optional

## Run from source

```bash
git clone https://github.com/Li-start363/claude-helm.git
cd claude-helm
python3 -I server.py --port 8765   # or double-click start.command
# open http://127.0.0.1:8765
```

> Claude Helm only visualises your local `~/.claude` sessions and config; it does not install Claude Code CLI or bypass your API billing.

## Data & config locations

| Path | Purpose |
|---|---|
| `~/.config/claude-local-view/direct.json` | Direct providers (incl. keys, mode 600) |
| `~/.config/claude-local-view/prefs.json` | UI preferences / injection flag |
| `~/.config/claude-local-view/custom_tasks.json` | Custom scheduled tasks |
| `~/.config/claude-local-view/mechanism/` | Injected mechanism docs, prompts, config |
| `~/.config/claude-local-view/mcp_desc.json`, `mcp_catalog_cache.json` | MCP descriptions & metadata cache |
| `~/.config/switchkit/dual.json` etc. | Dual-layer routing config & logs |
| `~/.claude/snapshot-*-*/` | Automatic pre-write config snapshots |

Sessions and memory are never deleted automatically.

## Auto-update & releasing

- **In-app update**: Contact me checks the latest Release (cached 6h); **Update now** downloads the DMG → verifies the `SHA256SUMS.txt.sig` signature and SHA-256 → checks version / bundle ID and `codesign --verify` → after restart `helm-swap` performs an atomic swap, rolling back on failure. Only the `.app` is replaced; config, sessions and localStorage stay intact.
- **Releasing**: `python3 scripts/build_release.py 1.1.0` (runs the full test suite, builds the DMG and SHA256/signature); `--publish` on `main` commits `VERSION`, tags, pushes and creates the GitHub Release with the dmg, `SHA256SUMS.txt` and `.sig`. Back up the release private key (`~/.config/claude-helm-release-signing-key.pem`); the public key is pinned in `RELEASE_PUBKEY.pem`.

## Privacy and safety

- Loopback only; write APIs verify `Host`/`Origin`, rejecting non-loopback with 403.
- API keys are returned masked; leaving an edit field empty keeps the old key; stored in `direct.json` (600).
- Cross-window messages use each process's own Unix socket + token; every send/compact/continue checks `sessionId + pid`, never broadcasts.
- Existing external CLI processes are monitored read-only; no code is injected.

## Known limitations

- DMG is macOS Apple Silicon only, ad-hoc signed and not notarized; no Intel/Windows/Linux packages or login item.
- Permission prompts of external terminal windows cannot be answered from the web UI; `/compact` must be typed in the external terminal; "clear and continue" ends that CLI process (with confirmation).
- Dual-layer routing and custom scheduled tasks require the backend process; when it stops, the proxy is unavailable and missed tasks are not replayed. Closing the app window keeps it in the Dock (⌘Q to quit).
- Hooks badge only checks that scripts exist; heartbeat is only the latest trigger marker, not proof of success.
- Continuation prompts are generated by the current channel model (falls back to a local summary), costing one model request. Windows created by continuation connect directly.
- If a provider exposes no `/models`, the new-window model dropdown keeps only the current channel model.

## Repository layout

```
claude-helm/
├── server.py              # local HTTP server + routing proxy + scheduler thread
├── static/                # dependency-free frontend (HTML/CSS/JS)
├── vendor/switchkit.py    # dual-layer decision/execution routing (MIT)
├── macos/desktop.swift    # native WKWebView window + update-quit bridge
├── macos/helm_swap.swift  # atomic swap / exact-PID launch (helm-swap)
├── scripts/build_release.py # build App/DMG + SHA256 + GitHub Release
├── RELEASE_PUBKEY.pem     # release signing public key
├── start.command          # macOS source-mode launcher
├── VERSION / CHANGELOG.md / LICENSE
```

## License

MIT — see [LICENSE](LICENSE). `vendor/switchkit.py` is MIT (`vendor/switchkit_LICENSE`). Issues and PRs welcome.
