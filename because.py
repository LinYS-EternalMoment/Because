#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Because language compiler.

    .bc  ->  lex  ->  set/config pre-pass  ->  AST  ->  C  ->  native binary

No VM, no interpreter: generated programs are ordinary C compiled by the
system C compiler, so they run at native speed and talk to C directly.
"""
from __future__ import annotations

import argparse
import hashlib
import http.server
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass, field

FROZEN = getattr(sys, "frozen", False)
BUNDLE = getattr(sys, "_MEIPASS", None)          # PyInstaller onefile unpack dir
ROOT = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))
VERSION = "0.7.0"

# Every ceiling in the language is a `set` key. Defaults are deliberately
# enormous: they only exist to stop a runaway program from eating all memory.
# Python-side compiler ceilings:
I64_MAX = (1 << 63) - 1
I64_MIN = -(1 << 63)
LIMIT_KEYS = ("stack", "maxstr", "maxlist", "maxinput", "maxhttp", "maxpath",
              "maxtry", "maxarena", "imports", "stmts", "timeout", "complete", "ports")
# The subset forwarded to the C runtime through bc_limits():
RUNTIME_LIMITS = ("maxstr", "maxlist", "maxinput", "maxhttp", "maxpath",
                  "maxtry", "maxarena")
sys.setrecursionlimit(200000)

_LIMIT_SCAN = re.compile(
    r"(?m)^\s*(?:set|sit)\s+(" + "|".join(LIMIT_KEYS) + r")\s*[:=,]?\s*([0-9]+)\b")


def configure_limits(src="", overrides=None):
    """Limits live in the code (`set maxstr 999...`), not in the editor.
    Scanned before lexing so even import depth and parser guards obey them."""
    for m in _LIMIT_SCAN.finditer(src or ""):
        ACTIVE_LIMITS[m.group(1)] = int(m.group(2))
    if overrides:
        for k, v in overrides.items():
            if k in ACTIVE_LIMITS:
                try:
                    ACTIVE_LIMITS[k] = int(v)
                except (TypeError, ValueError):
                    pass
    return ACTIVE_LIMITS


def _find_dir(name):
    """Locate the bundled runtime/ or examples/ folder in both source and
    one-file-frozen builds. The bundled copies make because.exe self-contained."""
    if BUNDLE:
        p = os.path.join(BUNDLE, name)
        if os.path.isdir(p):
            return p
    p = os.path.join(ROOT, name)
    if os.path.isdir(p):
        return p
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), name)


RUNTIME_DIR = _find_dir("runtime")
EXAMPLES_DIR = _find_dir("examples")
EDITOR_DIR = _find_dir("editor")


# --------------------------------------------------------------------------
# diagnostics: structured, coloured, with hints
# --------------------------------------------------------------------------
@dataclass
class Diagnostic:
    severity: str = "error"        # error / warning / info
    code: str = "BC000"
    message: str = ""
    line: int = 0
    col: int = 0
    endcol: int = 0
    hint: str = ""
    frame: str = ""                # source line excerpt
    filename: str = ""

    def as_dict(self):
        return {"severity": self.severity, "code": self.code, "message": self.message,
                "line": self.line, "col": self.col, "endcol": self.endcol or self.col + 1,
                "hint": self.hint, "frame": self.frame, "filename": self.filename}


# rule table: (message pattern, error code, human hint)
HINT_RULES = [
    (r"未闭合的字符串", "BC101", '字符串缺少结束引号；检查是否漏了 " 或 \'，或用 \\" 转义内部的引号。'),
    (r"@ 后面需要常量名", "BC102", "@ 读取编译期常量，例如 set port 8080 后用 @port。"),
    (r"不认识的字符", "BC103", "只支持 ASCII 运算符；中文关键字请用 set alias <规范词> <你的词> 定义。"),
    (r"set 需要一个键", "BC201", "写法：set mode easy / set mode: easy / set mode = easy / set(\"mode\",\"easy\")。"),
    (r"alias 用法", "BC202", "例：set alias fn 函数，之后就能写 函数 main() { ... }。"),
    (r"set \{…\} 需要", "BC205", '批量设置写法：set {"mode": "core", "opt": 3}；等价于逐条 set。'),
    (r"in::-> 找不到库", "BC501", "官方库用 because libs 列出；本地库放源码同目录或 set libpath；网络库用 https:// 或 github:owner/repo/path.json。"),
    (r"in::-> 无法下载|in::-> 无法读取", "BC502", "检查 URL / 路径；set libtimeout 可调超时，set libnet off 会禁用网络库。"),
    (r"不是合法 JSON|顶层必须是", "BC503", "库必须是 JSON 对象；纯 set 配置对象也是合法库。"),
    (r"网络库被禁用", "BC504", "在代码里写 set libnet on 才允许导入网络第三方库。"),
    (r"超过 set libmax", "BC505", "提高 set libmax，或换用更小的库。"),
    (r"超过 set libdepth", "BC506", "检查库是否循环依赖，或提高 set libdepth。"),
    (r"mode 只能是", "BC203", "三个模式：easy（开发效率）、core（平衡）、raw（够底层）。"),
    (r"opt 只能是", "BC204", "opt 对应 C 编译器的 -O 级别，取值 0 / 1 / 2 / 3。"),
    (r"需要 '", "BC301", "检查括号、冒号或分号是否配对；set sep semi 时语句必须以 ; 结尾。"),
    (r"需要标识符", "BC302", "这里需要一个名字，例如 fn main() 或 let x = 1。"),
    (r"语句过多", "BC303", "通常是缺少 } / end，或缩进块的缩进不一致。"),
    (r"不允许缩进式块", "BC304", "改成 fn f() { ... }，或写 set block auto / set block indent。"),
    (r"冒号之后需要缩进块", "BC305", "冒号后面换行并缩进，例如：fn main():\\n    \"hi\" -> out"),
    (r"do 块缺少 end", "BC306", "words 风格必须成对：do ... end。"),
    (r"需要代码块", "BC307", "四种写法：{ }、: 加缩进、do...end、-> 表达式体。"),
    (r"内联 C 需要", "BC308", "在文件顶部加 set unsafe on，或改用 set mode raw。"),
    (r"三段式需要", "BC309", "C 风格循环：each (let i = 0; i < 10; i = i + 1) { ... }"),
    (r"表达式里出现意外的", "BC310", "检查表达式是否完整，或上一行是否缺少运算符 / 分隔符。"),
    (r"需要显式类型标注", "BC311", "raw 模式要求标注，例如 fn f(x: i64): i64 { ... }；也可 set types infer。"),
    (r"入口函数", "BC312", "定义 fn main() { ... }，或用 set entry <函数名> 指定入口。"),
    (r"找不到 C 编译器", "BC401", "安装 MinGW-w64 并加入 PATH，或在代码里写 set cc \"C:/path/gcc.exe\"。"),
    (r"C 编译失败", "BC402", "这是生成的 C 被编译器拒绝；用 emit 命令查看 C，或降低 opt / 打开 check。"),
    (r"找不到文件或编译器", "BC403", "检查文件路径；C 编译器需可用（gcc / clang）。"),
]

ANSI = {"reset": "\033[0m", "red": "\033[1;31m", "yellow": "\033[1;33m",
        "cyan": "\033[36m", "green": "\033[1;32m", "dim": "\033[2m",
        "blue": "\033[1;34m", "magenta": "\033[1;35m"}


def enable_ansi():
    if os.name == "nt":
        try:
            import ctypes
            k = ctypes.windll.kernel32
            k.SetConsoleMode(k.GetStdHandle(-11), 7)
        except Exception:
            pass


def colour(s, key, on=True):
    return f"{ANSI.get(key, '')}{s}{ANSI['reset']}" if on and key in ANSI else s


SEV_COLOUR = {"error": "red", "warning": "yellow", "info": "cyan"}


class BcError(Exception):
    def __init__(self, msg, line=0, col=0, diag=None):
        super().__init__(msg)
        self.msg, self.line, self.col = msg, line, col
        self.diag = diag or Diagnostic(message=msg, line=line, col=col)
        self.diagnostics = [self.diag]

    def __str__(self):
        if self.line:
            return f"[because] {self.line}:{self.col}: {self.msg}"
        return f"[because] {self.msg}"


def die(msg, line=0, col=0, hint="", code="", endcol=0, severity="error"):
    for pat, c, h in HINT_RULES:
        if re.search(pat, msg):
            code = code or c
            hint = hint or h
            break
    d = Diagnostic(severity, code or "BC000", msg, line, col, endcol or col + 1, hint)
    raise BcError(msg, line, col, d)


def attach_frames(diags, src, filename=""):
    lines = src.splitlines()
    for d in diags:
        d.filename = filename
        if 1 <= d.line <= len(lines):
            d.frame = lines[d.line - 1]
            if d.col <= 0:                 # synthetic end-of-line token
                d.col = len(lines[d.line - 1]) + 1
                d.endcol = d.col + 1
    return diags


def render_diagnostic(d, src="", filename="", use_colour=True):
    """Coloured, Rust/Elm-style diagnostic with a code frame and caret."""
    c = use_colour
    sev = colour(d.severity, SEV_COLOUR.get(d.severity, "red"), c)
    out = [f"{sev}{colour('[' + d.code + ']', 'dim', c)}: {d.message}"]
    loc = f"{filename or d.filename or '<source>'}:{d.line}:{d.col}"
    out.append("  " + colour("--> ", "cyan", c) + colour(loc, "cyan", c))
    lines = src.splitlines()
    if d.line and 1 <= d.line <= len(lines):
        width = len(str(d.line))
        pad = " " * width
        out.append(colour(f" {pad} |", "dim", c))
        out.append(colour(f" {d.line} | ", "dim", c) + lines[d.line - 1])
        start = max(1, d.col) - 1
        span = max(1, (d.endcol or d.col + 1) - d.col)
        marker = " " * start + colour("^" * span, SEV_COLOUR.get(d.severity, "red"), c)
        out.append(colour(f" {pad} | ", "dim", c) + marker)
    if d.hint:
        out.append(colour(f" {len(str(d.line)) * ' '} = ", "dim", c) +
                   colour("提示: ", "green", c) + colour(d.hint, "yellow", c))
    return "\n".join(out)


GCC_ERR = re.compile(r"(?P<file>[A-Za-z0-9_\\/:.\\\- ]+):(?P<line>\d+):(?P<col>\d+): "
                     r"(?P<sev>error|warning|note): (?P<msg>.*)")


def parse_cc_errors(stderr, src="", filename=""):
    ds = []
    for line in (stderr or "").splitlines():
        m = GCC_ERR.search(line)
        if not m:
            continue
        msg = m.group("msg")
        ds.append(Diagnostic("error" if m.group("sev") == "error" else "warning",
                             "BC402", msg, int(m.group("line")), int(m.group("col")),
                             int(m.group("col")) + 1,
                             "来自 C 编译器；用 because emit 查看生成的 C。"))
    return attach_frames(ds, src, filename)


# --------------------------------------------------------------------------
# lexer
# --------------------------------------------------------------------------
@dataclass
class Tok:
    kind: str                 # ID NUM STR OP META NEWLINE INDENT DEDENT EOF
    val: str
    line: int
    col: int
    mode: str = "easy"


MULTI_OPS = [
    "<<=", ">>=", "**", "->", "=>", "::", "..", "==", "!=", "<=", ">=", "&&", "||",
    "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "++", "--", "<<", ">>", "??", "..=",
]
SINGLE_OPS = set("+-*/%=<>&|^~!.,:;(){}[]?`")


def _indent_width(prefix: str) -> int:
    w = 0
    for ch in prefix:
        w += (8 - (w % 8)) if ch == "\t" else 1
    return w


def _decode_escapes(s: str) -> str:
    out, i = [], 0
    mp = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "\\": "\\",
          '"': '"', "'": "'", "b": "\b", "f": "\f", "e": "\x1b", "a": "\a", "v": "\v"}
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s):
            c = s[i + 1]
            if c in ("x", "u", "U") and i + 2 < len(s):
                width = {"x": 2, "u": 4, "U": 8}[c]
                hx = s[i + 2:i + 2 + width]
                if len(hx) == width and all(ch in "0123456789abcdefABCDEF" for ch in hx):
                    try:
                        out.append(chr(int(hx, 16)))
                    except ValueError:
                        pass
                    i += 2 + width
                    continue
            out.append(mp.get(c, c))
            i += 2
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def _scan_number(line: str, i: int):
    """Return (C literal, end index). Supports 0x/0b/0o, '_' separators,
    exponents. Never swallows a trailing '.' so `0..10` still lexes as 0 '..' 10."""
    n = len(line)
    if line[i:i + 2].lower() == "0x":
        j, chars = i + 2, "0123456789abcdefABCDEF_"
    elif line[i:i + 2].lower() == "0b":
        j, chars = i + 2, "01_"
    elif line[i:i + 2].lower() == "0o":
        j, chars = i + 2, "01234567_"
    else:
        j, chars = i, "0123456789_"
    while j < n and line[j] in chars:
        j += 1
    prefix = line[i:i + 2].lower()
    if prefix in ("0x", "0b", "0o"):
        digits = line[i + 2:j].replace("_", "") or "0"
        base = {"0x": 16, "0b": 2, "0o": 8}[prefix]
        return str(int(digits, base)), j
    # decimal / float, with a fraction only when the next char is not another '.'
    if j < n and line[j] == "." and not line[j + 1:j + 2] == ".":
        j += 1
        while j < n and line[j] in "0123456789_":
            j += 1
    if j < n and line[j] in "eE":
        k = j + 1
        if k < n and line[k] in "+-":
            k += 1
        if k < n and line[k].isdigit():
            j = k
            while j < n and line[j] in "0123456789_":
                j += 1
    return line[i:j].replace("_", ""), j


IMPORT_RE = re.compile(r'^(?:use|import|include)\s+"([^"]+)"\s*(?:#.*|//.*)?$')


def expand_imports(src: str, base_dir: str | None = None) -> str:
    """`use "other.bc"` splices another Because source file in at the text
    level before lexing. Modules share the same set/alias/type namespace."""
    search = [p for p in (base_dir, EXAMPLES_DIR) if p]
    seen: set[str] = set()

    def walk(text, depth=0):
        if depth > ACTIVE_LIMITS["imports"]:
            return text
        out = []
        for ln in text.splitlines():
            m = IMPORT_RE.match(ln)
            if not m:
                out.append(ln)
                continue
            name = m.group(1)
            if not name.endswith(".bc"):
                name += ".bc"
            fp = next((os.path.join(d, name) for d in search
                       if os.path.isfile(os.path.join(d, name))), None)
            if fp is None:
                die(f"use 找不到模块 {name!r}", len(out) + 1, 1,
                    hint="模块应放在源文件同目录，或使用 examples/ 里的名字。")
            key = os.path.abspath(fp)
            if key in seen:
                continue
            seen.add(key)
            with open(fp, encoding="utf-8") as f:
                out.extend(walk(f.read(), depth + 1).splitlines())
        return "\n".join(out)
    return walk(src)


# --------------------------------------------------------------------------
# v0.6: JSON libraries and the `in::->` import statement
#
#   in::-> "std/math"                 official library (bundled in libs/)
#   in::-> "my/math.json"             local library (source dir / libpath)
#   in::-> "https://host/lib.json"    third-party library on the network
#   in::-> "github:user/repo/x.json" shortcut to raw.githubusercontent.com
#   in "std/math"::->                suffix spelling
#   in::-> set "preset.json"         import only the `set` section
#
# A library is a JSON document. `set` is also JSON: a plain object of
# settings is a valid library, and `because config file.bc` exports the
# settings of a source file as exactly that JSON.
#
# Everything a library contributes is either compile-time state (set/alias/
# const/macro/provides) or Because source appended AFTER the user's text, so
# the import line itself is replaced by a comment and user line numbers never
# move -- diagnostics keep pointing at the code the human actually wrote.
# --------------------------------------------------------------------------
LIBS_DIR = _find_dir("libs")

LIB_OPTION_DEFAULTS = {
    "libpath": "", "libnet": True, "libcache": True,
    "libtimeout": 8, "libmax": 1 << 22, "libdepth": 32,
}
_LIB_OPT_RE = re.compile(
    r"(?m)^\s*(?:set|sit)\s+(" + "|".join(LIB_OPTION_DEFAULTS) +
    r")\s*[:=,]?\s*(\"[^\"]*\"|[^\s#/]+)", re.I)

# Keys that make a JSON file a *library definition* rather than a plain
# `set` object.  Metadata such as author/version/docs deliberately does NOT
# count: a plain settings JSON may legitimately contain an "author" key.
LIB_CONTENT_KEYS = {
    "set", "settings", "alias", "aliases", "const", "consts",
    "macro", "macros", "code", "source", "chead", "c",
    "deps", "dependencies", "keywords", "provides",
    # v0.7 shaping: a library may reshape the language itself
    "op", "ops", "rule", "rules", "builtin", "builtins",
    "ctype", "ctypes", "cast", "casts", "dialect", "shape",
}
LIB_STRUCT_KEYS = {
    "name", "version", "description", "because", "author", "license", "url",
    "docs",
} | LIB_CONTENT_KEYS
LIB_IN_PREFIX = re.compile(r"^\s*in\s*::\s*->\s+(.*)$", re.I)
LIB_IN_SUFFIX = re.compile(r"^\s*in\s+(.*?)\s*::\s*->\s*(.*)$", re.I)

# filled by expand_libraries() on every lex() call; read by prepare()/Codegen
LIB_STATE: dict = {}


SHAPE_KEYS = ("op", "rule", "builtin", "ctype", "cast")


def _new_shapes():
    return {k: {} for k in SHAPE_KEYS}


def _new_lib_state():
    return {"set": {}, "alias": {}, "const": {}, "macro": {}, "code": [],
            "chead": [], "loaded": [], "provides": [], "warnings": [],
            "wants_chead": False, "shape": _new_shapes()}


def lib_option(src, key):
    """Library options must be known before libraries are loaded, so they are
    scanned straight from the source text (they are ordinary `set` keys too)."""
    v = LIB_OPTION_DEFAULTS[key]
    for m in _LIB_OPT_RE.finditer(src or ""):
        if m.group(1).lower() == key:
            raw = m.group(2).strip('"')
            if isinstance(v, bool):
                v = raw.lower() in ("on", "yes", "true", "1", "enabled")
            elif isinstance(v, int):
                try:
                    v = int(raw, 0)
                except ValueError:
                    pass
            else:
                v = raw
    return v


def _match_in_lib(raw: str):
    """Return (spec, only_set, namespace) or None. One source line -> one line."""
    code = _split_comment(raw)[0].strip()
    m = LIB_IN_PREFIX.match(code) or LIB_IN_SUFFIX.match(code)
    if not m:
        return None
    rest = (m.group(1) if m.re is LIB_IN_PREFIX else m.group(1)).strip()
    tail = (m.group(2) or "").strip() if m.re is LIB_IN_SUFFIX else ""
    only_set = False
    if re.match(r"^(?:set|sit)\b", rest, re.I):
        only_set = True
        rest = re.sub(r"^(?:set|sit)\s+", "", rest, flags=re.I).strip()
    ns = ""
    am = re.search(r"\s+as\s+([\w.\-/]+)\s*$", rest, re.I)
    if am:
        ns, rest = am.group(1), rest[:am.start()].strip()
    q = re.match(r'^"([^"]+)"|^\'([^\']+)\'', rest)
    spec = (q.group(1) or q.group(2)) if q else rest.split()[0] if rest else ""
    if not spec and m.re is LIB_IN_SUFFIX:
        spec = tail.split()[0] if tail else ""
    return (spec, only_set, ns) if spec else None


def _official_path(spec: str):
    name = spec[len("official:"):] if spec.lower().startswith("official:") else spec
    if ".." in name or name.startswith(("/", "\\")):
        return None
    return os.path.join(LIBS_DIR, name if name.endswith(".json") else name + ".json")


def _local_path(spec: str, base_dir, src=""):
    if not (spec.endswith(".json") or "/" in spec or "\\" in spec):
        return None
    if os.path.isabs(spec):
        return spec if os.path.isfile(spec) else None
    dirs = [d for d in (base_dir, lib_option(src, "libpath"), os.getcwd(), LIBS_DIR) if d]
    search = [p for d in dirs for p in str(d).split(os.pathsep) if p]
    for d in search:
        fp = os.path.join(d, spec)
        if os.path.isfile(fp):
            return fp
    return None


def _github_url(spec: str):
    body = spec[len("github:"):]
    ref = "main"
    if "@" in body:
        body, ref = body.rsplit("@", 1)
    parts = body.split("/", 2)
    if len(parts) < 3:
        return None
    return f"https://raw.githubusercontent.com/{parts[0]}/{parts[1]}/{ref}/{parts[2]}"


def resolve_lib(spec: str, base_dir=None, src=""):
    """-> (location, kind); kind in local / official / network."""
    if spec.lower().startswith(("http://", "https://")):
        return spec, "network"
    if spec.lower().startswith("github:"):
        u = _github_url(spec)
        if not u:
            return None, "network"
        return u, "network"
    lp = _local_path(spec, base_dir, src)
    if lp:
        return lp, "local"
    op = _official_path(spec)
    if op and os.path.isfile(op):
        return op, "official"
    return None, "unknown"


def fetch_lib(loc: str, kind: str, src="", line=0):
    if kind in ("local", "official"):
        try:
            with open(loc, encoding="utf-8") as f:
                return f.read()
        except OSError as e:
            die(f"in::-> 无法读取库 {loc!r}: {e}", line, 1,
                hint="检查路径；官方库可用 because libs 列出。")
    if not lib_option(src, "libnet"):
        die(f"in::-> 网络库被禁用: {loc}", line, 1,
            hint="在代码里写 set libnet on 允许导入 https:// 第三方库。")
    cache = os.path.join(cache_dir(), "libs",
                         hashlib.sha256(loc.encode()).hexdigest()[:24] + ".json")
    limit = max(16, lib_option(src, "libmax"))
    if lib_option(src, "libcache") and os.path.isfile(cache):
        try:
            with open(cache, "rb") as f:
                data = f.read(limit + 1)
            if len(data) > limit:
                die(f"in::-> 第三方库超过 set libmax ({limit} 字节)", line, 1,
                    hint="提高 set libmax，或换用体积更小的库。")
            return data.decode("utf-8", "replace")
        except OSError:
            pass
    import urllib.request
    try:
        with urllib.request.urlopen(loc, timeout=max(1, lib_option(src, "libtimeout"))) as r:
            data = r.read(limit + 1)
    except Exception as e:
        die(f"in::-> 无法下载第三方库 {loc}: {e}", line, 1,
            hint="检查网络或 URL；也可用 set libtimeout / set libnet 调整，或先把 JSON 存成本地库。")
    if len(data) > limit:
        die(f"in::-> 第三方库超过 set libmax ({limit} 字节)", line, 1,
            hint="提高 set libmax，或换用体积更小的库。")
    text = data.decode("utf-8", "replace")
    if lib_option(src, "libcache"):
        try:
            os.makedirs(os.path.dirname(cache), exist_ok=True)
            with open(cache, "w", encoding="utf-8") as f:
                f.write(text)
        except OSError:
            pass
    return text


def _lib_lines(v):
    if v is None:
        return []
    if isinstance(v, str):
        return v.splitlines()
    if isinstance(v, list):
        out = []
        for x in v:
            out.extend(str(x).splitlines())
        return out
    return [str(v)]


def parse_lib(text, label, line=0):
    try:
        doc = json.loads(text)
    except (ValueError, TypeError) as e:
        die(f"in::-> 库 {label} 不是合法 JSON: {e}", line, 1,
            hint="库文件必须是一个 JSON 对象；纯 set 配置对象也是合法库。")
    if not isinstance(doc, dict):
        die(f"in::-> 库 {label} 顶层必须是 JSON 对象", line, 1)
    return doc


def apply_lib(doc, label, kind, src="", base_dir=None, line=0, depth=0, seen=None,
              parent_loc=None):
    """Merge a library document into LIB_STATE, following `deps` recursively."""
    seen = seen if seen is not None else set()
    key = f"{kind}:{label}"
    if key in seen:
        return
    seen.add(key)
    if depth > max(1, lib_option(src, "libdepth")):
        die("in::-> 库依赖层数超过 set libdepth", line, 1,
            hint="检查库之间是否有循环依赖，或提高 set libdepth。")
    st = LIB_STATE
    # A bare object of settings IS a library: `set` is JSON by nature.
    # Metadata-only keys (author/version/docs...) must not disqualify it.
    if not (LIB_CONTENT_KEYS & set(doc)):
        doc = {"set": doc, "name": str(doc.get("name", label)),
               **{k: v for k, v in doc.items() if k not in LIB_CONTENT_KEYS and
                  k in ("version", "description", "because", "author", "license", "url", "docs")}}
    st["loaded"].append({"name": str(doc.get("name", label)), "label": label,
                         "version": str(doc.get("version", "")),
                         "kind": kind, "description": str(doc.get("description", ""))})
    need = str(doc.get("because", "")).strip()
    if need.startswith(">") and need[1:].strip() > VERSION:
        st["warnings"].append(f"库 {label} 需要 Because {need}，当前 {VERSION}")
    settings = doc.get("set", doc.get("settings", {}))
    # "Configuration is a library": bare top-level settings keys are settings
    # even when the document also carries shaping/content sections.
    extra = {k: v for k, v in doc.items()
             if k not in LIB_STRUCT_KEYS and k not in LIB_CONTENT_KEYS}
    merged = dict(extra)
    if isinstance(settings, dict):
        merged.update(settings)
    for k, v in merged.items():
        st["set"][str(k)] = v
    for key_name, target in (("alias", "alias"), ("aliases", "alias"),
                             ("const", "const"), ("consts", "const"),
                             ("macro", "macro"), ("macros", "macro")):
        v = doc.get(key_name)
        if isinstance(v, dict):
            for a, b in v.items():
                st[target][str(a)] = b if target == "macro" else (
                    b if target == "const" else str(b))
    # v0.7: a library can reshape the language, not just contribute code.
    sh = st["shape"]
    for key_name, target in (("op", "op"), ("ops", "op"), ("rule", "rule"),
                             ("rules", "rule"), ("builtin", "builtin"),
                             ("builtins", "builtin"), ("ctype", "ctype"),
                             ("ctypes", "ctype"), ("cast", "cast"), ("casts", "cast")):
        v = doc.get(key_name)
        if isinstance(v, dict):
            for k, d in v.items():
                add_shape(sh, target, k, d)
    nested = doc.get("shape", doc.get("dialect_rules", {}))
    if isinstance(nested, dict):
        for k in SHAPE_KEYS:
            v = nested.get(k)
            if isinstance(v, dict):
                for a, b in v.items():
                    add_shape(sh, k, a, b)
    provides = doc.get("provides", doc.get("keywords", []))
    if isinstance(provides, str):
        provides = [provides]
    if isinstance(provides, list):
        st["provides"].extend(str(x) for x in provides)
    for p in sh["builtin"]:
        m = re.match(r"\s*([\w\u4e00-\u9fff]+)\s*\(", p)
        if m and m.group(1) not in st["provides"]:
            st["provides"].append(m.group(1))
    for p in sh["op"]:
        if p not in st["provides"]:
            st["provides"].append(p)
    code = _lib_lines(doc.get("code", doc.get("source", [])))
    if code:
        st["code"].append((str(doc.get("name", label)), code))
    chead = _lib_lines(doc.get("chead", doc.get("c", [])))
    if chead:
        st["wants_chead"] = True
        st["chead"].append((str(doc.get("name", label)), chead))
    deps = doc.get("deps", doc.get("dependencies", []))
    if isinstance(deps, str):
        deps = [deps]
    for dep in deps or []:
        dspec = str(dep)
        # A relative dep inherits its parent's origin: a network library looks
        # for sibling URLs, a local/official one for sibling files.
        if parent_loc and not re.match(r"^(?:[a-z]+:|/|\\)", dspec, re.I):
            if re.match(r"^https?://", parent_loc, re.I):
                dspec = urllib.parse.urljoin(parent_loc, dspec)
            elif kind in ("local", "official") and not os.path.isabs(parent_loc):
                dspec = os.path.join(os.path.dirname(parent_loc), dspec)
        _load_lib(dspec, src, base_dir, line, depth + 1, seen)


def _load_lib(spec, src, base_dir, line, depth=0, seen=None, only_set=False,
              parent_loc=None):
    loc, kind = resolve_lib(spec, base_dir, src)
    if loc is None:
        die(f"in::-> 找不到库 {spec!r}", line, 1,
            hint="官方库用 because libs 列出；本地库放在源码同目录或 set libpath；"
                 "第三方库用 https:// 或 github:owner/repo/path.json。")
    text = fetch_lib(loc, kind, src, line)
    doc = parse_lib(text, spec, line)
    if only_set:
        bare = doc.get("set", doc.get("settings", doc))
        doc = {"name": spec, "set": bare if isinstance(bare, dict) else {}}
    apply_lib(doc, spec, kind, src, base_dir, line, depth, seen, parent_loc=loc)


def expand_libraries(src: str, base_dir=None) -> tuple[str, list]:
    """Replace each `in::->` line with a comment (line numbers stay put) and
    append library-provided Because source after the user's text."""
    global LIB_STATE
    LIB_STATE = _new_lib_state()
    out = []
    for ln, raw in enumerate(src.splitlines(), 1):
        m = _match_in_lib(raw)
        if not m:
            out.append(raw)
            continue
        spec, only_set, ns = m
        out.append("# " + raw.strip())
        _load_lib(spec, src, base_dir, ln, only_set=only_set)
    warnings = list(LIB_STATE["warnings"])
    tail = []
    for name, lines in LIB_STATE["code"]:
        tail.append("")
        tail.append(f"# ---- in::-> {name} ----")
        tail.extend(lines)
    text = "\n".join(out + tail)
    if src.endswith("\n"):
        text += "\n"
    return text, warnings


