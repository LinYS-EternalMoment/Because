# Because

> 一门后端语言。代码描述「因为」，不描述「步骤」。
> 编译成 C，再由本地 C 编译器生成**原生机器码**——没有虚拟机，没有解释器。

版本 0.8.0 · 目录 `G:\code\Because`

---

## 直接运行的 EXE（不需要 Python）

**`G:\code\Because\because.exe`** 是单文件自包含的编译器（约 8 MB）。它内置了
`runtime/` 的 C 源码、`examples/` 的示例和 `libs/` 的官方库，可以拷到任意目录单独使用。

* **双击它** → 控制台只留一行地址，自动打开浏览器里的 Because 编辑器；
* **命令行**：
  ```bat
  because.exe                          :: 打开编辑器（默认）
  because.exe ui --port 7788           :: 指定端口；--no-open 不自动开浏览器
  because.exe run hello.bc
  because.exe build app.bc --set opt=3
  because.exe menu                     :: 无浏览器的极简文本菜单
  because.exe libs                     :: 列出官方 JSON 库
  because.exe lib std/math             :: 查看某个库
  because.exe config app.bc -o cfg.json:: 导出有效配置为 JSON
  ```

## v0.7 新增：塑形层——`set` 定义语言本身

C++ 强在可塑性。v0.7 把 `set` 从配置开关升级成**语言塑形 DSL**：在词法/语法/类型/生成/分发五层改写语言本身。详见 `docs/SPEC.md` §2.24。

```because
set op "<+>" 11 "(($1) + ($2) + 1)"       :: 自定义运算符（符号 优先级 C模板）
set rule "hi $1" "\"hello \" + $1"        :: 自定义语句形态（源码改写，行号不变）
set builtin "avg($x,$y)" "(($x+$y)/2)"    :: 自定义内置函数
set ctype "myint" "int64_t"               :: 自定义类型名
set cast "BStr>num" "2"                   :: 自定义类型转换（数值上下文触发）
```

全部支持 `set {json}` 批量与 `sit` 别名；库 JSON 也能带 `op`/`rule`/`builtin`/`ctype`/`cast` 键——
一份方言库让 `in::->` 之后的代码用完全不同的写法。
`because config <file>` 导出的 `shape` 段可被 `in::->` 再导入，**方言即数据**；
`because shape <file>` 查看某份代码生效的塑形规则，编辑器 `/api/shape` 同款。
源码里的 `set` 塑形优先于库。 `$1`/`$2` 或 `$lhs`/`$rhs`、`$lhs_type` 在模板里替换实参/类型。

示例：`examples/dialect_demo.bc`（自定义运算符 + 内置 + 规则改写）。

## v0.6 新增：JSON 库系统 `in::->`（配置即库）

详见 `docs/SPEC.md` §2.23。库就是 JSON；`set` 本质也是 JSON，所以任何配置 JSON 都能当库导入。

```because
in::-> "std/math"                       :: 官方库
in::-> "my-lib.json"                    :: 本地库（源码同目录 / set libpath）
in::-> "https://host/lib.json"          :: 网络库（set libnet on）
in::-> github:owner/repo/lib.json       :: GitHub 简写
in::-> set "presets/fast"               :: 只导入配置
set {"mode":"core", "opt":3, "bigint":"auto"}   :: 对象批量 set
set alias {"函数":"fn"}                 :: 别名 / const / macro 都能批量
```

库可含 `set`/`alias`/`const`/`macro`/`code`/`chead`/`deps`/`provides`；
相对 `deps` 继承父库来源（网络库取同级 URL）。`because config` 导出的 JSON
可被 `in::->` 原样导入，配置闭环。相关 `set`：`libpath` `libnet` `libcache`
`libtimeout` `libmax` `libdepth`；诊断 BC501–BC506。

自带 9 个库：`std/{base,math,strings,collections,http,zh}`、
`presets/{fast,safe}`、`third/template`（第三方库模板）。

## v0.5 新增：让名字成立（因果语法）+ `set pocoment` 简写模式

详见 `docs/SPEC.md` §2.21–2.22，示例 `examples/because.bc`、`examples/pocoment.bc`。

* **因果语法家族**：原因词 `because since given seeing cuz becauseof unless`、
  结果词 `so therefore hence thus consequently`、箭头 `->` / `=>`，
  三种语序都能写：
  ```because
  because score >= 60 so "pass" -> out      # 因为…所以…
  "postfix" -> out because score >= 60      # 倒装：先结果后原因
  so "chain" -> out                         # 因果链：自动承接最近原因
  ```
  `:: "理由"` 给分支注明理由，只在条件真正成立时写入运行时理由寄存器；
  `why` / `why()` / `reason()` 回答「刚刚为什么走这个分支」。新增 2 个内置，共 72 个。
