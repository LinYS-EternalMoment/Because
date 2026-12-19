# Because 语言规范 v0.8

> 名字来自「因为」：**代码描述因果，而不是描述步骤**。
> 编译器把 `.bc` 翻译成 C，再交给本地 C 编译器生成机器码。没有虚拟机，没有解释器。

---

## 0. 三十秒上手

```because
set mode easy
set opt 3

fn main()
    "hello, world" -> out
```

```bash
because run hello.bc
```

---

## 1. 核心设计：一切设置都在代码里

Because **没有编辑器配置、没有构建文件、没有 TOML/YAML/JSON 工程文件**。
所有配置（编译器优化级别、内存策略、语法宽容度、项目元信息、端口、线程数……）
都通过文件顶部的 `set` 语句写在**代码区域**里。

```because
set mode core              # 三选一：easy / core / raw
set opt 3                  # 对应 gcc -O3
set alloc arena            # arena / manual / libc
set check off              # 关掉边界与空值检查
set block auto             # brace / indent / words / auto
set syntax loose           # loose / strict
set port 8080              # 项目元信息，可用 @port 读取
set author "yaoyao"        # 任意自定义键都是编译期常量
```

### set 的五种等价写法（语法松动）

```because
set mode easy
set mode: easy
set mode = easy
set("mode", "easy")
set(mode: easy)
```

分隔符 `;`、`,`、换行都行。空行和缩进随意。
> 彩蛋：`sit` 是 `set` 的完全等价别名（写给把 set 打成 sit 的人）。

### set 能设置什么

| 键 | 取值 | 作用 |
|---|---|---|
| `mode` | `easy` / `core` / `raw` | 语法层与运行时层，见 §3 |
| `opt` | `0`–`3` | 传给 C 编译器的 `-O` |
| `alloc` | `arena` / `manual` / `libc` | 分配策略 |
| `check` | `on` / `off` | 边界、空值、除零检查 |
| `block` | `brace` / `indent` / `words` / `auto` | 允许的代码块写法 |
| `sep` | `auto` / `semi` / `comma` | 语句分隔符；`semi`/`comma` 下换行只是空白，表达式可跨行，只能用花括号块 |
| `flow` | `on` / `off` | 是否启用 `->` 流向语法 |
| `syntax` | `loose` / `strict` | 是否接受关键字别名 |
| `types` | `infer` / `explicit` | 类型推导或必须标注 |
| `unsafe` | `on` / `off` | 允许 `c { ... }` 内联 C 与裸指针 |
| `out` | 名字 | 输出二进制名 |
| `target` | `native` / `c` | 生成本地可执行文件 / 只生成 C |
| `entry` | 名字 | 入口函数名（默认 `main`） |
| `cc` / `cflags` | 字符串 | 覆盖 C 编译器与附加参数 |
| `debug` | `on` / `off` | 附加 `-g` 与行号映射 |
| `stack` | 大小 | arena 初始容量 |
| `cache` | `on` / `off` | 缓存预编译的 C 运行时 `.o`；开启后重复编译只编译用户代码，显著加速 |
| `port` / `threads` / `author` / … | 任意 | 自定义编译期常量，`@key` 读取 |
| `alias` | `set alias <原词> <新词>` | **重命关键字**，见 §4 |

`mode` 可以在文件中间再次 `set`，之后的声明按新模式解析；
其余编译期选项对整个编译单元生效。

---

## 2. 语法

### 2.1 流向运算符 `->`

Because 的核心。数据从左往右流：`值 -> 去处`。

```because
10 -> n                   # 绑定（等价 let n = 10）
n -> out                  # 流进输出（等价 out(n)）
n -> add(1) -> out        # 管道：上一步结果插入下一个调用的第一个参数
42 -> ret                 # 返回
"hello" -> out            # 打印
```

`=>` 在 loose 模式下与 `->` 等价。

### 2.2 因果分支 `because`

```because
because n > 5
    "big" -> out
else
    "small" -> out
```

`because <条件> -> <单句>` 支持单行因果；`else -> ...` 配对。
`else because <条件>` 可串联。loose 模式下 `if` / `when` 等价 `because`。

### 2.3 函数

```because
fn add(a, b) -> a + b        # 表达式体，自动推导返回类型

fn fib(n) {
    because n < 2 -> ret n
    fib(n-1) + fib(n-2) -> ret
}
```

