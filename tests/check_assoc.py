#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v0.5 causal syntax + `set pocoment` association checks."""
import json
import os
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import because as b

passed, failed = 0, 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}: {detail}")


print("\n[1] pocoment 模式与行号保持")
check("set pocoment 无值 = on", b.pocoment_mode("set pocoment\n") == "on")
check("set pocoment auto", b.pocoment_mode("set pocoment auto\n") == "auto")
check("set pocoment off", b.pocoment_mode("set pocoment off\n") == "off")
check("默认 off", b.pocoment_mode("fn main() {}\n") == "off")
check("sit 同义", b.pocoment_mode("sit pocoment on\n") == "on")
check("中文取值 简写模式", b.pocoment_mode("set pocoment 简写模式\n") == "on")
check("short 同义", b.pocoment_mode("set pocoment short\n") == "on")
check("注释不影响", b.pocoment_mode("set pocoment on  # 简写\n") == "on")
src = "set pocoment\nfn main() {\n  let x = 2\n  bec.*\n}\n"
out = b.causal_preprocess(src)
check("行数不变", len(out.splitlines()) == len(src.splitlines()), repr(out))
check("注释保留", "# keep" in b.causal_preprocess("set pocoment\n# keep\nfn main() {}\n"))
check("字符串不误伤", '"because so .*"' in b.causal_preprocess('fn main() { "because so .*" -> out }\n'))

print("\n[2] 因果语法家族")
cases = [
    ("because x so 1 -> out", "because x -> 1 -> out"),
    ("since x therefore 1 -> out", "since x -> 1 -> out"),
    ("because x hence 1 -> out", "because x -> 1 -> out"),
    ("1 -> out because x", "because x -> 1 -> out"),
    ("so 1 -> out", "because 1 -> 1 -> out"),
    ("why", "reason() -> out"),
    ("why x > 3", '"because x > 3" -> out'),
    ("so = 3", "so = 3"),
]
for given, want in cases:
    got = b.causal_preprocess("fn main() {\n  " + given + "\n}\n").splitlines()[1].strip()
    check("改写 " + given, got == want, f"want={want!r} got={got!r}")
check("因果链承接原因", "because x > 3 -> \"y\" -> out" in b.causal_preprocess(
    "fn main() {\n  because x > 3 -> 1 -> out\n  so \"y\" -> out\n}\n"))
check("理由注解保留", ':: "why"' in b.causal_preprocess(
    'fn main() {\n  because x :: "why" -> 1 -> out\n}\n'))
c, cfg, ds = b.diagnose("set mode easy\nfn main() {\n  because 1 :: \"r\" -> 1 -> out\n  why\n}\n")
check("理由注解编译通过", not ds, [d.message for d in ds])
check("生成 C 写入理由", "bc_set_reason" in c)
check("生成 C 读取理由", "bc_reason()" in c)
check("同义词进别名表", b.ALIAS_TABLE.get("since") == "because" and b.ALIAS_TABLE.get("coz") == "because")
comp = "fn main() {\n  let xs = [str(i) for i in 0..6 because i % 2 is 0]\n  join(xs, \"-\") -> out\n}\n"
check("推导式 because 过滤不误伤", b.causal_preprocess(comp) == comp, repr(b.causal_preprocess(comp)))
check("推导式仍可编译", not b.diagnose(comp)[2], [d.message for d in b.diagnose(comp)[2]])

print("\n[3] 标志性语句与 .* 自动关联")
ctx = {"reason": "x > 0", "result": '"ok" -> out', "value": '"ok"', "last": '"ok" -> out'}
check("前缀 bec", b.assoc_expand("bec", ctx).startswith("because x > 0"))
check("前缀 th", b._resolve_marker("th") == "therefore")
check("前缀 wh", b._resolve_marker("wh") == "why")
check("缺结果自动补", b.assoc_expand("because x > 9", ctx) == 'because x > 9 -> "ok" -> out')
check("空 .* 重复上一句", b.assoc_expand("", ctx) == '"ok" -> out')
check("标志 so 关联", b.assoc_expand("so", ctx) == 'because x > 0 -> "ok" -> out')
check("标志 why 关联", b.assoc_expand("why", ctx) == "reason() -> out")
check("标志 out 关联", b.assoc_expand("out", ctx) == '"ok" -> out')
check("完整语句不动", b.assoc_expand('"ok" -> out', ctx) == '"ok" -> out')
on = b.causal_preprocess("set pocoment\nfn main() {\n  let x = 7\n  because x > 0 so \"ok\" -> out\n  so\n  why\n  out\n  .*\n}\n")
check("on 模式标志语句全展开", on.count("because x > 0 -> \"ok\" -> out") >= 2 and '"ok" -> out' in on, repr(on))
auto = b.causal_preprocess("set pocoment auto\nfn main() {\n  let x = 7\n  because x > 0 -> 1 -> out\n  bec.*\n}\n")
check("auto 模式仅 .* 生效", "because x > 0 -> 1 -> out" in auto, repr(auto))
off = b.causal_preprocess("set pocoment off\nfn main() {\n  let x = 7\n  because x > 0 -> 1 -> out\n  bec.*\n}\n")
check("off 模式 .* 仍生效", off.count("because") >= 2, repr(off))

print("\n[4] Tab 补全")
src2 = "set pocoment on\nfn main() {\n  let x = 7\n  bec\n}\n"
items = b.completions(src2, 4, 6)
check("标志行返回 assoc 整行候选", any(i["kind"] == "assoc" and i.get("whole") for i in items), items[:4])
check("assoc 候选排在最前", items and items[0]["kind"] == "assoc")
check("仍保留常规关键字", any(i["label"] == "because" and i["kind"] == "keyword" for i in items))
star = "set pocoment\nfn main() {\n  let x = 7\n  because x > 0 so \"ok\" -> out\n  bec.*\n}\n"
items = b.completions(star, 5, 9)
check(".* 行返回关联候选", any(i["kind"] == "assoc" and i["label"].startswith("because x > 0") for i in items), items[:5])
settings = b.completions("set poc", 1, 9)
check("set 行有 pocoment 设置", any(i["label"] == "pocoment" and i["kind"] == "setting" for i in settings))
check("因果词进补全", any(i["kind"] == "causal" and i["label"] == "therefore" for i in b.completions("fn main() {\n  th", 2, 5)))
check("设置文档含简写", "pocoment" in b.SETTING_DOCS and "简写" in b.SETTING_DOCS["pocoment"])

print("\n[5] 服务接口（若 7788 在线）")
try:
    req = urllib.request.Request("http://127.0.0.1:7788/api/expand",
                                 data=json.dumps({"code": "set pocoment\nfn main() {\n  bec.*\n}\n"}).encode(),
                                 headers={"Content-Type": "application/json"})
    r = json.loads(urllib.request.urlopen(req, timeout=4).read())
    check("/api/expand 返回展开结果", r.get("changed") and "because" in r.get("code", ""), r)
    check("/api/expand 返回模式", r.get("pocoment") == "on", r)
    meta = json.loads(urllib.request.urlopen("http://127.0.0.1:7788/api/meta", timeout=4).read())
    check("/api/meta 暴露因果词", "so" in meta.get("causal", []) and "off" in meta.get("pocoment", []))
except Exception as e:
    print("  服务未在线，跳过接口检查:", e)

print(f"\n结果: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
