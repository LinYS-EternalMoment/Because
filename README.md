# Because

> 一门后端语言。代码描述「因为」，不描述「步骤」。
> 编译成 C，再由本地 C 编译器生成**原生机器码**——没有虚拟机，没有解释器。

版本 0.2.0 · 目录 `G:\code\Because`

---

## 直接运行的 EXE（不需要 Python）

**`G:\code\Because\because.exe`** 是单文件自包含的编译器（约 8 MB）。它内置了
`runtime/` 的 C 源码和 `examples/` 的示例，可以拷到任意目录单独使用。

* **双击它** → 控制台只留一行地址，自动打开浏览器里的 Because 编辑器；
* **命令行**：
  ```bat
  because.exe                          :: 打开编辑器（默认）
  because.exe ui --port 7788           :: 指定端口；--no-open 不自动开浏览器
  because.exe run hello.bc
  because.exe build app.bc --set opt=3
  because.exe menu                     :: 无浏览器的极简文本菜单
  ```

## v0.2 新增：更快 + 更多语法

**编译提速（约 6 倍热构建）**：`runtime/because.c` 与用户代码无关，过去每次都要重编
（编辑器里点一次「运行」约 1.3–2.3s）。现在按源码/编译器/参数哈希预编译成 `.o` 缓存到
`.cache/0.2.0/`，之后只编译生成的 C + 链接，**热构建约 0.3s**。
`set cache off` 可关闭；缓存目录自动选纯 ASCII 路径（MinGW 写不了中文 `-o` 路径）。
编辑器 `api_run` 也复用已生成的 C，避免前端重复跑一遍。

**新语法**（详见 `docs/SPEC.md` §2.9–2.11，示例 `examples/features.bc`）：
* `match x { 1 -> ..., "a" -> ..., _ -> ... }` — 只求值一次的 C if/else 链；
* `type Point { x: i64, y: f64 }` + `Point(3, 4)` 构造器 — 直接是 `typedef struct` 与 C 复合字面量；
* `unless` / `until` / `repeat n as i` — 反义条件与计数循环；
* loose 别名 `switch` = `match`、`struct` = `type`。

**新内置函数**：`abs min max clamp sqrt rand seed`、`upper lower trim rep replace find starts ends`、
`split join push`、`env exit` 等，共 44 个内置函数（原 24 个）。Tab 补全与语法高亮会自动跟上。

## 编辑器外壳（前端 HTML/CSS/JS）
`editor/` 是用前端语言写的外壳，`because.exe` 内置一个本地服务（`127.0.0.1:7788`）供它调用编译器：
* 语法高亮、行号、深浅主题切换、示例下拉；
* **Tab 自动补全**（Ctrl+Space 亦可）：关键字、内置函数、类型、`set` 配置项及其取值、用户自定义别名、`@常量`、源码里的名字；`set` 行上会出现专门的设置候选；
* **实时彩色报错**：输入后自动检查，错误行号/行背景变红，警告黄、提示蓝；「问题」面板给出错误码（BC101…）、严重级别、位置、代码框与 `^` 指示、修复提示，点击可跳转；
* 「生成的 C」标签直接展示编译产物，`Ctrl+Enter` 运行、`F7` 检查。

### 打开方式与服务连接

编辑器页面自己不编译代码，编译由 `because.exe ui` 起的本地服务完成。因此：

* **推荐**：双击 `because.exe`，它启动服务并自动打开 `http://127.0.0.1:7788/`；
* 单独打开 `editor/index.html`（含 IDE / 预览面板里直接打开）也能用：页面会自动探测
  `127.0.0.1:7788` ~ `7799` 上的服务（服务端已开 CORS），连上后功能完全一致；
* 服务端口不在该范围时，可加查询参数 `?api=http://127.0.0.1:你的端口` 指定；
* 服务没起来时不再报含糊的 `Failed to fetch`，而是顶部出现提示条
  「未连接编译器服务 — 双击 because.exe，或运行 because.exe ui」，
  并每 3 秒自动重连，连上后自动恢复正常，也可点「重试」。