核心/底层模式下可显式标注：

```because
fn add(a: i64, b: i64): i64 -> a + b
```

### 2.4 变量

```because
let x = 10          # 不可变
var y = 20          # 可变
x -> y              # 赋值给已存在变量
let p: ptr = alloc(64)
```

### 2.5 循环

```because
loop n > 0
    n -> out
    n - 1 -> n

each i in 0..10
    i -> out
```

`each (let i = 0; i < 10; i = i + 1) { ... }` 支持 C 风格三段式。

### 2.6 三种块写法（`set block auto` 时混用也可以）

```because
fn a() { let x = 1 }              # brace
fn b():                           # indent
    let x = 2
fn c() do let x = 3 end          # words
```

### 2.7 编译期常量 `@`

```because
set port 8080
set author "yaoyao"

fn main()
    "listening on " + @port -> out
    @author -> out
```

`@` 在编译期替换，运行时零开销。

### 2.8 内联 C（`unsafe on` 或 `mode raw`）

```because
c {
    // 这里就是原生的 C
    uint64_t rdtsc(void) { uint64_t a, d; __asm__ volatile("rdtsc":"=a"(a),"=d"(d)); return a | (d<<32); }
}
```

---

### 2.9 模式匹配 `match`（v0.2）

```
match x {
    1      -> "one" -> out
    "GET"  -> handle_get()
    _      -> "other" -> out
}
```

分支值可以是数字、字符串、`true` / `false`，`_` 是兜底；分支体既可以是 `->` 后的单条语句，
也可以是 `{ ... }`。编译成**一个只求值一次的临时变量 + C if/else 链**，没有标签分派或表查找。
loose 模式下 `switch` 是 `match` 的别名。

### 2.10 记录类型 `type`（v0.2）

```
type Point { x: i64, y: f64 }
fn mk(a: i64): Point -> Point(a, a * 2)
let p = Point(3, 4)
p.x -> out
```

`type` 生成普通的 `typedef struct`，`Name(...)` 是 C 复合字面量构造器，
字段读写直接编译成 `.field`，零开销、与 C ABI 互通。loose 模式下 `struct` 是 `type` 的别名。

### 2.11 反义与计数循环（v0.2）

| 写法 | 等价 |
|---|---|
| `unless cond { }` | `because not cond { }` |
| `until cond { }` | `loop not cond { }` |
| `repeat n { }` | `each _i in 0..n { }` |
| `repeat n as i { }` | `each i in 0..n { }` |

---

### 2.12 字面量（v0.3）

```because
0b1010            # 二进制 → 10
0o17              # 八进制 → 15
1_000_000         # 下划线分隔，编译期消解
0xFF              # 十六进制
'A'  '\n'         # 单字符字面量 → 整数码点；多字符仍是字符串
"\x42\u4F60"      # \xHH / \uXXXX / \UXXXXXXXX 转义（还有 \e \a \v）
`raw\nstring`     # 反引号原始字符串，反斜杠不解释
f"n={n}, x={f(3)}"  # 插值，{} 内是完整表达式，{{ }} 表示字面花括号
{"a": 1, "b": 2} # 映射字面量（BMap）
[1, "x", 2.5]    # 列表字面量，元素类型可混合
```

### 2.13 表达式（v0.3）

| 写法 | 编译成 |
|---|---|
| `cond ? a : b` | C 三元运算符 |
| `a ?? b` | `bc_coalesce_i` / `bc_coalesce_s` |
| `x in list` / `s in text` / `k in map` | `bc_list_has_*` / `bc_in_str` / `bc_map_has` |
| `&= \|= ^= <<= >>=` | 对应 C 复合赋值 |
| `s[i]` `s[a:b]` `s[:b]` `s[a:]` | `bc_char_at` / `bc_sub`；列表切片用 `bc_list_slice` |
| `"a" < "b"` 等 | `bc_cmp(...) <op> 0`，字典序而非指针比较 |
| `0..=5` | 闭区间（等价 `0..6`） |

`BVal` 是带标签的动态值（`i/f/s/p` + tag），混合列表、`out(xs[0])`、`fmt` 都靠它工作；
编译器会按上下文自动插入 `bc_val_i` / `bc_val_str` 转换，静态类型路径仍然是零开销裸 C。

