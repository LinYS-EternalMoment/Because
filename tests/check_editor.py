#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Browser-level smoke test of the Because editor shell via Chrome DevTools Protocol."""
import base64
import json
import os
import sys
import time
import urllib.request
import websocket

CDP = "http://127.0.0.1:9222"
URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:7788/"


def targets():
    return json.load(urllib.request.urlopen(CDP + "/json"))


class Dev:
    def __init__(self, ws_url):
        self.ws = websocket.create_connection(ws_url, timeout=20)
        self.i = 0

    def call(self, method, **params):
        self.i += 1
        self.ws.send(json.dumps({"id": self.i, "method": method, "params": params}))
        while True:
            r = json.loads(self.ws.recv())
            if r.get("id") == self.i:
                if "error" in r:
                    raise RuntimeError(r["error"])
                return r.get("result", {})

    def js(self, expr):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True,
                      awaitPromise=True)
        return r.get("result", {}).get("value")


def main():
    pages = [t for t in targets() if t.get("type") == "page"]
    if not pages:
        print("no page target"); return 1
    d = Dev(pages[0]["webSocketDebuggerUrl"])
    d.call("Page.enable"); d.call("Runtime.enable")
    d.call("Page.navigate", url=URL)
    time.sleep(2)

    ok = d.js("document.getElementById('code').value.length")
    print("代码已加载:", ok, "字符")

    # --- diagnostics ---
    d.js("""(() => { const t=document.getElementById('code');
        t.value='set mode easy\\nfn main()\\n    let x = \\n';
        t.dispatchEvent(new Event('input'));
        document.querySelector('[data-tab="problems"]').click(); })()""")
    time.sleep(2.5)
    info = d.js("""({
        cards: document.querySelectorAll('.diag').length,
        sev: (document.querySelector('.diag-sev')||{}).textContent,
        code: (document.querySelector('.diag-code')||{}).textContent,
        hint: (document.querySelector('.diag-hint')||{}).textContent,
        errLines: document.querySelectorAll('.gline.err').length,
        marks: document.querySelectorAll('.mark.err').length,
        badge: document.getElementById('badge').textContent
    })""")
    print("诊断卡片:", info)
    assert info["cards"] >= 1 and info["code"].startswith("BC")
    assert info["errLines"] >= 1 and info["marks"] >= 1
    assert info["badge"] != "0"

    shot = d.call("Page.captureScreenshot", format="png")["data"]
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".diag-preview.png")
    open(p, "wb").write(base64.b64decode(shot))
    print("截图:", p)

    # --- Tab completion ---
    d.js("""(() => { const t=document.getElementById('code');
        t.value='set mode easy\\nfn main() { ou';
        t.focus(); t.setSelectionRange(t.value.length, t.value.length);
        t.dispatchEvent(new Event('input'));
        t.dispatchEvent(new KeyboardEvent('keydown',{key:'Tab',bubbles:true,cancelable:true})); })()""")
    time.sleep(1.2)
    comp = d.js("""({
        open: !document.getElementById('complete').hidden,
        items: [...document.querySelectorAll('.citem .clabel')].map(e=>e.textContent),
        head: (document.querySelector('.chead')||{}).textContent
    })""")
    print("Tab 补全:", comp)
    assert comp["open"] and "out" in comp["items"]

    # accept with Enter
    d.js("""document.getElementById('code').dispatchEvent(
        new KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true}))""")
    time.sleep(0.4)
    val = d.js("document.getElementById('code').value")
    print("接受补全后:", repr(val))
    assert val.endswith("out")

    # --- pocoment association: Tab expands a signature line in place ---
    d.js("""(() => { const t=document.getElementById('code');
        t.value='set pocoment\\nfn main() {\\n  let x = 7\\n  because x > 0 so "positive" -> out\\n  bec.*\\n}\\n';
        t.focus();
        const p = t.value.indexOf('bec.*') + 5;
        t.setSelectionRange(p, p);
        t.dispatchEvent(new Event('input'));
        t.dispatchEvent(new KeyboardEvent('keydown',{key:'Tab',bubbles:true,cancelable:true})); })()""")
    time.sleep(1.3)
    assoc = d.js("""({
        open: !document.getElementById('complete').hidden,
        items: [...document.querySelectorAll('.citem .clabel')].map(e=>e.textContent),
        assoc: document.querySelectorAll('.ckind.assoc').length
    })""")
    print("pocoment 关联补全:", assoc)
    assert assoc["open"] and assoc["assoc"] >= 1
    assert any(i.startswith("because x > 0") for i in assoc["items"])
    d.js("""document.getElementById('code').dispatchEvent(
        new KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true}))""")
    time.sleep(0.4)
    val = d.js("document.getElementById('code').value")
    print("接受关联后:", repr(val))
    assert "bec.*" not in val and 'because x > 0 -> "positive" -> out' in val
    assert val.splitlines()[4].strip().startswith("because x > 0")

    # --- theme toggle ---
    d.js("document.getElementById('btn-theme').click()")
    theme = d.js("document.documentElement.dataset.theme")
    print("主题切换:", theme)
    assert theme == "light"
    d.js("document.getElementById('btn-theme').click()")

    print("\n编辑器端到端检查通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
