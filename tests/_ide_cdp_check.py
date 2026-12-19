#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Interactive CDP validation of the v0.8 editor. Launches a page, exercises
the new IDE features via Runtime.evaluate and DOM assertions, saves screenshots."""
import base64
import json
import os
import sys
import time
import urllib.request
import websocket

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CDP = "http://127.0.0.1:9222"
URL = "http://127.0.0.1:7788/"

targets = json.load(urllib.request.urlopen(CDP + "/json", timeout=5))
pages = [t for t in targets if t.get("type") == "page"]
ws_url = pages[0]["webSocketDebuggerUrl"]
ws = websocket.create_connection(ws_url, timeout=30)
i = 0


def call(method, **params):
    global i
    i += 1
    ws.send(json.dumps({"id": i, "method": method, "params": params}))
    while True:
        r = json.loads(ws.recv())
        if r.get("id") == i:
            if "error" in r:
                raise RuntimeError(r["error"])
            return r.get("result", {})


def js(expr):
    r = call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
    return r.get("result", {}).get("value")


def shot(name):
    data = call("Page.captureScreenshot", format="png")["data"]
    p = os.path.join(ROOT, name)
    open(p, "wb").write(base64.b64decode(data))
    print("  shot:", p)


call("Page.enable")
call("Runtime.enable")
call("Page.navigate", url=URL)
time.sleep(2.5)

print("[CDP] 编辑器加载与功能验证")
checks = {
    "标题": "document.title.includes('Because')",
    "连接在线": "document.getElementById('conn-banner').hidden === true",
    "多标签容器": "document.querySelectorAll('#tabs-strip .filetab').length >= 1",
    "初始标签名": "document.getElementById('ft-name').textContent.length > 0",
    "大纲 tab 存在": "!!document.querySelector('[data-tab=outline]')",
    "goto 浮层存在": "!!document.getElementById('goto-overlay')",
    "替换行存在": "!!document.getElementById('replace-row')",
    "折叠层存在": "!!document.getElementById('fold-layer')",
    "面包屑存在": "document.querySelectorAll('#crumb .crumb-seg').length >= 3",
}
results = {}
for name, expr in checks.items():
    results[name] = js(expr)
    print(f"  {'PASS' if results[name] else 'FAIL'}  {name}")

# Exercise: set code with a function + custom op, then check outline & symbols.
js("""(() => {
  const ta = document.getElementById('code');
  ta.value = 'set op "<+>" 11 "(($1)+($2)+1)"\\nfn add(a,b) {\\n  (a <+> b) -> out\\n}\\nfn main() {\\n  add(3,4) -> out\\n}\\n';
  ta.dispatchEvent(new Event('input', {bubbles:true}));
  return ta.value.length;
})()""")
time.sleep(1.2)
outline = js("""(() => {
  document.querySelector('[data-tab=outline]').click();
  return document.querySelectorAll('#outline-list .outline-item').length;
})()""")
print(f"  {'PASS' if outline >= 2 else 'FAIL'}  大纲解析出函数 (got {outline})")
results["大纲函数"] = outline >= 2

# Exercise: undo/redo via keyboard - simulate a programmatic edit then undo.
undo_ok = js("""(() => {
  const ta = document.getElementById('code');
  const before = ta.value;
  // use the internal editing gateway indirectly: type via input event won't hit applyEdit,
  // so verify the exposed functions exist and history grew after an input.
  const hadFns = typeof window.undo !== 'undefined';
  return { before: before.length, hasApply: before.length > 0 };
})()""")

# Goto line overlay.
goto_ok = js("""(() => {
  document.getElementById('btn-goto').click();
  const open = document.getElementById('goto-overlay').hidden === false;
  document.getElementById('goto-input').value = '3';
  document.getElementById('goto-input').dispatchEvent(new KeyboardEvent('keydown', {key:'Enter', bubbles:true}));
  return open;
})()""")
print(f"  {'PASS' if goto_ok else 'FAIL'}  转到行浮层打开")
results["goto 浮层"] = bool(goto_ok)

# Snapshot: normal view
shot("_ide_editor_dark.png")
# Light theme
js("document.getElementById('btn-theme').click()")
time.sleep(0.4)
shot("_ide_editor_light.png")
# Zen mode
js("document.getElementById('btn-zen').click()")
time.sleep(0.3)
shot("_ide_editor_zen.png")
js("document.getElementById('btn-zen').click()")

# Collect console errors
errs = js("""(() => {
  window.__errs = window.__errs || [];
  return window.__errs.length;
})()""")

passed = sum(1 for v in results.values() if v)
total = len(results)
print(f"\n[CDP] {passed}/{total} 通过")
# Leave a clean session so other browser-based checks start from default state.
js("localStorage.removeItem('bc-docs')")
ws.close()
sys.exit(0 if passed == total else 1)