**方法式调用（UFCS）**：任何函数都能写成方法，`x.f(y)` 等价于 `f(x, y)`，可链式：

```because
"  Hi  ".trim().upper()     # → upper(trim("  Hi  "))
[1, 2, 3].len()             # → 3
put(m, "k", 9).iget("k")    # → 9
```

**列表推导式**（编译成真实的 C for 循环 + `bc_list_push`，无中间数组）：

```because
[str(i) for i in 0..4 because i % 2 is 0]
[str(i) each i in 0..4]        # each / for 均可，条件用 because / if
```

**函数值 / lambda**：`fn(v) -> v * 3` 与 `fn(v) { ... }` 编译成独立的 `static` C 函数，
通过函数指针调用，**没有闭包、没有堆分配**：

```because
let dbl = fn(v) -> v * 2
dbl(6) -> out
(fn(v) -> v + 3)(4) -> out
```

### 2.14 声明（v0.3）

```because
enum Code { OK = 200, FAIL = 404 }   # 真正的 C enum，常量可用 Code.OK 或裸写 OK
type Count = i64                     # 类型别名，纯编译期
global hits = 0                      # 顶层 let 也是全局变量
use "lib_helpers.bc"                 # 文本级模块导入，共享 set/别名/类型命名空间
```

`use` / `import` / `include` 等价，支持递归导入与循环引用检测，路径先找源文件同目录，
再找 `examples/`。枚举成员同时是编译期常量名。

### 2.15 控制流补全（v0.3）

```because
do { n += 1 } until n >= 3        # 后测试循环（也可用 loop / while 接条件）
try {
    throw("boom")
} catch e {
    f"caught {e}" -> out          # e 是 BStr；也可写 catch { ... } 不绑定
}
error()                           # 读取最近一次异常消息
because false { pass } else { ... }   # pass / nop 空语句
```

异常基于 C 的 `setjmp/longjmp`：编译器生成 `BC_TRY` 与 `bc_try_leave()` 配对维护跳转栈。
含 `try` 的函数会单独降级优化（`#pragma GCC optimize ("O0")`），避免 `-O2` 下
非 volatile 局部变量跨 longjmp 变成未定值；其它函数照常 `-O0..-O3`。

### 2.16 迭代（v0.3）

```because
each i, v in xs { f"{i}:{v}" -> out }   # 带索引迭代
each ch in "xyz" { ch -> out }          # 字符串按字节迭代
each q in 0..=3 { ... }                 # 闭区间
```

循环变量类型由序列推导：字面量列表按其元素、`split`/`keys`/`sort` 推为 `BStr`、
`range` 推为 `int64_t`，其余用带标签的 `BVal`。

### 2.17 容器与标准库（v0.3）

`BMap` 是键值都为 `BVal` 的线性映射，`bc_map_put` 走 arena 的写时复制。
新增内置：

| 类别 | 调用 |
|---|---|
| 字符串 | `chr(n)` `ord(s)` `hex(n)` `bin(n)` `rev(s)` `count(s,p)` `lpad(s,n,c)` `rpad(s,n,c)` `fmt("{} {}", ...)` |
| 列表 | `at(l,i)` `first(l)` `last(l)` `pop(l)` `sum(l)` `sort(l)` `range(a,b)` `bslice` 用 `[a:b]` |
| 映射 | `get(m,k)` `iget(m,k)` `put(m,k,v)` `has(m,k)` `keys(m)` |
| 系统 | `input()` `system(cmd)` `error()` `throw(msg)` |

`fmt` 用 `{}` 占位、`{{`/`}}` 转义；`out` 遇到 `BVal`/`BList`/`BMap` 会自动转成可读文本。

### 2.18 语法松动新增别名（v0.3）

`nil` / `none` = `null`，`typedef` = `type`，`nop` / `noop` = `pass`，
`use` / `import` / `include` 等价。所有新关键字自动进入编辑器的 Tab 补全与高亮。

### 2.19 写法总览

一门常规语言该有的东西现在都在：字面量（含插值/原始串/字符/多进制）、
运算符（算术/位/比较/逻辑/三元/空合并/成员/复合赋值/范围）、
表达式（调用/方法链/索引/切片/推导式/lambda/插值）、
语句（分支/匹配/四类循环/break/continue/ret/pass/异常/块作用域）、
声明（函数/变量/全局/记录/枚举/类型别名/模块）、
类型系统（推导/显式标注/记录/动态值/函数指针）与 69 个内置函数。