def _scan_macro_args(line: str, open_at: int):
    """Top-level comma separated args of a macro call -> (args, last index)."""
    depth, args, cur, q, esc = 0, [], [], None, False
    for i in range(open_at, len(line)):
        ch = line[i]
        if q:
            cur.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == q:
                q = None
            continue
        if ch in ('"', "'", "`"):
            q, _ = ch, cur.append(ch)
            continue
        if ch in "([{":
            depth += 1
            if depth == 1:
                continue
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                args.append("".join(cur).strip())
                return args, i
        elif ch == "," and depth == 1:
            args.append("".join(cur).strip())
            cur = []
            continue
        cur.append(ch)
    return args, -1


def expand_macros(src: str, macros=None) -> str:
    """Source-level parameterized macros from a library (one line -> one line)."""
    macros = LIB_STATE.get("macro", {}) if macros is None else macros
    rules = []
    for pat, tpl in macros.items():
        m = re.fullmatch(r"\s*([\w\u4e00-\u9fff]+)\s*\(([^)]*)\)\s*", str(pat))
        if m:
            params = [p.strip().lstrip("$") for p in m.group(2).split(",") if p.strip()]
            rules.append((m.group(1), params, str(tpl)))
    if not rules:
        return src
    out = []
    for raw in src.splitlines():
        line = raw
        for _ in range(4):
            changed = False
            for name, params, tpl in rules:
                pat = re.compile(r"(?<![\w\u4e00-\u9fff])" + re.escape(name) + r"\s*\(")
                for _ in range(32):
                    m = pat.search(_mask_strings(line))
                    if not m:
                        break
                    args, end = _scan_macro_args(line, m.end() - 1)
                    if end < 0:
                        break
                    # v0.7: exact arity enables overloads (`f($x)` vs `f($x,$y)`);
                    # `$*` / `$...` collect the rest as a variadic list.
                    variadic = any(p in ("*", "...") for p in params)
                    if not variadic and len(args) != len(params):
                        break
                    repl = tpl
                    for idx, p in enumerate(params):
                        val = ", ".join(args[idx:]) if p in ("*", "...") else (
                            args[idx] if idx < len(args) else "0")
                        if p in ("*", "..."):
                            repl = repl.replace("$*", val).replace("$...", val)
                        else:
                            repl = repl.replace("$" + p, val)
                            repl = repl.replace(f"${idx + 1}", val)
                    if repl == line[m.start():end + 1]:
                        break
                    line = line[:m.start()] + repl + line[end + 1:]
                    changed = True
            if not changed:
                break
        out.append(line)
    res = "\n".join(out)
    if src.endswith("\n"):
        res += "\n"
    return res


# --------------------------------------------------------------------------
# v0.7: the shaping layer -- `set` defines the language, not just options.
# Shaping rules are known BEFORE lexing (they can introduce new operators and
# new statement shapes), so they are scanned from source text like limits.
# --------------------------------------------------------------------------
SHAPE_SCAN = re.compile(
    r"(?m)^\s*(?:set|sit)\s+(op|rule|builtin|ctype|cast)\s+(.+)$", re.I)


def _shape_quoted(rest):
    """Parse a `set op/rule/...` tail into ordered fields.

    Quoted strings (with escaped quotes) *and* bare tokens are both kept, so
      set op "<+>" 11 "(($1) + ($2))"   -> ['<+>', '11', '(($1) + ($2))']
      set rule "hi $1" "\\"hi \\" + $1"  -> ['hi $1', '"hi " + $1']
    Backslashes before other characters are preserved verbatim (regex/C
    templates rely on them), only the enclosing quote and backslash unescape.
    """
    out = []
    i, n = 0, len(rest)
    while i < n:
        ch = rest[i]
        if ch in ('"', "'"):
            quote, i = ch, i + 1
            buf = []
            while i < n:
                c = rest[i]
                if c == "\\" and i + 1 < n:
                    nxt = rest[i + 1]
                    if nxt == quote or nxt == "\\":
                        buf.append(nxt)
                    else:
                        buf.append(c)
                        buf.append(nxt)
                    i += 2
                elif c == quote:
                    i += 1
                    break
                else:
                    buf.append(c)
                    i += 1
            out.append("".join(buf))
        elif ch.isspace():
            i += 1
        else:
            j = i
            while j < n and not rest[j].isspace() and rest[j] not in ('"', "'"):
                j += 1
            if j > i:
                out.append(rest[i:j])
                i = j
            else:
                i += 1
    return out


def norm_op(spec, val):
    """Normalize one operator definition into {'prec', 'c', 'kind'}."""
    if isinstance(val, dict):
        d = {"prec": int(val.get("prec", 10)),
             "c": str(val.get("c", val.get("template", ""))),
             "kind": str(val.get("kind", "infix"))}
        return d if d["c"] else None
    if isinstance(val, (list, tuple)) and len(val) >= 2:
        try:
            prec = int(val[0])
            return {"prec": prec, "c": str(val[1]),
                    "kind": str(val[2]) if len(val) > 2 else "infix"}
        except (TypeError, ValueError):
            return None
    return None


def norm_builtin(spec, val):
    if isinstance(val, dict):
        return {"c": str(val.get("c", val.get("template", ""))),
                "ret": str(val.get("ret", val.get("type", "int64_t")))}
    return {"c": str(val), "ret": "int64_t"}


def add_shape(shapes, kind, key, val):
    """Register one shaping rule, tolerating the several equivalent spellings."""
    if not key:
        return
    key = str(key).strip()
    if kind == "op":
        d = norm_op(key, val)
        if d:
            shapes["op"][key] = d
    elif kind == "builtin":
        d = norm_builtin(key, val)
        if d["c"]:
            shapes["builtin"][key] = d
    elif kind == "ctype":
        shapes["ctype"][str(key)] = str(val)
    elif kind == "cast":
        shapes["cast"][str(key).lower()] = str(val)
    elif kind == "rule":
        shapes["rule"][str(key)] = str(val)


def source_shapes(src: str) -> dict:
    """Scan `set op/rule/builtin/ctype/cast` from raw source text.

    Two spellings are accepted:
      set op "<+>" 10 "(($1) + ($2))"
      set op {"<+>": {"prec": 10, "c": "..."}, ...}   (JSON batch)
    """
    out = _new_shapes()
    for m in SHAPE_SCAN.finditer(src or ""):
        kind, rest = m.group(1).lower(), m.group(2).strip()
        rest = _split_comment(rest)[0].strip()
        if rest.startswith("{"):
            try:
                doc = json.loads(rest)
            except ValueError:
                continue
            if isinstance(doc, dict):
                for k, v in doc.items():
                    add_shape(out, kind, k, v)
            continue
        q = _shape_quoted(rest)
        if kind == "op":
            if len(q) >= 3:
                try:
                    prec = int(q[1])
                except ValueError:
                    prec = 10
                add_shape(out, "op", q[0], {"prec": prec, "c": q[2], "kind": "infix"})
            elif len(q) >= 2:
                add_shape(out, "op", q[0], {"prec": 10, "c": q[1], "kind": "infix"})
        elif kind in ("builtin", "ctype", "cast", "rule") and len(q) >= 2:
            add_shape(out, kind, q[0], q[1])
        elif kind == "rule" and len(q) == 1:
            add_shape(out, "rule", q[0], "")
    return out


def merge_shapes(*dicts):
    """Later rule sets win. Used to combine libraries + source-level `set`."""
    out = _new_shapes()
    for d in dicts:
        if not d:
            continue
        for k in SHAPE_KEYS:
            if isinstance(d.get(k), dict):
                out[k].update(d[k])
    return out


def shape_ops(shapes=None):
    """Operator symbols introduced by shaping, longest first (lexer needs it)."""
    st = shapes if shapes is not None else (LIB_STATE.get("shape") or _new_shapes())
    return sorted((k for k, v in st.get("op", {}).items() if v.get("kind", "infix") == "infix"),
                  key=lambda x: (-len(x), x))


def shape_prec(shapes=None):
    st = shapes if shapes is not None else (LIB_STATE.get("shape") or _new_shapes())
    return {k: int(v.get("prec", 10)) for k, v in st.get("op", {}).items()
            if v.get("kind", "infix") == "infix"}


def _rule_to_regex(pattern):
    """`repeat $n times` / `$1` / `$*` -> a compiled regex with numbered groups."""
    parts = re.split(r"(\$[1-9]|\$\*|\$[A-Za-z_一-龥][\w一-龥]*)", pattern)
    rx, n = [], 0
    names = {}
    for p in parts:
        if p.startswith("$") and len(p) > 1:
            n += 1
            names.setdefault(p, n)
            rx.append(r"(.+?)" if p == "$*" else r"(\S+)")
        else:
            rx.append(re.escape(p))
    return re.compile("".join(rx)), names


def apply_shape_rules(src: str, shapes=None) -> str:
    """User-defined source rewriting: one line in -> one line out (line numbers
    never move). `$1`/`$name` placeholders capture and replay text verbatim."""
    st = shapes if shapes is not None else (LIB_STATE.get("shape") or _new_shapes())
    rules = st.get("rule", {})
    if not rules:
        return src
    compiled = []
    for pat, tpl in rules.items():
        try:
            rx, names = _rule_to_regex(str(pat))
            compiled.append((rx, names, str(tpl)))
        except re.error:
            continue
    if not compiled:
        return src
    out = []
    for raw in src.splitlines():
        code = _split_comment(raw)[0]
        if not code.strip() or re.match(r"^\s*(?:set|sit|in)\b", code, re.I):
            out.append(raw)
            continue
        tail = raw[len(code):]
        for rx, names, tpl in compiled:
            m = rx.search(code)
            if not m:
                continue
            repl = tpl
            for name, idx in names.items():
                val = m.group(idx) if idx <= m.re.groups else ""
                repl = repl.replace(name, val)
            repl = repl.replace("$*", m.group(0))
            code = code[:m.start()] + repl + code[m.end():]
        out.append(code + tail)
    res = "\n".join(out)
    if src.endswith("\n"):
        res += "\n"
    return res


def render_c_template(tpl, args):
    """Render a shaping C template: $1/$2/$a/$b -> generated C expressions."""
    s = str(tpl)
    for i, a in enumerate(args):
        s = s.replace(f"${i + 1}", a).replace(f"${chr(97 + i)}", a)
    # named parameters ($x, $lhs, $rhs) come from the pattern itself
    return s


def official_libs():
    """Bundled library index for /api/libs, `because libs` and completion."""
    out = []
    reg = os.path.join(LIBS_DIR, "registry.json")
    if os.path.isfile(reg):
        try:
            data = json.loads(open(reg, encoding="utf-8").read())
            for item in data.get("libraries", []):
                out.append({"name": item.get("name", ""), "version": item.get("version", ""),
                            "description": item.get("description", ""),
                            "kind": "official", "url": item.get("url", "")})
        except (OSError, ValueError):
            pass
    if os.path.isdir(LIBS_DIR):
        known = {x["name"] for x in out}
        for root, _, files in os.walk(LIBS_DIR):
            for fn in sorted(files):
                if not fn.endswith(".json") or fn == "registry.json":
                    continue
                rel = os.path.relpath(os.path.join(root, fn), LIBS_DIR).replace("\\", "/")[:-5]
                if rel not in known:
                    out.append({"name": rel, "version": "", "description": "",
                                "kind": "official", "url": ""})
    return sorted(out, key=lambda x: x["name"])


# --------------------------------------------------------------------------
# v0.5: causal syntax + `set pocoment` association engine
#
# Because is named after "because", so cause -> effect is the language's
# first-class shape, and the language is allowed to *associate* the missing
# half from context. This is a source-to-source layer: one source line always
# maps to exactly one rewritten line, so diagnostics keep their line numbers.
# --------------------------------------------------------------------------
CAUSAL_REASON = ("because", "since", "given", "seeing", "cuz", "becauseof", "unless")
CAUSAL_RESULT = ("so", "therefore", "hence", "thus", "consequently")
CAUSAL_ALL = CAUSAL_REASON + CAUSAL_RESULT + ("why", "otherwise", "orelse", "out")
CAUSAL_ALIASES = {
    "since": "because", "given": "because", "seeing": "because",
    "cuz": "because", "coz": "because", "becauseof": "because",
    "otherwise": "else", "orelse": "else",
}
_REASON_RE = r"(?:because|since|given|seeing|cuz|coz|becauseof|unless)"
_RESULT_RE = r"(?:so|therefore|hence|thus|consequently)"
_POC_SCAN = re.compile(r"(?m)^\s*(?:set|sit)\s+pocoment\b\s*[:=,]?\s*([\w\u4e00-\u9fff]*)\s*(?:[#/].*)?$")
_POC_ON = ("short", "简写", "简写模式", "1", "true", "yes")
_POC_OFF = ("0", "false", "no", "关闭")


def normalize_pocoment(v) -> str:
    v = "on" if v is True else ("off" if v is False else str(v).strip().lower())
    if v in _POC_ON:
        return "on"
    if v in _POC_OFF:
        return "off"
    return v if v in ("on", "auto", "off", "自动") else "off"


def pocoment_mode(src: str) -> str:
    """off (default) / auto (only `.*`) / on (marker lines associate too)."""
    val = None
    for m in _POC_SCAN.finditer(src or ""):
        v = (m.group(1) or "on").lower()
        val = "auto" if v == "自动" else ("on" if v in _POC_ON else ("off" if v in _POC_OFF else v))
    return val if val in ("on", "auto", "off") else "off"


def _mask_strings(code: str) -> str:
    """Same length, string/comment bodies blanked, so regexes see only code."""
    out = list(code)
    q, esc = None, False
    for i, ch in enumerate(code):
        if q:
            out[i] = " "
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == q:
                q = None
        elif ch in ('"', "'", "`"):
            q, out[i] = ch, " "
    return "".join(out)


def _split_comment(text: str):
    """(code, comment) with quote awareness; positions in `code` are stable."""
    masked = _mask_strings(text)
    for i, ch in enumerate(masked):
        if ch == "#" or masked.startswith("//", i):
            return text[:i].rstrip(), text[i:].strip()
    return text.rstrip(), ""


def _depth_at(masked: str, pos: int) -> int:
    """Bracket depth just before pos; guards `[... for ... because ...]` etc."""
    d = 0
    for ch in masked[:pos]:
        if ch in "([{":
            d += 1
        elif ch in ")]}":
            d -= 1
    return d


def _arrow_pos(masked: str) -> int:
    """First -> or => outside strings; -1 when absent."""
    for i in range(len(masked) - 1):
        if masked[i:i + 2] in ("->", "=>") and masked[i] in "-=":
            return i
    return -1


def _resolve_marker(word: str):
    """A signature word, or any prefix of one, associates (language order wins)."""
    w = word.lower()
    if w in CAUSAL_ALL:
        return w
    hits = [k for k in CAUSAL_ALL if k.startswith(w)]
    return hits[0] if w and hits else None


def _assoc_slots(ctx):
    reason = ctx.get("reason") or "1"
    result = ctx.get("result") or "reason() -> out"
    last = ctx.get("last") or ""
    value = ctx.get("value") or ""
    return reason, result, last, value


def marker_template(key: str, ctx) -> str:
    """The complete statement a bare signature word associates to."""
    reason, result, last, value = _assoc_slots(ctx)
    if key == "why":
        return "reason() -> out"
    if key == "out":
        base = value or last
        if not base or base.endswith("-> out"):
            return base or "reason() -> out"
        return f"{base} -> out"
    if key in ("otherwise", "orelse"):
        return f"else -> {result}"
    if key == "unless":
        return f"unless {reason} -> {result}"
    return f"because {reason} -> {result}"


