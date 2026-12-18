# Because 语言规范 v0.2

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

HTTP handler 约定为 `fn handler(req) -> res_text(200, "...")`，
编译器会自动把它的参数推导为 `BReq`、返回值推导为 `BRes`。

---

## 6. 类型（core / raw）

`i8 i16 i32 i64 u8 u16 u32 u64 f32 f64 bool byte str ptr void`

映射到 C 的 `int8_t … uint64_t float double int uint8_t BStr void* void`，
与 C ABI 直接互通。

---

## 7. 编译流程

```
source.bc
  └─ 词法（宽松，行/缩进/括号三种块风格）
  └─ set 配置预扫描（建立模式时间线、别名表、编译期常量）
  └─ 语法 → AST
  └─ C 代码生成
  └─ gcc -O<opt> 与运行时目标文件链接 → 本地可执行文件
```

v0.2 起 `because.c` 只按其源码/编译器/参数的哈希编译一次，产物缓存为 `.cache/<版本>/rt_*.obj`；
之后每次构建只编译用户代码生成的 C（热构建约 0.3s，此前约 1.3–2.3s）。
`set cache off` 可回到每次编译运行时源码。缓存目录优先选择纯 ASCII 路径，
以避开 MinGW gcc 无法写入中文 `-o` 路径的问题。

生成物是**普通原生程序**，可直接分发，不需要 Because 运行时环境。
