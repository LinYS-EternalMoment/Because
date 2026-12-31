/* Because editor shell — layered IDE UX, live diagnostics, Tab completion. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const ta = $('code'), hl = $('hl'), hlCode = $('hl-code'), gutter = $('gutter-inner');
  const marks = $('marks'), popup = $('complete'), badge = $('badge');

  let LINE_H = 22, CH = 8.1, PAD_TOP = 22, PAD_LEFT = 22;
  let meta = { keywords: [], builtins: [], types: [], settings: {}, version: '' };
  let diagnostics = [], probFilter = 'all';
  let items = [], sel = 0;
  let checkTimer = null, busy = false;
  let API_BASE = null, online = false, retryTimer = null;
  let fontPx = 13.5, zoom = 100, raf = 0;
  let matches = [], findIdx = 0, findQ = '', findCase = false;
  let cmdItems = [], cmdSel = 0;
  let fileName = 'main.bc';
  let curWord = '', wordHits = [];
  let folded = new Set();          // start line numbers whose block is folded
  let foldRanges = [];             // [{start, end}] computed from source
  let runHistory = [];             // {name, time, elapsed, ok, lines}

  /* ---- undo/redo: setRangeText clears the native undo stack, so we own one ---- */
  const HIST = { stack: [], idx: -1, lock: false, last: 0 };
  const HIST_LIMIT = 300;
  /* ---- multi-document workspace ---- */
  let docs = [], activeDoc = 0;
  /* ---- code snippets: abbreviation -> template ($0 = final caret) ---- */
  const SNIPPETS = {
    'fn': 'fn ${1:name}(${2}) {\n    $0\n}',
    'main': 'fn main() {\n    $0\n}',
    'for': 'for ${1:i} in ${2:0}..${3:n} {\n    $0\n}',
    'if': 'if ${1:cond} {\n    $0\n}',
    'set': 'set ${1:key} ${2:value}',
    'out': '${1:expr} -> out',
  };

  const KW = new Set(), BUILTIN = new Set(), TYPES = new Set(), SETTINGS = new Set();
  const START_HINT = '运行 because.exe ui 启动服务';
  const CLOSE = { '(': ')', '[': ']', '{': '}', '"': '"', "'": "'", '`': '`' };

  /* ---------------- utilities ---------------- */
  const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const store = (k, v) => { try { localStorage.setItem(k, v); } catch (e) {} };
  const load = k => { try { return localStorage.getItem(k); } catch (e) { return null; } };

  function toast(msg, kind) {
    const box = $('toasts'), el = document.createElement('div');
    el.className = 'toast ' + (kind || '');
    el.setAttribute('data-slot', 'toast');
    const ico = { ok: 'circle-check', err: 'circle-x', warn: 'triangle-alert' }[kind] || 'info';
    el.innerHTML = `<span class="tico"><svg class="icon"><use href="#i-${ico}"></use></svg></span><span>${esc(msg)}</span>`;
    box.appendChild(el);
    setTimeout(() => { el.classList.add('leaving'); setTimeout(() => el.remove(), 220); }, 2600);
  }

  /* ---------------- trigger-based hints (minimal UI) ----------------
     Hints are never permanent: they appear on pointer hover (short delay)
     or immediately on mouse-down, and vanish on leave / after a while.   */
  let tipTimer = 0, tipHideTimer = 0, tipAnchor = null;
  function showTip(anchor) {
    const el = $('tip'), text = anchor && anchor.getAttribute('data-tip');
    if (!text) return;
    el.textContent = text;
    el.hidden = false;
    const r = anchor.getBoundingClientRect(), w = el.offsetWidth, h = el.offsetHeight;
    let left = r.left + r.width / 2 - w / 2;
    left = Math.max(8, Math.min(left, window.innerWidth - w - 8));
    let top = r.bottom + 9;
    if (top + h > window.innerHeight - 8) top = r.top - h - 9;
    el.style.left = left + 'px';
    el.style.top = Math.max(8, top) + 'px';
    tipAnchor = anchor;
    clearTimeout(tipHideTimer);
    tipHideTimer = setTimeout(hideTip, 2400);
  }
  function hideTip() {
    $('tip').hidden = true; tipAnchor = null;
    clearTimeout(tipTimer); clearTimeout(tipHideTimer);
  }
  function tipOf(node) {
    return node && node.closest ? node.closest('[data-tip]') : null;
  }
  function bindTips() {
    document.addEventListener('mouseover', e => {
      const el = tipOf(e.target);
      clearTimeout(tipTimer);
      if (!el) { if (tipAnchor) hideTip(); return; }
      if (el === tipAnchor) return;
      tipTimer = setTimeout(() => showTip(el), 420);
    });
    document.addEventListener('mousedown', e => {
      const el = tipOf(e.target);
      clearTimeout(tipTimer);
      if (el) showTip(el); else if (tipAnchor) hideTip();
    }, true);
    document.addEventListener('mouseout', e => {
      if (tipAnchor && tipOf(e.target) === tipAnchor && tipOf(e.relatedTarget) !== tipAnchor) hideTip();
    });
    document.addEventListener('keydown', hideTip, true);
    document.addEventListener('scroll', hideTip, true);
    window.addEventListener('blur', hideTip);
  }

  /* ---------------- history (undo / redo) ---------------- */
  function histSnap() {
    return { v: ta.value, s: ta.selectionStart, e: ta.selectionEnd };
  }
  function histReset() {
    HIST.stack = [histSnap()]; HIST.idx = 0; HIST.last = Date.now();
  }
  function histPush(force) {
    if (HIST.lock) return;
    const now = Date.now();
    const top = HIST.stack[HIST.idx];
    if (top && top.v === ta.value) { top.s = ta.selectionStart; top.e = ta.selectionEnd; return; }
    // Coalesce rapid typing into one step, but never merge an explicit edit.
    if (!force && HIST.idx > 0 && now - HIST.last < 500 && top) {
      HIST.stack[HIST.idx] = histSnap(); HIST.last = now; return;
    }
    HIST.stack = HIST.stack.slice(0, HIST.idx + 1);
    HIST.stack.push(histSnap()); HIST.idx = HIST.stack.length - 1; HIST.last = now;
    if (HIST.stack.length > HIST_LIMIT) { HIST.stack.shift(); HIST.idx--; }
  }
  function histRestore(snap) {
    HIST.lock = true;
    ta.value = snap.v;
    ta.setSelectionRange(Math.min(snap.s, snap.v.length), Math.min(snap.e, snap.v.length));
    HIST.lock = false;
    markDirty(); refresh(); scheduleCheck(); updateWordHighlight();
  }
  function undo() {
    if (HIST.idx <= 0) return;
    HIST.idx--; histRestore(HIST.stack[HIST.idx]);
  }
  function redo() {
    if (HIST.idx >= HIST.stack.length - 1) return;
    HIST.idx++; histRestore(HIST.stack[HIST.idx]);
  }
  /* Single editing gateway: every programmatic edit goes through here so the
     undo stack stays coherent. `selA`/`selB` set the final caret. */
  function applyEdit(text, a, b, mode, selA, selB) {
    HIST.lock = true;
    ta.setRangeText(text, a, b, mode || 'end');
    if (selA !== undefined) ta.setSelectionRange(selA, selB === undefined ? selA : selB);
    HIST.lock = false;
    histPush(true); refresh(); scheduleCheck(); markDirty(); updateWordHighlight();
  }

  function measureCh(cs) {
    const s = document.createElement('span');
    s.style.cssText = `position:absolute;visibility:hidden;white-space:pre;font:${cs.font};letter-spacing:${cs.letterSpacing};`;
    s.textContent = 'M'.repeat(20);
    document.body.appendChild(s);
    const w = s.offsetWidth / 20;
    s.remove();
    return w || 8.1;
  }
  function metrics() {
    const cs = getComputedStyle(ta);
    LINE_H = parseFloat(cs.lineHeight) || 22;
    PAD_TOP = parseFloat(cs.paddingTop) || 22;
    PAD_LEFT = parseFloat(cs.paddingLeft) || 22;
    CH = measureCh(cs);
    document.documentElement.style.setProperty('--ch', CH.toFixed(3) + 'px');
  }
  function setFont(px) {
    fontPx = Math.max(10.5, Math.min(20, px));
    zoom = Math.round(fontPx / 13.5 * 100);
    document.documentElement.style.setProperty('--code-size', fontPx.toFixed(1) + 'px');
    document.documentElement.style.setProperty('--line-h', (fontPx * 1.63).toFixed(1) + 'px');
    $('fb-zoom').textContent = zoom + '%';
    $('st-zoom').textContent = zoom + '%';
    store('bc-font', String(fontPx));
    metrics(); refresh();
  }

  /* The page can be served by Because itself, opened as a plain file, or shown
     inside another local preview. Find the compiler service on any of the
     ports `because.exe ui` may have picked, then talk to it with CORS. */
  function candidates() {
    const q = new URLSearchParams(location.search).get('api');
    if (q) return [q.replace(/\/+$/, '')];
    const saved = load('bc-api');
    const rest = [];
    for (let p = 7788; p < 7800; p++) rest.push('http://127.0.0.1:' + p);
    if (saved) return [saved.replace(/\/+$/, '')].concat(rest);
    if (/^https?:$/.test(location.protocol)) return [''].concat(rest);
    return rest;
  }
  async function ping(base) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), 1500);
    try {
      const r = await fetch(base + '/api/ping', { signal: ctl.signal });
      if (!r.ok) throw new Error('bad status');
      const j = await r.json();
      if (!j || !j.editor) throw new Error('not because');
      return base;
    } finally { clearTimeout(timer); }
  }
  async function discover() {
    try { return await Promise.any(candidates().map(ping)); }
    catch (e) { return null; }
  }
  function markOnline() {
    online = true;
    $('conn-banner').hidden = true;
    $('st-state').textContent = '就绪';
    $('dot').className = 'dot';
  }
  function markOffline() {
    online = false; API_BASE = null;
    $('conn-banner').hidden = false;
    $('conn-msg').textContent = '未连接编译器服务';
    $('st-state').textContent = '服务未连接';
    $('dot').className = 'dot bad';
    if (!retryTimer) {
      retryTimer = setInterval(async () => {
        if (await connect()) {
          clearInterval(retryTimer); retryTimer = null;
          await bootMetadata(); doCheck(true);
        }
      }, 3000);
    }
  }
  async function connect() {
    const wasOffline = !online;
    const base = await discover();
    if (base === null) { markOffline(); return false; }
    API_BASE = base;
    if (base) store('bc-api', base);
    if (retryTimer) { clearInterval(retryTimer); retryTimer = null; }
    markOnline();
    if (wasOffline && booted) toast('已连接编译器服务', 'ok');
    return true;
  }
  async function api(path, body) {
    if (!online || API_BASE === null) throw new Error('未连接编译器服务 — ' + START_HINT);
    const opt = body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {};
    let r;
    try { r = await fetch(API_BASE + path, opt); }
    catch (e) {
      markOffline();
      throw new Error('连不上编译器服务（' + (e.message || '网络错误') + '）— ' + START_HINT);
    }
    if (!r.ok) throw new Error('HTTP ' + r.status);
    return r.json();
  }
  const caret = () => ta.selectionStart;
  function posOf(pos) {
    const before = ta.value.slice(0, pos);
    const parts = before.split('\n');
    return { line: parts.length, col: parts[parts.length - 1].length + 1 };
  }
  function lineStart(line) {
    const lines = ta.value.split('\n');
    let n = 0;
    for (let i = 0; i < line - 1; i++) n += lines[i].length + 1;
    return n;
  }
  function setBusy(v) {
    busy = v;
    $('dot').className = 'dot' + (v ? ' busy' : (diagnostics.length ? ' bad' : ''));
    $('st-state').textContent = v ? '编译中…' : (diagnostics.length ? diagnostics.length + ' 个问题' : '就绪');
    $('btn-run').classList.toggle('loading', v);
    $('btn-run').disabled = v;
  }

  /* ---------------- syntax highlight ---------------- */
  const TOKEN = /(\/\/[^\n]*|#[^\n]*|\/\*[\s\S]*?\*\/)|([fF]?"(?:\\.|[^"\\])*"|[fF]?'(?:\\.|[^'\\])*'|`[^`]*`)|(@[A-Za-z_\u4e00-\u9fa5][\w\u4e00-\u9fa5]*)|(0[xXbBoO][0-9a-fA-F_]+|[\d_]+(?:\.\d+)?)|(->|=>|::|\.\.=|\.\.|[=+\-*/%<>!&|^~?:;,.(){}[\]]+)|([A-Za-z_\u4e00-\u9fa5][\w\u4e00-\u9fa5]*)|(\s+)|([\s\S])/g;

  function highlight(code) {
    let out = '', m, afterSet = false, afterFn = false;
    TOKEN.lastIndex = 0;
    while ((m = TOKEN.exec(code))) {
      let cls = '';
      if (m[1]) cls = 't-comment';
      else if (m[2]) cls = 't-string';
      else if (m[3]) cls = 't-meta';
      else if (m[4]) cls = 't-number';
      else if (m[5]) cls = 't-op';
      else if (m[6]) {
        const w = m[6];
        if (afterFn) { cls = 't-fn'; afterFn = false; }
        else if (afterSet) { cls = 't-setting'; afterSet = false; }
        else if (KW.has(w)) cls = 't-keyword';
        else if (BUILTIN.has(w)) cls = 't-builtin';
        else if (TYPES.has(w)) cls = 't-type';
        else cls = 't-ident';
        if (w === 'set' || w === 'sit') afterSet = true;
        if (w === 'fn' || w === 'def' || w === 'func') afterFn = true;
      }
      if (m[7] || m[8]) { out += esc(m[0]); continue; }
      out += `<span class="${cls}">${esc(m[0])}</span>`;
    }
    return out + '\n';
  }

  function renderGutter() {
    // Keep folds in sync with the exact text being rendered, independent of
    // requestAnimationFrame timing (background tabs may throttle RAF).
    if (symCache.v !== ta.value) computeFolds();
    const n = ta.value.split('\n').length;
    const p = posOf(caret()).line;
    const dg = new Map();
    diagnostics.forEach(d => {
      const cur = dg.get(d.line);
      if (!cur || (cur !== 'err' && d.severity === 'error')) dg.set(d.line, d.severity === 'error' ? 'err' : 'warn');
    });
    let s = '';
    for (let i = 1; i <= n; i++) {
      const cls = dg.get(i) || (i === p ? 'cur' : '');
      const fr = foldRanges.find(f => f.start === i);
      const arrow = fr ? `<span class="fold-arrow ${folded.has(i) ? 'closed' : ''}" data-fold="${i}" data-tip="折叠 / 展开">${folded.has(i) ? '▸' : '▾'}</span>` : '';
      s += `<div class="gline ${cls}">${arrow}${i}</div>`;
    }
    gutter.innerHTML = s;
    gutter.querySelectorAll('.fold-arrow').forEach(el => {
      el.addEventListener('click', e => { e.stopPropagation(); toggleFold(+el.dataset.fold); });
    });
    gutter.style.transform = `translateY(${-ta.scrollTop}px)`;
  }

  function findMatches(q) {
    if (!q) return [];
    const v = findCase ? ta.value : ta.value.toLowerCase();
    const needle = findCase ? q : q.toLowerCase(), out = [];
    let i = 0;
    while ((i = v.indexOf(needle, i)) !== -1) { out.push(i); i += Math.max(1, needle.length); if (out.length > 400) break; }
    return out;
  }
  function updateFind() {
    findQ = $('find-input').value;
    matches = findMatches(findQ);
    findIdx = 0;
    $('find-count').textContent = matches.length ? `1 / ${matches.length}` : '0 / 0';
    renderMarks();  // immediate highlight, don't wait on throttled RAF
  }
  function doReplace(one) {
    if (!findQ) { toast('先输入查找内容', 'warn'); return; }
    matches = findMatches(findQ);
    if (!matches.length) { toast('没有可替换的内容', 'warn'); return; }
    const repl = $('replace-input').value;
    if (one) {
      const at = matches[findIdx] !== undefined ? matches[findIdx] : matches[0];
      applyEdit(repl, at, at + findQ.length, 'end', at + repl.length, at + repl.length);
      matches = findMatches(findQ);
      findIdx = Math.min(findIdx, Math.max(0, matches.length - 1));
      $('find-count').textContent = matches.length ? `${findIdx + 1} / ${matches.length}` : '0 / 0';
      toast('已替换 1 处', 'ok');
    } else {
      // Replace from the end so earlier offsets stay valid.
      const v = ta.value, count = matches.length;
      let out = v;
      for (let i = count - 1; i >= 0; i--) {
        const at = matches[i];
        out = out.slice(0, at) + repl + out.slice(at + findQ.length);
      }
      const caretPos = Math.min(ta.selectionStart, out.length);
      applyEdit(out, 0, v.length, 'end', caretPos, caretPos);
      matches = [];
      $('find-count').textContent = '0 / 0';
      toast(`已替换 ${count} 处`, 'ok');
    }
    refresh();
  }
  function toggleReplace() {
    const row = $('replace-row');
    row.hidden = !row.hidden;
    if (!row.hidden) { $('replace-input').focus(); }
  }
  function gotoFind(step) {
    if (!matches.length) return;
    findIdx = (findIdx + step + matches.length) % matches.length;
    const m = matches[findIdx];
    ta.focus(); ta.setSelectionRange(m, m + findQ.length);
    const p = posOf(m);
    ta.scrollTop = Math.max(0, PAD_TOP + (p.line - 4) * LINE_H);
    $('find-count').textContent = `${findIdx + 1} / ${matches.length}`;
    renderMarks();
  }
  function bracketMarks() {
    const v = ta.value, p = caret();
    const pairs = { ')': '(', ']': '[', '}': '{' };
    let ch = v[p - 1], open = null, at = p - 1;
    if (pairs[ch]) { open = pairs[ch]; }
    else if (CLOSE[ch] && ch !== '"' && ch !== "'" && ch !== '`') { open = ch; at = p; }
    if (!open) return '';
    let target = -1;
    if (pairs[v[p - 1]]) {
      let depth = 0;
      for (let i = p - 1; i >= 0; i--) {
        if (v[i] === v[p - 1]) depth++;
        else if (v[i] === open) { depth--; if (!depth) { target = i; break; } }
      }
    } else {
      let depth = 0;
      for (let i = at; i < v.length; i++) {
        if (v[i] === open) depth++;
        else if (v[i] === CLOSE[open]) { depth--; if (!depth) { target = i; break; } }
      }
      at = p - 1 < 0 ? p : p;
    }
    if (target < 0) return '';
    const box = i => {
      const q = posOf(i);
      return `<div class="bracket" style="top:${PAD_TOP + (q.line - 1) * LINE_H - ta.scrollTop}px;left:${PAD_LEFT + (q.col - 1) * CH - ta.scrollLeft}px;width:${CH}px"></div>`;
    };
    return box(at) + box(target);
  }
  function computeFolds() {
    const lines = ta.value.split('\n');
    const stack = [];
    const ranges = [];
    lines.forEach((raw, i) => {
      const code = raw.replace(/\/\/.*$/, '').replace(/#.*$/, '');
      for (const ch of code) {
        if (ch === '{') stack.push(i + 1);
        else if (ch === '}') {
          const start = stack.pop();
          if (start && i + 1 > start + 1) ranges.push({ start, end: i + 1 });
        }
      }
    });
    foldRanges = ranges;
  }
  function toggleFold(line) {
    if (folded.has(line)) folded.delete(line); else folded.add(line);
    refreshNow();  // immediate: folding is an interactive toggle, don't wait on RAF
  }
  function updateWordHighlight() {
    const v = ta.value, p = caret();
    // Only highlight when the caret sits on an identifier (no selection).
    if (ta.selectionStart !== ta.selectionEnd) { curWord = ''; wordHits = []; return; }
    const before = v[p - 1] || '', after = v[p] || '';
    const idChar = c => /[A-Za-z0-9_\u4e00-\u9fa5]/.test(c || '');
    if (!idChar(before) && !idChar(after)) { curWord = ''; wordHits = []; return; }
    let a = p, b = p;
    while (a > 0 && idChar(v[a - 1])) a--;
    while (b < v.length && idChar(v[b])) b++;
    const w = v.slice(a, b);
    if (!w || w.length < 2) { curWord = ''; wordHits = []; return; }
    if (w === curWord && wordHits.length) return;
    curWord = w;
    const re = new RegExp('(?<![A-Za-z0-9_\\u4e00-\\u9fa5])' + w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '(?![A-Za-z0-9_\\u4e00-\\u9fa5])', 'g');
    wordHits = [];
    let m;
    while ((m = re.exec(v)) !== null && wordHits.length < 500) { wordHits.push(m.index); re.lastIndex = m.index + w.length; }
  }
  function renderMarks() {
    let s = '';
    const cur = posOf(caret()).line;
    // Same-word occurrences (subtle outline), skip while find bar is active.
    if (curWord && $('findbar').hidden) wordHits.forEach(i => {
      const q = posOf(i);
      s += `<div class="wordmark" style="top:${PAD_TOP + (q.line - 1) * LINE_H - ta.scrollTop}px;left:${PAD_LEFT + (q.col - 1) * CH - ta.scrollLeft}px;width:${CH * curWord.length}px;height:${LINE_H}px"></div>`;
    });
    s += `<div class="mark curline" style="top:${PAD_TOP + (cur - 1) * LINE_H - ta.scrollTop}px"></div>`;
    diagnostics.forEach(d => {
      if (d.line > 0) {
        const top = PAD_TOP + (d.line - 1) * LINE_H - ta.scrollTop;
        s += `<div class="mark ${d.severity === 'warning' ? 'warn' : 'err'}" style="top:${top}px"></div>`;
      }
    });
    if (findQ) matches.forEach((m, k) => {
      const p = posOf(m);
      s += `<div class="findmark ${k === findIdx ? 'cur' : ''}" style="top:${PAD_TOP + (p.line - 1) * LINE_H - ta.scrollTop}px;left:${PAD_LEFT + (p.col - 1) * CH - ta.scrollLeft}px;width:${CH * findQ.length}px;height:${LINE_H}px"></div>`;
    });
    s += bracketMarks();
    marks.innerHTML = s;
    // Folded block covers live in a layer above the textarea (text stays intact).
    const fl = $('fold-layer');
    let fs = '';
    folded.forEach(start => {
      const fr = foldRanges.find(f => f.start === start);
      if (!fr) return;
      const top = PAD_TOP + (fr.start) * LINE_H - ta.scrollTop;
      const height = Math.max(0, (fr.end - fr.start - 1) * LINE_H);
      if (height > 0 && top < ta.clientHeight && top + height > 0) {
        fs += `<div class="fold-cover" style="top:${top}px;height:${height}px" data-fold="${start}">
                <span>⋯ ${fr.end - fr.start - 1} 行</span></div>`;
      }
    });
    fl.innerHTML = fs;
    fl.querySelectorAll('.fold-cover').forEach(el => {
      el.addEventListener('click', e => { e.stopPropagation(); toggleFold(+el.dataset.fold); });
    });
  }

  function refresh() {
    if (raf) return;
    raf = requestAnimationFrame(() => { raf = 0; refreshNow(); });
  }
  function refreshNow() {
    if (symCache.v !== ta.value) computeFolds();
    hlCode.innerHTML = ta.value.length > 200000 ? esc(ta.value) : highlight(ta.value);
    hl.scrollTop = ta.scrollTop; hl.scrollLeft = ta.scrollLeft;
    renderGutter(); renderMarks();
    const p = posOf(caret());
    $('st-pos').textContent = `Ln ${p.line}, Col ${p.col}`;
    const n = ta.value.split('\n').length;
    $('st-lines').textContent = n + ' 行';
    $('fb-lines').textContent = n + ' 行';
    if ($('crumb-file')) updateCrumb();
  }

  /* ---------------- panel ---------------- */
  function setTab(name) {
    document.querySelectorAll('.tab').forEach(t => {
      const on = t.dataset.tab === name;
      t.classList.toggle('active', on);
      t.dataset.state = on ? 'active' : 'inactive';
    });
    document.querySelectorAll('.tab-view').forEach(v => {
      const on = v.id === 'view-' + name;
      v.classList.toggle('active', on);
      v.dataset.state = on ? 'active' : 'inactive';
    });
  }
  const WELCOME = `<div class="welcome" data-slot="card">
    <div class="welcome-hd"><div class="welcome-mark"><svg class="icon"><use href="#i-zap"></use></svg></div>
      <div class="welcome-title">写点代码，然后运行它</div></div>
  </div>`;
  function out(html) { $('view-output').innerHTML = html || WELCOME; }
  function appendOut(text, cls) {
    const w = $('view-output').querySelector('.welcome');
    if (w) w.remove();
    const div = document.createElement('div');
    div.className = 'out-line ' + (cls || '');
    div.textContent = text;
    $('view-output').appendChild(div);
    const body = document.querySelector('.panel-body');
    if ($('view-output').classList.contains('active')) body.scrollTop = body.scrollHeight;
  }
  function renderDiagnostics(ds) {
    diagnostics = ds || [];
    badge.textContent = diagnostics.length;
    badge.classList.toggle('has', diagnostics.length > 0);
    $('st-state').textContent = busy ? '编译中…' : (diagnostics.length ? diagnostics.length + ' 个问题' : '就绪');
    $('dot').className = 'dot' + (busy ? ' busy' : (diagnostics.length ? ' bad' : ''));
    const errs = diagnostics.filter(d => d.severity === 'error').length;
    const warns = diagnostics.length - errs;
    let html = `<div class="prob-toolbar" data-slot="toggle-group">
      <button class="pfilter ${probFilter === 'all' ? 'active' : ''}" data-slot="toggle-group-item" data-filter="all">全部 ${diagnostics.length}</button>
      <button class="pfilter ${probFilter === 'error' ? 'active' : ''}" data-slot="toggle-group-item" data-filter="error">错误 ${errs}</button>
      <button class="pfilter ${probFilter === 'warning' ? 'active' : ''}" data-slot="toggle-group-item" data-filter="warning">警告 ${warns}</button>
      <span class="prob-sum">点击卡片跳转到对应行</span></div>`;
    const shown = diagnostics.map((d, i) => ({ d, i }))
      .filter(x => probFilter === 'all' || x.d.severity === probFilter);
    const goodIco = '<svg class="icon"><use href="#i-circle-check"></use></svg>';
    if (!diagnostics.length) html += `<div class="all-good">${goodIco} 没有发现问题 · 代码可以编译</div>`;
    else if (!shown.length) html += `<div class="all-good">${goodIco} 该分类下没有问题</div>`;
    else html += shown.map(({ d, i }) => {
      const caretHtml = d.frame ? ' '.repeat(Math.max(0, d.col - 1)) +
        '<span class="diag-caret">' + '^'.repeat(Math.max(1, (d.endcol || d.col + 1) - d.col)) + '</span>' : '';
      return `<div class="diag ${d.severity}" data-i="${i}">
        <div class="diag-head">
          <span class="diag-sev">${esc(d.severity)}</span>
          <span class="diag-code">${esc(d.code)}</span>
          <span class="diag-loc">${esc(d.filename || fileName)}:${d.line}:${d.col}</span>
        </div>
        <div class="diag-msg">${esc(d.message)}</div>
        ${d.frame ? `<div class="diag-frame">${esc(d.frame)}\n${caretHtml}</div>` : ''}
        ${d.hint ? `<div class="diag-hint">${esc(d.hint)}</div>` : ''}
      </div>`;
    }).join('');
    $('view-problems').innerHTML = html;
    $('view-problems').querySelectorAll('.diag').forEach(el => el.addEventListener('click', () => {
      const d = diagnostics[+el.dataset.i];
      jumpTo(d.line, d.col);
    }));
    $('view-problems').querySelectorAll('.pfilter').forEach(el => el.addEventListener('click', () => {
      probFilter = el.dataset.filter; renderDiagnostics(diagnostics);
    }));
    renderGutter();
    renderMarks();
  }
  function jumpTo(line, col) {
    const p = lineStart(line) + Math.max(0, col - 1);
    ta.focus(); ta.setSelectionRange(p, p);
    ta.scrollTop = Math.max(0, (line - 4) * LINE_H);
    refresh();
  }
  function cHighlight(src) {
    return esc(src).replace(/(\/\/[^\n]*|\/\*.*?\*\/)|("(?:\\.|[^"\\])*")|(\b(?:int|void|return|if|else|for|while|typedef|struct|double|float|char|size_t|int64_t|uint64_t|const|static|include|define)\b)|(\b\d+(?:\.\d+)?\b)|(\bbf_\w+|\bbc_\w+\b)/g,
      (m, a, b, c, d, f) => a ? `<span class="c-c">${a}</span>`
        : b ? `<span class="c-s">${b}</span>`
        : c ? `<span class="c-k">${c}</span>`
        : d ? `<span class="c-n">${d}</span>`
        : f ? `<span class="c-f">${f}</span>` : m);
  }
  function renderC(code) {
    $('c-code').innerHTML = cHighlight(code || '');
    const n = (code || '').split('\n').length;
    $('c-lines').textContent = Array.from({ length: n }, (_, i) => i + 1).join('\n');
  }

  /* ---------------- actions ---------------- */
  async function ensureOnline() {
    if (online) return true;
    if (await connect()) { await bootMetadata(); return true; }
    return false;
  }
  async function doCheck(quiet) {
    if (!online) { if (!quiet) appendOut('未连接编译器服务 — ' + START_HINT, 'err'); return null; }
    try {
      const r = await api('/api/check', { code: ta.value, filename: fileName });
      renderDiagnostics(r.diagnostics);
      if (r.mode) $('st-mode').textContent = 'mode: ' + r.mode;
      if (r.c) renderC(r.c);
      if (!quiet && !r.diagnostics.length) appendOut('检查通过', 'ok');
      return r;
    } catch (e) { if (!quiet) appendOut('错误：' + e.message, 'err'); return null; }
  }
  async function doRun() {
    if (busy) return;
    setTab('output');
    if (!await ensureOnline()) { appendOut('未连接编译器服务 — ' + START_HINT, 'err'); return; }
    setBusy(true);
    out('');
    appendOut('$ because run ' + fileName, 'cmd');
    try {
      const r = await api('/api/run', { code: ta.value, filename: fileName });
      renderDiagnostics(r.diagnostics);
      if (r.c) renderC(r.c);
      if (r.mode) $('st-mode').textContent = 'mode: ' + r.mode;
      (r.stdout || '').split('\n').forEach(l => appendOut(l));
      if (r.stderr) r.stderr.split('\n').forEach(l => appendOut(l, 'err'));
      if (r.note) appendOut(r.note, 'note');
      if (r.diagnostics.length) appendOut('编译失败，见「问题」面板', 'err');
      else appendOut(`完成  ${r.elapsed || 0} ms`, 'ok');
      $('st-time').textContent = (r.elapsed || 0).toFixed(0) + ' ms';
      runHistory.unshift({ name: fileName, time: new Date().toLocaleTimeString(),
        elapsed: Math.round(r.elapsed || 0), ok: !r.diagnostics.length,
        lines: r.stdout || '' });
      if (runHistory.length > 30) runHistory.pop();
    } catch (e) { appendOut('错误：' + e.message, 'err'); }
    setBusy(false);
  }
  function showRunHistory() {
    setTab('output');
    if (!runHistory.length) { out('<div class="welcome"><div class="welcome-title">还没有运行记录</div></div>'); return; }
    let html = '<div class="welcome"><div class="welcome-title">运行历史</div>';
    runHistory.forEach((h, i) => {
      html += `<div class="hist-item" data-i="${i}"><span class="hist-dot ${h.ok ? 'ok' : 'err'}"></span>
        <span class="hist-time">${esc(h.time)}</span><span class="hist-name">${esc(h.name)}</span>
        <span class="hist-elapsed">${h.elapsed} ms</span></div>`;
    });
    html += '</div>';
    out(html);
    $('view-output').querySelectorAll('.hist-item').forEach(el => el.addEventListener('click', () => {
      const h = runHistory[+el.dataset.i];
      out(''); appendOut('$ because run ' + h.name + '  [' + h.time + ']', 'cmd');
      (h.lines || '').split('\n').forEach(l => appendOut(l));
      appendOut('— 历史记录，' + h.elapsed + ' ms —', 'note');
    }));
  }
  async function doEmit() {
    setTab('c');
    if (!await ensureOnline()) { renderC('// 未连接编译器服务 — ' + START_HINT); return; }
    try {
      const r = await api('/api/emit', { code: ta.value, filename: fileName });
      renderC(r.c || '// 有错误，暂无生成的 C');
      renderDiagnostics(r.diagnostics);
    } catch (e) { renderC('// ' + e.message); }
  }

  /* ---------------- Tab completion ---------------- */
  function caretXY() {
    const pos = caret();
    const div = document.createElement('div');
    const cs = getComputedStyle(ta);
    ['fontFamily','fontSize','fontWeight','lineHeight','letterSpacing','paddingTop','paddingLeft','tabSize'].forEach(k => div.style[k] = cs[k]);
    div.style.position = 'absolute'; div.style.visibility = 'hidden';
    div.style.whiteSpace = 'pre'; div.style.width = ta.clientWidth + 'px';
    div.textContent = ta.value.slice(0, pos);
    const span = document.createElement('span'); span.textContent = '\u200b';
    div.appendChild(span); document.body.appendChild(div);
    const x = span.offsetLeft - ta.scrollLeft;
    const y = span.offsetTop - ta.scrollTop + LINE_H + 4;
    div.remove();
    return { x, y };
  }
  function showPopup(list) {
    items = list; sel = 0;
    if (!items.length) { hidePopup(); return false; }
    const a = caretXY();
    popup.style.left = Math.max(8, Math.min(a.x, $('code-area').clientWidth - 246)) + 'px';
    popup.style.top = a.y + 'px';
    popup.hidden = false;
    drawPopup();
    return true;
  }
  function drawPopup() {
    popup.innerHTML = items.map((it, i) => `<div class="citem ${i === sel ? 'sel' : ''}" data-i="${i}">
        <span class="ckind ${it.kind}"></span>
        <span class="clabel">${esc(it.label)}</span>
        <span class="cdetail">${esc(['setting', 'value', 'assoc', 'causal'].includes(it.kind) ? (it.detail || it.kind) : it.kind)}</span>
      </div>`).join('');
    popup.querySelectorAll('.citem').forEach(el => {
      el.addEventListener('mousedown', e => { e.preventDefault(); sel = +el.dataset.i; accept(); });
    });
    const cur = popup.querySelector('.citem.sel');
    if (cur) cur.scrollIntoView({ block: 'nearest' });
  }
  function hidePopup() { popup.hidden = true; items = []; }
  function accept() {
    const it = items[sel]; if (!it) return;
    const p = caret();
    if (it.whole) {
      // pocoment association: replace the whole signature line with the
      // complete statement the compiler associated it to.
      const L = lineBounds(p);
      const indent = (L.text.match(/^[ \t]*/) || [''])[0];
      applyEdit(indent + it.insert, L.a, L.b, 'end');
    } else {
      const from = lineStart(it.line) + it.start;
      applyEdit(it.insert, from, p, 'end');
      hidePopup();
    }
    if (it.whole) hidePopup();
  }
  async function requestComplete() {
    const p = posOf(caret());
    try {
      const r = await api('/api/complete', { code: ta.value, line: p.line, col: p.col });
      showPopup(r.items || []);
    } catch (e) { hidePopup(); }
  }

  /* ---------------- snippets & smart selection ---------------- */
  function trySnippet() {
    const p = caret(), v = ta.value;
    const a = p, before = v.slice(0, p);
    const m = before.match(/([A-Za-z_][\w]*)$/);
    if (!m) return false;
    const word = m[1], tpl = SNIPPETS[word];
    if (!tpl) return false;
    // Only expand at line start (ignoring indentation) to avoid hijacking typing.
    const ls = v.lastIndexOf('\n', p - 1) + 1;
    if (v.slice(ls, a - word.length).trim() !== '') return false;
    const from = a - word.length;
    // Build a template with ${n:default} placeholders tracked as tab stops.
    const stops = [];
    const body = tpl.replace(/\$\{(\d+):([^}]*)\}/g, (_, n, def) => {
      stops.push({ n: +n, def });
      return def;
    }).replace(/\$0/g, '\u0000');
    const caretZero = body.indexOf('\u0000');
    const final = body.replace(/\u0000/g, '');
    applyEdit(final, from, p, 'end');
    // Place caret at the first placeholder's end for quick typing.
    if (stops.length) {
      const firstStop = stops.slice().sort((x, y) => x.n - y.n)[0];
      const idx = final.indexOf(firstStop.def);
      if (idx >= 0) ta.setSelectionRange(from + idx, from + idx + firstStop.def.length);
    } else if (caretZero >= 0) {
      ta.setSelectionRange(from + caretZero, from + caretZero);
    }
    refresh(); hidePopup();
    return true;
  }
  function selectNextMatch() {
    const p = caret(), v = ta.value;
    const m = v.slice(0, p).match(/([A-Za-z_\u4e00-\u9fa5][\w\u4e00-\u9fa5]*)$/);
    if (!m) return;
    const w = m[1];
    const re = new RegExp('\\b' + w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '\\b', 'g');
    let match;
    while ((match = re.exec(v)) !== null) {
      if (match.index >= p) { ta.focus(); ta.setSelectionRange(match.index, match.index + w.length); refresh(); return; }
    }
    re.lastIndex = 0;
    if ((match = re.exec(v)) !== null) { ta.setSelectionRange(match.index, match.index + w.length); refresh(); }
  }

  /* ---------------- editing helpers ---------------- */
  function markDirty() {
    const d = active(); if (d) d.dirty = true;
    const dot = $('ft-dot'); if (dot) dot.classList.add('dirty');
    persistDocs();
  }
  function scheduleCheck() {
    clearTimeout(checkTimer);
    checkTimer = setTimeout(() => doCheck(true), 450);
  }
  function lineBounds(pos) {
    const v = ta.value;
    let a = v.lastIndexOf('\n', pos - 1) + 1;
    let b = v.indexOf('\n', pos); if (b < 0) b = v.length;
    return { a, b, text: v.slice(a, b) };
  }
  function replaceRange(a, b, text, selA, selB) {
    applyEdit(text, a, b, 'select', selA, selB);
  }
  function indentSelection(back) {
    const a = ta.selectionStart, b = ta.selectionEnd, v = ta.value;
    const la = v.lastIndexOf('\n', a - 1) + 1;
    let lb = v.indexOf('\n', b); if (lb < 0) lb = v.length;
    const block = v.slice(la, lb);
    const lines = block.split('\n').map(l => back ? l.replace(/^ {1,4}/, '') : '    ' + l);
    const text = lines.join('\n');
    const diff = text.length - block.length;
    applyEdit(text, la, lb, 'select',
      Math.max(la, a + (back ? -4 : 4)), Math.max(la, b + diff));
  }
  function autoIndentEnter() {
    const p = caret(), v = ta.value, L = lineBounds(p);
    const before = v.slice(L.a, p);
    const indent = (before.match(/^[ \t]*/) || [''])[0];
    const trimmed = before.trimEnd();
    const extra = /[{:]\s*$/.test(trimmed) || /->\s*$/.test(trimmed) ? '    ' : '';
    applyEdit('\n' + indent + extra, ta.selectionStart, ta.selectionEnd, 'end');
  }
  function autoPair(ch) {
    const a = ta.selectionStart, b = ta.selectionEnd;
    const close = CLOSE[ch];
    if (a !== b) {
      applyEdit(ch + ta.value.slice(a, b) + close, a, b, 'select', a + 1, b + 1);
    } else {
      applyEdit(ch + close, a, b, 'end', a + 1, a + 1);
    }
  }
  function toggleComment() {
    const a = ta.selectionStart, b = ta.selectionEnd, v = ta.value;
    const la = v.lastIndexOf('\n', a - 1) + 1;
    let lb = v.indexOf('\n', b); if (lb < 0) lb = v.length;
    const lines = v.slice(la, lb).split('\n');
    const all = lines.filter(l => l.trim()).every(l => /^(\s*)\/\/\s/.test(l));
    const next = lines.map(l => {
      if (!l.trim()) return l;
      return all ? l.replace(/^(\s*)\/\/ ?/, '$1') : l.replace(/^(\s*)/, '$1// ');
    }).join('\n');
    applyEdit(next, la, lb, 'select');
  }
  function duplicateLine() {
    const v = ta.value, L = lineBounds(caret());
    const off = caret() - L.a;
    const p = L.b + 1 + off;
    applyEdit(L.text + '\n' + L.text, L.a, L.b, 'end', p, p);
  }
  function moveLine(dir) {
    const v = ta.value, L = lineBounds(caret());
    let other;
    if (dir < 0) { if (L.a === 0) return; other = lineBounds(L.a - 1); }
    else { if (L.b >= v.length) return; other = lineBounds(L.b + 1); }
    const lo = dir < 0 ? other : L, hi = dir < 0 ? L : other;
    const text = hi.text + '\n' + lo.text;
    const off = caret() - L.a;
    const na = dir < 0 ? lo.a : lo.a + hi.text.length + 1;
    const np = Math.min(na + off, na + lo.text.length);
    applyEdit(text, lo.a, hi.b, 'end', np, np);
  }
  /* ---------------- multi-document workspace ---------------- */
  let docSeq = 1;
  function newDoc(name, content) {
    return { id: docSeq++, name: name || ('untitled-' + docSeq + '.bc'),
             content: content || '', dirty: false, cursor: 0, scroll: 0 };
  }
  function active() { return docs[activeDoc]; }
  function syncDocFromEditor() {
    const d = active(); if (!d) return;
    d.content = ta.value; d.cursor = ta.selectionStart; d.scroll = ta.scrollTop;
  }
  function persistDocs() {
    try {
      const slim = docs.map(d => ({ name: d.name, content: d.content, dirty: d.dirty }));
      store('bc-docs', JSON.stringify({ docs: slim, active: activeDoc }));
    } catch (e) {}
  }
  function renderTabs() {
    const strip = $('tabs-strip');
    strip.innerHTML = docs.map((d, i) => {
      const isActive = i === activeDoc;
      const nm = isActive ? `<span id="ft-name" class="ft-name">${esc(d.name)}</span>` :
                            `<span class="ft-name">${esc(d.name)}</span>`;
      const dot = isActive ? `<span id="ft-dot" class="ft-dot ${d.dirty ? 'dirty' : ''} active-doc"></span>` :
                             `<span class="ft-dot ${d.dirty ? 'dirty' : ''}"></span>`;
      return `<div class="filetab ${isActive ? 'active' : ''}" data-slot="file-tab" data-i="${i}">
        ${dot}${nm}<span class="ft-close" data-close="${i}" data-tip="关闭文件"><svg class="icon sm"><use href="#i-x"></use></svg></span></div>`;
    }).join('');
    strip.querySelectorAll('.filetab').forEach(el => {
      el.addEventListener('click', e => {
        if (e.target.closest('.ft-close')) { closeDoc(+el.dataset.i); return; }
        switchDoc(+el.dataset.i);
      });
    });
    strip.scrollLeft = strip.scrollWidth;
    updateCrumb();
  }
  function updateCrumb() {
    const d = active(); if (!d) return;
    $('crumb-file').textContent = d.name;
    const p = posOf(caret());
    const sym = findSymbolAtLine(p.line);
    $('crumb-symbol').textContent = sym ? sym.name : '';
  }
  function switchDoc(i) {
    if (i < 0 || i >= docs.length || i === activeDoc) return;
    syncDocFromEditor();
    activeDoc = i;
    const d = active();
    HIST.lock = true; ta.value = d.content; HIST.lock = false;
    fileName = d.name;
    histReset();
    $('st-file').textContent = d.name;
    try { ta.setSelectionRange(Math.min(d.cursor, ta.value.length), Math.min(d.cursor, ta.value.length)); } catch (e) {}
    ta.scrollTop = d.scroll;
    renderTabs(); refresh(); updateWordHighlight(); doCheck(true); renderOutline();
    persistDocs();
  }
  function closeDoc(i) {
    if (docs.length === 1) { toast('至少保留一个文件', 'warn'); return; }
    syncDocFromEditor();
    if (docs[i].dirty && !confirm('「' + docs[i].name + '」有未保存的修改，仍要关闭？')) return;
    docs.splice(i, 1);
    if (activeDoc >= docs.length) activeDoc = docs.length - 1;
    else if (i < activeDoc) activeDoc--;
    const d = active();
    HIST.lock = true; ta.value = d.content; HIST.lock = false;
    fileName = d.name; histReset();
    $('st-file').textContent = d.name;
    try { ta.setSelectionRange(Math.min(d.cursor, ta.value.length), Math.min(d.cursor, ta.value.length)); } catch (e) {}
    renderTabs(); refresh(); updateWordHighlight(); renderOutline(); persistDocs();
  }
  function openTab(name, text) {
    syncDocFromEditor();
    docs.push(newDoc(name, text));
    activeDoc = docs.length - 1;
    fileName = name;
    HIST.lock = true; ta.value = text; HIST.lock = false;
    histReset();
    $('st-file').textContent = name;
    renderTabs(); refresh(); updateWordHighlight(); doCheck(true); renderOutline(); persistDocs();
    toast('已打开 ' + name, 'ok');
  }
  function saveFile() {
    const blob = new Blob([ta.value], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob), a = document.createElement('a');
    a.href = url; a.download = fileName; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    active().dirty = false;
    const dot = $('ft-dot'); if (dot) dot.classList.remove('dirty');
    persistDocs();
    toast('已保存 ' + fileName, 'ok');
  }
  function loadText(name, text) {
    // Reuse the active tab when it is an untouched untitled document.
    const d = active();
    if (d && !d.dirty && /^untitled-/.test(d.name) && !d.content.trim()) {
      d.name = name; d.content = text; d.cursor = 0; d.scroll = 0;
      fileName = name;
      HIST.lock = true; ta.value = text; HIST.lock = false;
      histReset(); $('st-file').textContent = name;
      renderTabs(); refresh(); updateWordHighlight(); doCheck(true); renderOutline(); persistDocs();
      toast('已打开 ' + name, 'ok');
    } else {
      openTab(name, text);
    }
  }
  function loadLocalFiles(files) {
    [...files].forEach((f, idx) => {
      const r = new FileReader();
      r.onload = () => {
        if (idx === 0 && docs.length === 1 && !active().dirty && !active().content.trim()) loadText(f.name, String(r.result || ''));
        else openTab(f.name, String(r.result || ''));
      };
      r.readAsText(f);
    });
  }
  function loadLocal(f) { if (f) loadLocalFiles([f]); }

  /* ---------------- symbol outline ---------------- */
  // Because syntax is loose (several block styles, aliases), so a light
  // line-based scan is more robust here than a full parse.
  const SYMBOL_RE = /^\s*(?:fn|function|func|函数)\s+([A-Za-z_\u4e00-\u9fa5][\w\u4e00-\u9fa5]*)\s*\(/i;
  const TYPE_RE = /^\s*(?:type|struct|enum|type\s|类型|结构)\s+([A-Za-z_\u4e00-\u9fa5][\w\u4e00-\u9fa5]*)/i;
  const DEFINE_RE = /^\s*set\s+(?:define|const)\s+([A-Za-z_][\w]*)/i;
  const CONSTJSON_RE = /^\s*set\s+const\s*\{/i;
  let symCache = { v: null, list: [] };
  function parseSymbols(src) {
    if (symCache.v === src) return symCache.list;
    const out = [];
    src.split('\n').forEach((line, i) => {
      const code = line.replace(/\/\/.*$/, '').replace(/#.*$/, '');
      let m = code.match(SYMBOL_RE);
      if (m) { out.push({ kind: 'fn', name: m[1], line: i + 1 }); return; }
      m = code.match(TYPE_RE);
      if (m) { out.push({ kind: 'type', name: m[1], line: i + 1 }); return; }
      m = code.match(DEFINE_RE);
      if (m) { out.push({ kind: 'const', name: m[1], line: i + 1 }); return; }
      if (CONSTJSON_RE.test(code)) {
        const keys = code.match(/"([A-Za-z_][\w]*)"\s*:/g) || [];
        keys.forEach(k => out.push({ kind: 'const', name: k.replace(/["\s:]/g, ''), line: i + 1 }));
      }
    });
    symCache = { v: src, list: out };
    return out;
  }
  function findSymbolAtLine(line) {
    const syms = parseSymbols(ta.value);
    let best = null;
    for (const s of syms) { if (s.line <= line) best = s; else break; }
    return best;
  }
  function renderOutline() {
    const filter = ($('outline-filter') && $('outline-filter').value || '').trim().toLowerCase();
    const syms = parseSymbols(ta.value).filter(s => !filter || s.name.toLowerCase().includes(filter));
    const box = $('outline-list'); if (!box) return;
    const icons = { fn: 'ƒ', type: 'T', const: 'C', set: 'S' };
    if (!syms.length) {
      box.innerHTML = `<div class="outline-empty">${filter ? '没有匹配的符号' : '当前文件没有函数 / 类型 / 常量定义'}</div>`;
      return;
    }
    box.innerHTML = syms.map(s =>
      `<div class="outline-item k-${s.kind}" data-line="${s.line}">
         <span class="okind">${icons[s.kind] || '·'}</span>
         <span class="oname">${esc(s.name)}</span>
         <span class="oline">:${s.line}</span></div>`).join('');
    box.querySelectorAll('.outline-item').forEach(el => el.addEventListener('click', () => {
      gotoLine(+el.dataset.line);
    }));
  }
  function gotoLine(line, col) {
    const lines = ta.value.split('\n');
    const ln = Math.max(1, Math.min(line || 1, lines.length));
    let pos = 0; for (let i = 0; i < ln - 1; i++) pos += lines[i].length + 1;
    pos += Math.max(0, (col || 1) - 1);
    pos = Math.min(pos, ta.value.length);
    ta.focus(); ta.setSelectionRange(pos, pos);
    const target = Math.max(0, PAD_TOP + (ln - 3) * LINE_H);
    ta.scrollTop = Math.max(0, target - ta.clientHeight / 2);
    updateWordHighlight(); refresh();
  }

  /* ---------------- panel layout ---------------- */
  function setCollapsed(v) {
    $('split').classList.toggle('collapsed', v);
    $('btn-panel').classList.toggle('btn-panel-active', v);
    store('bc-panel-collapsed', v ? '1' : '0');
    setTimeout(refresh, 200);
  }
  function bindSplitter() {
    const sp = $('splitter'), split = $('split');
    let startX = 0, startW = 0;
    sp.addEventListener('pointerdown', e => {
      startX = e.clientX; startW = $('panel').getBoundingClientRect().width;
      sp.classList.add('dragging'); split.classList.add('dragging');
      sp.setPointerCapture(e.pointerId); e.preventDefault();
    });
    sp.addEventListener('pointermove', e => {
      if (!sp.classList.contains('dragging')) return;
      const total = split.getBoundingClientRect().width;
      const w = Math.max(240, Math.min(total * 0.72, startW - (e.clientX - startX)));
      split.style.setProperty('--panel-w', w + 'px');
      store('bc-panel-w', Math.round(w) + 'px');
    });
    const end = () => { sp.classList.remove('dragging'); split.classList.remove('dragging'); refresh(); };
    sp.addEventListener('pointerup', end);
    sp.addEventListener('pointercancel', end);
    sp.addEventListener('dblclick', () => {
      split.style.removeProperty('--panel-w');
      store('bc-panel-w', '');
      refresh();
    });
  }
  function bindDrop() {
    const wrap = $('editor-wrap');
    let depth = 0;
    wrap.addEventListener('dragenter', e => { e.preventDefault(); depth++; $('drop-hint').hidden = false; });
    wrap.addEventListener('dragover', e => e.preventDefault());
    wrap.addEventListener('dragleave', () => { if (--depth <= 0) { depth = 0; $('drop-hint').hidden = true; } });
    wrap.addEventListener('drop', e => {
      e.preventDefault(); depth = 0; $('drop-hint').hidden = true;
      loadLocal(e.dataTransfer.files && e.dataTransfer.files[0]);
    });
  }

  /* ---------------- command palette ---------------- */
  const COMMANDS = [
    { icon: 'play', label: '编译并运行', hint: '生成 C → gcc → 执行', keys: ['Ctrl', 'Enter'], run: () => doRun() },
    { icon: 'check', label: '检查代码', hint: '静态检查并刷新问题面板', keys: ['F7'], run: () => { setTab('problems'); doCheck(false); } },
    { icon: 'code', label: '查看生成的 C', hint: '显示编译器产出的 C 源码', keys: [], run: () => doEmit() },
    { icon: 'search', label: '在文件中查找', hint: '打开查找条', keys: ['Ctrl', 'F'], run: () => openFind() },
    { icon: 'copy', label: '复制生成的 C', hint: '复制到剪贴板', keys: [], run: () => copyC() },
    { icon: 'save', label: '保存 .bc 文件', hint: '下载当前源码', keys: ['Ctrl', 'S'], run: () => saveFile() },
    { icon: 'folder-open', label: '打开本地文件', hint: '打开 .bc / .c / .txt', keys: ['Ctrl', 'O'], run: () => $('file-open').click() },
    { icon: 'sun-moon', label: '切换主题', hint: '深色 / 浅色', keys: [], run: () => $('btn-theme').click() },
    { icon: 'panel-right', label: '显示 / 隐藏右侧面板', hint: '切换面板可见性', keys: [], run: () => setCollapsed(!$('split').classList.contains('collapsed')) },
    { icon: 'plus', label: '放大字号', hint: '编辑器字体', keys: ['Ctrl', '+'], run: () => setFont(fontPx + 1) },
    { icon: 'minus', label: '缩小字号', hint: '编辑器字体', keys: ['Ctrl', '-'], run: () => setFont(fontPx - 1) },
    { icon: 'rotate-ccw', label: '重置字号', hint: '恢复 100%', keys: ['Ctrl', '0'], run: () => setFont(13.5) },
    { icon: 'hash', label: '注释 / 取消注释', hint: '切换选中行注释', keys: ['Ctrl', '/'], run: () => toggleComment() },
    { icon: 'copy', label: '复制当前行', hint: '在下方插入副本', keys: ['Ctrl', 'D'], run: () => duplicateLine() },
    { icon: 'trash', label: '清空输出', hint: '清空输出面板', keys: [], run: () => out('') },
    { icon: 'sparkles', label: '展开 pocoment 关联', hint: '把标志语句 / .* 展开成完整 Because', keys: ['Ctrl', 'Shift', 'E'], run: () => expandPocoment() },
    { icon: 'sparkles', label: '查看语言形状', hint: '列出当前代码生效的 op/rule/builtin/ctype/cast 塑形规则', keys: [], run: () => viewShape() },
    { icon: 'undo', label: '撤销', hint: '回退上一步编辑', keys: ['Ctrl', 'Z'], run: () => undo() },
    { icon: 'redo', label: '重做', hint: '恢复被撤销的编辑', keys: ['Ctrl', 'Shift', 'Z'], run: () => redo() },
    { icon: 'hash', label: '转到行', hint: '跳到指定行号或行:列', keys: ['Ctrl', 'G'], run: () => showGoto() },
    { icon: 'replace', label: '查找并替换', hint: '查找 / 替换 / 全部替换', keys: ['Ctrl', 'H'], run: () => openFind(true) },
    { icon: 'list', label: '符号大纲', hint: '列出函数 / 类型 / 常量，点击跳转', keys: ['Ctrl', 'Shift', 'O'], run: () => { setTab('outline'); renderOutline(); $('outline-filter').focus(); } },
    { icon: 'plus', label: '新建文件', hint: '打开一个新的编辑标签', keys: ['Ctrl', 'N'], run: () => openTab('untitled-' + docSeq + '.bc', '') },
    { icon: 'x', label: '关闭当前文件', hint: '关闭活动标签', keys: ['Ctrl', 'W'], run: () => closeDoc(activeDoc) },
    { icon: 'files', label: '下一个文件', hint: '切换标签', keys: ['Ctrl', 'Tab'], run: () => switchDoc((activeDoc + 1) % docs.length) },
    { icon: 'maximize', label: '专注模式', hint: '隐藏所有非编辑界面', keys: ['F11'], run: () => toggleZen() },
    { icon: 'terminal', label: '运行历史', hint: '查看最近的编译运行记录', keys: [], run: () => showRunHistory() },
    { icon: 'sparkles', label: '选择下一个相同词', hint: '多重选择式地跳转匹配', keys: ['Ctrl', 'Shift', 'D'], run: () => selectNextMatch() },
  ];
  function renderCmd(q) {
    const raw = (q || '').trim();
    const needle = raw.toLowerCase();
    if (raw.startsWith('@')) {
      const symQ = raw.slice(1).toLowerCase();
      cmdItems = parseSymbols(ta.value)
        .filter(s => !symQ || s.name.toLowerCase().includes(symQ))
        .map(s => ({ icon: s.kind === 'fn' ? 'code' : 'hash', label: s.name,
                     hint: ':' + s.line + ' · ' + s.kind, keys: [],
                     run: () => gotoLine(s.line) }));
    } else {
      cmdItems = COMMANDS.filter(c => (c.label + ' ' + c.hint + ' ' + c.keys.join(' ')).toLowerCase().includes(needle));
    }
    cmdSel = 0;
    const box = $('cmd-list');
    if (!cmdItems.length) { box.innerHTML = '<div class="cmd-empty">没有匹配的命令</div>'; return; }
    box.innerHTML = cmdItems.map((c, i) => `<div class="crow ${i === cmdSel ? 'sel' : ''}" data-i="${i}" data-slot="command-item">
      <span class="crow-ico"><svg class="icon"><use href="#i-${esc(c.icon)}"></use></svg></span>
      <span class="crow-label">${esc(c.label)}</span>
      <span class="crow-hint">${esc(c.hint)}</span>
      <span class="crow-keys">${c.keys.map(k => `<kbd>${esc(k)}</kbd>`).join('')}</span></div>`).join('');
    box.querySelectorAll('.crow').forEach(el => {
      el.addEventListener('click', () => { cmdSel = +el.dataset.i; execCmd(); });
      el.addEventListener('mouseenter', () => { cmdSel = +el.dataset.i; drawCmdSel(); });
    });
  }
  function drawCmdSel() {
    $('cmd-list').querySelectorAll('.crow').forEach(el => el.classList.toggle('sel', +el.dataset.i === cmdSel));
    const cur = $('cmd-list').querySelector('.crow.sel');
    if (cur) cur.scrollIntoView({ block: 'nearest' });
  }
  function execCmd() {
    const c = cmdItems[cmdSel]; if (!c) return;
    hideCmd(); c.run();
  }
  function showCmd() {
    hidePopup();
    $('cmd-overlay').hidden = false;
    $('cmd-input').value = '';
    renderCmd(''); $('cmd-input').focus();
  }
  function hideCmd() { $('cmd-overlay').hidden = true; }
  function openFind(withReplace) {
    $('findbar').hidden = false;
    if (withReplace) $('replace-row').hidden = false;
    $('find-input').focus();
    const s = ta.value.slice(ta.selectionStart, ta.selectionEnd);
    if (s.length < 60 && !s.includes('\n')) $('find-input').value = s;
    updateFind();
  }
  function closeFind() {
    $('findbar').hidden = true; findQ = ''; matches = [];
    renderMarks(); refresh(); ta.focus();
  }
  function toggleFindCase() {
    findCase = !findCase;
    $('find-case').classList.toggle('on', findCase);
    updateFind();
  }
  function showGoto() {
    $('goto-overlay').hidden = false;
    const p = posOf(caret());
    $('goto-input').value = String(p.line);
    $('goto-input').focus(); $('goto-input').select();
  }
  function hideGoto() { $('goto-overlay').hidden = true; ta.focus(); }
  function submitGoto() {
    const raw = $('goto-input').value.trim();
    const m = raw.match(/^(\d+)(?::(\d+))?$/);
    if (!m) { toast('输入「行号」或「行:列」', 'warn'); return; }
    hideGoto(); gotoLine(+m[1], m[2] ? +m[2] : 1);
  }
  function toggleZen() {
    const app = $('app');
    const on = app.classList.toggle('zen');
    $('btn-zen').innerHTML = `<svg class="icon"><use href="#i-${on ? 'minimize' : 'maximize'}"></use></svg>`;
    setTimeout(refresh, 60);
  }
  async function expandPocoment() {
    try {
      const r = await api('/api/expand', { code: ta.value });
      if (r.error) { toast(r.error, 'warn'); return; }
      if (!r.changed) { toast('没有需要展开的标志语句', 'ok'); return; }
      const v = ta.value;
      applyEdit(r.code, 0, v.length, 'end');
      toast('pocoment 已展开（' + r.pocoment + '）', 'ok');
    } catch (e) { toast('展开失败：' + e.message, 'warn'); }
  }
  async function viewShape() {
    if (!await ensureOnline()) { toast('未连接编译器服务', 'warn'); return; }
    try {
      const r = await api('/api/shape', { code: ta.value });
      const shapes = r.shapes || {};
      const keys = ['op', 'rule', 'builtin', 'ctype', 'cast'];
      let html = `<div class="welcome" data-slot="card"><div class="welcome-hd">
        <div class="welcome-mark"><svg class="icon"><use href="#i-sparkles"></use></svg></div>
        <div class="welcome-title">语言形状${r.dialect ? ' · ' + esc(r.dialect) : ''}</div></div></div>`;
      let any = false;
      for (const k of keys) {
        const d = shapes[k] || {};
        const names = Object.keys(d);
        if (!names.length) continue;
        any = true;
        html += `<div style="margin:10px 0 4px;font-weight:600;color:hsl(var(--primary))">[${k}]</div>`;
        for (const n of names) {
          const v = d[n];
          const shown = typeof v === 'object' ? JSON.stringify(v) : String(v);
          html += `<div style="font-family:var(--font-mono);font-size:13px;padding:2px 0;overflow-wrap:anywhere">
            <span style="opacity:.8">${esc(n)}</span> <span style="opacity:.4">→</span> ${esc(shown)}</div>`;
        }
      }
      if (!any) html += `<div style="opacity:.7;padding:8px 0">当前代码没有塑形规则，使用语言原生形状。</div>`;
      html += '</div>';
      setTab('output');
      out(html);
    } catch (e) { toast('查看形状失败：' + e.message, 'warn'); }
  }
  async function copyC() {
    const text = $('c-code').textContent;
    if (!text) { toast('还没有生成的 C，先运行一次', 'warn'); return; }
    try { await navigator.clipboard.writeText(text); toast('生成的 C 已复制', 'ok'); }
    catch (e) { toast('浏览器拒绝了剪贴板访问', 'warn'); }
  }

  /* ---------------- events ---------------- */
  function onKeydown(e) {
    const t = e.target, inEditor = t === ta, mod = e.ctrlKey || e.metaKey;
    if (!$('cmd-overlay').hidden) {
      if (e.key === 'Escape') { e.preventDefault(); hideCmd(); return; }
      if (e.key === 'ArrowDown') { e.preventDefault(); cmdSel = (cmdSel + 1) % (cmdItems.length || 1); drawCmdSel(); return; }
      if (e.key === 'ArrowUp') { e.preventDefault(); cmdSel = (cmdSel - 1 + (cmdItems.length || 1)) % (cmdItems.length || 1); drawCmdSel(); return; }
      if (e.key === 'Enter') { e.preventDefault(); execCmd(); return; }
      return;
    }
    if (!$('goto-overlay').hidden) {
      if (e.key === 'Escape') { e.preventDefault(); hideGoto(); return; }
      if (e.key === 'Enter') { e.preventDefault(); submitGoto(); return; }
      return;
    }
    if (t === $('find-input') || t === $('replace-input')) {
      if (e.key === 'Escape') { e.preventDefault(); closeFind(); return; }
      if (e.key === 'Enter') {
        e.preventDefault();
        if (t === $('replace-input')) doReplace(e.shiftKey);
        else gotoFind(e.shiftKey ? -1 : 1);
        return;
      }
      return;
    }
    if (e.key === 'F11') { e.preventDefault(); toggleZen(); return; }
    if (mod) {
      const k = e.key.toLowerCase();
      if (k === 'z' && !e.shiftKey) { e.preventDefault(); undo(); return; }
      if ((k === 'z' && e.shiftKey) || k === 'y') { e.preventDefault(); redo(); return; }
      if (k === 'enter') { e.preventDefault(); doRun(); return; }
      if (k === 'k') { e.preventDefault(); showCmd(); return; }
      if (k === 'g') { e.preventDefault(); showGoto(); return; }
      if (k === 'h') { e.preventDefault(); openFind(true); return; }
      if (e.shiftKey && k === 'o') { e.preventDefault(); setTab('outline'); renderOutline(); $('outline-filter').focus(); return; }
      if (k === 'n') { e.preventDefault(); openTab('untitled-' + docSeq + '.bc', ''); return; }
      if (k === 'w') { e.preventDefault(); closeDoc(activeDoc); return; }
      if (k === 'tab') { e.preventDefault(); switchDoc((activeDoc + (e.shiftKey ? -1 : 1) + docs.length) % docs.length); return; }
      if (k === 'f') { e.preventDefault(); openFind(); return; }
      if (k === 's') { e.preventDefault(); saveFile(); return; }
      if (k === 'o') { e.preventDefault(); $('file-open').click(); return; }
      if (e.shiftKey && k === 'd' && inEditor) { e.preventDefault(); selectNextMatch(); return; }
      if (k === 'd' && inEditor) { e.preventDefault(); duplicateLine(); return; }
      if (k === '/' && inEditor) { e.preventDefault(); toggleComment(); return; }
      if (k === '=' || k === '+') { e.preventDefault(); setFont(fontPx + 1); return; }
      if (k === '-') { e.preventDefault(); setFont(fontPx - 1); return; }
      if (k === '0') { e.preventDefault(); setFont(13.5); return; }
      if (e.code === 'Space') { e.preventDefault(); requestComplete(); return; }
      if (e.shiftKey && k === 'e') { e.preventDefault(); expandPocoment(); return; }
    }
    if (e.key === 'Escape') { hidePopup(); if (!$('findbar').hidden) closeFind(); return; }
    if (e.key === 'F7') { e.preventDefault(); setTab('problems'); doCheck(false); return; }
    if (!inEditor) return;

    if (!popup.hidden) {
      if (e.key === 'ArrowDown') { e.preventDefault(); sel = (sel + 1) % items.length; drawPopup(); return; }
      if (e.key === 'ArrowUp') { e.preventDefault(); sel = (sel - 1 + items.length) % items.length; drawPopup(); return; }
      if (e.key === 'Enter') { e.preventDefault(); accept(); return; }
      if (e.key === 'Escape') { e.preventDefault(); hidePopup(); return; }
      if (e.key === 'Tab') { e.preventDefault(); sel = (sel + 1) % items.length; drawPopup(); return; }
    }
    if (e.altKey && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) {
      e.preventDefault(); moveLine(e.key === 'ArrowUp' ? -1 : 1); return;
    }
    if (e.key === 'Enter') { e.preventDefault(); autoIndentEnter(); return; }
    if (e.key === 'Tab') {
      e.preventDefault();
      if (ta.selectionStart !== ta.selectionEnd && ta.value.slice(ta.selectionStart, ta.selectionEnd).includes('\n')) {
        indentSelection(e.shiftKey); return;
      }
      if (e.shiftKey) { indentSelection(true); return; }
      if (trySnippet()) return;
      if (!online) { const p = caret(); applyEdit('    ', p, p, 'end'); return; }
      requestComplete(); return;
    }
    if (CLOSE[e.key] && !e.altKey) {
      // Don't eat the closing character when auto-pair already inserted it.
      const next = ta.value[caret()];
      if (Object.values(CLOSE).includes(e.key) && next === e.key && e.key.length === 1 && CLOSE[e.key]) {
        const p = caret(); ta.setSelectionRange(p + 1, p + 1); e.preventDefault(); refresh(); return;
      }
      e.preventDefault(); autoPair(e.key); return;
    }
  }
  document.addEventListener('keydown', onKeydown);

  ta.addEventListener('input', () => {
    histPush(false); markDirty(); refresh(); hidePopup(); updateWordHighlight(); scheduleCheck();
    if (!$('findbar').hidden) updateFind(); else { findQ = ''; matches = []; }
  });
  ta.addEventListener('scroll', () => {
    hl.scrollTop = ta.scrollTop; hl.scrollLeft = ta.scrollLeft;
    renderGutter(); renderMarks();
  });
  ta.addEventListener('click', () => { refresh(); hidePopup(); updateWordHighlight(); });
  ta.addEventListener('keyup', e => {
    if (['ArrowUp','ArrowDown','ArrowLeft','ArrowRight','Home','End','PageUp','PageDown'].includes(e.key)) { updateWordHighlight(); refresh(); }
  });
  ta.addEventListener('wheel', e => {
    if (e.ctrlKey) { e.preventDefault(); setFont(fontPx + (e.deltaY < 0 ? 1 : -1)); }
  }, { passive: false });

  $('btn-run').addEventListener('click', doRun);
  $('btn-check').addEventListener('click', () => { setTab('problems'); doCheck(false); });
  $('btn-c').addEventListener('click', doEmit);
  $('btn-clear').addEventListener('click', () => out(''));
  $('btn-copy-c').addEventListener('click', copyC);
  $('btn-find').addEventListener('click', openFind);
  $('btn-help').addEventListener('click', showCmd);
  $('btn-panel').addEventListener('click', () => setCollapsed(!$('split').classList.contains('collapsed')));
  $('btn-collapse').addEventListener('click', () => setCollapsed(true));
  $('btn-font-sm').addEventListener('click', () => setFont(fontPx - 1));
  $('btn-font-lg').addEventListener('click', () => setFont(fontPx + 1));
  $('st-zoom').addEventListener('click', () => setFont(13.5));
  $('file-open').addEventListener('change', e => { loadLocalFiles(e.target.files); e.target.value = ''; });
  $('find-input').addEventListener('input', updateFind);
  $('replace-input').addEventListener('input', () => {});
  $('find-next').addEventListener('click', () => gotoFind(1));
  $('find-prev').addEventListener('click', () => gotoFind(-1));
  $('find-close').addEventListener('click', closeFind);
  $('find-case').addEventListener('click', toggleFindCase);
  $('find-replace-toggle').addEventListener('click', toggleReplace);
  $('replace-one').addEventListener('click', () => doReplace(true));
  $('replace-all').addEventListener('click', () => doReplace(false));
  $('btn-newtab').addEventListener('click', () => openTab('untitled-' + docSeq + '.bc', ''));
  $('btn-goto').addEventListener('click', showGoto);
  $('btn-outline').addEventListener('click', () => { setTab('outline'); renderOutline(); });
  $('btn-zen').addEventListener('click', toggleZen);
  $('btn-zen-exit').addEventListener('click', toggleZen);
  $('goto-overlay').addEventListener('mousedown', e => { if (e.target === $('goto-overlay')) hideGoto(); });
  $('outline-filter').addEventListener('input', renderOutline);
  $('cmd-input').addEventListener('input', e => renderCmd(e.target.value));
  $('cmd-overlay').addEventListener('mousedown', e => { if (e.target === $('cmd-overlay')) hideCmd(); });
  $('btn-retry').addEventListener('click', async () => {
    $('conn-msg').textContent = '正在连接…';
    if (await connect()) { await bootMetadata(); doCheck(true); appendOut('已连接编译器服务', 'ok'); toast('已连接编译器服务', 'ok'); }
    else appendOut('仍未连接 — ' + START_HINT, 'err');
  });
  document.querySelectorAll('.tab').forEach(t => t.addEventListener('click', () => {
    setTab(t.dataset.tab);
    if (t.dataset.tab === 'outline') renderOutline();
  }));
  $('btn-theme').addEventListener('click', () => {
    const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    store('bc-theme', next);
    setTimeout(metrics, 30);
  });
  $('examples').addEventListener('change', async e => {
    const name = e.target.value;
    if (!name) return;
    try {
      const r = await api('/api/example?name=' + encodeURIComponent(name));
      loadText(name, r.code);
    } catch (err) { appendOut('错误：' + err.message, 'err'); }
  });

  /* ---------------- boot ---------------- */
  let booted = false;
  async function bootMetadata() {
    try {
      meta = await api('/api/meta');
      meta.keywords.forEach(k => KW.add(k));
      meta.builtins.forEach(k => BUILTIN.add(k));
      meta.types.forEach(k => TYPES.add(k));
      Object.keys(meta.settings || {}).forEach(k => SETTINGS.add(k));
      KW.add('sit'); KW.add('in'); KW.add('set');
      $('ver').textContent = meta.version || '';
      const ex = await api('/api/examples');
      $('examples').innerHTML = '<option value="">示例…</option>' +
        (ex.names || []).map(n => `<option value="${esc(n)}">${esc(n)}</option>`).join('');
      refresh();
      return true;
    } catch (e) { appendOut('错误：' + e.message, 'err'); return false; }
  }
  async function boot() {
    const savedTheme = load('bc-theme');
    if (savedTheme) document.documentElement.dataset.theme = savedTheme;
    setFont(parseFloat(load('bc-font')) || 13.5);
    const pw = load('bc-panel-w');
    if (pw && $('split').getBoundingClientRect().width > 900) $('split').style.setProperty('--panel-w', pw);
    setCollapsed(load('bc-panel-collapsed') === '1');
    bindSplitter(); bindDrop(); bindTips(); renderC('');
    out('');
    if (await connect()) await bootMetadata();
    else appendOut('未连接编译器服务 — ' + START_HINT, 'err');
    // Restore the workspace session, or seed with the hello example.
    let restored = false;
    try {
      const saved = JSON.parse(load('bc-docs') || 'null');
      if (saved && Array.isArray(saved.docs) && saved.docs.length) {
        docs = saved.docs.map(d => newDoc(d.name || 'untitled.bc', d.content || ''));
        docs.forEach((d, i) => { d.dirty = !!(saved.docs[i] && saved.docs[i].dirty); });
        activeDoc = Math.min(saved.active || 0, docs.length - 1);
        restored = true;
      }
    } catch (e) {}
    if (!restored) {
      let code = 'set mode easy\nset opt 3\n\nfn main()\n    "hello, because" -> out\n';
      try { code = (await api('/api/example?name=hello.bc')).code; } catch (e) {}
      docs = [newDoc('main.bc', code)]; activeDoc = 0;
    }
    const d0 = active();
    HIST.lock = true; ta.value = d0.content; HIST.lock = false;
    fileName = d0.name;
    $('st-file').textContent = d0.name;
    histReset(); renderTabs(); renderOutline();
    refresh();
    booted = true;
    if (online) doCheck(true);
    ta.focus();
  }
  boot();
})();
