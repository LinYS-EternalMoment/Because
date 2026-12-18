#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Browser-level check for the Because editor GUI (layout, palette, find, zoom, panel)."""
import base64
import json
import os
import sys
import time
import urllib.request
import websocket

CDP = "http://127.0.0.1:9222"
URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:7788/"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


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

    def shot(self, name):
        data = self.call("Page.captureScreenshot", format="png")["data"]
        p = os.path.join(ROOT, name)
        open(p, "wb").write(base64.b64decode(data))
        return p


def click(d, sel):
    d.js("document.querySelector(%s).click()" % json.dumps(sel))


def main():
    pages = [t for t in json.load(urllib.request.urlopen(CDP + "/json")) if t.get("type") == "page"]
    if not pages:
        print("no page target"); return 1
    d = Dev(pages[0]["webSocketDebuggerUrl"])
    d.call("Page.enable"); d.call("Runtime.enable")
    d.call("Page.navigate", url=URL)
    time.sleep(2.5)

    failed = []

    def check(name, cond, extra=""):
        print(("  PASS  " if cond else "  FAIL  ") + name + (("  " + str(extra)) if extra else ""))
        if not cond:
            failed.append(name)

    # ---- layout / visual layers ----
    s = d.js("""({
      welcome: !!document.querySelector('.welcome'),
      filetab: !!document.querySelector('.filetab.active'),
      fname: document.getElementById('ft-name').textContent,
      curline: document.querySelectorAll('.mark.curline').length,
      gutter: document.querySelectorAll('.gline').length,
      ch: getComputedStyle(document.documentElement).getPropertyValue('--ch').trim(),
      tabs: document.querySelectorAll('.tab').length,
      status: document.getElementById('st-lines').textContent,
      version: document.getElementById('ver').textContent
    })""")
    print("\n[界面骨架]", s)
    check("欢迎空态卡片", s["welcome"])
    check("文件标签与行号", s["filetab"] and s["gutter"] > 5)
    check("当前行高亮", s["curline"] == 1)
    check("缩进参考线度量", s["ch"].endswith("px") and float(s["ch"][:-2]) > 4)
    check("状态栏行数", "行" in s["status"])

    # ---- command palette ----
    click(d, "#btn-help")
    time.sleep(0.3)
    s = d.js("""({open: !document.getElementById('cmd-overlay').hidden,
                  rows: document.querySelectorAll('.crow').length,
                  keys: document.querySelectorAll('.crow kbd').length})""")
    print("[命令面板]", s)
    check("命令面板打开且含快捷键", s["open"] and s["rows"] >= 10 and s["keys"] >= 8)
    d.shot(".gui-palette.png")
    d.js("""(()=>{const i=document.getElementById('cmd-input');i.value='查找';
             i.dispatchEvent(new Event('input',{bubbles:true}));})()""")
    time.sleep(0.2)
    n = d.js("document.querySelectorAll('.crow').length")
    check("命令面板搜索过滤", 1 <= n <= 3, n)
    d.js("""document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true,cancelable:true}))""")
    time.sleep(0.2)
    check("Esc 关闭命令面板", d.js("document.getElementById('cmd-overlay').hidden"))

    # ---- find bar ----
    click(d, "#btn-find")
    d.js("""(()=>{const i=document.getElementById('find-input');i.value='out';
             i.dispatchEvent(new Event('input',{bubbles:true}));})()""")
    time.sleep(0.5)
    s = d.js("""({open: !document.getElementById('findbar').hidden,
                  marks: document.querySelectorAll('.findmark').length,
                  count: document.getElementById('find-count').textContent})""")
    print("[查找条]", s)
    check("查找条与匹配高亮", s["open"] and s["marks"] >= 2 and s["count"] != "0 / 0")
    click(d, "#find-next")
    check("跳转到下一个匹配", d.js("document.getElementById('find-count').textContent").startswith("2"))
    click(d, "#find-close")
    time.sleep(0.2)
    check("关闭查找条", d.js("document.getElementById('findbar').hidden") and
          d.js("document.querySelectorAll('.findmark').length") == 0)

    # ---- font zoom ----
    click(d, "#btn-font-lg")
    time.sleep(0.3)
    s = d.js("""({size: getComputedStyle(document.documentElement).getPropertyValue('--code-size').trim(),
                  zoom: document.getElementById('fb-zoom').textContent,
                  lineh: getComputedStyle(document.documentElement).getPropertyValue('--line-h').trim()})""")
    print("[字号]", s)
    check("字号放大并同步状态", s["size"] == "14.5px" and s["zoom"] == "107%" and s["lineh"] != "")
    click(d, "#btn-font-sm")

    # ---- splitter / panel ----
    d.js("document.getElementById('splitter').dispatchEvent(new MouseEvent('dblclick',{bubbles:true}))")
    time.sleep(0.2)
    check("分割条双击重置", d.js("document.getElementById('split').style.getPropertyValue('--panel-w')") == "")
    click(d, "#btn-panel")
    time.sleep(0.3)
    check("面板可收起", d.js("document.getElementById('split').classList.contains('collapsed')"))
    click(d, "#btn-panel")
    time.sleep(0.3)
    check("面板可展开", not d.js("document.getElementById('split').classList.contains('collapsed')"))

    # ---- C view ----
    click(d, "#btn-c")
    time.sleep(1.2)
    s = d.js("""({lines: document.getElementById('c-lines').textContent.split('\\n').length,
                  code: document.getElementById('c-code').textContent.length,
                  spans: document.querySelectorAll('#c-code span').length})""")
    print("[生成的 C]", s)
    check("C 行号与高亮", s["lines"] > 10 and s["code"] > 100 and s["spans"] > 5)

    # ---- diagnostics + filter ----
    d.js("""(()=>{const t=document.getElementById('code');
       t.value='set mode easy\\nfn main()\\n    let x = \\n';
       t.dispatchEvent(new Event('input'));
       document.querySelector('[data-tab="problems"]').click();})()""")
    time.sleep(2.2)
    s = d.js("""({cards: document.querySelectorAll('.diag').length,
                  filters: document.querySelectorAll('.pfilter').length,
                  errLines: document.querySelectorAll('.gline.err').length,
                  badge: document.getElementById('badge').textContent})""")
    print("[问题面板]", s)
    check("诊断卡片 / 过滤器 / 行标注", s["cards"] >= 1 and s["filters"] == 3 and s["errLines"] >= 1)
    d.shot(".gui-diagnostics.png")

    # ---- theme ----
    click(d, "#btn-theme")
    time.sleep(0.4)
    s = d.js("""({theme: document.documentElement.dataset.theme,
                  bg: getComputedStyle(document.body).backgroundColor,
                  toast: document.querySelectorAll('.toast').length})""")
    print("[主题]", s)
    check("浅色主题与 Toast", s["theme"] == "light" and s["toast"] >= 1)
    d.shot(".gui-light.png")
    click(d, "#btn-theme")

    # ---- run ----
    d.js("""(()=>{const t=document.getElementById('code');
       t.value='set mode easy\\nfn main() { f\\\"GUI={1+2}\\\" -> out }';
       t.dispatchEvent(new Event('input'));})()""")
    time.sleep(0.6)
    click(d, "#btn-run")
    time.sleep(3)
    s = d.js("""({out: document.getElementById('view-output').textContent,
                  time: document.getElementById('st-time').textContent,
                  busy: document.getElementById('btn-run').disabled})""")
    print("[运行]", repr(s["out"])[:200], s["time"])
    check("运行输出与耗时", "GUI=3" in s["out"] and "ms" in s["time"] and not s["busy"])

    print("\nGUI 检查:", "全部通过" if not failed else "失败 " + ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