def assoc_expand(frag: str, ctx) -> str:
    """Fill in everything the writer did not spell out."""
    f = frag.strip()
    reason, result, last, value = _assoc_slots(ctx)
    if not f:
        return last or "reason() -> out"
    key = _resolve_marker(f)
    if key:
        return marker_template(key, ctx)
    m = re.match(r"^([A-Za-z_一-龥][A-Za-z0-9_一-龥]*)\s*(.*)$", f, re.S)
    if m:
        word, rest = m.group(1).lower(), m.group(2).strip()
        word = _resolve_marker(word) or word
        if word in CAUSAL_REASON and rest:
            # `because score > 60 .*` -> associate the consequence
            if "->" not in rest and "=>" not in rest and not rest.endswith(("{", ":", "do")):
                return f"because {rest} -> {result}"
            return f"because {rest}"
        if word in CAUSAL_RESULT and rest:
            return f"because {reason} -> {rest}"
        if word == "why" and rest:
            return f'"because {rest}" -> out'
        if word == "out" and rest:
            return f"{rest} -> out"
    return f                      # already a complete line: just an association point


def _rewrite_causal(code: str, ctx, mode: str) -> str:
    """Causal-family rewrites (SPEC §2.21): one line in, one line out."""
    masked = _mask_strings(code)
    # 1. because <why> so <result>  ->  because <why> -> <result>
    head = re.match(r"^\s*" + _REASON_RE + r"\b", masked, re.I)
    if head:
        rm = re.search(r"(?<![A-Za-z0-9_])" + _RESULT_RE + r"\b", masked[head.end():], re.I)
        if rm:
            p = head.end() + rm.start()
            code = code[:p] + "->" + code[p + len(rm.group(0)):]
            masked = _mask_strings(code)
    # 3. postfix causality:  "ok" -> out because score >= 60
    pm = re.search(r"(?<![A-Za-z0-9_])(?:because|since|given|cuz)\b", masked)
    if pm and pm.start() > 0 and _depth_at(masked, pm.start()) == 0:
        left, right = code[:pm.start()].strip(), code[pm.end():].strip()
        if left and right and not left.endswith(("->", "=>")):
            return f"because {right} -> {left}"
    # 4. causal chain: a bare `so ...` associates the nearest reason
    sm = re.match(r"^\s*" + _RESULT_RE + r"\b", masked, re.I)
    if sm:
        rest = code[sm.end():].strip()
        if rest.startswith(("->", "=>")):
            rest = rest[2:].strip()
        if rest.startswith("=") or rest.startswith("+="):
            return code                    # `so = 3` is an assignment, not causality
        reason = ctx.get("reason") or "1"
        return f"because {reason} -> {rest or ctx.get('result') or 'reason() -> out'}"
    # 5. `why` introspection
    wm = re.match(r"^\s*why\b", masked, re.I)
    if wm:
        rest = code[wm.end():].strip()
        if not rest.startswith(("(", "=", "+=")):
            return f'"because {rest}" -> out' if rest else "reason() -> out"
    # 6. `set pocoment on`: bare signature lines associate as well
    if mode == "on":
        stripped = code.strip()
        key = _resolve_marker(stripped)
        if key:
            return marker_template(key, ctx)
        hm = re.match(r"^\s*" + _REASON_RE + r"\s+(.+)$", masked, re.I)
        if hm:
            rest = code[hm.start(1):].strip()
            if rest and "->" not in rest and "=>" not in rest and not rest.endswith(("{", ":", "do")):
                return assoc_expand(code, ctx)
    return code


def rewrite_line(code: str, ctx, mode: str) -> str:
    """Causal rewrites first, then `.*` association (explicit, always on)."""
    masked = _mask_strings(code)
    wild = re.search(r"\.\*\s*$", masked)
    frag = code[:wild.start()].rstrip() if wild else code
    new = _rewrite_causal(frag, ctx, mode)
    return assoc_expand(new, ctx) if wild else new


def update_ctx(code: str, ctx):
    """Track the association slots the next line can refer back to."""
    masked = _mask_strings(code)
    body = code.strip()
    if not body:
        return
    am = re.search(r'::\s*"([^"]*)"', body)
    if am:
        ctx["why"] = am.group(1)
    p = _arrow_pos(masked)
    if p >= 0:
        left, right = code[:p].strip(), code[p + 2:].strip()
        hm = re.match(r"^(?:" + _REASON_RE + r")\s+(.+)$", left, re.I | re.S)
        if hm:
            cond = re.sub(r'::\s*"[^"]*"', "", hm.group(1)).strip()
            if cond:
                ctx["reason"] = cond
        if right and not re.match(r"^(?:out|ret|pass)\b", right):
            ctx["result"] = right
        if right and "-> out" in right:
            ctx["value"] = right.split("-> out")[0].strip()
    lm = re.match(r"^(?:let|var|const)\s+[A-Za-z_一-龥][A-Za-z0-9_一-龥]*\s*(?::\s*\w+)?\s*=\s*(.+)$", body)
    if lm:
        ctx["value"] = lm.group(1).strip()
    fm = re.match(r"^fn\s+([A-Za-z_一-龥][A-Za-z0-9_一-龥]*)", body)
    if fm:
        ctx["entry"] = fm.group(1)
    if not re.match(r"^(?:set|sit)\b", body) and body not in ("{", "}", "end", "else") \
            and not body.endswith(("{", ":", "do")):
        ctx["last"] = body


def causal_preprocess(src: str, with_ctx=False):
    mode = pocoment_mode(src)
    ctx = {"reason": "", "result": "", "value": "", "entry": "", "last": "", "why": ""}
    out = []
    for raw in src.splitlines():
        code, comment = _split_comment(raw)
        indent = raw[:len(raw) - len(raw.lstrip())]
        body = code.strip()
        if not body or re.match(r"^(?:set|sit)\b", body):
            out.append(raw)
            continue
        new = rewrite_line(body, ctx, mode)
        out.append(indent + new + ((" " + comment) if comment else ""))
        update_ctx(new, ctx)
    res = "\n".join(out)
    if src.endswith("\n"):
        res += "\n"
    return (res, ctx) if with_ctx else res


def association_candidates(src: str, line: int, col: int):
    """Tab candidates that expand a signature line into a whole statement."""
    lines = src.splitlines() or [""]
    ln = max(1, min(line, len(lines)))
    before = lines[ln - 1][:max(0, col - 1)]
    _, ctx = causal_preprocess("\n".join(lines[:ln - 1]), with_ctx=True)
    stripped = before.strip()
    wildcard = bool(re.search(r"\.\*\s*$", _mask_strings(stripped)))
    frag = re.sub(r"\.\*\s*$", "", stripped).strip()
    mode = pocoment_mode(src)
    marker = _resolve_marker(frag) if not re.search(r"\s", frag) else None
    active = wildcard or (mode == "on" and (marker or re.match(r"^" + _REASON_RE + r"\s+\S", frag, re.I)))
    if not active:
        return []
    words = [frag] if frag else [""]
    if marker:
        words = [marker]
    out, seen = [], set()
    for w in words:
        cands = [assoc_expand(w, ctx)]
        if marker:
            if marker in CAUSAL_REASON or marker in CAUSAL_RESULT:
                reason, result, _, _ = _assoc_slots(ctx)
                cands.append(f"because {reason} -> {result}")
                cands.append(f"because {reason} -> reason() -> out")
            if marker == "why":
                cands.append("reason() -> out")
            if marker == "out":
                cands.append(f"{ctx.get('value') or ctx.get('last') or '1'} -> out")
        for text in cands:
            if not text or text in seen:
                continue
            seen.add(text)
            out.append({"label": text, "kind": "assoc",
                        "detail": "pocoment 自动关联", "insert": text,
                        "prefix": frag, "start": 0, "line": ln, "whole": True})
    return out[:ACTIVE_LIMITS["complete"]]


def lex(src: str, base_dir: str | None = None) -> list[Tok]:
    configure_limits(src)
    src = expand_imports(src, base_dir)
    src, _ = expand_libraries(src, base_dir)
    # Shaping rules from `set` in the source outrank those from libraries.
    LIB_STATE["shape"] = merge_shapes(LIB_STATE.get("shape"), source_shapes(src))
    LIB_STATE["macro"].update(source_macros(src))
    configure_limits(src, LIB_STATE.get("set"))
    src = apply_shape_rules(src)
    src = expand_macros(src)
    src = causal_preprocess(src)
    # Custom operators must be recognized before any built-in multi-char op.
    custom_ops = shape_ops()
    op_sets = {}
    for o in list(MULTI_OPS) + list(SINGLE_OPS) + custom_ops:
        op_sets.setdefault(len(o), set()).add(o)
    op_lens = sorted(op_sets, reverse=True)
    toks: list[Tok] = []
    indents = [0]
    in_block_comment = False

    for ln, raw in enumerate(src.splitlines(), 1):
        line = raw.rstrip("\r")
        content = line.lstrip(" \t")
        prefix = line[: len(line) - len(content)]
        indent = _indent_width(prefix)

        if in_block_comment:
            end = line.find("*/")
            if end < 0:
                continue
            line = line[end + 2:]
            content = line.lstrip(" \t")
            in_block_comment = False
            if not content or content.startswith("#") or content.startswith("//"):
                continue
            indent = 0
            prefix = ""

        if not content or content.startswith("#") or content.startswith("//"):
            continue

        if indent > indents[-1]:
            indents.append(indent)
            toks.append(Tok("INDENT", "", ln, 1))
        elif indent < indents[-1]:
            while len(indents) > 1 and indents[-1] > indent:
                indents.pop()
                toks.append(Tok("DEDENT", "", ln, 1))

        i = len(line) - len(content)
        while i < len(line):
            ch = line[i]
            if ch in " \t\r":
                i += 1
                continue
            if ch == "#":
                break
            if line.startswith("//", i):
                break
            if line.startswith("/*", i):
                end = line.find("*/", i + 2)
                if end < 0:
                    in_block_comment = True
                    break
                i = end + 2
                continue
            # f"..." interpolation string
            if ch in "fF" and i + 1 < len(line) and line[i + 1] in "\"'":
                q, j, esc, depth = line[i + 1], i + 2, False, 0
                while j < len(line):
                    c = line[j]
                    if esc:
                        esc = False
                    elif c == "\\":
                        esc = True
                    elif c == "{":
                        depth += 1
                    elif c == "}":
                        depth = max(0, depth - 1)
                    elif c == q and depth == 0:
                        break
                    j += 1
                if j >= len(line):
                    die("未闭合的插值字符串", ln, i + 1)
                toks.append(Tok("ISTR", line[i + 2:j], ln, i + 1))
                i = j + 1
                continue
            # `raw string` - no escape decoding
            if ch == "`":
                j = line.find("`", i + 1)
                if j < 0:
                    die("未闭合的原始字符串", ln, i + 1)
                toks.append(Tok("STR", line[i + 1:j], ln, i + 1))
                i = j + 1
                continue
            if ch in "\"'":
                q, j, esc = ch, i + 1, False
                while j < len(line):
                    if esc:
                        esc = False
                    elif line[j] == "\\":
                        esc = True
                    elif line[j] == q:
                        break
                    j += 1
                if j >= len(line):
                    die("未闭合的字符串", ln, i + 1)
                text = _decode_escapes(line[i + 1:j])
                # 'A' is a character literal (integer code); 'ab' stays a string
                if q == "'" and len(text) == 1:
                    toks.append(Tok("NUM", str(ord(text)), ln, i + 1))
                else:
                    toks.append(Tok("STR", text, ln, i + 1))
                i = j + 1
                continue
            if ch.isdigit() or (ch == "." and i + 1 < len(line) and line[i + 1].isdigit()):
                val, j = _scan_number(line, i)
                toks.append(Tok("NUM", val, ln, i + 1))
                i = j
                continue
            if ch == "@":
                j = i + 1
                while j < len(line) and (line[j].isalnum() or line[j] == "_" or ord(line[j]) > 127):
                    j += 1
                if j == i + 1:
                    die("@ 后面需要常量名", ln, i + 1)
                toks.append(Tok("META", line[i + 1:j], ln, i + 1))
                i = j
                continue
            if ch.isalpha() or ch == "_" or ord(ch) > 127:
                j = i + 1
                while j < len(line) and (line[j].isalnum() or line[j] == "_" or ord(line[j]) > 127):
                    j += 1
                toks.append(Tok("ID", line[i:j], ln, i + 1))
                i = j
                continue
            hit = None
            for L in op_lens:
                cand = line[i:i + L]
                if cand in op_sets[L]:
                    hit = cand
                    break
            if hit is not None:
                toks.append(Tok("OP", hit, ln, i + 1))
                i += len(hit)
                continue
            die(f"不认识的字符 {ch!r}", ln, i + 1,
                hint="可用 set op \"<符号>\" <优先级> \"<C模板>\" 自定义运算符。")

        toks.append(Tok("NEWLINE", "\n", ln, len(line) + 1))

    while len(indents) > 1:
        indents.pop()
        toks.append(Tok("DEDENT", "", toks[-1].line if toks else 1, 1))
    toks.append(Tok("EOF", "", (toks[-1].line if toks else 1) + 1, 1))
    return toks


# --------------------------------------------------------------------------
# set / config pre-pass
# --------------------------------------------------------------------------
DEFAULTS = {
    "mode": "easy", "opt": 3, "alloc": "arena", "check": True,
    "block": "auto", "sep": "auto", "flow": True, "syntax": "loose",
    "types": "infer", "unsafe": False, "out": "", "target": "native",
    "entry": "main", "cc": "", "cflags": "", "debug": False,
    "port": 8080, "threads": 1, "cache": True,
    # v0.4: auto big integers, and very high, source-level configurable limits
    "bigint": "auto",
    "stack": 1 << 26,          # 64 MiB initial arena
    "maxstr": 1 << 34,         # rep()/lpad()/rpad() result, 16 GiB
    "maxlist": 1 << 30,        # range() items, 1 G
    "maxinput": 1 << 28,       # input() line, 256 MiB
    "maxhttp": 1 << 32,        # one HTTP request, 4 GiB
    "maxpath": 1 << 22,        # path/env/system scratch, 4 MiB
    "maxtry": 1 << 18,         # nested try depth
    "maxarena": 1 << 40,       # arena growth cap, 1 TiB
    "imports": 256,            # nested use/import depth
    "stmts": 10000000,         # parser statement guard
    "timeout": 120,            # seconds, editor /api/run
    "complete": 200,           # completion candidates
    "ports": 64,               # editor port probe range
    # v0.5: signature-line association / shorthand mode
    "pocoment": "off",         # off / auto (only `.*`) / on (marker lines too)
    # v0.6: JSON libraries
    "libpath": "",             # extra local library directories (os.pathsep separated)
    "libnet": True,            # allow https:// / github: third-party libraries
    "libcache": True,          # cache downloaded libraries
    "libtimeout": 8,           # network timeout, seconds
    "libmax": 1 << 22,         # max bytes of one downloaded library, 4 MiB
    "libdepth": 32,            # max dependency depth
}

KNOWN_SETTINGS = """mode opt alloc check block sep flow syntax types unsafe out target
entry cc cflags debug stack port threads alias cache bigint maxstr maxlist
maxinput maxhttp maxpath maxtry maxarena imports stmts timeout complete ports
pocoment libpath libnet libcache libtimeout libmax libdepth
define const macro""".split()

ACTIVE_LIMITS = {k: DEFAULTS[k] for k in LIMIT_KEYS}

CANON_STRICT = {
    "fn", "let", "var", "const", "because", "else", "loop", "each", "in",
    "ret", "break", "continue", "out", "true", "false", "null",
    "and", "or", "not", "is", "isnt", "c", "do", "begin", "end",
    "match", "type", "until", "repeat", "unless",
    # v0.3: declarations, control flow and modules
    "enum", "try", "catch", "throw", "global", "pass", "use", "import", "as",
}

ALIAS_TABLE = {
    "def": "fn", "func": "fn", "fun": "fn", "function": "fn",
    "val": "let", "dim": "let", "const": "let", "var": "let",
    "if": "because", "when": "because", "ifonly": "because",
    "otherwise": "else", "elif": "else", "elseif": "else",
    "while": "loop", "for": "each",
    "return": "ret", "give": "ret",
    "print": "out", "say": "out", "echo": "out", "log": "out",
    "mod": "%", "begin": "do",
    "switch": "match", "struct": "type",
    "nil": "null", "none": "null", "elif": "else",
    "enum": "enum", "typedef": "type", "global": "global",
    "pass": "pass", "nop": "pass", "noop": "pass",
}

# Cause words (since/given/cuz/...) are loose-syntax aliases of `because`;
# effect words (so/therefore/hence/thus) are handled by the source-level
# causal layer so they can become the `->` flow arrow.
ALIAS_TABLE.update(CAUSAL_ALIASES)


def _coerce_word(w: str):
    low = w.lower()
    if low in ("on", "yes", "true", "enabled", "enable"):
        return True
    if low in ("off", "no", "false", "disabled", "disable"):
        return False
    if re.fullmatch(r"0[xX][0-9a-fA-F]+|\d+", w):
        return int(w, 0)
    if re.fullmatch(r"\d+\.\d+", w):
        return float(w)
    return w


def _val_of(rest: list[Tok]):
    if not rest:
        return True
    if len(rest) == 1:
        t = rest[0]
        if t.kind == "NUM":
            try:
                return int(t.val, 0)
            except ValueError:
                return float(t.val)
        if t.kind == "STR":
            return t.val
        return _coerce_word(t.val)
    return " ".join(t.val for t in rest)


@dataclass
class Config:
    values: dict = field(default_factory=lambda: dict(DEFAULTS))
    aliases: dict = field(default_factory=dict)     # new word -> canonical word
    consts: dict = field(default_factory=dict)      # @key -> python value
    structs: dict = field(default_factory=dict)     # type name -> [(field, ctype)]
    enums: dict = field(default_factory=dict)       # enum name -> [(member, value)]
    enum_members: dict = field(default_factory=dict)  # member -> "bc_<Enum>_<member>"
    typedefs: dict = field(default_factory=dict)    # alias name -> C type
    mode_changes: list = field(default_factory=list)
    # v0.6: what `in::->` contributed to this compilation
    libs: list = field(default_factory=list)
    provides: list = field(default_factory=list)
    macros: dict = field(default_factory=dict)
    chead: list = field(default_factory=list)
    lib_warnings: list = field(default_factory=list)
    # v0.7: everything `set` can reshape about the language itself
    shapes: dict = field(default_factory=_new_shapes)
    dialect: str = ""

    def get(self, k, default=None):
        return self.values.get(k, default)

    def shape(self, k):
        return self.shapes.get(k, {})


def _json_from_tokens(toks: list[Tok]):
    """Rebuild a JSON literal from lexer tokens (whitespace is irrelevant)."""
    parts = []
    for t in toks:
        if t.kind == "STR":
            parts.append(json.dumps(t.val, ensure_ascii=False))
        elif t.kind == "ID" and t.val.lower() in ("true", "false", "null"):
            parts.append(t.val.lower())
        elif t.kind == "ID":
            parts.append(json.dumps(t.val, ensure_ascii=False))
        else:
            parts.append(t.val)
    try:
        return json.loads("".join(parts))
    except ValueError:
        return None


SET_MACRO_SCAN = re.compile(r"(?m)^\s*(?:set|sit)\s+macro\s+(.+)$", re.I)


def source_macros(src: str) -> dict:
    """`set macro` must be known before lex(), just like `set alias` is known
    before parsing: macros rewrite source text, not tokens."""
    out = {}
    for m in SET_MACRO_SCAN.finditer(src or ""):
        rest = m.group(1).strip()
        if rest.startswith("{"):
            try:
                doc = json.loads(rest)
                if isinstance(doc, dict):
                    out.update({str(k): str(v) for k, v in doc.items()})
            except ValueError:
                pass
        else:
            quoted = [a or b for a, b in re.findall(r'"([^"]*)"|\'([^\']*)\'', rest)]
            if len(quoted) >= 2:
                out[quoted[0]] = quoted[1]
    return out


def _set_one(cfg: Config, key: str, value, line_no: int):
    """Apply one setting. Also used by `set { ...json... }` and by libraries."""
    if key == "mode":
        value = str(value).lower()
        if value not in ("easy", "core", "raw"):
            die(f"mode 只能是 easy / core / raw，得到 {value!r}", line_no)
        cfg.mode_changes.append((line_no, value))
    if key == "opt":
        try:
            value = max(0, min(3, int(value)))
        except (TypeError, ValueError):
            die("opt 只能是 0..3", line_no)
    if key in LIMIT_KEYS or key in ("libtimeout", "libmax", "libdepth"):
        try:
            value = int(value, 0) if isinstance(value, str) else int(value)
        except (TypeError, ValueError):
            die(f"{key} 需要一个整数", line_no)
    if key == "bigint":
        if value is True:
            value = "on"
        elif value is False:
            value = "off"
        value = str(value).lower()
        if value not in ("auto", "on", "off"):
            die("bigint 只能是 auto / on / off", line_no)
    if key == "pocoment":
        value = normalize_pocoment(value)
        if value not in ("auto", "on", "off"):
            die("pocoment 只能是 on / auto / off（也可写 简写模式）", line_no)
    if key in ("libnet", "libcache"):
        if isinstance(value, str):
            value = value.lower() in ("on", "yes", "true", "1", "enabled")
    cfg.values[key] = value
    cfg.consts[key] = value
    # arbitrary user key -> compile-time constant, that is the point


def apply_set(group: list[Tok], cfg: Config, line_no: int):
    raw = [t for t in group if t.kind not in ("NEWLINE", "INDENT", "DEDENT")]
    # unwrap set( ... )
    if len(raw) > 1 and raw[1].val == "(":
        closing = next((i for i, t in enumerate(raw) if t.val == ")"), len(raw))
        raw = raw[2:closing]
    else:
        raw = raw[1:]
    vals = [t for t in raw if t.val not in (",", ":", "=", ";")]
    if not vals:
        die("set 需要一个键", line_no)

    # `set {"mode": "core", "opt": 3}` -- settings ARE a JSON object.
    if vals[0].val in ("{", "["):
        doc = _json_from_tokens(raw)
        if not isinstance(doc, dict):
            die("set {…} 需要一个 JSON 对象", line_no,
                hint='例：set {"mode": "core", "opt": 3, "bigint": "on"}')
        for k, v in doc.items():
            _apply_set_key(cfg, str(k).lower(), v, [], line_no, True)
        return

    key = vals[0].val.lower()
    rest = vals[1:]
    # JSON value: `set alias {"函数": "fn"}` / `set const {...}` / `set macro {...}`
    if rest and rest[0].val in ("{", "["):
        value = _json_from_tokens(raw[1:])
        if value is None:
            die(f"set {key} 的 JSON 值不合法", line_no)
    else:
        value = _val_of(rest)
    _apply_set_key(cfg, key, value, rest, line_no, False)


SHAPE_SET_KEYS = set(SHAPE_KEYS) | {
    "ops", "rules", "builtins", "ctypes", "casts", "dialect"}


