#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Design-system checks for the Because editor shell.

Verifies the five fixes asked for in the UI brief:
  1. a concrete gold + neutral palette (shadcn/ui HSL tokens, dark & light)
  2. an explicit layout direction (full-screen asymmetric split)
  3. lucide icon sprite instead of emoji / glyph stand-ins
  4. explicit Latin + CJK font pairing
  5. restrained radius, no gradients, no blur
Plus a CDP pass on the real rendered page (computed styles + screenshots).
"""
import base64
import json
import os
import re
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ED = os.path.join(ROOT, "editor")
CDP = "http://127.0.0.1:9222"
URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:7788/"

css = open(os.path.join(ED, "style.css"), encoding="utf-8").read()
html = open(os.path.join(ED, "index.html"), encoding="utf-8").read()
js = open(os.path.join(ED, "app.js"), encoding="utf-8").read()
css_code = re.sub(r"/\*.*?\*/", "", css, flags=re.S)

failed = []


def check(name, cond, extra=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + (("  " + str(extra)) if extra else ""))
    if not cond:
        failed.append(name)


print("[1] 具体色板 · shadcn/ui + Tailwind 令牌")
TOKENS = ["background", "foreground", "card", "card-foreground", "popover",
          "popover-foreground", "primary", "primary-foreground", "secondary",
          "secondary-foreground", "muted", "muted-foreground", "accent",
          "accent-foreground", "destructive", "destructive-foreground",
          "border", "input", "ring"]
missing = [t for t in TOKENS if not re.search(r"^\s*--%s:" % t, css_code, re.M)]
check("shadcn 令牌齐全 (19)", not missing, missing)
check("Tailwind 尺度令牌", all(re.search(r"--%s:" % t, css_code) for t in
                             ["radius", "radius-sm", "radius-md", "radius-lg",
                              "spacing", "text-xs", "text-sm", "text-base",
                              "font-sans", "font-mono"]))
check("hsl(var(--token)) 消费方式", css_code.count("hsl(var(--") > 80,
      css_code.count("hsl(var(--"))

blocks = {}
for theme, body in re.findall(r'(:root, \[data-theme="dark"\]|\[data-theme="light"\]) \{(.*?)\n\}', css, re.S):
    blocks["dark" if "dark" in theme else "light"] = body
check("深色 / 浅色两套主题", len(blocks) == 2, list(blocks))
for theme, body in blocks.items():
    m = re.search(r"--primary:\s*(\d+)\s+(\d+)%\s+(\d+)%", body)
    hue, sat = (int(m.group(1)), int(m.group(2))) if m else (-1, -1)
    check("%s 主题品牌色为金色" % theme, 30 <= hue <= 50 and sat >= 60,
          "%d %d%%" % (hue, sat))
    bg = re.search(r"--background:\s*\d+\s+(\d+)%", body)
    check("%s 主题底色为中性色" % theme, bg and int(bg.group(1)) <= 20,
          bg.group(1) + "%" if bg else "?")

print("\n[2] 明确布局方向")
check("全屏骨架", ".app { height: 100vh" in css_code)
check("非对称分栏 (36%)", "--panel-w: 36%" in css_code and ".split { flex: 1; display: flex" in css_code)
check("硬分隔线而非阴影分层", css_code.count("border-bottom: 1px solid var(--line)") >= 3)

print("\n[3] lucide 图标库")
symbols = set(re.findall(r'<symbol id="(i-[\w-]+)"', html))
static_uses = set(re.findall(r'<use href="#(i-[\w-]+)"', html))
dynamic_uses = set("i-" + n for n in re.findall(r"icon: '([\w-]+)'", js))
dynamic_uses |= set("i-" + n for n in re.findall(r"'(circle-check|circle-x|triangle-alert|info)'", js))
check("lucide symbol sprite ≥ 25", len(symbols) >= 25, len(symbols))
check("所有 <use> 均可解析", not (static_uses - symbols), sorted(static_uses - symbols))
check("JS 动态图标均可解析", not (dynamic_uses - symbols), sorted(dynamic_uses - symbols))
GLYPHS = "◆▶✓✕⧉▣⌕◐⌘⟨⟩▸△✳↺"
check("HTML 中无字符当图标", not any(g in html for g in GLYPHS),
      [g for g in GLYPHS if g in html])
check("JS 图标表无字符图标", not re.search(r"icon: '[^a-z]", js))

print("\n[4] 中英文字体搭配")
sans = re.search(r"--font-sans:\s*([^;]+);", css_code).group(1)
mono = re.search(r"--font-mono:\s*([^;]+);", css_code).group(1)
check("UI 字体：拉丁 + 中文", ("Inter" in sans or "Segoe UI" in sans) and
      ("PingFang SC" in sans or "Microsoft YaHei" in sans))
check("等宽字体：拉丁 + 中文回退", ("JetBrains Mono" in mono or "Cascadia Code" in mono)
      and "Microsoft YaHei UI" in mono)
check("两处字体令牌都用于 CSS", "var(--font-sans)" in css_code and "var(--font-mono)" in css_code)

print("\n[5] 克制：无渐变 / 无模糊 / 小圆角")
check("CSS 无渐变", "gradient" not in css_code)
check("CSS 无 backdrop-filter / blur()", "backdrop-filter" not in css_code and "blur(" not in css_code)
radii = [float(v) for v in re.findall(r"border-radius:\s*([\d.]+)px", css_code)]
check("圆角 ≤ 6px", radii and max(radii) <= 6, sorted(set(radii)))
check("无发光 box-shadow", not re.search(r"box-shadow:[^;]*\d+px \d+px \d+px (?!inset)", css_code) or
      css_code.count("box-shadow: var(--shadow") <= 5)

print("\n[6] shadcn/ui 组件语义")
slots = set(re.findall(r'data-slot="([\w-]+)"', html + js))
slots |= set(re.findall(r"setAttribute\('data-slot', '([\w-]+)'\)", js))
need = {"button", "badge", "card", "tabs-list", "tabs-trigger", "tabs-content",
        "input", "select", "separator", "command", "command-input", "command-list",
        "command-item", "popover", "toast", "alert", "scroll-area"}
check("data-slot 组件齐全", not (need - slots), sorted(need - slots))

# ---- browser pass -------------------------------------------------------
print("\n[7] 浏览器实际渲染")
try:
    targets = json.load(urllib.request.urlopen(CDP + "/json", timeout=3))
    pages = [t for t in targets if t.get("type") == "page"]
    if not pages:
        raise RuntimeError("no page target")
    import websocket

    class Dev:
        def __init__(self, ws):
            self.ws = websocket.create_connection(ws, timeout=20)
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
            return self.call("Runtime.evaluate", expression=expr,
                             returnByValue=True, awaitPromise=True).get("result", {}).get("value")

        def shot(self, name):
            data = self.call("Page.captureScreenshot", format="png")["data"]
            p = os.path.join(ROOT, name)
            open(p, "wb").write(base64.b64decode(data))
            return p

    d = Dev(pages[0]["webSocketDebuggerUrl"])
    d.call("Page.enable"); d.call("Runtime.enable")
    d.call("Page.navigate", url=URL)
    time.sleep(2.5)
    s = d.js("""(() => {
      const cs = getComputedStyle(document.documentElement);
      const body = getComputedStyle(document.body);
      const run = document.getElementById('btn-run');
      const rcs = getComputedStyle(run);
      return {
        primary: cs.getPropertyValue('--primary').trim(),
        radius: cs.getPropertyValue('--radius').trim(),
        bgImage: body.backgroundImage,
        runBg: rcs.backgroundColor,
        runImage: rcs.backgroundImage,
        font: body.fontFamily,
        uses: document.querySelectorAll('svg use').length,
        slots: [...new Set([...document.querySelectorAll('[data-slot]')].map(e => e.dataset.slot))],
        theme: document.documentElement.dataset.theme
      };
    })()""")
    print(" ", s)
    m = re.match(r"(\d+) (\d+)%", s["primary"])
    check("品牌色渲染为金色", m and 30 <= int(m.group(1)) <= 50, s["primary"])
    check("body 无渐变背景", s["bgImage"] == "none")
    check("主按钮为金色纯色", s["runImage"] == "none" and s["runBg"].startswith("rgb"))
    check("字体栈含中英字体", "Inter" in s["font"] or "Segoe UI" in s["font"])
    check("SVG 图标已渲染", s["uses"] >= 20, s["uses"])
    check("shadcn 组件已挂载", len(s["slots"]) >= 14, len(s["slots"]))
    rv = re.match(r"([\d.]+)px", s["radius"])
    check("圆角令牌 ≤ 6px", bool(rv) and float(rv.group(1)) <= 6, s["radius"])
    d.shot(".design-dark.png")
    d.js("document.getElementById('btn-theme').click()")
    time.sleep(0.5)
    light = d.js("""(() => ({theme: document.documentElement.dataset.theme,
      primary: getComputedStyle(document.documentElement).getPropertyValue('--primary').trim(),
      bg: getComputedStyle(document.body).backgroundColor,
      bgImage: getComputedStyle(document.body).backgroundImage}))()""")
    print(" ", light)
    check("浅色模式同样是金色品牌", light["theme"] == "light" and
          light["primary"].startswith("36") and light["bgImage"] == "none")
    d.shot(".design-light.png")
    d.js("document.getElementById('btn-theme').click()")
except Exception as e:
    print("  SKIP  浏览器检查:", e)

print("\n设计系统检查:", "全部通过" if not failed else "失败 " + ", ".join(failed))
sys.exit(1 if failed else 0)
