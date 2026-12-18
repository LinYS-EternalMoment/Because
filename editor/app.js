/* Because editor shell — syntax highlight, live diagnostics, Tab completion */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const ta = $('code'), hl = $('hl'), hlCode = $('hl-code'), gutter = $('gutter-inner');
  const marks = $('marks'), popup = $('complete'), badge = $('badge');
  const LINE_H = 22, PAD_TOP = 16;

  let meta = { keywords: [], builtins: [], types: [], settings: {}, version: '' };
  let diagnostics = [];
  let items = [], sel = 0, popupAnchor = null;
  let checkTimer = null, busy = false;
  let API_BASE = null, online = false, retryTimer = null;

  const KW = new Set(), BUILTIN = new Set(), TYPES = new Set(), SETTINGS = new Set();
  const START_HINT = '双击 because.exe，或运行 because.exe ui';

  /* ---------------- utilities ---------------- */
  const esc = s => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

  /* The page can be served by Because itself, opened as a plain file, or shown
     inside another local preview. Find the compiler service on any of the
     ports `because.exe ui` may have picked, then talk to it with CORS. */
  function candidates() {
    const q = new URLSearchParams(location.search).get('api');
    if (q) return [q.replace(/\/+$/, '')];
    let saved = null;
    try { saved = localStorage.getItem('bc-api'); } catch (e) {}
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
    const base = await discover();
    if (base === null) { markOffline(); return false; }
    API_BASE = base;
    if (base) { try { localStorage.setItem('bc-api', base); } catch (e) {} }
    if (retryTimer) { clearInterval(retryTimer); retryTimer = null; }
    markOnline();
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
  }

  /* ---------------- syntax highlight ---------------- */
  const TOKEN = /(\/\/[^\n]*|#[^\n]*|\/\*[\s\S]*?\*\/)|("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|(@[A-Za-z_\u4e00-\u9fa5][\w\u4e00-\u9fa5]*)|(0x[0-9a-fA-F]+|\d+(?:\.\d+)?)|(->|=>|::|\.\.|[=+\-*/%<>!&|^~?:;,.(){}[\]]+)|([A-Za-z_\u4e00-\u9fa5][\w\u4e00-\u9fa5]*)|(\s+)|([\s\S])/g;

  function highlight(code) {
    let out = '', m, afterSet = false;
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
        if (afterSet) { cls = 't-setting'; afterSet = false; }
        else if (KW.has(w)) cls = 't-keyword';
        else if (BUILTIN.has(w)) cls = 't-builtin';
        else if (TYPES.has(w)) cls = 't-type';
        else cls = 't-ident';
        if (w === 'set' || w === 'sit') afterSet = true;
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

  function renderMarks() {
    let s = '';
    diagnostics.forEach(d => {
      if (d.line > 0) {
        const top = PAD_TOP + (d.line - 1) * LINE_H - ta.scrollTop;
        s += `<div class="mark ${d.severity === 'warning' ? 'warn' : 'err'}" style="top:${top}px"></div>`;
      }
    });
    marks.innerHTML = s;
  }

  function refresh() {
    hlCode.innerHTML = highlight(ta.value);
    hl.scrollTop = ta.scrollTop; hl.scrollLeft = ta.scrollLeft;
    renderGutter(); renderMarks();
    const p = posOf(caret());
    $('st-pos').textContent = `Ln ${p.line}, Col ${p.col}`;
  }

  /* ---------------- panel ---------------- */
  function setTab(name) {
    document.querySelectorAll('.tab').forEach(t => t.classList.toggle('active', t.dataset.tab === name));
    document.querySelectorAll('.tab-view').forEach(v => v.classList.toggle('active', v.id === 'view-' + name));
  }
  function out(html) { $('view-output').innerHTML = html; }
  function appendOut(text, cls) {
    const div = document.createElement('div');
    div.className = 'out-line ' + (cls || '');
    div.textContent = text;
    $('view-output').appendChild(div);
  }
  function renderDiagnostics(ds) {
    diagnostics = ds || [];
    badge.textContent = diagnostics.length;
    badge.classList.toggle('has', diagnostics.length > 0);
    $('st-state').textContent = busy ? '编译中…' : (diagnostics.length ? diagnostics.length + ' 个问题' : '就绪');
    $('dot').className = 'dot' + (busy ? ' busy' : (diagnostics.length ? ' bad' : ''));
    if (!diagnostics.length) {
      $('view-problems').innerHTML = '<div class="all-good">✓ 没有发现问题</div>';
      renderGutter(); renderMarks();
      return;
    }
    $('view-problems').innerHTML = diagnostics.map((d, i) => {
      const caretHtml = d.frame ? ' '.repeat(Math.max(0, d.col - 1)) +
        '<span class="diag-caret">' + '^'.repeat(Math.max(1, (d.endcol || d.col + 1) - d.col)) + '</span>' : '';
      return `<div class="diag ${d.severity}" data-i="${i}">
        <div class="diag-head">
          <span class="diag-sev">${esc(d.severity)}</span>
          <span class="diag-code">${esc(d.code)}</span>
          <span class="diag-loc">${esc(d.filename || 'main.bc')}:${d.line}:${d.col}</span>
        </div>
        <div class="diag-msg">${esc(d.message)}</div>
        ${d.frame ? `<div class="diag-frame">${esc(d.frame)}\n${caretHtml}</div>` : ''}
        ${d.hint ? `<div class="diag-hint">提示：${esc(d.hint)}</div>` : ''}
      </div>`;
    }).join('');
    $('view-problems').querySelectorAll('.diag').forEach(el => el.addEventListener('click', () => {
      const d = diagnostics[+el.dataset.i];
      jumpTo(d.line, d.col);
    }));
    renderGutter();
    renderMarks();
  }
  function jumpTo(line, col) {
    const p = lineStart(line) + Math.max(0, col - 1);
    ta.focus(); ta.setSelectionRange(p, p);
    const top = (line - 4) * LINE_H;
    ta.scrollTop = Math.max(0, top);
    refresh();
  }

  /* ---------------- actions ---------------- */
  async function ensureOnline() {
    if (online) return true;
    if (await connect()) { await bootMetadata(); return true; }
    return false;
  }
  async function doCheck(quiet) {
    if (!online) { if (!quiet) appendOut('× 未连接编译器服务 — ' + START_HINT, 'err'); return null; }
    try {
      const r = await api('/api/check', { code: ta.value, filename: 'main.bc' });
      renderDiagnostics(r.diagnostics);
      if (r.mode) $('st-mode').textContent = 'mode: ' + r.mode;
      if (r.c) $('c-code').textContent = r.c;
      if (!quiet && !r.diagnostics.length) appendOut('✓ 检查通过', 'ok');
      return r;
    } catch (e) { if (!quiet) appendOut('× ' + e.message, 'err'); return null; }
  }
  async function doRun() {
    if (busy) return;
    setTab('output');
    if (!await ensureOnline()) { appendOut('× 未连接编译器服务 — ' + START_HINT, 'err'); return; }
    setBusy(true);
    setTab('output');
    out('');
    appendOut('$ because run main.bc', 'note');
    try {
      const r = await api('/api/run', { code: ta.value, filename: 'main.bc' });
      renderDiagnostics(r.diagnostics);
      if (r.c) $('c-code').textContent = r.c;
      if (r.mode) $('st-mode').textContent = 'mode: ' + r.mode;
      (r.stdout || '').split('\n').forEach(l => appendOut(l));
      if (r.stderr) r.stderr.split('\n').forEach(l => appendOut(l, 'err'));
      if (r.note) appendOut(r.note, 'note');
      if (r.diagnostics.length) appendOut('× 编译失败，见「问题」面板', 'err');
      else appendOut(`✓ 完成  ${r.elapsed || 0} ms`, 'ok');
    } catch (e) { appendOut('× ' + e.message, 'err'); }
    setBusy(false);
  }
  async function doEmit() {
    setTab('c');
    if (!await ensureOnline()) { $('c-code').textContent = '// 未连接编译器服务 — ' + START_HINT; return; }
    try {
      const r = await api('/api/emit', { code: ta.value, filename: 'main.bc' });
      $('c-code').textContent = r.c || '// 有错误，暂无生成的 C';
      renderDiagnostics(r.diagnostics);
    } catch (e) { $('c-code').textContent = '// ' + e.message; }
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
    popupAnchor = caretXY();
    popup.style.left = Math.max(8, Math.min(popupAnchor.x, $('code-area').clientWidth - 240)) + 'px';
    popup.style.top = popupAnchor.y + 'px';
    popup.hidden = false;
    drawPopup();
    return true;
  }
  function drawPopup() {
    popup.innerHTML = '<div class="chead">Tab 接受 · ↑↓ 选择 · Esc 关闭</div>' +
      items.map((it, i) => `<div class="citem ${i === sel ? 'sel' : ''}" data-i="${i}">
        <span class="ckind ${it.kind}"></span>
        <span class="clabel">${esc(it.label)}</span>
        <span class="cdetail">${esc(it.kind === 'setting' || it.kind === 'value' ? (it.detail || it.kind) : it.kind)}</span>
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
    const from = lineStart(it.line) + it.start;
    ta.setRangeText(it.insert, from, p, 'end');
    hidePopup(); refresh(); scheduleCheck();
  }
  async function requestComplete() {
    const p = posOf(caret());
    try {
      const r = await api('/api/complete', { code: ta.value, line: p.line, col: p.col });
      showPopup(r.items || []);
    } catch (e) { hidePopup(); }
  }

  /* ---------------- events ---------------- */
  function scheduleCheck() {
    clearTimeout(checkTimer);
    checkTimer = setTimeout(() => doCheck(true), 450);
  }
  ta.addEventListener('input', () => { refresh(); hidePopup(); scheduleCheck(); });
  ta.addEventListener('scroll', () => {
    hl.scrollTop = ta.scrollTop; hl.scrollLeft = ta.scrollLeft;
    renderGutter(); renderMarks();
  });
  ta.addEventListener('click', () => { refresh(); hidePopup(); });
  ta.addEventListener('keyup', e => {
    if (['ArrowUp','ArrowDown','ArrowLeft','ArrowRight','Home','End','PageUp','PageDown'].includes(e.key)) refresh();
  });
  ta.addEventListener('keydown', e => {
    if (!popup.hidden) {
      if (e.key === 'ArrowDown') { e.preventDefault(); sel = (sel + 1) % items.length; drawPopup(); return; }
      if (e.key === 'ArrowUp') { e.preventDefault(); sel = (sel - 1 + items.length) % items.length; drawPopup(); return; }
      if (e.key === 'Enter') { e.preventDefault(); accept(); return; }
      if (e.key === 'Escape') { e.preventDefault(); hidePopup(); return; }
      if (e.key === 'Tab') { e.preventDefault(); sel = (sel + 1) % items.length; drawPopup(); return; }
    }
    if (e.key === 'Tab' && !online) {
      e.preventDefault();
      const p = caret();
      ta.setRangeText('  ', p, p, 'end');
      refresh(); return;
    }
    if (e.key === 'Tab' || (e.ctrlKey && e.code === 'Space')) { e.preventDefault(); requestComplete(); return; }
    if (e.key === 'Enter' && e.ctrlKey) { e.preventDefault(); doRun(); return; }
    if (e.key === 'F7') { e.preventDefault(); doCheck(false); return; }
  });

  $('btn-run').addEventListener('click', doRun);
  $('btn-check').addEventListener('click', () => { setTab('problems'); doCheck(false); });
  $('btn-c').addEventListener('click', doEmit);
  $('btn-clear').addEventListener('click', () => out(''));
  $('btn-retry').addEventListener('click', async () => {
    $('conn-msg').textContent = '正在连接…';
    if (await connect()) { await bootMetadata(); doCheck(true); appendOut('✓ 已连接编译器服务', 'ok'); }
    else appendOut('× 仍未连接 — ' + START_HINT, 'err');
  });
  document.querySelectorAll('.tab').forEach(t => t.addEventListener('click', () => setTab(t.dataset.tab)));
  $('btn-theme').addEventListener('click', () => {
    const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem('bc-theme', next); } catch (e) {}
  });
  $('examples').addEventListener('change', async e => {
    const name = e.target.value;
    if (!name) return;
    try {
      const r = await api('/api/example?name=' + encodeURIComponent(name));
      ta.value = r.code; ta.scrollTop = 0;
      $('st-file').textContent = name;
      out(''); refresh(); doCheck(true);
    } catch (err) { appendOut('× ' + err.message, 'err'); }
  });

  /* ---------------- boot ---------------- */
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
    } catch (e) { appendOut('× ' + e.message, 'err'); return false; }
  }
  async function boot() {
    try { const t = localStorage.getItem('bc-theme'); if (t) document.documentElement.dataset.theme = t; } catch (e) {}
    if (await connect()) await bootMetadata();
    else appendOut('× 未连接编译器服务 — ' + START_HINT, 'err');
    if (!ta.value) {
      try {
        const r = await api('/api/example?name=hello.bc');
        ta.value = r.code;
      } catch (e) {
        ta.value = 'set mode easy\nset opt 3\n\nfn main()\n    "hello, because" -> out\n';
      }
    }
    refresh();
    if (online) doCheck(true);
    ta.focus();
  }
  boot();
})();