def _apply_set_key(cfg: Config, key, value, rest, line_no, from_json):
    # Shaping keys were consumed by source_shapes() before lexing; don't let
    # them leak into the settings/constant table (or into `because config`).
    if key in SHAPE_SET_KEYS:
        if key == "dialect":
            cfg.dialect = str(value)
        return
    if key == "alias":
        if isinstance(value, dict):
            cfg.aliases.update({str(a): str(b) for a, b in value.items()})
        elif rest and len(rest) >= 2:
            a, b = rest[0].val, rest[-1].val
            if a in CANON_STRICT or a in ALIAS_TABLE:
                cfg.aliases[b] = a
            else:
                cfg.aliases[a] = b
        else:
            die("alias 用法: set alias <规范词> <你的词>，或 set alias {…json…}", line_no)
        return
    if key in ("const", "define"):
        if isinstance(value, dict):
            cfg.consts.update({str(k): v for k, v in value.items()})
        elif key == "define" and rest and len(rest) >= 2:
            cfg.consts[rest[0].val] = _val_of(rest[1:])
        elif isinstance(value, (str, int, float, bool)):
            cfg.consts[key] = value
        return
    if key == "macro":
        if isinstance(value, dict):
            cfg.macros.update({str(k): str(v) for k, v in value.items()})
        elif rest and len(rest) >= 2:
            cfg.macros[rest[0].val] = rest[-1].val
        return
    if isinstance(value, (dict, list)):
        # Structured compile-time value: usable from JSON libraries, `@` of it
        # is deliberately not emitted as C.
        cfg.consts[key] = value
        return
    _set_one(cfg, key, value, line_no)


def collect_types(lines, cfg):
    """Pre-pass for `type` / `enum` / type-alias declarations, so the rest of
    the compiler knows about user types and constants before parsing expressions."""
    i = 0
    while i < len(lines):
        first = next((t for t in lines[i] if t.kind not in ("INDENT", "DEDENT")), None)
        if not (first and first.kind == "ID"):
            i += 1
            continue
        w = cfg.aliases.get(first.val.lower(), first.val.lower())
        w = cfg.aliases.get(w, w)
        if w not in ("type", "struct", "typedef", "enum"):
            i += 1
            continue
        is_enum = w == "enum"
        flat, depth, j = [], 0, i
        while j < len(lines):
            flat += [t for t in lines[j] if t.kind not in ("NEWLINE", "INDENT", "DEDENT")]
            depth += sum(1 for t in lines[j] if t.val == "{")
            depth -= sum(1 for t in lines[j] if t.val == "}")
            j += 1
            if depth <= 0:
                break
        try:
            name = flat[1].val
            if is_enum:
                members, k, value = [], 2, 0
                while k < len(flat):
                    if flat[k].val in ("{", ",", ";", "}"):
                        k += 1
                        continue
                    mn = flat[k].val
                    k += 1
                    if k < len(flat) and flat[k].val == "=":
                        k += 1
                        if k < len(flat):
                            value = int(flat[k].val, 0) if flat[k].kind == "NUM" else cfg.enum_members.get(flat[k].val, value)
                            if isinstance(value, str):
                                value = 0
                            k += 1
                    members.append((mn, value))
                    cfg.enum_members[mn] = f"bc_{name}_{mn}"
                    value += 1
                cfg.enums[name] = members
            elif len(flat) > 3 and flat[2].val == "=":
                t = flat[3].val
                cfg.typedefs[name] = ("bc_" + t) if t in cfg.structs else CTYPES.get(t, t)
            else:
                fields, k = [], 2
                while k < len(flat):
                    if flat[k].val in ("{", ",", ";", "}", ":"):
                        k += 1
                        continue
                    fname = flat[k].val
                    k += 1
                    if k < len(flat) and flat[k].val == ":":
                        k += 1
                    ftype = flat[k].val if k < len(flat) else "i64"
                    k += 1
                    ft = ("bc_" + ftype) if ftype in cfg.structs else cfg.typedefs.get(ftype, CTYPES.get(ftype, "int64_t"))
                    if fname not in ("type", "struct"):
                        fields.append((fname, ft))
                cfg.structs[name] = fields
        except (IndexError, ValueError):
            pass
        i = j


def prepare(toks: list[Tok], overrides: dict | None = None) -> tuple[list[Tok], Config]:
    cfg = Config()
    st = LIB_STATE or _new_lib_state()
    # Library settings are the baseline; an explicit `set` in the user's code
    # (or --set on the CLI) always wins, because those run afterwards.
    cfg.values.update(st.get("set", {}))
    cfg.consts.update(st.get("set", {}))
    cfg.consts.update(st.get("const", {}))
    cfg.aliases.update(st.get("alias", {}))
    cfg.libs = list(st.get("loaded", []))
    cfg.provides = list(st.get("provides", []))
    cfg.macros = dict(st.get("macro", {}))
    cfg.shapes = merge_shapes(st.get("shape"))
    if st.get("wants_chead"):
        if cfg.get("unsafe"):
            cfg.chead = list(st.get("chead", []))
        else:
            cfg.lib_warnings.append("库包含 C 片段，需要 set unsafe on 才会注入")
    cfg.lib_warnings.extend(st.get("warnings", []))
    mode = str(cfg.get("mode"))
    lines: list[list[Tok]] = []
    cur: list[Tok] = []
    for t in toks:
        if t.kind == "NEWLINE":
            lines.append(cur)
            cur = []
        elif t.kind != "EOF":
            cur.append(t)
    if cur:
        lines.append(cur)

    collect_types(lines, cfg)

    out: list[Tok] = []
    for group in lines:
        first = next((t for t in group if t.kind not in ("INDENT", "DEDENT")), None)
        line_no = first.line if first else 0
        if first and first.kind == "ID":
            w = cfg.aliases.get(first.val.lower(), first.val.lower())
            if w in ("set", "sit"):
                apply_set(group, cfg, line_no)
                mode = str(cfg.get("mode"))
                continue
        for t in group:
            t.mode = mode
            out.append(t)
        out.append(Tok("NEWLINE", "\n", line_no, 0, mode))
    out.append(Tok("EOF", "", (out[-1].line if out else 1) + 1, 0, mode))

    # mode-derived defaults (unless explicitly set)
    explicit = set(k.lower() for k in st.get("set", {}))
    for group in lines:
        first = next((t for t in group if t.kind not in ("INDENT", "DEDENT")), None)
        if first and first.val.lower() in ("set", "sit"):
            vv = [t for t in group if t.kind == "ID"]
            if len(vv) > 1:
                explicit.add(vv[1].val.lower())
    for k, v in DEFAULTS.items():
        cfg.consts.setdefault(k, v)

    if overrides:
        for k, v in overrides.items():
            cfg.values[k] = v
            cfg.consts[k] = v
    if str(cfg.get("mode")) == "raw":
        for k, v in (("types", "explicit"), ("alloc", "manual"), ("check", False),
                     ("syntax", "strict"), ("flow", False), ("block", "brace")):
            if k not in explicit:
                cfg.values[k] = v
    if str(cfg.get("sep")) != "auto" and "block" not in explicit:
        cfg.values["block"] = "brace"   # 分号/逗号风格不需要缩进块
    for k in LIMIT_KEYS:
        if k in cfg.values:
            try:
                ACTIVE_LIMITS[k] = int(cfg.values[k])
            except (TypeError, ValueError):
                pass
    return out, cfg


# --------------------------------------------------------------------------
# parser
# --------------------------------------------------------------------------
PREC = {
    "=": 1, "+=": 1, "-=": 1, "*=": 1, "/=": 1, "%=": 1,
    "&=": 1, "|=": 1, "^=": 1, "<<=": 1, ">>=": 1,
    "||": 2, "&&": 3, "|": 4, "^": 5, "&": 6,
    "==": 7, "!=": 7, "<": 8, ">": 8, "<=": 8, ">=": 8, "in": 8,
    "<<": 9, ">>": 9, "+": 10, "-": 10,
    "*": 11, "/": 11, "%": 11, "**": 12,
    "??": 13,
}
ASSIGN_OPS = {"=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>="}
LAYOUT = ("NEWLINE", "INDENT", "DEDENT")
CTYPES = {
    "i8": "int8_t", "i16": "int16_t", "i32": "int32_t", "i64": "int64_t",
    "u8": "uint8_t", "u16": "uint16_t", "u32": "uint32_t", "u64": "uint64_t",
    "f32": "float", "f64": "double", "bool": "int", "byte": "uint8_t",
    "str": "BStr", "ptr": "void*", "void": "void", "list": "BList",
    "map": "BMap", "val": "BVal",
    "req": "BReq", "res": "BRes", "range": "BRange", "big": "BBig",
}

# ---- v0.4: integer literal promotion -------------------------------------
BIG_ARITH = {"+", "-", "*", "/", "%", "**", "<<", ">>", "&", "|", "^"}
BIG_CMP = {"==", "!=", "<", ">", "<=", ">="}


def is_big_num(s: str) -> bool:
    """A decimal integer literal that does not fit in int64 -> arbitrary precision."""
    if "." in s or "e" in s.lower():
        return False
    try:
        v = int(s, 10)
        return v > I64_MAX or v < I64_MIN
    except ValueError:
        return False


def literal_int(e):
    if e and e[0] == "num" and "." not in e[1] and "e" not in e[1].lower():
        try:
            return int(e[1], 10)
        except ValueError:
            return None
    return None


def const_overflow(op, a, b):
    """Fold two integer literals with Python's own big ints: if the result
    leaves int64, emit the expression in arbitrary precision instead of
    letting C wrap around (2 ** 200, 9999999999 * 9999999999, ...)."""
    x, y = literal_int(a), literal_int(b)
    if x is None or y is None:
        return False
    try:
        if op == "+":   v = x + y
        elif op == "-": v = x - y
        elif op == "*": v = x * y
        elif op == "**":
            if y < 0 or y > 100000: return False
            v = x ** y
        elif op == "<<":
            if y < 0 or y > 100000: return False
            v = x << y
        else:
            return False
    except (OverflowError, ValueError, MemoryError):
        return False
    return v > I64_MAX or v < I64_MIN


class Parser:
    def __init__(self, toks: list[Tok], cfg: Config):
        self.i = 0
        self.cfg = cfg
        self.mode = str(cfg.get("mode"))
        self.tmpn = 0
        sep = str(cfg.get("sep"))
        self.seps = {";", ","} if sep == "auto" else ({";"} if sep == "semi" else {","})
        # sep=semi/comma: newlines become pure whitespace, so expressions can
        # span lines and statements end only with the chosen separator.
        self.t = [t for t in toks if t.kind not in LAYOUT] if sep != "auto" else toks
        # v0.7: `set op` extends the precedence table; shaped unary ops too.
        self.prec = dict(PREC)
        self.prec.update({k: int(v["prec"]) for k, v in cfg.shape("op").items()
                          if v.get("kind", "infix") == "infix"})
        self.unary_ops = {k: v for k, v in cfg.shape("op").items()
                          if v.get("kind", "infix") in ("prefix", "unary", "postfix")}

    # -- token helpers --
    def pk(self, k=0) -> Tok:
        j = min(self.i + k, len(self.t) - 1)
        t = self.t[j]
        if k == 0:
            self.mode = t.mode
        return t

    def at(self, val) -> bool:
        return self.pk().val == val and self.pk().kind == "OP"

    def eat(self, val) -> bool:
        if self.at(val):
            self.i += 1
            return True
        return False

    def expect(self, val):
        t = self.pk()
        if not self.at(val):
            die(f"需要 {val!r}，得到 {t.val!r}", t.line, t.col)
        self.i += 1

    def ident(self) -> str:
        t = self.pk()
        if t.kind != "ID":
            die(f"需要标识符，得到 {t.val!r}", t.line, t.col)
        self.i += 1
        return t.val

    def canon(self, word: str):
        w = self.cfg.aliases.get(word, word)
        w = self.cfg.aliases.get(w, w)
        if w in CANON_STRICT or w == "set":
            return w
        if self.cfg.get("syntax") == "loose" or self.mode == "easy":
            return ALIAS_TABLE.get(w)
        return None

    def kw(self, name) -> bool:
        t = self.pk()
        return t.kind == "ID" and self.canon(t.val) == name

    def op(self):
        t = self.pk()
        if t.kind == "OP":
            return t.val
        if t.kind == "ID":
            c = self.canon(t.val)
            return {"and": "&&", "or": "||", "is": "==", "isnt": "!=",
                    "mod": "%", "in": "in"}.get(c)
        return None

    def skip_expr_lines(self):
        while self.pk().kind in LAYOUT:
            self.i += 1

    def eat_sep(self):
        while True:
            t = self.pk()
            if t.kind == "NEWLINE":
                self.i += 1
                continue
            if t.kind == "OP" and t.val in self.seps:
                self.i += 1
                continue
            break

    def flow_on(self) -> bool:
        return bool(self.cfg.get("flow")) and self.mode != "raw"

    # -- program --
    def parse(self):
        return self.stmt_list(set(), dedent_stop=False, top=True)

    def stmt_list(self, stops: set[str], dedent_stop=False, top=False):
        body = []
        guard = 0
        while True:
            guard += 1
            if guard > ACTIVE_LIMITS["stmts"]:
                die(f"语句过多 / 可能缺少块结束符（set stmts 可提高上限，当前 {ACTIVE_LIMITS['stmts']}）")
            t = self.pk()
            if t.kind == "EOF":
                break
            if t.kind == "DEDENT":
                if dedent_stop:
                    break
                self.i += 1
                continue
            if t.kind in ("INDENT", "NEWLINE"):
                self.i += 1
                continue
            if t.kind == "OP" and t.val in stops:
                break
            if t.kind == "ID" and self.canon(t.val) == "end":
                if "words" in stops:
                    break
            if t.kind == "OP" and t.val in self.seps:
                self.i += 1
                continue
            before = self.i
            s = self.statement()
            if s:
                body.append(s)
            self.eat_sep()
            if self.i == before:
                self.i += 1
        return body

    def parse_block(self, arrow_body=True):
        t = self.pk()
        block_cfg = str(self.cfg.get("block"))
        allow = {"brace", "indent", "words"} if block_cfg == "auto" else {block_cfg}
        if self.at("{") and "brace" in allow:
            self.i += 1
            b = self.stmt_list({"}"})
            self.expect("}")
            return b
        if self.at(":"):
            if "indent" not in allow:
                die("当前 block 设置不允许缩进式块", t.line, t.col)
            self.i += 1
            self.eat_sep()
            while self.pk().kind == "NEWLINE":
                self.i += 1
            if self.pk().kind != "INDENT":
                die("冒号之后需要缩进块", t.line, t.col)
            self.i += 1
            b = self.stmt_list(set(), dedent_stop=True)
            if self.pk().kind == "DEDENT":
                self.i += 1
            return b
        if t.kind == "ID" and self.canon(t.val) in ("do", "begin") and "words" in allow:
            self.i += 1
            self.eat_sep()
            b = self.stmt_list({"words"})
            if self.pk().kind == "ID" and self.canon(self.pk().val) == "end":
                self.i += 1
            else:
                die("do 块缺少 end", t.line, t.col)
            return b
        if arrow_body and (self.at("->") or self.at("=>")) and self.cfg.get("types") != "strict":
            self.i += 1
            self.skip_expr_lines()
            e = self.expr()
            return [("ret", e)]
        # loose fallback: a newline followed by an indented line counts as a block
        if self.pk().kind == "NEWLINE" and self.cfg.get("syntax") == "loose":
            save = self.i
            self.i += 1
            while self.pk().kind == "NEWLINE":
                self.i += 1
            if self.pk().kind == "INDENT":
                self.i += 1
                b = self.stmt_list(set(), dedent_stop=True)
                if self.pk().kind == "DEDENT":
                    self.i += 1
                return b
            self.i = save
        die("需要代码块：{ } / :缩进 / do...end / -> 表达式", t.line, t.col)

    # -- statements --
    def statement(self):
        t = self.pk()
        if t.kind == "ID":
            c = self.canon(t.val)
            if c == "fn":
                return self.fn_decl()
            if c in ("let", "var"):
                return self.var_decl(c)
            if c in ("because", "unless"):
                return self.if_stmt(c == "unless")
            if c in ("loop", "until"):
                return self.loop_stmt(c == "until")
            if c == "repeat":
                return self.repeat_stmt()
            if c == "match":
                return self.match_stmt()
            if c == "type":
                return self.type_decl()
            if c == "enum":
                return self.enum_decl()
            if c == "global":
                return self.var_decl("let")
            if c == "try":
                return self.try_stmt()
            if c == "pass":
                self.i += 1
                return ("nop",)
            if c == "do":
                return self.do_stmt()
            if c == "each":
                return self.each_stmt()
            if c == "ret":
                self.i += 1
                if self.pk().kind == "NEWLINE" or self.at("}") or self.pk().kind in ("DEDENT", "EOF"):
                    return ("ret", None)
                return ("ret", self.expr())
            if c == "break":
                self.i += 1
                return ("break",)
            if c == "continue":
                self.i += 1
                return ("cont",)
            if c == "c" and self.pk(1).val == "{" and self.pk(1).kind == "OP":
                return self.c_block()
            if c in ("set", "sit"):
                die("set 已被配置预扫描处理，不应出现在这里", t.line, t.col)
        return self.expr_stmt()

    def c_block(self):
        t = self.pk()
        if not (self.cfg.get("unsafe") or self.mode == "raw"):
            die("内联 C 需要 set unsafe on 或 mode raw", t.line, t.col)
        self.i += 2  # c {
        depth = 1
        parts = []
        while self.pk().kind != "EOF":
            x = self.pk()
            self.i += 1
            if x.val == "{" and x.kind == "OP":
                depth += 1
            elif x.val == "}" and x.kind == "OP":
                depth -= 1
                if depth == 0:
                    break
            if x.kind == "STR":
                parts.append(c_str(x.val))
            else:
                parts.append(x.val)
            if x.kind == "NEWLINE":
                parts.append("\n")
            elif x.kind != "STR":
                parts.append(" ")
        return ("cblock", "".join(parts))

    def enum_decl(self):
        """enum Code { OK = 200, FAIL = 404 } -> a real C enum."""
        t = self.pk()
        self.i += 1
        name = self.ident()
        items = []
        if self.eat("{"):
            while not self.at("}") and self.pk().kind != "EOF":
                self.skip_expr_lines()
                if self.at("}"):
                    break
                mn = self.ident()
                v = None
                if self.eat("="):
                    v = self.expr()
                items.append((mn, v))
                if not (self.eat(",") or self.eat(";")):
                    break
            self.expect("}")
        return ("enum", name, items, t.line)

    def try_stmt(self):
        """try { ... } catch e { ... } -> setjmp/longjmp based exceptions."""
        t = self.pk()
        self.i += 1
        body = self.parse_block(arrow_body=False)
        save = self.i
        j = self.i
        while j < len(self.t) and self.t[j].kind in LAYOUT:
            j += 1
        nxt = self.t[j] if j < len(self.t) else None
        if nxt and nxt.kind == "ID" and self.canon(nxt.val) == "catch":
            self.i = j + 1
            name = None
            if self.pk().kind == "ID" and self.canon(self.pk().val) is None:
                name = self.ident()
            cb = self.parse_block(arrow_body=False)
        else:
            self.i = save
            cb = []
        return ("try", body, name, cb, t.line)

    def do_stmt(self):
        """do { ... } until cond  /  do { ... } loop cond  /  bare do block."""
        t = self.pk()
        self.i += 1
        body = self.parse_block(arrow_body=False)
        save = self.i
        j = self.i
        while j < len(self.t) and self.t[j].kind in ("NEWLINE", "INDENT", "DEDENT"):
            j += 1
        nxt = self.t[j] if j < len(self.t) else None
        cond = None
        if nxt and nxt.kind == "ID":
            c = self.canon(nxt.val)
            if c in ("until", "loop", "because") or nxt.val.lower() == "while":
                self.i = j + 1
                cond = self.expr()
                if c == "until":
                    cond = ("un", "!", cond)
            else:
                self.i = save
        else:
            self.i = save
        return ("dowhile", body, cond, t.line) if cond is not None else ("block", body, t.line)

    def type_decl(self):
        """type Name { f: i64, g: str }  -> C struct, zero runtime overhead.
        `type Name = i64` is a type alias (compile-time only)."""
        t = self.pk()
        self.i += 1
        name = self.ident()
        if self.eat("="):
            alias = self.ident()
            return ("typedef", name, alias, t.line)
        fields = []
        if self.eat("{"):
            while not self.at("}") and self.pk().kind != "EOF":
                self.skip_expr_lines()
                if self.at("}"):
                    break
                f = self.ident()
                ft = None
                if self.eat(":"):
                    ft = self.ident()
                fields.append((f, ft))
                if not (self.eat(",") or self.eat(";")):
                    break
            self.expect("}")
        return ("type", name, fields, t.line)

    def match_stmt(self):
        """match x { 1 -> ..., "a" -> ..., _ -> ... }
        Compiles to a plain C if/else chain on one evaluated subject."""
        t = self.pk()
        self.i += 1
        subj = self.expr()
        if not self.at("{"):
            die("match 需要 { } 分支块", t.line, t.col)
        self.i += 1
        self.tmpn += 1
        tmp = f"bc_match_{self.tmpn}"
        cases = []
        while True:
            while self.pk().kind in ("NEWLINE", "INDENT", "DEDENT") or (
                    self.pk().kind == "OP" and self.pk().val in self.seps):
                self.i += 1
            if self.at("}") or self.pk().kind == "EOF":
                break
            pat = self.expr()
            if not (self.eat("->") or self.eat("=>")):
                die("match 分支需要 -> （例如 1 -> ...）", t.line, t.col)
            self.skip_expr_lines()
            if self.at("{"):
                self.i += 1
                body = self.stmt_list({"}"})
                self.expect("}")
            else:
                body = [self.statement()]
            cases.append((pat, body))
        self.expect("}")
        # build nested if/else, `_` is the fallback
        els = None
        for pat, body in reversed(cases):
            if pat[0] == "name" and pat[1] == "_":
                els = body
                continue
            cond = ("bin", "==", ("name", tmp), pat)
            els = [("if", cond, body, els, t.line)]
        chain = els[0] if len(els) == 1 and els[0][0] == "if" else ("seq", els or [])
        return ("seq", [("let", tmp, None, subj, t.line), chain])

    def repeat_stmt(self):
        t = self.pk()
        self.i += 1
        n = self.expr()
        self.tmpn += 1
        var = f"bc_rep_{self.tmpn}"
        if self.pk().kind == "ID" and self.pk().val == "as":
            self.i += 1
            var = self.ident()
        return ("each", var, ("range", ("num", "0"), n), self.single_or_block(), t.line)

    def fn_decl(self):
        t = self.pk()
        self.i += 1
        name = self.ident()
        self.expect("(")
        params = []
        while not self.at(")") and self.pk().kind != "EOF":
            self.skip_expr_lines()
            if self.at(")"):
                break
            pn = self.ident()
            pt = None
            if self.eat(":"):
                pt = self.ident()
            params.append((pn, pt))
            if not (self.eat(",") or self.eat(";")):
                break
            self.skip_expr_lines()
        self.expect(")")
        rett = None
        # Colon means a return type only when followed by a known type name;
        # a bare trailing colon starts an indentation-style block instead.
        if self.at(":") and self.pk(1).kind == "ID" and (
                self.pk(1).val in CTYPES or self.pk(1).val in self.cfg.structs):
            self.i += 1
            rett = self.ident()
        body = self.parse_block()
        return ("fn", name, params, rett, body, self.mode, t.line)

    def var_decl(self, kind):
        t = self.pk()
        self.i += 1
        name = self.ident()
        typ = None
        if self.eat(":"):
            typ = self.ident()
        init = None
        if self.eat("="):
            init = self.expr()
        elif self.at("->") and not self.flow_on():
            pass
        return ("let", name, typ, init, t.line)

    def if_stmt(self, negate=False):
        t = self.pk()
        self.i += 1
        cond = self.expr()
        # `because <why> :: "理由"` annotates the reason that just held;
        # the runtime can answer `why()` / `reason()` about it.
        reason = None
        if self.at("::") and self.pk(1).kind == "STR":
            reason = self.pk(1).val
            self.i += 2
        if negate:
            cond = ("un", "!", cond)
        then = self.single_or_block()
        if reason is not None:
            then = [("reason", reason)] + then
        els = None
        # else may be on the same line or the next (dedented) line
        save = self.i
        j = self.i
        while j < len(self.t) and self.t[j].kind in ("NEWLINE", "INDENT", "DEDENT"):
            j += 1
        nxt = self.t[j] if j < len(self.t) else None
        if nxt and nxt.kind == "ID" and self.canon(nxt.val) == "else":
            self.i = j + 1
            if self.kw("because"):
                els = [self.if_stmt()]
            elif self.at("->") or self.at("=>"):
                self.i += 1
                els = [self.statement()]
            else:
                els = self.single_or_block()
        else:
            self.i = save
        return ("if", cond, then, els, t.line)

    def single_or_block(self):
        if self.at("->") or self.at("=>"):
            self.i += 1
            self.skip_expr_lines()
            return [self.statement()]
        return self.parse_block()

    def loop_stmt(self, until=False):
        t = self.pk()
        self.i += 1
        if self.at("{") or self.at(":") or self.at("->") or (self.pk().kind == "ID" and self.canon(self.pk().val) in ("do", "begin")) or self.pk().kind == "NEWLINE":
            cond = None
        else:
            cond = self.expr()
            if until:
                cond = ("un", "!", cond)
        body = self.single_or_block()
        return ("loop", cond, body, t.line)

    def each_stmt(self):
        t = self.pk()
        self.i += 1
        if self.at("("):
            self.i += 1
            init = self.statement()
            if not (self.eat(";") or self.eat(",")):
                die("each 三段式需要 ;", t.line, t.col)
            cond = self.expr()
            self.eat(";") or self.eat(",")
            step = self.expr()
            self.expect(")")
            body = self.single_or_block()
            return ("each_c", init, cond, step, body, t.line)
        var = self.ident()
        if self.eat(","):
            var = (var, self.ident())
        if self.pk().kind == "ID" and self.canon(self.pk().val) == "in":
            self.i += 1
        else:
            self.eat(":")
        seq = self.expr()
        body = self.single_or_block()
        return ("each", var, seq, body, t.line)

    def expr_stmt(self):
        e = self.expr()
        if self.flow_on() and self.op() in ("->", "=>"):
            return self.flow_chain(e)
        return ("expr", e)

    def flow_chain(self, first):
        cur = first
        stmts = []
        while self.flow_on() and self.op() in ("->", "=>"):
            self.i += 1
            self.skip_expr_lines()
            t = self.pk()
            c = self.canon(t.val) if t.kind == "ID" else None
            if c == "ret":
                self.i += 1
                stmts.append(("ret", cur))
                cur = None
                break
            if c == "out":
                self.i += 1
                args = [cur]
                if self.at("("):
                    self.i += 1
                    args += self.arglist(")")
                stmts.append(("out", args))
                cur = None
                break
            target = self.unary()
            if target[0] == "call":
                cur = ("call", target[1], [cur] + target[2])
            elif target[0] in ("name", "idx", "field"):
                stmts.append(("bind", target, cur))
                cur = target
            else:
                cur = ("bin", "+", cur, target)
        if cur is not None and (not stmts or cur[0] == "call"):
            stmts.append(("expr", cur))
        if not stmts:
            return ("expr", first)
        return ("seq", stmts) if len(stmts) > 1 else stmts[0]

    # -- expressions --
    def expr(self):
        left = self.assign()
        while self.op() in ("..", "..="):
            inclusive = self.op() == "..="
            self.i += 1
            right = self.assign()
            if inclusive:
                right = ("bin", "+", right, ("num", "1"))
            left = ("range", left, right)
        return left

    def assign(self):
        left = self.ternary()
        op = self.op()
        if op in ASSIGN_OPS:
            self.i += 1
            self.skip_expr_lines()
            right = self.assign()
            return ("assign", op, left, right)
        return left

    def ternary(self):
        cond = self.bin_expr(1)
        if self.at("?"):
            self.i += 1
            self.skip_expr_lines()
            a = self.assign()
            self.expect(":")
            self.skip_expr_lines()
            b = self.assign()
            return ("tern", cond, a, b)
        return cond

    def bin_expr(self, minp=1):
        left = self.unary()
        while True:
            op = self.op()
            p = self.prec.get(op) if op else None
            if p is None or p < minp:
                break
            self.i += 1
            self.skip_expr_lines()
            right = self.bin_expr(p + 1 if op != "**" else p)
            left = ("bin", op, left, right)
        return left

    def unary(self):
        t = self.pk()
        if t.kind == "OP" and t.val in ("-", "+", "!", "~", "&", "*", "++", "--"):
            self.i += 1
            return ("un", t.val, self.unary())
        if t.kind == "OP" and t.val in self.unary_ops and \
                self.unary_ops[t.val].get("kind") in ("prefix", "unary"):
            self.i += 1
            return ("shun", t.val, self.unary())
        if t.kind == "ID" and self.canon(t.val) == "not":
            self.i += 1
            return ("un", "!", self.unary())
        e = self.postfix()
        if self.pk().kind == "OP" and self.pk().val in self.unary_ops and \
                self.unary_ops[self.pk().val].get("kind") == "postfix":
            op = self.pk().val
            self.i += 1
            return ("shun", op, e)
        return e

    def postfix(self):
        e = self.primary()
        while True:
            if self.at("("):
                self.i += 1
                args = self.arglist(")")
                e = ("call", e, args)
                continue
            if self.at("["):
                self.i += 1
                self.skip_expr_lines()
                a = None
                if not self.at(":") and not self.at("]"):
                    a = self.expr()
                if self.eat(":"):
                    self.skip_expr_lines()
                    b = None if self.at("]") else self.expr()
                    self.skip_expr_lines()
                    self.expect("]")
                    e = ("slice", e, a, b)
                    continue
                if a is None:
                    die("索引不能为空；切片写法是 a[from:to]", self.pk().line, self.pk().col)
                self.skip_expr_lines()
                self.expect("]")
                e = ("idx", e, a)
                continue
            if self.at("."):
                self.i += 1
                f = self.pk()
                self.i += 1
                if self.at("("):
                    self.i += 1
                    args = self.arglist(")")
                    e = ("method", e, f.val, args)
                    continue
                e = ("field", e, f.val)
                continue
            if self.at("++") or self.at("--"):
                op = self.pk().val
                self.i += 1
                e = ("post", op, e)
                continue
            break
        return e

    def arglist(self, close):
        args = []
        self.skip_expr_lines()
        while not self.at(close) and self.pk().kind != "EOF":
            args.append(self.expr())
            self.skip_expr_lines()
            if not (self.eat(",") or self.eat(";")):
                break
            self.skip_expr_lines()
        self.expect(close)
        return args

    def interp(self, raw):
        """f"a={x}" -> ("interp", [("str", ...), ("expr", AST), ...])."""
        parts, buf, i = [], [], 0
        while i < len(raw):
            if raw[i] == "{" and raw[i:i + 2] == "{{":
                buf.append("{")
                i += 2
                continue
            if raw[i] == "{":
                depth, j = 1, i + 1
                while j < len(raw) and depth:
                    if raw[j] == "{":
                        depth += 1
                    elif raw[j] == "}":
                        depth -= 1
                    j += 1
                if buf:
                    parts.append(("str", _decode_escapes("".join(buf))))
                    buf = []
                inner = raw[i + 1:j - 1]
                if not inner.strip():
                    die("插值 {} 里需要表达式", 0, 0)
                parts.append(("expr", Parser(lex(inner), self.cfg).expr()))
                i = j
                continue
            buf.append(raw[i])
            i += 1
        if buf:
            parts.append(("str", _decode_escapes("".join(buf))))
        return ("interp", parts)

    def lambda_expr(self, line):
        """fn(x, y) -> expr   /   fn(x) { ... }  -> a real static C function."""
        self.expect("(")
        params = []
        while not self.at(")") and self.pk().kind != "EOF":
            self.skip_expr_lines()
            if self.at(")"):
                break
            pn = self.ident()
            pt = self.ident() if self.eat(":") else None
            params.append((pn, pt))
            if not self.eat(","):
                break
            self.skip_expr_lines()
        self.expect(")")
        if self.eat("->") or self.eat("=>"):
            body = self.expr()
        elif self.at("{"):
            body = ("stmts", self.parse_block(arrow_body=False))
        else:
            die("lambda 需要 -> 表达式或 { } 函数体", line, 1)
        return ("lambda", params, body, line)

    def primary(self):
        t = self.pk()
        self.i += 1
        if t.kind == "NUM":
            return ("num", t.val)
        if t.kind == "STR":
            return ("str", t.val)
        if t.kind == "ISTR":
            return self.interp(t.val)
        if t.kind == "META":
            return ("meta", t.val)
        if t.kind == "ID":
            c = self.canon(t.val)
            if c == "true":
                return ("bool", 1)
            if c == "false":
                return ("bool", 0)
            if c == "null":
                return ("null",)
            if c == "fn" and self.at("("):
                return self.lambda_expr(t.line)
            return ("name", t.val)
        if t.val == "(" and t.kind == "OP":
            self.skip_expr_lines()
            e = self.expr()
            self.skip_expr_lines()
            self.expect(")")
            return e
        if t.val == "[" and t.kind == "OP":
            self.skip_expr_lines()
            if self.at("]"):
                return ("list", [])
            first = self.expr()
            self.skip_expr_lines()
            # [expr for x in seq] / [expr each x in seq because cond]
            nxt = self.pk()
            is_comp = (nxt.kind == "ID" and
                       (self.canon(nxt.val) in ("each", "for") or nxt.val.lower() in ("for", "each")))
            if is_comp:
                self.i += 1
                var = self.ident()
                if not (self.pk().kind == "ID" and self.canon(self.pk().val) == "in"):
                    die("推导式需要 `for x in 序列`", nxt.line, nxt.col)
                self.i += 1
                seq = self.expr()
                cond = None
                q = self.pk()
                if q.kind == "ID" and (self.canon(q.val) in ("because", "unless") or q.val.lower() in ("if", "when")):
                    neg = self.canon(q.val) == "unless"
                    self.i += 1
                    cond = self.expr()
                    if neg:
                        cond = ("un", "!", cond)
                self.skip_expr_lines()
                self.expect("]")
                return ("comp", first, var, seq, cond)
            items = [first]
            while self.eat(",") or self.eat(";"):
                self.skip_expr_lines()
                if self.at("]"):
                    break
                items.append(self.expr())
                self.skip_expr_lines()
            self.expect("]")
            return ("list", items)
        if t.val == "{" and t.kind == "OP":
            pairs = []
            self.skip_expr_lines()
            while not self.at("}") and self.pk().kind != "EOF":
                k = self.expr()
                self.expect(":")
                v = self.expr()
                pairs.append((k, v))
                self.skip_expr_lines()
                if not (self.eat(",") or self.eat(";")):
                    break
                self.skip_expr_lines()
            self.expect("}")
            return ("map", pairs)
        die(f"表达式里出现意外的 {t.val!r}", t.line, t.col)