CLI 的报错同样是彩色的分级诊断：
```
error[BC310]: 表达式里出现意外的 '\n'
  --> main.bc:3:13
   |
 3 |     let x =
   |             ^
   = 提示: 检查表达式是否完整，或上一行是否缺少运算符 / 分隔符。
```
`BC1xx` 词法、`BC2xx` set 配置、`BC3xx` 语法/类型、`BC4xx` C 编译。
* `build\` 里已放好 8 个**可直接双击运行**的示例程序：`hello.exe`、`easy_http.exe`、
  `core_math.exe`、`raw_speed.exe`、`loose.exe`、`modes.exe`、`bench.exe`、`features.exe`。

唯一外部依赖是系统里的 C 编译器（`gcc`，本机 MinGW-w64 已在 PATH）。
若换机器没有 gcc，可用 `set cc "C:/path/to/gcc.exe"` 指定。
改了 `because.py` 后，运行 `build_exe.bat` 重新打包。

---

## 快速开始（源码方式）

把 `G:\code\Because\bin` 加入 PATH（或直接调用 `python G:\code\Because\because.py`）：

```bash
because run examples/hello.bc
because build examples/raw_speed.bc
because check examples/easy_http.bc
because emit examples/core_math.bc      # 只看生成的 C
because settings                       # 列出全部 set 配置
```

第一个程序：

```because
set mode easy
set opt 3

fn main()
    "hello, because" -> out
```

```bash
because run hello.bc      # 编译 + 链接 + 立即运行
```

生成的 `hello.exe` 是普通原生程序，**可以单独分发**，不需要 Because 环境。

---

## 特色：所有设置都写在代码里

Because 没有编辑器配置、没有构建文件、没有 TOML/YAML。
优化级别、内存策略、语法宽容度、项目元信息、端口……全部用文件里的 `set` 写：

```because
set mode core           # easy / core / raw
set opt 3               # gcc -O3
set alloc arena         # arena / manual / libc
set check off
set block auto          # brace / indent / words / auto
set sep auto            # auto / semi / comma；semi 下换行只是空白，表达式可跨行
set syntax loose
set port 8080
set author "yaoyao"     # 自定义键 -> 编译期常量 @author
set alias fn 函数        # 甚至可以把关键字换成自己的写法
```

`set` 有五种等价写法，分隔符随意：

```because
set mode easy
set mode: easy
set mode = easy
set("mode", "easy")
set(mode: easy)
```

命令行也能覆盖：`because build app.bc --set opt=0 --set port=9000`

---

## 语法一览

### 流向 `->`（核心）

数据从左往右流，管道可串联：

```because
10 -> n                   # 绑定
n -> out                  # 输出
n -> add(1) -> out        # 上一步结果插入下一个调用的第一个参数
42 -> ret                 # 返回
```

### 因果 `because`

```because
because n > 5
    "big" -> out
else
    "small" -> out

because n < 2 -> ret n    # 单行因果
```
loose 模式下 `if` / `when` 等价于 `because`，`otherwise` 等价于 `else`。

### 函数与变量

```because
fn add(a, b) -> a + b             # 表达式体，自动推导
fn fib(n: i64): i64 { ... }       # 显式标注
let x = 10
var y = 20
let p: ptr = alloc(64)
```

### 循环

```because
loop n > 0 ...
each i in 0..10 ...
each (let i = 0; i < 10; i = i + 1) { ... }
```

### 三种块写法（`set block auto` 时可混用）

```because
fn a() { ... }            # brace
fn b():                   # indent
    ...