### 2.20 任意精度整数与「没有隐藏上限」（v0.4）

**整数不再有 64 位天花板。** 编译器仍然是「小整数走原生 `int64_t` 快路径」，
但会自动把任何超出范围的情况提升到 `BBig`（不透明指针，指向带符号的
base-1e9 limb 数组，位数只受内存限制）：

```because
set mode easy
fn main() {
    123456789012345678901234567890 -> out          # 超 int64 的字面量
    (2 ** 200) -> out                              # 常量折叠发现溢出，自动高精度
    big("99999999999999999999999999") -> out       # 从字符串构造
    let a = 123456789012345678901234567890
    let b = a * a + 1                              # 沿表达式链传播
    str(b) -> out
}
```

提升规则：

1. 字面量超出 `[-2^63, 2^63-1]` → `BBig`；
2. 两个整数字面量常量折叠（`+ - * ** <<`）溢出 → 整条表达式走高精度；
3. 表达式任一侧是 `BBig` → 算术、比较、幂、移位全部走 `bc_big_*`；
4. `set bigint on` → **所有整数都不溢出**（整数字面量、变量、函数参数默认类型都变 `BBig`）；
5. `set bigint off` → 关闭自动折叠提升（超限字面量仍必须高精度，否则 C 无法编译）。

`BBig` 可进入 `BVal`（新增 `BC_T_BIG` 标签），因此列表、map、`fmt`、`out`、
`str/int/float`、`hex/bin` 都能处理大数；`big(x)` 是显式入口。
位运算 `& | ^` 在 `BBig` 上收窄为 int64（文档标注的已知边界）。

**所有上限都是源码里的 `set` 键**，默认值极高，只用来阻止失控分配：

| set 键 | 作用 | 默认值 |
|---|---|---|
| `stack` | arena 初始容量（自动增长） | 64 MiB |
| `maxarena` | arena 增长上限 | 1 TiB |
| `maxstr` | `rep` / `lpad` / `rpad` 结果长度 | 16 GiB |
| `maxlist` | `range()` 元素个数 | 1 G |
| `maxinput` | `input()` 单行长度 | 256 MiB |
| `maxhttp` | 单次 HTTP 请求（按 Content-Length 读完整） | 4 GiB |
| `maxpath` | 路径 / `env` / `system` 缓冲区 | 4 MiB |
| `maxtry` | `try` 嵌套层数 | 262144 |
| `imports` | `use` 嵌套展开层数 | 256 |
| `stmts` | 单块语句数保护 | 10000000 |
| `timeout` | 编辑器运行超时（秒） | 120 |
| `complete` | Tab 补全候选数 | 200 |
| `ports` | 编辑器端口探测范围 | 64 |

这些值在词法之前预扫描，在 `main()` 里通过 `bc_limits(...)` 传给 C 运行时，
因此「设置仍然全部写在代码区域」这条核心设计不变。

### 2.21 让名字成立：因果语法家族（v0.5）

此前 `because` 只是 `if` 的一个别名——名字和语言本身并不相称。v0.5 把
**原因 → 结果**提升为语言的一等结构：一个程序读起来是一组因果关系，而不是一串步骤。
这一层是源码到源码的改写（一行源码恒等于一行改写结果，诊断行号不变），
最终仍然编译为普通的 C `if` 链，不付出任何运行时代价。

**词族**

| 类别 | 词 |
|---|---|
| 原因词 | `because` `since` `given` `seeing` `cuz` `coz` `becauseof` `unless`(反义) |
| 结果词 | `so` `therefore` `hence` `thus` `consequently` |
| 因果箭头 | `->` `=>`（loose 等价） |
| 否则 | `else` `otherwise` `orelse` |

**写法**

```because
because score >= 60 -> "pass" -> out       # 单行因果
because score >= 60 so "pass" -> out       # 结果词就是箭头
since score > 0 therefore "pos" -> out     # 同义词族可混用
"dup" -> out because score >= 60           # 倒装：先写结果，再写原因
so "again" -> out                          # 因果链：自动承接最近的原因
because score >= 60 :: "分数及格" -> "pass" -> out   # 理由注解
why                                        # 因果自省：输出最近成立的理由
reason("手工理由") -> out                  # 设置并读取理由
```