# --------------------------------------------------------------------------
# C code generation
# --------------------------------------------------------------------------
BUILTIN_RET = {
    "out": "void", "len": "int64_t", "str": "BStr", "int": "int64_t",
    "float": "double", "alloc": "void*", "free": "void", "read": "BStr",
    "write": "int64_t", "now": "int64_t", "sleep": "void", "serve": "void",
    "req_path": "BStr", "req_method": "BStr", "req_body": "BStr",
    "res_text": "BRes", "res_json": "BRes", "panic": "void", "assert": "void",
    "arg": "BStr", "argc": "int64_t", "sub": "BStr", "pow": "int64_t",
    "cat": "BStr",
    # v0.2: math / string / list / system
    "abs": "int64_t", "min": "int64_t", "max": "int64_t", "clamp": "int64_t",
    "sqrt": "double", "rand": "int64_t", "seed": "void",
    "upper": "BStr", "lower": "BStr", "trim": "BStr", "find": "int64_t",
    "replace": "BStr", "starts": "int", "ends": "int", "split": "BList",
    "join": "BStr", "rep": "BStr", "push": "BList", "env": "BStr",
    "exit": "void",
    # v0.3: strings / containers / system / exceptions
    "chr": "BStr", "ord": "int64_t", "hex": "BStr", "bin": "BStr",
    "rev": "BStr", "count": "int64_t", "lpad": "BStr", "rpad": "BStr",
    "fmt": "BStr", "input": "BStr", "system": "int64_t",
    "at": "BStr", "first": "BStr", "last": "BStr", "pop": "BList",
    "sum": "int64_t", "sort": "BList", "range": "BList", "keys": "BList",
    "get": "BStr", "iget": "int64_t", "put": "BMap", "has": "int",
    "throw": "void", "error": "BStr",
    # v0.4: arbitrary precision entry point
    "big": "BBig",
    # v0.5: causal introspection
    "reason": "BStr", "why": "BStr",
}


