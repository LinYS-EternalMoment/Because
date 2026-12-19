#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v0.6 JSON libraries / `in::->` / set-as-JSON checks.

Covers local, official and network (local HTTP mock) libraries, dependency
recursion, macros, config round-trips, diagnostics and editor API endpoints.
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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
    own = tmp is None
    td = tmp or tempfile.TemporaryDirectory(prefix="bc_lib_").name
    os.makedirs(td, exist_ok=True)
    fp = os.path.join(td, "case.bc")
    with open(fp, "w", encoding="utf-8") as f:
        f.write(src)
    exe = os.path.join(td, "case.exe").replace("\\", "/")
    p = cli("build", fp, "--set", "out=" + exe)
    if p.returncode != 0:
        return False, p.stderr
    r = subprocess.run([exe], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=30)
    return True, r.stdout


print("\n[1] in::-> 语法与来源解析")
check("前缀主写法", b._match_in_lib('in::-> "std/math"') == ("std/math", False, ""))
check("后缀写法", b._match_in_lib('in "std/math"::->') == ("std/math", False, ""))
check("只导入 set", b._match_in_lib('in::-> set "preset.json"') == ("preset.json", True, ""))
check("as 命名空间", b._match_in_lib('in::-> "std/math" as m') == ("std/math", False, "m"))
check("单引号 / 注释", b._match_in_lib("in::-> 'std/math'  # hi") == ("std/math", False, ""))
check("无引号名字", b._match_in_lib("in::-> std/math") == ("std/math", False, ""))
check("普通行不误判", b._match_in_lib('let x = "in::->"') is None)
check("官方库解析", b.resolve_lib("std/math", ROOT)[1] == "official")
check("official: 前缀", b.resolve_lib("official:std/http", ROOT)[1] == "official")
check("网络 URL", b.resolve_lib("https://host/x.json", ROOT)[1] == "network")
check("github: 简写", "raw.githubusercontent.com" in (b._github_url("github:u/r/lib.json") or ""))
check("github: 带 ref", "/dev/" in (b._github_url("github:u/r/lib.json@dev") or ""))
check("官方库索引", len(b.official_libs()) >= 9)

print("\n[2] 官方库：编译并运行")
ok, out = compile_run('''set mode easy
in::-> "std/math"
fn main() {
    sq(7) -> out
    cube(3) -> out
    gcd(48, 18) -> out
    fact(10) -> out
    sum_to(100) -> out
    isprime(97) -> out
    double(21) -> out
}
''')
check("std/math 编译", ok, out[:300])
check("std/math 输出", out.split() == ["49", "27", "6", "3628800", "5050", "1", "42"], repr(out))

ok, out = compile_run('''set mode easy
in::-> "std/base"
in::-> "std/strings"
in::-> "std/http"
fn main() {
    inc(9) -> out
    even(8) -> out
    greet("because") -> out
    banner("lib") -> out
    shout("hi") -> out
    @HTTP_OK -> out
}
''')
check("base/strings/http 编译", ok, out[:300])
check("base/strings/http 输出", out.splitlines() == ["10", "true", "hello, because", "=== lib ===", "HI!", "200"], repr(out))

ok, out = compile_run('''set mode easy
in::-> "std/collections"
fn main() {
    let xs = [3, 5, 8]
    last(xs) -> out
    first(xs) -> out
    has(5, xs) -> out
}
''')
check("collections 宏编译", ok, out[:300])
check("collections 宏输出", out.split() == ["8", "3", "true"], repr(out))

ok, out = compile_run('''set mode easy
in::-> "std/zh"
函数 main() {
    变量 x = 6
    如果 x > 3 { "中文别名可用" -> 输出 }
}
''')
check("std/zh 中文别名编译", ok, out[:300])
check("std/zh 输出", "中文别名可用" in out, repr(out))

ok, out = compile_run('''in::-> "presets/fast"
fn main() { @opt -> out
    @check -> out }
''')
check("纯 set 预设可导入", ok, out[:200])
check("预设生效", out.split()[:2] == ["3", "false"], repr(out))

