#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deep CDP interaction tests (js-dispatched events, reliable in headless)."""
import json
import os
import sys
import time
import urllib.request
import websocket

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
targets = json.load(urllib.request.urlopen("http://127.0.0.1:9222/json", timeout=5))
pages = [t for t in targets if t.get("type") == "page"]
ws = websocket.create_connection(pages[0]["webSocketDebuggerUrl"], timeout=30)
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
    return call("Runtime.evaluate", expression=expr, returnByValue=True,
                awaitPromise=True).get("result", {}).get("value")


def keydown(k, ctrl=False, shift=False):
    js(f"""(()=>{{const ta=document.getElementById('code');ta.focus();
        ta.dispatchEvent(new KeyboardEvent('keydown',{{key:'{k}',ctrlKey:{str(ctrl).lower()},
        shiftKey:{str(shift).lower()},bubbles:true,cancelable:true}}));}})()""")


def setcode(code):
    js("(()=>{const ta=document.getElementById('code');ta.value=" + json.dumps(code) +
       ";ta.dispatchEvent(new Event('input',{bubbles:true}));})()")


call("Page.enable"); call("Runtime.enable")
call("Network.enable"); call("Network.setCacheDisabled", cacheDisabled=True)
# Reload fresh to reset tabs (and bypass cached app.js)
call("Page.navigate", url="http://127.0.0.1:7788/?v=" + str(int(time.time())))
time.sleep(2.5)
results = {}


def check(name, cond, extra=""):
    results[name] = bool(cond)
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  {extra}" if extra else ""))


print("[CDP] 深度交互测试")

# --- undo/redo via js-dispatched Ctrl+Z / Ctrl+Shift+Z ---
setcode("fn main() {}\n")
time.sleep(0.6)
setcode("fn main() {}\nXYZ")   # programmatic edit pushes one history step
time.sleep(0.6)
before = js("document.getElementById('code').value")
keydown('z', ctrl=True); time.sleep(0.4)
after_undo = js("document.getElementById('code').value")
check("Ctrl+Z 撤销生效", after_undo != before and "XYZ" not in after_undo,
      f"{before!r} -> {after_undo!r}")
keydown('z', ctrl=True, shift=True); time.sleep(0.4)
after_redo = js("document.getElementById('code').value")
check("Ctrl+Shift+Z 重做生效", after_redo == before, repr(after_redo))

# --- snippet: fresh doc, type 'main', Tab ---
setcode("")
time.sleep(0.4)
js("""(()=>{const ta=document.getElementById('code');ta.focus();ta.setSelectionRange(0,0);
    document.execCommand && document.execCommand('insertText',false,'main');})()""")
# execCommand may not work; directly set + dispatch
js("""(()=>{const ta=document.getElementById('code');ta.value='main';ta.setSelectionRange(4,4);
    ta.dispatchEvent(new Event('input',{bubbles:true}));})()""")
time.sleep(0.3)
keydown('Tab'); time.sleep(0.4)
snip = js("document.getElementById('code').value")
check("片段 main 展开", "fn main()" in snip, repr(snip[:40]))

# --- multi-tab via js Ctrl+N / Ctrl+W ---
tabs_before = js("document.querySelectorAll('#tabs-strip .filetab').length")
keydown('n', ctrl=True); time.sleep(0.5)
tabs_after = js("document.querySelectorAll('#tabs-strip .filetab').length")
check("Ctrl+N 新建标签", tabs_after == tabs_before + 1, f"{tabs_before}->{tabs_after}")
newname = js("document.getElementById('ft-name').textContent")
check("新标签是 untitled", "untitled" in newname, newname)
keydown('w', ctrl=True); time.sleep(0.5)
tabs_closed = js("document.querySelectorAll('#tabs-strip .filetab').length")
check("Ctrl+W 关闭标签", tabs_closed == tabs_before, f"{tabs_after}->{tabs_closed}")

# --- find & replace (ensure single clean tab first) ---
setcode("alpha\nalpha\nbeta\n")
time.sleep(0.5)
keydown('h', ctrl=True); time.sleep(0.4)
find_open = js("document.getElementById('findbar').hidden === false && document.getElementById('replace-row').hidden === false")
check("Ctrl+H 打开替换行", find_open)
js("""(()=>{const f=document.getElementById('find-input'),r=document.getElementById('replace-input');
    f.value='alpha';f.dispatchEvent(new Event('input',{bubbles:true}));
    r.value='omega';r.dispatchEvent(new Event('input',{bubbles:true}));})()""")
time.sleep(0.3)
js("document.getElementById('replace-all').click()")
time.sleep(0.4)
replaced = js("document.getElementById('code').value")
check("全部替换生效", replaced.count("omega") == 2 and "alpha" not in replaced, repr(replaced))

# --- folding: clean single tab with braces ---
setcode("fn main() {\n  x -> out\n}\n")
time.sleep(0.5)
# scroll handler renders gutter/marks directly (not via throttled RAF in bg tabs)
js("document.getElementById('code').dispatchEvent(new Event('scroll'))")
time.sleep(0.2)
folds = js("document.querySelectorAll('#gutter-inner .fold-arrow').length")
check("折叠箭头出现", folds >= 1, f"arrows={folds}")
if folds:
    js("document.querySelector('#gutter-inner .fold-arrow').click()")
    time.sleep(0.3)
    covers = js("document.querySelectorAll('#fold-layer .fold-cover').length")
    check("折叠遮罩出现", covers >= 1, f"covers={covers}")

# --- goto line ---
keydown('g', ctrl=True); time.sleep(0.3)
goto_open = js("document.getElementById('goto-overlay').hidden === false")
check("Ctrl+G 打开转到行", goto_open)

passed = sum(results.values())
print(f"\n[CDP] {passed}/{len(results)} 通过")
# Leave a clean session so other browser-based checks start from default state.
js("localStorage.removeItem('bc-docs')")
ws.close()
sys.exit(0 if passed == len(results) else 1)