- **因果链**：单独的 `so` / `therefore` / … 行会关联上文最近一个原因，等价于
  `because <最近原因> -> <本行结果>`；没有原因时视为恒真（`1`）。
- **后缀倒装**：`because` 出现在行中（非行首）时，把该行改写为
  `because <后面的原因> -> <前面的结果>`。
- **理由注解**：`:: "理由"` 只在条件真正成立时写入运行时的理由寄存器
  （C 运行时 `bc_set_reason`），因此 `why` / `why()` / `reason()` 回答的是
  「刚刚为什么走了这个分支」，而不是一句静态文本。
- 新增两个内置：`reason()`（无参读取理由，带参设置并返回）、`why()`（读取理由），
  共 72 个内置函数。`why` 单独成句时等价于 `reason() -> out`。

### 2.22 `set pocoment`：简写与自动关联（v0.5）

`pocoment` 是简写/关联模式：只写**标志性语句**，其余由编译器从上下文关联补齐，
不用写全；写全也始终有 Tab 补全。

```because
set pocoment            # 无值 = on；也可写 on / 简写模式 / short / auto / off
set pocoment 简写模式    # 与上一行等价，中文写法
set pocoment auto       # 只让 .* 触发关联
set pocoment off        # 关闭（因果语法家族仍然生效）
```

| 模式 | 标志性语句自动关联 | 行尾 `.*` |
|---|---|---|
| `on`（含无值） | 是 | 是 |
| `auto` | 否 | 是 |
| `off`（默认） | 否 | 是（`.*` 永远有效，是显式写法） |

编译器逐行维护关联槽：最近原因 `reason`、最近结果 `result`、最近值 `value`、
最近入口 `entry`、上一条完整语句 `last`。

| 写下的标志性语句 | 关联成的完整语句 |
|---|---|
| `because score > 3 .*` | `because score > 3 -> <最近结果>` |
| `.*` 单独一行 | `<上一条完整语句>`（因此同上） |
| `bec.*` / `si.*` / `th.*` / `wh.*` | 前缀关联成 `because` / `since` / `therefore` / `why` 模板 |
| `because`（`on` 模式，单独一行） | `because <最近原因> -> <最近结果>` |
| `so`（`on` 模式，单独一行） | 承接最近原因的因果链 |
| `why`（`on` 模式，单独一行） | `reason() -> out` |
| `out`（`on` 模式，单独一行） | `<最近值> -> out` |
| 完整语句 + `.*` | 保留该语句，并把本行设为下一个关联点 |

前缀按语言词族顺序关联，多个候选时取第一个（例如 `bec` → `because`）。
所有展开都在同一行内完成，`use` 展开之后、词法之前执行，因此报错位置仍是用户写的行。

**编辑器**：`/api/complete` 会先返回 `assoc` 类型的整行关联候选（Tab 接受后整行替换），
其后照常给出关键字、因果词、内置、类型、别名、`@常量` 与源码名字；
`/api/expand` 返回整份源码的关联展开结果，命令面板「展开 pocoment 关联」
或 `Ctrl+Shift+E` 可一键把简写还原成完整 Because。

### 2.23 JSON 库系统：`in::->`（v0.6）

库就是一个 JSON 对象——而 `set` 本质上也是 JSON，所以**任何一份配置 JSON 都是库**。
导入在源码级完成，库里的 Because 源码追加到用户代码之后，`in::->` 行原地变注释，
用户代码行号完全不变。

```because
in::-> "std/math"                  # 官方库（主写法）
in "std/strings"::->               # 后缀写法，完全等价
in::-> official:std/http           # 显式官方来源
in::-> set "presets/fast"          # 只把 JSON 当配置导入，不取其 code
in::-> "my-lib.json" as m          # as 命名空间（解析记录用）
in::-> "https://host/lib.json"     # 网络第三方库（需 set libnet on）
in::-> "github:owner/repo/lib.json@main"  # GitHub 简写
```

**来源解析顺序**：网络 URL / `github:` → 本地文件（源码同目录、`set libpath`、
当前目录）→ 官方库 `libs/<name>.json`。库可带 `deps`（相对依赖继承父库来源：
网络库找同级 URL，本地库找同级文件），可递归、按 `set libdepth` 限制层数。

