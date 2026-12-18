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
import webbrowser
from dataclasses import dataclass, field

FROZEN = getattr(sys, "frozen", False)
BUNDLE = getattr(sys, "_MEIPASS", None)          # PyInstaller onefile unpack dir
ROOT = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))
VERSION = "0.2.0"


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
    "**", "->", "=>", "::", "..", "==", "!=", "<=", ">=", "&&", "||",
    "+=", "-=", "*=", "/=", "%=", "++", "--", "<<", ">>",
]
SINGLE_OPS = set("+-*/%=<>&|^~!.,:;(){}[]?")


def _indent_width(prefix: str) -> int:
    w = 0
    for ch in prefix:
        w += (8 - (w % 8)) if ch == "\t" else 1
    return w


def _decode_escapes(s: str) -> str:
    out, i = [], 0
    mp = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "\\": "\\",
          '"': '"', "'": "'", "b": "\b", "f": "\f"}
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s):
            out.append(mp.get(s[i + 1], s[i + 1]))
            i += 2
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


# NOTE: never allow a trailing dot (e.g. "0."), otherwise "0..10" would be
# lexed as "0." + ".10" instead of "0" + ".." + "10".
NUM_RE = re.compile(r"(?:0[xX][0-9a-fA-F]+|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)")


def lex(src: str) -> list[Tok]:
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
                toks.append(Tok("STR", _decode_escapes(line[i + 1:j]), ln, i + 1))
                i = j + 1
                continue
            m = NUM_RE.match(line, i)
            if m and (ch.isdigit() or (ch == "." and i + 1 < len(line) and line[i + 1].isdigit())):
                toks.append(Tok("NUM", m.group(0), ln, i + 1))
                i = m.end()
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
            two = line[i:i + 2]
            if two in MULTI_OPS:
                toks.append(Tok("OP", two, ln, i + 1))
                i += 2
                continue
            if ch in SINGLE_OPS:
                toks.append(Tok("OP", ch, ln, i + 1))
                i += 1
                continue
            die(f"不认识的字符 {ch!r}", ln, i + 1)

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
    "stack": 1048576, "port": 8080, "threads": 1, "cache": True,
}

KNOWN_SETTINGS = """mode opt alloc check block sep flow syntax types unsafe out target
entry cc cflags debug stack port threads alias cache""".split()

CANON_STRICT = {
    "fn", "let", "var", "const", "because", "else", "loop", "each", "in",
    "ret", "break", "continue", "out", "true", "false", "null",
    "and", "or", "not", "is", "isnt", "c", "do", "begin", "end",
    "match", "type", "until", "repeat", "unless",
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
}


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
    mode_changes: list = field(default_factory=list)

    def get(self, k, default=None):
        return self.values.get(k, default)


def apply_set(group: list[Tok], cfg: Config, line_no: int):
    vals = [t for t in group if t.kind not in ("NEWLINE", "INDENT", "DEDENT")]
    # unwrap set( ... )
    if len(vals) > 1 and vals[1].val == "(":
        closing = next((i for i, t in enumerate(vals) if t.val == ")"), len(vals))
        vals = vals[2:closing]
    else:
        vals = vals[1:]
    vals = [t for t in vals if t.val not in (",", ":", "=", ";")]
    if not vals:
        die("set 需要一个键", line_no)
    key = vals[0].val.lower()
    rest = vals[1:]

    if key == "alias":
        if len(rest) < 2:
            die("alias 用法: set alias <规范词> <你的词>", line_no)
        a, b = rest[0].val, rest[-1].val
        if a in CANON_STRICT or a in ALIAS_TABLE:
            cfg.aliases[b] = a
        else:
            cfg.aliases[a] = b
        return

    value = _val_of(rest)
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
    if key == "stack":
        value = int(value) if not isinstance(value, str) else int(value, 0)
    cfg.values[key] = value
    cfg.consts[key] = value
    if key not in KNOWN_SETTINGS:
        pass  # arbitrary user key -> compile-time constant, that is the point


