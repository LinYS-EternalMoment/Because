#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v0.8 IDE editor checks (structure-level, no browser required).

Verifies the editor shell ships the full IDE feature set: reliable undo/redo,
multi-document tabs, goto-line, find & replace, symbol outline & snippets,
breadcrumbs, word highlight, folding, zen mode and run history -- while
keeping the gold/Tailwind design contract and existing DOM hooks intact.
"""
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
html = open(os.path.join(ROOT, "editor", "index.html"), encoding="utf-8").read()
js = open(os.path.join(ROOT, "editor", "app.js"), encoding="utf-8").read()
css = open(os.path.join(ROOT, "editor", "style.css"), encoding="utf-8").read()
css_code = re.sub(r"/\*.*?\*/", "", css, flags=re.S)

passed = failed = 0


def check(name, cond, extra=""):
    global passed, failed
    if cond:
        passed += 1; print(f"  PASS  {name}")
    else:
        failed += 1; print(f"  FAIL  {name}: {extra}")


print("\n[1] 撤销 / 重做（基础正确性）")
check("历史栈结构存在", "const HIST" in js and "HIST_LIMIT" in js)
check("histPush/histRestore 实现", "function histPush" in js and "function histRestore" in js)
check("undo/redo 函数", "function undo" in js and "function redo" in js)
check("统一编辑入口 applyEdit", "function applyEdit" in js and js.count("applyEdit(") >= 10)
check("Ctrl+Z 绑定", "k === 'z'" in js and "undo()" in js)
check("Ctrl+Shift+Z / Ctrl+Y 重做", "'y'" in js and "redo()" in js)
check("键盘输入记录历史", "histPush(false)" in js)
check("programmatic 编辑锁", "HIST.lock = true" in js and "HIST.lock = false" in js)

print("\n[2] 多标签工作区")
check("docs 数组与 activeDoc", re.search(r"let docs = \[\], activeDoc", js))
check("新建 / 切换 / 关闭函数", all(f"function {f}" in js for f in ("newDoc", "switchDoc", "closeDoc", "openTab")))
check("会话持久化 localStorage", "bc-docs" in js and "persistDocs" in js)
check("Ctrl+N / Ctrl+W / Ctrl+Tab", all(k in js for k in ("k === 'n'", "k === 'w'", "k === 'tab'")))
check("tabs-strip 容器", 'id="tabs-strip"' in html)
check("新建标签按钮", 'id="btn-newtab"' in html)
check("多文件拖放", "loadLocalFiles" in js and "multiple" in html)
check("活动标签保留 ft-name", 'id="ft-name"' in js and 'class="filetab ${isActive ? \'active\'' in js and 'id="ft-dot"' in js)

print("\n[3] 效率工具")
check("转到行 Ctrl+G", "function showGoto" in js and 'id="goto-overlay"' in html)
check("goto 行:列解析", r"(\d+)(?::(\d+))?" in js)
check("查找替换 Ctrl+H", "function doReplace" in js and 'id="replace-row"' in html)
check("区分大小写", "findCase" in js and 'id="find-case"' in html)
check("全部替换从后往前", "count - 1; i >= 0" in js)
check("符号大纲解析", "function parseSymbols" in js and "function renderOutline" in js)
check("大纲识别 fn/type/const", all(k in js for k in ("SYMBOL_RE", "TYPE_RE", "DEFINE_RE")))
check("大纲过滤框", 'id="outline-filter"' in html and 'id="outline-list"' in html)
check("Ctrl+Shift+O 大纲快捷键", "e.shiftKey && k === 'o'" in js)
check("代码片段展开", "const SNIPPETS" in js and "function trySnippet" in js)
check("片段含 fn/for/if/main", all(k in js for k in ("'fn':", "'for':", "'if':", "'main':")))
check("Tab 优先展开片段", "if (trySnippet()) return;" in js)
check("Ctrl+D 选择下一个匹配", "function selectNextMatch" in js and "e.shiftKey && k === 'd'" in js)
check("命令面板 @ 符号跳转", "raw.startsWith('@')" in js and "parseSymbols(ta.value)" in js)

print("\n[4] IDE 质感")
check("面包屑 crumb-seg", "crumb-file" in html and "crumb-symbol" in html and "function updateCrumb" in js)
check("当前词高亮", "function updateWordHighlight" in js and "wordmark" in css_code)
check("gotoLine 实现", "function gotoLine" in js)
check("代码折叠", all(k in js for k in ("computeFolds", "toggleFold", "foldRanges")))
check("折叠遮罩层", 'id="fold-layer"' in html and ".fold-cover" in css_code)
check("gutter 折叠箭头", "fold-arrow" in js and "fold-arrow" in css_code)
check("专注模式", "function toggleZen" in js and "app.zen" in css_code and 'id="btn-zen"' in html)
check("F11 切换 zen", "e.key === 'F11'" in js)
check("运行历史", "runHistory" in js and "function showRunHistory" in js and ".hist-item" in css_code)

print("\n[5] 设计契约保持")
check("CSS 无真实渐变", "gradient" not in css_code)
check("CSS 无 backdrop-filter", "backdrop-filter" not in css_code)
check("金色令牌仍在", "--primary: 42 88% 56%" in css)
check("浅色主题仍在", '[data-theme="light"]' in css)
check("data-slot 语义齐全", all(f'"{s}"' in html + js or f"'{s}'" in js for s in
      ("button", "badge", "tabs-list", "tabs-trigger", "input", "command", "toast")))
check("保留既有 DOM 钩子", all(x in html for x in
      ('id="code"', 'id="find-input"', 'id="cmd-overlay"', 'id="splitter"', 'id="badge"')))

print("\n[6] JS 语法")
p = subprocess.run(["node", "-c", os.path.join(ROOT, "editor", "app.js")],
                   capture_output=True, text=True)
check("app.js 语法正确", p.returncode == 0, p.stderr[:300])

print(f"\n结果: {passed} 通过 / {failed} 失败")
sys.exit(1 if failed else 0)