def c_str(s: str) -> str:
    out = []
    for ch in s:
        o = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif o < 32 or o == 127:
            out.append(f"\\{o:03o}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


class Codegen:
    def __init__(self, ast, cfg: Config):
        self.ast = ast
        self.cfg = cfg
        self.funcs: dict[str, dict] = {}
        self.env: dict[str, str] = {}
        self.lines: list[str] = []
        self.indent = 0
        self.int_type = "BBig" if str(cfg.get("bigint", "auto")) == "on" else "int64_t"
        self.ret = self.int_type
        self.cur_mode = str(cfg.get("mode"))
        self.globals: list[str] = []
        self.globals_init: list = []
        self.pending: list = []          # AST statements lowered out of expressions
        self._flushing = False
        self.lambdas: dict = {}          # id(AST node) -> lambda info
        self.CT = dict(CTYPES)
        for sname in cfg.structs:
            self.CT[sname] = "bc_" + sname
        for alias, ct in cfg.typedefs.items():
            self.CT[alias] = ct
        # v0.7 `set ctype`: user-defined type names become real C types.
        self.CT.update(cfg.shape("ctype"))
        self._signatures()
        self._collect_lambdas()
        self._collect_globals()

    def emit(self, s):
        # Expressions can lower to statements (list comprehensions). Flush
        # them right before the line that uses them, at the current indent.
        if self.pending and not self._flushing:
            self._flushing = True
            while self.pending:
                q = self.pending.pop(0)
                if isinstance(q, str):
                    self.emit(q)
                else:
                    self.gen_stmt(q)
            self._flushing = False
        self.lines.append("    " * self.indent + s)

    # ---- declarations collected ahead of code emission ----
    def _collect_lambdas(self):
        def walk(node):
            if not isinstance(node, (tuple, list)) or not node:
                return
            if isinstance(node[0], str) and node[0] == "lambda":
                self._register_lambda(node)
            for x in node:
                if isinstance(x, (tuple, list)):
                    walk(x)
        walk(self.ast)

    def _register_lambda(self, node):
        _, params, body, line = node
        ptypes = [self.CT.get(pt, self.int_type) if pt else self.int_type for _, pt in params]
        extra = dict(zip([p for p, _ in params], ptypes))
        ret = self.int_type if body[0] == "stmts" else self.infer(body, extra)
        n = len(self.lambdas) + 1
        self.lambdas[id(node)] = {
            "name": f"bf_lam_{n}", "ret": ret, "ptypes": ptypes,
            "params": [p for p, _ in params], "body": body,
            "fnptr": f"fnptr:{ret}:{','.join(ptypes)}",
        }

    def _collect_globals(self):
        for s in self.ast:
            if s[0] != "let":
                continue
            _, name, typ, init, line = s
            ct = self.CT.get(typ) if typ else (self.infer(init) if init is not None else self.int_type)
            if ct.startswith("fnptr:"):
                _, ret, ps = ct.split(":", 2)
                self.globals.append(f"static {ret} (*{name})({ps or 'void'});")
            else:
                self.globals.append(f"static {ct} {name};")
            self.env[name] = ct
            if init is not None:
                self.globals_init.append(("expr", ("assign", "=", ("name", name), init)))

    # ---- signature inference ----
    def _signatures(self):
        fns = [s for s in self.ast if s[0] == "fn"]
        handlers = set()

        self._scan_expr_for_serve(self.ast, handlers)

        for f in fns:
            _, name, params, rett, body, mode, line = f
            ps = []
            for pn, pt in params:
                ctype = self.CT.get(pt, self.int_type) if pt else None
                if ctype is None:
                    if mode == "raw" and str(self.cfg.get("types")) == "explicit":
                        die(f"raw 模式下参数 {pn} 需要显式类型标注（如 {pn}: i64）", line)
                    ctype = "BReq" if name in handlers else self.int_type
                ps.append((pn, ctype))
            if rett:
                rc = self.CT.get(rett, self.int_type)
            elif name in handlers:
                rc = "BRes"
            elif body and body[0][0] == "ret" and body[0][1] is not None:
                rc = self.infer(body[0][1], dict(ps))
            else:
                rc = self.int_type
            # A big-integer return anywhere in the body promotes the signature.
            if rc != "BBig" and not rett:
                for st in body or []:
                    if isinstance(st, tuple) and st and st[0] == "ret" and len(st) > 1 and st[1] is not None:
                        if self.infer(st[1], dict(ps)) == "BBig":
                            rc = "BBig"
                            break
            self.funcs[name] = {"params": ps, "ret": rc, "mode": mode,
                               "handler": name in handlers, "body": body, "line": line}

    def _scan_expr_for_serve(self, node, handlers):
        if not isinstance(node, (tuple, list)) or not node:
            return
        if isinstance(node[0], str) and node[0] == "call":
            callee, args = node[1], node[2]
            if callee == ("name", "serve") and len(args) >= 2 and args[1][0] == "name":
                handlers.add(args[1][1])
        for x in node:
            if isinstance(x, (tuple, list)):
                self._scan_expr_for_serve(x, handlers)

    def num_expr(self, e):
        """Expression in a place that requires a native int64 (loop bounds,
        indices, C-API arguments): big integers are narrowed deliberately."""
        return self.as_num(e, self.infer(e))

    def cond_expr(self, e):
        if e is None:
            return "1"
        t = self.infer(e)
        x = self.gen_expr(e)
        return f"bc_big_sign({x})" if t == "BBig" else x

    def big_active(self, op, ta, tb, a=None, b=None):
        """Native int64 stays the fast path; only out-of-range literals, folded
        constant overflow or `set bigint on` switch to high precision."""
        if op not in BIG_ARITH:
            return False
        if "BStr" in (ta, tb) or "double" in (ta, tb) or "float" in (ta, tb):
            return False          # string concat / floating point win
        if "BBig" in (ta, tb):
            return True
        if str(self.cfg.get("bigint", "auto")) == "off":
            return False
        if a is not None and b is not None and const_overflow(op, a, b):
            return True
        m = str(self.cfg.get("bigint", "auto"))
        return (m == "on" and ta in ("int64_t", "int") and
                tb in ("int64_t", "int"))

    def infer(self, e, extra=None):
        env = dict(self.env)
        if extra:
            env.update(extra)
        k = e[0]
        if k == "raw":
            return e[2]
        if k == "num":
            if is_big_num(e[1]):
                return "BBig"
            if "." in e[1] or "e" in e[1].lower():
                return "double"
            if str(self.cfg.get("bigint", "auto")) == "on":
                return "BBig"        # every integer is overflow-free
            return "int64_t"
        if k == "str":
            return "BStr"
        if k in ("bool",):
            return "int"
        if k == "null":
            return "void*"
        if k == "name":
            if e[1] in self.funcs:
                return "void*"  # function reference
            return env.get(e[1], "int64_t")
        if k == "meta":
            v = self.cfg.consts.get(e[1], "")
            if isinstance(v, int) and not isinstance(v, bool) and (
                    v > I64_MAX or v < I64_MIN or str(self.cfg.get("bigint", "auto")) == "on"):
                return "BBig"
            return "BStr" if isinstance(v, str) else ("double" if isinstance(v, float) else ("int" if isinstance(v, bool) else "int64_t"))
        if k == "bin":
            op, a, b = e[1], e[2], e[3]
            if op in ("==", "!=", "<", ">", "<=", ">=", "&&", "||", "in"):
                return "int"
            ta, tb = self.infer(a, extra), self.infer(b, extra)
            if self.big_active(op, ta, tb, a, b):
                return "BBig"
            if op == "??":
                ta, tb = self.infer(a, extra), self.infer(b, extra)
                if "BStr" in (ta, tb):
                    return "BStr"
                return "double" if "double" in (ta, tb) else "int64_t"
            ta, tb = self.infer(a, extra), self.infer(b, extra)
            if ta == "BStr" or tb == "BStr":
                return "BStr"
            if "double" in (ta, tb) or "float" in (ta, tb):
                return "double"
            return ta if ta in ("void*", "BStr", "BList") else "int64_t"
        if k == "un":
            op, a = e[1], e[2]
            if op == "!":
                return "int"
            if op == "&":
                return "void*"
            t = self.infer(a, extra)
            if op == "-" and t == "BBig":
                return "BBig"
            return t
        if k == "shun":
            d = self.cfg.shape("op").get(e[1], {})
            return self.CT.get(d.get("ret", ""), d.get("ret", "")) or self.infer(e[2], extra)
        if k == "method":
            obj, fname, args = e[1], e[2], e[3]
            if fname in BUILTIN_RET or fname in self.funcs:
                return self.infer(("call", ("name", fname), [obj] + args), extra)
            return "int64_t"
        if k == "call":
            callee = e[1]
            name = callee[1] if callee[0] == "name" else None
            if name in self.cfg.structs:
                return "bc_" + name
            if name in BUILTIN_RET:
                if any(self.infer(x, extra) == "BBig" for x in e[2]):
                    if name in ("pow", "abs", "min", "max", "clamp"):
                        return "BBig"
                    if name == "big":
                        return "BBig"
                return BUILTIN_RET[name]
            shaped = self.shaped_builtin(name)
            if shaped:
                return shaped[1]["ret"]
            if name in self.funcs:
                return self.funcs[name]["ret"]
            return "int64_t"
        if k == "idx":
            bt = self.infer(e[1], extra)
            if bt in ("BStr", "BMap"):
                return "BStr"
            if bt == "BList":
                return self.elem_type(e[1])
            return "int64_t"
        if k == "slice":
            bt = self.infer(e[1], extra)
            return "BStr" if bt == "BStr" else ("BList" if bt == "BList" else "int64_t")
        if k == "field":
            if e[1][0] == "name" and e[1][1] in self.cfg.enums:
                return "int64_t"
            bt = self.infer(e[1], extra)
            if bt.startswith("bc_") and bt[3:] in self.cfg.structs:
                for fn, ft in self.cfg.structs[bt[3:]]:
                    if fn == e[2]:
                        return ft
            return "int64_t"
        if k == "assign":
            return self.infer(e[3], extra)
        if k == "list":
            return "BList"
        if k == "range":
            return "BRange"
        if k == "post":
            return self.infer(e[2], extra)
        if k in ("interp",):
            return "BStr"
        if k == "map":
            return "BMap"
        if k == "comp":
            return "BList"
        if k == "bval":
            return "BVal"
        if k == "lambda":
            info = self.lambdas.get(id(e))
            return info["fnptr"] if info else "void*"
        if k == "tern":
            ta, tb = self.infer(e[2], extra), self.infer(e[3], extra)
            if "BStr" in (ta, tb):
                return "BStr"
            if "double" in (ta, tb) or "float" in (ta, tb):
                return "double"
            if "BBig" in (ta, tb):
                return "BBig"
            return ta
        return "int64_t"

    def elem_type(self, seq):
        """Best-effort element type of a list-producing expression."""
        k = seq[0]
        if k == "list":
            return self.infer(seq[1][0]) if seq[1] else "int64_t"
        if k == "slice":
            return self.elem_type(seq[1])
        if k == "comp":
            return self.infer(seq[1])
        if k == "call" and seq[1][0] == "name":
            n, args = seq[1][1], seq[2]
            if n == "range":
                return "int64_t"
            if n in ("split", "keys", "sort"):
                return "BStr"
            if n == "push" and args:
                return self.elem_type(args[0])
            if n in ("pop",) and args:
                return self.elem_type(args[0])
        return "BVal"

    def elem_get(self, cexpr, idx, seq):
        et = self.elem_type(seq)
        if et == "BStr":
            return f"bc_list_get_s({cexpr}, {idx})"
        if et == "int64_t":
            return f"bc_list_get_i({cexpr}, {idx})"
        if et == "BBig":
            return f"bc_val_big(bc_list_get({cexpr}, {idx}))"
        return f"bc_list_get({cexpr}, {idx})"

    # ---- program ----
    def generate(self):
        L = self.lines
        L.append(f'/* Generated by Because {VERSION} -- no VM, plain C. */')
        L.append('#include "because.h"')
        L.append("")
        for libname, lines in getattr(self.cfg, "chead", []):
            L.append(f"/* in::-> {libname}: chead */")
            L.extend(lines)
        for sname, fields in self.cfg.structs.items():
            L.append(f"typedef struct bc_{sname} {{")
            for fn, ft in fields:
                L.append(f"    {ft} {fn};")
            L.append(f"}} bc_{sname};")
            L.append("")
        for alias, ct in self.cfg.typedefs.items():
            L.append(f"typedef {ct} bc_alias_{alias};")
        for ename, members in self.cfg.enums.items():
            L.append(f"enum bc_{ename} {{")
            L.append(",\n".join(f"    bc_{ename}_{mn} = {v}" for mn, v in members))
            L.append("};")
            L.append("")
        for g in self.globals:
            L.append(g)
        L.append("")
        for name, f in self.funcs.items():
            ps = ", ".join(f"{t} {n}" for n, t in f["params"]) or "void"
            L.append(f"{f['ret']} bf_{name}({ps});")
        for lm in self.lambdas.values():
            ps = ", ".join(f"{t} {n}" for n, t in zip(lm["params"], lm["ptypes"])) or "void"
            L.append(f"static {lm['ret']} {lm['name']}({ps});")
        L.append("")
        for s in self.ast:
            if s[0] == "cblock":
                self.emit(s[1])
        L.append("")
        for lm in self.lambdas.values():
            guarded = self.uses_try(lm["body"])
            if guarded:
                self.emit_try_guard()
            self.gen_lambda(lm)
            if guarded:
                self.emit_try_guard(False)
        for name, f in self.funcs.items():
            guarded = self.uses_try(f["body"])
            if guarded:
                self.emit_try_guard()
            self.gen_fn(name, f)
            if guarded:
                self.emit_try_guard(False)
        L.append("")
        entry = str(self.cfg.get("entry", "main"))
        alloc = {"arena": 0, "manual": 1, "libc": 2}.get(str(self.cfg.get("alloc")), 0)
        checks = 1 if self.cfg.get("check") else 0
        stack = int(self.cfg.get("stack", 1 << 26))
        vals = ", ".join(f"(int64_t){int(self.cfg.get(k, DEFAULTS[k]))}"
                         for k in RUNTIME_LIMITS)
        L.append("int main(int argc, char **argv) {")
        L.append(f"    bc_init({alloc}, {checks}, (size_t){stack});")
        L.append(f"    bc_limits({vals});")
        L.append("    bc_args_init(argc, argv);")
        self.indent = 1
        for gi in self.globals_init:
            self.gen_stmt(gi)
        self.indent = 0
        if entry in self.funcs:
            f = self.funcs[entry]
            args = ", ".join(self.default_arg(t) for _, t in f["params"])
            L.append(f"    (void)bf_{entry}({args});")
        else:
            die(f"入口函数 {entry!r} 不存在（用 set entry 指定）")
        L.append("    return 0;")
        L.append("}")
        return "\n".join(L) + "\n"

    def uses_try(self, node):
        if not isinstance(node, (tuple, list)) or not node:
            return False
        if isinstance(node[0], str) and node[0] == "try":
            return True
        return any(self.uses_try(x) for x in node if isinstance(x, (tuple, list)))

    def emit_try_guard(self, push=True):
        """setjmp/longjmp + -O2 makes non-volatile locals indeterminate after a
        throw. Only functions that actually use `try` need the lower opt level."""
        L = self.lines
        L.append("#if defined(__GNUC__) && !defined(__clang__)")
        L.append("#pragma GCC push_options" if push else "#pragma GCC pop_options")
        if push:
            L.append('#pragma GCC optimize ("O0")')
        L.append("#endif")
        L.append("")

    def gen_lambda(self, lm):
        self.env = dict(zip(lm["params"], lm["ptypes"]))
        self.ret = lm["ret"]
        self.indent = 0
        ps = ", ".join(f"{t} {n}" for n, t in zip(lm["params"], lm["ptypes"])) or "void"
        self.emit(f"static {lm['ret']} {lm['name']}({ps}) {{")
        self.indent = 1
        b = lm["body"]
        if b[0] == "stmts":
            self.gen_body(b[1])
            self.emit(self.default_return())
        else:
            self.emit(f"return {self.gen_expr(b)};")
        self.indent = 0
        self.emit("}")
        self.emit("")

    def default_arg(self, t):
        if t.startswith("bc_"):
            return "{0}"
        if t == "BBig":
            return "bc_big_i(0)"
        if t == "BList":
            return "bc_list_make(NULL, 0)"
        if t == "BMap":
            return "bc_map_make(NULL, NULL, 0)"
        return {"BStr": 'bc_lit("",0)', "BReq": "(BReq){0}"}.get(t, "0")

    def default_return(self):
        r = self.ret
        if r == "void":
            return "return;"
        if r == "BRes":
            return 'return bc_res_text(404, bc_lit("not found", 9));'
        if r == "BStr":
            return 'return bc_lit("", 0);'
        if r == "BList":
            return "return bc_list_make(NULL, 0);"
        if r == "BMap":
            return "return bc_map_make(NULL, NULL, 0);"
        if r == "BVal":
            return "return (BVal){0};"
        if r == "BBig":
            return "return bc_big_i(0);"
        if r.startswith("bc_"):
            return f"return ({r}){{0}};"
        return "return 0;"

    def gen_fn(self, name, f):
        self.env = dict(f["params"])
        self.ret = f["ret"]
        self.cur_mode = f["mode"]
        ps = ", ".join(f"{t} {n}" for n, t in f["params"]) or "void"
        self.indent = 0
        self.emit(f"{f['ret']} bf_{name}({ps}) {{")
        self.indent = 1
        self.gen_body(f["body"])
        self.emit(self.default_return())
        self.indent = 0
        self.emit("}")
        self.emit("")

    def gen_body(self, stmts):
        saved = dict(self.env)
        for s in stmts:
            self.gen_stmt(s)
        self.env = saved

    def gen_stmt(self, s):
        k = s[0]
        if k == "reason":
            self.emit(f"bc_set_reason(bc_lit({c_str(s[1])}, {len(s[1].encode('utf-8'))}));")
            return
        if k in ("fn", "cblock", "type", "enum", "typedef", "nop"):
            return
        if k == "seq":
            for x in s[1]:
                self.gen_stmt(x)
            return
        if k == "let":
            _, name, typ, init, line = s
            ct = self.CT.get(typ) if typ else None
            if ct is None:
                ct = self.infer(init) if init is not None else self.int_type
            self.env[name] = ct
            if ct.startswith("fnptr:"):
                _, ret, ps = ct.split(":", 2)
                if init is None:
                    self.emit(f"{ret} (*{name})({ps or 'void'});")
                else:
                    self.emit(f"{ret} (*{name})({ps or 'void'}) = {self.gen_expr(init)};")
            elif init is None:
                self.emit(f"{ct} {name};")
            else:
                self.emit(f"{ct} {name} = {self.gen_expr(init)};")
            return
        if k == "bind":
            target, val = s[1], s[2]
            if target[0] == "name":
                name = target[1]
                if name in self.env:
                    self.emit(f"{name} = {self.gen_expr(val)};")
                else:
                    ct = self.infer(val)
                    self.env[name] = ct
                    if ct.startswith("fnptr:"):
                        _, ret, ps = ct.split(":", 2)
                        self.emit(f"{ret} (*{name})({ps or 'void'}) = {self.gen_expr(val)};")
                    else:
                        self.emit(f"{ct} {name} = {self.gen_expr(val)};")
            else:
                self.emit(f"{self.gen_expr(target)} = {self.gen_expr(val)};")
            return
        if k == "expr":
            self.emit(f"{self.gen_expr(s[1])};")
            return
        if k == "out":
            args = s[1]
            for j, a in enumerate(args):
                if j:
                    self.emit("bc_out_sep();")
                t = self.infer(a)
                x = self.gen_expr(a)
                if t in ("BVal", "BList", "BMap"):
                    if t == "BVal":
                        x = f"bc_val_str({x})"
                    elif t == "BList":
                        x = f'bc_join({x}, bc_lit(", ", 2))'
                    else:
                        x = 'bc_lit("<map>", 5)'
                    t = "BStr"
                fn = {"BStr": "bc_out_s", "double": "bc_out_f", "float": "bc_out_f",
                      "int": "bc_out_b", "void*": "bc_out_ptr", "BBig": "bc_out_big"}.get(t, "bc_out_i")
                self.emit(f"{fn}({x});")
            self.emit("bc_out_nl();")
            return
        if k == "ret":
            e = s[1]
            if self.ret == "void" or e is None:
                self.emit("return;")
            else:
                self.emit(f"return {self.gen_expr(e)};")
            return
        if k == "if":
            _, cond, then, els, line = s
            self.emit(f"if ({self.cond_expr(cond)}) {{")
            self.indent += 1
            self.gen_body(then)
            self.indent -= 1
            if els:
                self.emit("} else {")
                self.indent += 1
                self.gen_body(els)
                self.indent -= 1
            self.emit("}")
            return
        if k == "loop":
            _, cond, body, line = s
            self.emit(f"while ({self.cond_expr(cond)}) {{")
            self.indent += 1
            self.gen_body(body)
            self.indent -= 1
            self.emit("}")
            return
        if k == "each":
            _, var, seq, body, line = s
            pair = isinstance(var, tuple)
            e = self.gen_expr(seq)
            if seq[0] != "range" and self.infer(seq) == "BStr":
                idxv, valv = (var if pair else ("bc_ix", var))
                self.emit(f"for (int64_t {idxv} = 0; {idxv} < ({e}).n; {idxv}++) {{")
                self.env[idxv], self.env[valv] = "int64_t", "BStr"
                self.emit(f"BStr {valv} = bc_char_at({e}, {idxv});")
                self.indent += 1
                self.gen_body(body)
                self.indent -= 1
                self.emit("}")
                return
            if pair:
                idxv, valv = var
                if seq[0] == "range":
                    self.emit(f"for (int64_t {idxv} = 0, {valv} = {self.num_expr(seq[1])}; "
                              f"{valv} < {self.num_expr(seq[2])}; {idxv}++, {valv}++) {{")
                    self.env[idxv] = self.env[valv] = "int64_t"
                else:
                    self.emit(f"for (int64_t {idxv} = 0; {idxv} < bc_list_len({e}); {idxv}++) {{")
                    self.env[idxv] = "int64_t"
                    self.env[valv] = self.elem_type(seq)
                    self.emit(f"{self.env[valv]} {valv} = {self.elem_get(e, idxv, seq)};")
            elif seq[0] == "range":
                valv = var
                self.emit(f"for (int64_t {valv} = {self.num_expr(seq[1])}; "
                          f"{valv} < {self.num_expr(seq[2])}; {valv}++) {{")
                self.env[valv] = "int64_t"
            else:
                valv, idxv = var, "bc_ix"
                self.emit(f"for (int64_t {idxv} = 0; {idxv} < bc_list_len({e}); {idxv}++) {{")
                self.env[valv] = self.elem_type(seq)
                self.emit(f"{self.env[valv]} {valv} = {self.elem_get(e, idxv, seq)};")
            self.indent += 1
            self.gen_body(body)
            self.indent -= 1
            self.emit("}")
            return
        if k == "each_c":
            _, init, cond, step, body, line = s
            # init is a statement tuple
            init_c = self.stmt_expr(init)
            self.emit(f"for ({init_c}; {self.gen_expr(cond)}; {self.gen_expr(step)}) {{")
            self.indent += 1
            self.gen_body(body)
            self.indent -= 1
            self.emit("}")
            return
        if k == "block":
            self.emit("{")
            self.indent += 1
            self.gen_body(s[1])
            self.indent -= 1
            self.emit("}")
            return
        if k == "dowhile":
            _, body, cond, line = s
            self.emit("do {")
            self.indent += 1
            self.gen_body(body)
            self.indent -= 1
            self.emit(f"}} while ({self.cond_expr(cond)});")
            return
        if k == "try":
            _, body, name, cb, line = s
            self.emit("if (BC_TRY == 0) {")
            self.indent += 1
            self.gen_body(body)
            self.emit("bc_try_leave();")
            self.indent -= 1
            self.emit("} else {")
            self.indent += 1
            self.emit("bc_try_leave();")
            if name:
                self.env[name] = "BStr"
                self.emit(f"BStr {name} = bc_error();")
            self.gen_body(cb)
            self.indent -= 1
            self.emit("}")
            return
        if k == "break":
            self.emit("break;")
            return
        if k == "cont":
            self.emit("continue;")
            return
        die(f"代码生成遇到未知语句 {k}")

    def stmt_expr(self, s):
        k = s[0]
        if k == "let":
            _, name, typ, init, line = s
            ct = self.CT.get(typ) if typ else (self.infer(init) if init else "int64_t")
            self.env[name] = ct
            return f"{ct} {name} = {self.gen_expr(init) if init else '0'}"
        if k == "expr":
            return self.gen_expr(s[1])
        if k == "bind":
            return f"{self.gen_expr(s[1])} = {self.gen_expr(s[2])}"
        return ""

    # ---- expressions ----
    def gen_expr(self, e):
        k = e[0]
        if k == "num":
            force = (str(self.cfg.get("bigint", "auto")) == "on" and
                     "." not in e[1] and "e" not in e[1].lower())
            if is_big_num(e[1]) or force:
                # Never emit an out-of-range C integer literal: build the limb
                # vector from the decimal text instead.
                return f'bc_big_lit("{e[1]}", {len(e[1])})'
            return e[1]
        if k == "str":
            s = e[1]
            return f'bc_lit({c_str(s)}, {len(s.encode("utf-8"))})'
        if k == "bool":
            return "1" if e[1] else "0"
        if k == "null":
            return "NULL"
        if k == "name":
            n = e[1]
            if n in self.funcs:
                return f"bf_{n}"
            if n in self.cfg.enum_members:
                return self.cfg.enum_members[n]
            return n
        if k == "raw":
            return e[1]
        if k == "tern":
            cond, a, b = e[1], e[2], e[3]
            ta, tb = self.infer(a), self.infer(b)
            ca, cb = self.gen_expr(a), self.gen_expr(b)
            if "BStr" in (ta, tb) and ta != tb:
                ca, cb = self.as_bstr(a, ta), self.as_bstr(b, tb)
            return f"(({self.cond_expr(cond)}) ? ({ca}) : ({cb}))"
        if k == "interp":
            return self.gen_interp(e[1])
        if k == "lambda":
            info = self.lambdas.get(id(e))
            return info["name"] if info else "0"
        if k == "bval":
            return self.as_bval(e[1])
        if k == "map":
            pairs = e[1]
            ks = ", ".join(self.as_bval(k) for k, _ in pairs)
            vs = ", ".join(self.as_bval(v) for _, v in pairs)
            n = len(pairs)
            if not n:
                return "bc_map_make(NULL, NULL, 0)"
            return f"bc_map_make((BVal[]){{{ks}}}, (BVal[]){{{vs}}}, {n})"
        if k == "comp":
            return self.gen_comp(e)
        if k == "meta":
            return self.meta_c(e[1])
        if k == "bin":
            return self.gen_bin(e)
        if k == "un":
            op, a = e[1], self.gen_expr(e[2])
            if op == "&":
                return f"(&{a})"
            if op == "*":
                return f"(*{a})"
            return f"({op}{a})"
        if k == "shun":
            d = self.cfg.shape("op").get(e[1], {})
            return render_c_template(d.get("c", "($1)"), [self.gen_expr(e[2])])
        if k == "post":
            return f"({self.gen_expr(e[2])}{e[1]})"
        if k == "assign":
            op, l, r = e[1], self.gen_expr(e[2]), self.gen_expr(e[3])
            return f"({l} {op} {r})"
        if k == "call":
            return self.gen_call(e)
        if k == "method":
            obj, fname, args = e[1], e[2], e[3]
            if fname in BUILTIN_RET or fname in self.funcs:
                return self.gen_expr(("call", ("name", fname), [obj] + args))
            callee = f"({self.gen_expr(('field', obj, fname))})"
            return f"{callee}({', '.join(self.gen_expr(a) for a in args)})"
        if k == "idx":
            base, idx = self.gen_expr(e[1]), self.num_expr(e[2])
            bt = self.infer(e[1])
            if bt == "BList":
                return self.elem_get(base, idx, e[1])
            if bt == "BStr":
                return f"bc_char_at({base}, {idx})"
            if bt == "BMap":
                return f"bc_map_get_s({base}, {self.as_bval(e[2])})"
            return f"(({base})[{idx}])"
        if k == "slice":
            base = self.gen_expr(e[1])
            a = self.num_expr(e[2]) if e[2] is not None else "0"
            bt = self.infer(e[1])
            if bt == "BList":
                b = self.num_expr(e[3]) if e[3] is not None else f"bc_list_len({base})"
                return f"bc_list_slice({base}, {a}, {b})"
            b = self.gen_expr(e[3]) if e[3] is not None else f"({base}).n"
            return f"bc_sub({base}, {a}, {b})"
        if k == "field":
            if e[1][0] == "name" and e[1][1] in self.cfg.enums:
                return f"bc_{e[1][1]}_{e[2]}"
            return f"({self.gen_expr(e[1])}.{e[2]})"
        if k == "list":
            vs = [self.as_bval(it) for it in e[1]]
            arr = ", ".join(vs)
            return f"bc_list_make((BVal[]){{{arr}}}, {len(vs)})" if vs else "bc_list_make(NULL, 0)"
        if k == "range":
            return f"bc_range({self.num_expr(e[1])}, {self.num_expr(e[2])})"
        return "0"

    # ---- dynamic value helpers / expression lowering ----
    def as_bval(self, e):
        t = self.infer(e)
        if t == "BVal":
            return self.gen_expr(e)
        macro = {"BStr": "BC_S", "double": "BC_F", "float": "BC_F",
                 "void*": "BC_P", "BList": "BC_P", "BMap": "BC_P",
                 "BBig": "BC_BIG"}.get(t, "BC_I")
        return f"{macro}({self.gen_expr(e)})"

    def as_big(self, e, t=None):
        """Lift any scalar expression into a BBig (arbitrary precision)."""
        t = t or self.infer(e)
        x = self.gen_expr(e)
        if t == "BBig":
            return x
        if t == "BVal":
            return f"bc_val_big({x})"
        if t == "BStr":
            return f"bc_big_parse({x})"
        return f"bc_big_i((int64_t)({x}))"

    def cast_template(self, direction, t):
        """`set cast "str>num" "..."`: exact type first, then a `*>num` wildcard.

        Keys are stored lower-cased by add_shape, so look up both the exact
        spelling and its lower-cased form (type names like `BStr` are mixed)."""
        casts = self.cfg.shape("cast")
        exact = f"{t}>{direction}"
        return (casts.get(exact) or casts.get(exact.lower())
                or casts.get("*>num" if direction == "num" else "*>str"))

    def as_num(self, e, t=None):
        t = t or self.infer(e)
        x = self.gen_expr(e)
        tpl = self.cast_template("num", t)
        if tpl:
            return render_c_template(tpl, [x])
        if t == "BBig":
            return f"bc_big_to_i({x})"
        if t == "BVal":
            return f"bc_val_i({x})"
        if t == "BStr":
            return f"bc_parse_i({x})"
        return x

    def as_bstr(self, e, t=None):
        t = t or self.infer(e)
        x = self.gen_expr(e)
        tpl = self.cast_template("str", t)
        if tpl:
            return render_c_template(tpl, [x])
        if t == "BVal":
            return f"bc_val_str({x})"
        if t == "BBig":
            return f"bc_big_str({x})"
        if t == "BStr":
            return x
        return self.to_str(e, t)

    def gen_interp(self, parts):
        cur = None
        for kind, val in parts:
            if kind == "str":
                piece = f'bc_lit({c_str(val)}, {len(val.encode("utf-8"))})'
            else:
                piece = self.as_bstr(val)
            cur = piece if cur is None else f"bc_cat({cur}, {piece})"
        return cur or 'bc_lit("", 0)'

    def gen_comp(self, e):
        """[expr for x in seq because cond] -> a plain C loop + list push."""
        _, expr, var, seq, cond = e
        self.tmpc = getattr(self, "tmpc", 0) + 1
        tmp = f"bc_comp_{self.tmpc}"
        push = ("expr", ("call", ("name", "bc_list_push"),
                         [("un", "&", ("name", tmp)), ("bval", expr)]))
        body = [push] if cond is None else [("if", cond, [push], None, 0)]
        self.pending.append(("let", tmp, None, ("list", []), 0))
        self.pending.append(("each", var, seq, body, 0))
        self.env[tmp] = "BList"
        return tmp

    def meta_c(self, key):
        v = self.cfg.consts.get(key)
        if v is None:
            return "0"
        if isinstance(v, bool):
            return "1" if v else "0"
        if isinstance(v, (int, float)):
            if isinstance(v, int) and (v > I64_MAX or v < I64_MIN or
                                       str(self.cfg.get("bigint", "auto")) == "on"):
                s = str(v)
                return f'bc_big_lit("{s}", {len(s)})'
            return str(v)
        return f'bc_lit({c_str(str(v))}, {len(str(v).encode("utf-8"))})'

    BIG_FN = {"+": "bc_big_add", "-": "bc_big_sub", "*": "bc_big_mul",
              "/": "bc_big_div", "%": "bc_big_mod", "**": "bc_big_pow",
              "<<": "bc_big_shl", ">>": "bc_big_shr"}

    def gen_big_bin(self, op, a, b, ta, tb):
        A, B = self.as_big(a, ta), self.as_big(b, tb)
        if op == "**":
            return f"bc_big_pow({A}, bc_big_to_i({B}))"
        if op in ("<<", ">>"):
            return f"{self.BIG_FN[op]}({A}, bc_big_to_i({B}))"
        if op in ("&", "|", "^"):
            # bitwise needs a base-2 representation; saturate to int64 here
            return f"bc_big_i(((int64_t)({self.as_num(a, ta)})) {op} ((int64_t)({self.as_num(b, tb)})))"
        return f"{self.BIG_FN[op]}({A}, {B})"

    def gen_bin(self, e):
        op, a, b = e[1], e[2], e[3]
        ta, tb = self.infer(a), self.infer(b)
        # v0.7: a shaped operator owns its C template; everything else falls
        # through to the built-in semantics below.
        shaped = self.cfg.shape("op").get(op)
        if shaped and shaped.get("kind", "infix") == "infix" and shaped.get("c"):
            A, B = self.gen_expr(a), self.gen_expr(b)
            tpl = shaped["c"]
            for k, t in (("lhs", ta), ("rhs", tb)):
                tpl = tpl.replace("$" + k + "_type", t)
            return f"({render_c_template(tpl, [A, B])})"
        if op == "in":
            if tb == "BMap":
                return f"bc_map_has({self.gen_expr(b)}, {self.as_bval(a)})"
            if tb == "BStr":
                return f"bc_in_str({self.gen_expr(b)}, {self.as_bstr(a, ta)})"
            if tb == "BList":
                if ta in ("BStr", "BVal"):
                    return f"bc_list_has_s({self.gen_expr(b)}, {self.as_bstr(a, ta)})"
                return f"bc_list_has_i({self.gen_expr(b)}, {self.as_num(a, ta)})"
            return "0"
        if op == "??":
            if "BBig" in (ta, tb):
                A, B = self.as_big(a, ta), self.as_big(b, tb)
                return f"(bc_big_sign({A}) ? ({A}) : ({B}))"
            if "BStr" in (ta, tb) or "BVal" in (ta, tb):
                return f"bc_coalesce_s({self.as_bstr(a, ta)}, {self.as_bstr(b, tb)})"
            return f"bc_coalesce_i({self.as_num(a, ta)}, {self.as_num(b, tb)})"
        # comparisons and logic on arbitrary precision values
        if "BBig" in (ta, tb) and "BStr" not in (ta, tb) and op in BIG_CMP | {"&&", "||", "and", "or"}:
            if op in BIG_CMP:
                A, B = self.as_big(a, ta), self.as_big(b, tb)
                return f"(bc_big_cmp({A}, {B}) {op} 0)"
            A = f"bc_big_sign({self.as_big(a, ta)})" if ta == "BBig" else self.gen_expr(a)
            B = f"bc_big_sign({self.as_big(b, tb)})" if tb == "BBig" else self.gen_expr(b)
            cop = {"and": "&&", "or": "||"}.get(op, op)
            return f"({A} {cop} {B})"
        # big + floating point -> double (lossy by definition, like every C float)
        if "BBig" in (ta, tb) and (ta in ("double", "float") or tb in ("double", "float")):
            if ta == "BBig":
                a, ta = ("raw", f"bc_big_to_f({self.gen_expr(a)})", "double"), "double"
            if tb == "BBig":
                b, tb = ("raw", f"bc_big_to_f({self.gen_expr(b)})", "double"), "double"
        if "BVal" in (ta, tb) and "BBig" not in (ta, tb):
            a = ("raw", self.as_num(a, ta), "int64_t")
            b = ("raw", self.as_num(b, tb), "int64_t")
            ta = tb = "int64_t"
        if self.big_active(op, ta, tb, a, b):
            return self.gen_big_bin(op, a, b, ta, tb)
        if op == "+" and (ta == "BStr" or tb == "BStr"):
            return f"bc_cat({self.as_bstr(a, ta)}, {self.as_bstr(b, tb)})"
        if op in ("==", "!=") and (ta == "BStr" or tb == "BStr"):
            r = f"bc_eq({self.as_bstr(a, ta)}, {self.as_bstr(b, tb)})"
            return r if op == "==" else f"(!{r})"
        if op in ("<", ">", "<=", ">=") and (ta == "BStr" or tb == "BStr"):
            return f"(bc_cmp({self.as_bstr(a, ta)}, {self.as_bstr(b, tb)}) {op} 0)"
        if op == "**":
            return f"bc_pow((int64_t)({self.gen_expr(a)}), (int64_t)({self.gen_expr(b)}))"
        if op == "/" and self.cfg.get("check") and ta in ("int64_t", "int"):
            return f"(bc_assert(({self.gen_expr(b)}) != 0, bc_lit(\"division by zero\", 16)), ({self.gen_expr(a)}) / ({self.gen_expr(b)}))"
        cop = {"and": "&&", "or": "||"}.get(op, op)
        return f"({self.gen_expr(a)} {cop} {self.gen_expr(b)})"

    def shaped_builtin(self, name):
        """Resolve `avg(1,2)` against `set builtin "avg($x,$y)" ...`."""
        if not name:
            return None
        for pat, d in self.cfg.shape("builtin").items():
            m = re.fullmatch(r"\s*([\w\u4e00-\u9fff]+)\s*\(([^)]*)\)\s*", str(pat))
            if m and m.group(1) == name:
                params = [p.strip().lstrip("$") for p in m.group(2).split(",") if p.strip()]
                return params, d
        return None

    def to_str(self, e, t):
        x = self.gen_expr(e)
        if t == "BVal":
            return f"bc_val_str({x})"
        if t == "BBig":
            return f"bc_big_str({x})"
        return {"double": f"bc_str_f({x})", "float": f"bc_str_f({x})",
                "int": f"bc_str_b({x})", "void*": f"bc_str_ptr({x})"}.get(t, f"bc_str_i({x})")

    def gen_call(self, e):
        callee, args = e[1], e[2]
        name = callee[1] if callee[0] == "name" else None
        A = [self.gen_expr(x) for x in args]
        T = [self.infer(x) for x in args]
        if name in BUILTIN_RET:
            return self.builtin(name, args, A, T)
        shaped = self.shaped_builtin(name)
        if shaped:
            params, d = shaped
            tpl = d.get("c", "0")
            for i, p in enumerate(params):
                tpl = tpl.replace("$" + p, A[i] if i < len(A) else "0")
            return f"({render_c_template(tpl, A)})"
        if name in self.cfg.structs:
            fields = self.cfg.structs[name]
            init = ", ".join(f".{f} = {A[i] if i < len(A) else '0'}"
                             for i, (f, _) in enumerate(fields))
            return f"((bc_{name}){{{init}}})"
        if name in self.funcs:
            return f"bf_{name}({', '.join(A)})"
        return f"({self.gen_expr(callee)}({', '.join(A)}))"

    def builtin(self, n, args, A, T):
        a0 = A[0] if A else "0"
        t0 = T[0] if T else "int64_t"
        # Numeric view of arguments for builtins that expect int64_t/double.
        N = [f"bc_big_to_i({x})" if t == "BBig" else x for x, t in zip(A, T)]
        n0 = N[0] if N else "0"
        if n == "reason":
            return f"bc_set_reason({self.as_bstr(args[0], t0)})" if A else "bc_reason()"
        if n == "why":
            return "bc_reason()"
        if n == "big":
            return self.as_big(args[0], t0) if args else "bc_big_i(0)"
        if n == "pow" and "BBig" in T:
            return f"bc_big_pow({self.as_big(args[0], t0)}, bc_big_to_i({self.as_big(args[1], T[1])}))"
        if n in ("hex", "bin") and t0 == "BBig":
            return f"bc_big_{n}({a0})"
        if n == "abs" and t0 == "BBig":
            return f"bc_big_abs({a0})"
        if n in ("min", "max") and "BBig" in T:
            x, y = self.as_big(args[0], t0), self.as_big(args[1], T[1])
            op = "<=" if n == "min" else ">="
            return f"(bc_big_cmp({x}, {y}) {op} 0 ? ({x}) : ({y}))"
        if n == "clamp" and "BBig" in T:
            x, lo, hi = self.as_big(args[0], t0), self.as_big(args[1], T[1]), self.as_big(args[2], T[2])
            return f"(bc_big_cmp({x}, {lo}) < 0 ? ({lo}) : (bc_big_cmp({x}, {hi}) > 0 ? ({hi}) : ({x})))"
        if n == "out":
            parts = []
            for j, x in enumerate(A):
                if j:
                    parts.append("bc_out_sep()")
                t = T[j]
                if t in ("BVal", "BList", "BMap"):
                    if t == "BVal":
                        x = f"bc_val_str({x})"
                    elif t == "BList":
                        x = f'bc_join({x}, bc_lit(", ", 2))'
                    else:
                        x = 'bc_lit("<map>", 5)'
                    t = "BStr"
                fn = {"BStr": "bc_out_s", "double": "bc_out_f", "float": "bc_out_f",
                      "int": "bc_out_b", "void*": "bc_out_ptr", "BBig": "bc_out_big"}.get(t, "bc_out_i")
                parts.append(f"{fn}({x})")
            return "(" + ", ".join(parts + ["bc_out_nl()"]) + ")"
        if n == "len":
            return f"bc_list_len({a0})" if t0 == "BList" else f"(int64_t)({a0}).n"
        if n == "str":
            if t0 == "BStr":
                return a0
            if t0 == "BVal":
                return f"bc_val_str({a0})"
            return self.to_str(args[0], t0)
        if n == "int":
            if t0 == "BStr":
                return f"bc_parse_i({a0})"
            if t0 == "BVal":
                return f"bc_val_i({a0})"
            if t0 == "BBig":
                return f"bc_big_to_i({a0})"
            return f"((int64_t)({a0}))"
        if n == "float":
            if t0 == "BStr":
                return f"bc_parse_f({a0})"
            if t0 == "BBig":
                return f"bc_big_to_f({a0})"
            return f"((double)({a0}))"
        if n == "alloc":
            return f"bc_raw_alloc((size_t)({n0}))" if str(self.cfg.get("alloc")) != "arena" else f"bc_alloc((size_t)({n0}))"
        if n == "free":
            return f"bc_raw_free({a0})"
        if n == "read":
            return f"bc_file_read({a0})"
        if n == "write":
            return f"bc_file_write({A[0]}, {A[1]})"
        if n == "now":
            return "bc_time_ms()"
        if n == "sleep":
            return f"bc_sleep({n0})"
        if n == "serve":
            h = A[1] if len(A) > 1 else "0"
            if len(args) > 1 and args[1][0] == "name":
                h = f"(BcHandler)bf_{args[1][1]}"
            return f"bc_serve((int)({n0}), {h})"
        if n in ("req_path", "req_method", "req_body"):
            return f"bc_{n}({a0})"
        if n in ("res_text", "res_json"):
            return f"bc_{n}((int)({n0}), {A[1] if len(A) > 1 else 'bc_lit(\"\",0)'})"
        if n == "panic":
            return f"bc_panic({a0})"
        if n == "assert":
            return f"bc_assert((int)({n0}), {A[1] if len(A) > 1 else 'bc_lit(\"assert\",6)'})"
        if n == "arg":
            return f"bc_arg({n0})"
        if n == "argc":
            return "bc_argc()"
        if n == "sub":
            return f"bc_sub({A[0]}, {N[1] if len(N) > 1 else '0'}, {N[2] if len(N) > 2 else '0'})"
        if n == "pow":
            return f"bc_pow({N[0]}, {N[1] if len(N) > 1 else '0'})"
        if n == "cat":
            return f"bc_cat({A[0]}, {A[1]})"
        if n == "push":
            v = args[1] if len(args) > 1 else ("num", "0")
            return f"bc_list_append({a0}, {self.as_bval(v)})"
        if n == "fmt":
            vals = ", ".join(self.as_bval(x) for x in args[1:])
            arr = f"(BVal[]){{{vals}}}" if vals else "NULL"
            return f"bc_fmt({a0}, {arr}, {len(args) - 1})"
        if n in ("lpad", "rpad"):
            c = A[2] if len(A) > 2 else 'bc_lit(" ", 1)'
            if len(args) > 2 and self.infer(args[2]) != "BStr":
                c = f"bc_chr({c})"
            return f"bc_pad({A[0]}, {N[1] if len(N) > 1 else '0'}, {c}, {1 if n == 'lpad' else 0})"
        if n in ("get", "iget", "put", "has"):
            k = self.as_bval(args[1]) if len(args) > 1 else "BC_I(0)"
            if n == "get":
                return f"bc_map_get_s({a0}, {k})"
            if n == "iget":
                return f"bc_map_get_i({a0}, {k})"
            if n == "has":
                return f"bc_map_has({a0}, {k})"
            v = self.as_bval(args[2]) if len(args) > 2 else "BC_I(0)"
            return f"bc_map_put({a0}, {k}, {v})"
        if n == "at":
            return f"bc_list_get_s({a0}, {N[1] if len(N) > 1 else '0'})"
        if n in ("chr", "ord", "hex", "bin", "rev", "count", "input",
                 "system", "error", "throw", "first", "last", "pop",
                 "sum", "sort", "range", "keys"):
            fn = {"first": "bc_list_first_s", "last": "bc_list_last_s",
                  "pop": "bc_list_pop", "sum": "bc_list_sum_i",
                  "sort": "bc_list_sort_s", "range": "bc_list_range",
                  "keys": "bc_map_keys"}.get(n, f"bc_{n}")
            return f"{fn}({', '.join(N)})"
        if n in ("abs", "min", "max", "clamp", "sqrt", "rand", "seed",
                 "upper", "lower", "trim", "find", "replace", "starts",
                 "ends", "split", "join", "env", "exit"):
            return f"bc_{n}({', '.join(N)})"
        if n == "rep":
            return f"bc_repeat({A[0]}, {N[1] if len(N) > 1 else '1'})"
        return f"{n}({', '.join(N)})"


# --------------------------------------------------------------------------
# driver
# --------------------------------------------------------------------------
def compile_source(src: str, cfg: Config):
    toks = lex(src)
    toks, cfg = prepare(toks)
    ast = Parser(toks, cfg).parse()
    cg = Codegen(ast, cfg)
    return cg.generate(), cfg


def default_cc():
    return str(DEFAULTS.get("cc") or "gcc")


def cache_dir():
    """MinGW gcc cannot write to non-ASCII `-o` paths, so prefer ASCII-only
    cache locations (the user home may contain Chinese characters)."""
    cands = [os.environ.get("BECAUSE_CACHE"),
             os.path.join(ROOT, ".cache"),
             os.path.join(tempfile.gettempdir(), "because"),
             "C:/ProgramData/because" if os.name == "nt" else "/tmp/because"]
    for base in cands:
        if not base:
            continue
        d = os.path.join(base, VERSION)
        if not d.isascii():
            continue
        try:
            os.makedirs(d, exist_ok=True)
            return d
        except OSError:
            continue
    return os.path.join(ROOT, ".cache")


def runtime_object(cc, debug=False, extra="", verbose=False):
    """The runtime never changes with user code. Compile it once into a cached
    .o and link that from then on (this is the dominant cost of a build)."""
    csrc = os.path.join(RUNTIME_DIR, "because.c")
    hdr = os.path.join(RUNTIME_DIR, "because.h")
    try:
        digest = hashlib.sha256()
        for p in (csrc, hdr):
            with open(p, "rb") as f:
                digest.update(f.read())
        digest.update(repr([cc, debug, extra, VERSION]).encode())
        key = digest.hexdigest()[:20]
        d = cache_dir()
        obj = os.path.join(d, "rt_" + key + (".obj" if os.name == "nt" else ".o"))
        if os.path.isfile(obj) and os.path.getsize(obj) > 0:
            return obj
        tmp = obj + ".tmp"
        cmd = [cc, "-O2", "-std=c11"]
        if debug:
            cmd.append("-g")
        cmd += ["-I", RUNTIME_DIR, "-c", csrc, "-o", tmp]
        if extra:
            cmd += shlex.split(extra)
        p = subprocess.run(cmd, capture_output=True, text=True)
        if p.returncode != 0:
            if verbose:
                print("[because] 运行时缓存不可用，回退到源码编译: " + p.stderr.strip()[:200])
            return csrc
        os.replace(tmp, obj)
        if verbose:
            print(f"[because] 运行时已缓存: {obj}")
        return obj
    except (OSError, FileNotFoundError) as e:
        if verbose:
            print(f"[because] 运行时缓存跳过: {e}")
        return csrc


def build(src_path: str, overrides: dict | None = None, emit_c_path: str | None = None,
          run_after=False, verbose=False, ccode=None):
    if ccode is None:
        with open(src_path, "r", encoding="utf-8") as f:
            src = f.read()
        toks = lex(src, os.path.dirname(os.path.abspath(src_path)))
        toks, cfg = prepare(toks, overrides)
        ast = Parser(toks, cfg).parse()
        ccode = Codegen(ast, cfg).generate()
    else:
        toks, cfg = prepare(lex(open(src_path, encoding="utf-8").read(),
                               os.path.dirname(os.path.abspath(src_path))), overrides)

    base = os.path.splitext(os.path.basename(src_path))[0]
    outdir = os.path.dirname(os.path.abspath(src_path))
    exe = str(cfg.get("out")) or (base + (".exe" if os.name == "nt" else ""))
    if not os.path.isabs(exe):
        exe = os.path.join(outdir, exe)
    if os.name == "nt" and not exe.endswith(".exe"):
        exe += ".exe"
    # Generated C lives next to the requested output binary, not in the
    # source directory (keeps example/ source trees clean).
    cdir = os.path.dirname(os.path.abspath(exe)) if cfg.get("out") else outdir
    os.makedirs(cdir, exist_ok=True)
    cpath = emit_c_path or os.path.join(cdir, base + ".c")
    with open(cpath, "w", encoding="utf-8") as f:
        f.write(ccode)
    if verbose:
        print(f"[because] C 已生成: {cpath}")
    if str(cfg.get("target")) == "c":
        return cpath, cfg

    cc = str(cfg.get("cc")) or default_cc()
    opt = int(cfg.get("opt", 3))
    extra = str(cfg.get("cflags") or "").strip()
    rt = (runtime_object(cc, bool(cfg.get("debug")), extra, verbose)
          if cfg.get("cache") else os.path.join(RUNTIME_DIR, "because.c"))
    cmd = [cc, f"-O{opt}", "-std=c11", "-I", RUNTIME_DIR, cpath, rt, "-o", exe]
    if cfg.get("debug"):
        cmd.insert(1, "-g")
    if extra:
        cmd += shlex.split(extra)
    if os.name == "nt":
        cmd.append("-lws2_32")
    else:
        cmd.append("-lm")
    if verbose:
        print("[because] " + " ".join(cmd))
    try:
        p = subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError:
        raise BcError(f"找不到 C 编译器 {cc!r}。请安装 MinGW-w64/Clang 并加入 PATH，"
                      f"或在代码里写 set cc \"C:/path/to/gcc.exe\"。")
    if p.returncode != 0:
        ds = parse_cc_errors(p.stderr, ccode)
        e = BcError("C 编译失败:\n" + (p.stderr or p.stdout))
        if ds:
            e.diagnostics = ds
        raise e
    if p.stderr.strip() and verbose:
        print("[because] cc: " + p.stderr.strip())
    if verbose:
        print(f"[because] 可执行文件: {exe}")
    if run_after:
        subprocess.run([exe], check=False)
    return exe, cfg


# --------------------------------------------------------------------------
# compiler-as-a-service: used by the front-end editor shell
# --------------------------------------------------------------------------
SETTING_DOCS = {
    "mode": "语法层与运行时层：easy / core / raw",
    "opt": "C 编译器优化级别 0..3",
    "alloc": "分配策略：arena / manual / libc",
    "check": "边界、空值与除零检查 on/off",
    "block": "块写法：brace / indent / words / auto",
    "sep": "语句分隔符：auto / semi / comma",
    "flow": "是否启用 -> 流向语法 on/off",
    "syntax": "关键字别名：loose / strict",
    "types": "类型推导：infer / explicit",
    "unsafe": "允许内联 C on/off",
    "out": "输出可执行文件名",
    "target": "native / c",
    "entry": "入口函数名（默认 main）",
    "cc": "指定 C 编译器路径",
    "cflags": "附加 C 编译参数",
    "debug": "附加 -g 调试信息 on/off",
    "stack": "arena 初始容量（字节，默认 64 MiB，自动增长）",
    "port": "自定义编译期常量（HTTP 端口）",
    "threads": "自定义编译期常量",
    "alias": "set alias <规范词> <你的词>",
    "cache": "缓存已编译的 C 运行时目标文件，加速反复编译 on/off",
    "bigint": "整数溢出策略：auto（超限字面量自动高精度）/ on（全部整数高精度）/ off",
    "maxstr": "rep()/lpad()/rpad() 结果字符数上限",
    "maxlist": "range() 列表元素个数上限",
    "maxinput": "input() 单行字节数上限",
    "maxhttp": "单次 HTTP 请求字节数上限（按 Content-Length 读完整）",
    "maxpath": "路径/环境变量/system 命令缓冲区上限",
    "maxtry": "try 嵌套层数上限",
    "maxarena": "arena 自动增长上限（字节）",
    "imports": "use/import 嵌套展开层数上限",
    "stmts": "单块语句数保护上限",
    "timeout": "编辑器运行程序超时秒数",
    "complete": "Tab 补全候选数量上限",
    "ports": "编辑器端口探测范围",
    "pocoment": "简写/关联模式：on（标志语句自动关联）/ auto（仅 .*）/ off",
    # v0.6: JSON libraries
    "libpath": "本地库额外搜索目录（用 ; 分隔多个）",
    "libnet": "允许 https:// / github: 网络第三方库 on/off",
    "libcache": "缓存已下载的库 on/off",
    "libtimeout": "网络库下载超时（秒）",
    "libmax": "单个网络库最大字节数（默认 4 MiB）",
    "libdepth": "库依赖递归最大层数",
    "define": "set define <名> <值>：只加编译期常量，不改配置",
    "const": "set const {…json…}：批量编译期常量",
    "macro": "set macro {…json…} 或 set macro \"f($x)\" \"…\"：源码级宏",
    # v0.7: shaping layer
    "op": "set op \"<符号>\" <优先级> \"<C模板>\"：自定义运算符",
    "rule": "set rule \"<形态 $1>\" \"<改写 $1>\"：自定义语句形态",
    "builtin": "set builtin \"f($x)\" \"<C模板>\"：自定义内置函数",
    "ctype": "set ctype <名字> <C类型>：自定义类型名",
    "cast": "set cast \"str>num\" \"<C模板>\"：自定义类型转换",
    "dialect": "给这套塑形规则起个名字（because config 可导出成库）",
}

KEYWORDS = sorted(CANON_STRICT | {"set", "sit", "in", "in::->"})
BUILTINS = sorted(BUILTIN_RET)
TYPENAMES = sorted(CTYPES)
MODES = ["easy", "core", "raw"]


def pipeline(src, filename="main.bc", overrides=None):
    """lex -> set pre-pass -> AST -> C. Raises BcError with rich diagnostics."""
    toks = lex(src, os.path.dirname(os.path.abspath(filename)))
    toks, cfg = prepare(toks, overrides)
    ast = Parser(toks, cfg).parse()
    return Codegen(ast, cfg).generate(), cfg


def diagnose(src, filename="main.bc", overrides=None):
    """Return (c_code, cfg, diagnostics); never raises for source errors."""
    try:
        c, cfg = pipeline(src, filename, overrides)
        return c, cfg, []
    except BcError as e:
        return "", None, attach_frames(e.diagnostics, src, filename)


def current_config(src, filename="main.bc"):
    # The set pre-pass works even when the code below it is half-typed,
    # which is exactly when completion is requested.
    try:
        _, cfg = prepare(lex(src, os.path.dirname(os.path.abspath(filename))))
        return cfg
    except BcError:
        return Config()


def config_json(src, filename="main.bc"):
    """`set` is JSON: export the effective settings as a plain JSON object.
    The result can be imported verbatim with `in::-> "settings.json"`."""
    cfg = current_config(src, filename)
    vals = {str(k): v for k, v in cfg.values.items()}
    # v0.7: a dialect is just a JSON library. `because config -o d.json` then
    # `in::-> "d.json"` round-trips every shaping rule verbatim.
    shapes = {k: v for k, v in cfg.shapes.items() if v}
    if shapes:
        vals["shape"] = shapes
    if cfg.dialect:
        vals["dialect"] = cfg.dialect
    text = json.dumps(vals, ensure_ascii=False, indent=2, sort_keys=True, default=str)
    return text, cfg


def library_candidates(before, ln):
    """Tab after `in::-> "` offers official library names (and network form)."""
    m = re.search(r"\bin\s*::\s*->\s*(?:(?:set|sit)\s+)?(['\"])([^'\"]*)$", before, re.I)
    if not m:
        return []
    q, frag = m.group(1), m.group(2)
    out = []
    for item in official_libs():
        if frag and not item["name"].lower().startswith(frag.lower()):
            continue
        out.append({"label": item["name"], "kind": "library",
                    "detail": item["description"] or f"官方库 {item['version']}",
                    "insert": q + item["name"] + q, "prefix": frag,
                    "start": m.start(1), "line": ln, "whole": False})
    if not frag or "https".startswith(frag.lower()):
        out.append({"label": "https://…", "kind": "library",
                    "detail": "网络第三方库（JSON URL）", "insert": q + "https://host/lib.json" + q,
                    "prefix": frag, "start": m.start(1), "line": ln, "whole": False})
    return out[:ACTIVE_LIMITS["complete"]]


def completions(src, line, col):
    """Context aware Tab-completion candidates."""
    lines = src.splitlines() or [""]
    ln = max(1, min(line, len(lines)))
    before = lines[ln - 1][:max(0, col - 1)]
    m = re.search(r"@?[A-Za-z_一-龥][A-Za-z0-9_一-龥]*$", before)
    prefix = m.group(0) if m else ""
    start = len(before) - len(prefix) if prefix else len(before)
    cfg = current_config(src)
    on_set_line = before.lstrip().startswith("set") or before.lstrip().startswith("sit")
    assoc = association_candidates(src, line, col)
    libs = library_candidates(before, ln)
    if libs:
        return (assoc + libs)[:ACTIVE_LIMITS["complete"]]

    cands = []
    if on_set_line and not re.search(r"\b(set|sit)\s+\S+\s+\S", before):
        for k in sorted(SETTING_DOCS):
            cands.append({"label": k, "kind": "setting", "detail": SETTING_DOCS[k], "insert": k})
        for m_ in MODES + ["on", "auto", "off"]:
            cands.append({"label": m_, "kind": "value", "detail": "mode / pocoment 取值", "insert": m_})
    else:
        for k in KEYWORDS:
            cands.append({"label": k, "kind": "keyword", "detail": "关键字", "insert": k})
        for w in CAUSAL_ALL:
            role = ("原因词" if w in CAUSAL_REASON else
                    "结果词" if w in CAUSAL_RESULT else
                    "因果自省" if w == "why" else
                    "否则分支" if w in ("otherwise", "orelse") else "输出")
            cands.append({"label": w, "kind": "causal", "detail": role, "insert": w})
        for b in BUILTINS:
            cands.append({"label": b, "kind": "function", "detail": "内置函数", "insert": b})
        for t in TYPENAMES:
            cands.append({"label": t, "kind": "type", "detail": "类型", "insert": t})
        for s in cfg.structs:
            cands.append({"label": s, "kind": "type", "detail": "记录类型", "insert": s})
        for a, canon in cfg.aliases.items():
            cands.append({"label": a, "kind": "alias", "detail": f"→ {canon}", "insert": a})
        for k in cfg.consts:
            cands.append({"label": "@" + k, "kind": "constant", "detail": "编译期常量", "insert": "@" + k})
        for p in getattr(cfg, "provides", []):
            cands.append({"label": p, "kind": "function", "detail": "in::-> 库提供", "insert": p})
        for p in getattr(cfg, "macros", {}):
            cands.append({"label": p, "kind": "macro", "detail": "源码级宏", "insert": p})
        for p in cfg.shape("op"):
            cands.append({"label": p, "kind": "operator", "detail": "set op 自定义运算符", "insert": p})
        for p in cfg.shape("builtin"):
            cands.append({"label": p, "kind": "function", "detail": "set builtin 自定义内置", "insert": p})
        for p in cfg.shape("ctype"):
            cands.append({"label": p, "kind": "type", "detail": "set ctype 自定义类型", "insert": p})
        ids = set(re.findall(r"\b(?:fn|let|var)\s+([A-Za-z_一-龥][A-Za-z0-9_一-龥]*)", src))
        ids |= set(re.findall(r"\bfn\s+([A-Za-z_一-龥][A-Za-z0-9_一-龥]*)", src))
        for i in sorted(ids):
            cands.append({"label": i, "kind": "variable", "detail": "源码中的名字", "insert": i})

    seen, out = set(), []
    for c in cands:
        if c["label"] in seen:
            continue
        seen.add(c["label"])
        if not prefix or c["label"].lower().startswith(prefix.lower()):
            c["prefix"] = prefix
            c["start"] = start
            c["line"] = ln
            out.append(c)
    ranked = sorted(out, key=lambda x: (x["kind"] != "keyword", x["label"].lower()))
    return (assoc + ranked)[:ACTIVE_LIMITS["complete"]]


def api_run(src, filename="main.bc"):
    """Compile + execute, returning structured output and diagnostics."""
    with tempfile.TemporaryDirectory(prefix="bc_editor_") as tmp:
        src_path = os.path.join(tmp, "main.bc")
        with open(src_path, "w", encoding="utf-8") as f:
            f.write(src)
        c, cfg, ds = diagnose(src, filename)
        if ds:
            return {"ok": False, "diagnostics": [d.as_dict() for d in ds],
                    "stdout": "", "stderr": "", "c": "", "mode": ""}
        limit = max(1, ACTIVE_LIMITS["timeout"])
        t0 = time.perf_counter()
        try:
            exe, cfg = build(src_path, {"out": os.path.join(tmp, "main.exe")}, ccode=c)
        except BcError as e:
            ds = attach_frames(e.diagnostics, src, filename)
            return {"ok": False, "diagnostics": [d.as_dict() for d in ds],
                    "stdout": "", "stderr": "", "c": c, "mode": ""}
        try:
            p = subprocess.run([exe], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=limit)
            out, err, timed_out = p.stdout, p.stderr, False
        except subprocess.TimeoutExpired as e:
            out = (e.stdout or b"").decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
            err, timed_out = "", True
        return {"ok": True, "diagnostics": [], "stdout": out, "stderr": err,
                "c": c, "mode": str(cfg.get("mode")),
                "elapsed": round((time.perf_counter() - t0) * 1000, 1),
                "timed_out": timed_out,
                "note": f"程序运行超过 {limit} 秒（例如 HTTP 服务常驻），已自动停止；set timeout 可提高上限。" if timed_out else ""}


class EditorHandler(http.server.BaseHTTPRequestHandler):
    server_version = "Because/0.5"

    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype="text/plain; charset=utf-8"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        # The editor may be opened as a plain file:// page or from another
        # local preview server. Allow those origins to reach the compiler API.
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Max-Age", "86400")
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self):
        self._send(204, b"")

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path.startswith("/api/"):
            return self.api_get(path)
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        fp = os.path.join(EDITOR_DIR, rel)
        if not os.path.isfile(fp) or ".." in rel:
            return self._send(404, "not found")
        ext = os.path.splitext(fp)[1]
        ctype = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
                 ".js": "application/javascript; charset=utf-8",
                 ".svg": "image/svg+xml"}.get(ext, "application/octet-stream")
        with open(fp, "rb") as f:
            self._send(200, f.read(), ctype)

    def api_get(self, path):
        if path == "/api/ping":
            return self._json({"ok": True, "version": VERSION, "editor": True})
        if path == "/api/meta":
            return self._json({"keywords": KEYWORDS, "builtins": BUILTINS,
                               "types": TYPENAMES, "modes": MODES,
                               "settings": SETTING_DOCS, "version": VERSION,
                               "causal": list(CAUSAL_ALL),
                               "pocoment": ["off", "auto", "on"],
                               "libs": [x["name"] for x in official_libs()],
                               "shape_keys": list(SHAPE_KEYS),
                               "runtime": RUNTIME_DIR})
        if path == "/api/shape":
            text, cfg = config_json("")
            return self._json({"shapes": cfg.shapes, "keywords": list(SHAPE_KEYS),
                               "version": VERSION})
        if path == "/api/libs":
            return self._json({"libraries": official_libs(), "version": VERSION,
                               "sources": ["local", "official", "network"]})
        if path.startswith("/api/lib"):
            from urllib.parse import parse_qs, urlparse
            name = parse_qs(urlparse(self.path).query).get("name", [""])[0]
            loc, kind = resolve_lib(name or "", None, "")
            if loc and kind in ("local", "official"):
                return self._json({"name": name, "kind": kind,
                                   "library": parse_lib(fetch_lib(loc, kind), name)})
            return self._json({"error": "not found"}, 404)
        if path == "/api/examples":
            names = sorted(f for f in os.listdir(EXAMPLES_DIR) if f.endswith(".bc")) if os.path.isdir(EXAMPLES_DIR) else []
            return self._json({"names": names})
        if path.startswith("/api/example"):
            from urllib.parse import parse_qs, urlparse
            name = parse_qs(urlparse(self.path).query).get("name", [""])[0]
            fp = os.path.join(EXAMPLES_DIR, os.path.basename(name))
            if os.path.isfile(fp) and fp.endswith(".bc"):
                return self._json({"name": name, "code": open(fp, encoding="utf-8").read()})
            return self._json({"error": "not found"}, 404)
        return self._json({"error": "unknown api"}, 404)

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return self._json({"error": "bad request"}, 400)
        p, src = self.path, data.get("code", "")
        filename = data.get("filename", "main.bc")
        if p == "/api/check":
            c, cfg, ds = diagnose(src, filename)
            return self._json({"diagnostics": [d.as_dict() for d in ds], "ok": not ds,
                               "c": c, "mode": str(cfg.get("mode")) if cfg else "",
                               "settings": {k: str(cfg.get(k)) for k in
                                            ("mode", "opt", "alloc", "check", "syntax", "block", "types", "sep")} if cfg else {},
                               "libs": cfg.libs if cfg else [],
                               "warnings": cfg.lib_warnings if cfg else []})
        if p == "/api/run":
            return self._json(api_run(src, filename))
        if p == "/api/emit":
            c, cfg, ds = diagnose(src, filename)
            return self._json({"c": c, "diagnostics": [d.as_dict() for d in ds]})
        if p == "/api/complete":
            return self._json({"items": completions(src, int(data.get("line", 1)),
                                                    int(data.get("col", 1)))})
        if p == "/api/expand":
            try:
                expanded = causal_preprocess(src)
                return self._json({"code": expanded, "changed": expanded != src,
                                   "pocoment": pocoment_mode(src)})
            except Exception as e:
                return self._json({"error": str(e)}, 400)
        if p == "/api/shape":
            text, cfg = config_json(src, filename)
            return self._json({"ok": True, "shapes": cfg.shapes, "dialect": cfg.dialect,
                               "json": json.dumps(cfg.shapes, ensure_ascii=False, indent=2)})
        if p == "/api/config":
            try:
                text, cfg = config_json(src, filename)
                return self._json({"ok": True, "config": json.loads(text), "json": text,
                                   "libs": cfg.libs, "provides": cfg.provides,
                                   "shapes": cfg.shapes, "warnings": cfg.lib_warnings})
            except BcError as e:
                return self._json({"ok": False, "diagnostics": [d.as_dict() for d in e.diagnostics]})
        return self._json({"error": "unknown api"}, 404)


