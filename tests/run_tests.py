#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Because test suite: compile every example, run it, check output."""
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BC = os.path.join(ROOT, "because.py")
PY = sys.executable
EX = os.path.join(ROOT, "examples")

passed, failed = 0, 0


def ok(name, detail=""):
    global passed
    passed += 1
    print(f"  PASS  {name}" + (f"  {detail}" if detail else ""))


def bad(name, detail):
    global failed
    failed += 1
    print(f"  FAIL  {name}: {detail}")


def check(name, cond, detail=""):
    ok(name, detail) if cond else bad(name, detail)


def cli(*args, cwd=None):
    return subprocess.run([PY, BC, *args], capture_output=True, text=True,
                          cwd=cwd, encoding="utf-8", errors="replace")


def build_to(src, tmp, *extra):
    out = os.path.join(tmp, os.path.splitext(os.path.basename(src))[0] + (".exe" if os.name == "nt" else ""))
    r = cli("build", src, "--set", "out=" + out, *extra)
    return r, out


def run_exe(path, timeout=60):
    r = subprocess.run([path], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    return r.stdout


# ---------------------------------------------------------------- examples
print("\n[1] 示例编译 & 运行")
EXPECT = {
    "hello": ["hello, because", "2 + 3 = 5", "big", "i = 0", "yaoyao"],
    "core_math": ["fib(28) = 317811", "elapsed(ms)"],
    "loose": ["你好, Because", "i=2", "yaoyao"],
    "raw_speed": ["199999990000000"],
    "modes": ["2", "42", "3"],
    "bench": ["fib(38) = 39088169"],
    "features": ["point 3,4", "mk(5).y = 10", "one", "many", "until 1",
                 "repeat 2", "unless works", "ABC", "ababab", "a-b-c", "10"],
    "more_syntax": ["b=10, o=15, big=1000000", "OK=200, triple=12, shout=HI!",
                    "2 + 3 = 5", "0-2-4", "caught boom", "pass works",
                    "0:a", "HI", "bcd", "a,b,c", "21", "6"],
    "because": ["pass", "pass arrow", "positive", "postfix", "chain",
                "score>=60", "manual", "not huge", "not huge either"],
    "pocoment": ["positive", "x>0"],
    "bigint": ["--- bigint ---", "1111111110111111111011111111100",
               "1606938044258990275541962092341162602522202993782792835301376",
               "0x18ee90ff6c373e0ee4e3f0ad2", "a=123456789012345678901234567890",
               "--- limits ---", "2000000"],
}
with tempfile.TemporaryDirectory(prefix="bc_test_") as tmp:
    for name, want in EXPECT.items():
        src = os.path.join(EX, name + ".bc")
        r, exe = build_to(src, tmp)
        if r.returncode != 0:
            bad(name + " 编译", r.stderr.strip()[:300])
            continue
        try:
            got = run_exe(exe)
        except Exception as e:
            bad(name + " 运行", str(e))
            continue
        miss = [w for w in want if w not in got]
        check(name, not miss, f"输出校验 {len(want)} 项" if not miss else f"缺少 {miss}，实际: {got[:200]!r}")

    # ------------------------------------------------------------ set 变体
    print("\n[2] set 写法 / 别名 / 块风格 / 常量")
    cases = {
        "set_forms": '''set("mode", "easy")
set opt: 3
set syntax = loose
sit author "tester"
set check, on
fn main() { @author -> out, "ok" -> out }
''',
        "alias_cn": '''set alias fn 函数
set alias because 假如
set alias out 打印
函数 main() {
    假如 1 is 1
        "别名生效" -> 打印
    otherwise
        "bad" -> 打印
}
''',
        "words_block": '''set mode easy
fn main() do
    each i in 0..3 do "v=" + str(i) -> out end
end
''',
        "arrow_else": '''set mode easy
fn f(x) -> x * 2
fn main() {
    f(21) -> n
    because n > 40 -> "yes" -> out
    else -> "no" -> out
}
''',
        "cstyle_each": '''set mode core
fn main() {
    let s: i64 = 0
    each (let i: i64 = 0; i < 5; i = i + 1) { s = s + i }
    str(s) -> out
}
''',
        "inline_c": '''set mode easy
set unsafe on
c { static int64_t bc_triple(int64_t x) { return x * 3; } }
fn main() { out(bc_triple(14)) }
''',
        "meta_const": '''set port 9090
set owner "abc"
fn main() { "port=" + @port -> out, @owner -> out }
''',
        "sep_semi": '''set sep semi
set mode easy
fn main() {
    let x = 1 +
            2;
    x -> out;
    because x is 3 { "semi" -> out; }
}
''',
        "match_str": '''set mode easy
fn main() {
    match "b" {
        "a" -> "A" -> out
        "b" -> "B" -> out
        _ -> "?" -> out
    }
}
''',
        "struct_fields": '''set mode core
type Vec { a: i64, b: f64 }
fn main() {
    let v: Vec = Vec(7, 2.5)
    v.a -> out
    str(v.b) -> out
}
''',
        "loop_aliases": '''set mode easy
fn main() {
    let n = 0
    until n is 2 { n += 1 }
    repeat 2 as j { "j" + str(j) -> out }
    unless n is 99 { "ok" -> out }
    n -> out
}
''',
        "literals": '''set mode easy
fn main() {
    0b1010 -> out
    0o17 -> out
    1_000_000 -> out
    'A' -> out
    "\\x42" -> out
    `raw\\n` -> out
    let n = 7
    f"n={n}" -> out
}
''',
        "expressions": '''set mode easy
fn main() {
    (1 > 0 ? "y" : "n") -> out
    (0 ?? 9) -> out
    ("bc" in "abcd") -> out
    (3 in [1, 2, 3]) -> out
    let x = 6
    x &= 3
    x |= 8
    x <<= 1
    x >>= 1
    x -> out
    "abcdef"[1:4] -> out
    "abcdef"[:2] -> out
    ("a" < "b") -> out
}
''',
        "containers": '''set mode easy
fn main() {
    let xs = [str(i) for i in 0..4 because i % 2 is 0]
    join(xs, "+") -> out
    let m = {"k": 5}
    iget(m, "k") -> out
    has(m, "k") -> out
    put(m, "k", 9).iget("k") -> out
    [1, 2, 3].len() -> out
    " Hi ".trim().lower() -> out
    let s = 0
    each q in 0..=3 { s += q }
    s -> out
}
''',
        "declarations": '''set mode easy
enum Code { OK = 200, BAD = 500 }
type Num = i64
global counter = 1
fn main() {
    Code.OK -> out
    BAD -> out
    let n: Num = 8
    n -> out
    counter += 1
    counter -> out
    because false { pass } else { "pass" -> out }
    let d = 0
    do { d += 1 } until d >= 2
    d -> out
    try { throw("oops") } catch e { f"caught:{e}" -> out }
}
''',
        "lambdas": '''set mode easy
fn main() {
    let dbl = fn(v) -> v * 2
    dbl(6) -> out
    let inc = fn(v) { v + 1 -> ret }
    inc(9) -> out
    (fn(v) -> v + 3)(4) -> out
}
''',
        "module": '''set mode easy
use "lib_helpers.bc"
fn main() {
    triple(5) -> out
    shout("go") -> out
}
''',
        "more_builtins": '''set mode easy
fn main() {
    chr(65) -> out
    ord("B") -> out
    hex(16) -> out
    bin(4) -> out
    rev("abc") -> out
    count("aaa", "a") -> out
    lpad("1", 3, "0") -> out
    rpad("1", 3, "0") -> out
    fmt("{}-{}", 1, 2) -> out
    sum(range(1, 4)) -> out
    join(sort(["c", "a", "b"]), "") -> out
    first([9, 8]) -> out
    last([9, 8]) -> out
    at(["p", "q"], 1) -> out
    join(keys({"a": 1, "b": 2}), ",") -> out
}
''',
        "new_builtins": '''set mode easy
fn main() {
    upper("xy") -> out
    lower("XY") -> out
    trim("  q  ") -> out
    rep("z", 2) -> out
    replace("a.a", ".", "/") -> out
    find("abc", "c") -> out
    starts("abc", "ab") -> out
    ends("abc", "bc") -> out
    let xs = split("1:2:3", ":")
    join(xs, "+") -> out
    len(push(xs, "4")) -> out
    abs(-3) -> out
    min(4, 9) -> out
    max(4, 9) -> out
    clamp(50, 0, 10) -> out
    sqrt(16.0) -> out
    seed(1)
    rand() > 0 -> out
}
''',
        "bigint_auto": '''set mode easy
fn main() {
    123456789012345678901234567890 -> out
    (2 ** 100) -> out
    (9999999999 * 9999999999) -> out
    fmt("b={}", big("42") + 8) -> out
    (123456789012345678901234567890 > 1) -> out
    str(123456789012345678901234567890) + "!" -> out
}
''',
        "bigint_on": '''set bigint on
set maxstr 99999999
fn main() {
    let x = 1
    each i in 0..80 { x = x * 2 }
    x -> out
    (x > 1000000000000000000000) -> out
    len(rep("z", 1500000)) -> out
}
''',
        "bigint_limits": '''set maxstr 5000000
set maxlist 5000000
set maxhttp 50000000
set maxtry 2048
set imports 128
set stmts 5000000
set timeout 600
set complete 300
set maxpath 1000000
set maxarena 999999999999
fn main() {
    len(rep("q", 1500000)) -> out
    len(range(0, 1500000)) -> out
    "ok" -> out
}
''',
        "bigint_off": '''set bigint off
fn main() {
    "bigint-off" -> out
    123456789012345678901234567890 -> out
}
''',
    }
    EXPECT2 = {
        "set_forms": ["tester", "ok"],
        "alias_cn": ["别名生效"],
        "words_block": ["v=0", "v=2"],
        "arrow_else": ["yes"],
        "cstyle_each": ["10"],
        "inline_c": ["42"],
        "meta_const": ["port=9090", "abc"],
        "sep_semi": ["3", "semi"],
        "match_str": ["B"],
        "struct_fields": ["7", "2.5"],
        "loop_aliases": ["j0", "j1", "ok", "2"],
        "new_builtins": ["XY", "xy", "q", "zz", "a/a", "2", "true", "1+2+3",
                         "4", "3", "4", "9", "10", "4"],
        "literals": ["10", "15", "1000000", "65", "B", "raw\\n", "n=7"],
        "expressions": ["y", "9", "true", "10", "bcd", "ab"],
        "containers": ["0+2", "5", "9", "3", "hi", "6"],
        "declarations": ["200", "500", "8", "2", "pass", "caught:oops"],
        "lambdas": ["12", "10", "7"],
        "module": ["15", "GO!"],
        "more_builtins": ["A", "66", "0x10", "0b100", "cba", "3", "001",
                          "100", "1-2", "6", "abc", "9", "8", "q", "a,b"],
        "bigint_auto": ["123456789012345678901234567890",
                        "1267650600228229401496703205376", "99999999980000000001",
                        "b=50", "true", "123456789012345678901234567890!"],
        "bigint_on": ["1208925819614629174706176", "true", "1500000"],
        "bigint_limits": ["1500000", "1500000", "ok"],
        "bigint_off": ["bigint-off", "123456789012345678901234567890"],
    }
    for name, code in cases.items():
        src = os.path.join(tmp, name + ".bc")
        open(src, "w", encoding="utf-8").write(code)
        r, exe = build_to(src, tmp)
        if r.returncode != 0:
            bad(name, r.stderr.strip()[:300])
            continue
        got = run_exe(exe)
        miss = [w for w in EXPECT2[name] if w not in got]
        check(name, not miss, "" if not miss else f"缺少 {miss}，实际 {got[:200]!r}")

    # ------------------------------------------------------------ CLI / emit
    print("\n[3] CLI / 配置覆盖 / 诊断")
    r = cli("emit", os.path.join(EX, "hello.bc"))
    check("emit 生成 C", r.returncode == 0 and "#include \"because.h\"" in r.stdout and "int main(" in r.stdout)
    r = cli("check", os.path.join(EX, "core_math.bc"))
    check("check 报告配置", r.returncode == 0 and "mode     = core" in r.stdout)
    r = cli("build", os.path.join(EX, "hello.bc"), "--set", "opt=0",
            "--set", "out=" + os.path.join(tmp, "optzero.exe"), "-v")
    check("--set 覆盖 opt", r.returncode == 0 and "-O0" in r.stdout)
    src = os.path.join(tmp, "targetc.bc")
    open(src, "w", encoding="utf-8").write("set target c\nfn main() { 1 -> out }\n")
    r = cli("build", src)
    check("target c 只出 C", r.returncode == 0 and os.path.exists(os.path.join(tmp, "targetc.c")))
    src = os.path.join(tmp, "badmode.bc")
    open(src, "w", encoding="utf-8").write("set mode nonsense\nfn main() {}\n")
    r = cli("check", src)
    check("非法 mode 报错", r.returncode != 0 and "mode 只能是" in r.stderr)
    src = os.path.join(tmp, "nouns.bc")
    open(src, "w", encoding="utf-8").write("set mode easy\nc { int x; }\nfn main() {}\n")
    r = cli("check", src)
    check("unsafe 保护", r.returncode != 0 and "unsafe" in r.stderr)
    r = cli("settings")
    check("settings 列表", r.returncode == 0 and "set alias" in r.stdout and "cache" in r.stdout)
    src = os.path.join(tmp, "nocache.bc")
    open(src, "w", encoding="utf-8").write("set cache off\nfn main() { 1 -> out }\n")
    r, exe = build_to(src, tmp)
    check("cache off 回退源码编译", r.returncode == 0 and run_exe(exe).strip() == "1")

    # ------------------------------------------------------------ HTTP
    print("\n[4] HTTP 后端（easy_http）")
    r, exe = build_to(os.path.join(EX, "easy_http.bc"), tmp)
    if r.returncode != 0:
        bad("http 编译", r.stderr.strip()[:300])
    else:
        srv = subprocess.Popen([exe], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            ready = False
            for _ in range(40):
                try:
                    with socket.create_connection(("127.0.0.1", 8080), 0.2):
                        ready = True
                        break
                except OSError:
                    time.sleep(0.1)
            if not ready:
                bad("http 启动", "端口 8080 未就绪")
            else:
                with urllib.request.urlopen("http://127.0.0.1:8080/", timeout=5) as f:
                    body = f.read().decode()
                    ctype = f.headers.get("Content-Type", "")
                check("http / 返回 JSON", '"ok":true' in body and "application/json" in ctype)
                try:
                    urllib.request.urlopen("http://127.0.0.1:8080/nope", timeout=5)
                except urllib.error.HTTPError as e:
                    check("http 404", e.code == 404 and "not found: /nope" in e.read().decode())
        finally:
            srv.terminate()
            try:
                srv.wait(timeout=5)
            except Exception:
                srv.kill()

# ---------------------------------------------------------------- benchmark
print("\n[5] 性能参考（fib(38)，原生机器码）")
try:
    with tempfile.TemporaryDirectory(prefix="bc_bench_") as tmp:
        r, exe = build_to(os.path.join(EX, "bench.bc"), tmp)
        if r.returncode == 0:
            t0 = time.perf_counter()
            out = run_exe(exe)
            dt = time.perf_counter() - t0
            print(f"  Because (native, -O3): {dt*1000:.1f} ms   ->  {out.strip().splitlines()[0]}")
except Exception as e:
    print("  bench skipped:", e)

print(f"\n结果: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