* **简写模式**：写 `set pocoment`（无值即 `on`；`set pocoment 简写模式` 同义，也可 `auto` / `off`）后，
  只写标志性语句就会从上下文自动关联成完整语句，不用写全：
  ```because
  set pocoment
  fn main() {
      let x = 7
      because x > 0 so "positive" -> out .*
      bec.*                 # 前缀自动关联成 because
      so                    # 承接最近原因
      why                   # 输出最近成立的理由
      .*                    # 同上：重复上一条完整语句
  }
  ```
  行尾 `.*` 是显式的关联通配符（任何模式下都有效），可由任意标志性前缀或
  「原因写全、结果省略」触发；关联槽包括最近原因、结果、值、入口与上一条语句。
  一行源码恒改写为一行，诊断行号不变，最终仍是普通 C `if` 链，无运行时开销。
* **Tab 自动补全跟上**：`/api/complete` 优先给出 `assoc` 整行关联候选（Tab 接受即整行替换），
  其后照常给出关键字、因果词、内置、类型、别名、`@常量`；`set` 行有 `pocoment` 配置与取值。
  `/api/expand` 可把整份简写源码还原成完整 Because，命令面板「展开 pocoment 关联」或
  `Ctrl+Shift+E` 一键执行。

## v0.2 新增：更快 + 更多语法

**编译提速（约 6 倍热构建）**：`runtime/because.c` 与用户代码无关，过去每次都要重编
（编辑器里点一次「运行」约 1.3–2.3s）。现在按源码/编译器/参数哈希预编译成 `.o` 缓存到
`.cache/0.5.0/`，之后只编译生成的 C + 链接，**热构建约 0.3s**。
`set cache off` 可关闭；缓存目录自动选纯 ASCII 路径（MinGW 写不了中文 `-o` 路径）。
编辑器 `api_run` 也复用已生成的 C，避免前端重复跑一遍。

**新语法**（详见 `docs/SPEC.md` §2.9–2.11，示例 `examples/features.bc`）：
* `match x { 1 -> ..., "a" -> ..., _ -> ... }` — 只求值一次的 C if/else 链；
* `type Point { x: i64, y: f64 }` + `Point(3, 4)` 构造器 — 直接是 `typedef struct` 与 C 复合字面量；
* `unless` / `until` / `repeat n as i` — 反义条件与计数循环；
* loose 别名 `switch` = `match`、`struct` = `type`。

**新内置函数**：`abs min max clamp sqrt rand seed`、`upper lower trim rep replace find starts ends`、
`split join push`、`env exit` 等，共 44 个内置函数（原 24 个）。Tab 补全与语法高亮会自动跟上。

## v0.4 新增：任意精度整数 + 所有上限都写进代码

详见 `docs/SPEC.md` §2.20，示例 `examples/bigint.bc`。

* **整数不再有 64 位天花板**：超 `int64` 的字面量、`2 ** 200` 这类常量折叠溢出、
  以及大数参与的整条表达式链，自动切换到 `BBig`（base-1e9 limb 数组）高精度实现；
  `big("...")`、`hex/bin/pow/abs/min/max/clamp/fmt`、列表与 map 都能装大数。
  `set bigint on` 让**所有整数**都不溢出；`off` 恢复纯原生快路径；默认 `auto`。
* **隐藏上限全部取消或提到极高，并变成 `set` 键**：`stack maxarena maxstr maxlist
  maxinput maxhttp maxpath maxtry imports stmts timeout complete ports`。
  例如 `rep()` 不再截断在 100 万字符、`range()` 不再截断在 100 万项、
  `input()` 不限 4 KiB、HTTP 请求按 Content-Length 读完整、`try` 嵌套不再限 32 层、
  路径/environment/system 缓冲区不再是 1024 字节、编辑器运行超时从 8 秒提到 120 秒。
* C 运行时新增 `bc_limits(...)`，由生成的 `main()` 把源码里的 `set` 值传下去；
  所有设置依旧只在代码区域，没有任何编辑器配置或工程文件。

## v0.3 新增：把语言的体量铺开

详见 `docs/SPEC.md` §2.12–2.19，全家桶示例 `examples/more_syntax.bc` 一次跑通全部写法。

**字面量**：`0b1010` `0o17` `1_000_000`、`'A'` 字符字面量、`` `raw\n` `` 原始字符串、
`f"n={n}"` 插值字符串、`\x42` `\u4F60` 转义、`{...}` 映射字面量。

**表达式**：三元 `c ? a : b`、`a ?? b` 空合并、`x in 容器` 成员判断、
`&= |= ^= <<= >>=` 位运算赋值、索引与切片 `s[i]` `s[a:b]` `s[:b]` `s[a:]`、
字符串关系比较、**方法式调用** `s.trim().upper()`（UFCS，任何函数都能当方法用）、
**列表推导式** `[str(i) for i in 0..4 because i % 2 is 0]`、**函数值** `let f = fn(v) -> v * 3`。

