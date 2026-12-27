(() => {
  'use strict';
  const IS_WIN_UI = /Windows/i.test(navigator.userAgent || '');
  const $ = (s) => document.querySelector(s);
  const $$ = (s) => Array.from(document.querySelectorAll(s));

  const STATE_META = {
    running: { label: '运行中', icon: '●' },
    scheduled: { label: '定时任务', icon: '⏱' },
    needs_user: { label: '需要你操作', icon: '◆' },
    waiting: { label: '等待', icon: '◌' },
    done: { label: '已完成', icon: '✓' },
    unknown: { label: '未知', icon: '?' },
  };
  const HOOK_STATUS = {
    active: { label: '活跃（近期跑过）', cls: 'active' },
    idle: { label: '空闲（超过 15 分钟没触发）', cls: 'idle' },
    error: { label: '异常退出', cls: 'error' },
    incomplete: { label: '疑似未正常结束', cls: 'incomplete' },
    no_end_mark: { label: '旧脚本·未标记结束', cls: 'no_end_mark' },
    unknown: { label: '状态未知', cls: 'unknown' },
    no_beat: { label: '无心跳记录', cls: 'no_beat' },
    missing: { label: '脚本缺失', cls: 'missing' },
  };
  const TABS = ['overview', 'chat', 'route', 'tasks', 'auto', 'mech', 'mcp', 'memory', 'contact'];

  const state = {
    side: 'windows', tab: 'overview',
    windows: [], sessions: [], route: null, mcp: null, memory: null, memItem: null, tasks: null, mech: null,
    routeSig: '', mcpSig: '', tasksSig: '', mechSig: '', memSig: '',
    selected: null, selectedWinKey: null, detail: null, detailMtime: null, chatHasContent: false,
    viewingSub: null, subDetail: null, subParent: null,
    query: '', open: new Set(), expanded: new Set(), subToggle: new Map(), openEv: new Set(),
    winSig: '', loading: false, lastStat: '',
    okCount: 0, failStreak: 0, lastOkTs: null, lastErr: '', dataMode: 'loading',
    bannerSig: '', baseTitle: 'Claude Helm', csMode: 'default',
    chatKey: '', sending: false, pendingText: null, creating: false, newRouter: false, awaitReply: null, runningTask: null,
    pending: [], recalling: false, flushing: false, outgoing: [], taskKind: 'once', mechHintOpenedThisModal: false,
    sidebarCollapsed: (() => { try { return localStorage.getItem('helm_sidebar_collapsed') === '1'; } catch (e) { return false; } })(),
    chatFont: (() => { try { const v = parseInt(localStorage.getItem('helm_chat_font_size') || '13', 10); return (v >= 11 && v <= 20) ? v : 13; } catch (e) { return 13; } })(),
    composerImages: [], histIdx: -1, histDraft: '',
    inputHistory: (() => { try { const a = JSON.parse(localStorage.getItem('ccview_input_history') || '[]'); return Array.isArray(a) ? a.filter((x) => typeof x === 'string').slice(-200) : []; } catch (e) { return []; } })(),
    memFile: '', memBody: '', ping: {}, routeMsg: '',
    routeMode: 'direct', providers: null, provEditing: null, provMsg: '', injectMsg: '', routerPrefInit: false,
    memMode: 'memory', skillName: '', skillBody: '', memOpt: null, memOptTimer: null, onboard: null, onboardTimer: null, onboardLastPrereqs: [], mcpRefreshing: false, mcpMsg: '',
    routeModels: { dec: [], exe: [] }, routeModelsLoaded: false, routeKeyCache: {}, routeKeyLoaded: false, routeKeyLoading: false, injectBusy: false, openGrp: new Set(), diag: null, diagSig: '', ovMinute: 0, nwStage: '', skipPerms: null, flash: '',
    ctxMenu: null, contTarget: null, contPrompt: '', contLoading: false, contSource: '', contPref: '', pfModels: [], openWinMenus: new Set(), hiddenJobs: (() => { try { const a = JSON.parse(localStorage.getItem('helm_hidden_jobs_v1') || '[]'); return new Set(Array.isArray(a) ? a.map(String) : []); } catch (e) { return new Set(); } })(), foldedWins: (() => { try { const a = JSON.parse(localStorage.getItem('helm_folded_wins_v1') || '[]'); return new Set(Array.isArray(a) ? a.map(String) : []); } catch (e) { return new Set(); } })(), foldGroupOpen: false, sessSig: '', sessionsPointerDown: false, sessionsDirty: false, winListPointerDown: false, winPendingRender: false, mcpCatalog: null, mcpCatalogLoading: false, mcpCatalogMsg: '', mcpAdding: '', dirPath: '', dirParent: '', dirDirs: [], dirLoading: false, dirErr: '', dirHome: '', dirDesktop: '', dirTarget: '', newCwd: '', nwModels: [], nwModelsTs: 0, nwModelsLoading: false, nwModelsErr: '', nwModelsSeq: 0, nwProviderName: '', nwProviderBase: '',
    userEmoji: (() => { try { return localStorage.getItem('ccview_user_emoji') || '🧑'; } catch (e) { return '🧑'; } })(),
    stopping: false, composerNoteSeq: 0,
    cliVer: null, cliVerLoading: false, cliVerCheckedAt: 0, cliUpdating: false, cliVerMsg: '', cliVerMsgErr: false, cliUpdOut: '',
    appVer: null, appVerLoading: false, appVerCheckedAt: 0, appUpd: null, appUpdTimer: null, appApplying: false, appStarting: false, appPollSince: 0,
    auto: null, autoFetching: false, autoSaving: false, autoDragging: false, autoMsg: '', autoMsgErr: false,
    autoSeen: new Set(), autoBaselineDone: false, autoFollow: null, autoFollowing: false,
    lastDraftKey: '', lastDraftHas: false, draftTimer: null,
  };

  const els = {};
  function bindEls() {
    Object.assign(els, {
      sideSeg: $('#side-seg'), sideWindows: $('#side-windows'), sideHistory: $('#side-history'),
      winList: $('#win-list'), sessions: $('#sessions'), q: $('#q'), stat: $('#stat'), refresh: $('#refresh'),
      winCount: $('#win-count'), histCount: $('#hist-count'), routeStrip: $('#route-strip'), topbar: $('#topbar'), autoStrip: $('#auto-strip'),
      globalBanner: $('#global-banner'), refreshWarn: $('#refresh-warn'),
      viewOverview: $('#view-overview'), viewChat: $('#view-chat'), viewRoute: $('#view-route'),
      viewTasks: $('#view-tasks'), viewAuto: $('#view-auto'), viewMech: $('#view-mech'), viewMcp: $('#view-mcp'), viewMemory: $('#view-memory'), viewContact: $('#view-contact'),
      title: $('#title'), meta: $('#meta'), reload: $('#reload'), winbar: $('#chat-winbar'),
      artifacts: $('#artifacts'), events: $('#events'),
      termWrap: $('#term-wrap'), termHost: $('#term-host'),
      composer: $('#composer'), composerInput: $('#composer-input'), composerSend: $('#composer-send'), composerStop: $('#composer-stop'), composerNote: $('#composer-note'),
      composerAttach: $('#composer-attachments'),
      docModal: $('#doc-modal'), docTitle: $('#doc-title'), docBody: $('#doc-body'), docClose: $('#doc-close'),
    });
  }

  /* ---------- utils ---------- */
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const enc = (s) => encodeURIComponent(s);

  function fmtAgo(sec) {
    if (sec == null || isNaN(sec)) return '';
    const d = Date.now() / 1000 - sec;
    if (d < 60) return '刚刚';
    if (d < 3600) return Math.floor(d / 60) + ' 分钟前';
    if (d < 86400) return Math.floor(d / 3600) + ' 小时前';
    if (d < 86400 * 7) return Math.floor(d / 86400) + ' 天前';
    return new Date(sec * 1000).toLocaleDateString();
  }
  function fmtClock(sec) {
    if (!sec) return '';
    const d = new Date(sec * 1000);
    const p = (x) => String(x).padStart(2, '0');
    return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
  }
  function fmtSize(n) {
    n = Number(n) || 0;
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    return (n / 1024 / 1024).toFixed(1) + ' MB';
  }
  function fmtTime(v) {
    if (!v) return '';
    let d;
    if (typeof v === 'number') d = new Date(v < 1e12 ? v * 1000 : v);
    else d = new Date(v);
    if (isNaN(d.getTime())) return String(v).slice(0, 16).replace('T', ' ');
    const p = (x) => String(x).padStart(2, '0');
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
  }
  function fmtAgeSec(s) {
    if (s == null || isNaN(s)) return '';
    if (s < 60) return Math.round(s) + ' 秒';
    if (s < 3600) return Math.round(s / 60) + ' 分钟';
    return (s / 3600).toFixed(1) + ' 小时';
  }
  function fmtAgeMin(m) {
    if (m == null) return '—';
    if (m < 1) return '<1 分钟';
    if (m < 60) return Math.round(m) + ' 分钟';
    return (m / 60).toFixed(1) + ' 小时';
  }
  function shortPath(p) {
    if (!p) return '';
    return String(p).replace(/^\/Users\/[^/]+/, '~');
  }
  function shortModel(s) {
    let x = String(s || '');
    if (x.includes('/')) x = x.split('/').filter(Boolean).pop() || x;
    return x.replace(/\[[^\]]*\]$/, '');
  }
  function fmtTokens(n) {
    n = Number(n) || 0;
    if (n >= 1000000) return (n / 1000000).toFixed(n >= 10000000 ? 0 : 1).replace(/\.0$/, '') + 'M';
    if (n >= 1000) return Math.round(n / 1000) + 'k';
    return String(n);
  }
  function ctxCls(p) { return p == null ? '' : (p >= 80 ? 'danger' : (p >= 60 ? 'warn' : 'ok')); }
  function ctxBar(w) {
    if (w.context_pct == null) return '';
    const p = w.context_pct, c = ctxCls(p);
    const title = `上下文 ${p}% · ${fmtTokens(w.context_used)}/${fmtTokens(w.context_limit)}`;
    return `<span class="ctx-wrap ${c}" data-ctx-win="${esc(winKey(w))}" title="${esc(title)}"><span class="ctx-bar"><i style="width:${Math.min(100, p)}%"></i></span><span class="ctx-txt">${p}%</span></span>`;
  }
  function ctxWarnHtml(w) {
    if (!w || w.context_pct == null || w.context_pct < 80 || !w.sessionId) return '';
    return `<button class="ctx-warn" data-ctx-menu="${esc(winKey(w))}" title="上下文已用 ${w.context_pct}%，点击处理">!</button>`;
  }
  function winKey(w) {
    if (w.kind === 'background') return 'bg:' + (w.id || w.key || w.label);
    return 'i:' + (w.key || w.sessionId || w.label);
  }
  function hookBadgeHtml(w) {
    const h = w && w.hooks;
    if (!h) return '';
    if (!h.total) {
      return `<button type="button" class="win-hooks off" data-hook-win="${esc(winKey(w))}" title="当前 ~/.claude/settings.json 未配置 hooks（新用户默认可能没有，点击查看机制页）">🪝 钩子未配置</button>`;
    }
    const ok = h.ok || 0, total = h.total || 1;
    const all = ok >= total;
    const miss = (h.missing || []).join('、');
    const tip = `该窗口钩子注入检测：${ok}/${total} 成功` + (all ? '（全部已注入）' : `；未注入：${miss || '未知'}`) + '（点击查看机制页）';
    const txt = all ? `✓ 🪝 钩子注入成功 ${ok}/${total}` : `✗ 🪝 钩子注入 ${ok}/${total}${miss ? ' · 缺 ' + miss : ''}`;
    return `<button type="button" class="win-hooks ${all ? 'ok' : 'bad'}" data-hook-win="${esc(winKey(w))}" title="${esc(tip)}">${esc(txt)}</button>`;
  }
  function sm(w) { return STATE_META[w.state] || STATE_META.unknown; }
  function smLabel(w) {
    if (w && w.kind === 'background' && (String(w.status || '') === 'stopped' || /stopped/i.test(String(w.state_reason || '')))) return '已停止';
    return sm(w).label;
  }
  function bgReasonText(w) {
    if (w && w.kind === 'background' && (String(w.status || '') === 'stopped' || /stopped/i.test(String(w.state_reason || '')))) {
      return 'Claude Code 后台任务记录 · 已停止' + (w.opened_ts ? ' · 创建 ' + fmtTime(w.opened_ts) : '');
    }
    return (w && w.state_reason) || '';
  }
  function bgTooltip(w, fallback) {
    if (!w || w.kind !== 'background') return fallback || '';
    const bits = ['Claude Code 后台任务记录 #' + (w.id || '')];
    if (w.opened_ts) bits.push('创建 ' + fmtTime(w.opened_ts));
    if (w.job_backend) bits.push('方式 ' + w.job_backend);
    const it = String(w.job_intent || '').replace(/\s+/g, ' ').trim();
    if (it) bits.push('摘要 ' + it.slice(0, 160));
    bits.push('仅列表显示，不控制进程');
    return bits.join(' · ');
  }

  async function postJson(url, body, opts) {
    const r = await fetch(url, Object.assign({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) }, opts || {}));
    return r.json().catch(() => ({ ok: false, error: 'HTTP ' + r.status }));
  }
  async function fetchJsonTimeout(url, opts, ms) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => { try { ctrl.abort(); } catch (e) {} }, ms || 12000);
    try {
      const r = await fetch(url, Object.assign({}, opts || {}, { signal: ctrl.signal }));
      return await r.json();
    } finally {
      clearTimeout(timer);
    }
  }
  async function postJsonTimeout(url, body, ms) {
    return fetchJsonTimeout(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) }, ms || 20000);
  }

  /* ---------- markdown-ish renderer ---------- */
  function mdText(s) {
    const lines = String(s).split('\n');
    let out = '', inList = false, para = [];
    const flushPara = () => { if (para.length) { out += '<p>' + para.join('<br>') + '</p>'; para = []; } };
    const flushList = () => { if (inList) { out += '</ul>'; inList = false; } };
    for (const raw of lines) {
      let l = esc(raw);
      l = l.replace(/`([^`\n]+)`/g, '<code>$1</code>');
      l = l.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
      l = l.replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
      const hm = raw.match(/^\s{0,3}(#{1,4})\s+(.*)$/);
      if (hm) {
        flushPara(); flushList();
        const h = Math.min(hm[1].length + 1, 6);
        const t = esc(hm[2]).replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>').replace(/`([^`]+)`/g, '<code>$1</code>');
        out += `<h${h}>${t}</h${h}>`; continue;
      }
      if (/^\s*[-*]\s+/.test(raw)) { flushPara(); if (!inList) { out += '<ul>'; inList = true; } out += '<li>' + l.replace(/^\s*[-*]\s+/, '') + '</li>'; continue; }
      if (raw.trim() === '') { flushPara(); flushList(); continue; }
      flushList(); para.push(l);
    }
    flushPara(); flushList();
    return out;
  }
  function md(src) {
    const parts = String(src).split('```');
    let out = '';
    for (let i = 0; i < parts.length; i++) {
      if (i % 2 === 1) {
        let b = parts[i];
        const nl = b.indexOf('\n');
        let code = nl >= 0 ? b.slice(nl + 1) : b;
        if (code.endsWith('\n')) code = code.slice(0, -1);
        out += '<pre class="code"><code>' + esc(code) + '</code></pre>';
      } else out += mdText(parts[i]);
    }
    return out;
  }

  function toolSummary(ev) {
    const inp = ev.input || {};
    const n = ev.name || '';
    if (n === 'Bash') return String(inp.command || '').split('\n')[0].slice(0, 120);
    if (['Read', 'Write', 'Edit', 'MultiEdit', 'NotebookEdit'].includes(n)) return String(inp.file_path || inp.notebook_path || '');
    if (n === 'WebFetch') return String(inp.url || '');
    if (n === 'WebSearch') return String(inp.query || '');
    if (n === 'Task' || n === 'Agent') return String(inp.description || inp.subagent_type || '');
    if (n.startsWith('mcp__')) return String(inp.query || inp.url || JSON.stringify(inp)).slice(0, 100);
    try { return JSON.stringify(inp).slice(0, 120); } catch { return ''; }
  }

  function eventHtml(ev, idx, key) {
    const evkey = key + '#' + idx;
    const openAttr = state.openEv.has(evkey) ? ' open' : '';
    if (ev.kind === 'text' && ev.role === 'user') {
      const ut = String(ev.text || '');
      const cm = ut.match(/<command-name>(.*?)<\/command-name>/);
      if (cm) return `<div class="msg user" data-evkey="${esc(evkey)}"><div class="avatar user">⌘</div><div class="bubble ghost">${esc(cm[1])}</div></div>`;
      return `<div class="msg user" data-evkey="${esc(evkey)}"><div class="avatar user" data-user-avatar="1" title="点击更换头像">${esc(state.userEmoji || '🧑')}</div><div class="bubble">${esc(ut).replace(/\n/g, '<br>')}</div></div>`;
    }
    if (ev.kind === 'api_error') {
      const label = ev.error ? `API 请求失败（${esc(ev.error)}）` : 'API 请求失败';
      const tip = '上游 API 请求失败，通常是网络断开或服务异常；检查网络后可重新发送。';
      return `<div class="msg assistant is-error" data-evkey="${esc(evkey)}" title="${esc(tip)}"><div class="avatar asst err-av">!</div><div class="msg-body"><div class="api-err-tag">${label}</div><div class="content api-error-text">${md(ev.text || 'API 请求失败')}</div></div></div>`;
    }
    if (ev.kind === 'text' && ev.role === 'assistant') {
      return `<div class="msg assistant" data-evkey="${esc(evkey)}"><div class="avatar asst">✳</div><div class="msg-body"><div class="content">${md(ev.text)}</div></div></div>`;
    }
    if (ev.kind === 'thinking') {
      return `<details class="thinking" data-evkey="${esc(evkey)}"${openAttr}><summary>思考 · ${ev.chars || ev.text.length} 字</summary><pre>${esc(ev.text)}</pre></details>`;
    }
    if (ev.kind === 'tool') {
      const st = ev.result === null ? 'pending' : (ev.is_error ? 'err' : 'ok');
      const icon = st === 'pending' ? '…' : st === 'ok' ? '✓' : '✗';
      const res = ev.result === null ? '(无结果)' : ev.result;
      return `<details class="tool" data-evkey="${esc(evkey)}"${openAttr}><summary><span class="tname">${esc(ev.name)}</span><span class="tsum">${esc(toolSummary(ev))}</span><span class="tstatus ${st}">${icon}</span></summary><div class="tool-body"><div class="tool-label">输入</div><pre>${esc(ev.input_json || '')}</pre><div class="tool-label">结果</div><pre class="${ev.is_error ? 'err' : ''}">${esc(res)}</pre></div></details>`;
    }
    if (ev.kind === 'tool_result_orphan') {
      return `<details class="tool" data-evkey="${esc(evkey)}"${openAttr}><summary><span class="tname">tool_result</span><span class="tsum">(未配对)</span><span class="tstatus ${ev.is_error ? 'err' : 'ok'}">${ev.is_error ? '✗' : '✓'}</span></summary><div class="tool-body"><pre>${esc(ev.text || '')}</pre></div></details>`;
    }
    return '';
  }

  /* ---------- subagents ---------- */
  function subStatusTag(s) {
    if (s.status === 'active') return '<span class="sub-live">● 在跑</span>';
    if (s.status === 'probing') return '<span class="sub-probing-tag">◐ 有活动·未确认</span>';
    if (s.status === 'done') return '<span class="sub-finished">✓ 完成</span>';
    return '<span class="sub-uncertain-tag">? 未确认</span>';
  }
  function subAgentHtml(s, w) {
    const bits = [];
    const model = shortModel(s.model);
    if (model) bits.push(model);
    if ((s.spawnDepth || 1) > 1) bits.push('深度 ' + s.spawnDepth);
    if (s.status === 'done') {
      const doneTs = s.meta_mtime || s.mtime;
      if (doneTs) bits.push('完成于 ' + fmtAgo(doneTs));
    } else {
      if (s.mtime) bits.push('最近活动 ' + fmtAgo(s.mtime));
      if (s.status === 'active' && (s.age_s || 0) > 300) bits.push(`已 ${Math.round(s.age_s / 60)} 分钟无更新`);
    }
    const clickable = !!(w && w.project_key && w.sessionId);
    const attrs = clickable
      ? ` data-aid="${esc(s.id)}" data-pk="${esc(w.project_key)}" data-sid="${esc(w.sessionId)}" data-desc="${esc(s.description || '')}" data-atype="${esc(s.agentType || '')}" title="打开子代理转录"`
      : '';
    const stale = (s.status === 'active' && (s.age_s || 0) > 300) ? ' sub-stale' : '';
    return `<div class="sub-item sub-${esc(s.status || 'unknown')} ${s.status === 'active' ? 'is-active' : ''} ${s.status === 'done' || s.status === 'uncertain' ? 'is-recent' : ''}${stale}"${attrs}>
      <div class="sub-top">
        <span class="sub-type">${esc(s.agentType || 'agent')}</span>
        <span class="sub-desc">${esc(s.description || s.id)}</span>
        ${subStatusTag(s)}
      </div>
      ${s.last ? `<div class="sub-last">${esc(s.last)}</div>` : ''}
      <div class="sub-meta">${esc(bits.join(' · '))}</div>
    </div>`;
  }
  function subBlockHtml(w, key, defaultOpen) {
    const sub = w.subagents || {};
    const act = sub.active || [];
    const rec = sub.recent || [];
    if (!act.length && !rec.length) return '';
    const isOpen = state.subToggle.has(key) ? state.subToggle.get(key) : (!!defaultOpen && act.length > 0);
    const pills = [];
    const nActive = act.filter((s) => s.status === 'active').length;
    const nProbe = act.filter((s) => s.status === 'probing').length;
    const nDone = rec.filter((s) => s.status === 'done').length;
    const nUnc = rec.filter((s) => s.status === 'uncertain').length;
    if (nActive) pills.push(`<span class="sub-pill live">${nActive} 在跑</span>`);
    if (nProbe) pills.push(`<span class="sub-pill live">${nProbe} 有活动·未确认</span>`);
    if (nDone) pills.push(`<span class="sub-pill">${nDone} 刚完成</span>`);
    if (nUnc) pills.push(`<span class="sub-pill">${nUnc} 未确认</span>`);
    const items = act.map((s) => subAgentHtml(s, w)).join('') + rec.map((s) => subAgentHtml(s, w)).join('');
    return `<details class="sub-block" data-subkey="${esc(key)}" ${isOpen ? 'open' : ''}>
      <summary><span class="sub-ico">◇</span><span class="sub-title">子代理</span>${pills.join('')}<span class="sub-caret">▾</span></summary>
      <div class="sub-list">${items}</div>
    </details>`;
  }

  /* ---------- data fetch ---------- */
  function dataMode() {
    if (state.okCount > 0) return 'ok';
    if (state.failStreak > 0) return 'err';
    return 'loading';
  }

  async function fetchWindows() {
    const r = await fetch('/api/windows');
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const d = await r.json();
    state.windows = d.windows || [];
    state.pending = d.pending || [];
    if (syncOutgoingFromPending()) rerenderCurrentEvents('keep');
    const subSig = (w) => ((w.subagents && w.subagents.active) || []).map((s) => [s.id, s.status, s.description, s.last].join(':')).join(',') +
      '|' + ((w.subagents && w.subagents.recent) || []).map((s) => [s.id, s.status].join(':')).join(',');
    // 结构签名只放「侧栏/总览实际显示的结构字段」；高频变化的上下文百分比、状态原因、
    // 活动时间不进签名（由 _patchWinVolatile 原地更新，避免每 2 秒整表重绘导致左侧列表抖动）。
    const part = state.windows.map((w) => [
      winKey(w), w.state, w.responsibility, w.label, w.file_id, w.project_key, w.pid, w.shell_flag ? 1 : 0,
      w.linked_label || '', w.model || '', w.managed ? 1 : 0, w.term ? 1 : 0, w.via_router ? 1 : 0,
      w.context_pct == null ? '' : (w.context_pct >= 80 ? 'warn' : 'ok'),
      subSig(w),
    ].join('|')).join('\n');
    const sig = part + '#' + (state.selectedWinKey || '') + '#' + (state.viewingSub ? 'sub' : 'main');
    if (sig !== state.winSig) {
      state.winSig = sig;
      state.ovMinute = Math.floor(Date.now() / 60000);
      if (state.winListPointerDown) {
        state.winPendingRender = true;
        if (_winPendingTimer) clearTimeout(_winPendingTimer);
        _winPendingTimer = setTimeout(() => { _winPendingTimer = null; _flushPendingWindowsRender(); }, 1500);
      } else {
        state.winPendingRender = false;
        renderWindows();
        renderOverview();
        if (state.tab === 'chat') renderChatWinbar();
      }
    } else {
      _patchWinVolatile();
      const minuteBucket = Math.floor(Date.now() / 60000);
      if (minuteBucket !== state.ovMinute) {
        state.ovMinute = minuteBucket;
        if (state.tab === 'overview' && !(document.activeElement && document.activeElement.isContentEditable)) renderOverview();
      }
    }
    els.winCount.textContent = state.dataMode === 'err' ? '—' : state.windows.filter((w) => w.kind !== 'background').length;
  }

  // 原地更新高频字段（不替换 DOM 节点）：上下文进度条/百分比、总览窗口卡的状态原因行。
  function _patchWinVolatile() {
    try {
      const byKey = new Map();
      state.windows.forEach((w) => byKey.set(winKey(w), w));
      document.querySelectorAll('.ctx-wrap[data-ctx-win]').forEach((el) => {
        const w = byKey.get(el.getAttribute('data-ctx-win'));
        if (!w || w.context_pct == null) return;
        const p = w.context_pct, c = ctxCls(p);
        const cls = 'ctx-wrap ' + c;
        if (el.className !== cls) el.className = cls;
        const tip = `上下文 ${p}% · ${fmtTokens(w.context_used)}/${fmtTokens(w.context_limit)}`;
        if (el.title !== tip) el.title = tip;
        const bar = el.querySelector('.ctx-bar i');
        if (bar) { const wd = Math.min(100, p) + '%'; if (bar.style.width !== wd) bar.style.width = wd; }
        const txt = el.querySelector('.ctx-txt');
        if (txt && txt.textContent !== p + '%') txt.textContent = p + '%';
      });
      document.querySelectorAll('.wc-reason[data-reason-win]').forEach((el) => {
        const w = byKey.get(el.getAttribute('data-reason-win'));
        if (!w || w.kind === 'background') return;
        const t = bgReasonText(w) || '';
        if (el.textContent !== t) el.textContent = t;
      });
    } catch (e) {}
  }

  let _winPendingTimer = null;
  function _flushPendingWindowsRender() {
    if (state.winListPointerDown || !state.winPendingRender) return;
    state.winPendingRender = false;
    renderWindows();
    renderOverview();
    if (state.tab === 'chat') renderChatWinbar();
  }
  function _flushPendingSessionsRender() {
    if (state.sessionsPointerDown || !state.sessionsDirty) return;
    if (_sessionsSelecting()) return;
    state.sessionsDirty = false;
    renderSidebar();
  }

  function _sessionsSelecting() {
    try {
      const sel = window.getSelection && window.getSelection();
      if (sel && !sel.isCollapsed && sel.anchorNode && els.sessions && els.sessions.contains(sel.anchorNode)) return true;
    } catch (e) {}
    return false;
  }
  async function fetchSessions() {
    const r = await fetch('/api/sessions');
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const d = await r.json();
    state.sessions = d.sessions || [];
    const nowBucket = Math.floor(Date.now() / 60000);
    const sig = nowBucket + '#' + state.query + '#' + state.sessions.map((s) => [
      s.project_key, s.id, s.title || '', s.sidechain ? 1 : 0,
      fmtAgo(s.mtime), fmtSize(s.size),
    ].join('|')).join('\n');
    if (sig === state.sessSig) return;
    state.sessSig = sig;
    if (state.sessionsPointerDown || _sessionsSelecting()) { state.sessionsDirty = true; return; }
    state.sessionsDirty = false;
    renderSidebar();
  }

  async function fetchRoute(force) {
    try {
      const r = await fetch('/api/route');
      const d = await r.json();
      const sig = JSON.stringify([d.decision, d.execution, d.proxy_mode, d.datalist, d.rules, d.log && d.log.length, d.proxy_url]);
      state.route = d;
      if (d.router_default && !state.routerPrefInit) { state.newRouter = false; state.routerPrefInit = true; }
      renderRouteStrip();
      if (sig !== state.routeSig) { state.routeSig = sig; if (state.tab === 'route' && !routeEditing() && state.routeMode === 'dual') renderRoute(); }
    } catch (e) {}
  }
  function routeEditing() {
    const a = document.activeElement;
    return !!(a && a.closest && a.closest('#view-route'));
  }

  async function fetchMech() {
    try {
      const r = await fetch('/api/mechanisms');
      if (!r.ok) return;
      state.mech = await r.json();
      if (state.tab === 'mech') renderMech();
    } catch (e) {}
  }
  async function fetchMcp() {
    try {
      const r = await fetch('/api/mcp');
      state.mcp = await r.json();
      if (state.tab === 'mcp') renderMcp();
    } catch (e) {}
  }
  async function fetchMemory() {
    try {
      const r = await fetch('/api/memory');
      state.memory = await r.json();
      if (state.tab === 'memory') renderMemory();
    } catch (e) {}
  }
  async function fetchTasks() {
    try {
      const r = await fetch('/api/tasks');
      state.tasks = await r.json();
      if (state.tab === 'tasks') renderTasks();
    } catch (e) {}
  }
  async function fetchCsMode() {
    try { const r = await fetch('/api/settings/cross_session'); const d = await r.json(); state.csMode = d.value || 'default'; } catch (e) {}
  }
  async function fetchDiag() {
    try {
      const r = await fetch('/api/diagnostics');
      state.diag = await r.json();
      if (state.skipPerms === null && typeof state.diag.skip_perms_default === 'boolean') state.skipPerms = state.diag.skip_perms_default;
      const diagItems = (state.diag && state.diag.items) || [];
      const diagSig = JSON.stringify(diagItems.map((i) => [i.key, i.ok, i.label, i.detail]));
      if (diagSig === state.diagSig) return;
      state.diagSig = diagSig;
      renderDiagStrip();
    } catch (e) {}
  }
  function renderDiagStrip() {
    const el = document.getElementById('diag-strip');
    if (!el || !state.diag) return;
    const items = state.diag.items || [];
    el.innerHTML = items.map((it) => `<span class="diag-chip ${it.ok ? 'ok' : 'bad'}" data-diag-key="${esc(it.key)}" title="${esc(it.label + '：' + it.detail)}">${it.ok ? '✓' : '✗'} ${esc(it.label)}</span>`).join('');
  }

  /* ---------- 窗口菜单 / 上下文提醒 / 接续提示词 ---------- */
  function closeCtxMenu() {
    const m = document.getElementById('ctx-menu');
    if (m) m.classList.add('hidden');
    state.ctxMenu = null;
  }
  function _scrollMenuIntoView(mkey) {
    const run = () => {
      const list = els.winList;
      if (!list) return;
      const el = Array.from(list.querySelectorAll('.win-menu-inline')).find((x) => x.dataset.menuFor === mkey);
      if (!el) return;
      const lr = list.getBoundingClientRect(), er = el.getBoundingClientRect();
      const pad = 8;
      if (er.bottom > lr.bottom - pad) list.scrollTop += (er.bottom - lr.bottom + pad);
      else if (er.top < lr.top + pad) list.scrollTop -= (lr.top + pad - er.top);
    };
    try { requestAnimationFrame(() => requestAnimationFrame(run)); } catch (e) { setTimeout(run, 0); }
  }
  function toggleWinMenu(sid) {
    if (!sid) return;
    if (state.openWinMenus.has(sid)) state.openWinMenus.delete(sid);
    else state.openWinMenus.add(sid);
    renderWindows();
    if (state.openWinMenus.has(sid)) _scrollMenuIntoView(sid);
  }
  function openWinMenu(anchor, w) {
    if (!w || !w.sessionId) return;
    const m = document.getElementById('ctx-menu');
    if (!m) return;
    state.ctxMenu = { sid: w.sessionId };
    const r = anchor.getBoundingClientRect();
    const pct = w.context_pct != null ? w.context_pct + '%' : '?';
    m.innerHTML = `<div class="ctx-menu-head">${esc(w.label)} · 上下文 ${pct}${w.context_pct >= 80 ? ' · ⚠ 已超过 80%' : ''}</div>
      <button class="ctx-menu-item" data-win-action="open">打开会话</button>
      ${w.sessionId && w.kind !== 'background' && !IS_WIN_UI ? '<button class="ctx-menu-item" data-win-action="term-resume">原生终端接续（实验）：结束本窗 → 真终端 claude --resume</button>' : ''}
      <div class="ctx-menu-sep"></div>
      <button class="ctx-menu-item" data-win-action="cont-open">接续：生成提示词（可选发送到新窗口 / 填入本窗口）</button>
      ${w.managed ? '<div class="ctx-menu-sep"></div><button class="ctx-menu-item danger" data-win-action="close-win">关闭窗口</button>' : ''}`;
    m.classList.remove('hidden');
    const mw = 270;
    const left = Math.max(8, Math.min(window.innerWidth - mw - 8, r.left));
    let top = r.bottom + 4;
    if (top + 220 > window.innerHeight) top = Math.max(8, r.top - 210);
    m.style.left = left + 'px'; m.style.top = top + 'px'; m.style.width = mw + 'px';
  }
  function openEmojiPicker(anchor) {
    const m = document.getElementById('emoji-picker'); if (!m) return;
    const EMOJIS = ['😀','😎','🤓','🧑','👩','👨','🧒','🐱','🐶','🦊','🐼','🐸','🐵','🐰','🐻','🐨','🦁','🐯','🤖','👾','🚀','⭐','🍀','🔥','🎯','🌙','☕','🧠'];
    m.innerHTML = EMOJIS.map((e) => `<button class="emoji-btn" data-emoji="${e}">${e}</button>`).join('');
    m.classList.remove('hidden');
    const r = anchor.getBoundingClientRect();
    m.style.left = Math.max(8, Math.min(window.innerWidth - 268, r.left - 110)) + 'px';
    m.style.top = Math.max(8, Math.min(window.innerHeight - 170, r.bottom + 4)) + 'px';
  }
  function closeEmojiPicker() { const m = document.getElementById('emoji-picker'); if (m) m.classList.add('hidden'); }
  function setUserEmoji(e) {
    state.userEmoji = e;
    try { localStorage.setItem('ccview_user_emoji', e); } catch (err) {}
    document.querySelectorAll('.avatar.user[data-user-avatar]').forEach((el) => { el.textContent = e; });
    closeEmojiPicker();
  }

  function renderContModal() {
    const t = state.contTarget;
    const info = document.getElementById('cont-info');
    const txt = document.getElementById('cont-text');
    const src = document.getElementById('cont-source');
    const btnNew = document.getElementById('cont-new');
    const btnRep = document.getElementById('cont-replace');
    if (!t) return;
    if (info) info.innerHTML = `窗口 <b>${esc(t.label)}</b> · 上下文 ${t.context_pct != null ? t.context_pct + '%' : '?'} · ${t.managed ? '视图内' : '外部 CLI 窗口（清理将结束其进程，转录保留）'}`;
    if (txt) { txt.value = state.contPrompt || ''; txt.disabled = state.contLoading; }
    if (src) {
      if (state.contLoading) src.textContent = '正在生成接续提示词…';
      else if (state.contSource === 'local') src.textContent = '模型生成失败，已用本地摘要兜底' + (state.contErr ? '：' + state.contErr : '');
      else src.textContent = '由当前通道模型生成' + (state.contErr ? '（' + state.contErr + '）' : '') + '，可编辑后使用';
    }
    if (btnNew) btnNew.disabled = state.contLoading || !state.contPrompt;
    if (btnRep) {
      btnRep.disabled = state.contLoading || !state.contPrompt;
      btnRep.title = t.managed ? '清空本窗口（上下文归零）并填入接续提示词' : '将结束该外部窗口进程（转录保留）并新建窗口填入接续提示词';
      btnRep.textContent = t.managed ? '本窗接续…' : '本窗接续（结束本窗进程）…';
      btnRep.classList.toggle('danger-line', !t.managed);
      btnRep.classList.toggle('pref', state.contPref === 'replace');
    }
    if (btnNew) btnNew.classList.toggle('pref', state.contPref === 'new_window');
  }
  async function openContModal(sid, prefMode, pid) {
    const pidS = (pid != null && pid !== '') ? String(pid) : '';
    const matches = state.windows.filter((x) => x.sessionId === sid && (!pidS || String(x.pid) === pidS));
    const w = matches.length === 1 ? matches[0] : null;
    if (!w) { alert('找不到目标窗口（可能有多个同会话进程，请刷新后从左侧窗口重试）'); return; }
    state.contTarget = { sid, pid: w.pid, label: w.label, managed: !!w.managed, context_pct: w.context_pct };
    state.contPref = prefMode || '';
    state.contPrompt = ''; state.contLoading = true; state.contSource = ''; state.contErr = '';
    const m = document.getElementById('cont-modal');
    if (m) m.classList.remove('hidden');
    const ttl = document.getElementById('cont-title'); if (ttl) ttl.textContent = '接续提示词 · ' + w.label;
    renderContModal();
    try {
      const d = await postJson('/api/session/continuation', { sessionId: sid });
      state.contLoading = false;
      if (!d.ok) { state.contErr = d.error || '生成失败'; state.contPrompt = ''; state.contSource = 'local'; }
      else { state.contPrompt = d.prompt || ''; state.contSource = d.source || 'local'; state.contErr = d.warning || ''; }
    } catch (e) { state.contLoading = false; state.contErr = e.message; state.contSource = 'local'; }
    renderContModal();
    if (!state.contPrompt && state.contErr) { const src = document.getElementById('cont-source'); if (src) src.textContent = '生成失败：' + state.contErr; }
  }
  function closeContModal() { const m = document.getElementById('cont-modal'); if (m) m.classList.add('hidden'); state.contTarget = null; }
  async function applyContinuation(mode) {
    if (!state.contTarget) return;
    const txt = document.getElementById('cont-text');
    const prompt = (txt ? txt.value : state.contPrompt) || '';
    if (!prompt.trim()) { alert('接续提示词为空'); return; }
    if (mode === 'replace' && !state.contTarget.managed) {
      if (!confirm('将结束外部 CLI 窗口进程（会话转录保留）并新建窗口填入接续提示词，确定？')) return;
    }
    const res = await postJson('/api/session/continuation/apply', { sessionId: state.contTarget.sid, pid: state.contTarget.pid, prompt, mode });
    if (!res.ok) { alert(res.error || '操作失败'); return; }
    closeContModal();
    state.winSig = '';
    await refreshAll();
    if (res.sessionId) await waitAndOpen(res.sessionId);
  }

  /* ---------- 自动接续（Auto-Continue，2026-12-21） ---------- */
  const AUTO_REASON = {
    ready: '达到阈值，准备自动接续', below: '低于阈值', not_enrolled: '当前窗口未纳入自动接续（可能尚未完成登记或不在本次批次）',
    disabled: '自动接续未开启', scheduled: '正在执行定时任务，暂不接续', state: '当前非空闲等待状态',
    raw_status: 'CLI 原始状态不是 idle', needs_user: '等待你操作', pending: '仍有未完成工具调用',
    api_error: 'API 请求失败状态', draft: '输入框里有未发送草稿', pending_queue: '仍有待发送消息',
    term_input: '终端里有未提交输入', term_quiet: '终端刚有输入，等待稳定', quiet: '回合刚结束，等待状态稳定',
    workspace_untrusted: '原生终端目录未在 Claude CLI 中信任（新窗口会停在信任确认页）；可点「信任并继续」，或先在该目录手动信任，或改用视图窗口',
    slot_transfer_failed: '窗口已替换但槽位继承失败，已暂停待确认（可点重试）',
    no_new_turn: '窗口尚未完成登记后的新回合', no_context: '暂无有效上下文用量',
    chain_paused: '接续后无新用户输入且无工作进展，已暂停接续链（防循环）；在该窗口输入一句可恢复',
    rate_limited: '已达频率保护上限，暂不自动接续', failed: '连续失败已暂停（可重试）',
    backoff: '失败后退避中', routed: '经双层路由的窗口不自动接续', ambiguous: '同会话多窗口，无法确定目标',
    external: '外部 CLI 窗口不参与', background: '后台任务不参与', interrupted: '上次接续中断，已暂停待确认',
    delivery_unknown: '接续提示词交付不确定，已暂停', close_conflict: '旧窗口关闭冲突，已暂停', conflict: '接续冲突，已暂停',
  };
  const AUTO_STATUS_LABEL = { ok: '已接续', failed: '失败', conflict: '冲突 / 暂停', interrupted: '中断', enrolled: '已纳入', reminded: '已提醒', remind_skipped: '提醒跳过', remind_failed: '提醒失败', remind_uncertain: '交付不确定', remind_conflict: '结果冲突' };
  const AUTO_PHASE_LABEL = { generating: '正在生成接续提示词…', replacing: '正在替换窗口…' };

  function _autoShowMsg(msg, isErr) {
    state.autoMsg = msg || ''; state.autoMsgErr = !!isErr;
    const el = document.getElementById('auto-msg');
    if (el) { el.textContent = state.autoMsg; el.classList.toggle('hidden', !state.autoMsg); el.classList.toggle('err', !!isErr); }
  }

  function openAutoHelp() {
    const m = document.getElementById('auto-help-modal');
    if (m) m.classList.remove('hidden');
  }
  function closeAutoHelp() {
    const m = document.getElementById('auto-help-modal');
    if (m) m.classList.add('hidden');
  }

  function _ensureAutoView() {
    const el = els.viewAuto;
    if (!el) return null;
    if (el.querySelector('.auto-page')) return el;
    el.innerHTML = `<div class="auto-page">
      <div class="auto-head">
        <div>
          <h2>自动接续 <span class="auto-badge hidden" id="auto-badge">已开启</span><button type="button" class="auto-help-btn" id="auto-help-btn" title="查看自动接续机制" aria-label="自动接续机制说明">?</button></h2>
          <p class="auto-desc">对之后新建的 Helm 窗口（视图托管 / 原生终端）生效：上下文达到阈值、回合结束后自动在原位置接续。开启阈值提醒时，忙窗达标会先收到停等提醒，完成后由接续接管。完整机制点 ?。</p>
        </div>
        <label class="auto-switch" title="总开关：开启后仅对之后新建的窗口生效">
          <input type="checkbox" id="auto-toggle"><span class="auto-switch-ui"></span><span id="auto-toggle-txt">关闭</span>
        </label>
      </div>
      <div class="auto-slider-card">
        <div class="auto-slider-top"><span>接续阈值</span><b id="auto-thr-val">--%</b></div>
        <input type="range" id="auto-thr" min="60" max="90" step="1" value="80">
        <div class="auto-ticks"><span>60%</span><span>70%</span><span>80%</span><span>90%</span></div>
        <label class="auto-remind" title="忙窗达到阈值时先注入停等提醒（原生终端与视图窗口都支持）；暂停/定时任务/等待操作/有草稿的窗口不注入。"><input type="checkbox" id="auto-remind" checked>阈值提醒<span class="auto-remind-sub">达标先提醒窗口停等，再由自动接续接管</span></label>
        <div class="auto-rate"><label for="auto-rate">频率保护</label><input type="number" id="auto-rate" min="1" max="12" step="1" value="4"><span>次 / 30 分钟（1–12）</span></div>
        <div class="auto-rate-hint" id="auto-rate-hint">防失控：同一窗口最近 30 分钟最多自动接续 4 次；每次接续满 30 分钟后恢复 1 次额度。</div>
        <div class="auto-hint" id="auto-hint"></div>
      </div>
      <div class="auto-msg hidden" id="auto-msg"></div>
      <div class="auto-stats" id="auto-stats"></div>
      <h3 class="auto-h3">窗口监控</h3>
      <div id="auto-wins" class="auto-list"></div>
      <h3 class="auto-h3">最近记录</h3>
      <div id="auto-events" class="auto-events"></div>
    </div>`;
    const tg = el.querySelector('#auto-toggle');
    if (tg) tg.addEventListener('change', () => { saveAutoConfig({ enabled: !!tg.checked }); });
    const rng = el.querySelector('#auto-thr');
    if (rng) {
      rng.addEventListener('input', () => {
        state.autoDragging = true;
        const v = parseInt(rng.value, 10) || 80;
        const lab = el.querySelector('#auto-thr-val'); if (lab) lab.textContent = v + '%';
      });
      rng.addEventListener('change', () => {
        const v = parseInt(rng.value, 10) || 80;
        state.autoDragging = false;
        saveAutoConfig({ threshold: v });
      });
    }
    const rm = el.querySelector('#auto-remind');
    if (rm) rm.addEventListener('change', () => { saveAutoConfig({ remind_enabled: !!rm.checked }); });
    const rate = el.querySelector('#auto-rate');
    if (rate) rate.addEventListener('change', () => { saveAutoConfig({ rate_limit: parseInt(rate.value, 10) || 4 }); });
    const helpBtn = el.querySelector('#auto-help-btn');
    if (helpBtn) helpBtn.addEventListener('click', (e) => { e.preventDefault(); openAutoHelp(); });
    const winsEl = el.querySelector('#auto-wins');
    if (winsEl) winsEl.addEventListener('click', async (e) => {
      const tb = e.target.closest('[data-auto-trust]');
      if (tb) {
        tb.disabled = true;
        try {
          const d = await postJson('/api/auto_continue/trust', { sessionId: tb.dataset.sid, pid: Number(tb.dataset.pid) });
          if (!d.ok) { _autoShowMsg(d.error || '信任确认失败', true); }
          else { state.auto = d; renderAuto(); _autoShowMsg('已确认信任该目录；达到阈值后自动接续，新原生终端会自动确认信任页', false); }
        } catch (err) { _autoShowMsg('信任确认失败：' + err.message, true); }
        finally { tb.disabled = false; }
        return;
      }
      const eb = e.target.closest('[data-auto-enroll]');
      if (eb) {
        eb.disabled = true;
        try {
          const d = await postJson('/api/auto_continue/enroll', { sessionId: eb.dataset.sid, pid: Number(eb.dataset.pid) });
          if (!d.ok) { _autoShowMsg(d.error || '纳入失败', true); }
          else { state.auto = d; renderAuto(); _autoShowMsg('已纳入自动接续（下个扫描周期起按阈值判断）', false); }
        } catch (err) { _autoShowMsg('纳入失败：' + err.message, true); }
        finally { eb.disabled = false; }
        return;
      }
      const b = e.target.closest('[data-auto-retry]');
      if (!b) return;
      b.disabled = true;
      try {
        const d = await postJson('/api/auto_continue/retry', { sessionId: b.dataset.sid, pid: Number(b.dataset.pid) });
        if (!d.ok) { _autoShowMsg(d.error || '重试失败', true); }
        else { state.auto = d; renderAuto(); _autoShowMsg('已解除暂停，将在下个扫描周期重新评估', false); }
      } catch (err) { _autoShowMsg('重试失败：' + err.message, true); }
      finally { b.disabled = false; }
    });
    return el;
  }

  function _autoHandleEvents(events) {
    const evs = Array.isArray(events) ? events : [];
    if (!state.autoBaselineDone) {
      evs.forEach((e) => { if (e && e.id) state.autoSeen.add(e.id); });
      state.autoBaselineDone = true;
      return;
    }
    for (const ev of evs) {
      if (!ev || !ev.id || state.autoSeen.has(ev.id)) continue;
      state.autoSeen.add(ev.id);
      if (ev.status === 'ok' && ev.new_sid && ev.old_sid) {
        if (!state.autoFollow) state.autoFollow = { sid: ev.new_sid, old_sid: ev.old_sid, old_pid: ev.old_pid, tries: 0 };
      }
      if (state.tab === 'auto') {
        try {
          const dt = ev.ts ? new Date(ev.ts * 1000).toLocaleTimeString() : '';
          const stTxt = ev.status === 'ok' ? '已替换'
            : ev.status === 'conflict' ? '冲突已暂停'
            : ev.status === 'reminded' ? '已发送阈值提醒'
            : ev.status === 'remind_skipped' ? '阈值提醒已跳过'
            : ev.status === 'remind_uncertain' ? '提醒交付不确定'
            : ev.status === 'remind_conflict' ? '提醒结果冲突'
            : ev.status === 'remind_failed' ? '提醒发送失败'
            : ev.status === 'enrolled' ? '已纳入'
            : '失败';
          flash(`自动接续：${stTxt} ${ev.label || ''} ${dt}`);
        } catch (e) {}
      }
    }
  }

  function _renderAutoStrip() {
    const el = els.autoStrip;
    if (!el) return;
    const cfg = state.auto && state.auto.config;
    if (!cfg || !cfg.enabled) { el.classList.add('hidden'); el.innerHTML = ''; return; }
    el.classList.remove('hidden');
    el.innerHTML = `<span class="auto-strip-ico">♻</span><span class="auto-strip-txt">已自动开启</span><b>${esc(String(cfg.threshold))}%</b><span class="auto-strip-txt">自动接续</span>`;
  }

  async function fetchAutoCont() {
    if (state.autoFetching || state.autoSaving || state.autoDragging) return;
    state.autoFetching = true;
    try {
      const r = await fetch('/api/auto_continue');
      const d = await r.json();
      if (d && d.ok) {
        state.auto = d;
        _autoHandleEvents(d.events || []);
        _renderAutoStrip();
        if (state.tab === 'auto') renderAuto();
      }
    } catch (e) { /* 静默轮询失败；错误由全局状态展示 */ }
    finally { state.autoFetching = false; }
  }

  async function saveAutoConfig(patch) {
    if (state.autoSaving) return;
    state.autoSaving = true;
    _autoShowMsg('', false);
    const payload = { ...patch };
    if (state.auto && state.auto.config && state.auto.config.revision != null) payload.revision = state.auto.config.revision;
    try {
      const d = await postJson('/api/auto_continue', payload);
      if (!d || !d.ok) {
        state.autoSaving = false;
        _autoShowMsg((d && d.error) || '保存失败', true);
        if (state.auto && state.auto.config) state.auto.config.revision = state.auto.config.revision; // 保持已确认配置
        renderAuto();
        return;
      }
      state.auto = d;
      _autoShowMsg('', false);
    } catch (e) {
      _autoShowMsg('保存失败：' + ((e && e.message) || '网络错误'), true);
    }
    state.autoSaving = false;
    _renderAutoStrip();
    if (state.tab === 'auto') renderAuto();
  }

  function renderAuto() {
    const el = _ensureAutoView();
    if (!el) return;
    const d = state.auto;
    const msgEl = document.getElementById('auto-msg');
    if (msgEl) { msgEl.textContent = state.autoMsg || ''; msgEl.classList.toggle('hidden', !state.autoMsg); msgEl.classList.toggle('err', !!state.autoMsgErr); }
    if (!d || !d.config) return;
    const cfg = d.config;
    const thr = state.autoDragging ? (parseInt((document.getElementById('auto-thr') || {}).value, 10) || cfg.threshold) : cfg.threshold;
    const badge = document.getElementById('auto-badge'); if (badge) badge.classList.toggle('hidden', !cfg.enabled);
    const tg = document.getElementById('auto-toggle'); if (tg && !state.autoSaving) tg.checked = !!cfg.enabled;
    const tgTxt = document.getElementById('auto-toggle-txt'); if (tgTxt) tgTxt.textContent = cfg.enabled ? '已开启' : '关闭';
    const rng = document.getElementById('auto-thr');
    if (rng && !state.autoDragging && document.activeElement !== rng) { rng.disabled = !!state.autoSaving; rng.value = String(cfg.threshold); }
    else if (rng) rng.disabled = !!state.autoSaving;
    const rm = document.getElementById('auto-remind');
    if (rm) { rm.disabled = !!state.autoSaving; if (!state.autoSaving) rm.checked = cfg.remind_enabled !== false; }
    const rate = document.getElementById('auto-rate');
    if (rate && !state.autoSaving) rate.value = String(cfg.rate_limit != null ? cfg.rate_limit : 4);
    const rateHint = document.getElementById('auto-rate-hint');
    if (rateHint) rateHint.textContent = `防失控：同一窗口最近 30 分钟最多自动接续 ${cfg.rate_limit != null ? cfg.rate_limit : 4} 次；每次接续满 30 分钟后恢复 1 次额度。`;
    const lab = document.getElementById('auto-thr-val'); if (lab) lab.textContent = thr + '%';
    const hint = document.getElementById('auto-hint');
    if (hint) hint.textContent = cfg.enabled
      ? `开启中（批次 ${String(cfg.epoch || '').slice(0, 6)}）：新建窗口自动登记；上下文 ≥ ${cfg.threshold}% 且回合结束后自动接续${cfg.remind_enabled !== false ? '；忙窗达标先收停等提醒' : '；阈值提醒已关闭'}。旧窗口可点「纳入自动接续」。`
      : `未开启：打开开关后再新建窗口；阈值（当前 ${cfg.threshold}%）与阈值提醒（默认勾选）可先设好。开启前已存在的窗口不会追溯纳入。`;
    const rows = Array.isArray(d.windows) ? d.windows : [];
    const watchN = rows.filter((r) => r.enrolled).length;
    const readyN = rows.filter((r) => r.eligible || r.phase === 'generating' || r.phase === 'replacing').length;
    const badN = rows.filter((r) => ['failed', 'paused', 'delivery_unknown', 'close_conflict', 'conflict', 'interrupted'].includes(r.reason) || r.paused_reason).length;
    const stats = document.getElementById('auto-stats');
    if (stats) stats.innerHTML = `<div class="auto-stat"><b>${watchN}</b><span>已纳入监控</span></div><div class="auto-stat ${readyN ? 'hot' : ''}"><b>${readyN}</b><span>达标 / 接续中</span></div><div class="auto-stat ${badN ? 'bad' : ''}"><b>${badN}</b><span>需处理</span></div><div class="auto-stat"><b>${esc(String(cfg.threshold))}%</b><span>当前阈值</span></div>`;
    const winsEl = document.getElementById('auto-wins');
    if (winsEl) {
      if (!rows.length) winsEl.innerHTML = '<div class="auto-empty">当前没有 Helm 创建的托管窗口或原生终端窗口。</div>';
      else winsEl.innerHTML = rows.map((r) => {
        const pct = r.context_pct == null ? '—' : (r.context_pct + '%');
        const pctHot = r.context_pct != null && r.context_pct >= cfg.threshold;
        const phase = AUTO_PHASE_LABEL[r.phase] || '';
        const reason = phase || AUTO_REASON[r.reason] || r.reason_text || '';
        const retryable = !!(r.attempts > 0 || r.paused_reason || ['failed', 'chain_paused', 'rate_limited', 'delivery_unknown', 'close_conflict', 'conflict', 'interrupted'].includes(r.reason));
        const tags = `${r.term ? '<span class="auto-tag term">原生终端</span>' : '<span class="auto-tag">视图托管</span>'}${r.enrolled ? `<span class="auto-tag on">${r.reason === 'no_new_turn' ? '已纳入·待新回合' : '已纳入'}</span>` : '<span class="auto-tag off">未纳入</span>'}${r.generation ? `<span class="auto-tag">第 ${r.generation} 次接续</span>` : ''}`;
        const err = r.last_error ? `<div class="auto-row-err">${esc(r.last_error)}</div>` : '';
        const phaseCls = (r.phase || r.eligible) ? ' hot' : (r.paused_reason || ['failed', 'conflict', 'delivery_unknown', 'close_conflict', 'interrupted'].includes(r.reason) ? ' bad' : '');
        const trustBtn = r.reason === 'workspace_untrusted' ? `<button type="button" class="btn-ghost sm" data-auto-trust data-sid="${esc(r.sessionId)}" data-pid="${esc(r.pid)}" title="在 Helm 内确认信任该目录（只记在 Helm 本机 trust_consents.json，不写 Claude CLI 信任配置）；确认后自动接续替换的新原生终端会自动确认信任页">信任并继续</button>` : '';
        const enrollBtn = !r.enrolled ? `<button type="button" class="btn-ghost sm" data-auto-enroll data-sid="${esc(r.sessionId)}" data-pid="${esc(r.pid)}" title="把该窗口纳入本次自动接续批次（下个扫描周期起生效）">纳入自动接续</button>` : '';
        const retryBtn = retryable ? `<button type="button" class="btn-ghost sm" data-auto-retry data-sid="${esc(r.sessionId)}" data-pid="${esc(r.pid)}" title="解除暂停/清零失败计数，下个扫描周期重新评估">重试</button>` : '';
        return `<div class="auto-row${phaseCls}">
          <div class="auto-row-main">
            <div class="auto-row-title"><b>${esc(r.label || String(r.sessionId || '').slice(0, 8))}</b>${tags}</div>
            <div class="auto-row-sub">${esc(r.state_label || r.state || '')}${r.state_reason ? ' · ' + esc(r.state_reason) : ''} · ${esc(r.model || '默认模型')}</div>
          </div>
          <div class="auto-row-pct${pctHot ? ' hot' : ''}">${esc(pct)}</div>
          <div class="auto-row-reason">${esc(reason)}${err}</div>
          <div class="auto-row-act">${trustBtn}${enrollBtn}${retryBtn}</div>
        </div>`;
      }).join('');
    }
    const evEl = document.getElementById('auto-events');
    if (evEl) {
      const evs = (Array.isArray(d.events) ? d.events : []).slice(-15).reverse();
      if (!evs.length) evEl.innerHTML = '<div class="auto-empty">尚无自动接续记录。</div>';
      else evEl.innerHTML = evs.map((e) => {
        const t = e.ts ? new Date(e.ts * 1000).toLocaleTimeString() : '';
        const stLabel = AUTO_STATUS_LABEL[e.status] || e.status || '';
        const lbl = e.label ? `「${e.label}」` : '';
        const extra = e.error || e.message || '';
        return `<div class="auto-ev ${esc(e.status || '')}"><span class="auto-ev-time">${esc(t)}</span><span class="auto-ev-st">${esc(stLabel)}</span><span class="auto-ev-txt">${esc(lbl)}${e.pct != null ? ` · 触发 ${esc(String(e.pct))}%` : ''}${e.new_sid ? ' → 新窗口' : ''}${extra ? ' · ' + esc(String(extra)).slice(0, 180) : ''}</span></div>`;
      }).join('');
    }
  }

  function _maybeAutoFollow() {
    const f = state.autoFollow;
    if (!f || state.autoFollowing) return;
    if (state.tab !== 'chat' || state.viewingSub) { state.autoFollow = null; return; }
    // 旧窗口可能已从 state.windows 消失：按当前会话/窗口键身份判断是否仍在看旧窗
    const oldKey = 'i:' + f.old_sid + ':' + String(f.old_pid);
    let viewingOld = (state.selectedWinKey === oldKey);
    if (!viewingOld && !state.selectedWinKey && state.selected && state.selected.id === f.old_sid) viewingOld = true;
    if (viewingOld && state.selectedWinKey && state.selectedWinKey === oldKey) viewingOld = true;
    if (!viewingOld) { state.autoFollow = null; return; }
    const nw = state.windows.find((x) => x.sessionId === f.sid && x.kind !== 'background');
    if (!nw) {
      f.tries = (f.tries || 0) + 1;
      if (f.tries > 40) state.autoFollow = null;
      return;
    }
    state.autoFollow = null;
    state.autoFollowing = true;
    try { openWindow(winKey(nw)); } catch (e) {}
    finally { state.autoFollowing = false; }
  }

  function syncComposerDraftSoon() {
    if (state.draftTimer) clearTimeout(state.draftTimer);
    state.draftTimer = setTimeout(syncComposerDraftNow, 200);
  }
  function syncComposerDraftNow() {
    try {
      if (state.draftTimer) { clearTimeout(state.draftTimer); state.draftTimer = null; }
      const w = currentWindow();
      if (!w || !w.sessionId || w.pid == null) return;
      const key = String(w.sessionId) + ':' + String(w.pid);
      if (state.lastDraftKey && state.lastDraftKey !== key && state.lastDraftHas) {
        const idx = state.lastDraftKey.lastIndexOf(':');
        const osid = state.lastDraftKey.slice(0, idx); const opid = state.lastDraftKey.slice(idx + 1);
        postJson('/api/auto_continue/draft', { sessionId: osid, pid: opid, hasDraft: false }).catch(() => {});
      }
      const has = !!((els.composerInput && els.composerInput.value || '').trim()) || !!((state.composerImages || []).length);
      if (key === state.lastDraftKey && has === state.lastDraftHas) return;
      state.lastDraftKey = key; state.lastDraftHas = has;
      postJson('/api/auto_continue/draft', { sessionId: w.sessionId, pid: w.pid, hasDraft: has }).catch(() => {});
    } catch (e) {}
  }

  /* ---------- sidebar ---------- */
  function renderRouteStrip() {
    const el = els.routeStrip;
    if (!el) return;
    const r = state.route;
    if (!r || !r.ok) { el.innerHTML = '<span class="rs-empty">路由未加载</span>'; return; }
    const ch = r.channel || {};
    const chModel = shortModel(ch.model) || '—';
    const routed = state.windows.some((w) => w.kind !== 'background' && w.via_router);
    const injected = !!r.injected;
    const dm = shortModel(r.decision && r.decision.model) || chModel;
    const em = shortModel(r.execution && r.execution.model) || chModel;
    const dec = routed ? dm : chModel;
    const exe = routed ? em : chModel;
    const tag = routed ? '<span class="rs-tag">路由</span>' : '';
    if (!injected && !routed) {
      el.innerHTML = `<span class="rs-row"><span class="rs-label">模型</span><span class="rs-item" title="${esc(ch.model || chModel)}">${esc(chModel)}（直通 · 未注入双层）</span></span>`;
      return;
    }
    if (chModel === dec && chModel === exe) {
      el.innerHTML = `<span class="rs-row"><span class="rs-label">模型</span><span class="rs-item" title="当前 / 决策层 / 执行层 均为 ${esc(ch.model || chModel)}">${esc(chModel)}（当前·决策·执行一致）${tag}</span></span>`;
    } else {
      el.innerHTML = `<span class="rs-row"><span class="rs-label">当前</span><span class="rs-item" title="${esc(ch.model || '')}">${esc(chModel)}</span></span>
        <span class="rs-row"><span class="rs-label">决策</span><span class="rs-item" title="${esc((r.decision && r.decision.model) || '')}">${esc(dec)}</span>${tag}</span>
        <span class="rs-row"><span class="rs-label">执行</span><span class="rs-item" title="${esc((r.execution && r.execution.model) || '')}">${esc(exe)}</span>${tag}</span>`;
    }
  }

  function isHiddenJob(id) { return !!(id && state.hiddenJobs && state.hiddenJobs.has(String(id))); }
  /* 2026-12-27 用户令：窗口折叠——折叠后从左侧主列表收拢进「已折叠窗口」分组；localStorage 持久化 */
  function isFoldedWin(key) { return !!(key && state.foldedWins && state.foldedWins.has(String(key))); }
  function _saveFoldedWins() {
    try { localStorage.setItem('helm_folded_wins_v1', JSON.stringify(Array.from(state.foldedWins || []))); return true; }
    catch (e) { return false; }
  }
  function setFoldWin(key, folded) {
    const k = String(key || ''); if (!k) return;
    if (folded) state.foldedWins.add(k); else state.foldedWins.delete(k);
    const saved = _saveFoldedWins();
    state.winSig = '';
    renderWindows();
    try { flash(folded ? ('已折叠：收拢进左侧「已折叠窗口」分组（点分组可展开；点 ▴ 取消折叠）' + (saved ? '' : '；注意：折叠状态未能保存')) : '已取消折叠，放回主列表'); } catch (e) {}
  }
  function _saveHiddenJobs() {
    try { localStorage.setItem('helm_hidden_jobs_v1', JSON.stringify(Array.from(state.hiddenJobs || []))); return true; }
    catch (e) { return false; }
  }
  function hideBackgroundJob(id) {
    const jid = String(id || '');
    if (!jid) return;
    const w = state.windows.find((x) => x.kind === 'background' && String(x.id || '') === jid);
    if (!w) return;
    state.hiddenJobs.add(jid);
    const saved = _saveHiddenJobs();
    state.openWinMenus.delete('bg:' + jid);
    const wkey = winKey(w);
    if (state.selectedWinKey === wkey) {
      state.selected = null; state.detail = null; state.detailMtime = null; state.selectedWinKey = null; state.chatHasContent = false;
      try { history.replaceState(null, '', '#/overview'); } catch (e) {}
      setTab('overview');
      try { renderChatPlaceholder(); } catch (e) {}
    }
    state.winSig = '';
    renderWindows();
    renderOverview();
    try { if (state.tab === 'chat') renderChatWinbar(); } catch (e) {}
    const running = ['running', 'scheduled', 'needs_user'].includes(w.state);
    let msg = running
      ? `任务仍在运行，已从 Helm 列表隐藏（列表底部「恢复显示」可恢复）`
      : `已隐藏这条后台任务记录（列表底部「恢复显示」可恢复）`;
    if (!saved) msg += '；注意：隐藏状态未能保存，刷新后可能重新出现';
    try { flash(msg); } catch (e) {}
  }
  async function removeBackgroundJob(id) {
    const jid = String(id || '');
    if (!jid) return;
    const w = state.windows.find((x) => x.kind === 'background' && String(x.id || '') === jid);
    if (!w) return;
    // 仍在运行的任务：只从列表隐藏，不动记录；已停止/已完成的后台任务记录：归档移出（可恢复）
    if (['running', 'scheduled', 'needs_user'].includes(w.state)) { hideBackgroundJob(jid); return; }
    let res = null;
    try { res = await postJson('/api/jobs/archive', { id: jid }); } catch (e) {}
    if (!res || !res.ok) {
      hideBackgroundJob(jid);
      if (res && res.error) { try { flash('移除失败：' + res.error + '（已先从列表隐藏）'); } catch (e) {} }
      return;
    }
    state.hiddenJobs.delete(jid);
    _saveHiddenJobs();
    state.openWinMenus.delete('bg:' + jid);
    const wkey = winKey(w);
    if (state.selectedWinKey === wkey) {
      state.selected = null; state.detail = null; state.detailMtime = null; state.selectedWinKey = null; state.chatHasContent = false;
      try { history.replaceState(null, '', '#/overview'); } catch (e) {}
      setTab('overview');
      try { renderChatPlaceholder(); } catch (e) {}
    }
    state.winSig = '';
    state.windows = state.windows.filter((x) => x !== w);
    renderWindows();
    renderOverview();
    try { if (state.tab === 'chat') renderChatWinbar(); } catch (e) {}
    try { flash('已移除后台任务记录（已归档到本机，可恢复）'); } catch (e) {}
    try { refreshAll(); } catch (e) {}
  }
  function restoreHiddenJobs() {
    if (!state.hiddenJobs || !state.hiddenJobs.size) return;
    const ids = state.windows.filter((w) => w.kind === 'background' && isHiddenJob(w.id)).map((w) => String(w.id));
    if (!ids.length) return;
    ids.forEach((id) => state.hiddenJobs.delete(id));
    const saved = _saveHiddenJobs();
    state.winSig = '';
    renderWindows();
    renderOverview();
    try { if (state.tab === 'chat') renderChatWinbar(); } catch (e) {}
    try { flash(saved ? '已恢复显示隐藏的后台任务记录' : '已恢复显示；隐藏状态未能保存'); } catch (e) {}
  }
  function renderWindows() {
    const wins = state.windows;
    const mode = state.dataMode;
    const interAll = wins.filter((w) => w.kind !== 'background');
    if (state.foldedWins && state.foldedWins.size) {
      const live = new Set(interAll.map(winKey));
      let pruned = false;
      for (const k of Array.from(state.foldedWins)) { if (!live.has(k)) { state.foldedWins.delete(k); pruned = true; } }
      if (pruned) _saveFoldedWins();
    }
    const inter = interAll.filter((w) => !isFoldedWin(winKey(w)));
    const interFolded = interAll.filter((w) => isFoldedWin(winKey(w)));
    const bgAll = wins.filter((w) => w.kind === 'background');
    const bgHidden = bgAll.filter((w) => isHiddenJob(w.id));
    const bg = bgAll.filter((w) => !isHiddenJob(w.id));
    els.winCount.textContent = mode === 'err' ? '—' : interAll.length;
    const prev = els.winList.scrollTop;
    if (mode === 'err') {
      els.winList.innerHTML = `<div class="side-empty">读取失败：${esc(state.lastErr || '未知错误')}<br><span>保留上次数据</span></div>`;
      return;
    }
    if (mode === 'loading' && !wins.length) { els.winList.innerHTML = `<div class="side-empty">加载中…</div>`; return; }
    if (!wins.length) { els.winList.innerHTML = `<div class="side-empty">没有打开的窗口</div>`; return; }
    const itemHtml = (w) => {
      const key = winKey(w);
      const m = sm(w);
      const isActive = state.viewingSub === null && (state.selectedWinKey === key ||
        !!(state.selected && w.kind !== 'background' && w.sessionId === state.selected.id));
      const title = w.responsibility || w.title || w.label;
      const model = shortModel(w.model);
      const shell = w.shell_flag ? '<span class="tag-shell">Shell</span>' : '';
      const link = w.kind === 'background' && w.linked_label ? `<span class="link-tag">↔ ${esc(w.linked_label)}</span>` : '';
      const isBg = w.kind === 'background';
      const bgLive = isBg && ['running', 'scheduled', 'needs_user'].includes(w.state);
      const close = isBg
        ? `<button class="wclose bg-hide" data-hide-job="${esc(w.id || '')}" title="${bgLive ? '从列表隐藏（任务仍在运行，不停止任务）' : '移除后台任务记录（归档，不停止任务）'}">×</button>`
        : (w.managed && w.sessionId ? `<button class="wclose" data-close-sid="${esc(w.sessionId)}" title="关闭窗口">×</button>` : '');
      const mkey = key;
      const menuOpen = state.openWinMenus.has(mkey);
      const menuHtml = menuOpen ? `<div class="win-menu-inline" data-menu-for="${esc(mkey)}">
          <div class="wim-head">${isBg ? '后台任务' : '窗口功能'}${w.context_pct >= 80 ? ' · <b class="wim-warn">上下文已超 80%</b>' : ''}</div>
          <button class="wim-item" data-win-action="open" data-sid="${esc(w.sessionId || '')}" data-win="${esc(key)}">${isBg ? '查看任务' : '打开会话'}</button>
          ${!isBg && w.sessionId && !IS_WIN_UI ? `<button class="wim-item" data-win-action="term-resume" data-sid="${esc(w.sessionId)}" data-pid="${esc(w.pid || '')}"><span class="wim-t">原生终端接续（实验）</span><span class="wim-d">结束本窗进程 → 在 Helm 里用真终端（claude --resume）打开同一会话</span></button>` : ''}
          ${!isBg && w.sessionId ? `<button class="wim-item" data-win-action="cont-open" data-sid="${esc(w.sessionId)}" data-pid="${esc(w.pid || '')}"><span class="wim-t">接续（生成提示词）…</span><span class="wim-d">生成后可选：发送到新窗口（保留本窗），或填入本窗口（上下文归零）</span></button>` : ''}
          ${!isBg && w.sessionId ? `<button class="wim-item" data-win-action="compact" data-sid="${esc(w.sessionId)}" data-pid="${esc(w.pid || '')}"><span class="wim-t">压缩当前会话（compact）</span><span class="wim-d">${w.managed ? '调用 Claude Code 原生 /compact：摘要历史对话、压缩上下文，窗口保留继续运行（不清空、不换窗）' : '外部 CLI 窗口请在对应终端输入 /compact（视图不能代发斜杠命令）'}</span></button>` : ''}
          ${!isBg && w.sessionId ? `<button class="wim-item danger" data-win-action="close-win" data-sid="${esc(w.sessionId)}" data-pid="${esc(w.pid || '')}"><span class="wim-t">关闭窗口</span>${w.managed ? '' : '<span class="wim-d">结束该外部 CLI 窗口进程（会话转录保留）</span>'}</button>` : ''}
          ${isBg ? `<button class="wim-item danger" data-win-action="hide-job" data-job-id="${esc(w.id || '')}"><span class="wim-t">${bgLive ? '从列表隐藏' : '移除记录（归档）'}</span><span class="wim-d">${bgLive ? '任务仍在运行：仅从 Helm 列表隐藏（不停止任务、不改原始记录）；可在列表底部恢复' : '把这条已停止的后台任务记录归档移出列表（不删原始文件，可恢复）'}</span></button>` : ''}
        </div>` : '';
      return `<div class="witem st-${esc(w.state)} ${w.kind === 'background' ? 'bg-item' : ''} ${isActive ? 'active' : ''} ${menuOpen ? 'menu-open' : ''}" data-win="${esc(key)}" title="${esc(isBg ? bgTooltip(w, title) : title)}">
        <div class="witem-top">
          <span class="state-dot ${esc(w.state)}"></span>
          <span class="witem-label">${esc(w.label)}${shell}</span>
          ${close}
          ${isBg ? '' : `<button class="wfold" data-fold-win="${esc(key)}" title="${isFoldedWin(key) ? '取消折叠（放回主列表）' : '折叠：收拢到「已折叠窗口」分组'}">${isFoldedWin(key) ? '▴' : '▾'}</button>`}
          <span class="state-chip ${esc(w.state)}">${esc(smLabel(w))}</span>
        </div>
        <div class="witem-resp">${esc(isBg && String(w.status || '') === 'stopped' ? 'Claude Code 后台任务记录（已停止）' : title)}</div>
        <div class="witem-meta">${model ? `<span class="w-model">${esc(model)}</span>` : ''}${ctxBar(w)}${ctxWarnHtml(w)}${w.kind === 'background' ? '' : (w.term ? '<span class="tag-managed tag-term">原生终端</span>' : (w.managed ? `<span class="tag-managed">${w.via_router ? '视图·路由' : '视图·直连'}</span>` : '<span class="tag-ext">外部</span>'))}${link}</div>
        ${hookBadgeHtml(w)}
        ${subBlockHtml(w, 'side:' + key, false)}
        ${menuHtml}
      </div>`;
    };
    let html = inter.map(itemHtml).join('');
    if (!inter.length && !interFolded.length) html += `<div class="side-empty">没有打开的窗口</div>`;
    if (interFolded.length) {
      html += `<div class="wfold-group ${state.foldGroupOpen ? 'open' : ''}">` +
        `<button type="button" class="wfold-head" data-fold-toggle="1"><span class="wfold-caret">${state.foldGroupOpen ? '\u25be' : '\u25b8'}</span> 已折叠窗口 <span class="wfold-count">${interFolded.length}</span></button>` +
        `<div class="wfold-items">${interFolded.map(itemHtml).join('')}</div></div>`;
    }
    // 左侧列表不展示后台任务记录（2026-12-21 用户令：左边不需要展示任何后台任务）；
    // 交互窗口照常列出；后台任务记录仅在总览页出现，可在总览里「移除（归档）」。
    els.winList.innerHTML = html;
    els.winList.scrollTop = prev;
  }

  function renderSidebar() {
    const prevScroll = els.sessions.scrollTop;
    els.sessions.querySelectorAll('details.group[open]').forEach((d) => state.open.add(decodeURIComponent(d.dataset.pk)));
    const q = state.query.trim().toLowerCase();
    const groups = new Map();
    for (const s of state.sessions) {
      if (q && !((s.title || '') + ' ' + (s.project_path || '') + ' ' + s.id).toLowerCase().includes(q)) continue;
      const key = s.project_path || s.project_key;
      if (!groups.has(key)) groups.set(key, { key, path: s.project_path || s.project_key, pk: s.project_key, items: [], latest: 0 });
      const g = groups.get(key);
      g.items.push(s);
      g.latest = Math.max(g.latest, s.mtime);
    }
    const arr = [...groups.values()].sort((a, b) => b.latest - a.latest);
    const recentCut = Date.now() / 1000 - 7 * 86400;
    let html = '';
    for (const g of arr) {
      const isOpen = state.open.has(g.key) || !!q || g.latest >= recentCut || (state.selected && state.selected.project === g.pk);
      if (g.latest >= recentCut) state.open.add(g.key);
      html += `<details class="group" data-pk="${enc(g.pk)}" ${isOpen ? 'open' : ''}><summary title="${esc(g.path)}"><span class="group-name">${esc(shortPath(g.path))}</span><span class="group-count">${g.items.length}</span></summary>`;
      const showAll = q || state.expanded.has(g.key) || g.items.length <= 8;
      const shown = showAll ? g.items : g.items.slice(0, 8);
      for (const s of shown) {
        const active = state.selected && state.selected.project === s.project_key && state.selected.id === s.id && !state.viewingSub;
        html += `<div class="sitem ${active ? 'active' : ''}" data-pk="${enc(s.project_key)}" data-id="${enc(s.id)}" title="${esc(s.title)}">
          <div class="sitem-title">${esc(s.title || s.id)}</div>
          <div class="sitem-sub"><span>${fmtAgo(s.mtime)}</span><span>${fmtSize(s.size)}</span>${s.sidechain ? '<span class="badge-sub">子</span>' : ''}</div>
        </div>`;
      }
      if (!showAll) html += `<div class="sitem more" data-pk="${enc(g.pk)}" style="color:var(--accent);font-size:12px">还有 ${g.items.length - 8} 条</div>`;
      html += '</details>';
    }
    els.sessions.innerHTML = html || `<div class="side-empty">没有匹配的会话</div>`;
    els.sessions.scrollTop = prevScroll;
    els.histCount.textContent = state.sessions.length;
  }

  function setSide(side) {
    state.side = side;
    $$('#side-seg .seg-btn').forEach((b) => b.classList.toggle('active', b.dataset.side === side));
    els.sideWindows.classList.toggle('hidden', side !== 'windows');
    els.sideHistory.classList.toggle('hidden', side !== 'history');
  }

  /* ---------- overview ---------- */
  // 窗口是否“定时任务”只在真正执行定时任务时由状态 chip（state=scheduled）临时显示，
  // 任务结束即自动消失；不再渲染常驻绑定标签（用户 2026-12-23 令：同项目的每日/每周任务
  // 不应把刚打开的普通会话也标成定时任务）。
  function windowCardHtml(w) {
    const key = winKey(w);
    const m = sm(w);
    const title = w.responsibility || w.title || w.label;
    const model = shortModel(w.model);
    const when = w.activity_ts ? fmtAgo(w.activity_ts) : '';
    const kind = w.kind === 'background' ? '后台任务' : (w.term ? '原生终端 · 实验' : (w.managed ? (w.via_router ? '视图内 · 路由' : '视图内 · 直连') : '外部 · 路由未知'));
    const idShort = (w.kind === 'background' ? (w.id || '') : (w.sessionId || '')).slice(0, 8);
    const shell = w.shell_flag ? '<span class="tag-shell">Shell</span>' : '';
    const link = w.kind === 'background' && w.linked_label ? `<div class="wc-reason">↔ ${esc(w.linked_label)}</div>` : '';
    const bgLiveCard = w.kind === 'background' && ['running', 'scheduled', 'needs_user'].includes(w.state);
    const close = w.kind === 'background'
      ? `<button class="btn-danger-sm" data-hide-job="${esc(w.id || '')}" title="${bgLiveCard ? '从列表隐藏（任务仍在运行，不停止任务）' : '移除后台任务记录（归档，不停止任务）'}">${bgLiveCard ? '隐藏' : '移除'}</button>`
      : (w.managed && w.sessionId ? `<button class="btn-danger-sm" data-close-sid="${esc(w.sessionId)}">关闭</button>` : '');
    const modelRow = (model || w.context_pct != null)
      ? `<div class="wc-model-row">${model ? `<span class="wc-model">${esc(model)}</span>` : ''}${ctxBar(w)}${ctxWarnHtml(w)}</div>` : '';
    return `<article class="win-card ${w.kind === 'background' ? 'bg-card' : ''} st-${esc(w.state)}" data-win="${esc(key)}">
      <div class="wc-head">
        <span class="state-dot big ${esc(w.state)}"></span>
        <div class="wc-titles">
          <div class="wc-label">${esc(w.label)}${shell}</div>
          <div class="wc-kind">${kind}${idShort ? ' · #' + esc(idShort) : ''}${when ? ' · ' + esc(when) : ''}</div>
        </div>
        <span class="state-chip ${esc(w.state)}">${esc(smLabel(w))}</span>
      </div>
      <div class="wc-resp-row"><div class="wc-resp">${esc(title || '（未命名）')}</div>${w.sessionId ? `<button class="wc-edit-btn" type="button" data-edit-title="${esc(w.sessionId)}" title="编辑窗口标题">✎ 编辑</button>` : ''}</div>
      ${modelRow}
      ${hookBadgeHtml(w)}
      <div class="wc-reason" data-reason-win="${esc(key)}">${esc(bgReasonText(w))}</div>
      ${link}
      ${subBlockHtml(w, key, true)}
      <div class="wc-foot">${close}<span class="wc-open">打开 →</span></div>
    </article>`;
  }

  function startEditWindowTitle(btn) {
    const sid = btn.dataset.editTitle;
    if (!sid) return;
    const row = btn.closest('.wc-resp-row');
    const res = row && row.querySelector('.wc-resp');
    if (!res || res.isContentEditable) return;
    const orig = res.textContent;
    res.setAttribute('contenteditable', 'true');
    res.focus();
    try { const r = document.createRange(); r.selectNodeContents(res); const sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(r); } catch (e) {}
    btn.classList.add('on'); btn.textContent = '✓ 完成';
    let done = false;
    const finish = async (save) => {
      if (done) return; done = true;
      res.removeAttribute('contenteditable');
      res.classList.remove('is-editing-title');
      btn.classList.remove('on'); btn.textContent = '✎ 编辑';
      res.removeEventListener('blur', onBlur); res.removeEventListener('keydown', onKey);
      if (!save) { res.textContent = orig; return; }
      const title = res.textContent.replace(/\s+/g, ' ').trim();
      try {
        const r = await postJson('/api/window/title', { sessionId: sid, title });
        if (!r.ok) alert(r.error || '保存失败');
      } catch (e) { alert('保存失败：' + e.message); }
      state.winSig = '';
      await refreshAll();
    };
    const onBlur = () => finish(true);
    const onKey = (e) => {
      if (e.isComposing) return;
      if (e.key === 'Enter') { e.preventDefault(); res.blur(); }
      if (e.key === 'Escape') { e.preventDefault(); finish(false); }
    };
    res.classList.add('is-editing-title');
    res.addEventListener('blur', onBlur);
    res.addEventListener('keydown', onKey);
  }

  function renderOverview() {
    if (document.activeElement && document.activeElement.isContentEditable) return;
    const el = els.viewOverview;
    const prevTop = el.scrollTop;
    const act = document.activeElement;
    const focusId = (act && (act.id === 'new-win-text' || act.id === 'new-win-model' || act.id === 'new-win-router')) ? act.id : '';
    const caret = focusId && act.setSelectionRange ? act.selectionStart : null;
    const _restoreFocus = () => {
      if (!focusId) return;
      const f = document.getElementById(focusId);
      if (f) { f.focus(); try { if (caret != null && f.setSelectionRange) f.setSelectionRange(caret, caret); } catch (e) {} }
    };
    const mode = state.dataMode;
    if (mode === 'err') {
      el.innerHTML = `<div class="ov-head"><h2>窗口 <span class="ov-count">—</span></h2></div>
        <div class="ov-empty">读取失败：${esc(state.lastErr || '未知错误')}</div>`;
      el.scrollTop = prevTop;
      return;
    }
    const wins = state.windows;
    const inter = wins.filter((w) => w.kind !== 'background');
    const bgAll = wins.filter((w) => w.kind === 'background');
    const bgHidden = bgAll.filter((w) => isHiddenJob(w.id));
    const bg = bgAll.filter((w) => !isHiddenJob(w.id));
    const counts = { running: 0, scheduled: 0, needs_user: 0, waiting: 0, done: 0, unknown: 0 };
    inter.forEach((w) => { counts[w.state] = (counts[w.state] || 0) + 1; });
    const chips = ['needs_user', 'scheduled', 'running', 'waiting', 'done', 'unknown'].map((k) => {
      if (!counts[k]) return '';
      const m = STATE_META[k];
      return `<span class="sum-chip ${k}"><span class="state-dot ${k}"></span>${esc(m.label)} <b>${counts[k]}</b></span>`;
    }).join('');
    let interHtml = inter.map(windowCardHtml).join('');
    if (!inter.length) interHtml = `<div class="ov-empty">还没有打开的窗口：点左上「＋ 新建窗口」开始；或直接在终端运行 claude，已打开的 CLI 会话会自动出现在左侧列表。</div>`;
    let onboard = '';
    if (state.diag && !state.diag.ok) {
      const bad = (state.diag.items || []).filter((i) => !i.ok && ['cli', 'provider'].includes(i.key));
      if (bad.length) {
        onboard = `<div class="ov-onboard"><b>首次使用准备：</b>${bad.map((i) => `<span class="ob-bad">✗ ${esc(i.label)}：${esc(i.detail)}</span>`).join('')}<span class="ob-actions">${bad.some((i) => i.key === 'provider') ? '<button class="btn-primary sm" id="ob-goto-route">去路由配置供应商</button>' : ''}<button class="btn-ghost" id="ob-recheck">重新检测</button></span></div>`;
      }
    }
    let bgHtml = '';
    if (bg.length) bgHtml = `<h3 class="ov-sec-h">后台任务 <span class="ov-count">${bg.length}</span></h3><div class="ov-grid">${bg.map(windowCardHtml).join('')}</div>`;
    let bgHiddenHtml = '';
    if (bgHidden.length) bgHiddenHtml = `<div class="ov-hidden-row"><span>有 ${bgHidden.length} 条后台任务记录未显示</span><button type="button" class="link-btn" id="bg-restore-all-ov">恢复显示</button></div>`;
    el.innerHTML = `<div class="ov-head">
        <div class="ov-title-row"><h2>窗口 <span class="ov-count">${mode === 'loading' && !wins.length ? '…' : inter.length}</span></h2><div class="ov-chips">${chips}</div></div>
      </div>
      ${onboard}<div class="ov-grid">${interHtml}</div>${bgHtml}${bgHiddenHtml}`;
    el.scrollTop = prevTop;
    _restoreFocus();
  }

  /* ---------- route tab ---------- */
  function provCardHtml(p) {
    return `<article class="prov-card ${p.active ? 'active' : ''}" data-pid="${esc(p.id)}">
      <div class="prov-ico">${esc(String(p.name || '?').slice(0, 1))}</div>
      <div class="prov-main">
        <div class="prov-name">${esc(p.name)}${p.active ? '<span class="prov-active">● 使用中</span>' : ''}</div>
        <div class="prov-url mono">${esc(p.base_url || '—')}</div>
        <div class="prov-meta">${esc(shortModel(p.model) || '未设模型')}${(p.support_1m || Object.values(p.role_1m || {}).some(Boolean)) ? '<span class="prov-one-m">1M</span>' : ''}${p.note ? ' · ' + esc(p.note) : ''}</div>
      </div>
      <div class="prov-actions">
        <button class="prov-btn" data-prov-test="${esc(p.id)}">测试</button>
        <button class="prov-btn" data-prov-edit="${esc(p.id)}">编辑</button>
        <button class="prov-btn primary" data-prov-use="${esc(p.id)}">${p.active ? '使用中' : '使用'}</button>
      </div>
      <div class="prov-result" id="prov-res-${esc(p.id)}"></div>
    </article>`;
  }

  function routeTabsHtml() {
    return `<div class="rt-tabs">
      <button class="rt-tab ${state.routeMode === 'direct' ? 'active' : ''}" data-rmode="direct">直通</button>
      <button class="rt-tab ${state.routeMode === 'dual' ? 'active' : ''}" data-rmode="dual">双层路由</button>
    </div>`;
  }

  function renderDirect() {
    const el = els.viewRoute;
    const pv = state.providers;
    const live = (pv && pv.live) || {};
    const cards = pv
      ? ((pv.providers || []).map(provCardHtml).join('') || '<div class="ov-empty">还没有供应商，点右上角新增</div>')
      : '<div class="empty-line">加载中…</div>';
    el.innerHTML = routeTabsHtml() + `<div class="prov-top">
        <div><b>直通</b><span class="prov-sub"> 选择一个供应商和模型，不启用决策 / 执行分离</span></div>
        <div class="prov-top-right">${state.provMsg ? `<span class="route-msg">${esc(state.provMsg)}</span>` : ''}<button class="btn-primary" id="prov-new">＋ 新增供应商</button></div>
      </div>
      <div class="prov-list">${cards}</div>
      <div class="route-note">当前生效：<b>${esc(shortModel(live.model) || '—')}</b> @ ${esc(live.base_url || '—')}（新窗口生效）</div>`;
  }

  const PROV_ROLE_KEYS = ['sonnet', 'opus', 'fable', 'haiku', 'subagent'];
  function _fillSelect(id, value, models, placeholder) {
    const el = document.getElementById(id);
    if (!el) return;
    const vals = [];
    const add = (v) => { v = String(v || '').trim(); if (v && !vals.includes(v)) vals.push(v); };
    add(value);
    (models || []).forEach(add);
    el.innerHTML = `<option value="">${esc(placeholder || '未设置')}</option>` + vals.map((v) => `<option value="${esc(v)}">${esc(v)}</option>`).join('');
    el.value = value || '';
  }
  function _provAllModels(extra) {
    const list = [];
    const add = (v) => { v = String(v || '').trim(); if (v && !list.includes(v)) list.push(v); };
    (state.pfModels || []).forEach(add);
    (extra || []).forEach(add);
    return list;
  }
  function openProvModal(id) {
    const pv = state.providers || { providers: [] };
    const p = id ? (pv.providers || []).find((x) => x.id === id) : null;
    const m = document.getElementById('prov-modal');
    if (!m) return;
    state.provEditing = { id: id || null };
    state.pfModels = [];
    const set = (eid, v) => { const e = document.getElementById(eid); if (e) e.value = v || ''; };
    set('pf-name', p ? p.name : ''); set('pf-note', p ? p.note : ''); set('pf-url', p ? p.base_url : '');
    const k = document.getElementById('pf-key');
    if (k) {
      k.value = ''; k.type = 'password';
      k.placeholder = (p && p.key_set) ? ('已配置 ' + (p.key_masked || '***') + '（留空不改）') : 'sk-...';
      k.onmouseenter = () => { k.type = 'text'; };
      k.onmouseleave = () => { k.type = 'password'; };
      k.onblur = () => { k.type = 'password'; };
    }
    // 编辑已有供应商：取回已保存的 API Key 填进密码框（默认小黑点；悬停显明文，移开恢复隐藏）
    if (p && p.key_set && k) {
      const wantId = p.id;
      postJson('/api/providers/key', { id: wantId }).then((res) => {
        if (!res || !res.ok) return;
        if (!state.provEditing || state.provEditing.id !== wantId) return;
        const kk = document.getElementById('pf-key');
        if (!kk || kk.value) return;
        kk.value = res.api_key || '';
        try { kk.type = kk.matches(':hover') ? 'text' : 'password'; } catch (e) { kk.type = 'password'; }
      }).catch(() => {});
    }
    const roles = (p && p.role_models) || {};
    const defVal = (p && p.model) || '';
    const has1m = !!(p && (p.support_1m || Object.values(p.role_1m || {}).some(Boolean) || /\[1m\]/i.test(defVal) || PROV_ROLE_KEYS.some((rk) => /\[1m\]/i.test(String(roles[rk] || '')))));
    const c1 = document.getElementById('pf-1m'); if (c1) c1.checked = has1m;
    PROV_ROLE_KEYS.forEach((rk) => _fillSelect('pf-sel-' + rk, roles[rk] || '', [], '未设置'));
    _fillSelect('pf-sel-model', defVal, [], '未设置');
    _fillSelect('pf-model-pick', '', [], '（总）选择要覆盖的模型…');
    const st = document.getElementById('pf-model-status'); if (st) st.textContent = '';
    const t = document.getElementById('prov-modal-title'); if (t) t.textContent = p ? '编辑供应商' : '新增供应商';
    m.classList.remove('hidden');
    if (p && p.key_set) setTimeout(() => { fetchProviderModels(); }, 80);
  }
  async function fetchProviderModels() {
    const st = document.getElementById('pf-model-status');
    const val = (id) => (document.getElementById(id) || {}).value || '';
    if (st) st.textContent = '正在查询可用模型…';
    let res;
    try { res = await postJson('/api/providers/models', { id: (state.provEditing && state.provEditing.id) || '', base_url: val('pf-url').trim(), api_key: val('pf-key').trim() }); }
    catch (e) { res = { ok: false, error: e.message }; }
    if (!res.ok) { if (st) st.textContent = '获取失败：' + (res.error || ''); return; }
    state.pfModels = res.models || [];
    const keep = (id) => (document.getElementById(id) || {}).value || '';
    PROV_ROLE_KEYS.forEach((rk) => _fillSelect('pf-sel-' + rk, keep('pf-sel-' + rk), state.pfModels, '未设置'));
    _fillSelect('pf-sel-model', keep('pf-sel-model'), state.pfModels, '未设置');
    _fillSelect('pf-model-pick', keep('pf-model-pick'), state.pfModels, `（总）选择要覆盖的模型（${state.pfModels.length} 个）`);
    if (st) st.textContent = `共 ${state.pfModels.length} 个模型`;
  }
  function autofillProviderModel() {
    const pick = document.getElementById('pf-model-pick');
    const chosen = (pick && pick.value) || '';
    if (!chosen) { alert('请先在「（总）选择要覆盖的模型」里选一个模型'); return; }
    PROV_ROLE_KEYS.forEach((rk) => {
      const el = document.getElementById('pf-sel-' + rk);
      if (el) {
        const has = Array.from(el.options).some((o) => o.value === chosen);
        if (!has) { const op = document.createElement('option'); op.value = chosen; op.textContent = chosen; el.appendChild(op); }
        el.value = chosen;
      }
    });
  }
  function closeProvModal() {
    state.provEditing = null;
    const k = document.getElementById('pf-key'); if (k) { k.value = ''; k.type = 'password'; }
    const m = document.getElementById('prov-modal'); if (m) m.classList.add('hidden');
  }
  async function saveProvider() {
    const val = (id) => (document.getElementById(id) || {}).value || '';
    const checked = (id) => !!(document.getElementById(id) || {}).checked;
    const roleModels = {};
    PROV_ROLE_KEYS.forEach((rk) => { roleModels[rk] = val('pf-sel-' + rk).trim(); });
    const one = checked('pf-1m');
    const role1m = {}; PROV_ROLE_KEYS.forEach((rk) => { role1m[rk] = one; });
    const payload = {
      id: (state.provEditing && state.provEditing.id) || undefined,
      name: val('pf-name').trim(), note: val('pf-note').trim(),
      base_url: val('pf-url').trim(), api_key: val('pf-key').trim(),
      model: val('pf-sel-model').trim(),
      role_models: roleModels, role_1m: role1m, support_1m: one,
    };
    if (!payload.name) { alert('名称不能为空'); return; }
    const res = await postJson('/api/providers/save', payload);
    if (!res.ok) { alert(res.error || '保存失败'); return; }
    closeProvModal();
    state.provMsg = '已保存：' + payload.name;
    await fetchProviders(true);
    if (state.tab === 'route' && state.routeMode !== 'dual') renderDirect();
  }

  async function fetchProviders(force) {
    try {
      const r = await fetch('/api/providers');
      const d = await r.json();
      state.providers = d;
      if (state.tab === 'route' && state.routeMode !== 'dual' && !state.provEditing) renderDirect();
    } catch (e) {}
  }

  function updateRouteModelSelect(id) {
    const sel = document.getElementById('rt-' + id + '-model');
    if (!sel) return;
    const cur = sel.value || '';
    const vals = [];
    const add = (v) => { v = String(v || '').trim(); if (v && !vals.includes(v)) vals.push(v); };
    add(cur);
    ((state.routeModels && state.routeModels[id]) || []).forEach(add);
    sel.innerHTML = '<option value="">未选择</option>' + vals.map((v) => `<option value="${esc(v)}">${esc(v)}</option>`).join('');
    sel.value = cur;
  }
  async function fetchRouteModels(id, manual) {
    const layer = id === 'dec' ? 'decision' : 'execution';
    const btn = document.querySelector(`[data-layer-models="${id}"]`);
    if (btn) { btn.disabled = true; btn.textContent = '查询中…'; }
    const baseEl = document.getElementById('rt-' + id + '-url');
    const keyEl = document.getElementById('rt-' + id + '-key');
    let res;
    try { res = await postJson('/api/route/layer_models', { layer, base_url: baseEl ? baseEl.value.trim() : '', api_key: keyEl ? keyEl.value.trim() : '' }); }
    catch (e) { res = { ok: false, error: e.message }; }
    if (res.ok) {
      state.routeModels[id] = res.models || [];
      updateRouteModelSelect(id);
      if (btn) { btn.disabled = false; btn.textContent = `↻ 获取模型（${res.count || state.routeModels[id].length}）`; }
    } else {
      if (btn) { btn.disabled = false; btn.textContent = '↻ 获取模型'; }
      if (manual) alert('获取模型失败：' + (res.error || ''));
    }
  }
  function fillNewWinModelSelect(models, keep) {
    const sel = document.getElementById('nw-model');
    if (!sel) return;
    const vals = [];
    const add = (v) => { v = String(v || '').trim(); if (v && !vals.includes(v)) vals.push(v); };
    const ch = (state.route && state.route.channel && state.route.channel.model) || '';
    add(ch);
    (models || []).forEach(add);
    const cur = keep !== undefined ? String(keep || '') : (sel.value || '');
    sel.innerHTML = '<option value="">默认（当前通道）</option>' + vals.map((v) => `<option value="${esc(v)}">${esc(v)}</option>`).join('');
    sel.value = (cur && vals.includes(cur)) ? cur : '';
  }
  function renderNewWinModelStatus() {
    const st = document.getElementById('nw-model-status');
    if (!st) return;
    if (state.nwModelsLoading) { st.textContent = '正在从当前直连供应商获取模型列表…'; st.className = 'pf-status'; return; }
    if (state.nwModelsErr) { st.textContent = '获取模型列表失败：' + state.nwModelsErr + '（仍可选默认当前通道）'; st.className = 'pf-status err'; return; }
    if (state.nwModels && state.nwModels.length) {
      const who = state.nwProviderName || state.nwProviderBase || '当前直连供应商';
      st.textContent = `已同步直连「${who}」的模型列表（${state.nwModels.length} 个）`;
      st.className = 'pf-status ok'; return;
    }
    st.textContent = ''; st.className = 'pf-status';
  }
  async function fetchNewWinModels() {
    const seq = ++state.nwModelsSeq;
    state.nwModelsLoading = true; state.nwModelsErr = '';
    state.nwModels = []; state.nwProviderName = ''; state.nwProviderBase = '';
    renderNewWinModelStatus();
    let res;
    try { res = await postJson('/api/providers/models', {}); } catch (e) { res = { ok: false, error: e.message }; }
    if (seq !== state.nwModelsSeq) return;
    state.nwModelsLoading = false;
    if (res && res.ok && Array.isArray(res.models)) {
      state.nwModels = res.models; state.nwModelsTs = Date.now();
      state.nwProviderName = res.provider_name || '';
      state.nwProviderBase = res.base_url || '';
    } else {
      state.nwModelsErr = (res && res.error) || '获取失败';
    }
    const m = document.getElementById('new-win-modal');
    if (m && !m.classList.contains('hidden')) {
      fillNewWinModelSelect(state.nwModels || []);
      renderNewWinModelStatus();
    }
  }
  const NW_DEF_KEYS = { router: 'helm_nw_router_default', skip: 'helm_nw_skip_default', term: 'helm_nw_term_default' };
  function readNwDefault(kind) {
    try { const v = localStorage.getItem(NW_DEF_KEYS[kind]); return v === '1' ? true : (v === '0' ? false : null); } catch (e) { return null; }
  }
  function writeNwDefault(kind, on) {
    try { localStorage.setItem(NW_DEF_KEYS[kind], on ? '1' : '0'); } catch (e) {}
  }
  function openNewWinModal() {
    const m = document.getElementById('new-win-modal');
    if (!m) return;
    state.nwModels = []; state.nwModelsErr = ''; state.nwModelsLoading = false;
    fillNewWinModelSelect([], '');
    const t = document.getElementById('nw-text'); if (t) t.value = '';
    const c = document.getElementById('nw-cwd'); if (c) c.value = state.newCwd || '';
    const injected = !!(state.route && state.route.injected);
    const routerDef = readNwDefault('router') === true && injected;
    const r = document.getElementById('nw-router'); if (r) { r.checked = routerDef || !!(state.newRouter && injected); r.disabled = !injected; r.title = injected ? '' : '尚未注入：请先到「路由 → 双层路由」点「注入角色分离/执行机制」'; }
    const rd = document.getElementById('nw-router-def'); if (rd) { rd.checked = routerDef; rd.disabled = !injected; rd.title = injected ? '勾选后，以后打开「新建窗口」时默认勾选「经双层路由」' : '尚未注入：请先到「路由 → 双层路由」点「注入角色分离/执行机制」'; }
    const skipRaw = readNwDefault('skip');
    const skipDef = skipRaw === null ? (state.skipPerms !== false) : skipRaw;
    const sk = document.getElementById('nw-skip'); if (sk) sk.checked = skipDef;
    const sd = document.getElementById('nw-skip-def'); if (sd) sd.checked = skipDef;
    const termRaw = readNwDefault('term');
    const termDef = termRaw === null ? true : termRaw;   // 默认开启（未设置过时勾上）
    const tm = document.getElementById('nw-term'); if (tm) tm.checked = termDef;
    const td = document.getElementById('nw-term-def'); if (td) td.checked = termDef;
    renderNewWinModelStatus();
    m.classList.remove('hidden');
    fetchNewWinModels();
  }
  function closeNewWinModal() { const m = document.getElementById('new-win-modal'); if (m) m.classList.add('hidden'); }
  function openDirPicker(targetId) {
    const m = document.getElementById('dir-modal');
    if (!m) return;
    state.dirErr = '';
    state.dirTarget = targetId || 'nw-cwd';
    m.classList.remove('hidden');
    const el = document.getElementById(state.dirTarget);
    let start = (el && el.value) || state.newCwd || '';
    loadDir(start);
  }
  function closeDirPicker() { const m = document.getElementById('dir-modal'); if (m) m.classList.add('hidden'); }
  async function loadDir(path) {
    state.dirLoading = true; state.dirErr = '';
    renderDirModal();
    try {
      const r = await fetch('/api/fs/dirs' + (path ? '?path=' + encodeURIComponent(path) : ''));
      const d = await r.json();
      if (d.ok) {
        state.dirPath = d.path || ''; state.dirParent = d.parent || '';
        state.dirDirs = d.dirs || []; state.dirHome = d.home || ''; state.dirDesktop = d.desktop || '';
      } else {
        state.dirErr = d.error || '读取失败';
        if (!state.dirPath) state.dirPath = d.path || '';
      }
    } catch (e) { state.dirErr = '读取失败：' + e.message; }
    state.dirLoading = false;
    renderDirModal();
  }
  function renderDirModal() {
    const list = document.getElementById('dir-list');
    const cur = document.getElementById('dir-current');
    const st = document.getElementById('dir-status');
    const up = document.getElementById('dir-up');
    const choose = document.getElementById('dir-choose');
    if (cur) cur.textContent = state.dirPath || '（主目录）';
    if (st) st.textContent = state.dirLoading ? '读取中…' : (state.dirErr || '');
    if (up) up.disabled = state.dirLoading || !state.dirParent;
    if (choose) choose.disabled = state.dirLoading || !!state.dirErr || !state.dirPath;
    if (!list) return;
    if (state.dirLoading && !state.dirDirs.length) { list.innerHTML = '<div class="dir-empty">读取中…</div>'; return; }
    const items = state.dirDirs || [];
    list.innerHTML = items.length ? items.map((d) => `<button type="button" class="dir-item" data-dir-open="${esc(d.path)}" title="${esc(d.path)}"><span class="dir-icon">📁</span><span class="dir-name">${esc(d.name)}</span></button>`).join('') : `<div class="dir-empty">${state.dirErr ? esc(state.dirErr) : '此目录下没有子文件夹'}</div>`;
  }
  function chooseCurrentDir() {
    if (!state.dirPath) return;
    state.newCwd = state.dirPath;
    ['nw-cwd', 'new-win-cwd'].forEach((id) => { const el = document.getElementById(id); if (el) el.value = state.dirPath; });
    closeDirPicker();
  }
  async function openCreatedTermWindow(sid, pid) {
    // 等窗口出现在窗口列表（CLI 写 ~/.claude/sessions 记录）；超时则先把终端直接开出来（例如等信任确认时）
    state.nwStage = '正在等待终端窗口就绪';
    for (let i = 0; i < 16; i++) {
      await refreshAll();
      const w = state.windows.find((x) => x.sessionId === sid && x.kind !== 'background');
      if (w) { openWindow(winKey(w)); return true; }
      await new Promise((r) => setTimeout(r, 400));
    }
    const key = 'i:' + sid + ':' + (pid != null ? pid : '');
    state.viewingSub = null; state.subDetail = null; state.subParent = null;
    state.selectedWinKey = key; state.selected = null; state.detail = null; state.detailMtime = null;
    state.chatHasContent = true;
    try { history.replaceState(null, '', '#/w/' + enc(key)); } catch (e) {}
    renderWindows(); renderSidebar();
    setTab('chat');
    renderTermWindow({ sessionId: sid, pid: pid, term: true, label: '原生终端', state: 'running' });
    return false;
  }

  async function createFromNewWinModal() {
    const val = (id) => (document.getElementById(id) || {}).value || '';
    const text = val('nw-text').trim();
    const model = val('nw-model').trim();
    const cwd = val('nw-cwd').trim();
    const via = !!(document.getElementById('nw-router') || {}).checked && !!(state.route && state.route.injected);
    const skipPerms = !!(document.getElementById('nw-skip') || {}).checked;
    const termWin = !!(document.getElementById('nw-term') || {}).checked;
    const btn = document.getElementById('nw-create');
    const prog = document.getElementById('nw-progress');
    const progTxt = document.getElementById('nw-progress-text');
    const t0 = Date.now();
    let timer = null;
    const setStage = (s) => {
      state.nwStage = s;
      if (progTxt) {
        const sec = Math.floor((Date.now() - t0) / 1000);
        progTxt.textContent = s + '…' + (sec > 0 ? ' 已等待 ' + sec + ' 秒' : '');
      }
    };
    const stopProgress = () => {
      if (timer) { clearInterval(timer); timer = null; }
      if (prog) prog.classList.add('hidden');
      state.nwStage = '';
    };
    if (btn) { btn.disabled = true; btn.textContent = '创建中…'; }
    if (termWin && prog) {
      prog.classList.remove('hidden');
      setStage('正在启动原生终端进程');
      timer = setInterval(() => setStage(state.nwStage || '正在启动原生终端进程'), 300);
    }
    let res;
    try {
      res = termWin
        ? await postJson('/api/term/new', { text, model, cwd: cwd || undefined, via_router: via, skip_perms: skipPerms })
        : await postJson('/api/session/new', { text, model, cwd: cwd || undefined, via_router: via, skip_perms: skipPerms });
    }
    catch (e) { res = { ok: false, error: e.message }; }
    if (btn) { btn.disabled = false; btn.textContent = '创建窗口'; }
    if (!res.ok) { stopProgress(); alert(res.error || '创建失败'); return; }
    if (termWin) {
      setStage('正在等待终端窗口就绪');
      try { await openCreatedTermWindow(res.sessionId, res.pid); }
      finally { stopProgress(); closeNewWinModal(); }
      return;
    }
    closeNewWinModal();
    await refreshAll();
    await waitAndOpen(res.sessionId);
  }

  function openInjectModal() {
    const m = document.getElementById('inject-modal');
    if (!m) return;
    document.getElementById('inject-intro').classList.remove('hidden');
    document.getElementById('inject-progress').classList.add('hidden');
    document.getElementById('inject-spinner').classList.remove('hidden');
    document.getElementById('inject-check').classList.add('hidden');
    document.getElementById('inject-actions').classList.remove('hidden');
    const cf = document.getElementById('inject-confirm');
    if (cf) cf.textContent = '确认注入';
    m.classList.remove('hidden');
  }
  function closeInjectModal() {
    if (state.injectBusy) return;
    const m = document.getElementById('inject-modal');
    if (m) m.classList.add('hidden');
  }
  async function doInject() {
    if (state.injectBusy) return;
    state.injectBusy = true;
    const intro = document.getElementById('inject-intro'), prog = document.getElementById('inject-progress');
    const actions = document.getElementById('inject-actions'), spin = document.getElementById('inject-spinner');
    const check = document.getElementById('inject-check'), status = document.getElementById('inject-status'), steps = document.getElementById('inject-steps');
    intro.classList.add('hidden'); actions.classList.add('hidden'); prog.classList.remove('hidden');
    spin.classList.remove('hidden'); check.classList.add('hidden');
    status.textContent = '正在注入中…'; status.className = 'inject-status'; steps.innerHTML = '';
    let res;
    try {
      const [rr] = await Promise.all([postJson('/api/route/inject', {}), new Promise((r) => setTimeout(r, 900))]);
      res = rr;
    } catch (e) { res = { ok: false, error: e.message }; }
    state.injectBusy = false;
    if (res.ok) {
      spin.classList.add('hidden'); check.classList.remove('hidden');
      status.textContent = '注入完成'; status.className = 'inject-status ok';
      (res.steps || []).forEach((st) => { const d = document.createElement('div'); d.textContent = '✓ ' + st; steps.appendChild(d); });
      state.injectMsg = '已注入：决策/执行均为 ' + shortModel(res.model) + '；新窗口按需手动勾选「经双层路由」';
      state.newRouter = false; state.routerPrefInit = true; state.routeSig = '';
      state.routeModels = { dec: [], exe: [] }; state.routeModelsLoaded = false;
      await fetchRoute(true); await fetchDiag();
      if (state.tab === 'route' && state.routeMode === 'dual') renderRoute();
      setTimeout(() => { const mm = document.getElementById('inject-modal'); if (mm) mm.classList.add('hidden'); }, 1100);
    } else {
      spin.classList.add('hidden');
      status.textContent = '注入失败：' + (res.error || '未知错误'); status.className = 'inject-status err';
      actions.classList.remove('hidden');
      const cf = document.getElementById('inject-confirm'); if (cf) cf.textContent = '重试';
    }
  }

  function openDebugModal() {
    const m = document.getElementById('debug-modal');
    if (!m) return;
    const rt = state.route || {};
    if (rt.proxy_ok === false) { alert('路由代理不可用：' + (rt.proxy_error || '8787 未就绪')); return; }
    const f = document.getElementById('debug-frame');
    if (f) f.src = (rt.proxy_root || 'http://127.0.0.1:8787') + '/';
    m.classList.remove('hidden');
  }
  function closeDebugModal() {
    const m = document.getElementById('debug-modal');
    if (m) m.classList.add('hidden');
    const f = document.getElementById('debug-frame');
    if (f) f.src = 'about:blank';
    state.routeSig = '';
    fetchRoute(true);
  }

  function _wireRouteKeyInputs() {
    ['dec', 'exe'].forEach((id) => {
      const el = document.getElementById('rt-' + id + '-key');
      if (!el) return;
      el.type = 'password';
      el.onmouseenter = () => { el.type = 'text'; };
      el.onmouseleave = () => { el.type = 'password'; };
      el.onblur = () => { el.type = 'password'; };
    });
  }
  async function _ensureRouteLayerKeys(force) {
    if (state.routeKeyLoading) return;
    if (state.routeKeyLoaded && !force) return;
    state.routeKeyLoading = true;
    try {
      for (const [id, layer] of [['dec', 'decision'], ['exe', 'execution']]) {
        try {
          const res = await postJson('/api/route/layer_key', { layer });
          if (res && res.ok) state.routeKeyCache[id] = res.key_file || '';
        } catch (e) {}
      }
      state.routeKeyLoaded = true;
    } finally { state.routeKeyLoading = false; }
    if (state.tab === 'route' && state.routeMode === 'dual') {
      if (!routeEditing()) renderRoute();
      else {
        ['dec', 'exe'].forEach((id) => {
          const kEl = document.getElementById('rt-' + id + '-key');
          if (kEl && !kEl.value && state.routeKeyCache[id]) kEl.value = state.routeKeyCache[id];
        });
      }
    }
  }
  function renderRoute() {
    if (state.routeMode !== 'dual') { renderDirect(); return; }
    const el = els.viewRoute;
    const r = state.route;
    if (!r) { el.innerHTML = routeTabsHtml() + '<div class="empty-line">加载中…</div>'; return; }
    ['dec', 'exe'].forEach((id) => {
      const kEl = document.getElementById('rt-' + id + '-key');
      if (kEl && kEl.closest('#view-route') && kEl.value) state.routeKeyCache[id] = kEl.value;
    });
    const dec = r.decision || {}, exe = r.execution || {};
    const list = r.datalist || [];
    const opt = (m) => `<option value="${esc(m)}"></option>`;
    const modelOpts = (id, cur) => {
      const vals = [];
      const add = (v) => { v = String(v || '').trim(); if (v && !vals.includes(v)) vals.push(v); };
      add(cur);
      ((state.routeModels && state.routeModels[id]) || []).forEach(add);
      const curv = String(cur || '').trim();
      return `<option value="">未选择</option>` + vals.map((v) => `<option value="${esc(v)}"${v === curv ? ' selected' : ''}>${esc(v)}</option>`).join('');
    };
    const layerCard = (id, title, cfg) => `<div class="route-card">
        <h3>${title}</h3>
        <label>模型<div class="rt-model-row"><select id="rt-${id}-model">${modelOpts(id, cfg.model || '')}</select><button class="btn-ghost" data-layer-models="${id}">↻ 获取模型</button></div></label>
        <label>API 地址<input id="rt-${id}-url" value="${esc(cfg.base_url || '')}" placeholder="https://api.example.com/v1"></label>
        <label>API Key（key 文本或文件路径）<input id="rt-${id}-key" type="password" autocomplete="off" value="${esc(state.routeKeyCache[id] || '')}" placeholder="${cfg.key_file_set ? '已配置 ' + esc(cfg.key_file_masked || '***') + '（留空不变）' : 'sk-... 或 ~/.../api_key'}" title="鼠标悬停显示明文，移开恢复隐藏"></label>
        <div class="route-actions-row"><button class="btn-line" data-ping="${id}">测试连接</button><span class="ping-res" id="rt-${id}-ping"></span></div>
      </div>`;
    const ruleStatus = (x) => {
      if (x.usable) return '<span class="rule-st ok">双层可用</span>';
      if (x.choice !== 'ours') return '<span class="rule-st">沿用原方式</span>';
      if (!x.enabled) return '<span class="rule-st warn">已停用</span>';
      if (x.gain == null) return '<span class="rule-st warn">未打分 → 去打分</span>';
      return '<span class="rule-st warn">分数已过期 → 重新打分</span>';
    };
    const rules = (r.rules || []).map((x) => `<tr><td>${esc(x.key)}</td><td>${esc(x.choice === 'ours' ? '双层分工' : '沿用原方式')}</td><td>${x.gain == null ? '—' : esc(x.gain)}</td><td>${ruleStatus(x)}</td></tr>`).join('');
    const logStatus = (x) => {
      if (x.plan_injected) return '<span class="rule-st ok">双层完成</span>';
      if (x.selected_route === '双层分工') {
        if (x.decision_status === 'failed') return '<span class="rule-st warn">决策失败→直通执行层</span>';
        if (x.decision_status === 'empty_plan') return '<span class="rule-st warn">空规格→直通执行层</span>';
        if (x.decision_status === 'skipped_non_new_turn') return '<span class="rule-st">本轮跳过决策</span>';
        return '<span class="rule-st">未核实</span>';
      }
      if (x.route === '直通执行层' || x.route === '直通决策层') return '<span class="rule-st">' + esc(x.route) + '</span>';
      if (x.route === '沿用原方式') return '<span class="rule-st">按规则直通</span>';
      return '<span class="rule-st">未记录</span>';
    };
    const logs = (r.log || []).map((x) => `<tr><td class="mono">${esc(String(x.ts || '').slice(11, 19))}</td><td>${esc(x.source || '')}</td><td>${esc(x.selected_route || x.route || '—')}</td><td>${esc(x.actual_route || '—')}</td><td>${logStatus(x)}</td><td>${esc(String(x.task || '').slice(0, 20))}</td></tr>`).join('');
    const ch = r.channel || {};
    const chModel = shortModel(ch.model) || '—';
    const rl = r.rules || [];
    const usableN = rl.filter((x) => x.usable).length;
    const cfgOk = !!(dec.model && dec.base_url && dec.key_file_set && exe.model && exe.base_url && exe.key_file_set);
    const curSig = routeCfgSig();
    const pingOk = !!(state.ping && state.ping.dec && state.ping.dec.ok && state.ping.dec.sig === curSig && state.ping.exe && state.ping.exe.ok && state.ping.exe.sig === curSig);
    const score = r.score || {};
    const scoring = !!score.running;
    const lastOk = (r.log || []).some((x) => x.plan_injected && x.actual_route === '双层分工' && x.status === 'ok');
    const pmode = r.proxy_mode || 'split';
    const s2cls = pmode !== 'split' ? 'mute' : (r.rules_error ? 'bad' : (usableN > 0 ? 'ok' : 'todo'));
    const s2text = pmode !== 'split'
      ? ('当前为强制直通（' + (pmode === 'execution' ? '直通执行层' : '直通决策层') + '），不走规则分流')
      : (r.rules_error ? ('规则读取失败：' + r.rules_error)
        : (usableN > 0 ? (usableN + '/' + rl.length + ' 类可用双层分工') : ('0/' + Math.max(rl.length, 5) + ' 类可用双层分工（未打分或分数已过期）')));
    const wizardHtml = `<div class="route-wizard">
      <div class="rw-step ${cfgOk ? (pingOk ? 'ok' : 'todo') : 'bad'}"><span class="rw-n">1</span><div class="rw-b"><b>配置两层模型</b><div class="rw-d">${cfgOk ? (esc(shortModel(dec.model || '')) + ' / ' + esc(shortModel(exe.model || '')) + (pingOk ? ' · 连接已测通过' : ' · 已配置，待测试连接')) : '尚未配置完整（模型 / API 地址 / Key）'}</div></div></div>
      <div class="rw-step ${s2cls}"><span class="rw-n">2</span><div class="rw-b"><b>验证处理规则</b><div class="rw-d">${esc(s2text)}${scoring ? (' · 打分中 ' + esc(score.done || 0) + '/' + esc(score.total || 20) + '：' + esc(score.line || '')) : ''}</div></div>${(pmode === 'split' && usableN === 0 && !r.rules_error) ? `<button class="btn-primary sm" id="rt-score" ${scoring ? 'disabled' : ''}>${scoring ? '打分中…' : '按当前模型打分'}</button>` : ''}</div>
      <div class="rw-step ${lastOk ? 'ok' : 'mute'}"><span class="rw-n">3</span><div class="rw-b"><b>验证实际请求</b><div class="rw-d">${lastOk ? '已观察到成功的双层分工请求（决策层规格已注入 → 执行层完成）' : '尚未验证：规则可用后，经代理的「代码」类新任务会自动记录'}</div></div></div>
      <div class="rw-note">处理规则分数绑定打分时的两层模型，换任一层模型需重新打分。打分约 20 次模型调用、2–5 分钟，由你的供应商计费。<button class="btn-ghost sm" id="rt-open-debug">打开完整调试台</button></div>
    </div>`;
    el.innerHTML = routeTabsHtml() + `<div class="ov-head"><div class="ov-title-row"><h2>双层路由 <span class="ov-count">${r.ok ? '决策 + 执行' : '未就绪'}</span></h2></div></div>
      <div class="route-warn"><b>⚠ 使用双层路由需要保持本软件运行</b>：请求经本软件内置代理 <code>http://127.0.0.1:8787</code> 自动分流到决策层 / 执行层；软件关闭后路由不可用（可切回「直通」直连）。新窗口默认不勾选「经双层路由」（可在新建窗口里勾选「默认开启」记住），需要路由时手动勾选。${r.proxy_ok === false ? `<br><b style="color:var(--err)">代理异常：${esc(r.proxy_error || '8787 不可用')}</b>` : ''}</div>
      ${wizardHtml}
      <div class="inject-bar">
        <button class="btn-primary" id="rt-inject">${r.injected ? '重新注入机制' : '注入角色分离 / 执行机制'}</button>
        ${r.injected ? '<button class="btn-ghost" id="rt-undo-inject">撤销注入</button>' : ''}
        <span class="route-msg">${esc(state.injectMsg || '')}</span>
        <span style="flex:1"></span>
        <label class="rt-debugchk ${r.injected ? '' : 'disabled'}" title="${r.injected ? '需要调试时勾选，再点右侧打开调试台（内置 switchkit 运行台）' : '先注入机制后才能开启调试'}"><input type="checkbox" id="rt-debug-flag" ${r.injected ? '' : 'disabled'} ${state.routeDebug ? 'checked' : ''}> 需要调试</label>
        <button class="btn-ghost" id="rt-debug-open" ${(r.injected && state.routeDebug) ? '' : 'disabled'} title="打开内置 switchkit 调试台">🔧 打开调试台 →</button>
      </div>
      <div class="route-note">只想用一个模型：切到「直通」选供应商即可。想用决策层 / 执行层分离：点上面按钮一键写入本机机制配置与提示词；新窗口需要路由时手动勾选「经双层路由」（可在新建窗口里勾选「默认开启」记住）。${r.router_default ? '（已注入）' : ''} 与独立版 switchkit 共用 ~/.config/switchkit 配置；请勿同时运行独立版占用 8787。</div>
      <datalist id="rt-models-route">${list.map(opt).join('')}</datalist>
      <div class="route-top">${layerCard('dec', '决策层（经双层路由时生效）', dec)}${layerCard('exe', '执行层（经双层路由时生效）', exe)}</div>
      <div class="route-bar">
        <label>模式 <select id="rt-mode">
          <option value="split" ${r.proxy_mode === 'split' ? 'selected' : ''}>双层分工</option>
          <option value="decision" ${r.proxy_mode === 'decision' ? 'selected' : ''}>直通决策层</option>
          <option value="execution" ${r.proxy_mode === 'execution' ? 'selected' : ''}>直通执行层</option>
        </select></label>
        <button class="btn-primary" id="rt-save">保存</button>
        <button class="btn-ghost" id="rt-sync">用当前通道填充</button>
        <span id="rt-msg" class="route-msg">${esc(state.routeMsg || '')}</span>
      </div>
      <div class="route-proxy">代理地址 <code id="rt-proxy">${esc(r.proxy_url || '')}</code><button class="btn-ghost" id="rt-copy">复制</button></div>
      <div class="route-security">跨会话投递：<b>${state.csMode === 'accept' ? '已允许（外部程序可向运行中窗口注入消息）' : '默认（发送时询问）'}</b>${state.csMode === 'accept' ? ' <button class="btn-ghost" id="cs-restore">恢复默认</button>' : ''} <button class="btn-ghost" id="cs-check">刷新状态</button></div>
      <div class="route-cols">
        <section><h3>处理规则</h3><div class="tbl-wrap"><table class="mech-tbl"><thead><tr><th>类型</th><th>路线</th><th>增益</th><th>状态</th></tr></thead><tbody>${rules || '<tr><td colspan="4" class="muted-line">无规则</td></tr>'}</tbody></table></div></section>
        <section><h3>最近路由</h3><div class="tbl-wrap"><table class="mech-tbl"><thead><tr><th>时间</th><th>来源</th><th>规则选择</th><th>实际执行</th><th>状态</th><th>任务</th></tr></thead><tbody>${logs || '<tr><td colspan="6" class="muted-line">暂无记录</td></tr>'}</tbody></table></div></section>
      </div>`;
    ['dec', 'exe'].forEach((id) => {
      const p = state.ping[id];
      const span = $('#rt-' + id + '-ping');
      if (!span) return;
      if (!p) { span.textContent = ''; return; }
      span.textContent = p.loading ? '测试中…' : (p.ok ? `通了 · ${p.sec != null ? p.sec + 's' : ''} ${String(p.content || '').slice(0, 20)}` : ('失败：' + (p.error || '').slice(0, 80)));
      span.className = 'ping-res ' + (p.loading ? '' : (p.ok ? 'ok' : 'err'));
    });
    state.routeMsg = '';
    if (!state.routeModelsLoaded) {
      state.routeModelsLoaded = true;
      fetchRouteModels('dec', false);
      fetchRouteModels('exe', false);
    }
    _wireRouteKeyInputs();
    _ensureRouteLayerKeys();
  }

  async function saveRoute() {
    const val = (id) => (document.getElementById(id) || {}).value || '';
    const payload = {
      decision: { model: val('rt-dec-model'), base_url: val('rt-dec-url'), key_file: val('rt-dec-key') },
      execution: { model: val('rt-exe-model'), base_url: val('rt-exe-url'), key_file: val('rt-exe-key') },
      proxy_mode: val('rt-mode'),
    };
    const res = await postJson('/api/route/config', payload);
    state.routeMsg = res.ok ? '已保存' : ('保存失败：' + (res.error || ''));
    if (res.ok) {
      if (payload.decision.key_file) state.routeKeyCache.dec = payload.decision.key_file;
      if (payload.execution.key_file) state.routeKeyCache.exe = payload.execution.key_file;
    }
    state.routeSig = '';
    await fetchRoute(true);
    state.routeMsg = res.ok ? '已保存' : state.routeMsg;
    renderRoute();
    if (res.ok) _ensureRouteLayerKeys(true);
  }

  function routeCfgSig() {
    const r = state.route || {};
    const g = (x) => [x && x.model, x && x.base_url, x && x.key_file_set ? 1 : 0].join('|');
    return g(r.decision) + '#' + g(r.execution);
  }
  async function pingLayer(layer) {
    const apiLayer = layer === 'dec' ? 'decision' : (layer === 'exe' ? 'execution' : layer);
    const sig = routeCfgSig();
    state.ping[layer] = { loading: true, sig };
    renderRoute();
    const res = await postJson('/api/route/ping', { layer: apiLayer });
    res.sig = sig;
    state.ping[layer] = res;
    if (state.tab === 'route') renderRoute();
  }
  async function startRouteScore() {
    if (!confirm('按当前决策层 + 执行层模型，对五类任务各跑一次对比打分。\n预计约 20 次模型调用，耗时约 2–5 分钟，费用由当前供应商收取。\n当前两层使用相同模型时，打分比较的是两种处理流程，结果不保证双层更优。\n\n开始打分？')) return;
    const res = await postJson('/api/route/score', {});
    if (!res.ok) { alert(res.error || '启动失败'); return; }
    state.injectMsg = '已开始按当前模型打分…';
    await fetchRoute(true);
    if (state.tab === 'route' && state.routeMode === 'dual') renderRoute();
    if (state.scoreTimer) clearInterval(state.scoreTimer);
    state.scoreTimer = setInterval(async () => {
      try {
        const s = await (await fetch('/api/route/score_status')).json();
        if (state.route) state.route.score = s;
        if (!s.running) {
          if (state.scoreTimer) clearInterval(state.scoreTimer);
          state.scoreTimer = null;
          state.injectMsg = '打分完成';
          state.routeSig = '';
          await fetchRoute(true);
          if (state.tab === 'route' && state.routeMode === 'dual') renderRoute();
        } else if (state.tab === 'route' && state.routeMode === 'dual') renderRoute();
      } catch (e) {}
    }, 2000);
  }

  /* ---------- tasks tab ---------- */
  function renderTasks() {
    const el = els.viewTasks;
    const data = state.tasks;
    if (!data) { el.innerHTML = '<div class="empty-line">加载中…</div>'; return; }
    const ts = data.task_state || {};
    const wdNames = ['日', '一', '二', '三', '四', '五', '六'];
    const custom = (data.custom || []).map((t) => {
      const kind = t.kind || 'cron';
      const hasS = t.startAt != null && t.startAt !== '' && !isNaN(Number(t.startAt));
      const hasE = t.endAt != null && t.endAt !== '' && !isNaN(Number(t.endAt));
      let kindChip = '', schedLine = '', ruleText = t.cron || '', expired = false;
      if (kind === 'once') {
        kindChip = t.lastFiredAt ? '<span class="state-chip running">一次性·已执行</span>' : '<span class="state-chip running">一次性任务</span>';
        schedLine = (hasS && hasE) ? `一次性窗口：${fmtDtShort(t.startAt)} → ${fmtDtShort(t.endAt)}（窗口内触发一次）` : '一次性（未设时间）';
        ruleText = '一次性';
        expired = !t.lastFiredAt && hasE && Date.now() > Number(t.endAt);
      } else if (kind === 'daily') {
        kindChip = '<span class="state-chip running">每日任务</span>';
        schedLine = `每天 ${esc(t.time || '')} 触发`;
      } else if (kind === 'weekly') {
        kindChip = '<span class="state-chip running">每周任务</span>';
        schedLine = `每周${wdNames[Number(t.weekday) || 0] || '?'} ${esc(t.time || '')} 触发`;
      } else {
        const range = (hasS && hasE) ? `${fmtDtShort(t.startAt)} → ${fmtDtShort(t.endAt)}` : '不限日期（持续有效）';
        schedLine = `定时范围：${range}`;
        expired = hasE && Date.now() > Number(t.endAt);
      }
      const mechChip = t.inject_mechanism ? '<span class="state-chip">机制已注入</span>' : '';
      const autoChips = t.autoNewWindow ? ('<span class="state-chip running">自动新开窗口</span>' + (t.autoClose ? '<span class="state-chip">跑完自动关</span>' : '<span class="state-chip">跑完保留</span>')) : '';
      return `<article class="task-card custom" data-ctask="${esc(t.id)}">
        <div class="task-head">
          <div><b class="mono">${esc(ruleText)}</b><span class="task-id">#${esc(t.id || '')}</span>${kindChip}${mechChip}${autoChips}${expired ? '<span class="state-chip">已过期</span>' : ''}</div>
          <span class="task-ops"><button class="btn-ghost sm" type="button" data-edit-custom="${esc(t.id)}" title="编辑任务内容">✎ 编辑</button><button class="btn-ghost sm danger-line" type="button" data-del-custom="${esc(t.id)}" title="删除任务（需二次确认）">删除</button><button class="btn-primary" data-run-custom="${esc(t.id)}">立即执行</button></span>
        </div>
        <div class="task-title">${esc(t.title || '')} <span class="task-id">${t.autoNewWindow ? ('每次自动新开窗口' + (t.autoClose ? '（跑完自动关闭）' : '（跑完保留）')) : ('→ ' + esc(t.windowLabel || t.windowSessionId) + (t.window_alive ? '' : '（窗口未运行）'))}</span></div>
        <div class="task-last">${schedLine}</div>
        <div class="task-last">上次触发：${t.lastFiredAt ? esc(fmtTime(t.lastFiredAt)) : '未执行'}${t.lastResult ? ` · 结果：${esc(t.lastResult)}${t.lastError ? '（' + esc(t.lastError) + '）' : ''}` : ''}</div>
        <details class="task-prompt"><summary>组合内容</summary><pre>${esc(t.composed || '')}</pre></details>
      </article>`;
    }).join('');
    const tasks = (data.tasks || []).map((t) => {
      const refsList = t.refs || [];
      const refsN = refsList.length;
      const refsMissing = refsList.filter((r) => !r.exists).length;
      const refs = refsList.map((r) => `<button class="ref-btn ${r.exists ? '' : 'missing'}" data-doc="${esc(r.path)}">${esc(String(r.raw).split('/').pop())}${r.exists ? '' : ' ✗'}</button>`).join('');
      const running = state.runningTask === t.id;
      return `<article class="task-card" data-task="${esc(t.id)}">
        <div class="task-head">
          <div><b class="mono">${esc(t.cron || '')}</b><span class="task-id">#${esc(t.id || '')}</span><span class="state-chip running task-kind-chip">${esc(t.kind_label || '定时任务')}</span></div>
          <span class="task-ops"><button class="btn-ghost sm" type="button" data-edit-task="${esc(t.id)}" title="编辑任务标题与内容">✎ 编辑</button><button class="btn-ghost sm danger-line" type="button" data-del-task="${esc(t.id)}" title="删除任务（需二次确认）">删除</button><button class="btn-primary" data-run-task="${esc(t.id)}" ${running ? 'disabled' : ''}>${running ? '启动中…' : '立即执行'}</button></span>
        </div>
        <div class="task-title">${esc(t.title || '（未命名任务）')}</div>
        <div class="task-last">上次触发：${t.lastFiredAt ? esc(fmtTime(t.lastFiredAt)) : '未记录'}</div>
        <details class="task-prompt"><summary>任务内容</summary><pre>${esc(t.prompt || '')}</pre></details>
        <details class="task-refs-wrap"><summary>机制引用 ${refsN} · 缺失 ${refsMissing}</summary><div class="task-refs">${refs || '<span class="muted">无引用文件</span>'}</div></details>
      </article>`;
    }).join('') || '<div class="ov-empty">没有定时任务</div>';
    const hookChips = (data.hooks || []).map((h) => `<span class="hook-chip ${h.exists ? '' : 'missing'}">${esc(h.name)}</span>`).join('');
    const nAll = (data.tasks || []).length + (data.custom || []).length;
    const archived = data.archived || [];
    const archivedHtml = archived.length ? `<details class="task-archive"><summary>已归档的一次性任务 <b>${archived.length}</b> 条 · 归档 24 小时后自动删除</summary>
        <div class="task-archive-list">${archived.map((a) => `<div class="task-arch-item">
          <span class="state-chip scheduled inline">已归档</span>
          <b>${esc(a.title || a.id || '未命名任务')}</b><span class="task-id">#${esc(a.id || '')}</span>
          <span class="muted">· ${a.source === 'native' ? '原生任务' : '本视图任务'} · 执行于 ${esc(a.firedAt ? fmtTime(a.firedAt) : '—')} · 归档于 ${esc(a.archivedAt ? fmtTime(a.archivedAt) : '—')} · ${esc(a.deleteAt ? fmtTime(a.deleteAt) : '—')} 自动删除</span>
        </div>`).join('')}</div></details>` : '';
    el.innerHTML = `<div class="ov-head"><div class="ov-title-row"><h2>定时任务 <span class="ov-count">${nAll}</span></h2>
        <div class="ov-chips">${hookChips}<button class="btn-ghost" id="task-new-daily" title="新建每天固定时间触发的任务">＋ 每日任务</button><button class="btn-ghost" id="task-new-weekly" title="新建每周固定星期与时间触发的任务">＋ 每周任务</button><button class="btn-primary" id="task-new" title="新建一次性定时任务：选开始～结束时间，窗口内触发一次">＋ 新增定时任务</button></div></div></div>
      ${custom ? `<div class="ov-grid task-grid">${custom}</div>` : ''}
      <div class="ov-grid task-grid">${tasks}</div>
      ${archivedHtml}
      <div class="task-state-row">每日上次运行 <b>${esc(ts.daily_last_run || '—')}</b> · 周评上次运行 <b>${esc(ts.weekly_last_run || '—')}</b></div>`;
  }

  function composeTaskText(title, desc, res, withMech) {
    const parts = ['【定时任务】' + (String(title || '').trim() || '未命名任务'), '【任务描述】\n' + String(desc || '').trim()];
    if (String(res || '').trim()) parts.push('【可用资源 / 环境】\n' + String(res).trim());
    if (withMech) {
      const mt = (state.tasks && state.tasks.mechanism_text) || '';
      if (mt) parts.push(mt);
    }
    return parts.join('\n\n');
  }
  function updateTaskPreview() {
    const v = (id) => (document.getElementById(id) || {}).value || '';
    const pre = document.getElementById('ct-preview');
    const chk = document.getElementById('ct-inject-mech');
    if (pre) pre.textContent = composeTaskText(v('ct-title'), v('ct-desc'), v('ct-res'), !!(chk && chk.checked));
  }
  function _pad2(n) { return String(n).padStart(2, '0'); }
  function dtLocalValue(d) {
    return d.getFullYear() + '-' + _pad2(d.getMonth() + 1) + '-' + _pad2(d.getDate()) + 'T' + _pad2(d.getHours()) + ':' + _pad2(d.getMinutes());
  }
  function fmtDtShort(ms) {
    const d = new Date(Number(ms));
    if (isNaN(d.getTime())) return '';
    return d.getFullYear() + '-' + _pad2(d.getMonth() + 1) + '-' + _pad2(d.getDate()) + ' ' + _pad2(d.getHours()) + ':' + _pad2(d.getMinutes());
  }
  function setScheduleDefaults(kind) {
    const now = new Date();
    if (kind === 'daily') {
      const t = document.getElementById('daily-time');
      if (t) t.value = '09:00';
    } else if (kind === 'weekly') {
      const dw = document.getElementById('weekly-dow'); if (dw) dw.value = '1';
      const wt = document.getElementById('weekly-time'); if (wt) wt.value = '09:00';
    } else {
      const s = new Date(now.getTime() + 5 * 60000);
      s.setSeconds(0, 0);
      if (s.getMinutes() % 5) s.setMinutes(s.getMinutes() + (5 - (s.getMinutes() % 5)));
      const e = new Date(s.getTime() + 24 * 3600 * 1000);
      const ss = document.getElementById('once-start'); if (ss) ss.value = dtLocalValue(s);
      const ee = document.getElementById('once-end'); if (ee) ee.value = dtLocalValue(e);
    }
  }
  function scheduleFromModal() {
    const kind = state.taskKind || 'once';
    if (kind === 'once') {
      const sv = (document.getElementById('once-start') || {}).value || '';
      const ev = (document.getElementById('once-end') || {}).value || '';
      const sd = sv ? new Date(sv) : null;
      const ed = ev ? new Date(ev) : null;
      if (!sd || !ed || isNaN(sd.getTime()) || isNaN(ed.getTime())) {
        return { kind, error: '请选择开始和结束的日期时间', summary: '' };
      }
      const startAt = sd.getTime(), endAt = ed.getTime();
      if (endAt <= startAt) return { kind, error: '结束时间必须晚于开始时间', startAt, endAt, summary: '' };
      return { kind, startAt, endAt, error: '', summary: `一次性触发：${fmtDtShort(startAt)} → ${fmtDtShort(endAt)}（窗口内触发一次）` };
    }
    if (kind === 'daily') {
      const tv = (document.getElementById('daily-time') || {}).value || '';
      const hm = /^(\d{1,2}):(\d{2})$/.exec(tv);
      if (!hm) return { kind, error: '请选择每天触发时间', summary: '' };
      const hh = Number(hm[1]), mi = Number(hm[2]);
      return { kind, time: `${_pad2(hh)}:${_pad2(mi)}`, cron: `${mi} ${hh} * * *`, error: '',
               summary: `每天 ${_pad2(hh)}:${_pad2(mi)} 触发（cron: ${mi} ${hh} * * *）` };
    }
    const dowSel = document.getElementById('weekly-dow');
    const dow = dowSel && dowSel.value !== '' ? Number(dowSel.value) : 1;
    const tv = (document.getElementById('weekly-time') || {}).value || '';
    const hm = /^(\d{1,2}):(\d{2})$/.exec(tv);
    if (!hm) return { kind: 'weekly', error: '请选择每周触发时间', summary: '' };
    const hh = Number(hm[1]), mi = Number(hm[2]);
    const wd = ['日', '一', '二', '三', '四', '五', '六'][dow] || '?';
    return { kind: 'weekly', weekday: dow, time: `${_pad2(hh)}:${_pad2(mi)}`, cron: `${mi} ${hh} * * ${dow}`, error: '',
             summary: `每周${wd} ${_pad2(hh)}:${_pad2(mi)} 触发（cron: ${mi} ${hh} * * ${dow}）` };
  }
  function updateScheduleSummary() {
    const r = scheduleFromModal();
    const code = document.getElementById('cron-result');
    const hint = document.getElementById('cron-hint');
    if (code) code.textContent = r.error ? '—' : (r.cron || '一次性');
    if (hint) {
      hint.textContent = r.error ? r.error : (r.summary || '');
      hint.style.color = r.error ? 'var(--err)' : '';
    }
  }
  function openTaskModal(preset) {
    const m = document.getElementById('task-modal');
    if (!m) return;
    const kind = preset === 'daily' ? 'daily' : preset === 'weekly' ? 'weekly' : 'once';
    state.taskKind = kind;
    state.mechHintOpenedThisModal = false;
    const ttl = document.getElementById('task-modal-title');
    if (ttl) ttl.textContent = kind === 'daily' ? '新增每日任务' : kind === 'weekly' ? '新增每周任务' : '新增定时任务（一次性）';
    ['sched-once', 'sched-daily', 'sched-weekly'].forEach((id) => { const e = document.getElementById(id); if (e) e.classList.add('hidden'); });
    const cur = document.getElementById('sched-' + kind);
    if (cur) cur.classList.remove('hidden');
    const sel = document.getElementById('ct-window');
    const wins = state.windows.filter((w) => w.kind !== 'background' && w.sessionId);
    if (sel) {
      sel.innerHTML = '<option value="">选择执行窗口（必选）</option>' + wins.map((w) => `<option value="${esc(w.sessionId)}" data-pid="${esc(w.pid || '')}">${esc(w.label)} · ${esc((w.responsibility || '').slice(0, 36))}</option>`).join('');
    }
    ['ct-title', 'ct-desc', 'ct-res'].forEach((id) => { const e = document.getElementById(id); if (e) e.value = ''; });
    const chk = document.getElementById('ct-inject-mech');
    if (chk) chk.checked = true;
    const an = document.getElementById('ct-auto-new'); if (an) an.checked = false;
    const ac = document.getElementById('ct-auto-close'); if (ac) ac.checked = true;
    if (sel) sel.disabled = false;
    setScheduleDefaults(kind);
    updateScheduleSummary();
    updateTaskPreview();
    m.classList.remove('hidden');
  }
  function closeTaskModal() { const m = document.getElementById('task-modal'); if (m) m.classList.add('hidden'); }
  function openMechHint() {
    const m = document.getElementById('mech-hint-modal');
    if (!m) return;
    const full = document.getElementById('mech-hint-full');
    if (full) full.textContent = (state.tasks && state.tasks.mechanism_text) || '';
    const never = document.getElementById('mech-hint-never');
    if (never) never.checked = false;
    m.classList.remove('hidden');
  }
  function closeMechHint() {
    const m = document.getElementById('mech-hint-modal');
    const never = document.getElementById('mech-hint-never');
    if (never && never.checked) { try { localStorage.setItem('helm_mech_inject_hint_dismissed', '1'); } catch (e) {} }
    if (m) m.classList.add('hidden');
  }
  function maybeShowMechHint() {
    try { if (localStorage.getItem('helm_mech_inject_hint_dismissed') === '1') return; } catch (e) {}
    if (state.mechHintOpenedThisModal) return;
    state.mechHintOpenedThisModal = true;
    openMechHint();
  }
  async function saveCustomTask() {
    const val = (id) => (document.getElementById(id) || {}).value || '';
    const winSel = document.getElementById('ct-window');
    const winOpt = winSel && winSel.options ? winSel.options[winSel.selectedIndex] : null;
    const sr = scheduleFromModal();
    const chk = document.getElementById('ct-inject-mech');
    const autoNew = !!(document.getElementById('ct-auto-new') || {}).checked;
    const autoClose = !!(document.getElementById('ct-auto-close') || {}).checked;
    const payload = { kind: sr.kind, title: val('ct-title').trim(),
      description: val('ct-desc').trim(), resources: val('ct-res').trim(),
      inject_mechanism: !!(chk && chk.checked),
      autoNewWindow: autoNew, autoClose: autoNew ? autoClose : false,
      windowSessionId: autoNew ? '' : val('ct-window'), windowPid: (autoNew || !winOpt || !winOpt.dataset) ? '' : (winOpt.dataset.pid || '') };
    if (sr.kind === 'once') { payload.startAt = sr.startAt; payload.endAt = sr.endAt; }
    else if (sr.kind === 'daily') { payload.time = sr.time; }
    else if (sr.kind === 'weekly') { payload.time = sr.time; payload.weekday = sr.weekday; }
    if (!payload.autoNewWindow && !payload.windowSessionId) { alert('必须选择一个执行窗口（或勾选「每次自动新开窗口执行」）'); return; }
    if (sr.error) { alert(sr.error); return; }
    if (!payload.description) { alert('请填写定时任务描述'); return; }
    const res = await postJson('/api/tasks/custom/create', payload);
    if (!res.ok) { alert(res.error || '保存失败'); return; }
    closeTaskModal();
    await fetchTasks();
    if (state.tab === 'tasks') renderTasks();
  }
  async function runCustomTask(id) {
    const t = state.tasks && (state.tasks.custom || []).find((x) => x.id === id);
    if (!confirm((t && t.autoNewWindow) ? `立即执行「${(t && t.title) || id}」？将自动新开一个窗口执行` : `立即执行「${(t && t.title) || id}」？将把组合内容发送到窗口 ${(t && t.windowLabel) || ''}`)) return;
    const res = await postJson('/api/tasks/custom/run', { id });
    if (!res.ok) alert('发送失败：' + (res.error || ''));
    else alert('已发送到窗口');
    await fetchTasks();
    if (state.tab === 'tasks') renderTasks();
  }
  function openTaskEdit(kind, id) {
    const data = state.tasks || {};
    const obj = kind === 'custom' ? (data.custom || []).find((x) => x.id === id) : (data.tasks || []).find((x) => x.id === id);
    if (!obj) { alert('任务不存在，请先刷新任务列表'); return; }
    const m = document.getElementById('task-edit-modal');
    if (!m) return;
    document.getElementById('te-id').value = id;
    document.getElementById('te-kind').value = kind;
    const show = (id2, on) => { const el = document.getElementById(id2); if (el) el.classList.toggle('hidden', !on); };
    if (kind === 'custom') {
      document.getElementById('te-title').textContent = '编辑本视图定时任务';
      document.getElementById('te-text-label').textContent = '任务描述（可编辑）';
      document.getElementById('te-text').value = obj.description || '';
      document.getElementById('te-ctitle').value = obj.title || '';
      document.getElementById('te-res').value = obj.resources || '';
      const ck = document.getElementById('te-inject'); if (ck) ck.checked = !!obj.inject_mechanism;
      const tan = document.getElementById('te-autonew'); if (tan) tan.checked = !!obj.autoNewWindow;
      const tac = document.getElementById('te-autoclose'); if (tac) tac.checked = obj.autoClose === undefined ? true : !!obj.autoClose;
      document.getElementById('te-note').textContent = '保存后立即生效：下次到点触发 / 点「立即执行」都会使用新内容；调度时间不变。';
      show('te-ctitle-wrap', true); show('te-res-wrap', true); show('te-inject-wrap', true);
      show('te-autonew-wrap', true); show('te-autoclose-wrap', true);
    } else {
      document.getElementById('te-title').textContent = '编辑原生定时任务';
      document.getElementById('te-text-label').textContent = '任务内容（prompt，可编辑）';
      document.getElementById('te-text').value = obj.prompt || '';
      document.getElementById('te-ctitle').value = obj.title || '';
      document.getElementById('te-note').textContent = '保存会写入任务名（Claude Helm 显示）与 ~/.claude/scheduled_tasks.json 的 prompt（写前自动快照备份）；调度时间（cron）不变。';
      show('te-ctitle-wrap', true); show('te-res-wrap', false); show('te-inject-wrap', false);
      show('te-autonew-wrap', false); show('te-autoclose-wrap', false);
    }
    m.classList.remove('hidden');
    setTimeout(() => { try { document.getElementById('te-text').focus(); } catch (e) {} }, 30);
  }
  function closeTaskEdit() { const m = document.getElementById('task-edit-modal'); if (m) m.classList.add('hidden'); }
  async function saveTaskEdit() {
    const kind = document.getElementById('te-kind').value;
    const id = document.getElementById('te-id').value;
    const text = (document.getElementById('te-text').value || '').trim();
    if (!text) { alert('任务内容不能为空'); return; }
    let payload;
    if (kind === 'custom') {
      const _an = !!(document.getElementById('te-autonew') || {}).checked;
      const _ac = !!(document.getElementById('te-autoclose') || {}).checked;
      payload = { id, title: (document.getElementById('te-ctitle').value || '').trim(), description: text,
                  resources: (document.getElementById('te-res').value || '').trim(),
                  inject_mechanism: !!document.getElementById('te-inject').checked,
                  autoNewWindow: _an, autoClose: _an ? _ac : false };
    } else {
      payload = { id, title: (document.getElementById('te-ctitle').value || '').trim(), prompt: document.getElementById('te-text').value };
    }
    const res = await postJson(kind === 'custom' ? '/api/tasks/custom/update' : '/api/tasks/update', payload);
    if (!res.ok) { alert(res.error || '保存失败'); return; }
    closeTaskEdit();
    await fetchTasks();
    if (state.tab === 'tasks') renderTasks();
  }
  async function deleteTask(kind, id) {
    const data = state.tasks || {};
    const obj = kind === 'custom' ? (data.custom || []).find((x) => x.id === id) : (data.tasks || []).find((x) => x.id === id);
    if (!obj) { alert('任务不存在，请先刷新任务列表'); return; }
    const name = kind === 'custom' ? (obj.title || id) : ((obj.cron || '') + ' #' + id);
    const extra = kind === 'custom' ? '删除后本视图将不再调度该任务。' : '删除后将写入 ~/.claude/scheduled_tasks.json（写前自动快照），Claude Code 不再触发该任务。';
    if (!confirm('是否确定删除定时任务「' + name + '」？\n' + extra)) return;
    const res = await postJson(kind === 'custom' ? '/api/tasks/custom/delete' : '/api/tasks/delete', { id });
    if (!res.ok) { alert(res.error || '删除失败'); return; }
    await fetchTasks();
    if (state.tab === 'tasks') renderTasks();
  }
  function openMcpModal() {
    const m = document.getElementById('mcp-modal');
    if (!m) return;
    m.classList.remove('hidden');
    renderMcpModal();
    fetchMcpCatalog(false);
  }
  function closeMcpModal() { const m = document.getElementById('mcp-modal'); if (m) m.classList.add('hidden'); }
  async function fetchMcpCatalog(force) {
    state.mcpCatalogLoading = true; state.mcpCatalogMsg = force ? '正在从 GitHub 刷新…' : '正在加载推荐列表…';
    renderMcpModal();
    try {
      const r = await fetch('/api/mcp/catalog' + (force ? '?refresh=1' : ''));
      const d = await r.json();
      state.mcpCatalog = d;
      state.mcpCatalogMsg = d.gh_error ? ('部分 GitHub 信息刷新失败：' + d.gh_error) : '';
    } catch (e) { state.mcpCatalogMsg = '加载失败：' + e.message; }
    state.mcpCatalogLoading = false;
    renderMcpModal();
  }
  function renderMcpModal() {
    const list = document.getElementById('mcp-rec-list');
    const st = document.getElementById('mcp-rec-status');
    const btn = document.getElementById('mcp-rec-refresh');
    if (st) st.textContent = state.mcpCatalogMsg || '';
    if (btn) { btn.disabled = state.mcpCatalogLoading; btn.textContent = state.mcpCatalogLoading ? '刷新中…' : '↻ 刷新'; }
    if (!list) return;
    const cat = state.mcpCatalog;
    if (!cat || !cat.items) { list.innerHTML = `<div class="ov-empty">${state.mcpCatalogLoading ? '加载中…' : '暂无推荐列表'}</div>`; return; }
    const fmtStars = (n) => (typeof n === 'number' ? (n >= 1000 ? (n / 1000).toFixed(1) + 'k' : String(n)) : '—');
    const fmtDate = (s) => { if (!s) return ''; const d = new Date(s); return isNaN(d) ? '' : d.toISOString().slice(0, 10); };
    list.innerHTML = cat.items.map((it) => {
      const cmd = [it.command].concat(it.args || []).join(' ');
      const added = !!it.installed;
      const adding = state.mcpAdding === it.id;
      const btnHtml = added
        ? `<button class="btn-ghost sm" disabled>✓ 已添加${it.installed_as && it.installed_as !== it.name ? '（' + esc(it.installed_as) + '）' : ''}</button>`
        : (it.name_conflict
          ? `<button class="btn-ghost sm" disabled>同名冲突（${esc(it.name)}）</button>`
          : `<button class="btn-primary sm" data-mcp-add="${esc(it.id)}" ${adding || state.mcpAdding ? 'disabled' : ''}>${adding ? '添加中…' : '一键添加'}</button>`);
      return `<article class="mcp-rec-card ${added ? 'added' : ''}">
        <div class="mcp-rec-main">
          <div class="mcp-rec-head"><b>${esc(it.title)}</b><span class="mcp-rec-id">${esc(it.name)}</span>${added ? '<span class="state-chip running">已添加</span>' : ''}</div>
          <div class="mcp-rec-desc">${esc(it.desc)}</div>
          <div class="mcp-rec-meta">
            <span title="${esc(it.repo_url)}">★ ${esc(fmtStars(it.stars))}</span>
            <span>${esc(it.repo)}</span>${it.pushed_at ? `<span>最近更新 ${esc(fmtDate(it.pushed_at))}</span>` : ''}
            <span class="mcp-rec-cmd">${esc(cmd)}</span>
          </div>
        </div>
        ${btnHtml}
      </article>`;
    }).join('') || '<div class="ov-empty">暂无推荐</div>';
  }
  async function addRecommendedMcp(id) {
    if (!id || state.mcpAdding) return;
    state.mcpAdding = id; state.mcpCatalogMsg = '';
    renderMcpModal();
    let res;
    try { res = await postJson('/api/mcp/add_catalog', { id }); } catch (e) { res = { ok: false, error: e.message }; }
    state.mcpAdding = '';
    if (!res.ok) { alert(res.error || '添加失败'); state.mcpCatalogMsg = res.error || '添加失败'; renderMcpModal(); return; }
    if (state.mcpCatalog && state.mcpCatalog.items) {
      const it = state.mcpCatalog.items.find((x) => x.id === id);
      if (it) { it.installed = true; it.installed_as = res.name || it.name; }
    }
    state.mcpCatalogMsg = res.already ? `已存在 MCP：${res.name}` : `已添加 MCP：${res.name}（写前快照已保存）`;
    renderMcpModal();
    await fetchMcp();
    if (state.tab === 'mcp') renderMcp();
  }

  /* ---------- mcp tab ---------- */
  function renderMcp() {
    const el = els.viewMcp;
    const data = state.mcp;
    if (!data) { el.innerHTML = '<div class="empty-line">加载中…</div>'; return; }
    const servers = data.servers || [];
    const cards = servers.map((s) => {
      const st = s.disabled ? '已停用' : (s.running ? '运行中' : '未运行');
      const cls = s.disabled ? 'unknown' : (s.running ? 'running' : 'waiting');
      const busy = state.mcpToggling === s.name;
      const tog = busy
        ? '<button class="btn-ghost sm" disabled>处理中…</button>'
        : `<button class="btn-ghost sm" data-mcp-toggle="${esc(s.name)}" data-mcp-enable="${s.disabled ? '1' : '0'}" title="只对新开窗口生效">${s.disabled ? '开启' : '关闭'}</button>`;
      return `<article class="mcp-card ${s.running && !s.disabled ? 'on' : ''}" title="${esc(s.command || '')} ${esc((s.args || []).join(' '))}">
        <div class="mcp-head"><b>${esc(s.name)}</b><span style="display:flex;align-items:center;gap:6px"><span class="state-chip ${cls}">${st}</span>${tog}</span></div>
        <div class="mcp-desc">${esc(s.desc || '暂无描述，点「刷新描述」从 GitHub 查找')}</div>
        <div class="mcp-meta"><span>${esc(s.scope || '')}</span><span>${esc(s.type || '')}</span>${s.desc_source ? `<span>来源：${esc(s.desc_source)}</span>` : ''}</div>
      </article>`;
    }).join('') || '<div class="ov-empty">没有配置 MCP 工具</div>';
    el.innerHTML = `<div class="ov-head"><div class="ov-title-row"><h2>MCP <span class="ov-count">${servers.length}</span></h2>
        <div class="mcp-tools"><span class="sum-chip running">运行中 <b>${data.running || 0}</b></span>
          ${state.mcpMsg ? `<span class="route-msg">${esc(state.mcpMsg)}</span>` : ''}
          <button class="btn-ghost" id="mcp-refresh">${state.mcpRefreshing ? '查找中…' : '↻ 刷新描述'}</button>
          <button class="btn-primary" id="mcp-new">＋ 新增 MCP</button>
        </div></div></div>
      <div class="mcp-hint">关闭后从 Claude 配置中摘除该 MCP（配置会暂存，随时可再开启）；开关只对<strong>新开窗口</strong>生效，已打开的窗口保持原样。</div>
      <div class="ov-grid">${cards}</div>`;
  }

  async function toggleMcp(name, enable) {
    if (state.mcpToggling) return;
    state.mcpToggling = name; state.mcpMsg = '';
    if (state.tab === 'mcp') renderMcp();
    let res;
    try { res = await postJson('/api/mcp/toggle', { name, enabled: !!enable }); }
    catch (e) { res = { ok: false, error: e.message }; }
    state.mcpToggling = '';
    if (!res.ok) state.mcpMsg = '操作失败：' + (res.error || '');
    else state.mcpMsg = (enable ? `已开启 ${name}` : `已关闭 ${name}`) + '（对新开窗口生效，已开窗口不变）';
    try { const r = await fetch('/api/mcp'); state.mcp = await r.json(); } catch (e) {}
    if (state.tab === 'mcp') renderMcp();
  }

  /* ---------- memory tab ---------- */
  function renderMemory() {
    const el = els.viewMemory;
    const data = state.memory;
    if (!data) { el.innerHTML = '<div class="empty-line">加载中…</div>'; return; }
    const tabs = `<div class="rt-tabs mem-tabs">
      <button class="rt-tab ${state.memMode === 'memory' ? 'active' : ''}" data-memmode="memory">记忆 ${data.count || 0}</button>
      <button class="rt-tab ${state.memMode === 'skills' ? 'active' : ''}" data-memmode="skills">Skills ${data.skill_count || 0}</button>
    </div>`;
    if (state.memMode === 'skills') {
      const skills = data.skills || [];
      const cur = state.skillName || '';
      const list = skills.map((it) => `<div class="mem-item ${cur === it.dir ? 'active' : ''}" data-skill="${esc(it.dir)}">
          <div class="mem-name">${esc(it.name)}<span class="mem-meta">${fmtAgo(it.mtime)}</span></div>
          <div class="mem-desc">${esc(it.description || it.preview || '')}</div></div>`).join('') || '<div class="side-empty">没有 Skills</div>';
      el.innerHTML = `<div class="ov-head"><div class="ov-title-row"><h2>记忆与 Skills</h2><div class="ov-chips"><span class="opt-flag">优化</span><button type="button" class="btn-primary sm" id="mem-opt-btn" title="自动检查记忆与 Skills 的冗余 / 可融合项，先出建议、确认后才修改">✨ 精简优化</button></div></div></div>${tabs}
        <div class="mem-grid">
          <div class="mem-list">${list}</div>
          <div class="mem-viewer"><pre id="mem-body">${esc(state.skillBody || '选择左侧 Skill 查看')}</pre></div>
        </div>`;
      return;
    }
    const items = data.items || [];
    if (!state.memFile) state.memFile = 'MEMORY.md';
    const cur = state.memFile;
    const body = state.memBody || data.index || '';
    const list = `<div class="mem-item index ${cur === 'MEMORY.md' ? 'active' : ''}" data-mem="MEMORY.md"><div class="mem-name"><b>MEMORY.md</b><span class="mem-type">索引</span></div></div>` +
      items.map((it) => `<div class="mem-item ${cur === it.file ? 'active' : ''}" data-mem="${esc(it.file)}">
        <div class="mem-name">${esc(it.name)}${it.type ? `<span class="mem-type">${esc(it.type)}</span>` : ''}<span class="mem-meta">${fmtAgo(it.mtime)}</span></div>
        <div class="mem-desc">${esc(it.description || it.preview || '').slice(0, 90)}</div>
      </div>`).join('');
    el.innerHTML = `<div class="ov-head"><div class="ov-title-row"><h2>记忆与 Skills</h2><div class="ov-chips"><span class="opt-flag">优化</span><button type="button" class="btn-primary sm" id="mem-opt-btn" title="自动检查记忆与 Skills 的冗余 / 可融合项，先出建议、确认后才修改">✨ 精简优化</button></div></div></div>${tabs}
      <div class="mem-grid">
        <div class="mem-list">${list}</div>
        <div class="mem-viewer"><pre id="mem-body">${esc(body || '选择左侧条目')}</pre></div>
      </div>`;
  }

  async function openSkill(dir) {
    state.skillName = dir;
    try {
      const r = await fetch('/api/skill/' + enc(dir));
      const d = await r.json();
      state.skillBody = d.content || (d.error ? '读取失败：' + d.error : '');
    } catch (e) { state.skillBody = '读取失败：' + e.message; }
    renderMemory();
  }

  async function openMemoryFile(file) {
    state.memFile = file;
    if (file === 'MEMORY.md') { state.memBody = (state.memory && state.memory.index) || ''; }
    else {
      const r = await fetch('/api/memory/' + enc(file));
      const d = await r.json();
      state.memBody = d.content || (d.error ? '读取失败：' + d.error : '');
    }
    renderMemory();
  }

  /* 首次使用初始化 */
  async function checkOnboarding() {
    try {
      const r = await fetch('/api/onboarding/status');
      if (!r.ok) return;
      const d = await r.json();
      state.onboard = d;
      if (d.needs_onboarding) openOnboarding('setup');
    } catch (e) {}
  }
  function _obShowPhase(id) {
    ['ob-setup', 'ob-progress', 'ob-provider', 'ob-done'].forEach((x) => {
      const el = document.getElementById(x);
      if (el) el.classList.toggle('hidden', x !== id);
    });
  }
  function openOnboarding(phase) {
    const root = document.getElementById('onboarding');
    if (!root) return;
    root.classList.remove('hidden');
    if (phase === 'provider') { _obShowPhase('ob-provider'); return; }
    if (phase === 'progress') { _obShowPhase('ob-progress'); return; }
    _obShowPhase('ob-setup');
    const d = state.onboard || {};
    const box = document.getElementById('ob-prereq-box');
    if (box) {
      const list = (d.prereqs || []).map((p) => {
        if (p.installed) return `<label class="ob-pre installed"><span>✓ ${esc(p.name)}</span><span class="ob-pre-ver">${esc(p.version || '已安装')}</span></label>`;
        return `<label class="ob-pre"><input type="checkbox" data-ob-pre="${esc(p.id)}" checked><span>${esc(p.name)}</span><span class="ob-pre-ver">未安装${d.brew ? ' · 可用 Homebrew 安装' : ' · 需手动安装'}</span></label>`;
      }).join('');
      box.innerHTML = '<div class="ob-pre-title">前置组件（可选，勾选后一并安装）</div>' + (list || '<div class="muted">无需前置组件</div>');
    }
  }
  function closeOnboarding() {
    const root = document.getElementById('onboarding');
    if (root) root.classList.add('hidden');
    if (state.onboardTimer) { clearTimeout(state.onboardTimer); state.onboardTimer = null; }
  }
  function obRenderProgress(j) {
    const bar = document.getElementById('ob-bar-fill');
    const pct = document.getElementById('ob-pct');
    const st = document.getElementById('ob-step-text');
    const logs = document.getElementById('ob-logs');
    if (bar) bar.style.width = Math.max(0, Math.min(100, Number(j.progress || 0))) + '%';
    if (pct) pct.textContent = Number(j.progress || 0) + '%';
    if (st) st.textContent = j.step || j.error || '处理中…';
    if (logs) logs.innerHTML = (j.logs || []).slice(-10).map((x) => `<div class="ob-log">${esc(x)}</div>`).join('') || '<div class="ob-log">准备中…</div>';
  }
  async function startOnboarding() {
    const pre = Array.from(document.querySelectorAll('[data-ob-pre]:checked')).map((x) => x.dataset.obPre);
    state.onboardLastPrereqs = pre;
    _obShowPhase('ob-progress');
    const errEl = document.getElementById('ob-prog-err');
    if (errEl) errEl.classList.add('hidden');
    ['ob-retry', 'ob-skip2'].forEach((id) => { const e = document.getElementById(id); if (e) e.classList.add('hidden'); });
    obRenderProgress({ progress: 2, step: '正在启动初始化…', logs: ['正在启动初始化…'] });
    let res;
    try { res = await postJson('/api/onboarding/start', { prereqs: pre }); }
    catch (e) { res = { ok: false, error: (e && e.message) || '启动失败' }; }
    if (!res || !res.ok) {
      if (errEl) { errEl.textContent = (res && res.error) || '启动失败'; errEl.classList.remove('hidden'); }
      return;
    }
    pollOnboarding();
  }
  function pollOnboarding() {
    if (state.onboardTimer) { clearTimeout(state.onboardTimer); state.onboardTimer = null; }
    const tick = async () => {
      let d;
      try {
        const r = await fetch('/api/onboarding/status');
        d = await r.json();
      } catch (e) {
        state.onboardTimer = setTimeout(tick, 1000);
        return;
      }
      state.onboard = d;
      const j = d.job || {};
      obRenderProgress(j);
      if (j.status === 'running') { state.onboardTimer = setTimeout(tick, 800); return; }
      state.onboardTimer = null;
      if (j.status === 'done') { openOnboarding('provider'); return; }
      if (j.status === 'error') {
        const errEl = document.getElementById('ob-prog-err');
        if (errEl) { errEl.textContent = '初始化未完成：' + (j.error || '未知错误'); errEl.classList.remove('hidden'); }
        const rt = document.getElementById('ob-retry'); if (rt) rt.classList.remove('hidden');
        const sk = document.getElementById('ob-skip2'); if (sk) sk.classList.remove('hidden');
      }
    };
    state.onboardTimer = setTimeout(tick, 400);
  }
  async function saveOnboardingProvider() {
    const v = (id) => (document.getElementById(id) || {}).value || '';
    const errEl = document.getElementById('ob-prov-err');
    const showErr = (m) => { if (errEl) { errEl.textContent = m; errEl.classList.remove('hidden'); } };
    if (errEl) errEl.classList.add('hidden');
    const name = v('ob-pname').trim() || '自定义供应商';
    const base_url = v('ob-pbase').trim();
    const api_key = v('ob-pkey').trim();
    const model = v('ob-pmodel').trim();
    if (!base_url) { showErr('请填写请求地址（Base URL）'); return; }
    if (!api_key) { showErr('请填写 API Key'); return; }
    let r1;
    try { r1 = await postJson('/api/providers/save', { name, base_url, api_key, model }); }
    catch (e) { r1 = { ok: false, error: e.message }; }
    if (!r1 || !r1.ok) { showErr((r1 && r1.error) || '保存供应商失败'); return; }
    let r2;
    try { r2 = await postJson('/api/providers/use', { id: r1.id }); }
    catch (e) { r2 = { ok: false, error: e.message }; }
    if (!r2 || !r2.ok) { showErr((r2 && r2.error) || '应用供应商失败'); return; }
    _obShowPhase('ob-done');
    setTimeout(async () => {
      closeOnboarding();
      state.diag = null; state.diagSig = '';
      await refreshAll();
      fetchRoute();
    }, 600);
  }

  /* 记忆与 Skills 精简优化 */
  function openMemOptModal() {
    const m = document.getElementById('mem-opt-modal');
    if (m) m.classList.remove('hidden');
    renderMemOptModal();
  }
  function closeMemOptModal() {
    const m = document.getElementById('mem-opt-modal');
    if (m) m.classList.add('hidden');
  }
  async function startMemoryOptimize() {
    if (state.memOpt && state.memOpt.status === 'running') { openMemOptModal(); pollMemoryOptimize(); return; }
    openMemOptModal();
    state.memOpt = { status: 'running', logs: ['正在启动优化…'], elapsed: 0, started: Date.now() / 1000 };
    renderMemOptModal();
    let res;
    try { res = await postJson('/api/memory/optimize/start', {}); }
    catch (e) { res = { ok: false, error: e && e.message }; }
    if (!res || !res.ok) {
      state.memOpt = { status: 'error', error: (res && res.error) || '启动失败', logs: [] };
      renderMemOptModal();
      return;
    }
    pollMemoryOptimize();
  }
  function pollMemoryOptimize() {
    if (state.memOptTimer) { clearTimeout(state.memOptTimer); state.memOptTimer = null; }
    const tick = async () => {
      let d;
      try {
        const r = await fetch('/api/memory/optimize/status', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
        d = await r.json();
      } catch (e) {
        state.memOpt = { status: 'error', error: '读取进度失败：' + (e && e.message), logs: [] };
        renderMemOptModal();
        return;
      }
      state.memOpt = d;
      renderMemOptModal();
      if (d && d.status === 'running') {
        state.memOptTimer = setTimeout(tick, 1200);
      } else {
        state.memOptTimer = null;
      }
    };
    state.memOptTimer = setTimeout(tick, 300);
  }
  async function cancelMemoryOptimize() {
    if (state.memOptTimer) { clearTimeout(state.memOptTimer); state.memOptTimer = null; }
    try { await postJson('/api/memory/optimize/cancel', {}); } catch (e) {}
    try {
      const r = await fetch('/api/memory/optimize/status', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
      state.memOpt = await r.json();
    } catch (e) { state.memOpt = { status: 'cancelled', logs: [] }; }
    renderMemOptModal();
  }
  async function applyMemoryOptimize() {
    const id = state.memOpt && state.memOpt.id;
    if (!confirm('是否确定应用优化？\n将按以上建议修改 / 合并 / 删除记忆与 Skills 文件；修改前会自动快照备份，可回滚。')) return;
    let res;
    try { res = await postJson('/api/memory/optimize/apply', { job_id: id }); }
    catch (e) { res = { ok: false, error: e && e.message }; }
    if (!res || !res.ok) { alert((res && res.error) || '应用失败'); return; }
    if (state.memOpt) state.memOpt.applied = res;
    renderMemOptModal();
    state.memory = null;
    await fetchMemory();
    if (state.tab === 'memory') renderMemory();
  }
  function renderMemOptModal() {
    const body = document.getElementById('mem-opt-body');
    if (!body) return;
    const j = state.memOpt || {};
    if (!j.status) { body.innerHTML = '<div class="empty-line">准备中…</div>'; return; }
    if (j.status === 'running') {
      const logs = (j.logs || []).slice(-8).map((x) => `<div class="mem-opt-log">${esc(x)}</div>`).join('') || '<div class="mem-opt-log">等待分析…</div>';
      const secs = j.elapsed != null ? Number(j.elapsed).toFixed(0) : Math.max(0, Math.round(Date.now() / 1000 - (j.started || Date.now() / 1000)));
      body.innerHTML = `<div class="mem-opt-running"><span class="ev-spin"></span><b>正在分析记忆与 Skills 的冗余与可融合项…</b><span class="mem-opt-elapsed">已用 ${secs}s · 步骤 ${Number(j.done || 0)}</span></div>
        <div class="mem-opt-logs">${logs}</div>
        <div class="pf-actions"><button type="button" class="btn-ghost" id="mem-opt-cancel">取消</button></div>`;
      return;
    }
    if (j.status === 'error' || j.status === 'cancelled') {
      body.innerHTML = `<div class="mem-opt-err">${j.status === 'cancelled' ? '已取消优化。' : '优化未完成：' + esc(j.error || '未知错误')}</div>
        ${j.raw ? `<pre class="mem-opt-raw">${esc(j.raw)}</pre>` : ''}
        <div class="pf-actions"><button type="button" class="btn-ghost" id="mem-opt-close2">关闭</button></div>`;
      return;
    }
    const plan = j.result || {};
    const sugg = plan.suggestions || [];
    const ops = plan.operations || [];
    const applied = j.applied;
    const sHtml = sugg.map((sg) => `<li class="mem-opt-sugg"><span class="mem-opt-type">${esc(sg.type || 'suggest')}</span>${esc((sg.targets || []).join('、'))}<div class="mem-opt-reason">${esc(sg.reason || '')}</div>${sg.proposal ? `<div class="mem-opt-prop">${esc(sg.proposal)}</div>` : ''}</li>`).join('')
      || '<li class="mem-opt-sugg muted">未发现明显冗余或可融合项</li>';
    const opsHtml = ops.map((o) => `<div class="mem-opt-op"><b>${esc(o.op)}</b> <span>${esc(o.path)}</span></div>`).join('') || '<div class="muted">无（仅建议，不修改任何文件）</div>';
    const doneBlock = applied ? `<div class="mem-opt-applied">已应用 ${Number(applied.applied || 0)} 处修改${applied.backup ? ' · 快照：' + esc(applied.backup) : ''}${applied.failed && applied.failed.length ? ' · 失败：' + esc(applied.failed.join('；')) : ''}</div>` : '';
    const actions = (j.status === 'applied' || applied)
      ? '<div class="pf-actions"><button type="button" class="btn-ghost" id="mem-opt-done">完成</button></div>'
      : `<div class="pf-actions">${ops.length ? '<button type="button" class="btn-primary" id="mem-opt-apply">确认应用优化</button>' : ''}<button type="button" class="btn-ghost" id="mem-opt-close2">关闭</button></div>`;
    body.innerHTML = `<div class="mem-opt-sum">${esc(plan.summary || '分析完成')}</div>
      <div class="pf-sub">优化建议（${sugg.length}）</div><ul class="mem-opt-list">${sHtml}</ul>
      <div class="pf-sub">将修改的内容（${ops.length}）</div><div class="mem-opt-ops">${opsHtml}</div>
      ${doneBlock}${actions}`;
  }

  /* ---------- mech tab ---------- */
  function renderMech() {
    const el = els.viewMech;
    const m = state.mech;
    if (!m) { el.innerHTML = '<div class="empty-line">加载中…</div>'; return; }
    const prevTop = el.scrollTop;
    const hooks = m.hooks || [];
    const flags = m.flags || [];
    const docs = m.docs || [];
    const hookStatus = (h) => !h.script_exists ? 'missing' : ((h.beat && h.beat.status) || 'no_beat');
    const statusCount = {};
    hooks.forEach((h) => { const st = hookStatus(h); statusCount[st] = (statusCount[st] || 0) + 1; });
    const activeFlagCount = flags.filter((f) => f.active).length;
    const order = { active: 0, no_end_mark: 1, idle: 2, unknown: 3, error: 4, no_beat: 5, missing: 6 };
    const sortedHooks = [...hooks].sort((a, b) => (order[hookStatus(a)] ?? 9) - (order[hookStatus(b)] ?? 9));
    const activeNames = sortedHooks.filter((h) => hookStatus(h) === 'active').map((h) => h.name_cn || h.script).filter(Boolean);
    const flagCards = flags.length ? flags.map((f) => `<div class="flag-card ${f.active ? 'on' : ''}">
        <div class="flag-head"><span class="flag-cn">${esc(f.name_cn || f.file)}</span><span class="state-chip ${f.active ? 'running' : 'unknown'}">${f.active ? '● 激活' : '○ 未激活'}</span></div>
        <div class="flag-file mono">${esc(f.file)}</div>
        <div class="flag-val">${esc(f.value || '')}</div>
        <div class="flag-meta"><span>${esc(f.note || '')}</span>${f.age_s != null ? `<span>${esc(fmtAgeSec(f.age_s))} 前</span>` : ''}</div>
        ${f.explain ? `<div class="flag-explain">${esc(f.explain)}</div>` : ''}
      </div>`).join('') : '<div class="muted-line">无</div>';
    const hookRows = sortedHooks.map((h) => {
      const b = h.beat || {};
      const st = hookStatus(h);
      const meta = HOOK_STATUS[st] || { label: st, cls: '' };
      return `<tr>
        <td>
          <div class="hk-cn">${esc(h.name_cn || '模块')}</div>
          <div class="hk-script">${esc((h.script || '').replace(/^.*\//, '') || '—')}</div>
          <div class="hk-desc">${esc(h.desc || '')}</div>
        </td>
        <td>${esc(h.event_cn || h.event || '')}${h.matcher ? `<div class="hk-matcher">${esc(h.matcher)}</div>` : ''}</td>
        <td><span class="hk-status ${esc(meta.cls)}">● ${esc(meta.label)}</span></td>
        <td class="mono">${esc(b.ts ? String(b.ts).slice(11, 19) : '—')}</td>
        <td class="mono">${b.age_min != null ? esc(fmtAgeMin(b.age_min)) : '—'}</td>
        <td class="mono">${b.exit != null ? esc(b.exit) : '—'}${b.end ? '/' + esc(b.end) : ''}</td>
      </tr>`;
    }).join('');
    const docRows = docs.map((d) => `<tr><td>${esc(d.name)}</td><td>${d.exists ? '✓' : '✗'}</td><td class="mono">${d.exists ? esc(fmtSize(d.size || 0)) : '—'}</td><td class="mono">${d.exists ? esc(fmtTime(d.mtime)) : '—'}</td></tr>`).join('');
    const vl = m.valid_log;
    const vlHtml = vl ? `<pre class="json-pre">${esc(vl.last || '')}</pre>` : '<div class="muted-line">无</div>';
    const extraChips = [];
    if (statusCount.no_end_mark) extraChips.push(`<span class="sum-chip muted">旧脚本未标记结束 <b>${statusCount.no_end_mark}</b></span>`);
    if (statusCount.idle) extraChips.push(`<span class="sum-chip muted">空闲未触发 <b>${statusCount.idle}</b></span>`);
    if (statusCount.error) extraChips.push(`<span class="sum-chip"><span class="state-dot" style="background:var(--err)"></span>异常 <b>${statusCount.error}</b></span>`);
    if (statusCount.no_beat) extraChips.push(`<span class="sum-chip muted">无心跳 <b>${statusCount.no_beat}</b></span>`);
    el.innerHTML = `<div class="ov-head"><div class="ov-title-row"><h2>机制</h2>
        <div class="ov-chips">
          <span class="sum-chip running">活跃模块 <b>${statusCount.active || 0}/${hooks.length}</b></span>${extraChips.join('')}
          <span class="sum-chip ${activeFlagCount ? 'running' : 'muted'}">激活标志 <b>${activeFlagCount}/${flags.length}</b></span>
        </div></div></div>
      ${activeNames.length ? `<div class="active-mods"><span class="am-label">当前活跃模块</span>${activeNames.map((n) => `<span class="am-chip">${esc(n)}</span>`).join('')}</div>` : ''}
      <section class="mech-sec"><h3>激活标志 <span class="sec-note">= 对应机制最近被触发过的打点记录（不代表正在执行，也不代表成功）</span></h3><div class="flag-grid">${flagCards}</div></section>
      ${hooks.length ? '' : '<section class="mech-sec"><div class="muted-line">尚未检测到 hooks：机制/hooks 是可选配置，新电脑未配置属于正常；你仍可正常使用 Claude Helm 的窗口、会话与路由。</div></section>'}
      <section class="mech-sec"><h3>机制模块 <span class="sec-note">活跃 = 15 分钟内成功跑过；空闲 = 超过 15 分钟没触发（低频不等于失效）</span></h3><div class="tbl-wrap"><table class="mech-tbl">
        <thead><tr><th>模块（中文说明）</th><th>触发时机</th><th>状态</th><th>最近心跳</th><th>距今</th><th>退出码/结束</th></tr></thead>
        <tbody>${hookRows || '<tr><td colspan="6" class="muted-line">无</td></tr>'}</tbody></table></div></section>
      <section class="mech-sec"><h3>机制文档</h3><div class="tbl-wrap"><table class="mech-tbl">
        <thead><tr><th>名称</th><th>存在</th><th>大小</th><th>修改</th></tr></thead><tbody>${docRows}</tbody></table></div></section>
      <section class="mech-sec"><h3>任务书校验日志</h3>${vlHtml}</section>`;
    el.scrollTop = prevTop;
  }

  /* ---------- chat ---------- */
  function currentWindow() {
    if (state.selectedWinKey) {
      const x = state.windows.find((w) => winKey(w) === state.selectedWinKey);
      if (x) return x;
    }
    if (state.selected) {
      const matches = state.windows.filter((w) => w.kind !== 'background' && w.sessionId === state.selected.id &&
        (!w.project_key || !state.selected.project || w.project_key === state.selected.project));
      if (matches.length === 1) return matches[0];
      return null;   // 0 个或同会话多进程：不猜测目标
    }
    return null;
  }
  function currentTarget() {
    if (state.viewingSub) return null;
    const w = currentWindow();
    if (!w || w.kind === 'background' || !w.sessionId) return null;
    return { sessionId: w.sessionId, pid: (w.pid != null ? w.pid : null), window: w };
  }
  function currentTargetSid() {
    const t = currentTarget();
    return t ? t.sessionId : null;
  }

  function setBaseTitle(t) { state.baseTitle = t || 'Claude Helm'; updateDocTitle(); }
  function updateDocTitle() {
    const n = state.windows.filter((w) => w.state === 'needs_user').length;
    document.title = (n ? `【需你操作 ${n}】` : '') + state.baseTitle;
  }

  function renderSubBanner() {
    const sub = state.viewingSub;
    const bar = els.winbar;
    if (!sub) { renderChatWinbar(); return; }
    bar.classList.remove('hidden');
    bar.innerHTML = `<div class="sub-banner">
      <span class="sub-banner-badge">◇ 子代理转录</span>
      <span class="sub-banner-type">${esc(sub.agentType || 'agent')}</span>
      <span class="sub-banner-desc">${esc(sub.desc || sub.aid)}</span>
      <button class="sub-banner-back" id="sub-back">← 返回</button>
    </div>`;
  }

  function renderChatWinbar() {
    if (state.viewingSub) { renderSubBanner(); return; }
    const w = currentWindow();
    const bar = els.winbar;
    if (!w) { bar.classList.add('hidden'); bar.innerHTML = ''; return; }
    const verEl = document.getElementById('cli-banner-ver');
    if (verEl && !verEl.textContent) _setCliBannerVer('');
    const m = sm(w);
    const key = winKey(w);
    const cbs = document.getElementById('cli-banner-sub');
    if (cbs) cbs.textContent = (shortModel(w.model || '') || '当前通道') + (w.cwd ? ' · ' + w.cwd : '');
    bar.classList.remove('hidden');
    bar.innerHTML = `<div class="cwb-row">
        <span class="state-chip ${esc(w.state)}"><span class="state-dot ${esc(w.state)}"></span>${esc(smLabel(w))}</span>
        <span class="cwb-label">${esc(w.label)}</span>
        <span class="cwb-reason">${esc(bgReasonText(w))}</span>
        ${w.kind === 'background' ? `<button type="button" class="cwb-hide" data-hide-job="${esc(w.id || '')}" title="${['running', 'scheduled', 'needs_user'].includes(w.state) ? '从当前窗口列表隐藏（任务仍在运行，不停止任务）' : '移除后台任务记录（归档，不停止任务）'}">${['running', 'scheduled', 'needs_user'].includes(w.state) ? '隐藏任务' : '移除记录'}</button>` : ''}
      </div>
      ${subBlockHtml(w, key, true)}`;
  }

  /* ---------- 消息接收态：未接收 = 会话里灰色待发消息；被 Claude Code 接收后由正式消息行（变亮）替代 ---------- */
  function _normMsgText(s) { return String(s == null ? '' : s).replace(/\r\n/g, '\n').trim(); }
  function _countUserText(events, norm) {
    let n = 0;
    for (const e of (events || [])) {
      if (!e || e.role !== 'user' || e.kind !== 'text') continue;
      const t = _normMsgText(e.text);
      // 转录里的正文可能被服务端截断（MAX_TEXT=30000）：长消息按前缀认，避免长文本永远对不上
      if (t === norm || (norm.length > t.length && t.length >= 29000 && norm.startsWith(t))) n++;
    }
    return n;
  }
  function _eventUuidSet(events) {
    const s = new Set();
    for (const e of (events || [])) {
      if (e && e.role === 'user' && e.kind === 'text' && e.uuid) s.add(String(e.uuid));
    }
    return s;
  }
  function currentPending() {
    const tgt = currentTarget();
    const sid = (state.selected && state.selected.id) || (tgt && tgt.sessionId) || '';
    const all = (state.pending || []).filter((e) => e && (e.items || []).length && e.sessionId === sid);
    if (!all.length) return { entries: [], items: [] };
    const tgtPid = tgt && tgt.pid != null ? String(tgt.pid) : '';
    let ordered = all;
    if (tgtPid) {
      const exact = all.filter((e) => String(e.pid) === tgtPid);
      if (exact.length) ordered = exact;
    }
    return { entries: ordered, items: ordered.flatMap((e) => e.items || []) };
  }
  function syncOutgoingFromPending() {
    let changed = false;
    const pendMap = new Map();
    for (const en of (state.pending || [])) for (const it of (en && en.items) || []) {
      if (it && it.id) pendMap.set(it.id, { en, it });
    }
    // 更新投递错误标记
    for (const o of (state.outgoing || [])) {
      const p = pendMap.get(o.id);
      if (p && p.it.error && o.error !== p.it.error) { o.error = p.it.error; changed = true; }
    }
    // 刷新/切换/重连后：把服务端仍在排队的消息接回灰色消息集合
    for (const [id, { en, it }] of pendMap) {
      if ((state.outgoing || []).some((o) => o.id === id)) continue;
      const sid = en.sessionId || '';
      const norm = _normMsgText(it.text);
      const evs = (state.detail && state.detail.session && state.detail.session.id === sid) ? (state.detail.events || []) : null;
      const base = evs ? (norm ? _countUserText(evs, norm) : 0) : null;
      const rank = (state.outgoing || []).filter((o) => o.sid === sid && o.norm === norm).length + 1;
      state.outgoing.push({
        id, sid, pid: en.pid == null ? '' : String(en.pid), text: it.text || '', norm,
        uuid: it.message_uuid || '', baseCount: base, rank, ts: (Number(it.ts) || Date.now() / 1000) * 1000,
        queued: true, error: it.error || '',
      });
      changed = true;
    }
    return changed;
  }
  function setPendingForTarget(sid, pid, items) {
    const pidS = pid == null ? '' : String(pid);
    state.pending = (state.pending || []).filter((e) => !(e && e.sessionId === sid && String(e.pid) === pidS));
    if (items && items.length) state.pending.push({ sessionId: sid, pid: pidS, items });
    syncOutgoingFromPending();
  }
  function addOutgoing(sid, pid, text, itemId, queued) {
    const id = itemId || ('o' + Date.now() + Math.random().toString(36).slice(2, 6));
    const existing = (state.outgoing || []).find((o) => o.id === id);
    if (existing) return existing;
    const norm = _normMsgText(text);
    const evs = (state.detail && state.detail.session && state.detail.session.id === sid) ? (state.detail.events || []) : null;
    const base = evs ? (norm ? _countUserText(evs, norm) : 0) : null;
    const rank = (state.outgoing || []).filter((o) => o.sid === sid && o.norm === norm).length + 1;
    const o = {
      id, sid, pid: pid == null ? '' : String(pid), text: String(text == null ? '' : text), norm,
      uuid: '', baseCount: base, rank, ts: Date.now(), queued: !!queued, error: '', awaitingResponse: false,
    };
    state.outgoing.push(o);
    return o;
  }
  function removeOutgoing(id) {
    if (!id) return;
    state.outgoing = (state.outgoing || []).filter((o) => o.id !== id);
  }
  function outgoingFor(sid) {
    return sid ? (state.outgoing || []).filter((o) => o.sid === sid) : [];
  }
  function reconcileOutgoing(sid, events) {
    if (!state.outgoing || !state.outgoing.length) return false;
    let changed = false;
    // 懒初始化（刷新后恢复项/首次拿到详情时）文本计数基准
    for (const o of state.outgoing) {
      if (o.sid === sid && o.baseCount == null) {
        o.baseCount = o.norm ? _countUserText(events, o.norm) : 0;
        changed = true;
      }
    }
    const uuids = _eventUuidSet(events);
    const pendIds = new Set();
    for (const e of (state.pending || [])) for (const it of (e.items || [])) pendIds.add(it.id);
    const kept = [];
    for (const o of state.outgoing) {
      if (o.sid !== sid) { kept.push(o); continue; }
      if (o.awaitingResponse) { kept.push(o); continue; }   // 请求发出前/返回前不凭猜测转正
      let matched = false;
      if (o.uuid) {
        // 托管窗口：CLI 会保留我们传入的 uuid，按确实对账（同时兼容旧版 CLI 的文本回退）
        if (uuids.has(String(o.uuid))) matched = true;
        else if (o.norm && _countUserText(events, o.norm) >= (o.baseCount || 0) + (o.rank || 1)) matched = true;
      } else if (o.norm) {
        if (_countUserText(events, o.norm) >= (o.baseCount || 0) + (o.rank || 1)) matched = true;
      }
      // 兜底：HTTP 已成功返回、不在服务端待发送队列、且已过 3 秒缓冲 —— 不长期挂灰色（正文/附件仍在会话流里）
      // 带 uuid 的（视图内托管窗口）不走此兜底：等转录里真出现该 uuid 再转正（回合中排队可能超过 3 秒才被吸收）
      if (!matched && !o.uuid && !pendIds.has(o.id) && Date.now() - (o.ts || 0) > 3000) matched = true;
      if (matched) { changed = true; continue; }
      kept.push(o);
    }
    if (changed) state.outgoing = kept;
    return changed;
  }
  async function recallPending() {    if (state.recalling) return;
    const p = currentPending();
    if (!p.entries.length) return;
    state.recalling = true;
    const got = [];
    let errMsg = '';
    try {
      for (const en of p.entries) {
        let r;
        try { r = await postJson('/api/session/queue/recall', { sessionId: en.sessionId, pid: en.pid }); }
        catch (e) { r = { ok: false, error: e && e.message }; }
        if (!r || !r.ok) { errMsg = (r && r.error) || '收回失败'; continue; }
        const its = r.items || [];
        got.push(...its);
        if (Array.isArray(r.pending)) {
          // 以服务端剩余的待发送项为准（可能有正在投递、这次没收回的部分）
          state.pending = (state.pending || []).filter((e) => !(e.sessionId === en.sessionId && String(e.pid) === String(en.pid)));
          if (r.pending.length) state.pending.push({ sessionId: en.sessionId, pid: en.pid == null ? '' : String(en.pid), items: r.pending });
        }
        if (its.length) {
          const ids = new Set(its.map((it) => it.id));
          state.outgoing = (state.outgoing || []).filter((o) => !(o.sid === en.sessionId && ids.has(o.id)));
        }
        if (r.error) errMsg = r.error;
      }
    } finally {
      state.recalling = false;
    }
    if (!got.length) {
      if (errMsg) setComposerNote(`<span class="err">${esc(errMsg)}</span>`);
      return;
    }
    const ta = els.composerInput;
    if (ta) {
      const joinTxt = got.map((it) => String(it.text || '')).filter((x) => x !== '').join('\n\n');
      const cur = ta.value || '';
      if (joinTxt) setComposerValue(cur.trim() ? (joinTxt + '\n\n' + cur) : joinTxt);
      for (const it of got) {
        for (const im of (it.images || [])) {
          if (!im || !im.media_type || !im.data) continue;
          if ((state.composerImages || []).length >= 8) break;
          state.composerImages.push({ id: 'im' + Date.now() + Math.random().toString(36).slice(2, 6), mediaType: im.media_type, data: im.data, dataUrl: `data:${im.media_type};base64,${im.data}` });
        }
      }
      renderComposerAttachments();
      try { ta.focus(); ta.selectionStart = ta.selectionEnd = ta.value.length; } catch (e) {}
    }
    setComposerNote(errMsg ? `<span class="err">${esc(errMsg)}</span>` : '');
    state.detailMtime = null;
    rerenderCurrentEvents('keep');
    setTimeout(() => { refreshAll(); }, 150);
  }
  // Esc：把待发队列里第一条「未被接收」的消息立即发出；再按一次发下一条
  async function flushOnePending() {
    const p = currentPending();
    if (!p.entries.length || state.flushing) return;
    state.flushing = true;
    try {
      for (const en of p.entries) {
        let r;
        try { r = await postJson('/api/session/queue/flush', { sessionId: en.sessionId, pid: en.pid }); }
        catch (e) { r = { ok: false, error: e && e.message }; }
        if (r && r.pending) setPendingForTarget(en.sessionId, en.pid, r.pending);
        if (r && r.ok) {
          if (r.sent) setComposerNote('已发出待发队列第一条（再按 Esc 发下一条）', 2500);
          else setComposerNote('');
          state.detailMtime = null;
          rerenderCurrentEvents('keep');
          setTimeout(() => { refreshAll(); }, 120);
          return;
        }
        setComposerNote(`<span class="err">${esc((r && r.error) || '发送失败')}</span>`);
        return;
      }
    } finally {
      state.flushing = false;
    }
  }
  function rerenderCurrentEvents(scroll) {
    if (state.viewingSub) return;
    const tgt = currentTarget();
    const sid = (state.selected && state.selected.id) || (tgt && tgt.sessionId) || '';
    if (!sid) return;
    const key = 's:' + sid;
    if (state.chatKey !== key) {
      const w = currentWindow();
      if (w && w.kind !== 'background' && !w.file_id) renderNoSessionWindow(w);
      return;
    }
    const evs = (state.detail && state.detail.session && state.detail.session.id === sid) ? (state.detail.events || []) : [];
    renderEvents(evs, key, scroll || 'keep');
  }

  function updateComposerUi() {
    const ta = els.composerInput, btn = els.composerSend, stopBtn = els.composerStop;
    if (!ta || !btn) return;
    const sid = currentTargetSid();
    const w = currentWindow();
    if (state.viewingSub) {
      ta.disabled = true; btn.disabled = true; if (stopBtn) stopBtn.disabled = true;
      ta.placeholder = '只读'; return;
    }
    if (!sid) {
      ta.disabled = true; btn.disabled = true; if (stopBtn) stopBtn.disabled = true;
      ta.placeholder = state.selected ? '该会话未在运行' : '没有活动窗口';
      return;
    }
    ta.disabled = false;
    btn.disabled = !!state.sending;
    if (stopBtn) {
      const busy = !!(w && (w.state === 'running' || w.state === 'scheduled'));
      stopBtn.disabled = !busy || !!state.stopping;
      stopBtn.title = busy ? '停止当前正在执行的工作（中断这一轮）' : '当前窗口没有正在执行的工作';
    }
    ta.placeholder = state.sending ? '发送中…' : `发消息给 ${w ? (w.label || '窗口') : '窗口'}`;
  }

  let _composerNoteTimer = null;
  function setComposerNote(html, autoClearMs) {
    const el = els.composerNote;
    if (!el) return;
    if (_composerNoteTimer) { clearTimeout(_composerNoteTimer); _composerNoteTimer = null; }
    if (!html) { el.classList.add('hidden'); el.innerHTML = ''; return; }
    el.classList.remove('hidden');
    el.innerHTML = html;
    if (autoClearMs) {
      const mine = html;
      _composerNoteTimer = setTimeout(() => {
        if (els.composerNote && els.composerNote.innerHTML === mine) setComposerNote('');
      }, autoClearMs);
    }
  }

  /* ---------- composer: 图片附件 / 历史 / CLI 式输入 ---------- */
  let composerAbort = null;
  function autoGrowComposer() {
    const ta = els.composerInput;
    if (!ta) return;
    try {
      ta.style.height = 'auto';
      ta.style.height = Math.max(34, Math.min(160, ta.scrollHeight || 34)) + 'px';
    } catch (err) {}
  }
  function renderComposerAttachments() {
    const el = els.composerAttach;
    if (!el) return;
    const imgs = state.composerImages || [];
    if (!imgs.length) { el.classList.add('hidden'); el.innerHTML = ''; return; }
    el.classList.remove('hidden');
    el.innerHTML = imgs.map((im) => `<span class="composer-att" data-att="${esc(im.id)}"><img src="${esc(im.dataUrl)}" alt=""><span class="att-name">图片</span><button class="att-rm" type="button" data-att-rm="${esc(im.id)}" title="移除图片">×</button></span>`).join('');
  }
  function addComposerImageFile(f) {
    if (!f) return;
    if ((state.composerImages || []).length >= 8) { setComposerNote('<span class="err">最多 8 张图片</span>'); return; }
    if (f.size > 8 * 1024 * 1024) { setComposerNote('<span class="err">图片超过 8MB，未添加</span>'); return; }
    const fr = new FileReader();
    fr.onload = () => {
      const url = String(fr.result || '');
      const m = /^data:(image\/[a-z0-9.+-]+);base64,(.+)$/i.exec(url);
      if (!m) { setComposerNote('<span class="err">图片读取失败</span>'); return; }
      state.composerImages.push({ id: 'im' + Date.now() + Math.random().toString(36).slice(2, 6), mediaType: m[1].toLowerCase(), data: m[2], dataUrl: url });
      renderComposerAttachments();
      setComposerNote('');
    };
    fr.onerror = () => setComposerNote('<span class="err">图片读取失败</span>');
    fr.readAsDataURL(f);
  }
  function removeComposerImage(id) {
    state.composerImages = (state.composerImages || []).filter((x) => x.id !== id);
    renderComposerAttachments();
    updateComposerUi();
  }
  function pushInputHistory(text) {
    const t = String(text || '').trim();
    if (!t) return;
    const h = state.inputHistory;
    if (h[h.length - 1] !== t) h.push(t);
    while (h.length > 200) h.shift();
    try { localStorage.setItem('ccview_input_history', JSON.stringify(h)); } catch (err) {}
    state.histIdx = -1; state.histDraft = '';
  }
  function setComposerValue(v) {
    const ta = els.composerInput;
    if (!ta) return;
    ta.value = v || '';
    try { ta.selectionStart = ta.selectionEnd = ta.value.length; } catch (err) {}
    autoGrowComposer();
  }

  /* reading detail */
  let _detailSeq = 0;   // 详情请求序号：切换/连续刷新时丢弃过期响应，防旧会话覆盖新会话
  async function loadDetail(pk, id) {
    const seq = ++_detailSeq;
    try {
      const r = await fetch(`/api/session/${enc(pk)}/${enc(id)}`);
      if (!r.ok) throw new Error('HTTP ' + r.status);
      const d = await r.json();
      if (seq !== _detailSeq) return;
      state.detail = d;
      state.detailMtime = (d.session || {}).mtime || null;
      renderDetail(d);
    } catch (e) {
      if (seq !== _detailSeq) return;
      state.detail = null;
      state.detailMtime = null;
      renderDetailError(e.message);
    }
  }

  function renderArtifacts(d) {
    if (d.artifacts && d.artifacts.length) {
      els.artifacts.classList.remove('hidden');
      els.artifacts.innerHTML = `<details><summary>写过的文件（${d.artifacts.length}）</summary><ul>${d.artifacts.map((a) => `<li>${esc(a.path)} <span style="opacity:.6">[${esc(a.tools.join(', '))}]</span></li>`).join('')}</ul></details>`;
    } else { els.artifacts.classList.add('hidden'); els.artifacts.innerHTML = ''; }
  }

  function _evProc(ev) { return ev.kind === 'thinking' || ev.kind === 'tool' || ev.kind === 'tool_result_orphan'; }

  function optimisticMsgHtml(o) {
    const ut = String(o.text || '');
    const body = ut ? esc(ut).replace(/\n/g, '<br>') : '<span>（图片消息）</span>';
    const tip = o.error ? ('投递失败：' + o.error) : '等待 Claude Code 接收…';
    const errCls = o.error ? ' is-pending-err' : '';
    return `<div class="msg user is-pending${errCls}" data-outid="${esc(o.id)}" title="${esc(tip)}"><div class="avatar user" data-user-avatar="1" title="点击更换头像">${esc(state.userEmoji || '🧑')}</div><div class="bubble">${body}</div></div>`;
  }

  function renderChatRuler() {
    const ruler = document.getElementById('chat-ruler');
    const ev = document.getElementById('events');
    if (!ruler || !ev) return;
    if (state.viewingSub || state.tab !== 'chat') { ruler.classList.add('hidden'); ruler.innerHTML = ''; return; }
    const msgs = Array.from(ev.querySelectorAll('.msg.user'));
    if (!msgs.length) { ruler.classList.add('hidden'); ruler.innerHTML = ''; return; }
    ruler.classList.remove('hidden');
    const evRect = ev.getBoundingClientRect();
    const total = Math.max(ev.scrollHeight, ev.clientHeight, 1);
    const rulerH = ruler.clientHeight || (ev.clientHeight - 16) || 1;
    const minPct = Math.max(0.25, (2 / Math.max(1, rulerH)) * 100);   // 最小 2px，长会话也不糊成一片
    const marks = [];
    msgs.forEach((m) => {
      const r = m.getBoundingClientRect();
      if (r.height <= 0) return;
      const topPx = r.top - evRect.top + ev.scrollTop;
      let hPct = (r.height / total) * 100;
      let topPct = (topPx / total) * 100;
      if (hPct < minPct) hPct = minPct;
      if (topPct < 0) topPct = 0;
      if (topPct + hPct > 100) topPct = Math.max(0, 100 - hPct);
      const pend = m.classList.contains('is-pending');
      marks.push(`<div class="ruler-mark${pend ? ' pending' : ''}" style="top:${topPct.toFixed(2)}%;height:${hPct.toFixed(2)}%"></div>`);
    });
    ruler.innerHTML = marks.join('');
    ruler.classList.toggle('hidden', !marks.length);
  }

  function renderEvents(events, key, scrollMode) {
    const prevTop = els.events.scrollTop, prevH = els.events.scrollHeight, prevClient = els.events.clientHeight;
    const rows = events || [];
    const sidForKey = key && key.indexOf('s:') === 0 ? key.slice(2) : '';
    const outs = sidForKey ? outgoingFor(sidForKey) : [];
    if (!rows.length && !outs.length) {
      els.events.innerHTML = `<div class="chat-empty">暂无消息</div>`;
      if (scrollMode === 'bottom') els.events.scrollTop = 0;
      renderChatRuler();
      return;
    }
    const w = currentWindow();
    const lastRow = rows.length ? rows[rows.length - 1] : null;
    const running = !!(w && (w.state === 'running' || w.state === 'scheduled') && !(lastRow && lastRow.kind === 'api_error'));
    const units = [];
    let cur = null;
    rows.forEach((ev, i) => {
      if (_evProc(ev)) {
        if (!cur) { cur = { type: 'proc', items: [], start: i }; units.push(cur); }
        cur.items.push({ ev, i });
      } else { cur = null; units.push({ type: 'ev', ev, i }); }
    });
    const parts = units.map((u, ui) => {
      if (u.type === 'ev') return eventHtml(u.ev, u.i, key);
      const lastItem = u.items[u.items.length - 1];
      const isLast = ui === units.length - 1;
      const active = isLast && running;
      const gkey = key + '#g' + u.start;
      const open = state.openGrp && state.openGrp.has(gkey);
      let sum;
      if (active) {
        let act = '正在处理…';
        const le = lastItem.ev;
        if (le.kind === 'tool') act = `正在执行 ${le.name}：${toolSummary(le).slice(0, 48)}`;
        else if (le.kind === 'thinking') act = '正在思考…';
        sum = `<span class="avatar asst ev-av">✳</span><span class="ev-spin"></span><span class="ev-live-txt">${esc(act)}</span>`;
      } else {
        sum = `<span class="ev-done">✓</span> 执行过程 · ${u.items.length} 步`;
      }
      return `<details class="ev-group ${active ? 'is-running' : ''}" data-grpkey="${esc(gkey)}" ${open ? 'open' : ''}><summary>${sum}</summary><div class="ev-group-body">${u.items.map((x) => eventHtml(x.ev, x.i, key)).join('')}</div></details>`;
    });
    outs.forEach((o) => parts.push(optimisticMsgHtml(o)));
    if (running && units.length && units[units.length - 1].type !== 'proc') {
      parts.push(`<div class="ev-live"><span class="avatar asst ev-av">✳</span><span class="ev-live-row"><span class="ev-spin"></span><span class="ev-live-txt">正在思考…</span></span></div>`);
    }
    els.events.innerHTML = parts.join('');
    if (scrollMode === 'bottom') els.events.scrollTop = els.events.scrollHeight;
    else {
      const wasBottom = prevH <= prevClient + 40 || (prevH - prevTop - prevClient) < 90;
      els.events.scrollTop = wasBottom ? els.events.scrollHeight : prevTop;
    }
    renderChatRuler();
  }

  function metaLine(s, w, c) {
    const model = shortModel((s && (s.model || s.requested_model)) || (w && w.model) || '');
    const bits = [];
    if (model) bits.push(`<span class="meta-model">${esc(model)}</span>`);
    const cw = (w && w.context_pct != null) ? w : (s && s.context_pct != null ? { context_pct: s.context_pct, context_used: s.context_used, context_limit: s.context_limit } : null);
    if (cw) bits.push(ctxBar(cw));
    if (w && w.context_pct >= 80) bits.push(ctxWarnHtml(w));
    if (c) bits.push(`<span>${c.tools || 0} 工具</span>`);
    if (s && s.project_path) bits.push(`<span title="${esc(s.project_path)}">${esc(shortPath(s.project_path))}</span>`);
    return bits.join('');
  }

  /* ---------- 原生终端窗口（实验 2026-12-21）：xterm.js + PTY 真 claude ---------- */
  let _term = null;   // { sid, term, fit, es, ro, gen, imeDispose }
  let _termGen = 0;

  function _isTermWin(w) { return !!(w && w.term); }

  function _termB64Decode(b64) {
    const bin = atob(b64);
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }
  function _termUtf8ToB64(s) {
    const bytes = new TextEncoder().encode(s);
    let bin = '';
    for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    return btoa(bin);
  }
  function _termTheme() {
    const cs = getComputedStyle(document.body);
    const g = (k, d) => (cs.getPropertyValue(k) || '').trim() || d;
    const bg = g('--term-bg', '#ffffff'), fg = g('--term-text', '#1b2130');
    const accent = g('--term-accent', '#c86a3d'), dim = g('--term-dim', '#8a93a6');
    const isDark = document.body.getAttribute('data-theme') === 'dark';
    if (isDark) {
      return { background: bg, foreground: fg, cursor: accent, cursorAccent: bg, selectionBackground: '#3a4150',
        black: '#1e1e1e', red: '#ff6b6b', green: '#7ee787', yellow: '#e3b341', blue: '#79b8ff', magenta: '#d2a8ff', cyan: '#56d4dd', white: '#e4e4e4',
        brightBlack: '#6e7681', brightRed: '#ff9492', brightGreen: '#9be9a8', brightYellow: '#f0c674', brightBlue: '#a5d6ff', brightMagenta: '#e2c5ff', brightCyan: '#7be3ea', brightWhite: '#ffffff' };
    }
    return { background: bg, foreground: fg, cursor: accent, cursorAccent: bg, selectionBackground: '#cbd4ff',
      black: '#28251f', red: '#b3261e', green: '#2e7d32', yellow: '#8a6d00', blue: '#1f5fbf', magenta: '#7b3fa0', cyan: '#0e7c86', white: '#5f574a',
      brightBlack: dim, brightRed: '#d33a2c', brightGreen: '#3a9d5d', brightYellow: '#a07a00', brightBlue: '#3b7ddd', brightMagenta: '#9a5cc4', brightCyan: '#1a99a3', brightWhite: fg };
  }

  function _termNotice(msg, retry) {
    try {
      const wrap = els.termWrap;
      if (!wrap) return;
      let el = wrap.querySelector('.term-notice');
      if (!msg) { if (el) el.remove(); return; }
      if (!el) { el = document.createElement('div'); el.className = 'term-notice'; wrap.appendChild(el); }
      el.innerHTML = '';
      const sp = document.createElement('span'); sp.textContent = msg; el.appendChild(sp);
      if (retry) {
        const b = document.createElement('button'); b.type = 'button'; b.className = 'term-notice-btn'; b.textContent = '重试';
        b.addEventListener('click', () => { try { retry(); } catch (e) {} }); el.appendChild(b);
      }
    } catch (e) {}
  }

  function _termBootShow() {
    _termBootHide();
    const wrap = els.termWrap;
    if (!wrap) return;
    const el = document.createElement('div');
    el.className = 'term-boot';
    el.innerHTML = '<div class="term-boot-spin"></div><div class="term-boot-main">正在启动 Claude Code 终端…</div><div class="term-boot-sub">正在等待终端输出…</div>';
    wrap.appendChild(el);
    const t0 = Date.now();
    const sub = el.querySelector('.term-boot-sub');
    el._timer = setInterval(() => {
      if (!el.isConnected) { clearInterval(el._timer); return; }
      if (sub && Date.now() - t0 >= 1500) sub.textContent = '仍在等待终端输出… 已等待 ' + Math.floor((Date.now() - t0) / 1000) + ' 秒';
    }, 300);
  }

  function _termBootHide() {
    const wrap = els.termWrap;
    if (!wrap) return;
    const el = wrap.querySelector('.term-boot');
    if (!el) return;
    if (el._timer) { clearInterval(el._timer); el._timer = null; }
    try { el.remove(); } catch (e) {}
  }

  function _termDetach() {
    if (!_term) return;
    try { if (_term.imeDispose) _term.imeDispose(); } catch (e) {}
    try { _term.es.close(); } catch (e) {}
    try { if (_term.ro) _term.ro.disconnect(); } catch (e) {}
    try { _term.term.dispose(); } catch (e) {}
    _term = null;
    _termBootHide();
    _termNotice('');
    try { els.termHost.innerHTML = ''; } catch (e) {}
  }

  function _termHide() {
    _termDetach();
    if (els.viewChat) els.viewChat.classList.remove('term-mode');
    if (els.termWrap) els.termWrap.classList.add('hidden');
  }

  function _termFit() {
    if (!_term) return;
    try {
      const host = els.termHost;
      if (!host || !host.isConnected || !host.clientWidth || !host.clientHeight) return;
      _term.fit.fit();
    } catch (e) {}
  }

  function _termAttach(w) {
    if (!window.Terminal) {
      els.termHost.innerHTML = '<div class="term-fallback">xterm.js 未加载（static/vendor/xterm/）</div>';
      return;
    }
    const sid = String(w.sessionId || '');
    if (!sid) return;
    if (_term && _term.sid === sid) {
      requestAnimationFrame(_termFit);
      return;
    }
    _termDetach();
    const gen = ++_termGen;
    const term = new window.Terminal({
      fontFamily: '"SF Mono", SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace',
      fontSize: state.chatFont,
      lineHeight: 1.2,
      cursorBlink: true,
      allowProposedApi: true,
      scrollback: 5000,
      theme: _termTheme(),
    });
    const fit = new window.FitAddon.FitAddon();
    term.loadAddon(fit);
    term.open(els.termHost);
    _termBootShow();
    let imeDispose = null;
    try { if (window.__helmPatchIme) imeDispose = window.__helmPatchIme(term); } catch (e) {}
    if (!imeDispose) { try { console.warn('[term] IME 兼容补丁未安装（xterm 内部接口不匹配）'); } catch (e) {} }
    try { fit.fit(); } catch (e) {}
    // Serialize terminal input per instance (IME commits / paste can emit
    // several chunks back-to-back; concurrent POSTs could arrive out of order).
    const sendQ = [];
    let sendBusy = false;
    let sendPaused = false;
    const flushInput = async () => {
      if (sendBusy) return;
      sendBusy = true;
      while (sendQ.length) {
        if (!_term || _term.gen !== gen) { sendQ.length = 0; break; }
        if (sendPaused) break;
        const payload = sendQ[0];
        try {
          const r = await fetch('/api/term/input', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sid, data: payload }) });
          const j = await r.json().catch(() => null);
          if (!r.ok || !j || j.ok !== true) throw new Error((j && j.error) || ('HTTP ' + r.status));
          sendQ.shift();
        } catch (e) {
          sendPaused = true;
          let msg = (e && e.message) || '网络错误';
          try {
            _termNotice('终端输入发送失败：' + msg + '（已暂停后续发送，未自动重试）', () => {
              if (!_term || _term.gen !== gen) return;
              sendPaused = false; _termNotice(''); flushInput();
            });
          } catch (e2) {}
          break;
        }
      }
      sendBusy = false;
    };
    term.onData((d) => {
      if (!_term || _term.gen !== gen) return;
      const s = String(d == null ? '' : d);
      if (!s) return;
      const bytes = new TextEncoder().encode(s);
      for (let i = 0; i < bytes.length; i += 65536) {
        const part = bytes.subarray(i, Math.min(bytes.length, i + 65536));
        let bin = '';
        for (let j = 0; j < part.length; j++) bin += String.fromCharCode(part[j]);
        sendQ.push(btoa(bin));
      }
      flushInput();
    });
    term.onResize((sz) => {
      if (!_term || _term.gen !== gen) return;
      postJson('/api/term/resize', { sid, cols: sz.cols, rows: sz.rows }).catch(() => {});
    });
    const es = new EventSource('/api/term/stream?sid=' + encodeURIComponent(sid));
    es.onmessage = (ev) => {
      if (!_term || _term.gen !== gen) return;
      try { term.write(_termB64Decode(ev.data)); } catch (e) {}
      _termBootHide();
    };
    es.addEventListener('gap', (ev) => {
      if (!_term || _term.gen !== gen) return;
      // 用户要求不再弹缺口提示（常见于首次挂载/环形缓冲已滚动）；仅记控制台备查
      let info = {};
      try { info = JSON.parse(ev.data || '{}'); } catch (e) {}
      try { console.warn('[term] output gap', info); } catch (e) {}
    });
    es.onerror = () => {
      if (!_term || _term.gen !== gen) return;
      if (es.readyState === 2) { _termBootHide(); _termNotice('终端输出流已断开，正在尝试重连…'); }
    };
    es.addEventListener('exit', (ev) => {
      try { es.close(); } catch (e) {}
      sendQ.length = 0; sendPaused = true;
      try { term.options.disableStdin = true; } catch (e) {}
      _termBootHide();
      const code = String((ev && ev.data) || '').trim();
      if (_term && _term.gen === gen) _termNotice('终端进程已退出' + (code ? '（exit ' + code + '）' : '') + '（只读；可关闭此窗口或重新打开）');
    });
    let ro = null;
    if (window.ResizeObserver) {
      ro = new ResizeObserver(() => { if (_term && _term.gen === gen) _termFit(); });
      ro.observe(els.termHost);
    }
    _term = { sid, term, fit, es, ro, gen, imeDispose };
    requestAnimationFrame(() => {
      if (!_term || _term.gen !== gen) return;
      try { fit.fit(); } catch (e) {}
      try { term.focus(); } catch (e) {}
      postJson('/api/term/resize', { sid, cols: term.cols, rows: term.rows }).catch(() => {});
    });
    setTimeout(() => { if (_term && _term.gen === gen) _termFit(); }, 300);
  }
  function renderTermWindow(w) {
    state.chatKey = '';
    state.viewingSub = null;
    els.viewChat.classList.add('term-mode');
    els.termWrap.classList.remove('hidden');
    els.artifacts.classList.add('hidden');
    els.winbar.classList.add('hidden');
    els.events.innerHTML = '';
    els.title.textContent = w.label || '原生终端';
    setBaseTitle((w.label || '原生终端') + ' · Claude Helm');
    _termAttach(w);
  }

  // 顶部横幅「Claude Code vX.Y.Z」：优先取当前会话转录里的 CLI 版本，没有则退回本机已装 CLI 版本
  function _setCliBannerVer(sessionVer) {
    const el = document.getElementById('cli-banner-ver');
    if (!el) return;
    let v = String(sessionVer || '').trim();
    if (!v) {
      const cv = state.cliVer || {};
      v = String(cv.installed_version || cv.installed || '').trim();
    }
    if (!v) { el.textContent = ''; return; }
    const m = v.match(/(\d+\.\d+\.\d+(?:[-+][\w.-]+)?)/);
    el.textContent = 'v' + (m ? m[1] : v);
  }
  function _refreshCliBannerVer() {
    const sv = state.detail && state.detail.session ? state.detail.session.version : '';
    _setCliBannerVer(sv || '');
  }

  function renderDetail(d) {
    _termHide();
    const s = d.session || {};
    _setCliBannerVer(s.version);
    const newKey = 's:' + (s.id || '');
    const keyChanged = state.chatKey !== newKey;
    state.chatKey = newKey;
    const w = currentWindow();
    els.title.textContent = s.title || s.id;
    setBaseTitle((s.title || s.id) + ' · Claude Helm');
    els.meta.innerHTML = metaLine(s, w, d.counts || {});
    els.composer.classList.remove('hidden');
    renderChatWinbar();
    renderArtifacts(d);
    reconcileOutgoing(s.id, d.events || []);
    renderEvents(d.events || [], newKey, keyChanged ? 'bottom' : 'keep');
    state.chatHasContent = true;
    if (state.awaitReply && state.awaitReply.sid === s.id) {
      const evs = d.events || [];
      const probe = String(state.awaitReply.text || '').slice(0, 30);
      let idx = -1;
      for (let i = evs.length - 1; i >= 0; i--) {
        const e = evs[i];
        if (e.role === 'user' && e.kind === 'text' && String(e.text || '').includes(probe)) { idx = i; break; }
      }
      if (idx >= 0 && evs.slice(idx + 1).some((e) => e.role === 'assistant' || e.kind === 'thinking' || e.kind === 'tool')) {
        state.awaitReply = null; setComposerNote('');
      } else if (Date.now() - state.awaitReply.at > 60000) {
        state.awaitReply = null;
      }
    }
    updateComposerUi();
  }

  function renderSubagentView(d) {
    _termHide();
    const s = d.session || {};
    _setCliBannerVer(s.version);
    const sub = d.subagent || {};
    if (state.viewingSub) {
      if (sub.agentType) state.viewingSub.agentType = sub.agentType;
      if (sub.description) state.viewingSub.desc = sub.description;
    }
    const newKey = 'a:' + (sub.id || '') + '@' + (sub.parent_session || '');
    const keyChanged = state.chatKey !== newKey;
    state.chatKey = newKey;
    els.title.textContent = '子代理 · ' + (sub.description || sub.id || '');
    setBaseTitle('子代理 · Claude Helm');
    els.meta.innerHTML = `<span class="state-chip inline">${esc(sub.agentType || 'agent')}</span><span>父会话 #${esc(String(sub.parent_session || '').slice(0, 8))}</span>${d.counts ? `<span>${d.counts.tools || 0} 工具</span>` : ''}`;
    els.composer.classList.remove('hidden');
    renderSubBanner();
    renderArtifacts(d);
    renderEvents(d.events || [], newKey, keyChanged ? 'bottom' : 'keep');
    state.chatHasContent = true;
    updateComposerUi();
  }

  function renderChatPlaceholder() {
    _termHide();
    _setCliBannerVer('');
    state.chatKey = '';
    els.winbar.classList.add('hidden'); els.winbar.innerHTML = '';
    els.artifacts.classList.add('hidden'); els.artifacts.innerHTML = '';
    els.composer.classList.add('hidden');
    els.title.textContent = '会话';
    els.meta.textContent = '';
    setBaseTitle('Claude Helm');
    els.events.innerHTML = `<div class="chat-empty">选择左侧窗口或会话</div>`;
    renderChatRuler();
  }

  function renderNoSessionWindow(w) {
    _termHide();
    _setCliBannerVer('');
    const m = sm(w);
    state.chatKey = '';
    els.composer.classList.remove('hidden');
    els.title.textContent = w.label || '新窗口';
    setBaseTitle(els.title.textContent + ' · Claude Helm');
    els.meta.innerHTML = metaLine(null, w, null);
    renderChatWinbar();
    els.artifacts.classList.add('hidden');
    const busy = !!(w && ['running', 'scheduled', 'needs_user', 'unknown'].includes(w.state));
    if (busy) {
      const label = w.state === 'needs_user' ? '等待你操作…' : '正在思考…';
      els.events.innerHTML = `<div class="ev-live ev-live-start"><span class="avatar asst ev-av">✳</span><span class="ev-live-row"><span class="ev-spin"></span><span class="ev-live-txt">${label}</span></span></div>`;
    } else {
      els.events.innerHTML = `<div class="chat-empty">等待第一条消息…</div>`;
    }
    const outs0 = outgoingFor(w && w.sessionId);
    if (outs0.length) els.events.innerHTML += outs0.map(optimisticMsgHtml).join('');
    state.noSessState = w && w.state ? w.state : '';
    state.chatHasContent = true;
    updateComposerUi();
    renderChatRuler();
  }

  function renderDetailError(msg) {
    _termHide();
    _setCliBannerVer('');
    state.chatKey = '';
    state.chatHasContent = true;
    els.composer.classList.add('hidden');
    els.winbar.classList.add('hidden'); els.winbar.innerHTML = '';
    els.artifacts.classList.add('hidden');
    els.title.textContent = '读取失败';
    els.meta.textContent = '';
    setBaseTitle('读取失败 · Claude Helm');
    els.events.innerHTML = `<div class="chat-empty">读取失败：${esc(msg || '')}</div>`;
    renderChatRuler();
  }

  function selectSession(pk, id, opts = {}) {
    state.viewingSub = null; state.subDetail = null; state.subParent = null;
    state.selectedWinKey = opts.windowKey || null;
    const changed = !state.selected || state.selected.project !== pk || state.selected.id !== id;
    state.selected = { project: pk, id };
    if (!opts.fromHash) { try { history.replaceState(null, '', '#/' + enc(pk) + '/' + enc(id)); } catch (e) {} }
    state.chatHasContent = true;
    setTab('chat');
    renderWindows(); renderSidebar();
    if (changed) return loadDetail(pk, id);
    return Promise.resolve();
  }

  function openWindow(key, opts = {}) {
    let w = state.windows.find((x) => winKey(x) === key);
    if (!w && key.startsWith('i:')) {
      const sid = key.slice(2);
      const s = state.sessions.find((x) => x.id === sid);
      if (s) { selectSession(s.project_key, s.id, { ...opts, windowKey: key }); return; }
    }
    if (!w) return;
    state.viewingSub = null; state.subDetail = null; state.subParent = null;
    state.selectedWinKey = key;
    if (w.term) {
      state.selected = null; state.detail = null; state.detailMtime = null; state.chatHasContent = true;
      if (!opts.fromHash) { try { history.replaceState(null, '', '#/w/' + enc(key)); } catch (e) {} }
      renderWindows(); renderSidebar();
      setTab('chat');
      renderTermWindow(w);
      return;
    }
    if (w.project_key && w.file_id) { selectSession(w.project_key, w.file_id, { ...opts, windowKey: key }); return; }
    state.selected = null; state.detail = null; state.detailMtime = null; state.chatHasContent = true;
    if (!opts.fromHash) { try { history.replaceState(null, '', '#/w/' + enc(key)); } catch (e) {} }
    renderWindows(); renderSidebar();
    setTab('chat');
    renderNoSessionWindow(w);
  }

  function openSubagent(pk, sid, aid, opts = {}) {
    if (!state.viewingSub) {
      state.subParent = { selected: state.selected ? { ...state.selected } : null, selectedWinKey: state.selectedWinKey };
    }
    state.viewingSub = { pk, sid, aid, desc: opts.desc || '', agentType: opts.atype || '' };
    state.subDetail = null; state.chatKey = '';
    state.chatHasContent = true;
    if (!opts.fromHash) { try { history.replaceState(null, '', '#/sub/' + enc(pk) + '/' + enc(sid) + '/' + enc(aid)); } catch (e) {} }
    setTab('chat');
    els.composer.classList.remove('hidden');
    els.artifacts.classList.add('hidden');
    els.title.textContent = '子代理' + (opts.desc ? ' · ' + opts.desc : '');
    els.meta.textContent = '加载中…';
    setBaseTitle('子代理 · Claude Helm');
    renderSubBanner();
    els.events.innerHTML = `<div class="chat-empty">加载中…</div>`;
    updateComposerUi();
    renderWindows();
    fetch(`/api/subagent/${enc(pk)}/${enc(sid)}/${enc(aid)}`).then(async (r) => {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      const d = await r.json();
      if (!state.viewingSub || state.viewingSub.aid !== aid || state.viewingSub.sid !== sid) return;
      state.subDetail = d;
      renderSubagentView(d);
    }).catch((e) => {
      if (!state.viewingSub || state.viewingSub.aid !== aid) return;
      els.title.textContent = '读取失败';
      els.events.innerHTML = `<div class="chat-empty">读取失败：${esc(e.message)}</div>`;
    });
  }

  function closeSubagent() {
    const p = state.subParent || {};
    state.viewingSub = null; state.subDetail = null; state.subParent = null; state.chatKey = '';
    if (p.selectedWinKey && state.windows.some((w) => winKey(w) === p.selectedWinKey)) openWindow(p.selectedWinKey, {});
    else if (p.selected) selectSession(p.selected.project, p.selected.id);
    else { setTab('overview'); try { history.replaceState(null, '', '#/overview'); } catch (e) {} }
  }

  /* ---------- composer ---------- */
  function _newClientMsgId() {
    return 'c' + Date.now().toString(36) + Math.random().toString(36).slice(2, 10);
  }
  async function sendComposer() {
    if (state.sending) return;
    const ta = els.composerInput;
    const text = (ta.value || '').trim();
    const imgs = (state.composerImages || []).slice();
    if (!text && !imgs.length) return;
    const tgt = currentTarget();
    if (!tgt) { setComposerNote('<span class="err">没有可发送的窗口</span>'); return; }
    if (imgs.length && !(tgt.window && tgt.window.managed)) {
      setComposerNote('<span class="err">外部终端窗口的跨会话消息只支持文字；图片请发给视图内窗口</span>');
      return;
    }
    const sid = tgt.sessionId;
    const clientId = _newClientMsgId();
    // 按下发送就把灰色「待接收」消息同步放进会话流并清空输入框，不等 HTTP 返回
    const outgoing = addOutgoing(sid, tgt.pid, text, clientId, true);
    outgoing.awaitingResponse = true;
    ta.value = '';
    autoGrowComposer();
    state.composerImages = [];
    renderComposerAttachments();
    syncComposerDraftSoon();
    rerenderCurrentEvents('bottom');
    state.sending = true; updateComposerUi(); setComposerNote('<span>发送中…（按 Esc 撤回）</span>');
    const ctrl = (typeof AbortController !== 'undefined') ? new AbortController() : null;
    composerAbort = ctrl;
    let res;
    try {
      res = await postJson('/api/session/send', {
        sessionId: sid, pid: tgt.pid, text, client_msg_id: clientId,
        images: imgs.map((im) => ({ media_type: im.mediaType, data: im.data })),
      }, ctrl ? { signal: ctrl.signal } : undefined);
    } catch (e) {
      res = (e && e.name === 'AbortError') ? { ok: false, aborted: true } : { ok: false, error: e && e.message };
    }
    composerAbort = null;
    state.sending = false;
    const restoreDraft = () => {
      removeOutgoing(clientId);
      ta.value = text;
      try { ta.selectionStart = ta.selectionEnd = ta.value.length; } catch (e) {}
      autoGrowComposer();
      state.composerImages = imgs.slice();
      renderComposerAttachments();
      syncComposerDraftSoon();
      rerenderCurrentEvents('keep');
    };
    if (res.aborted) {
      restoreDraft();
      setComposerNote('<span>已撤回（消息未发出，内容仍在输入框）</span>');
      updateComposerUi();
      return;
    }
    if (res.ok) {
      pushInputHistory(text);
      state.detailMtime = null;
      outgoing.awaitingResponse = false;
      if (res.item_id) outgoing.id = String(res.item_id);
      if (res.message_uuid) outgoing.uuid = String(res.message_uuid);
      if (res.queued) {
        state.awaitReply = null;
        outgoing.queued = true;
        setPendingForTarget(sid, tgt.pid, res.pending || []);
      } else {
        outgoing.queued = false;
        state.awaitReply = { sid, text, at: Date.now() };
      }
      setComposerNote('');
      rerenderCurrentEvents('keep');
      setTimeout(() => refreshAll(), 120);
    } else if (res.code === 'needs_cross_session_setting') {
      restoreDraft();
      state.pendingText = text;
      setComposerNote(`<span>需要允许跨会话自动投递</span><button id="enable-cs" class="btn-primary sm">允许并发送</button>`);
    } else {
      restoreDraft();
      setComposerNote(`<span class="err">${esc(res.error || '发送失败')}</span>`);
    }
    updateComposerUi();
  }

  async function enableCrossSessionAndSend() {
    const res = await postJson('/api/settings/cross_session', { value: 'accept' });
    if (!res.ok) { setComposerNote(`<span class="err">${esc(res.error || '设置失败')}</span>`); return; }
    state.csMode = 'accept';
    const t = state.pendingText; state.pendingText = null;
    if (!t) { setComposerNote(''); return; }
    const tgt = currentTarget();
    if (!tgt) { setComposerNote('<span class="err">没有可发送的窗口</span>'); return; }
    const clientId = _newClientMsgId();
    const outgoing = addOutgoing(tgt.sessionId, tgt.pid, t, clientId, true);
    outgoing.awaitingResponse = true;
    els.composerInput.value = ''; autoGrowComposer();
    state.composerImages = []; renderComposerAttachments();
    rerenderCurrentEvents('bottom');
    let r2;
    try { r2 = await postJson('/api/session/send', { sessionId: tgt.sessionId, pid: tgt.pid, text: t, client_msg_id: clientId }); }
    catch (e) { r2 = { ok: false, error: e && e.message }; }
    if (r2.ok) {
      outgoing.awaitingResponse = false;
      if (r2.item_id) outgoing.id = String(r2.item_id);
      if (r2.message_uuid) outgoing.uuid = String(r2.message_uuid);
      if (r2.queued) {
        state.awaitReply = null;
        setPendingForTarget(tgt.sessionId, tgt.pid, r2.pending || []);
      } else {
        state.awaitReply = { sid: tgt.sessionId, text: t, at: Date.now() };
      }
      setComposerNote('');
      rerenderCurrentEvents('keep');
      state.detailMtime = null; setTimeout(() => refreshAll(), 120);
    } else {
      removeOutgoing(clientId);
      els.composerInput.value = t; autoGrowComposer();
      rerenderCurrentEvents('keep');
      setComposerNote(`<span class="err">${esc(r2.error || '发送失败')}</span>`);
    }
  }

  async function stopCurrentWork() {
    if (state.stopping) return;
    const tgt = currentTarget();
    if (!tgt) { setComposerNote('<span class="err">没有可停止的窗口</span>', 3000); return; }
    const w = tgt.window;
    state.stopping = true; updateComposerUi();
    setComposerNote('<span>正在请求停止当前执行…</span>');
    let res;
    try { res = await postJson('/api/session/interrupt', { sessionId: tgt.sessionId, pid: tgt.pid }); }
    catch (e) { res = { ok: false, error: e && e.message }; }
    state.stopping = false;
    if (!res.ok) { setComposerNote(`<span class="err">${esc(res.error || '停止失败')}</span>`, 5000); updateComposerUi(); return; }
    setComposerNote(`<span>已请求停止${w && w.label ? '「' + esc(w.label) + '」' : ''}当前执行，正在中止…</span>`, 4000);
    updateComposerUi();
    setTimeout(() => { refreshAll(); }, 300);
    setTimeout(() => { refreshAll(); }, 1500);
  }

  /* ---------- actions ---------- */
  async function waitAndOpen(sid) {
    for (let i = 0; i < 10; i++) {
      await refreshAll();
      const w = state.windows.find((x) => x.sessionId === sid && x.kind !== 'background');
      if (w) { openWindow(winKey(w)); return true; }
      await new Promise((r) => setTimeout(r, 400));
    }
    return false;
  }

  async function closeWindow(sid, pid) {
    const pidS = (pid != null && pid !== '') ? String(pid) : '';
    const matches = state.windows.filter((x) => x.sessionId === sid && (!pidS || String(x.pid) === pidS));
    const w = matches[0] || state.windows.find((x) => x.sessionId === sid);
    const isExternal = !!(w && !w.managed);
    // 关闭窗口一律二次确认（2026-12-24 用户令：防小叉误触——此前仅运行中/外部窗口才弹，
    // 静默等待的窗口点小叉会直接关闭，易误删；现任何状态、任何入口都先确认）
    const label = (w && w.label) || String(sid || '').slice(0, 8);
    const msg = isExternal
      ? `关闭外部窗口「${label}」将结束其 CLI 进程（会话转录保留，可随时恢复），确定关闭？`
      : `确定关闭窗口「${label}」吗？（会话转录保留，之后可随时恢复）`;
    if (!confirm(msg)) return;
    const res = await postJson('/api/session/close', { sessionId: sid, pid: pidS || undefined });
    if (!res.ok) { alert(res.error || '关闭失败'); return; }
    if (state.selected && state.selected.id === sid) { state.selected = null; state.detail = null; state.detailMtime = null; state.chatHasContent = false; }
    if (state.selectedWinKey && state.selectedWinKey.includes(sid)) state.selectedWinKey = null;
    state.winSig = '';
    await refreshAll();
    if (!state.selected && !state.selectedWinKey) renderChatPlaceholder();
  }

  async function runTask(id, btn) {
    if (state.runningTask) return;
    const t = state.tasks && (state.tasks.tasks || []).find((x) => x.id === id);
    const miss = t ? (t.refs || []).filter((r) => !r.exists).length : 0;
    const msg = `立即执行定时任务 ${id}？\n将新建窗口并加载真实 hooks / CLAUDE.md，整段 prompt 会真实调用模型并消耗 API。` + (miss ? `\n有 ${miss} 个引用文件缺失。` : '');
    if (!confirm(msg)) return;
    state.runningTask = id;
    if (state.tab === 'tasks') renderTasks();
    const res = await postJson('/api/tasks/run', { id });
    state.runningTask = null;
    if (!res.ok) { alert(res.error || '启动失败'); if (state.tab === 'tasks') renderTasks(); return; }
    await refreshAll();
    await waitAndOpen(res.sessionId);
  }

  async function openDocModal(path) {
    els.docModal.classList.remove('hidden');
    els.docTitle.textContent = String(path || '').split('/').pop() || '文件';
    els.docBody.textContent = '加载中…';
    try {
      const r = await fetch('/api/doc?path=' + enc(path));
      const d = await r.json();
      if (d.error) { els.docBody.textContent = '读取失败：' + d.error; return; }
      els.docTitle.textContent = d.name + ' · ' + shortPath(d.path);
      els.docBody.textContent = d.content || '（空）';
    } catch (e) { els.docBody.textContent = '读取失败：' + e.message; }
  }

  /* ---------- banners ---------- */
  let flashTimer = null;
  function flash(msg) {
    state.flash = msg || '';
    state.bannerSig = '';
    updateBanners();
    if (flashTimer) clearTimeout(flashTimer);
    flashTimer = setTimeout(() => { state.flash = ''; state.bannerSig = ''; updateBanners(); }, 4000);
  }
  function updateBanners() {
    const needs = state.windows.filter((w) => w.state === 'needs_user');
    const gb = els.globalBanner;
    let gbHtml = '';
    if (needs.length) {
      gbHtml = `<span class="gb-icon">◆</span><span class="gb-text">${needs.length} 个窗口需要你操作</span>` +
        needs.slice(0, 3).map((w) => `<button class="gb-item" data-gb-win="${esc(winKey(w))}" title="${esc(w.state_reason || '')}"><b>${esc(w.label)}</b> · ${esc(w.state_reason || '')}</button>`).join('') +
        `<span class="gb-spacer"></span>`;
    }
    let diagHtml = '';
    if (state.diag && Array.isArray(state.diag.items)) {
      const bad = state.diag.items.filter((i) => !i.ok && ['cli', 'provider'].includes(i.key));
      if (bad.length && !needs.length) {
        diagHtml = `<span class="gb-icon">⚠</span><span class="gb-text">首次使用准备未完成</span>` +
          bad.map((i) => `<span class="gb-item" title="${esc(i.detail)}">${esc(i.label)}：${esc(String(i.detail).slice(0, 48))}</span>`).join('') +
          `<span class="gb-spacer"></span><button class="gb-item" data-goto-route="1">去路由配置</button>`;
      }
    }
    if (!gbHtml && diagHtml) gbHtml = diagHtml;
    if (!gbHtml && state.flash) gbHtml = `<span class="gb-icon">✓</span><span class="gb-text">${esc(state.flash)}</span>`;
    const gbSig = gbHtml ? '1|' + gbHtml : '0';
    if (state.bannerSig !== gbSig) {
      state.bannerSig = gbSig;
      gb.innerHTML = gbHtml;
      gb.classList.toggle('hidden', !gbHtml);
    }
    const wr = els.refreshWarn;
    const bad = state.failStreak >= 2 || (state.okCount === 0 && state.failStreak > 0);
    if (bad) {
      wr.classList.remove('hidden');
      wr.textContent = `⚠ 数据可能过期：刷新失败 ${state.failStreak} 次${state.lastErr ? '（' + state.lastErr + '）' : ''}${state.lastOkTs ? ' · 最近成功 ' + fmtClock(state.lastOkTs) : ''}`;
    } else if (!wr.classList.contains('hidden')) {
      wr.classList.add('hidden'); wr.textContent = '';
    }
    updateDocTitle();
  }

  function updateStat() {
    let txt;
    if (state.okCount === 0 && state.failStreak > 0) txt = '加载失败';
    else txt = `${state.windows.filter((w) => w.kind !== 'background').length} 窗口` + (state.failStreak ? ` · 失败×${state.failStreak}` : '');
    if (state.lastStat !== txt) { els.stat.textContent = txt; state.lastStat = txt; }
  }

  /* ---------- refresh loop ---------- */
  async function ensureCurrentDetail() {
    if (state.viewingSub) return;
    if (state.selected) {
      const now = state.sessions.find((s) => s.project_key === state.selected.project && s.id === state.selected.id);
      if (now && now.mtime !== state.detailMtime) await loadDetail(state.selected.project, state.selected.id);
    } else if (state.selectedWinKey && state.tab === 'chat') {
      const w = state.windows.find((x) => winKey(x) === state.selectedWinKey);
      if (w && w.term) return;   // 原生终端窗口：由 xterm 展示，不走会话详情渲染
      if (w && w.file_id && w.project_key) {
        state.selected = { project: w.project_key, id: w.file_id };
        try { history.replaceState(null, '', '#/' + enc(w.project_key) + '/' + enc(w.file_id)); } catch (e) {}
        state.chatHasContent = true;
        await loadDetail(w.project_key, w.file_id);
      } else if (w && state.noSessState !== (w.state || '')) {
        renderNoSessionWindow(w);
      }
    }
  }

  async function refreshAll() {
    if (state.loading) return;
    state.loading = true;
    try {
      const res = await Promise.allSettled([fetchWindows(), fetchSessions()]);
      const failed = res.filter((r) => r.status === 'rejected');
      if (failed.length) {
        state.failStreak++;
        state.lastErr = (failed[0].reason && failed[0].reason.message) || '网络错误';
      } else {
        state.failStreak = 0; state.lastErr = ''; state.lastOkTs = Date.now() / 1000; state.okCount++;
      }
      const nm = dataMode();
      if (nm !== state.dataMode) {
        state.dataMode = nm;
        renderWindows(); renderOverview();
      }
      updateStat();
      updateBanners();
      fetchDiag();
      await ensureCurrentDetail();
      if (state.tab === 'auto' || !state.auto || (state.auto.config && state.auto.config.enabled)) await fetchAutoCont();
      syncComposerDraftSoon();
      if (state.tab === 'mech') await fetchMech();
      else if (state.tab === 'mcp') await fetchMcp();
      else if (state.tab === 'tasks') await fetchTasks();
      else if (state.tab === 'route' && !routeEditing()) { await fetchRoute(); if (state.routeMode !== 'dual') await fetchProviders(); }
      else if (state.tab === 'memory' && !state.memory) await fetchMemory();
    } finally {
      state.loading = false;
      try { setTimeout(_maybeAutoFollow, 0); } catch (e) {}
    }
  }

  /* ---------- tabs / routing ---------- */
  /* ---------- Contact me: Claude Code CLI 版本检测 / 更新 ---------- */
  function _cliSkippedVersion() {
    try { return localStorage.getItem('helm_cli_skip_version') || ''; } catch (e) { return ''; }
  }
  function updateContactTabBadge() {
    const tab = document.querySelector('.tab[data-tab="contact"]');
    if (!tab) return;
    const av = state.appVer;
    const appLat = (av && av.has_update) ? (av.latest_version || av.latest || '') : '';
    const appHas = !!(appLat && appLat !== _appSkippedVersion());
    const v = state.cliVer;
    const lat = v && (v.latest_version || v.latest || '');
    const cliHas = !!(v && v.has_update && lat && lat !== _cliSkippedVersion());
    tab.classList.toggle('has-update', appHas || cliHas);
    if (appHas) tab.title = `Claude Helm 有新版本 v${appLat}，点击查看`;
    else if (cliHas) tab.title = `Claude Code CLI 有新版本 v${lat}，点击查看`;
    else tab.title = '';
  }
  async function fetchCliVersion(force) {
    if (state.cliVerLoading) return;
    state.cliVerLoading = true;
    if (state.tab === 'contact') renderCliVersion();
    try {
      const r = await fetch('/api/cli/version' + (force ? '?force=1' : ''));
      state.cliVer = await r.json();
      state.cliVerCheckedAt = Date.now();
    } catch (e) {
      state.cliVer = { ok: false, found: false, error: '无法连接本机服务：' + ((e && e.message) || '网络错误') };
    }
    state.cliVerLoading = false;
    _refreshCliBannerVer();
    updateContactTabBadge();
    if (state.tab === 'contact') renderCliVersion();
  }
  function renderCliVersion() {
    const box = document.getElementById('cli-ver-box');
    if (!box) return;
    const v = state.cliVer;
    if (state.cliUpdating) {
      let html = `<div class="cli-ver-head"><div class="cli-ver-mark">↻</div><div class="cli-ver-main"><h3>Claude Code CLI 版本</h3><div class="cli-ver-line">正在更新 Claude Code CLI…可能需要 1–2 分钟，请勿关闭 Claude Helm。</div></div></div>`;
      if (state.cliUpdOut) html += `<pre class="cli-ver-out">${esc(state.cliUpdOut)}</pre>`;
      box.innerHTML = html;
      return;
    }
    if (!v) {
      box.innerHTML = `<div class="cli-ver-head"><div class="cli-ver-mark">◈</div><div class="cli-ver-main"><h3>Claude Code CLI 版本</h3><div class="cli-ver-line">${state.cliVerLoading ? '正在检测 Claude Code CLI 是否有更新…' : '尚未检测'}</div></div><div class="cli-ver-actions"><button class="btn-ghost sm" id="cli-ver-recheck" type="button">${state.cliVerLoading ? '检测中…' : '检测更新'}</button></div></div>`;
      return;
    }
    const inst = v.installed_version || v.installed || '';
    const lat = v.latest_version || '';
    const has = !!v.has_update;
    let line = '', actions = '', prompt = '';
    if (!v.found && !inst) {
      line = `<span class="err">未检测到 Claude Code CLI</span>${v.error && v.error !== '未检测到 Claude Code CLI' ? ' · ' + esc(v.error) : ''}`;
      actions = '<button class="btn-ghost sm" id="cli-ver-recheck" type="button">重新检测</button>';
    } else if (has) {
      line = `当前版本 <b>v${esc(inst || '未知')}</b> → 最新版本 <b>v${esc(lat)}</b>`;
    } else if (v.error && !lat) {
      line = `当前版本 <b>v${esc(inst || '未知')}</b> · 检查更新失败：${esc(v.error)}`;
      actions = '<button class="btn-ghost sm" id="cli-ver-recheck" type="button">重新检测</button>';
    } else {
      line = `当前版本 <b>v${esc(inst || '未知')}</b> · 已是最新版本${lat ? `（最新 v${esc(lat)}）` : ''}`;
      actions = '<button class="btn-ghost sm" id="cli-ver-recheck" type="button">重新检测</button>';
    }
    if (has) {
      if (_cliSkippedVersion() === lat) {
        prompt = `<div class="cli-ver-prompt skipped"><span>已忽略 v${esc(lat)} 的更新提示。</span><span class="cli-ver-btns"><button class="btn-primary sm" id="cli-ver-update" type="button">仍要更新</button><button class="btn-ghost sm" id="cli-ver-recheck" type="button">重新检测</button></span></div>`;
      } else {
        prompt = `<div class="cli-ver-prompt"><span>发现新版本 <b>v${esc(lat)}</b>（当前 v${esc(inst)}），是否更新？</span><span class="cli-ver-btns"><button class="btn-primary sm" id="cli-ver-update" type="button">立即更新</button><button class="btn-ghost sm" id="cli-ver-skip" type="button">暂不</button></span></div>`;
      }
    }
    const msgHtml = state.cliVerMsg ? `<div class="cli-ver-line ${state.cliVerMsgErr ? 'err' : ''}">${esc(state.cliVerMsg)}</div>` : '';
    const time = v.checked_at ? `<div class="cli-ver-time">上次检测：${esc(fmtTime(v.checked_at))}${v.bin ? ' · ' + esc(v.bin) : ''}</div>` : '';
    const out = state.cliUpdOut ? `<pre class="cli-ver-out">${esc(state.cliUpdOut)}</pre>` : '';
    box.innerHTML = `<div class="cli-ver-head"><div class="cli-ver-mark">◈</div><div class="cli-ver-main"><h3>Claude Code CLI 版本</h3><div class="cli-ver-line">${line}</div>${msgHtml}${time}</div><div class="cli-ver-actions">${actions}</div></div>${prompt}${out}`;
  }
  async function updateCliVersion() {
    if (state.cliUpdating) return;
    const v = state.cliVer || {};
    const cur = v.installed_version || v.installed || '当前版本';
    const tgt = v.latest_version || v.latest || '最新版';
    if (!confirm(`将执行 claude update，把 Claude Code CLI 从 v${cur} 更新到 v${tgt}。\n更新过程中请勿关闭 Claude Helm，确定更新？`)) return;
    state.cliUpdating = true; state.cliVerMsg = ''; state.cliVerMsgErr = false; state.cliUpdOut = '';
    renderCliVersion();
    let res;
    try { res = await postJson('/api/cli/update', {}); }
    catch (e) { res = { ok: false, error: (e && e.message) || '网络错误' }; }
    state.cliUpdating = false;
    state.cliUpdOut = res.output || '';
    if (res.ok) {
      state.cliVerMsg = `已更新：v${res.before || cur} → v${res.after || '?'}`;
      state.cliVerMsgErr = false;
      try { localStorage.removeItem('helm_cli_skip_version'); } catch (e) {}
      if (res.state) state.cliVer = res.state;
    } else {
      state.cliVerMsg = '更新失败：' + (res.error || '未知错误');
      state.cliVerMsgErr = true;
      await fetchCliVersion(true);
    }
    updateContactTabBadge();
    renderCliVersion();
  }

  /* ---------- Contact me: Claude Helm App 版本检测 / 自动更新 ---------- */
  function _appSkippedVersion() {
    try { return localStorage.getItem('helm_app_skip_version') || ''; } catch (e) { return ''; }
  }
  async function fetchAppVersion(force) {
    if (state.appVerLoading) return;
    state.appVerLoading = true;
    if (state.tab === 'contact') renderAppVersion();
    try {
      const d = await fetchJsonTimeout('/api/app/version' + (force ? '?force=1' : ''), {}, 200000);
      state.appVer = d;
      if (d && d.update) state.appUpd = d.update;
    } catch (e) {
      state.appVer = {
        ok: false,
        current_version: (state.appVer && state.appVer.current_version) || '',
        has_update: false,
        error: '无法连接本机服务：' + ((e && e.message) || '网络错误'),
      };
    }
    state.appVerLoading = false;
    state.appVerCheckedAt = Date.now();
    updateContactTabBadge();
    if (state.tab === 'contact') renderAppVersion();
    const p = (state.appUpd || {}).phase || 'idle';
    if (p === 'downloading' || p === 'staging' || p === 'applying') startAppUpdatePoll();
  }
  function startAppUpdatePoll() {
    if (state.appUpdTimer) { clearTimeout(state.appUpdTimer); state.appUpdTimer = null; }
    if (!state.appPollSince) state.appPollSince = Date.now();
    const tick = async () => {
      state.appUpdTimer = null;
      try {
        state.appUpd = await fetchJsonTimeout('/api/app/update/status', {}, 8000);
      } catch (e) { /* 保持上次进度，继续重试 */ }
      if (state.tab === 'contact') renderAppVersion();
      const p = (state.appUpd || {}).phase || 'idle';
      if (Date.now() - state.appPollSince > 10 * 60 * 1000) {
        state.appPollSince = 0;
        if (p === 'downloading' || p === 'staging' || p === 'applying') {
          alert('更新任务等待超时，请查看 ~/.config/claude-local-view/updates/update.log 或重新检查更新。');
        }
        return;
      }
      if (p === 'downloading' || p === 'staging' || p === 'applying') {
        state.appUpdTimer = setTimeout(tick, 600);
      } else {
        state.appPollSince = 0;
      }
    };
    state.appUpdTimer = setTimeout(tick, 450);
  }
  function renderAppVersion() {
    const box = document.getElementById('app-ver-box');
    if (!box) return;
    const v = state.appVer;
    const u = state.appUpd || (v && v.update) || {};
    const phase = u.phase || 'idle';
    const cur = (v && (v.current_version || v.app_version)) || '';
    const lat = (v && (v.latest_version || v.latest)) || '';
    const relUrl = (v && v.release_url) || 'https://github.com/Li-start363/claude-helm/releases';
    const releaseLink = `<a class="btn-ghost sm" href="${esc(relUrl)}" data-ext-url="${esc(relUrl)}">打开发布页</a>`;
    let line = '尚未检测', actions = '', prompt = '', extra = '';
    if (!v && state.appVerLoading) {
      line = '正在检查 Claude Helm 是否有新版本…';
    } else if (!v) {
      actions = `<button class="btn-ghost sm" id="app-ver-recheck" type="button">${state.appVerLoading ? '检测中…' : '检查更新'}</button>`;
    } else {
      if (cur) line = `当前版本 <b>v${esc(cur)}</b>`;
      if (v.has_update && lat) line += ` → 最新版本 <b>v${esc(lat)}</b>`;
      else if (v.channel_ahead && lat) line += `${cur ? ' · ' : ''}本地/预览版（发布通道最新 v${esc(lat)}）`;
      else if (lat) line += `${cur ? ' · ' : ''}已是最新版本（最新 v${esc(lat)}）`;
      if (!lat && v.error) line = `${cur ? `当前版本 <b>v${esc(cur)}</b> · ` : ''}<span class="err">检查更新失败：${esc(v.error)}</span>`;
      if (v.error) extra += `<div class="cli-ver-time">${esc(v.error)}</div>`;
      if (v.mode === 'source') extra += `<div class="cli-ver-time">源码运行模式：不支持应用内整包更新；可到发布页下载 DMG 或 git pull。</div>`;
      if (v.signature_ok === false) extra += `<div class="cli-ver-time err">本机 App 文件被本地改动过（代码签名失效）：自动更新仍可用（旧版按内容校验备份）；建议更新后以官方安装包覆盖，或重新下载 DMG 重装。</div>`;
      if (v.disabled_reason && /Windows/.test(v.disabled_reason)) extra += `<div class="cli-ver-time">${esc(v.disabled_reason)}</div>`;
      if (v.last_apply && v.last_apply.ok === '0' && v.last_apply.error) {
        const la = v.last_apply;
        const rb = la.rollback || '';
        const errText = {
          backup_failed: '旧版备份校验失败（当前版本未改动）',
          staged_signature_invalid: '新包代码签名校验失败（当前版本未改动）',
          staged_identity_invalid: '新包版本/应用标识不符（当前版本未改动）',
          prepare_sibling_failed: '准备新版本失败（当前版本未改动）',
          swap_failed: '原子换包失败（当前版本未改动）',
          swap_unavailable: '缺少原子换包工具（当前版本未改动）',
          staged_missing: '暂存的新版本不见了，请重新检查更新',
          old_app_not_stopped: '旧版 App 未退出，更新未执行',
          old_server_not_stopped: '旧版服务未退出，更新未执行',
          deferred_expired: '延迟更新已过期（超过 3 天未退出 App）',
          health_check_failed: '新版本健康检查失败（已回滚旧版）',
          launch_failed: '新版本启动失败（已回滚旧版）',
          verify_failed: '新版本校验失败（已回滚旧版）',
        }[la.error] || '';
        const errShow = errText ? `${errText}（${la.error}）` : la.error;
        if (rb === 'failed' || /rollback_failed/.test(la.error || '')) {
          extra += `<div class="cli-ver-time err">上次更新失败且自动回滚未完成：${esc(errShow)}${la.backup ? '；旧版备份在 ' + esc(la.backup) : ''}</div>`;
        } else if (rb === 'ok' || /^(backup_failed|install_failed|staged_|prepare_sibling_failed|swap_)/.test(la.error || '')) {
          extra += `<div class="cli-ver-time err">上次更新失败，已回到旧版本：${esc(errShow)}</div>`;
        } else {
          extra += `<div class="cli-ver-time err">上次更新未执行完成：${esc(errShow)}</div>`;
        }
      }
      const busy = phase === 'downloading' || phase === 'staging' || phase === 'applying';
      if (!busy) {
        if (v.has_update && lat) {
          const skipped = _appSkippedVersion() === lat;
          if (!v.can_install) {
            prompt = `<div class="cli-ver-prompt skipped"><span>发现新版本 <b>v${esc(lat)}</b>，但当前不能自动安装：${esc(v.disabled_reason || '请前往发布页')}</span><span class="cli-ver-btns">${releaseLink}<button class="btn-ghost sm" id="app-ver-recheck" type="button">重新检测</button></span></div>`;
          } else if (skipped) {
            prompt = `<div class="cli-ver-prompt skipped"><span>已忽略 Claude Helm v${esc(lat)} 的更新提示。</span><span class="cli-ver-btns"><button class="btn-ghost sm" id="app-upd-install" type="button">仍要更新</button><button class="btn-ghost sm" id="app-ver-recheck" type="button">重新检测</button></span></div>`;
          } else {
            const sz = v.asset_size ? ` · 安装包 ${fmtSize(v.asset_size)}` : '';
            prompt = `<div class="cli-ver-prompt"><span>发现 Claude Helm 新版本 <b>v${esc(lat)}</b>（当前 v${esc(cur)}${sz}），是否下载并更新？</span><span class="cli-ver-btns"><button class="btn-primary sm" id="app-upd-install" type="button"${state.appStarting ? ' disabled' : ''}>${state.appStarting ? '正在开始…' : '立即更新'}</button><button class="btn-ghost sm" id="app-upd-skip" type="button">暂不</button></span></div>`;
          }
        } else if (v.has_update) {
          prompt = `<div class="cli-ver-prompt skipped"><span>发现新版本，但未找到对应平台（${esc(v.platform || '')}）的可用安装包。</span><span class="cli-ver-btns">${releaseLink}</span></div>`;
        }
        if (v.error && !lat) {
          actions = `<button class="btn-ghost sm" id="app-ver-recheck" type="button">重新检测</button>${releaseLink}`;
        } else if (!prompt) {
          actions = `<button class="btn-ghost sm" id="app-ver-recheck" type="button">${state.appVerLoading ? '检测中…' : '重新检测'}</button>${releaseLink}`;
        }
      }
      if (phase === 'downloading' || phase === 'staging') {
        const pct = Math.max(0, Math.min(100, Number(u.percent) || 0));
        const meta = phase === 'downloading'
          ? `正在下载 v${esc(u.version || lat)}… ${pct}%${u.total ? `（${fmtSize(u.downloaded || 0)} / ${fmtSize(u.total)}）` : ''}`
          : (u.message || '正在校验并准备安装包…');
        prompt = `<div class="app-upd-progress"><div class="app-upd-bar"><div class="app-upd-fill" style="width:${phase === 'staging' ? 95 : pct}%"></div></div><div class="app-upd-meta">${esc(meta)}</div></div>`;
        actions = '';
      } else if (phase === 'ready') {
        const tv = u.version || lat;
        prompt = `<div class="cli-ver-prompt"><span>Claude Helm <b>v${esc(tv)}</b> 已下载并通过校验：立即更新会重启 App，<b>当前托管窗口会被关闭</b>；选“稍后更新”则本次不重启，下次退出 Claude Helm 后自动换到新版本。</span><span class="cli-ver-btns"><button class="btn-primary sm" id="app-upd-apply" type="button"${state.appApplying ? ' disabled' : ''}>${state.appApplying ? '正在重启…' : '立即重启并更新'}</button><button class="btn-ghost sm" id="app-upd-defer" type="button"${state.appApplying ? ' disabled' : ''}>稍后更新（下次退出后生效）</button></span></div>`;
        actions = '';
      } else if (phase === 'applying') {
        if (u.deferred) {
          prompt = `<div class="cli-ver-prompt"><span>已安排延迟更新：本次不重启，当前窗口不受影响；下次退出 Claude Helm 时会自动把 v${esc(u.version || lat)} 换到位，再打开即为新版本。</span></div>`;
        } else {
          prompt = `<div class="app-upd-progress"><div class="app-upd-bar"><div class="app-upd-fill" style="width:100%"></div></div><div class="app-upd-meta">${esc(u.message || '正在重启并更新 Claude Helm…')}（如长时间无响应，请手动退出并重新打开 App）</div></div>`;
        }
        actions = '';
      } else if (phase === 'error') {
        const err = u.error || '未知错误';
        const retry = (lat && v.has_update && v.can_install)
          ? '<button class="btn-primary sm" id="app-upd-install" type="button">重试</button>' : '';
        prompt = `<div class="cli-ver-prompt skipped"><span>更新失败：${esc(err)}</span><span class="cli-ver-btns">${retry}<button class="btn-ghost sm" id="app-ver-recheck" type="button">重新检测</button>${releaseLink}</span></div>`;
        actions = '';
      }
    }
    const time = (v && v.checked_at)
      ? `<div class="cli-ver-time">上次检测：${esc(fmtTime(v.checked_at))}${v.asset_name ? ' · ' + esc(v.asset_name) : ''}</div>`
      : '';
    box.innerHTML = `<div class="cli-ver-head"><div class="cli-ver-mark">◈</div><div class="cli-ver-main"><h3>Claude Helm 版本</h3><div class="cli-ver-line">${line}</div>${extra}${time}</div><div class="cli-ver-actions">${actions}</div></div>${prompt}`;
  }
  async function startAppUpdate() {
    if (state.appStarting) return;
    const v = state.appVer || {};
    const lat = v.latest_version || v.latest || '';
    if (!lat) return;
    const sz = v.asset_size ? `（约 ${fmtSize(v.asset_size)}）` : '';
    if (!confirm(`将下载 Claude Helm v${lat}${sz} 并校验 SHA-256 与发布签名；下载完成后可选择重启并更新。\n\n配置与历史记录不会改动。现在开始下载？`)) return;
    state.appStarting = true;
    if (state.tab === 'contact') renderAppVersion();
    let res;
    try { res = await postJsonTimeout('/api/app/update/start', { version: lat }, 20000); }
    catch (e) { res = { ok: false, error: (e && e.message) || '请求超时或网络错误' }; }
    state.appStarting = false;
    if (!res.ok) {
      alert('无法开始更新：' + (res.error || '未知错误'));
      if (res.state) { state.appVer = res.state; if (res.state.update) state.appUpd = res.state.update; }
      if (res.update) state.appUpd = res.update;
      updateContactTabBadge();
      if (state.tab === 'contact') renderAppVersion();
      return;
    }
    if (res.state) state.appVer = res.state;
    if (res.update) state.appUpd = res.update;
    updateContactTabBadge();
    if (state.tab === 'contact') renderAppVersion();
    startAppUpdatePoll();
  }
  async function applyAppUpdate() {
    if (state.appApplying) return;
    let fresh = null;
    try { fresh = await fetchJsonTimeout('/api/app/update/status', {}, 6000); } catch (e) {}
    if (fresh) state.appUpd = fresh;
    const u = state.appUpd || {};
    const tv = u.version || (state.appVer && (state.appVer.latest_version || state.appVer.latest)) || '新版本';
    const aw = (fresh && fresh.active_work) || (state.appVer && state.appVer.active_work) || {};
    let awNote = '';
    if (aw.unknown) awNote = '当前无法确认活跃窗口/待发消息状态，更新可能关闭正在进行的窗口和任务。\n';
    else if (aw.managed_windows || aw.pending_messages) awNote = `当前有 ${aw.managed_windows || 0} 个运行中的托管窗口、${aw.pending_messages || 0} 条待发消息：更新会关闭这些窗口，正在进行的任务会中断（重启后需重新打开窗口；若不想打断，可取消后选“稍后更新”）。\n`;
    if (!confirm(`将退出 Claude Helm 并用 v${tv} 替换当前应用，随后自动重新打开。\n\n${awNote}正在运行的任务和 8787 双层路由会短暂中断；配置、会话历史与设置不受影响。\n\n现在重启并更新？`)) return;
    state.appApplying = true;
    if (state.tab === 'contact') renderAppVersion();
    const payload = { token: (u && u.confirm_token) || '', version: tv, confirm_active: true };
    let res;
    try { res = await postJsonTimeout('/api/app/update/apply', payload, 20000); }
    catch (e) { res = { ok: false, error: (e && e.message) || '请求超时或网络错误' }; }
    if (!res.ok) {
      state.appApplying = false;
      alert('无法启动更新：' + (res.error || '未知错误'));
      if (res.update) state.appUpd = res.update;
      if (state.tab === 'contact') renderAppVersion();
      return;
    }
    if (res.update) state.appUpd = res.update;
    if (state.tab === 'contact') renderAppVersion();
    let sent = false;
    try {
      if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.helm) {
        window.webkit.messageHandlers.helm.postMessage({ action: 'quit' });
        sent = true;
      } else {
        await postJsonTimeout('/api/app/quit', {}, 4000);
        sent = true;
      }
    } catch (e) {}
    if (!sent) { try { await postJsonTimeout('/api/app/quit', {}, 4000); } catch (e) {} }
    setTimeout(async () => {
      if (!state.appApplying) return;
      state.appApplying = false;
      try {
        const d = await fetchJsonTimeout('/api/app/version', {}, 8000);
        state.appVer = d;
        if (d.update) state.appUpd = d.update;
      } catch (e) {}
      updateContactTabBadge();
      if (state.tab === 'contact') renderAppVersion();
      alert('更新器未能在预期时间内退出 App；请查看 ~/.config/claude-local-view/updates/update.log 或手动退出后重新打开 App。');
    }, 20000);
  }

  async function deferAppUpdate() {
    if (state.appApplying) return;
    let fresh = null;
    try { fresh = await fetchJsonTimeout('/api/app/update/status', {}, 6000); } catch (e) {}
    if (fresh) state.appUpd = fresh;
    const u = state.appUpd || {};
    const tv = u.version || (state.appVer && (state.appVer.latest_version || state.appVer.latest)) || '新版本';
    if (!confirm(`将把 v${tv} 放进更新队列：\n\n· 现在不重启，当前窗口不受影响；\n· 下次你退出 Claude Helm 时自动完成替换，再打开即为新版本；\n· 3 天内未退出则本次安排失效，可重新检查更新。\n\n确定稍后更新？`)) {
      if (!u.deferred) { try { state.appUpd = await fetchJsonTimeout('/api/app/update/status', {}, 6000); } catch (e) {} }
      return;
    }
    state.appApplying = true;
    if (state.tab === 'contact') renderAppVersion();
    const payload = { token: (u && u.confirm_token) || '', version: tv, confirm_active: true, defer: true };
    let res;
    try { res = await postJsonTimeout('/api/app/update/apply', payload, 20000); }
    catch (e) { res = { ok: false, error: (e && e.message) || '请求超时或网络错误' }; }
    state.appApplying = false;
    if (!res.ok) {
      alert('无法安排延迟更新：' + (res.error || '未知错误'));
    } else if (res.update) {
      state.appUpd = res.update;
    }
    if (state.tab === 'contact') renderAppVersion();
    updateContactTabBadge();
  }

  function setTab(tab) {
    state.tab = tab;
    $$('.tab').forEach((b) => b.classList.toggle('active', b.dataset.tab === tab));
    const map = { overview: els.viewOverview, chat: els.viewChat, route: els.viewRoute, tasks: els.viewTasks, auto: els.viewAuto, mech: els.viewMech, mcp: els.viewMcp, memory: els.viewMemory, contact: els.viewContact };
    Object.entries(map).forEach(([k, el]) => el.classList.toggle('hidden', k !== tab));
    if (tab === 'overview') {
      state.ovMinute = Math.floor(Date.now() / 60000);
      try { renderOverview(); } catch (e) {}
      try { _patchWinVolatile(); } catch (e) {}
    }
    if (tab === 'chat') {
      if (!state.chatHasContent) renderChatPlaceholder();
      updateComposerUi();
      try { requestAnimationFrame(() => renderChatRuler()); } catch (e) {}
      try {
        const t = _term;
        if (t) requestAnimationFrame(() => { try { t.fit.fit(); t.term.focus(); } catch (e) {} });
      } catch (e) {}
    } else if (tab === 'route') { if (state.route || state.providers) renderRoute(); fetchRoute(); fetchProviders(); }
    else if (tab === 'tasks') { if (state.tasks) renderTasks(); fetchTasks(); }
    else if (tab === 'auto') { if (state.auto) renderAuto(); fetchAutoCont(); }
    else if (tab === 'mech') { if (state.mech) renderMech(); fetchMech(); }
    else if (tab === 'mcp') { if (state.mcp) renderMcp(); fetchMcp(); }
    else if (tab === 'memory') { if (state.memory) renderMemory(); fetchMemory(); }
    else if (tab === 'contact') {
      renderAppVersion();
      renderCliVersion();
      if (!state.appVer || Date.now() - state.appVerCheckedAt > 600000) fetchAppVersion(false);
      if (!state.cliVer || Date.now() - state.cliVerCheckedAt > 600000) fetchCliVersion(false);
    }
  }

  function parseHash() {
    let h = location.hash || '';
    try { h = decodeURIComponent(h); } catch (e) {}
    if (!h || h === '#/' || h === '#/overview') { setTab('overview'); return true; }
    if (['#/chat', '#/route', '#/tasks', '#/auto', '#/mech', '#/mcp', '#/memory', '#/contact'].includes(h)) { setTab(h.slice(2)); return true; }
    let m = h.match(/^#\/sub\/([^/]+)\/([^/]+)\/([^/]+)$/);
    if (m) { openSubagent(m[1], m[2], m[3], { fromHash: true }); return true; }
    m = h.match(/^#\/w\/(.+)$/);
    if (m) { openWindow(m[1], { fromHash: true }); return true; }
    m = h.match(/^#\/([^/]+)\/([^/]+)$/);
    if (m) { state.selectedWinKey = null; selectSession(m[1], m[2], { fromHash: true }); return true; }
    return false;
  }

  /* ---------- events ---------- */
  function bindEvents() {
    els.sideSeg.addEventListener('click', (e) => { const b = e.target.closest('.seg-btn'); if (b) setSide(b.dataset.side); });
    els.routeStrip.addEventListener('click', () => { setTab('route'); try { history.replaceState(null, '', '#/route'); } catch (e) {} });
    if (els.autoStrip) els.autoStrip.addEventListener('click', () => { setTab('auto'); try { history.replaceState(null, '', '#/auto'); } catch (e) {} });

    const onWinArea = (container) => {
      container.addEventListener('click', (e) => {
        // 正在编辑窗口标题时，点输入框只为了编辑文字，不要跳进会话页
        if (e.target.closest && (e.target.closest('.wc-resp.is-editing-title') || e.target.closest('[contenteditable="true"]'))) { e.stopPropagation(); return; }
        if (e.target.closest('[data-hide-job], #bg-restore-all, #bg-restore-all-ov')) return;
        const closeBtn = e.target.closest('[data-close-sid]');
        if (closeBtn) { e.stopPropagation(); closeWindow(closeBtn.dataset.closeSid); return; }
        const edBtn = e.target.closest('[data-edit-title]');
        if (edBtn) { e.stopPropagation(); startEditWindowTitle(edBtn); return; }
        if (e.target.closest('[data-ctx-menu]')) return;
        if (e.target.closest('[data-hook-win]')) return;   // 钩子徽章交给 document 层：跳机制页（不要同时打开窗口）
        if (e.target.closest('.sub-item[data-aid]')) return;
        if (e.target.closest('.sub-block')) return;
        const item = e.target.closest('.witem, .win-card');
        if (!item) return;
        openWindow(item.dataset.win);
      });
    };
    els.winList.addEventListener('click', (e) => {
      const foldToggle = e.target.closest('[data-fold-toggle]');
      if (foldToggle) { e.preventDefault(); e.stopPropagation(); state.foldGroupOpen = !state.foldGroupOpen; state.winSig = ''; renderWindows(); return; }
      const foldBtn = e.target.closest('[data-fold-win]');
      if (foldBtn) { e.preventDefault(); e.stopPropagation(); const fk = foldBtn.dataset.foldWin; setFoldWin(fk, !isFoldedWin(fk)); return; }
      if (e.target.closest('[data-hide-job], #bg-restore-all')) return;
      const closeBtn = e.target.closest('[data-close-sid]');
      if (closeBtn) { e.stopPropagation(); closeWindow(closeBtn.dataset.closeSid); return; }
      if (e.target.closest('[data-win-action]')) return;
      if (e.target.closest('[data-ctx-menu]')) return;
      if (e.target.closest('[data-hook-win]')) return;   // 让 document 层处理器跳到机制页（不要 stopPropagation 吃掉点击）
      if (e.target.closest('.sub-item[data-aid]')) return;
      if (e.target.closest('.sub-block')) return;
      const item = e.target.closest('.witem');
      if (!item) return;
      e.stopPropagation();
      // 双击：单击首次会重渲染列表（菜单展开），浏览器不会对替换后的 DOM 触发 dblclick；
      // 因此用「第二次点击 detail>=2」在此直接打开窗口并收起菜单。
      if (e.detail >= 2) {
        state.openWinMenus.delete(item.dataset.win);
        state.lastWinClickKey = ''; state.lastWinClickAt = 0;
        openWindow(item.dataset.win);
        return;
      }
      state.lastWinClickKey = item.dataset.win;
      state.lastWinClickAt = Date.now();
      toggleWinMenu(item.dataset.win);
    });
    els.winList.addEventListener('dblclick', (e) => {
      if (e.target.closest('.sub-block') || e.target.closest('[data-ctx-menu]') || e.target.closest('[data-close-sid]') || e.target.closest('[data-win-action]') || e.target.closest('[data-fold-win]') || e.target.closest('.wfold-head')) return;
      const item = e.target.closest('.witem');
      const key = item ? item.dataset.win
        : (state.lastWinClickKey && (Date.now() - (state.lastWinClickAt || 0) < 900) ? state.lastWinClickKey : null);
      if (key) openWindow(key);
    });
    onWinArea(els.viewOverview);


    // subagent click (all containers)
    document.addEventListener('click', (e) => {
      const hideJobBtn = e.target.closest && e.target.closest('[data-hide-job]');
      if (hideJobBtn) { e.preventDefault(); e.stopPropagation(); removeBackgroundJob(hideJobBtn.dataset.hideJob); return; }
      if (e.target.closest && e.target.closest('#bg-restore-all, #bg-restore-all-ov')) { e.preventDefault(); restoreHiddenJobs(); return; }
      const arm = e.target.closest && e.target.closest('[data-att-rm]');
      if (arm) { e.preventDefault(); removeComposerImage(arm.dataset.attRm); return; }
      const ext = e.target.closest && e.target.closest('[data-ext-url]');
      if (ext) { e.preventDefault(); postJson('/api/open_url', { url: ext.dataset.extUrl }).then((r) => { if (!r.ok) alert(r.error || '打开失败'); }); return; }
      const si = e.target.closest('.sub-item[data-aid]');
      if (si) {
        e.preventDefault();
        openSubagent(si.dataset.pk, si.dataset.sid, si.dataset.aid, { desc: si.dataset.desc, atype: si.dataset.atype });
        return;
      }
      if (e.target.closest('#sub-back')) { closeSubagent(); return; }
      if (e.target.closest('#enable-cs')) { enableCrossSessionAndSend(); return; }
      const runBtn = e.target.closest('[data-run-task]');
      if (runBtn) { runTask(runBtn.dataset.runTask, runBtn); return; }
      const pingBtn = e.target.closest('[data-ping]');
      if (pingBtn) { pingLayer(pingBtn.dataset.ping); return; }
      if (e.target.closest('#rt-save')) { saveRoute(); return; }
      if (e.target.closest('#rt-sync')) {
        postJson('/api/route/sync_channel', {}).then(async (r) => {
          if (!r.ok) { state.routeMsg = '同步失败：' + (r.error || ''); }
          else { state.routeMsg = '已用当前通道填充（' + String(r.model || '').split('/').pop() + '）'; }
          state.routeSig = ''; state.routeModels = { dec: [], exe: [] }; state.routeModelsLoaded = false; await fetchRoute(true);
          state.routeMsg = r.ok ? ('已用当前通道填充') : state.routeMsg;
          renderRoute();
        });
        return;
      }
      const rmode = e.target.closest('[data-rmode]');
      if (rmode) { state.routeMode = rmode.dataset.rmode; state.provMsg = ''; state.injectMsg = ''; if (state.routeMode === 'dual') renderRoute(); else { renderDirect(); fetchProviders(); } return; }
      if (e.target.closest('#prov-new')) { openProvModal(null); return; }
      if (e.target.closest('#prov-modal-close') || e.target.closest('#pf-cancel') || e.target === document.getElementById('prov-modal')) { closeProvModal(); return; }
      if (e.target.closest('#pf-save')) { saveProvider(); return; }
      const pe = e.target.closest('[data-prov-edit]');
      if (pe) { openProvModal(pe.dataset.provEdit); return; }
      const pt = e.target.closest('[data-prov-test]');
      if (pt) {
        const rid = pt.dataset.provTest; const box = document.getElementById('prov-res-' + rid);
        if (box) { box.textContent = '测试中…'; box.className = 'prov-result'; }
        postJson('/api/providers/test', { id: rid }).then((res) => {
          const b = document.getElementById('prov-res-' + rid); if (!b) return;
          b.textContent = res.ok ? `✓ ${res.ms}ms · ${res.text || ''}` : `✗ ${res.status ? res.status + ' ' : ''}${(res.error || '').slice(0, 90)}`;
          b.className = 'prov-result ' + (res.ok ? 'ok' : 'err');
        });
        return;
      }
      const pu = e.target.closest('[data-prov-use]');
      if (pu) {
        const pid = pu.dataset.provUse;
        const p = ((state.providers && state.providers.providers) || []).find((x) => x.id === pid);
        const cur = (state.providers && state.providers.live && state.providers.live.model) || '';
        if (!confirm(`切换供应商？\n当前：${cur || '未知'}\n切换为：${p ? p.name + '（' + shortModel(p.model) + '）' : pid}\n\n写入 ~/.claude/ccswitch-live/settings.json（写前快照）；新窗口生效，已打开窗口不变。`)) return;
        postJson('/api/providers/use', { id: pid }).then(async (res) => {
          if (!res.ok) { alert(res.error || '切换失败'); return; }
          state.provMsg = `已切换为「${res.name}」（新窗口生效）`;
          state.routerPrefInit = true;
          await fetchProviders(true); await fetchRoute(true);
          if (state.tab === 'route') state.routeMode === 'dual' ? renderRoute() : renderDirect();
        });
        return;
      }
      if (e.target.closest('#side-new-win')) { openNewWinModal(); return; }
      if (e.target.closest('#nw-cwd-pick') || e.target.closest('#nw-cwd')) { openDirPicker('nw-cwd'); return; }
      const dirOpen = e.target.closest('[data-dir-open]');
      if (dirOpen) { loadDir(dirOpen.dataset.dirOpen); return; }
      if (e.target.closest('#dir-up')) { if (state.dirParent) loadDir(state.dirParent); return; }
      const dirJump = e.target.closest('[data-dir-jump]');
      if (dirJump) {
        const dest = dirJump.dataset.dirJump === 'desktop' ? state.dirDesktop : state.dirHome;
        if (dest) loadDir(dest);
        return;
      }
      if (e.target.closest('#dir-choose')) { chooseCurrentDir(); return; }
      if (e.target.closest('#dir-modal-close') || e.target.closest('#dir-cancel') || e.target === document.getElementById('dir-modal')) { closeDirPicker(); return; }
      if (e.target.closest('#nw-create')) { createFromNewWinModal(); return; }
      if (e.target.closest('#nw-cancel') || e.target.closest('#nw-close') || e.target === document.getElementById('new-win-modal')) { closeNewWinModal(); return; }
      if (e.target.id === 'rt-debug-flag') {
        state.routeDebug = !!e.target.checked;
        if (state.tab === 'route' && state.routeMode === 'dual') renderRoute();
        return;
      }
      if (e.target.closest('#rt-debug-open')) { openDebugModal(); return; }
      if (e.target.closest('#rt-score')) { startRouteScore(); return; }
      if (e.target.closest('#rt-open-debug')) { openDebugModal(); return; }
      if (e.target.closest('#debug-modal-close') || e.target === document.getElementById('debug-modal')) { closeDebugModal(); return; }
      if (e.target.closest('#rt-inject')) { openInjectModal(); return; }
      if (e.target.closest('#rt-undo-inject')) {
        if (!confirm('撤销注入？将取消“新窗口默认经双层路由”，并把双层机制标为未注入（已写的机制文档保留在配置目录）。')) return;
        postJson('/api/route/undo_inject', {}).then(async (res) => {
          if (!res.ok) { alert(res.error || '撤销失败'); return; }
          state.newRouter = false; state.injectMsg = '已撤销注入：新窗口恢复直连'; state.routeSig = '';
          await fetchRoute(true); await fetchDiag();
          if (state.tab === 'route' && state.routeMode === 'dual') renderRoute();
        });
        return;
      }
      if (e.target.closest('[data-hook-win]')) { setTab('mech'); try { history.replaceState(null, '', '#/mech'); } catch (err) {} return; }
      const dg = e.target.closest('[data-diag-key]');
      if (dg) { setTab('route'); try { history.replaceState(null, '', '#/route'); } catch (err) {} return; }
      if (e.target.closest('#ob-goto-route') || e.target.closest('[data-goto-route]')) { setTab('route'); try { history.replaceState(null, '', '#/route'); } catch (err) {} return; }
      if (e.target.closest('#ob-recheck')) { fetchDiag(); return; }
      if (e.target.closest('#inject-confirm')) { doInject(); return; }
      if (e.target.closest('#inject-cancel') || e.target.closest('#inject-close') || e.target === document.getElementById('inject-modal')) { closeInjectModal(); return; }
      const lm = e.target.closest('[data-layer-models]');
      if (lm) { fetchRouteModels(lm.dataset.layerModels, true); return; }
      const mm = e.target.closest('[data-memmode]');
      if (mm) { state.memMode = mm.dataset.memmode; renderMemory(); return; }
      if (e.target.closest('#mem-opt-btn')) { startMemoryOptimize(); return; }
      if (e.target.closest('#mem-opt-close') || e.target === document.getElementById('mem-opt-modal')) { closeMemOptModal(); return; }
      if (e.target.closest('#mem-opt-close2') || e.target.closest('#mem-opt-done')) { closeMemOptModal(); return; }
      if (e.target.closest('#mem-opt-cancel')) { cancelMemoryOptimize(); return; }
      if (e.target.closest('#mem-opt-apply')) { applyMemoryOptimize(); return; }
      const sk = e.target.closest('[data-skill]');
      if (sk) { openSkill(sk.dataset.skill); return; }
      if (e.target.closest('#task-new-daily')) { openTaskModal('daily'); return; }
      if (e.target.closest('#task-new-weekly')) { openTaskModal('weekly'); return; }
      if (e.target.closest('#task-new')) { openTaskModal(); return; }
      if (e.target.closest('#task-modal-close') || e.target.closest('#ct-cancel') || e.target === document.getElementById('task-modal')) { closeTaskModal(); return; }
      if (e.target.closest('#ct-save')) { saveCustomTask(); return; }
      if (e.target.closest('#te-close') || e.target.closest('#te-cancel') || e.target === document.getElementById('task-edit-modal')) { closeTaskEdit(); return; }
      if (e.target.closest('#te-save')) { saveTaskEdit(); return; }
      const etk = e.target.closest('[data-edit-task]');
      if (etk) { openTaskEdit('native', etk.dataset.editTask); return; }
      const eck = e.target.closest('[data-edit-custom]');
      if (eck) { openTaskEdit('custom', eck.dataset.editCustom); return; }
      const dtk = e.target.closest('[data-del-task]');
      if (dtk) { deleteTask('native', dtk.dataset.delTask); return; }
      const dck = e.target.closest('[data-del-custom]');
      if (dck) { deleteTask('custom', dck.dataset.delCustom); return; }
      const rct = e.target.closest('[data-run-custom]');
      if (rct) { runCustomTask(rct.dataset.runCustom); return; }
      if (e.target.closest('#mcp-new')) { openMcpModal(); return; }
      if (e.target.closest('#mcp-modal-close') || e.target.closest('#mcp-cancel') || e.target === document.getElementById('mcp-modal')) { closeMcpModal(); return; }
      const mcpAddBtn = e.target.closest('[data-mcp-add]');
      if (mcpAddBtn) { addRecommendedMcp(mcpAddBtn.dataset.mcpAdd); return; }
      const mcpTog = e.target.closest('[data-mcp-toggle]');
      if (mcpTog) { toggleMcp(mcpTog.dataset.mcpToggle, mcpTog.dataset.mcpEnable === '1'); return; }
      if (e.target.closest('#mcp-rec-refresh')) { fetchMcpCatalog(true); return; }
      if (e.target.closest('#mcp-refresh')) {
        state.mcpRefreshing = true; state.mcpMsg = ''; renderMcp();
        postJson('/api/mcp/refresh', {}).then(async (res) => {
          state.mcpRefreshing = false;
          const rs = res.results || [];
          const okN = rs.filter((x) => x.ok).length;
          const fails = rs.filter((x) => !x.ok);
          if (!res.ok) state.mcpMsg = '刷新失败：' + (res.error || '');
          else if (fails.length) state.mcpMsg = `已刷新 ${okN}/${rs.length} 个描述；失败 ${fails.length} 个：${(fails[0].error || '未知原因').slice(0, 80)}`;
          else state.mcpMsg = `已刷新 ${okN} 个描述`;
          await fetchMcp();
          if (state.tab === 'mcp') renderMcp();
        });
        return;
      }
      const ua = e.target.closest('.avatar.user[data-user-avatar]');
      if (ua) { openEmojiPicker(ua); return; }
      const emj = e.target.closest('[data-emoji]');
      if (emj) { setUserEmoji(emj.dataset.emoji); return; }
      if (state.ctxMenu && !e.target.closest('#ctx-menu') && !e.target.closest('[data-ctx-menu]')) closeCtxMenu();
      if (!e.target.closest('#emoji-picker') && !e.target.closest('.avatar.user[data-user-avatar]')) closeEmojiPicker();
      const cwm = e.target.closest('[data-ctx-menu]');
      if (cwm) {
        const mkey = cwm.dataset.ctxMenu;
        setSide('windows');
        if (!state.openWinMenus.has(mkey)) state.openWinMenus.add(mkey);
        renderWindows();
        const el = Array.from(document.querySelectorAll('.win-menu-inline')).find((x) => x.dataset.menuFor === mkey);
        if (el) el.scrollIntoView({ block: 'nearest' });
        return;
      }
      const cma = e.target.closest('[data-win-action]');
      if (cma) {
        const sid = cma.dataset.sid || '';
        const pid = cma.dataset.pid || '';
        const act = cma.dataset.winAction;
        const menuEl = cma.closest('.win-menu-inline');
        const mkey = menuEl && menuEl.dataset ? menuEl.dataset.menuFor : '';
        if (act === 'hide-job') {
          if (mkey) state.openWinMenus.delete(mkey);
          removeBackgroundJob(cma.dataset.jobId || '');
          return;
        }
        if (act === 'open') {
          const key = cma.dataset.win;
          if (mkey) state.openWinMenus.delete(mkey);
          renderWindows();
          if (key) openWindow(key);
        } else if (act === 'term-resume') {
          if (mkey) state.openWinMenus.delete(mkey);
          renderWindows();
          const tw = state.windows.find((x) => x.sessionId === sid && (!pid || String(x.pid) === String(pid))) || {};
          if (!confirm(`原生终端接续（实验）\n将结束当前窗口「${tw.label || sid.slice(0, 8)}」的进程（会话转录保留），再用真终端（claude --resume）在 Helm 里打开同一会话。继续？`)) return;
          postJson('/api/term/resume', { sessionId: sid, pid: pid || undefined }).then(async (r) => {
            if (!r.ok) { alert(r.error || '打开原生终端失败'); return; }
            await refreshAll();
            await openCreatedTermWindow(sid, r.pid);
          });
        } else if (act === 'cont-open') {
          if (mkey) state.openWinMenus.delete(mkey);
          renderWindows();
          openContModal(sid, '', pid);
        } else if (act === 'compact') {
          if (mkey) state.openWinMenus.delete(mkey);
          renderWindows();
          postJson('/api/session/compact', { sessionId: sid, pid: pid || undefined }).then((r) => {
            if (!r.ok) { alert(r.error || '压缩失败'); return; }
            flash('已发送 /compact，正在压缩当前会话…');
          });
        } else if (act === 'close-win') closeWindow(sid, pid);
        return;
      }
      if (e.target.closest('#pf-fetch')) { fetchProviderModels(); return; }
      if (e.target.closest('#app-ver-recheck')) {
        try { localStorage.removeItem('helm_app_skip_version'); } catch (err) {}
        updateContactTabBadge();
        fetchAppVersion(true);
        return;
      }
      if (e.target.closest('#app-upd-install')) { startAppUpdate(); return; }
      if (e.target.closest('#app-upd-apply')) { applyAppUpdate(); return; }
      if (e.target.closest('#app-upd-defer')) { deferAppUpdate(); return; }
      if (e.target.closest('#app-upd-skip')) {
        try { localStorage.setItem('helm_app_skip_version', (state.appVer && (state.appVer.latest_version || state.appVer.latest)) || ''); } catch (err) {}
        updateContactTabBadge();
        renderAppVersion();
        return;
      }
      if (e.target.closest('#cli-ver-recheck')) {
        try { localStorage.removeItem('helm_cli_skip_version'); } catch (err) {}
        updateContactTabBadge();
        fetchCliVersion(true);
        return;
      }
      if (e.target.closest('#cli-ver-update')) { updateCliVersion(); return; }
      if (e.target.closest('#cli-ver-skip')) {
        try { localStorage.setItem('helm_cli_skip_version', (state.cliVer && (state.cliVer.latest_version || state.cliVer.latest)) || ''); } catch (err) {}
        updateContactTabBadge();
        renderCliVersion();
        return;
      }
      if (e.target.closest('#pf-autofill')) { autofillProviderModel(); return; }
      if (e.target.closest('#auto-help-close') || e.target === document.getElementById('auto-help-modal')) { closeAutoHelp(); return; }
      if (e.target.closest('#cont-close') || e.target.closest('#cont-cancel') || e.target === document.getElementById('cont-modal')) { closeContModal(); return; }
      if (e.target.closest('#cont-copy')) {
        if (['model_truncated', 'model_unverified'].includes(state.contSource)) {
          if (!confirm('当前接续提示词被标记为可能不完整/未核实，仍要复制吗？')) return;
        }
        const t = document.getElementById('cont-text');
        try { navigator.clipboard.writeText(t ? t.value : ''); } catch (err) {}
        const b = e.target.closest('#cont-copy'); b.textContent = '✓ 已复制'; setTimeout(() => { b.textContent = '复制'; }, 1200);
        return;
      }
      if (e.target.closest('#cont-new')) { applyContinuation('new_window'); return; }
      if (e.target.closest('#cont-replace')) { applyContinuation('replace'); return; }
      if (!e.target.closest('#ctx-menu') && state.ctxMenu) closeCtxMenu();
      if (e.target.closest('#cs-restore')) {
        postJson('/api/settings/cross_session', { value: 'default' }).then((r) => {
          if (r.ok) { state.csMode = 'default'; if (state.tab === 'route') renderRoute(); }
        });
        return;
      }
      if (e.target.closest('#cs-check')) { fetchCsMode().then(() => { if (state.tab === 'route') renderRoute(); }); return; }
      if (e.target.closest('#rt-copy')) {
        const v = (document.getElementById('rt-proxy') || {}).textContent || '';
        try { navigator.clipboard.writeText(v); } catch (err) {}
        const b = e.target.closest('#rt-copy'); b.textContent = '✓ 已复制'; setTimeout(() => { b.textContent = '复制'; }, 1200);
        return;
      }
      const docBtn = e.target.closest('[data-doc]');
      if (docBtn) { openDocModal(docBtn.dataset.doc); return; }
      const memBtn = e.target.closest('[data-mem]');
      if (memBtn) { openMemoryFile(memBtn.dataset.mem); return; }
      if (e.target.closest('#doc-close') || e.target === els.docModal) { els.docModal.classList.add('hidden'); return; }
    });

    els.globalBanner.addEventListener('click', (e) => { const b = e.target.closest('[data-gb-win]'); if (b) openWindow(b.dataset.gbWin); });

    els.sessions.addEventListener('click', (e) => {
      const more = e.target.closest('.sitem.more');
      if (more) { state.expanded.add(decodeURIComponent(more.dataset.pk)); renderSidebar(); return; }
      const it = e.target.closest('.sitem');
      if (!it) return;
      state.selectedWinKey = null;
      selectSession(decodeURIComponent(it.dataset.pk), decodeURIComponent(it.dataset.id));
    });
    els.q.addEventListener('input', (e) => { state.query = e.target.value; renderSidebar(); });
    if (els.sessions) {
      els.sessions.addEventListener('pointerdown', () => { state.sessionsPointerDown = true; }, true);
      window.addEventListener('pointerup', () => {
        if (!state.sessionsPointerDown) return;
        state.sessionsPointerDown = false;
        setTimeout(_flushPendingSessionsRender, 0);
      });
      window.addEventListener('pointercancel', () => { state.sessionsPointerDown = false; setTimeout(_flushPendingSessionsRender, 0); });
      window.addEventListener('blur', () => { state.sessionsPointerDown = false; _flushPendingSessionsRender(); });
    }
    document.addEventListener('selectionchange', () => { _flushPendingSessionsRender(); });
    if (els.winList) {
      els.winList.addEventListener('pointerdown', () => { state.winListPointerDown = true; }, true);
      window.addEventListener('pointerup', () => {
        if (!state.winListPointerDown) return;
        state.winListPointerDown = false;
        setTimeout(_flushPendingWindowsRender, 0);
      });
      window.addEventListener('pointercancel', () => { state.winListPointerDown = false; setTimeout(_flushPendingWindowsRender, 0); });
      window.addEventListener('blur', () => { state.winListPointerDown = false; _flushPendingWindowsRender(); });
    }

    els.topbar.addEventListener('click', (e) => {
      const b = e.target.closest('.tab');
      if (!b) return;
      const tab = b.dataset.tab;
      if (tab === 'chat') {
        setTab('chat');
        if (state.viewingSub) { try { history.replaceState(null, '', '#/sub/' + enc(state.viewingSub.pk) + '/' + enc(state.viewingSub.sid) + '/' + enc(state.viewingSub.aid)); } catch (err) {} }
        else if (state.selected) { try { history.replaceState(null, '', '#/' + enc(state.selected.project) + '/' + enc(state.selected.id)); } catch (err) {} }
        else if (state.selectedWinKey) { try { history.replaceState(null, '', '#/w/' + enc(state.selectedWinKey)); } catch (err) {} }
        else { try { history.replaceState(null, '', '#/chat'); } catch (err) {} }
      } else {
        setTab(tab);
        try { history.replaceState(null, '', '#/' + tab); } catch (err) {}
      }
    });

    els.refresh.addEventListener('click', () => { state.winSig = ''; state.routeSig = ''; refreshAll(); });
    els.reload.addEventListener('click', () => {
      if (state.viewingSub) { const v = state.viewingSub; openSubagent(v.pk, v.sid, v.aid, { fromHash: true, desc: v.desc, atype: v.agentType }); }
      else if (state.selected) { state.detailMtime = null; loadDetail(state.selected.project, state.selected.id); }
      else if (state.selectedWinKey) { const w = currentWindow(); if (w) renderNoSessionWindow(w); }
    });

    document.addEventListener('input', (e) => { if (e.target && e.target.closest && e.target.closest('#task-modal')) updateTaskPreview(); });
    document.addEventListener('change', (e) => {
      if (e.target && e.target.id === 'ct-auto-new') {
        const sel = document.getElementById('ct-window'); if (sel) sel.disabled = !!e.target.checked;
        updateTaskPreview();
      }
    });
    els.composerSend.addEventListener('click', sendComposer);
    if (els.composerStop) els.composerStop.addEventListener('click', stopCurrentWork);
    els.composerInput.addEventListener('keydown', (e) => {
      if (e.isComposing) return;
      const ta = e.target;
      if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendComposer(); return; }
      if (e.key === 'Escape') {
        if (state.sending && composerAbort) { e.preventDefault(); try { composerAbort.abort(); } catch (err) {} return; }
        if (state.pendingText) { e.preventDefault(); state.pendingText = null; setComposerNote(''); return; }
        if (currentPending().entries.length) { e.preventDefault(); flushOnePending(); return; }
        return;
      }
      if (e.key === 'ArrowUp' && !e.altKey && !e.metaKey && !e.ctrlKey && !e.shiftKey) {
        const v = ta.value || '';
        if (ta.selectionStart !== ta.selectionEnd) return;
        const pre = v.slice(0, ta.selectionStart == null ? 0 : ta.selectionStart);
        if (pre.includes('\n')) return;   // 光标不在首行：正常上移
        // 待发（未发出）消息：↑ 收回输入框编辑（与输入历史共用一个键：收回后再按 ↑ 走历史）
        if (state.histIdx === -1 && currentPending().entries.length) { e.preventDefault(); recallPending(); return; }
        if (!state.inputHistory.length) return;
        e.preventDefault();
        if (state.histIdx === -1) { state.histDraft = v; state.histIdx = state.inputHistory.length - 1; }
        else if (state.histIdx > 0) state.histIdx -= 1;
        setComposerValue(state.inputHistory[state.histIdx] || '');
        return;
      }
      if (e.key === 'ArrowDown' && !e.altKey && !e.metaKey && !e.ctrlKey && !e.shiftKey) {
        const v = ta.value || '';
        const suf = v.slice(ta.selectionEnd == null ? v.length : ta.selectionEnd);
        if (suf.includes('\n')) return;   // 光标不在末行：正常下移
        if (state.histIdx === -1 && !v.trim() && currentPending().entries.length) { e.preventDefault(); recallPending(); return; }
        if (state.histIdx === -1) return;
        e.preventDefault();
        if (state.histIdx < state.inputHistory.length - 1) { state.histIdx += 1; setComposerValue(state.inputHistory[state.histIdx] || ''); }
        else { state.histIdx = -1; const d = state.histDraft || ''; state.histDraft = ''; setComposerValue(d); }
        return;
      }
    });
    els.composerInput.addEventListener('input', () => { state.histIdx = -1; autoGrowComposer(); syncComposerDraftSoon(); });
    els.composerInput.addEventListener('paste', (e) => {
      const dt = e.clipboardData;
      if (!dt) return;
      const files = [];
      const items = Array.from(dt.items || []);
      items.forEach((it) => { if (it.kind === 'file' && /^image\//i.test(it.type || '')) { const f = it.getAsFile(); if (f) files.push(f); } });
      if (!files.length && dt.files && dt.files.length) {
        Array.from(dt.files).forEach((f) => { if (f && /^image\//i.test(f.type || '')) files.push(f); });
      }
      if (!files.length) return;
      e.preventDefault();
      files.forEach((f) => addComposerImageFile(f));
    });

    // 焦点不在输入框时（例如刚点过「发送」按钮）按 Esc 也发出待发队列第一条（再按发下一条）
    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape' || e.isComposing || e.defaultPrevented) return;
      if (state.tab !== 'chat' || state.viewingSub) return;
      if (document.querySelector('.modal:not(.hidden)')) return;
      const ae = document.activeElement;
      if (ae && ae !== document.body && ae !== els.composerInput &&
          ae.tagName && ['INPUT', 'TEXTAREA', 'SELECT'].includes(ae.tagName)) return;
      if (!currentPending().entries.length) return;
      e.preventDefault();
      flushOnePending();
    });

    document.addEventListener('toggle', (e) => {
      const d = e.target;
      if (!d || !d.classList) return;
      if (d.classList.contains('sub-block') && d.dataset.subkey) {
        const v = d.open;
        if (state.subToggle.get(d.dataset.subkey) !== v) {
          state.subToggle.set(d.dataset.subkey, v);
          $$('details.sub-block').forEach((o) => { if (o !== d && o.dataset.subkey === d.dataset.subkey && o.open !== v) o.open = v; });
        }
      } else if (d.classList.contains('ev-group') && d.dataset.grpkey) {
        if (d.open) state.openGrp.add(d.dataset.grpkey); else state.openGrp.delete(d.dataset.grpkey);
      } else if ((d.classList.contains('tool') || d.classList.contains('thinking')) && d.dataset.evkey) {
        if (d.open) state.openEv.add(d.dataset.evkey); else state.openEv.delete(d.dataset.evkey);
      }
    }, true);

    window.addEventListener('hashchange', () => { parseHash(); });
    document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshAll(); });
  }

  function applyTheme(t) {
    if (['white', 'dark', 'paper'].indexOf(t) < 0) t = 'white';
    document.body.setAttribute('data-theme', t);
    try { localStorage.setItem('helm_theme', t); } catch (e) {}
    $$('#theme-switch button[data-theme]').forEach((b) => b.classList.toggle('active', b.dataset.theme === t));
    if (_term) { try { _term.term.options.theme = _termTheme(); } catch (e) {} }
  }

  function applySidebarCollapsed(v, save) {
    const on = !!v;
    state.sidebarCollapsed = on;
    const app = document.getElementById('app');
    if (app) app.classList.toggle('sidebar-collapsed', on);
    const btn = document.getElementById('sidebar-toggle');
    if (btn) {
      btn.textContent = on ? '›' : '‹';
      btn.title = on ? '展开侧栏' : '折叠侧栏';
      btn.setAttribute('aria-label', btn.title);
      btn.setAttribute('aria-expanded', on ? 'false' : 'true');
    }
    if (save) { try { localStorage.setItem('helm_sidebar_collapsed', on ? '1' : '0'); } catch (e) {} }
  }

  function applyChatFont(sz, save) {
    const v = Math.max(11, Math.min(20, Number(sz) || 13));
    state.chatFont = v;
    const vc = document.getElementById('events');
    if (vc) vc.style.setProperty('--chat-fs', v + 'px');
    const el = document.getElementById('chat-font-val');
    if (el) el.textContent = String(v);
    if (_term) {
      try { _term.term.options.fontSize = v; requestAnimationFrame(_termFit); } catch (e) {}
    }
    if (save) { try { localStorage.setItem('helm_chat_font_size', String(v)); } catch (e) {} }
    try { requestAnimationFrame(() => renderChatRuler()); } catch (e) {}
  }

  async function init() {
    bindEls();
    bindEvents();
    applyTheme(document.body.getAttribute('data-theme') || 'white');
    const scb = document.getElementById('side-contact');
    if (scb) scb.addEventListener('click', () => { setTab('contact'); try { history.replaceState(null, '', '#/contact'); } catch (e) {} });
    const tsw = document.getElementById('theme-switch');
    if (tsw) tsw.addEventListener('click', (e) => { const b = e.target.closest('button[data-theme]'); if (b) applyTheme(b.dataset.theme); });
    ['once-start', 'once-end', 'daily-time', 'weekly-time', 'weekly-dow'].forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.addEventListener('input', updateScheduleSummary);
      if (el) el.addEventListener('change', updateScheduleSummary);
    });
    const mechChk = document.getElementById('ct-inject-mech');
    if (mechChk) mechChk.addEventListener('change', () => { maybeShowMechHint(); updateTaskPreview(); });
    const mechInfo = document.getElementById('ct-mech-info');
    if (mechInfo) mechInfo.addEventListener('click', (e) => { e.preventDefault(); state.mechHintOpenedThisModal = true; openMechHint(); });
    const mhOk = document.getElementById('mech-hint-ok');
    if (mhOk) mhOk.addEventListener('click', closeMechHint);
    const mhClose = document.getElementById('mech-hint-close');
    if (mhClose) mhClose.addEventListener('click', closeMechHint);
    const mhModal = document.getElementById('mech-hint-modal');
    if (mhModal) mhModal.addEventListener('click', (e) => { if (e.target === mhModal) closeMechHint(); });
    const nwRouterDef = document.getElementById('nw-router-def');
    if (nwRouterDef) nwRouterDef.addEventListener('change', () => {
      writeNwDefault('router', nwRouterDef.checked);
      const r = document.getElementById('nw-router'); if (r) r.checked = nwRouterDef.checked;
    });
    const nwSkipDef = document.getElementById('nw-skip-def');
    if (nwSkipDef) nwSkipDef.addEventListener('change', () => {
      writeNwDefault('skip', nwSkipDef.checked);
      const sk = document.getElementById('nw-skip'); if (sk) sk.checked = nwSkipDef.checked;
    });
    const nwTermDef = document.getElementById('nw-term-def');
    if (nwTermDef) nwTermDef.addEventListener('change', () => {
      writeNwDefault('term', nwTermDef.checked);
      const tm = document.getElementById('nw-term'); if (tm) tm.checked = nwTermDef.checked;
    });
    applyChatFont(state.chatFont, false);
    applySidebarCollapsed(state.sidebarCollapsed, false);
    const sbt = document.getElementById('sidebar-toggle');
    if (sbt) sbt.addEventListener('click', () => applySidebarCollapsed(!state.sidebarCollapsed, true));
    const fm = document.getElementById('chat-font-minus');
    const fp = document.getElementById('chat-font-plus');
    if (fm) fm.addEventListener('click', () => applyChatFont(state.chatFont - 1, true));
    if (fp) fp.addEventListener('click', () => applyChatFont(state.chatFont + 1, true));
    const rulerEl = document.getElementById('chat-ruler');
    if (rulerEl) rulerEl.addEventListener('click', (e) => {
      const ev = document.getElementById('events');
      if (!ev) return;
      const rc = rulerEl.getBoundingClientRect();
      let frac = (e.clientY - rc.top) / Math.max(1, rc.height);
      frac = Math.max(0, Math.min(1, frac));
      const total = Math.max(ev.scrollHeight, ev.clientHeight);
      ev.scrollTop = Math.max(0, frac * total - ev.clientHeight / 2);
    });
    window.addEventListener('resize', () => { try { renderChatRuler(); } catch (e) {} });
    if (els.events) els.events.addEventListener('toggle', () => { try { renderChatRuler(); } catch (e) {} }, true);
    const obStart = document.getElementById('ob-start');
    if (obStart) obStart.addEventListener('click', startOnboarding);
    const obKey = document.getElementById('ob-pkey');
    if (obKey) {
      obKey.onmouseenter = () => { obKey.type = 'text'; };
      obKey.onmouseleave = () => { obKey.type = 'password'; };
      obKey.onblur = () => { obKey.type = 'password'; };
    }
    const obSkip = document.getElementById('ob-skip');
    if (obSkip) obSkip.addEventListener('click', closeOnboarding);
    const obRetry = document.getElementById('ob-retry');
    if (obRetry) obRetry.addEventListener('click', startOnboarding);
    const obSkip2 = document.getElementById('ob-skip2');
    if (obSkip2) obSkip2.addEventListener('click', closeOnboarding);
    const obPsave = document.getElementById('ob-psave');
    if (obPsave) obPsave.addEventListener('click', saveOnboardingProvider);
    const obPskip = document.getElementById('ob-pskip');
    if (obPskip) obPskip.addEventListener('click', closeOnboarding);
    setSide('windows');
    state.tab = 'overview';
    await Promise.all([refreshAll(), fetchRoute(), fetchCsMode()]);
    fetchAppVersion(false);
    fetchCliVersion(false);
    await checkOnboarding();
    if (location.hash) parseHash(); else setTab('overview');
    setInterval(() => { if (!document.hidden) refreshAll(); }, 2000);
    setInterval(() => { if (!document.hidden) fetchAppVersion(false); }, 6 * 3600 * 1000);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
