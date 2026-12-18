#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Check that the editor shell connects to the compiler service from every
common opening mode: Because-served page, plain file:// page, and offline."""
import json
import sys
import time
import urllib.request
import websocket

CDP = "http://127.0.0.1:9222"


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
        return self.call("Runtime.evaluate", expression=expr, returnByValue=True,
                         awaitPromise=True).get("result", {}).get("value")


STATE = """({
  banner: !document.getElementById('conn-banner').hidden,
  msg: document.getElementById('conn-msg').textContent,
  state: document.getElementById('st-state').textContent,
  codeLen: document.getElementById('code').value.length,
  examples: document.getElementById('examples').options.length,
  ver: document.getElementById('ver').textContent,
  output: document.getElementById('view-output').textContent,
  cards: document.querySelectorAll('.diag').length
})"""


def main():
    pages = [t for t in json.load(urllib.request.urlopen(CDP + "/json"))
             if t.get("type") == "page"]
    if not pages:
        print("no page target"); return 1
    d = Dev(pages[0]["webSocketDebuggerUrl"])
    d.call("Page.enable"); d.call("Runtime.enable")

    scenarios = [
        ("同源页面 (because.exe ui)", "http://127.0.0.1:7788/", True),
        ("独立文件 (file://)", "file:///G:/code/Because/editor/index.html", True),
        ("服务不存在 (?api 指向空端口)", "http://127.0.0.1:7788/?api=http://127.0.0.1:9999", False),
    ]
    failed = []
    for name, url, expect_online in scenarios:
        d.call("Page.navigate", url=url)
        time.sleep(3)
        s = d.js(STATE)
        print("\n[%s]" % name)
        print(" ", s)
        if expect_online:
            good = (not s["banner"] and s["examples"] > 1 and s["ver"]
                    and s["codeLen"] > 0 and "Failed to fetch" not in s["output"])
        else:
            good = (s["banner"] and "未连接" in s["msg"]
                    and "Failed to fetch" not in s["output"])
        if not good:
            failed.append(name)

    # after returning to a good URL, the editor must recover
    d.call("Page.navigate", url="http://127.0.0.1:7788/")
    time.sleep(2.5)
    s = d.js(STATE)
    print("\n[恢复]", s)
    if s["banner"] or not s["ver"]:
        failed.append("恢复")

    print("\n连接性检查:", "通过" if not failed else "失败 " + ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