print("\n[3] 本地库、deps、宏、行号")
with tempfile.TemporaryDirectory(prefix="bc_libs_") as td:
    def put(name, doc):
        p = os.path.join(td, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(json.dumps(doc, ensure_ascii=False))
        return p
    put("dep.json", {"name": "dep", "code": ["fn dep_fn() -> \"from dep\""],
                     "const": {"DEP_TAG": 77}, "provides": ["dep_fn"]})
    put("mine.json", {"name": "mine", "version": "2.1", "deps": ["dep.json"],
                      "set": {"libpath": td, "local_key": "ok"},
                      "alias": {"show": "out"}, "const": {"MINE": 5},
                      "macro": {"quad($x)": "($x * $x * $x * $x)"},
                      "provides": ["mine_fn", "quad($x)"],
                      "code": ["fn mine_fn() -> \"from mine\""]})
    src = f'''set mode easy
set libpath "{td.replace(chr(92), "/")}"
in::-> "mine.json"
fn main() {{
    mine_fn() -> out
    dep_fn() -> out
    quad(3) -> out
    @MINE -> show
    @DEP_TAG -> out
    @local_key -> out
}}
'''
    ok, out = compile_run(src, td)
    check("本地库 + deps 编译", ok, out[:300])
    check("本地库 + deps 输出",
          out.splitlines() == ["from mine", "from dep", "81", "5", "77", "ok"], repr(out))

    # a plain settings object IS a library
    put("settings.json", {"opt": 1, "author": "yaoyao", "custom": 42})
    ok, out = compile_run('set libpath "' + td.replace(chr(92), "/") + '"\nin::-> "settings.json"\n'
                          'fn main() { @author -> out\n @custom -> out }\n', td)
    check("纯 set JSON 也是库", ok and "yaoyao" in out and "42" in out, out[:200])
    c, cfg, ds = b.diagnose(src)
    check("库进入 Config.libs", cfg and [x["name"] for x in cfg.libs][:2] == ["mine", "dep"], cfg.libs if cfg else "")
    check("provides 进入补全源", cfg and "mine_fn" in cfg.provides, getattr(cfg, "provides", []))
    check("macro 进入 Config", cfg and "quad($x)" in cfg.macros, list(getattr(cfg, "macros", {})))

    # line numbers of user code must not move
    bad_src = 'set mode easy\nin::-> "mine.json"\nfn main() {\n  nope( -> out\n}\n'
    _, _, ds2 = b.diagnose(bad_src, os.path.join(td, "main.bc"))
    check("导入不改变诊断行号", ds2 and ds2[0].line == 4, [d.line for d in ds2])
    check("诊断 frame 指向原行", ds2 and "nope(" in ds2[0].frame, ds2[0].frame if ds2 else "")

print("\n[4] set 的新写法与 JSON 互操作")
check("set {json} 批量", (lambda cfg: cfg and cfg.get("mode") == "core" and cfg.get("opt") == 2)
      (b.current_config('set {"mode": "core", "opt": 2}\nfn main() {}\n')))
check("set alias {json}", (lambda cfg: cfg and cfg.aliases.get("函数") == "fn")
      (b.current_config('set alias {"函数": "fn"}\nfn main() {}\n')))
check("set const {json}", (lambda cfg: cfg and cfg.consts.get("K") == 9)
      (b.current_config('set const {"K": 9}\nfn main() {}\n')))
check("set define", (lambda cfg: cfg and cfg.consts.get("D") == 12)
      (b.current_config('set define D 12\nfn main() {}\n')))
check("set macro {json}", (lambda cfg: cfg and "tri($x)" in cfg.macros)
      (b.current_config('set macro {"tri($x)": "($x * 3)"}\nfn main() {}\n')))
check("source_macros 扫描", "f($x)" in b.source_macros('set macro "f($x)" "(x)"\n'))
check("宏展开保持一行", b.expand_macros("tri(4) -> out\n", {"tri($x)": "($x * 3)"}) == "(4 * 3) -> out\n")
text, cfg = b.config_json('set mode core\nset {"opt": 1, "mine": "v"}\nfn main() {}\n')
doc = json.loads(text)
check("config 导出是合法 JSON", isinstance(doc, dict) and doc["mode"] == "core")
check("config 含批量 set 值", doc.get("mine") == "v" and doc.get("opt") == 1)
with tempfile.TemporaryDirectory(prefix="bc_cfg_") as td:
    fp = os.path.join(td, "exported.json")
    with open(fp, "w", encoding="utf-8") as f:
        f.write(text)
    ok, out = compile_run(f'in::-> set "{fp.replace(chr(92), "/")}"\n'
                          'fn main() { @mine -> out\n @opt -> out }\n', td)
    check("导出的 set JSON 可被 in::-> 导入", ok and "v" in out and "1" in out, out[:200])
p = cli("config", ".cache/libtest.bc", "-o", os.path.join(ROOT, ".cache", "cli_export.json"), cwd=ROOT)
check("CLI config 导出", p.returncode == 0 and os.path.isfile(os.path.join(ROOT, ".cache", "cli_export.json")))
check("CLI libs 列表", cli("libs", cwd=ROOT).stdout.count("std/") >= 5)
check("CLI lib 查看", "std/math" in cli("lib", "std/math", cwd=ROOT).stdout)

print("\n[5] 错误诊断")
_, _, ds = b.diagnose('in::-> "nope/not-here"\nfn main() {}\n')
check("找不到库有诊断", bool(ds) and ds[0].code == "BC501", [d.code for d in ds])
check("找不到库有 hint", bool(ds) and "because libs" in ds[0].hint, ds[0].hint if ds else "")
_, _, ds = b.diagnose('set libnet off\nin::-> "https://example.com/x.json"\nfn main() {}\n')
check("禁用网络库有诊断", bool(ds) and ds[0].code == "BC504", [d.code for d in ds])
with tempfile.TemporaryDirectory(prefix="bc_bad_") as td:
    fp = os.path.join(td, "broken.json")
    with open(fp, "w", encoding="utf-8") as f:
        f.write("{not json")
    _, _, ds = b.diagnose('in::-> "' + fp.replace(chr(92), "/") + '"\nfn main() {}\n')
    check("非法 JSON 有诊断", bool(ds) and ds[0].code == "BC503", [d.code for d in ds])

print("\n[6] 网络第三方库（本地 HTTP 模拟）")
SERVDIR = tempfile.mkdtemp(prefix="bc_remote_")
def rput(name, doc, raw=None):
    with open(os.path.join(SERVDIR, name), "w", encoding="utf-8") as f:
        f.write(raw if raw is not None else json.dumps(doc, ensure_ascii=False))
rput("remote.json", {"name": "remote", "version": "3.0", "description": "third-party",
                     "const": {"REMOTE_TAG": "online"}, "provides": ["remote_fn"],
                     "code": ["fn remote_fn() -> \"from network\""]})
rput("child.json", {"name": "child", "code": ["fn child_fn() -> \"child\""]})
rput("parent.json", {"name": "parent", "deps": ["child.json"],
                     "code": ["fn parent_fn() -> \"parent\""]})
rput("broken.json", {}, raw="{oops")
rput("huge.json", {}, raw="x" * 30000)

class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_GET(self):
        fp = os.path.join(SERVDIR, self.path.lstrip("/").split("?")[0])
        if not os.path.isfile(fp):
            self.send_response(404); self.end_headers(); return
        data = open(fp, "rb").read()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers(); self.wfile.write(data)

srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{port}"

ok, out = compile_run(f'''set mode easy
in::-> "{BASE}/remote.json"
fn main() {{ remote_fn() -> out
  @REMOTE_TAG -> out }}
''')
check("网络库下载并编译", ok, out[:300])
check("网络库输出", "from network" in out and "online" in out, repr(out))
c, cfg, ds = b.diagnose(f'in::-> "{BASE}/remote.json"\nfn main() {{}}\n')
check("网络库标记为 network", cfg and cfg.libs[0]["kind"] == "network", cfg.libs if cfg else "")
ok, out = compile_run(f'''set mode easy
in::-> "{BASE}/parent.json"
fn main() {{ parent_fn() -> out
  child_fn() -> out }}
''')
check("网络库 deps 可用", ok and "parent" in out and "child" in out, out[:200])
_, _, ds = b.diagnose(f'set libnet off\nin::-> "{BASE}/remote.json"\nfn main() {{}}\n')
check("libnet off 拒绝网络库", bool(ds) and ds[0].code == "BC504", [d.code for d in ds])
_, _, ds = b.diagnose(f'set libmax 100\nin::-> "{BASE}/remote.json"\nfn main() {{}}\n')
check("libmax 限制体积", bool(ds) and "libmax" in ds[0].message, [d.message for d in ds])
_, _, ds = b.diagnose(f'in::-> "{BASE}/broken.json"\nfn main() {{}}\n')
check("远端非法 JSON 有诊断", bool(ds) and ds[0].code == "BC503", [d.code for d in ds])
_, _, ds = b.diagnose(f'set libtimeout 1\nin::-> "{BASE}/missing.json"\nfn main() {{}}\n')
check("404 有结构化诊断", bool(ds) and ds[0].code == "BC502", [d.code for d in ds])
cache_dir = os.path.join(b.cache_dir(), "libs")
import hashlib
cache_fp = os.path.join(cache_dir, hashlib.sha256(f"{BASE}/remote.json".encode()).hexdigest()[:24] + ".json")
check("网络库写入缓存", os.path.isfile(cache_fp), cache_fp)
srv.shutdown(); srv.server_close()
ok, out = compile_run(f'''set mode easy
in::-> "{BASE}/remote.json"
fn main() {{ remote_fn() -> out }}
''')
check("服务停止后命中缓存", ok and "from network" in out, out[:200])

print("\n[7] 补全与编辑器 API")
libs = b.library_candidates('in::-> "std/ma', 1)
check("补全官方库名", any(x["label"] == "std/math" for x in libs), [x["label"] for x in libs][:4])
check("补全插入带引号", libs and libs[0]["insert"].startswith('"'), libs[0]["insert"] if libs else "")
check("补全含网络模板", any(x["label"] == "https://…" for x in b.library_candidates('in::-> "', 1)))
check("设置键含 libnet", "libnet" in b.SETTING_DOCS and "libmax" in b.SETTING_DOCS)
items = b.completions('in::-> "std/math"\nfn main() { s }\n', 2, 15)
check("补全含库提供名", any(x["label"] == "sq" or x["label"] == "sum_to" for x in items),
      [x["label"] for x in items][:8])

def post(ep, obj):
    req = urllib.request.Request("http://127.0.0.1:7788" + ep,
                                 data=json.dumps(obj).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=30))