def collect_types(lines, cfg):
    """Pre-pass for `type Name { f: i64, ... }` declarations so the rest of
    the compiler knows about record types before it parses any expression."""
    i = 0
    while i < len(lines):
        group = lines[i]
        first = next((t for t in group if t.kind not in ("INDENT", "DEDENT")), None)
        if not (first and first.kind == "ID" and
                cfg.aliases.get(first.val.lower(), first.val.lower()) in ("type", "struct")):
            i += 1
            continue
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
            fields, k = [], 2
            while k < len(flat):
                if flat[k].val in ("{", ",", ";", "}"):
                    k += 1
                    continue
                fname = flat[k].val
                k += 1
                if k < len(flat) and flat[k].val == ":":
                    k += 1
                ftype = flat[k].val if k < len(flat) else "i64"
                k += 1
                if fname not in ("type", "struct"):
                    fields.append((fname, CTYPES.get(ftype, "int64_t")))
            cfg.structs[name] = fields
        except IndexError:
            pass
        i = j


def prepare(toks: list[Tok], overrides: dict | None = None) -> tuple[list[Tok], Config]:
    cfg = Config()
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
    explicit = set()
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
    return out, cfg


# --------------------------------------------------------------------------
# parser
# --------------------------------------------------------------------------
PREC = {
    "=": 1, "+=": 1, "-=": 1, "*=": 1, "/=": 1, "%=": 1,
    "||": 2, "&&": 3, "|": 4, "^": 5, "&": 6,
    "==": 7, "!=": 7, "<": 8, ">": 8, "<=": 8, ">=": 8,
    "<<": 9, ">>": 9, "+": 10, "-": 10,
    "*": 11, "/": 11, "%": 11, "**": 12,
}
ASSIGN_OPS = {"=", "+=", "-=", "*=", "/=", "%="}
LAYOUT = ("NEWLINE", "INDENT", "DEDENT")
CTYPES = {
    "i8": "int8_t", "i16": "int16_t", "i32": "int32_t", "i64": "int64_t",
    "u8": "uint8_t", "u16": "uint16_t", "u32": "uint32_t", "u64": "uint64_t",
    "f32": "float", "f64": "double", "bool": "int", "byte": "uint8_t",
    "str": "BStr", "ptr": "void*", "void": "void", "list": "BList",
    "req": "BReq", "res": "BRes", "range": "BRange",
}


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
            return {"and": "&&", "or": "||", "is": "==", "isnt": "!=", "mod": "%"}.get(c)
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
            if guard > 200000:
                die("语句过多 / 可能缺少块结束符")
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

    def type_decl(self):
        """type Name { f: i64, g: str }  -> C struct, zero runtime overhead."""
        t = self.pk()
        self.i += 1
        name = self.ident()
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
        if negate:
            cond = ("un", "!", cond)
        then = self.single_or_block()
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
        while self.op() == "..":
            self.i += 1
            right = self.assign()
            left = ("range", left, right)
        return left

    def assign(self):
        left = self.bin_expr(1)
        op = self.op()
        if op in ASSIGN_OPS:
            self.i += 1
            self.skip_expr_lines()
            right = self.assign()
            return ("assign", op, left, right)
        return left

    def bin_expr(self, minp=1):
        left = self.unary()
        while True:
            op = self.op()
            p = PREC.get(op) if op else None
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
        if t.kind == "ID" and self.canon(t.val) == "not":
            self.i += 1
            return ("un", "!", self.unary())
        return self.postfix()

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
                idx = self.expr()
                self.expect("]")
                e = ("idx", e, idx)
                continue
            if self.at("."):
                self.i += 1
                f = self.pk()
                self.i += 1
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

    def primary(self):
        t = self.pk()
        self.i += 1
        if t.kind == "NUM":
            return ("num", t.val)
        if t.kind == "STR":
            return ("str", t.val)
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
            return ("name", t.val)
        if t.val == "(" and t.kind == "OP":
            self.skip_expr_lines()
            e = self.expr()
            self.skip_expr_lines()
            self.expect(")")
            return e
        if t.val == "[" and t.kind == "OP":
            items = self.arglist("]")
            return ("list", items)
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
        self.ret = "int64_t"
        self.cur_mode = str(cfg.get("mode"))
        self.globals: list[str] = []
        self.CT = dict(CTYPES)
        for sname in cfg.structs:
            self.CT[sname] = "bc_" + sname
        self._signatures()

    def emit(self, s):
        self.lines.append("    " * self.indent + s)

    # ---- signature inference ----
    def _signatures(self):
        fns = [s for s in self.ast if s[0] == "fn"]
        handlers = set()

        self._scan_expr_for_serve(self.ast, handlers)

        for f in fns:
            _, name, params, rett, body, mode, line = f
            ps = []
            for pn, pt in params:
                ctype = self.CT.get(pt, "int64_t") if pt else None
                if ctype is None:
                    if mode == "raw" and str(self.cfg.get("types")) == "explicit":
                        die(f"raw 模式下参数 {pn} 需要显式类型标注（如 {pn}: i64）", line)
                    ctype = "BReq" if name in handlers else "int64_t"
                ps.append((pn, ctype))
            if rett:
                rc = self.CT.get(rett, "int64_t")
            elif name in handlers:
                rc = "BRes"
            elif body and body[0][0] == "ret" and body[0][1] is not None:
                rc = self.infer(body[0][1], dict(ps))
            else:
                rc = "int64_t"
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

    def infer(self, e, extra=None):
        env = dict(self.env)
        if extra:
            env.update(extra)
        k = e[0]
        if k == "num":
            return "double" if ("." in e[1] or "e" in e[1].lower()) else "int64_t"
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
            return "BStr" if isinstance(v, str) else ("double" if isinstance(v, float) else ("int" if isinstance(v, bool) else "int64_t"))
        if k == "bin":
            op, a, b = e[1], e[2], e[3]
            if op in ("==", "!=", "<", ">", "<=", ">=", "&&", "||"):
                return "int"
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
            return self.infer(a, extra)
        if k == "call":
            callee = e[1]
            name = callee[1] if callee[0] == "name" else None
            if name in self.cfg.structs:
                return "bc_" + name
            if name in BUILTIN_RET:
                return BUILTIN_RET[name]
            if name in self.funcs:
                return self.funcs[name]["ret"]
            return "int64_t"
        if k == "idx":
            return "int64_t"
        if k == "field":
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
        return "int64_t"

    # ---- program ----
    def generate(self):
        L = self.lines
        L.append(f'/* Generated by Because {VERSION} -- no VM, plain C. */')
        L.append('#include "because.h"')
        L.append("")
        for sname, fields in self.cfg.structs.items():
            L.append(f"typedef struct bc_{sname} {{")
            for fn, ft in fields:
                L.append(f"    {ft} {fn};")
            L.append(f"}} bc_{sname};")
            if fields:
                L.append("")
        for g in self.globals:
            L.append(g)
        for name, f in self.funcs.items():
            ps = ", ".join(f"{t} {n}" for n, t in f["params"]) or "void"
            L.append(f"{f['ret']} bf_{name}({ps});")
        L.append("")
        for s in self.ast:
            if s[0] == "cblock":
                self.emit(s[1])
        L.append("")
        for name, f in self.funcs.items():
            self.gen_fn(name, f)
        L.append("")
        entry = str(self.cfg.get("entry", "main"))
        alloc = {"arena": 0, "manual": 1, "libc": 2}.get(str(self.cfg.get("alloc")), 0)
        checks = 1 if self.cfg.get("check") else 0
        stack = int(self.cfg.get("stack", 1048576))
        L.append("int main(int argc, char **argv) {")
        L.append(f"    bc_init({alloc}, {checks}, (size_t){stack});")
        L.append("    bc_args_init(argc, argv);")
        if entry in self.funcs:
            f = self.funcs[entry]
            args = ", ".join(self.default_arg(t) for _, t in f["params"])
            L.append(f"    (void)bf_{entry}({args});")
        else:
            die(f"入口函数 {entry!r} 不存在（用 set entry 指定）")
        L.append("    return 0;")
        L.append("}")
        return "\n".join(L) + "\n"

    def default_arg(self, t):
        if t.startswith("bc_"):
            return "{0}"
        return {"BStr": 'bc_lit("",0)', "BReq": "(BReq){0}"}.get(t, "0")

    def gen_fn(self, name, f):
        self.env = dict(f["params"])
        self.ret = f["ret"]
        self.cur_mode = f["mode"]
        ps = ", ".join(f"{t} {n}" for n, t in f["params"]) or "void"
        self.indent = 0
        self.emit(f"{f['ret']} bf_{name}({ps}) {{")
        self.indent = 1
        self.gen_body(f["body"])
        if self.ret == "void":
            self.emit("return;")
        elif self.ret == "BRes":
            self.emit('return bc_res_text(404, bc_lit("not found", 9));')
        elif self.ret.startswith("bc_"):
            self.emit(f"return ({self.ret}){{0}};")
        else:
            self.emit("return 0;")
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
        if k in ("fn", "cblock", "type"):
            return
        if k == "seq":
            for x in s[1]:
                self.gen_stmt(x)
            return
        if k == "let":
            _, name, typ, init, line = s
            ct = self.CT.get(typ) if typ else None
            if ct is None:
                ct = self.infer(init) if init is not None else "int64_t"
            self.env[name] = ct
            if init is None:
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
                fn = {"BStr": "bc_out_s", "double": "bc_out_f", "float": "bc_out_f",
                      "int": "bc_out_b", "void*": "bc_out_ptr"}.get(t, "bc_out_i")
                self.emit(f"{fn}({self.gen_expr(a)});")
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
            self.emit(f"if ({self.gen_expr(cond)}) {{")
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
            self.emit(f"while ({self.gen_expr(cond) if cond else '1'}) {{")
            self.indent += 1
            self.gen_body(body)
            self.indent -= 1
            self.emit("}")
            return
        if k == "each":
            _, var, seq, body, line = s
            e = self.gen_expr(seq)
            if seq[0] == "range":
                self.emit(f"for (int64_t {var} = {self.gen_expr(seq[1])}; {var} < {self.gen_expr(seq[2])}; {var}++) {{")
            else:
                self.emit(f"for (int64_t bc_ix = 0; bc_ix < bc_list_len({e}); bc_ix++) {{")
                self.emit(f"int64_t {var} = bc_list_get({e}, bc_ix).i;")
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
            return f"bf_{n}" if n in self.funcs else n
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
        if k == "post":
            return f"({self.gen_expr(e[2])}{e[1]})"
        if k == "assign":
            op, l, r = e[1], self.gen_expr(e[2]), self.gen_expr(e[3])
            return f"({l} {op} {r})"
        if k == "call":
            return self.gen_call(e)
        if k == "idx":
            base, idx = self.gen_expr(e[1]), self.gen_expr(e[2])
            if self.infer(e[1]) == "BList":
                return f"bc_list_get({base}, {idx})"
            return f"(({base})[{idx}])"
        if k == "field":
            return f"({self.gen_expr(e[1])}.{e[2]})"
        if k == "list":
            items = e[1]
            vs = []
            for it in items:
                t = self.infer(it)
                macro = {"BStr": "BC_S", "double": "BC_F", "float": "BC_F",
                         "void*": "BC_P"}.get(t, "BC_I")
                vs.append(f"{macro}({self.gen_expr(it)})")
            arr = ", ".join(vs)
            return f"bc_list_make((BVal[]){{{arr}}}, {len(vs)})" if vs else "bc_list_make(NULL, 0)"
        if k == "range":
            return f"bc_range({self.gen_expr(e[1])}, {self.gen_expr(e[2])})"
        return "0"

    def meta_c(self, key):
        v = self.cfg.consts.get(key)
        if v is None:
            return "0"
        if isinstance(v, bool):
            return "1" if v else "0"
        if isinstance(v, (int, float)):
            return str(v)
        return f'bc_lit({c_str(str(v))}, {len(str(v).encode("utf-8"))})'

    def gen_bin(self, e):
        op, a, b = e[1], e[2], e[3]
        ta, tb = self.infer(a), self.infer(b)
        if op == "+" and (ta == "BStr" or tb == "BStr"):
            ca = self.gen_expr(a) if ta == "BStr" else self.to_str(a, ta)
            cb = self.gen_expr(b) if tb == "BStr" else self.to_str(b, tb)
            return f"bc_cat({ca}, {cb})"
        if op in ("==", "!=") and (ta == "BStr" or tb == "BStr"):
            r = f"bc_eq({self.gen_expr(a)}, {self.gen_expr(b)})"
            return r if op == "==" else f"(!{r})"
        if op == "**":
            return f"bc_pow((int64_t)({self.gen_expr(a)}), (int64_t)({self.gen_expr(b)}))"
        if op == "/" and self.cfg.get("check") and self.infer(a) in ("int64_t", "int"):
            return f"(bc_assert(({self.gen_expr(b)}) != 0, bc_lit(\"division by zero\", 16)), ({self.gen_expr(a)}) / ({self.gen_expr(b)}))"
        cop = {"and": "&&", "or": "||"}.get(op, op)
        return f"({self.gen_expr(a)} {cop} {self.gen_expr(b)})"

    def to_str(self, e, t):
        x = self.gen_expr(e)
        return {"double": f"bc_str_f({x})", "float": f"bc_str_f({x})",
                "int": f"bc_str_b({x})", "void*": f"bc_str_ptr({x})"}.get(t, f"bc_str_i({x})")

    def gen_call(self, e):
        callee, args = e[1], e[2]
        name = callee[1] if callee[0] == "name" else None
        A = [self.gen_expr(x) for x in args]
        T = [self.infer(x) for x in args]
        if name in BUILTIN_RET:
            return self.builtin(name, args, A, T)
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
        if n == "out":
            parts = []
            for j, x in enumerate(A):
                if j:
                    parts.append("bc_out_sep()")
                fn = {"BStr": "bc_out_s", "double": "bc_out_f", "float": "bc_out_f",
                      "int": "bc_out_b", "void*": "bc_out_ptr"}.get(T[j], "bc_out_i")
                parts.append(f"{fn}({x})")
            return "(" + ", ".join(parts + ["bc_out_nl()"]) + ")"
        if n == "len":
            return f"bc_list_len({a0})" if t0 == "BList" else f"(int64_t)({a0}).n"
        if n == "str":
            return self.to_str(args[0], t0) if t0 != "BStr" else a0
        if n == "int":
            return f"bc_parse_i({a0})" if t0 == "BStr" else f"((int64_t)({a0}))"
        if n == "float":
            return f"bc_parse_f({a0})" if t0 == "BStr" else f"((double)({a0}))"
        if n == "alloc":
            return f"bc_raw_alloc((size_t)({a0}))" if str(self.cfg.get("alloc")) != "arena" else f"bc_alloc((size_t)({a0}))"
        if n == "free":
            return f"bc_raw_free({a0})"
        if n == "read":
            return f"bc_file_read({a0})"
        if n == "write":
            return f"bc_file_write({A[0]}, {A[1]})"
        if n == "now":
            return "bc_time_ms()"
        if n == "sleep":
            return f"bc_sleep({a0})"
        if n == "serve":
            h = A[1] if len(A) > 1 else "0"
            if len(args) > 1 and args[1][0] == "name":
                h = f"(BcHandler)bf_{args[1][1]}"
            return f"bc_serve((int)({a0}), {h})"
        if n in ("req_path", "req_method", "req_body"):
            return f"bc_{n}({a0})"
        if n in ("res_text", "res_json"):
            return f"bc_{n}((int)({a0}), {A[1] if len(A) > 1 else 'bc_lit(\"\",0)'})"
        if n == "panic":
            return f"bc_panic({a0})"
        if n == "assert":
            return f"bc_assert((int)({a0}), {A[1] if len(A) > 1 else 'bc_lit(\"assert\",6)'})"
        if n == "arg":
            return f"bc_arg({a0})"
        if n == "argc":
            return "bc_argc()"
        if n == "sub":
            return f"bc_sub({A[0]}, {A[1]}, {A[2]})"
        if n == "pow":
            return f"bc_pow({A[0]}, {A[1]})"
        if n == "cat":
            return f"bc_cat({A[0]}, {A[1]})"
        if n == "push":
            v = args[1] if len(args) > 1 else ("num", "0")
            m = {"BStr": "BC_S", "double": "BC_F", "float": "BC_F",
                 "void*": "BC_P"}.get(self.infer(v), "BC_I")
            return f"bc_list_append({a0}, {m}({self.gen_expr(v)}))"
        if n in ("abs", "min", "max", "clamp", "sqrt", "rand", "seed",
                 "upper", "lower", "trim", "find", "replace", "starts",
                 "ends", "split", "join", "env", "exit"):
            return f"bc_{n}({', '.join(A)})"
        if n == "rep":
            return f"bc_repeat({A[0]}, {A[1] if len(A) > 1 else '1'})"
        return f"{n}({', '.join(A)})"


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
        toks = lex(src)
        toks, cfg = prepare(toks, overrides)
        ast = Parser(toks, cfg).parse()
        ccode = Codegen(ast, cfg).generate()
    else:
        toks, cfg = prepare(lex(open(src_path, encoding="utf-8").read()), overrides)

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
    "stack": "arena 初始容量",
    "port": "自定义编译期常量（HTTP 端口）",
    "threads": "自定义编译期常量",
    "alias": "set alias <规范词> <你的词>",
    "cache": "缓存已编译的 C 运行时目标文件，加速反复编译 on/off",
}