**库 JSON 的键**：

| 键 | 作用 |
|---|---|
| `name` `version` `description` `author` `license` `url` | 元数据（`author` 等也算配置常量） |
| `set` / `settings` | 批量设置；**裸配置对象的所有键都视为 set** |
| `alias` / `aliases` | 关键字别名，如 `{"show":"out"}` |
| `const` / `consts` | 编译期常量，`@KEY` 取用 |
| `macro` / `macros` | 源码级宏，零运行时开销 |
| `code` / `source` | 追加的 Because 源码（函数/类型声明） |
| `chead` / `c` | C 片段（需 `set unsafe on` 才注入） |
| `deps` / `dependencies` | 依赖库列表 |
| `provides` / `keywords` | 供补全系统提示的名字 |
| `because` | 要求的 Because 版本，如 `">=0.6.0"` |

一份最小的纯配置库：`{"mode":"core","opt":3,"author":"me","custom":42}`——
直接 `in::-> "settings.json"` 即可，`@custom` 就是 42。

**库相关的 `set` 选项**（都可在代码里改，属编译期）：

| 键 | 默认 | 含义 |
|---|---|---|
| `libpath` | 空 | 本地库的额外搜索路径（`;`/`:` 分隔多个） |
| `libnet` | `on` | 是否允许网络库；`off` 时导入 URL 报 BC504 |
| `libcache` | `on` | 缓存下载的网络库到 `.cache/libs/` |
| `libtimeout` | `8` | 下载超时秒数 |
| `libmax` | `4194304` | 单个网络库字节上限，超限报 BC505 |
| `libdepth` | `32` | 依赖递归深度上限 |

**set 的新写法**（与 JSON 完全互操作）：

```because
set {"mode":"core", "opt":3, "bigint":"auto"}   # 对象批量
set alias {"函数":"fn", "打印":"out"}             # 别名批量
set const {"LIMIT":12, "TAG":"v6"}               # 常量批量
set define START 7                               # 单个编译期常量
set macro {"triple($x)": "($x * 3)"}             # 源码级宏
```

`set {"..."}` 导出的配置可用 `because config file.bc -o settings.json`
写出来，再被 `in::-> set "settings.json"` 原样导入，形成闭环。

**诊断**：BC501 找不到库、BC502 读取/下载失败、BC503 非法 JSON、
BC504 网络被禁、BC505 超过 `libmax`、BC506 超过 `libdepth`；
编辑器里 `in::-> "` 后 Tab 提示官方库名与网络模板，
`/api/libs`、`/api/lib?name=std/math`、`/api/config` 分别列出库、看库详情、导出有效配置。

官方库清单用 `because libs` 或 `because lib std/math` 查看，
模板见 `libs/third/template.json`。

### 2.24 塑形层：`set` 定义语言本身（v0.7）

C++ 的强大不在语法多，而在**可塑性**：同一件事能换几种写法。`set` 设计的初衷
就是让 Because 也能被重塑——不只是开关，而是**在五个层面上改写语言**：

| 层 | 由谁塑形 | 生效时机 |
|---|---|---|
| 词法 | `set op` 自定义运算符 | 词法之前的源码扫描（新符号先于内建运算符被识别） |
| 语法 | `set rule` 源码改写 | 词法前，一行进一行出，行号不变 |
| 类型 | `set ctype` 自定义类型名 | 代码生成的类型表 |
| 生成 | `set builtin` / `set cast` | C 代码生成的函数/强制转换点 |
| 分发 | 库 JSON 的塑形键 / `because config` 导出 | `in::->` 导入时，方言可跨文件传播 |

**五类写法**（都支持 `set` 单条与 `set {json}` 批量；`sit` 是 `set` 的别名）：

```because
set op "<+>" 11 "(($1) + ($2) + 1)"        # 自定义中缀运算符：符号 优先级 C模板
set op {"<*>": {"prec": 12, "c": "($1*$2)"}}  # JSON 批量，$1/$2 是左右操作数
set rule "hi $1" "\"hello \" + $1"         # 自定义语句形态：匹配 → 改写，$1 原样重放
set builtin "avg($x,$y)" "(($x+$y)/2)"     # 自定义内置函数（$x/$y 按名字绑定实参）
set ctype "myint" "int64_t"                # 自定义类型名（映射到 C 类型）
set cast "BStr>num" "2"                    # 自定义转换：类型>方向 → C表达式（$1 是原值）
```

