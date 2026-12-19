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
  let matches = [], findIdx = 0, findQ = '';
  let cmdItems = [], cmdSel = 0;
  let fileName = 'main.bc';

  const KW = new Set(), BUILTIN = new Set(), TYPES = new Set(), SETTINGS = new Set();
  const START_HINT = '双击 because.exe，或运行 because.exe ui';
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
      s += `<div class="gline ${cls}">${i}</div>`;
    }
    gutter.innerHTML = s;
    gutter.style.transform = `translateY(${-ta.scrollTop}px)`;
  }

  function findMatches(q) {
    if (!q) return [];
    const v = ta.value.toLowerCase(), needle = q.toLowerCase(), out = [];
    let i = 0;
    while ((i = v.indexOf(needle, i)) !== -1) { out.push(i); i += Math.max(1, needle.length); if (out.length > 400) break; }
    return out;
  }
  function updateFind() {
    findQ = $('find-input').value;
    matches = findMatches(findQ);
    findIdx = 0;
    $('find-count').textContent = matches.length ? `${findIdx + 1} / ${matches.length}` : '0 / 0';
    refresh();
  }
  function gotoFind(step) {
    if (!matches.length) return;
    findIdx = (findIdx + step + matches.length) % matches.length;
    const m = matches[findIdx];
    ta.focus(); ta.setSelectionRange(m, m + findQ.length);
    const p = posOf(m);
    ta.scrollTop = Math.max(0, PAD_TOP + (p.line - 4) * LINE_H);
    $('find-count').textContent = `${findIdx + 1} / ${matches.length}`;
    refresh();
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
  function renderMarks() {
    let s = '';
    const cur = posOf(caret()).line;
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
  }

  function refresh() {
    if (raf) return;
    raf = requestAnimationFrame(() => { raf = 0; refreshNow(); });
  }
  function refreshNow() {
    hlCode.innerHTML = ta.value.length > 200000 ? esc(ta.value) : highlight(ta.value);
    hl.scrollTop = ta.scrollTop; hl.scrollLeft = ta.scrollLeft;
    renderGutter(); renderMarks();
    const p = posOf(caret());
    $('st-pos').textContent = `Ln ${p.line}, Col ${p.col}`;
    const n = ta.value.split('\n').length;
    $('st-lines').textContent = n + ' 行';
    $('fb-lines').textContent = n + ' 行';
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
      <div><div class="welcome-title">准备好写 Because 了</div>
      <div class="welcome-sub">写点代码，然后运行它 —— 直接编译成原生机器码</div></div></div>
    <div class="welcome-grid">
      <div class="wcell"><kbd>Ctrl+Enter</kbd> 编译并运行</div>
      <div class="wcell"><kbd>Tab</kbd> 自动补全</div>
      <div class="wcell"><kbd>F7</kbd> 检查代码</div>
      <div class="wcell"><kbd>Ctrl+K</kbd> 命令面板</div>
      <div class="wcell"><kbd>Ctrl+F</kbd> 查找</div>
      <div class="wcell"><kbd>Ctrl+S</kbd> 保存 .bc</div>
      <div class="wcell"><kbd>.*</kbd> 自动关联补全</div>
      <div class="wcell"><kbd>Ctrl+Shift+E</kbd> 展开简写</div>
    </div>
    <div class="welcome-foot">改动会实时检查；错误、警告、提示在「问题」面板分色显示。<br>「生成的 C」可以查看编译器实际产出的 C 源码。<br>写 <code>set pocoment</code> 开启简写：标志性语句与 <code>.*</code> 会自动关联成完整因果语句。</div>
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
        ${d.hint ? `<div class="diag-hint">提示：${esc(d.hint)}</div>` : ''}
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
    } catch (e) { appendOut('错误：' + e.message, 'err'); }
    setBusy(false);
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
    popup.innerHTML = '<div class="chead">Tab 接受 · ↑↓ 选择 · Esc 关闭</div>' +
      items.map((it, i) => `<div class="citem ${i === sel ? 'sel' : ''}" data-i="${i}">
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
      replaceRange(L.a, L.b, indent + it.insert);
    } else {
      const from = lineStart(it.line) + it.start;
      ta.setRangeText(it.insert, from, p, 'end');
      hidePopup(); refresh(); scheduleCheck();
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

  /* ---------------- editing helpers ---------------- */
  function markDirty() {
    $('ft-dot').classList.add('dirty');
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
    ta.setRangeText(text, a, b, 'select');
    if (selA !== undefined) ta.setSelectionRange(selA, selB === undefined ? selA : selB);
    refresh(); scheduleCheck(); markDirty();
  }
  function indentSelection(back) {
    const a = ta.selectionStart, b = ta.selectionEnd, v = ta.value;
    const la = v.lastIndexOf('\n', a - 1) + 1;
    let lb = v.indexOf('\n', b); if (lb < 0) lb = v.length;
    const block = v.slice(la, lb);
    const lines = block.split('\n').map(l => back ? l.replace(/^ {1,4}/, '') : '    ' + l);
    const text = lines.join('\n');
    const diff = text.length - block.length;
    ta.setRangeText(text, la, lb, 'select');
    ta.setSelectionRange(Math.max(la, a + (back ? -4 : 4)), Math.max(la, b + diff));
    refresh(); scheduleCheck(); markDirty();
  }
  function autoIndentEnter() {
    const p = caret(), v = ta.value, L = lineBounds(p);
    const before = v.slice(L.a, p);
    const indent = (before.match(/^[ \t]*/) || [''])[0];
    const trimmed = before.trimEnd();
    const extra = /[{:]\s*$/.test(trimmed) || /->\s*$/.test(trimmed) ? '    ' : '';
    ta.setRangeText('\n' + indent + extra, ta.selectionStart, ta.selectionEnd, 'end');
    refresh(); scheduleCheck(); markDirty();
  }
  function autoPair(ch) {
    const a = ta.selectionStart, b = ta.selectionEnd;
    const close = CLOSE[ch];
    if (a !== b) {
      ta.setRangeText(ch + ta.value.slice(a, b) + close, a, b, 'select');
      ta.setSelectionRange(a + 1, b + 1);
    } else {
      ta.setRangeText(ch + close, a, b, 'end');
      ta.setSelectionRange(a + 1, a + 1);
    }
    refresh(); scheduleCheck(); markDirty();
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
    ta.setRangeText(next, la, lb, 'select');
    refresh(); scheduleCheck(); markDirty();
  }
  function duplicateLine() {
    const v = ta.value, L = lineBounds(caret());
    ta.setRangeText(L.text + '\n' + L.text, L.a, L.b, 'select');
    const p = L.b + 1 + (caret() - L.a);
    ta.setSelectionRange(p, p);
    refresh(); scheduleCheck(); markDirty();
  }
  function moveLine(dir) {
    const v = ta.value, L = lineBounds(caret());
    let other;
    if (dir < 0) { if (L.a === 0) return; other = lineBounds(L.a - 1); }
    else { if (L.b >= v.length) return; other = lineBounds(L.b + 1); }
    const lo = dir < 0 ? other : L, hi = dir < 0 ? L : other;
    const text = hi.text + '\n' + lo.text;
    const off = caret() - L.a;
    ta.setRangeText(text, lo.a, hi.b, 'select');
    const na = dir < 0 ? lo.a : lo.a + hi.text.length + 1;
    ta.setSelectionRange(Math.min(na + off, na + lo.text.length), Math.min(na + off, na + lo.text.length));
    refresh(); scheduleCheck(); markDirty();
  }
  function saveFile() {
    const blob = new Blob([ta.value], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob), a = document.createElement('a');
    a.href = url; a.download = fileName; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    $('ft-dot').classList.remove('dirty');
    toast('已保存 ' + fileName, 'ok');
  }
  function loadText(name, text) {
    fileName = name;
    $('st-file').textContent = name;
    $('ft-name').textContent = name;
    $('crumb').textContent = '工作区 / ' + name;
    $('ft-dot').classList.remove('dirty');
    ta.value = text; ta.scrollTop = 0;
    out(''); refresh(); doCheck(true);
    toast('已打开 ' + name, 'ok');
  }
  function loadLocal(f) {
    if (!f) return;
    const r = new FileReader();
    r.onload = () => loadText(f.name, String(r.result || ''));
    r.readAsText(f);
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
      toast('面板宽度已重置'); refresh();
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
  ];
  function renderCmd(q) {
    const needle = (q || '').toLowerCase().trim();
    cmdItems = COMMANDS.filter(c => (c.label + ' ' + c.hint + ' ' + c.keys.join(' ')).toLowerCase().includes(needle));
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
  function openFind() {
    $('findbar').hidden = false;
    $('find-input').focus();
    if (ta.selectionStart !== ta.selectionEnd) {
      const s = ta.value.slice(ta.selectionStart, ta.selectionEnd);
      if (s.length < 60 && !s.includes('\n')) $('find-input').value = s;
    }
    updateFind();
  }
  function closeFind() {
    $('findbar').hidden = true; findQ = ''; matches = [];
    renderMarks(); refresh(); ta.focus();
  }
  async function expandPocoment() {
    try {
      const r = await api('/api/expand', { code: ta.value });
      if (r.error) { toast(r.error, 'warn'); return; }
      if (!r.changed) { toast('没有需要展开的标志语句', 'ok'); return; }
      const v = ta.value;
      ta.setRangeText(r.code, 0, v.length, 'end');
      refresh(); scheduleCheck(); markDirty();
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
        <div><div style="font-weight:600">语言形状${r.dialect ? ' · ' + esc(r.dialect) : ''}</div>
        <div style="opacity:.7;font-size:12px">set 在五层上重塑了语言；原生写法始终可用</div></div></div>`;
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
          html += `<div style="font-family:var(--font-mono);font-size:12px;padding:2px 0;overflow-wrap:anywhere">
            <span style="opacity:.8">${esc(n)}</span> <span style="opacity:.4">→</span> ${esc(shown)}</div>`;
        }
      }
      if (!any) html += `<div style="opacity:.7;padding:8px 0">当前代码没有塑形规则，使用语言原生形状。</div>`;
      html += `<div style="margin-top:12px;opacity:.6;font-size:11px">可用 because config 导出方言 JSON，再用 in::-> 导入传播</div></div>`;
      setTab('output');
      out(html);
      toast('已显示语言形状', 'ok');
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
    if (t === $('find-input')) {
      if (e.key === 'Escape') { e.preventDefault(); closeFind(); return; }
      if (e.key === 'Enter') { e.preventDefault(); gotoFind(e.shiftKey ? -1 : 1); return; }
      return;
    }
    if (mod) {
      const k = e.key.toLowerCase();
      if (k === 'enter') { e.preventDefault(); doRun(); return; }
      if (k === 'k') { e.preventDefault(); showCmd(); return; }
      if (k === 'f') { e.preventDefault(); openFind(); return; }
      if (k === 's') { e.preventDefault(); saveFile(); return; }
      if (k === 'o') { e.preventDefault(); $('file-open').click(); return; }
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
      if (!online) { const p = caret(); ta.setRangeText('    ', p, p, 'end'); refresh(); markDirty(); return; }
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

  ta.addEventListener('input', () => { markDirty(); refresh(); hidePopup(); scheduleCheck(); if (!$('findbar').hidden) updateFind(); else { findQ = ''; matches = []; } });
  ta.addEventListener('scroll', () => {
    hl.scrollTop = ta.scrollTop; hl.scrollLeft = ta.scrollLeft;
    renderGutter(); renderMarks();
  });
  ta.addEventListener('click', () => { refresh(); hidePopup(); });
  ta.addEventListener('keyup', e => {
    if (['ArrowUp','ArrowDown','ArrowLeft','ArrowRight','Home','End','PageUp','PageDown'].includes(e.key)) refresh();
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
  $('file-open').addEventListener('change', e => { loadLocal(e.target.files[0]); e.target.value = ''; });
  $('find-input').addEventListener('input', updateFind);
  $('find-next').addEventListener('click', () => gotoFind(1));
  $('find-prev').addEventListener('click', () => gotoFind(-1));
  $('find-close').addEventListener('click', closeFind);
  $('cmd-input').addEventListener('input', e => renderCmd(e.target.value));
  $('cmd-overlay').addEventListener('mousedown', e => { if (e.target === $('cmd-overlay')) hideCmd(); });
  $('btn-retry').addEventListener('click', async () => {
    $('conn-msg').textContent = '正在连接…';
    if (await connect()) { await bootMetadata(); doCheck(true); appendOut('已连接编译器服务', 'ok'); toast('已连接编译器服务', 'ok'); }
    else appendOut('仍未连接 — ' + START_HINT, 'err');
  });
  document.querySelectorAll('.tab').forEach(t => t.addEventListener('click', () => setTab(t.dataset.tab)));
  $('btn-theme').addEventListener('click', () => {
    const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    store('bc-theme', next);
    setTimeout(metrics, 30);
    toast(next === 'dark' ? '已切换到深色主题' : '已切换到浅色主题');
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
    bindSplitter(); bindDrop(); renderC('');
    out('');
    if (await connect()) await bootMetadata();
    else appendOut('未连接编译器服务 — ' + START_HINT, 'err');
    if (!ta.value) {
      try {
        const r = await api('/api/example?name=hello.bc');
        ta.value = r.code;
      } catch (e) {
        ta.value = 'set mode easy\nset opt 3\n\nfn main()\n    "hello, because" -> out\n';
      }
    }
    refresh();
    booted = true;
    if (online) doCheck(true);
    ta.focus();
  }
  boot();
})();