KEYWORDS = sorted(CANON_STRICT | {"set", "sit", "in"})
BUILTINS = sorted(BUILTIN_RET)
TYPENAMES = sorted(CTYPES)
MODES = ["easy", "core", "raw"]


def pipeline(src, filename="main.bc", overrides=None):
    """lex -> set pre-pass -> AST -> C. Raises BcError with rich diagnostics."""
    toks = lex(src)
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


def current_config(src):
    # The set pre-pass works even when the code below it is half-typed,
    # which is exactly when completion is requested.
    try:
        _, cfg = prepare(lex(src))
        return cfg
    except BcError:
        return Config()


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

    cands = []
    if on_set_line and not re.search(r"\b(set|sit)\s+\S+\s+\S", before):
        for k in sorted(SETTING_DOCS):
            cands.append({"label": k, "kind": "setting", "detail": SETTING_DOCS[k], "insert": k})
        for m_ in MODES:
            cands.append({"label": m_, "kind": "value", "detail": "mode 取值", "insert": m_})
    else:
        for k in KEYWORDS:
            cands.append({"label": k, "kind": "keyword", "detail": "关键字", "insert": k})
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
    return sorted(out, key=lambda x: (x["kind"] != "keyword", x["label"].lower()))[:40]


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
        t0 = time.perf_counter()
        try:
            exe, cfg = build(src_path, {"out": os.path.join(tmp, "main.exe")}, ccode=c)
        except BcError as e:
            ds = attach_frames(e.diagnostics, src, filename)
            return {"ok": False, "diagnostics": [d.as_dict() for d in ds],
                    "stdout": "", "stderr": "", "c": c, "mode": ""}
        try:
            p = subprocess.run([exe], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=8)
            out, err, timed_out = p.stdout, p.stderr, False
        except subprocess.TimeoutExpired as e:
            out = (e.stdout or b"").decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
            err, timed_out = "", True
        return {"ok": True, "diagnostics": [], "stdout": out, "stderr": err,
                "c": c, "mode": str(cfg.get("mode")),
                "elapsed": round((time.perf_counter() - t0) * 1000, 1),
                "timed_out": timed_out,
                "note": "程序运行超过 8 秒（例如 HTTP 服务常驻），已自动停止。" if timed_out else ""}