- `op` 的优先级决定结合松紧：数字越大绑定越紧，和内建 `+`/`*` 一起参与 Pratt 解析。
  模板里 `$1`/`$2`（或 `$lhs`/`$rhs`）替换左右表达式，`$lhs_type`/`$rhs_type` 替换类型名。
- `rule` 是源码级文本改写，`$1`/`$2`/`$name`/`$*` 捕获片段；`set` 行本身不会被改写，
  行号始终不变，诊断位置保持准确。
- `builtin` 的形参名（`$x`）按调用实参与顺序绑定，返回类型默认 `int64_t`，
  也可用 `set builtin "f($x)" {"c":"...","ret":"double"}` 指定。
- `cast` 只在**数值上下文**（循环边界、索引、C-API 参数等 `num_expr` 点）触发，
  键为 `类型>num` 或 `类型>str`，也支持 `*>num` 通配；类型名大小写不敏感。

**方言闭环**：`because config <file.bc>` 导出的 JSON 含 `shape` 段；
把它存成 `.json` 再用 `in::->` 导入，整门语言的形状随之迁移——方言即数据。
`because shape <file.bc>` 列出某份代码实际生效的塑形规则；
编辑器 `/api/shape` 返回同款数据，`/api/config` 的 `shapes` 字段一并带上，
Tab 补全会提示自定义运算符与类型名。

**与库系统合并**：库 JSON 可含 `op`/`rule`/`builtin`/`ctype`/`cast` 键，
导入即改写语言；源码里的 `set` 塑形优先级高于库。这样一份"方言库"能让
`in::->` 之后的代码用完全不同的写法。

### 2.25 编辑器 IDE 特性（v0.8）

`editor/` 外壳在 v0.8 升级为开发工作台（工具层，不影响语言语义）：自建撤销/重做
历史栈覆盖全部编辑入口；多标签工作区（内容/光标/脏标记独立，localStorage 恢复）；
`Ctrl+G` 转到行、`Ctrl+H` 查找替换、`Ctrl+Shift+O` 符号大纲、命令面板 `@名字` 跳符号、
行首缩写 + `Tab` 展开代码片段、`Ctrl+Shift+D` 选择下一个相同词、面包屑、当前词高亮、
`{}` 块折叠与 `F11` 专注模式。设计系统（金色令牌、无渐变、data-slot）保持不变。
详见 `README.md` 与 `tests/check_ide.py`。

## 3. 三种模式

| | `easy` | `core` | `raw` |
|---|---|---|---|
| 定位 | 写项目玩、追求开发效率 | 平衡 | 够底层、榨性能 |
| 类型 | 全推导（`types infer`） | 推导 + 允许标注 | 必须标注（`types explicit`） |
| 别名 | 全开 | 少量 | 无 |
| 块写法 | 三种随便混 | brace / indent | brace |
| 流向 `->` | 开 | 开 | 关（`=` 赋值） |
| 分配 | arena | arena | manual |
| 运行时检查 | 开 | 开 | 关 |
| 内联 C | 需 `unsafe on` | 需 `unsafe on` | 直接可用 |
| 生成代码 | C（带少量胶水） | C（薄胶水） | 近乎 1:1 的裸 C |

`raw` 模式生成的 C 基本就是手写的 C，编译器不做任何保护；
`easy` 模式生成同样的本地机器码，只是帮你把类型和胶水补齐。
**三者的运行时都是原生机器码，没有解释器损耗。**

---

## 4. 语法松动：按自己的写法调整

`loose` 模式下关键字有别名，还可以用 `set alias` 自己造词：

```because
set alias fn 函数
set alias because 因为
set alias out 打印

函数 main()
    因为 1 < 2
        "中文关键字也能跑" -> 打印
```

内置别名一览：

| 规范词 | loose 别名 |
|---|---|
| `fn` | `def` `func` `fun` `function` |
| `let` | `val` `dim` `const` |
| `because` | `if` `when` |
| `else` | `otherwise` |
| `loop` | `while` |
| `each` | `for` |
| `ret` | `return` `give` |
| `out` | `print` `say` `echo` `log` |
| `and` / `or` / `not` | `&&` / `\|\|` / `!` |
| `is` / `isnt` | `==` / `!=` |