def get(ep):
    return json.load(urllib.request.urlopen("http://127.0.0.1:7788" + ep, timeout=10))

try:
    ping = get("/api/ping")
    check("服务在线", str(ping.get("version", "")).startswith("0."), ping)
    check("/api/libs", len(get("/api/libs")["libraries"]) >= 9)
    check("/api/lib", get("/api/lib?name=std/math")["library"]["name"] == "std/math")
    check("/api/meta 含库名", "std/math" in get("/api/meta")["libs"])
    conf = post("/api/config", {"code": 'in::-> "std/math"\nfn main() {}\n'})
    check("/api/config 返回 JSON", json.loads(conf["json"])["bigint"] == "auto")
    check("/api/config 含库", conf["libs"][0]["name"] == "std/math")
    run = post("/api/run", {"code": 'in::-> "std/math"\nfn main() { sq(9) -> out }\n'})
    check("/api/run 库代码", run["ok"] and "81" in run["stdout"], run.get("stdout", "")[:120])
    comp = post("/api/complete", {"code": 'in::-> "std/', "line": 1, "col": 13})
    check("/api/complete 库候选", any(i["kind"] == "library" for i in comp["items"]),
          [i["label"] for i in comp["items"]][:4])
except Exception as e:
    check("API 全套", False, f"需要 because.exe ui 服务在 7788: {e}")

print(f"\n==== check_libs: {passed} passed, {failed} failed ====")
sys.exit(1 if failed else 0)
