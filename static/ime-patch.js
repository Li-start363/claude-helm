/* Claude Helm native-terminal IME patch (2026-12-21, v2 after GPT audit)
 *
 * Works around xterm.js 5.5 CompositionHelper behavior that lost committed
 * text on Enter/Space confirmation, duplicated dictation text, and rendered
 * an unbounded black nowrap preedit box.
 *
 * v2 (audit fixes): transaction-scoped commit (no trim/double-text dedupe,
 * no blind time-window key swallowing), delegates non-composing input/key
 * handling to xterm, ignores a compositionend that arrives after blur,
 * bounds preedit width AND height with internal scroll, exposes dispose()
 * and only marks installed after validation succeeds.
 *
 * v3 (2026-12-22, WKWebView real-capture fix): WebKit fires compositionend
 * with data === '' when Enter commits the raw composition, then delivers the
 * committed text via a following input(insertText) event. v2 treated '' as
 * cancel and xterm then dropped the insertText (keyDownSeen while Enter is
 * still held). v3 arms a short-lived pendingCommit on empty compositionend
 * and sends the next insertText itself (same element that user typed).
 */
(function () {
  'use strict';
  if (typeof window === 'undefined') return;

  window.__helmPatchIme = function (term) {
    var core = term && term._core;
    var ch = core && core._compositionHelper;
    if (!core || !ch) return null;
    if (ch.__helmPatched && ch.__helmDispose) return ch.__helmDispose;

    var ta = ch._textarea || core.textarea;
    var view = ch._compositionView || core._compositionView;
    var box = core.element;
    var screen = core.screenElement || box;
    var coreSvc = ch._coreService || core.coreService;
    if (!ta || !view || !box || !screen || !coreSvc ||
        typeof coreSvc.triggerDataEvent !== 'function' ||
        typeof ch.compositionstart !== 'function' || typeof ch.compositionupdate !== 'function' ||
        typeof ch.compositionend !== 'function' || typeof ch.keydown !== 'function') {
      return null;
    }

    var origStart = ch.compositionstart;
    var origUpdate = ch.compositionupdate;
    var origEnd = ch.compositionend;
    var origKeydown = ch.keydown;
    var origUpdateEls = ch.updateCompositionElements;
    var origInput = (typeof core._inputEvent === 'function') ? core._inputEvent : null;
    var origKeyPress = (typeof core._keyPress === 'function') ? core._keyPress : null;
    var origKeydownBound = origKeydown.bind(ch);
    var origUpdateElsBound = (typeof origUpdateEls === 'function') ? origUpdateEls.bind(ch) : null;
    var origInputBound = origInput ? origInput.bind(core) : null;
    var origKeyPressBound = origKeyPress ? origKeyPress.bind(core) : null;

    var composing = false;
    var tx = null;              // current composition transaction
    var txSeq = 0;
    var pendingEcho = null;     // { text, at } ready to swallow exactly one commit echo from input(insertText)
    var ignoreNextEnd = false;  // blurred mid-composition: drop that compositionend
    var disposed = false;
    var ECHO_MS = 250;
    var pendingCommit = null;   // { at } armed by empty compositionend (WebKit)
    var COMMIT_MS = 350;

    // Capture-phase listener on the .xterm ancestor runs before xterm's
    // textarea listeners (which call compositionend() without the event).
    var onCapStart = function (e) {
      if (e.target !== ta) return;
      composing = true;
      ignoreNextEnd = false;
      tx = {
        id: ++txSeq,
        initialValue: String(ta.value || ''),
        selStart: ta.selectionStart,
        selEnd: ta.selectionEnd,
        preedit: '',
        updateData: '',
        endData: null,
        endSeen: false,
      };
      pendingEcho = null;
      pendingCommit = null;
    };
    var onCapUpdate = function (e) {
      if (e.target !== ta || !tx) return;
      var d = e.data == null ? '' : String(e.data);
      tx.updateData = d;
      tx.preedit = d;
    };
    var onCapEnd = function (e) {
      if (e.target !== ta) return;
      if (ignoreNextEnd) { ignoreNextEnd = false; return; }
      if (!tx) return;
      tx.endSeen = true;
      tx.endData = e.data == null ? null : String(e.data);
    };
    var onBlur = function () {
      if (!composing && !tx) return;
      // Blur mid-composition: do not commit unconfirmed preedit; drop the
      // stale compositionend and clear the hidden textarea.
      composing = false;
      tx = null;
      ignoreNextEnd = true;
      pendingEcho = null;
      pendingCommit = null;
      try { ch._isComposing = false; ch._isSendingComposition = false; } catch (e) {}
      if (view) {
        view.classList.remove('active');
        try { view.style.maxHeight = ''; view.style.overflowY = ''; } catch (e2) {}
      }
      try { ta.value = ''; } catch (e3) {}
    };

    var layoutView = function () {
      if (!view || disposed) return;
      try {
        view.style.whiteSpace = 'pre-wrap';
        view.style.overflowWrap = 'anywhere';
        view.style.wordBreak = 'break-word';
        view.style.boxSizing = 'border-box';
        var scr = screen.getBoundingClientRect();
        if (!scr || scr.width < 8 || scr.height < 8) return;
        var left = Math.max(0, parseFloat(view.style.left) || 0);
        var top = Math.max(0, parseFloat(view.style.top) || 0);
        view.style.width = 'max-content';
        view.style.height = 'auto';
        view.style.maxWidth = 'none';
        view.style.maxHeight = 'none';
        view.style.overflowY = 'hidden';
        var nat = view.getBoundingClientRect();
        var maxAll = Math.max(8, scr.width - 6);
        var avail = scr.width - left - 6;
        var bx = left;
        var maxW;
        if (nat.width > avail + 0.5 && avail < 320) {
          maxW = Math.min(maxAll, 320);
          bx = Math.max(0, scr.width - maxW - 6);
        } else if (avail < 16) {
          bx = 0;
          maxW = maxAll;
        } else {
          maxW = Math.min(maxAll, avail);
        }
        view.style.left = bx + 'px';
        view.style.maxWidth = Math.floor(maxW) + 'px';
        view.style.width = 'max-content';
        var r = view.getBoundingClientRect();
        var maxH = Math.max(17, scr.height - 4);
        var fullH = r.height || 17;
        var h = Math.min(fullH, maxH);
        view.style.maxHeight = Math.floor(maxH) + 'px';
        view.style.height = Math.floor(h) + 'px';
        view.style.overflowY = fullH > maxH ? 'auto' : 'hidden';
        var by = top;
        if (by + h > scr.height - 2) by = Math.max(0, scr.height - h - 2);
        view.style.top = by + 'px';
        if (ta) {
          ta.style.left = bx + 'px';
          ta.style.top = by + 'px';
          ta.style.width = Math.max(1, Math.min(r.width || 1, scr.width - bx)) + 'px';
          ta.style.height = Math.max(1, h) + 'px';
          ta.style.lineHeight = (parseFloat(getComputedStyle(view).lineHeight) || h || 17) + 'px';
        }
      } catch (e) {}
    };

    // One layout per update: xterm's render hook and explicit calls both go
    // through this wrapper.
    ch.updateCompositionElements = function (force) {
      if (origUpdateElsBound) origUpdateElsBound(force);
      if (composing || (tx && this._isComposing)) layoutView();
    };

    ch.compositionstart = function () {
      if (disposed) return origStart.call(this);
      pendingCommit = null;
      if (!tx) { composing = true; tx = { id: ++txSeq, initialValue: String(ta.value || ''), selStart: ta.selectionStart, selEnd: ta.selectionEnd, preedit: '', updateData: '', endData: null, endSeen: false }; }
      this._isComposing = true;
      this._isSendingComposition = false;
      this._dataAlreadySent = '';
      if (view) { view.textContent = ''; view.classList.add('active'); }
    };

    ch.compositionupdate = function (ev) {
      if (disposed) return origUpdate.call(this, ev);
      if (!tx) return;
      var d = (ev && ev.data != null) ? String(ev.data) : (tx.updateData || tx.preedit || '');
      tx.updateData = d;
      tx.preedit = d;
      if (!view) return;
      view.textContent = d;
      try { this.updateCompositionElements(); } catch (e) {}
    };

    ch.compositionend = function () {
      if (disposed) return origEnd.call(this);
      var t = tx;
      tx = null;
      composing = false;
      pendingCommit = null;
      this._isComposing = false;
      this._isSendingComposition = false;
      this._dataAlreadySent = '';
      if (view) {
        view.classList.remove('active');
        try { view.style.maxHeight = ''; view.style.overflowY = ''; } catch (e) {}
      }
      if (!t) return;   // blur-discarded or duplicate end: never send stale preedit
      var committed = '';
      if (t.endSeen && t.endData != null) {
        if (t.endData === '') {
          // WebKit: Enter commits with compositionend.data === '' and the
          // committed text comes in the next input(insertText). Cancel paths
          // leave pendingCommit to expire without sending anything.
          pendingCommit = { at: Date.now() };
          return;
        }
        committed = t.endData;
      } else {
        // Engine without end data: submit only the textarea increment relative
        // to the pre-composition snapshot, never the whole stale content.
        var cur = String(ta && ta.value || '');
        if (t.initialValue) {
          if (cur.indexOf(t.initialValue) === 0) committed = cur.slice(t.initialValue.length);
          else committed = '';
        } else {
          committed = cur;
        }
      }
      if (committed) {
        pendingEcho = { text: committed, at: Date.now() };
        try {
          coreSvc.triggerDataEvent(committed, true);
          if (ta) ta.value = '';
        } catch (e) {
          pendingEcho = null;   // keep textarea evidence on failure
        }
      } else if (ta) {
        try { ta.value = ''; } catch (e) {}
      }
    };

    ch.keydown = function (e) {
      if (disposed) return origKeydownBound(e);
      if (composing || this._isComposing) {
        // IME owns keys while composing: do not let xterm finalize from a
        // stale range, clear the textarea or emit Enter/Space.
        return false;
      }
      return origKeydownBound(e);
    };

    // Swallow the duplicate insertText that dictation emits for the same
    // commit (exact full-text match only, within ECHO_MS, once per commit).
    core._inputEvent = function (e) {
      if (disposed) return origInputBound(e);
      try {
        if (pendingCommit && e && e.inputType === 'insertText' && e.data != null &&
            String(e.data) !== '' && Date.now() - pendingCommit.at < COMMIT_MS &&
            !(composing || ch._isComposing)) {
          var pcText = String(e.data);
          pendingCommit = null;
          try { coreSvc.triggerDataEvent(pcText, true); } catch (err2) {}
          try { if (ta) ta.value = ''; } catch (err3) {}
          return false;
        }
        if (composing || ch._isComposing) return false;
        if (pendingEcho && e && e.inputType === 'insertText' && e.data != null &&
            Date.now() - pendingEcho.at < ECHO_MS && String(e.data) === pendingEcho.text) {
          return false;
        }
        if (e && e.inputType === 'insertText' && e.data != null) pendingEcho = null;
      } catch (err) {}
      return origInputBound(e);
    };

    core._keyPress = function (e) {
      if (disposed) return origKeyPressBound(e);
      if (composing || ch._isComposing) return false;
      return origKeyPressBound(e);
    };

    box.addEventListener('compositionstart', onCapStart, true);
    box.addEventListener('compositionupdate', onCapUpdate, true);
    box.addEventListener('compositionend', onCapEnd, true);
    ta.addEventListener('blur', onBlur, true);

    ch.__helmPatched = true;
    try { box.setAttribute('data-helm-ime-patched', '1'); } catch (e) {}

    var dispose = function () {
      if (disposed) return;
      disposed = true;
      composing = false; tx = null; pendingEcho = null; pendingCommit = null;
      try { box.removeEventListener('compositionstart', onCapStart, true); } catch (e) {}
      try { box.removeEventListener('compositionupdate', onCapUpdate, true); } catch (e) {}
      try { box.removeEventListener('compositionend', onCapEnd, true); } catch (e) {}
      try { ta.removeEventListener('blur', onBlur, true); } catch (e) {}
      ch.compositionstart = origStart;
      ch.compositionupdate = origUpdate;
      ch.compositionend = origEnd;
      ch.keydown = origKeydown;
      if (origUpdateEls) ch.updateCompositionElements = origUpdateEls;
      if (origInput) core._inputEvent = origInput;
      if (origKeyPress) core._keyPress = origKeyPress;
      ch.__helmPatched = false;
      ch.__helmDispose = null;
      try { box.removeAttribute('data-helm-ime-patched'); } catch (e) {}
    };
    ch.__helmDispose = dispose;
    return dispose;
  };
})();