class EditorHandler(http.server.BaseHTTPRequestHandler):
    server_version = "Because/0.2"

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
                               "runtime": RUNTIME_DIR})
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
                                            ("mode", "opt", "alloc", "check", "syntax", "block", "types", "sep")} if cfg else {}})
        if p == "/api/run":
            return self._json(api_run(src, filename))
        if p == "/api/emit":
            c, cfg, ds = diagnose(src, filename)
            return self._json({"c": c, "diagnostics": [d.as_dict() for d in ds]})
        if p == "/api/complete":
            return self._json({"items": completions(src, int(data.get("line", 1)),
                                                    int(data.get("col", 1)))})
        return self._json({"error": "unknown api"}, 404)


def run_editor(port=7788, open_browser=True):
    """Launch the front-end editor shell and open it in the browser."""
    srv = None
    for p in range(port, port + 12):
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
                             "ui", "editor", "menu"])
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
            print(f"  {k:<10} 默认 {DEFAULTS[k]!r}")
        print("\n任意其它键都会成为编译期常量，用 @key 读取。")
        print("特殊：set alias <规范词> <你的词>  可以改关键字。")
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
            toks = lex(open(a.file, encoding="utf-8").read())
            toks, cfg = prepare(toks, overrides)
            print(Codegen(Parser(toks, cfg).parse(), cfg).generate())
            return 0
        if a.command == "check":
            toks = lex(open(a.file, encoding="utf-8").read())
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