**声明与控制流**：`enum` 枚举（映射到真实 C enum）、`type Name = i64` 类型别名、
`global` / 顶层 `let` 全局变量、`use "lib.bc"` 模块导入、`do { } until cond` 后测试循环、
`try { } catch e { }` 与 `throw(msg)`（基于 setjmp/longjmp）、`pass` 空语句、
`each i, v in list` 带索引迭代、`each ch in "abc"` 字符串迭代、`0..=5` 闭区间。

**容器与标准库**：带标签的动态值 `BVal` 让混合类型列表、映射值、格式化、`out(容器元素)` 都能工作；
新增 `chr ord hex bin rev count lpad rpad fmt input system`、`at first last pop sum sort range keys`、
`get iget put has` 等，内置函数达 **69 个**。方法式调用、Tab 补全与高亮自动覆盖新词。

## v0.8 新增：IDE 级编辑器（可塑性之外的开发效率）

对照 VS Code / JetBrains / Sublime 的习惯，把编辑器从「代码查看器」升级成真正的开发工作台。详见 `tests/check_ide.py`（46 项）与 `tests/_ide_interact.py`（CDP 交互）。

| 能力 | 用法 | 说明 |
|---|---|---|
| **可靠撤销/重做** | `Ctrl+Z` / `Ctrl+Shift+Z`(`Ctrl+Y`) | 自建历史栈，覆盖输入、补全、自动配对、片段、查找替换等所有编辑入口（原生 textarea 的 undo 会被 `setRangeText` 破坏） |
| **多标签工作区** | `Ctrl+N` 新建、`Ctrl+W` 关闭、`Ctrl+Tab` 切换 | 每个标签独立内容/光标/滚动/脏标记；支持多文件拖放；会话存 localStorage，刷新后恢复 |
| **转到行** | `Ctrl+G` | 输入 `行号` 或 `行:列` 直接跳转 |
| **查找替换** | `Ctrl+H` | 查找 + 替换 + 全部替换，可切换区分大小写 |
| **符号大纲** | `Ctrl+Shift+O` 或「大纲」标签 | 解析 `fn`/`type`/`set define`/`set const {...}`，点击跳转；命令面板输入 `@名字` 快速跳符号 |
| **代码片段** | 行首输入 `fn`/`main`/`for`/`if`/`set`/`out` 后按 `Tab` | 展开成模板，光标落在第一个占位符 |
| **选择下一个相同词** | `Ctrl+Shift+D` | 跳转到光标词的下一处出现 |
| **面包屑** | 顶栏 | 显示 `工作区 / 文件 / 当前符号`，随光标更新 |
| **当前词高亮** | 光标停在标识符上 | 高亮全文相同出现（查找条打开时让位） |
| **代码折叠** | gutter 的 `▾`/`▸` | 折叠/展开 `{}` 块，行号不变 |
| **专注模式** | `F11` | 隐藏除编辑区外的所有 UI |

命令面板（`Ctrl+K`）现有 30 条命令，含上述全部新能力；「运行历史」可回看最近 30 次编译运行记录。设计系统（金色令牌、无渐变、data-slot）保持不变。

## 编辑器外壳（前端 HTML/CSS/JS）
`editor/` 是用前端语言写的外壳，`because.exe` 内置一个本地服务（`127.0.0.1:7788`）供它调用编译器：
* 语法高亮、行号、深浅主题切换、示例下拉；
* **IDE 式布局**：品牌顶栏 + 文件标签 + 可拖拽分割条（双击重置）+ 可收起右侧面板；
  当前行高亮、缩进参考线、括号配对高亮、字号缩放（`Ctrl+=` / `Ctrl+-` / `Ctrl+滚轮`）；
* **命令面板**（`Ctrl+K` 或 `?`）：30 条常用命令（含「展开 pocoment 关联」「查看语言形状」「转到行」「符号大纲」等），可搜索、↑↓ 选择、Enter 执行；输入 `@名字` 跳符号；
  **查找条**（`Ctrl+F`）与**替换**（`Ctrl+H`）：匹配计数、上下跳转、文本高亮、单个/全部替换、区分大小写；
* 输出面板带欢迎/快捷键空态、运行时 loading 态与耗时；「生成的 C」带行号、语法着色与一键复制；
  「问题」面板支持按全部/错误/警告过滤；操作结果用 Toast 轻提示；
* 编辑快捷键：Enter 自动缩进、Tab/Shift+Tab 多行缩进、括号引号自动配对、`Ctrl+/` 注释、
  `Ctrl+D` 复制行、`Alt+↑/↓` 移动行、`Ctrl+S` 保存 .bc、`Ctrl+O` 或直接拖入文件打开；