def run_editor(port=7788, open_browser=True):
    """Launch the front-end editor shell and open it in the browser."""
    srv = None
    for p in range(port, port + max(1, ACTIVE_LIMITS["ports"])):
        try:
            srv = http.server.ThreadingHTTPServer(("127.0.0.1", p), EditorHandler)
            port = p
            break
        except OSError:
            continue
    if srv is None:
        raise BcError("无法启动本地编辑器服务（端口被占用）")
    url = f"http://127.0.0.1:{port}/"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"  Because  {url}", flush=True)
    print("  Ctrl+C 关闭编辑器服务", flush=True)
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n  已关闭")
    finally:
        srv.shutdown()
    return 0


def interactive_menu():
    """Double-click friendly entry point for the frozen one-file build."""
    print("=" * 60)
    print(f"  Because {VERSION}   |   后端语言 · 编译到原生机器码")
    print("=" * 60)
    print("  选择示例即可现场编译 + 运行：\n")
    demos = []
    if os.path.isdir(EXAMPLES_DIR):
        for fn in sorted(os.listdir(EXAMPLES_DIR)):
            if fn.endswith(".bc"):
                demos.append((fn, os.path.join(EXAMPLES_DIR, fn)))
    for i, (fn, _) in enumerate(demos, 1):
        print(f"    {i}. {fn}")
    print("    q. 退出")
    print("\n  命令行用法:  because.exe run 你的文件.bc")
    print("              because.exe build 你的文件.bc --set opt=3")
    outdir = os.path.join(ROOT, "build")
    while True:
        try:
            s = input("\n  选择编号 > ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return 0
        if s in ("q", "quit", "exit", ""):
            return 0
        if not s.isdigit() or not (1 <= int(s) <= len(demos)):
            print("  请输入列表中的编号")
            continue
        fn, path = demos[int(s) - 1]
        try:
            os.makedirs(outdir, exist_ok=True)
            out = os.path.join(outdir, os.path.splitext(fn)[0] + ".exe")
            print(f"\n  编译 {fn} ...")
            build(path, {"out": out}, verbose=True)
            print("  --- 运行输出 ---")
            subprocess.run([out], check=False)
        except Exception as e:
            print("  [错误]", e)
        try:
            input("\n  按回车返回菜单 ...")
        except (EOFError, KeyboardInterrupt):
            return 0


def main(argv=None):
    enable_ansi()
    ap = argparse.ArgumentParser(prog="because", description=f"Because compiler {VERSION}")
    ap.add_argument("command", nargs="?", default="ui",
                    choices=["build", "run", "emit", "check", "settings", "version",
                             "ui", "editor", "menu", "config", "libs", "lib", "shape"])
    ap.add_argument("--no-open", action="store_true", help="启动编辑器但不自动打开浏览器")
    ap.add_argument("--port", type=int, default=7788)
    ap.add_argument("file", nargs="?")
    ap.add_argument("-o", "--out", dest="out")
    ap.add_argument("-O", "--opt", dest="opt", type=int)
    ap.add_argument("--set", action="append", default=[], metavar="key=value",
                    help="命令行覆盖配置，等价于代码里的 set")
    ap.add_argument("--emit-c", dest="emit_c", action="store_true")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)

    if a.command == "version":
        print(f"Because {VERSION}  (native C backend)")
        return 0
    if a.command in ("ui", "editor"):
        return run_editor(a.port, open_browser=not a.no_open)
    if a.command == "menu":
        return interactive_menu()
    if a.command == "settings":
        print("Because 可用的 set 配置：\n")
        for k in sorted(DEFAULTS):
            print(f"  {k:<12} 默认 {DEFAULTS[k]!r}   {SETTING_DOCS.get(k, '自定义编译期常量')}")
        print("\n任意其它键都会成为编译期常量，用 @key 读取。")
        print("特殊：set alias <规范词> <你的词>  可以改关键字。")
        print("批量：set {\"mode\": \"core\", \"opt\": 3}（set 本身就是 JSON）")
        print("\n塑形（set 定义语言本身）：")
        for k in SHAPE_KEYS:
            print(f"  set {k:<9} {SETTING_DOCS.get(k, '')}")
        print("  用 because shape <file.bc> 查看某份代码把语言塑成了什么样。")
        return 0
    if a.command == "shape":
        src = ""
        if a.file:
            try:
                src = open(a.file, encoding="utf-8").read()
            except OSError as e:
                print(f"[because] 找不到文件: {e}", file=sys.stderr)
                return 1
        else:
            print("Because 塑形层：set 定义语言本身（词法 / 语法 / 类型 / 生成 / 分发）\n")
            for k in SHAPE_KEYS:
                print(f"  {k:<10} {SETTING_DOCS.get(k, '')}")
            print("\n用法: because shape <file.bc>  查看该文件生效的塑形规则")
            return 0
        try:
            cfg = current_config(src, a.file)
        except BcError as e:
            print(str(e), file=sys.stderr)
            return 1
        print(f"# {a.file} 的塑形规则" + (f"  [{cfg.dialect}]" if cfg.dialect else ""))
        any_ = False
        for k in SHAPE_KEYS:
            d = cfg.shape(k)
            if not d:
                continue
            any_ = True
            print(f"\n[{k}]")
            for key, val in d.items():
                print(f"  {key:<26} {val}")
        if not any_:
            print("\n  （无塑形规则，使用语言原生形状）")
        if cfg.libs:
            print("\n来自库: " + ", ".join(x["name"] for x in cfg.libs))
        return 0
    if a.command == "libs":
        print(f"Because 官方库（in::-> \"<名称>\" 导入）：\n")
        for x in official_libs():
            print(f"  {x['name']:<22} {x['version']:<8} {x['description']}")
        print("\n本地库：in::-> \"path/lib.json\"；网络库：in::-> \"https://host/lib.json\"")
        return 0
    if a.command == "lib":
        name = a.file or ""
        loc, kind = resolve_lib(name, None, "")
        if not loc:
            print(f"[because] 找不到库 {name!r}；用 because libs 列出官方库", file=sys.stderr)
            return 1
        print(f"# {name}  [{kind}]  {loc}")
        print(fetch_lib(loc, kind, "", 0))
        return 0
    if a.command == "config":
        if not a.file:
            print("用法: because config <file.bc> [-o settings.json]", file=sys.stderr)
            return 2
        try:
            text, cfg = config_json(open(a.file, encoding="utf-8").read(), a.file)
        except FileNotFoundError as e:
            print(f"[because] 找不到文件: {e.filename}", file=sys.stderr)
            return 1
        except BcError as e:
            print(str(e), file=sys.stderr)
            return 1
        if a.out:
            with open(a.out, "w", encoding="utf-8") as f:
                f.write(text + "\n")
            print(f"[because] 已导出 {len(cfg.libs)} 个库引用的 set 配置 -> {a.out}")
        else:
            print(text)
        return 0

    if not a.file:
        print("用法: because run|build|emit|check <file.bc>  [--set key=value]", file=sys.stderr)
        return 2
    overrides = dict(a.out and {"out": a.out} or {})
    if a.opt is not None:
        overrides["opt"] = a.opt
    for kv in a.set:
        if "=" not in kv:
            print(f"[because] --set 需要 key=value: {kv}", file=sys.stderr)
            return 2
        k, v = kv.split("=", 1)
        overrides[k.strip()] = _coerce_word(v.strip())

    try:
        if a.command == "emit":
            toks = lex(open(a.file, encoding="utf-8").read(), os.path.dirname(os.path.abspath(a.file)))
            toks, cfg = prepare(toks, overrides)
            print(Codegen(Parser(toks, cfg).parse(), cfg).generate())
            return 0
        if a.command == "check":
            toks = lex(open(a.file, encoding="utf-8").read(), os.path.dirname(os.path.abspath(a.file)))
            toks, cfg = prepare(toks, overrides)
            ast = Parser(toks, cfg).parse()
            c = Codegen(ast, cfg).generate()
            print(f"[because] OK  {len(ast)} 顶层语句, {len(c.splitlines())} 行 C")
            for k in ("mode", "opt", "alloc", "check", "syntax", "block", "types"):
                print(f"  {k:<8} = {cfg.get(k)}")
            return 0
        run_after = a.command == "run"
        exe, cfg = build(a.file, overrides, run_after=run_after, verbose=a.verbose or a.command == "build")
        if a.command == "build" and not a.emit_c:
            pass
        return 0
    except BcError as e:
        src = ""
        try:
            with open(a.file, encoding="utf-8") as f:
                src = f.read()
        except Exception:
            pass
        use_colour = sys.stderr.isatty()
        for d in e.diagnostics:
            print(render_diagnostic(d, src, a.file or "main.bc", use_colour), file=sys.stderr)
        return 1
    except FileNotFoundError as e:
        print(f"[because] 找不到文件: {e.filename}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
