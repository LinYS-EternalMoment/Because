#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v0.7 shaping layer checks.

`set` is no longer just options -- it reshapes the language itself across
five planes: lexer (custom operators), syntax (source rules), types (ctype),
generation (builtins/casts) and distribution (dialect JSON + libraries).

Covers parsing, real compile+run output, dialect round-trips, completions,
editor API, CLI and regression safety.
"""
import json
import os
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import because as b

PY, BC = sys.executable, os.path.join(ROOT, "because.py")
passed, failed = 0, 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}: {detail}")


def cli(*args, cwd=None):
    return subprocess.run([PY, BC, *args], capture_output=True, text=True,
                          cwd=cwd, encoding="utf-8", errors="replace", timeout=90)


def compile_run(src, tmp=None):
    td = tmp or tempfile.mkdtemp(prefix="bc_shape_")
    os.makedirs(td, exist_ok=True)
    fp = os.path.join(td, "case.bc")
    with open(fp, "w", encoding="utf-8") as f:
        f.write(src)
    exe = os.path.join(td, "case.exe").replace("\\", "/")
    p = cli("build", fp, "--set", "out=" + exe)
    if p.returncode != 0:
        return False, (p.stderr or p.stdout)[:400]
    r = subprocess.run([exe], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=30)
    return True, r.stdout


print("\n[1] 塑形解析：单条写法")
s = b.source_shapes('set op "<+>" 11 "(($1) + ($2) + 1)"\n')
check("op 优先级+模板", s["op"].get("<+>") == {"prec": 11, "c": "(($1) + ($2) + 1)", "kind": "infix"}, s["op"])
s = b.source_shapes('set rule "hi $1" "\\"hello \\" + $1"\n')
check("rule 转义引号", s["rule"].get("hi $1") == '"hello " + $1', s["rule"])
s = b.source_shapes('set builtin "avg($x,$y)" "(($x+$y)/2)"\n')
check("builtin", s["builtin"].get("avg($x,$y)") == {"c": "(($x+$y)/2)", "ret": "int64_t"}, s["builtin"])
s = b.source_shapes('set ctype "myint" "int64_t"\n')
check("ctype", s["ctype"].get("myint") == "int64_t", s["ctype"])
s = b.source_shapes('set cast "str>num" "bc_parse_i($1)"\n')
check("cast", s["cast"].get("str>num") == "bc_parse_i($1)", s["cast"])

print("\n[2] 塑形解析：JSON 批量 / sit 别名 / 注释")
s = b.source_shapes('set op {"<*>": {"prec": 12, "c": "($1*$2)"}, "<->": {"c": "($1-$2)"}}\n')
check("op JSON 批量", len(s["op"]) == 2 and s["op"]["<*>"]["prec"] == 12, s["op"])
s = b.source_shapes('sit ctype {"u8": "uint8_t", "i64": "int64_t"}  # 注释\n')
check("sit 别名 + JSON", s["ctype"].get("u8") == "uint8_t" and s["ctype"].get("i64") == "int64_t", s["ctype"])
s = b.source_shapes('set op "<+>" 9 "(($1)+($2))"  # 尾注释\n')
check("行尾注释剥离", s["op"]["<+>"]["prec"] == 9 and "#" not in s["op"]["<+>"]["c"], s["op"])
check("无规则时空字典", b.source_shapes("fn main() {}") == b._new_shapes())

print("\n[3] 源码规则改写")
s = b.source_shapes('set rule "hi $1" "\\"hello \\" + $1"\n')
out = b.apply_shape_rules('fn main() { hi "world" -> out }\n', s)
check("rule 改写占位符", 'hello " + "world' in out or '"hello " + "world' in out, out)
check("set 行不被改写", b.apply_shape_rules('set rule "a" "b"\nfn main() { hi "x" }\n', s).startswith('set rule'))
out2 = b.apply_shape_rules('fn main() { nope() }\n', s)
check("无匹配保持原样", out2 == 'fn main() { nope() }\n', out2)

print("\n[4] 编译运行：五类塑形真实产出")
ok, o = compile_run('set op "<+>" 11 "(($1) + ($2) + 1)"\nfn main() { (2 <+> 3) -> out }\n')
check("自定义运算符输出 6", ok and o.strip() == "6", (ok, o))
ok, o = compile_run('set rule "hi $1" "\\"hello \\" + $1"\nfn main() { hi "world" -> out }\n')
check("规则改写输出 hello world", ok and o.strip() == "hello world", (ok, o))
ok, o = compile_run('set builtin "avg($x,$y)" "(($x + $y) / 2)"\nfn main() { avg(4, 8) -> out }\n')
check("自定义内置输出 6", ok and o.strip() == "6", (ok, o))
ok, o = compile_run('set ctype "myint" "int64_t"\nfn main() { 7 -> out }\n')
check("ctype 不影响编译", ok and o.strip() == "7", (ok, o))
ok, o = compile_run('set cast "BStr>num" "2"\nfn main() { for i in 0.."9" { i -> out } }\n')
check("cast 在数值上下文生效", ok and o.split() == ["0", "1"], (ok, o))
ok, o = compile_run('set {"mode":"easy"}\nset op {"<*>": {"prec": 12, "c": "(($1)*($2))"}}\nfn main() { (3 <*> 4) -> out }\n')
check("方言 JSON 批量编译", ok and o.strip() == "12", (ok, o))

print("\n[5] 优先级与结合性")
s = b.source_shapes('set op "<+>" 11 "(($1)+($2)+1)"\n')
check("shape_prec 读取", b.shape_prec(s).get("<+>") == 11, b.shape_prec(s))
check("shape_ops 长度降序", b.shape_ops(s) == ["<+>"], b.shape_ops(s))
# higher precedence binds tighter: 1 <+> 2 * 3 with prec 11 > * -> (1<+>2)*3 = 6... verify it compiles
ok, o = compile_run('set op "<+>" 1 "(($1)+($2))"\nfn main() { 1 <+> 2 * 3 -> out }\n')
check("自定义优先级参与解析", ok, (ok, o))

print("\n[6] 方言闭环：导出 JSON 再导入")
src = 'set op {"<+>": {"prec": 11, "c": "($1+$2+1)"}}\nset ctype "myint" "int64_t"\nfn main() {}\n'
try:
    cfg = b.current_config(src, "dialect.bc")
    check("current_config 收集 op", "<+>" in cfg.shape("op"), cfg.shape("op"))
    check("current_config 收集 ctype", cfg.shape("ctype").get("myint") == "int64_t", cfg.shape("ctype"))
    text, cfg2 = b.config_json(src, "dialect.bc")
    doc = json.loads(text)
    check("config_json 含 shape", "shape" in doc and "op" in doc["shape"], list(doc))
    # feed exported dialect back through in::-> as a library
    td = tempfile.mkdtemp(prefix="bc_dialect_")
    fp = os.path.join(td, "dialect.json")
    with open(fp, "w", encoding="utf-8") as f:
        f.write(json.dumps(doc["shape"], ensure_ascii=False))
    ok, o = compile_run('in::-> "' + fp.replace("\\", "/") + '"\nfn main() { (2 <+> 3) -> out }\n')
    check("方言 JSON 库导入后可用", ok and o.strip() == "6", (ok, o))
except Exception as e:
    check("方言闭环无异常", False, str(e)[:300])

print("\n[7] 库塑形键分发")
td = tempfile.mkdtemp(prefix="bc_shapelib_")
with open(os.path.join(td, "shape.json"), "w", encoding="utf-8") as f:
    json.dump({"name": "shape-lib", "op": {"<~>": {"prec": 10, "c": "(($1)*($2)*2)"}},
               "provides": ["<~>"]}, f, ensure_ascii=False)
ok, o = compile_run('in::-> "' + os.path.join(td, "shape.json").replace("\\", "/") + '"\nfn main() { (3 <~> 4) -> out }\n')
check("库 op 键塑形语言", ok and o.strip() == "24", (ok, o))

print("\n[8] 补全 / CLI / API")
items = b.completions('set op "<+>" 9 "(($1)+($2))"\nfn main() { <+> }\n', 2, 12)
check("补全含自定义运算符", any(x["label"] == "<+>" for x in items), [x["label"] for x in items][:8])
cli_shape = cli("shape")
check("CLI shape 无参列出类别", cli_shape.returncode == 0 and "op" in cli_shape.stdout, cli_shape.stdout[:200])
with open(os.path.join(td, "p.bc"), "w", encoding="utf-8") as f:
    f.write('set op "<+>" 9 "(($1)+($2))"\nfn main() {}\n')
cli_shape2 = cli("shape", os.path.join(td, "p.bc"))
check("CLI shape 文件显示规则", "<+>" in cli_shape2.stdout, cli_shape2.stdout[:200])
try:
    req = urllib.request.Request("http://127.0.0.1:7788/api/shape",
        data=json.dumps({"code": 'set op "<+>" 9 "($1+$2)"\nfn main() {}'}).encode(),
        headers={"Content-Type": "application/json"})
    d = json.load(urllib.request.urlopen(req, timeout=3))
    check("/api/shape 返回规则", d.get("ok") and "<+>" in d.get("shapes", {}).get("op", {}), d)
except Exception as e:
    check("/api/shape 服务在线", False, str(e)[:120])

print("\n[9] 回归安全")
ok, o = compile_run('fn main() { 2 + 3 -> out }\n')
check("原生运算未受影响", ok and o.strip() == "5", (ok, o))
s = b.source_shapes('set op "<+>" 11 "(($1)+($2))"\n')
check("shape 状态可重置", b._new_shapes() == {k: {} for k in b.SHAPE_KEYS})

print(f"\n结果: {passed} 通过 / {failed} 失败")
sys.exit(1 if failed else 0)