---

## 5. 内置能力（后端向）

| 调用 | 说明 |
|---|---|
| `out(...)` | 输出，多参数空格分隔 + 换行 |
| `str(x)` `int(x)` `float(x)` | 转换 |
| `len(s)` | 字符串/列表长度 |
| `alloc(n)` / `free(p)` | 内存 |
| `read(path)` / `write(path, s)` | 文件 |
| `now()` / `sleep(ms)` | 时间 |
| `serve(port, handler)` | 启动阻塞式 HTTP 服务 |
| `req_path(req)` / `req_method(req)` / `req_body(req)` | 请求 |
| `res_text(code, s)` / `res_json(code, s)` | 响应 |
| `arg(i)` / `argc()` | 命令行参数 |
| `panic(msg)` | 终止并打印 |

v0.2 新增内置函数（全部直接映射为 C 运行时函数）：

| 类别 | 调用 |
|---|---|
| 数学 | `abs(x)` `min(a,b)` `max(a,b)` `clamp(v,lo,hi)` `sqrt(x)` `pow(a,b)` `rand()` `seed(n)` |
| 字符串 | `upper(s)` `lower(s)` `trim(s)` `rep(s,n)` `replace(s,from,to)` `find(s,p)` `starts(s,p)` `ends(s,p)` `sub(s,a,b)` `cat(a,b)` |
| 列表 | `split(s,sep)` `join(list,sep)` `push(list,v)`（返回新列表）`len(list)` |
| 系统 | `env(name)` `exit(code)` `argc()` `arg(i)` |

`join` 约定列表元素为字符串；`split` 返回的是原串的零拷贝切片。
v0.3 另增 25 个内置（共 **69** 个），详见 §2.17 与 `examples/more_syntax.bc`。
v0.4 增加 `big(x)`（任意精度构造，共 **70** 个内置）；`hex/bin/pow/abs/min/max/clamp/str/int/float`
遇到 `BBig` 参数会自动切换到高精度版本，详见 §2.20 与 `examples/bigint.bc`。
v0.5 增加 `reason()` / `why()`（理由寄存器，共 **72** 个内置），
详见 §2.21 与 `examples/because.bc`。

HTTP handler 约定为 `fn handler(req) -> res_text(200, "...")`，
编译器会自动把它的参数推导为 `BReq`、返回值推导为 `BRes`。

---

## 6. 类型（core / raw）

`i8 i16 i32 i64 u8 u16 u32 u64 f32 f64 bool byte str ptr void list map val big`

映射到 C 的 `int8_t … uint64_t float double int uint8_t BStr void* void BList BMap BVal BBig`，
与 C ABI 直接互通。另有 `type Name { ... }` 记录类型、`type Name = T` 别名、
`enum Name { ... }` 枚举，以及 `fn(...) -> ...` 产生的 C 函数指针类型。

---

## 7. 编译流程

```
source.bc
  └─ use 模块展开 + in::-> JSON 库展开（本地/官方/网络，递归 deps）
  └─ 塑形规则收集（库/源码的 op/rule/builtin/ctype/cast）
  └─ 源码规则改写 + 因果语法 / pocoment 关联（一行对一行，行号不变）
  └─ 源码级宏展开（set macro / 库的 macro）
  └─ 词法（宽松，行/缩进/括号三种块风格；自定义运算符先于内建符号识别）
  └─ set 配置预扫描（建立模式时间线、别名表、编译期常量）
  └─ 语法 → AST（自定义优先级参与 Pratt 解析，自定义一元/中缀运算符进 AST）
  └─ C 代码生成
  └─ gcc -O<opt> 与运行时目标文件链接 → 本地可执行文件
```

v0.2 起 `because.c` 只按其源码/编译器/参数的哈希编译一次，产物缓存为 `.cache/<版本>/rt_*.obj`；
之后每次构建只编译用户代码生成的 C（热构建约 0.3s，此前约 1.3–2.3s）。
`set cache off` 可回到每次编译运行时源码。缓存目录优先选择纯 ASCII 路径，
以避开 MinGW gcc 无法写入中文 `-o` 路径的问题。

生成物是**普通原生程序**，可直接分发，不需要 Because 运行时环境。