fn c() do ... end         # words
```

### 编译期常量 `@`

```because
set port 8080
"listening on " + @port -> out     # 编译期替换，运行时零开销
```

---

## 三种模式：想要哪一层，就 set 哪一层

| | `easy` | `core` | `raw` |
|---|---|---|---|
| 定位 | 写项目玩，开发效率优先 | 平衡 | 够底层、榨性能 |
| 类型 | 全推导 | 推导 + 可标注 | 必须标注 |
| 关键字别名 | 全开 | 少量 | 无 |
| 块写法 | 三种随便混 | brace / indent | brace |
| 流向 `->` | 开 | 开 | 关（用 `=`） |
| 分配 | arena | arena | manual |
| 运行时检查 | 开 | 开 | 关 |
| 内联 C | 需 `set unsafe on` | 需 `set unsafe on` | 直接可用 |
| 生成的 C | 少量胶水 | 薄胶水 | 近乎 1:1 裸 C |

`mode` 可以**在文件中间再次 set**，后面的声明按新模式解析（见 `examples/modes.bc`）。

`raw` 模式可以直接内联 C，与 C ABI 零成本互通：

```because
set mode raw
c {
    static int64_t bc_mix(int64_t n) { /* 原生 C */ }
}
```

---

## 后端能力

```because
set mode easy
set port 8080

fn handle(req)
    because req_path(req) is "/"
        res_json(200, "{\"ok\":true}") -> ret
    else
        res_text(404, "not found") -> ret

fn main()
    serve(@port, handle)
```

编译器看到 `serve` 后会把 `handle` 的参数自动推导成 `BReq`、返回值推导成 `BRes`。
内置：`out len str int float alloc free read write now sleep serve req_path
req_method req_body res_text res_json arg argc panic assert sub pow`。

---

## 示例

| 文件 | 演示 |
|---|---|
| `examples/hello.bc` | 最小程序、流向、因果、range、@常量 |
| `examples/easy_http.bc` | easy 模式 HTTP 服务（JSON / 404） |
| `examples/core_math.bc` | core 模式显式类型、递归 fib |
| `examples/raw_speed.bc` | raw 模式、内联 C、手动内存、紧循环 |
| `examples/loose.bc` | 五种 set 写法、中文关键字别名、三种块风格 |
| `examples/modes.bc` | 文件中间切换模式 |
| `examples/features.bc` | v0.2 新语法与内置函数全家桶 |

跑测试：

```bash
python tests/run_tests.py             # 编译器回归（29 项）
python tests/check_editor.py          # 编辑器端到端：彩色诊断 / Tab 补全 / 主题
python tests/check_connection.py      # 同源 / file:// / 离线三种连接场景 + 恢复
```
两个浏览器测试需要先启动服务 `because.exe ui --no-open --port 7788`
（`check_editor.py` 也可把目标 URL 作为第一个参数传入），
以及带 `--headless --remote-debugging-port=9222` 的 Chrome。

---

## 编译流程与性能

```
.bc → 词法 → set 配置预扫描（模式时间线 / 别名 / 常量）→ AST → C → gcc -O{0..3} → 原生 exe
```

* 生成的是普通 C，由 GCC/Clang 做全部优化、寄存器分配、内联；
* easy 模式的推导、别名、`@` 常量全部在**编译期**消解，运行时不留额外分派开销；
* `set opt` 直接映射到 `-O`，`set check off` 去掉边界/除零检查，
  `set alloc manual` 去掉 arena 抽象；
* 生成物不依赖 Because 运行时环境，编译完的可执行文件可独立分发。

---

## 目录

```
because.exe         ★ 单文件自包含编译器 + 编辑器，可直接双击 / 命令行运行
build_exe.bat       重新打包 because.exe
editor/             ★ 前端外壳：index.html / style.css / app.js
because.py          编译器源码（词法/语法/诊断/C 生成/编辑器服务/驱动）
runtime/because.h   C ABI 头文件
runtime/because.c   运行时：arena、字符串、输出、文件、时间、HTTP
docs/SPEC.md        语言规范
examples/           .bc 示例源码
build/              已编译好、可双击运行的示例 EXE
tests/              测试
bin/                命令行包装
```