* **Tab 自动补全**（Ctrl+Space 亦可）：关键字、因果词、内置函数、类型、`set` 配置项及其取值、用户自定义别名、`@常量`、源码里的名字；`set` 行上会出现专门的设置候选；简写模式下优先给出 `.*` / 标志性语句的**整行关联候选**，Tab 接受即整行替换；
* **实时彩色报错**：输入后自动检查，错误行号/行背景变红，警告黄、提示蓝；「问题」面板给出错误码（BC101…）、严重级别、位置、代码框与 `^` 指示、修复提示，点击可跳转；
* 「生成的 C」标签直接展示编译产物，`Ctrl+Enter` 运行、`F7` 检查。

### 设计系统：shadcn/ui 组件 + Tailwind 令牌

`editor/style.css` 用 shadcn/ui 的 HSL 三元组令牌（`--background / --foreground / --card / --popover / --primary / --muted / --accent / --border / --input / --ring / --radius` 等）加 Tailwind 风格尺度（`--spacing`、`--text-*`、`--radius-*`、`--font-*`）搭出组件层；HTML 用 `data-slot` 标注 Button / Badge / Card / Tabs / Input / Select / Separator / Command / Popover / Toast / Alert / ScrollArea，离线可用，不依赖 CDN 或构建工具。

| 设计项 | 具体约定 |
|---|---|
| 色板 | 品牌金色（深色 `42 88% 56%`、浅色 `36 82% 36%`）+ 低饱和暖中性底色；语义色仅用于诊断 |
| 主题 | 沿用当前深色 / 浅色模式，两套都是金 + 中性，切换时只换令牌 |
| 布局 | 全屏非对称分栏（编辑器 64% / 面板 36%），1px 硬分隔线，不用阴影分层 |
| 图标 | 内嵌 29 个 lucide symbol，`<use href="#i-...">` 引用，无 emoji、无字符图标 |
| 字体 | UI：Inter / Segoe UI + PingFang SC / Microsoft YaHei；代码：JetBrains Mono / Cascadia Code + 中文等宽回退 |
| 克制 | 无渐变背景、无 backdrop blur、无发光；圆角 ≤ 6px，只在按钮、卡片、弹层等必要处使用 |

缩进参考线用 mask 平铺的 1px 纯色竖线实现（不是渐变）；`python tests/check_design.py` 会静态 + 浏览器实测上述约定。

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
v0.5 起原因词（`since given seeing cuz becauseof`）、结果词
（`so therefore hence thus`）、后缀倒装、因果链 `so ...`、`:: "理由"` 注解与
`why` 自省都是语言的一部分，详见 §2.21 与 `examples/because.bc`。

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
| `examples/more_syntax.bc` | v0.3 全部新写法一次跑通 |
| `examples/bigint.bc` | v0.4 任意精度与极高上限 |
| `examples/because.bc` | v0.5 因果语法家族：原因词、结果词、倒装、理由注解、自省 |
| `examples/pocoment.bc` | v0.5 简写模式：标志性语句与 `.*` 自动关联 |
| `examples/libs_demo.bc` | v0.6 用 `in::->` 导入官方库的平方/阶乘/字符串工具 |
| `examples/dialect_demo.bc` | v0.7 塑形层：自定义运算符/内置/语句形态/类型 |
| `examples/lib_helpers.bc` | 被 `use` 导入的示例模块 |

跑测试：

```bash
python tests/run_tests.py             # 编译器回归（44 项，含大整数/上限/因果/简写）
python tests/check_assoc.py           # 因果语法 + pocoment 关联专项（44 项 + 接口）
python tests/check_editor.py          # 编辑器端到端：彩色诊断 / Tab 补全 / 主题
python tests/check_connection.py      # 同源 / file:// / 离线三种连接场景 + 恢复
python tests/check_gui.py             # GUI：命令面板 / 查找 / 缩放 / 分割 / 面板 / C 视图
python tests/check_design.py          # 设计系统：令牌 / 金色 / lucide / 字体 / 无渐变 + 明暗截图
```
四个浏览器测试需要先启动服务 `because.exe ui --no-open --port 7788`
（`check_editor.py` 也可把目标 URL 作为第一个参数传入），
以及带 `--headless --remote-debugging-port=9222` 的 Chrome。

---

## 编译流程与性能

```
.bc → use 展开 + 因果/pocoment 关联改写（行号不变）→ 词法 → set 配置预扫描（模式时间线 / 别名 / 常量）→ AST → C → gcc -O{0..3} → 原生 exe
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
runtime/because.c   运行时：arena、字符串、任意精度整数、输出、文件、时间、HTTP
docs/SPEC.md        语言规范
libs/               ★ 官方 JSON 库（std/ presets/ third/ registry.json）
examples/           .bc 示例源码
build/              已编译好、可双击运行的示例 EXE
tests/              测试
bin/                命令行包装
```
