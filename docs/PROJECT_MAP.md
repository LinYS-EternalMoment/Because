# 代码上下文压缩：项目地图

- 范围: `G:/code/Because` —— Because 语言编译器、原生 EXE、编辑器外壳与库系统
- 文件数: 117（索引覆盖，含 `.cache/`、`.build/` 生成物）/ 59（Git 跟踪）  语言: Python / C / JavaScript / CSS / HTML / JSON / Because(`.bc`)
- 压缩: 原始约 195,000 tokens（索引覆盖 780,656 字节 ÷ 4 估算 [推断]）→ 压缩后约 1,600 tokens（压缩比 ≈ 122x）
- 生成方式: `context-compressor` 技能对目录做 `--type code --extract`，只取 CODE INDEX 与签名，不读全文

## 整体结构

Because 是一门自研的底层语言，编译管线为 `.bc → 源码级预处理 → AST → C → GCC → 原生 exe`，无虚拟机、无解释层。`because.py`（约 192 KB，单文件）同时承担编译器前端、CLI、HTTP API 与编辑器静态服务；`runtime/because.h/.c` 是生成的 C 代码所链接的运行时；`editor/` 是浏览器端编辑器外壳；`libs/` 是 JSON 库系统；`tests/` 是分层回归套件；`because.exe` 为 PyInstaller `--onefile` 交付物（内置 `runtime/examples/editor/libs`）。当前版本 `0.8.0`。

## 模块职责

| 模块/文件 | 职责 | 关键导出 |
|-----------|------|----------|
| `because.py` | 预扫描 `set` 配置、库展开、塑形层、因果改写、词法/解析/代码生成、诊断、CLI、HTTP 服务 | `configure_limits`, `expand_libraries`, `apply_lib`, `config_json`, `source_shapes`, `apply_shape_rules`, `apply_shapes`, `add_shape`, `lex`, `Parser`, `Codegen`, `Diagnostic`, `die` |
| `runtime/because.h` | 运行时值类型与 C API 声明 | `BVal/BStr/BList/BMap/BBig`, `bc_init`, `bc_limits`, `bc_lit`, `bc_cat`, `bc_out_*`, `BcHandler` |
| `runtime/because.c` | arena 分配、字符串/容器/HTTP/异常、任意精度整数、上限与 reason 机制 | `bc_limits`, `bc_init`, `bc_raw_free`, `bc_arena_mark/reset`, `bc_big_*`, `bc_reason/bc_set_reason` |
| `editor/index.html` | 编辑器 DOM 骨架：工具栏、文件栏、多标签、分割布局、诊断面板、状态栏、命令面板、goto/Zen/提示浮层 | `#tabs-strip`, `#tip[data-slot=tooltip]`, `data-slot` 组件体系、lucide SVG sprite |
| `editor/app.js` | 编辑逻辑：API 连接、高亮/gutter/marks、Tab 补全、诊断、快照式 undo/redo、多标签与会话持久化、查找替换、大纲、片段、折叠、命令面板、运行历史 | `bindTips/showTip/hideTip`, `histPush/undo/redo/applyEdit`, `renderTabs/switchDoc/persistDocs`, `parseSymbols/renderOutline`, `computeFolds/toggleFold`, `viewShape` |
| `editor/style.css` | shadcn/ui 风格 + Tailwind HSL 令牌、金色主题、深浅色、无渐变契约 | `--text-*`, `data-slot` 样式, `.tip`, `fold-layer` |
| `libs/registry.json` + `libs/std/*.json` 等 | 官方库索引与库内容（`set/alias/const/macro/code/chead`、`op/rule/builtin/ctype/cast`） | `dialect/mathplus.json` 为塑形方言库 |
| `examples/*.bc` | 语言示例与回归输入 | `hello`, `core_math`, `bigint`, `because`, `pocoment`, `libs_demo`, `dialect_demo`, `lib_helpers` |
| `tests/*.py` | 分层回归：静态结构、编译运行、API、CDP 浏览器交互与截图 | `run_tests`, `check_libs`, `check_shape`, `check_ide`, `check_design`, `check_assoc`, `check_editor`, `check_gui`, `check_connection`, `_ide_interact`, `_ide_cdp_check` |
| `build_exe.bat`, `bin/*` | PyInstaller 打包脚本与 CLI 启动包装 | `--onefile --add-data` 绝对路径形式 |
| `docs/SPEC.md`, `README.md` | 语言规范（至 §2.25）与使用说明 | — |

## 公共 API（签名）

- `configure_limits(src="", overrides=None)`：扫描 `set` 配置，设置编译期上限（`bigint`, `opt`, `max*`, `lib*` 等）。
- `die(msg, line=0, col=0, hint="", code="", endcol=0, severity="error")`：抛出 `BcError`，生成 `BC1xx–BC5xx` 结构化诊断。
- `Diagnostic.as_dict()`：诊断序列化，供 `/api/*` 与前端彩色标注使用。
- `expand_libraries()` / `apply_lib()` / `config_json()`：`in::->` 库导入展开、`set` 配置导出（含 `shape` 方言段）。
- `apply_shapes()` / `add_shape()` / `apply_shape_rules()`：五层塑形（词法/语法/类型/代码生成/分发）与源码级 `rule` 改写。
- `void bc_init(int alloc_mode, int checks, size_t stack_size)`：初始化 arena（默认 64 MB）与 UTF-8 控制台。
- `void bc_limits(int64_t max_str, int64_t max_list, int64_t max_input, ...)`：设置字符串/列表/输入/http/path/try/arena 上限。
- HTTP：`/api/ping`、`/api/meta`、`/api/run`、`/api/compile`、`/api/diagnose`、`/api/complete`、`/api/libs`、`/api/lib`、`/api/config`、`/api/shape`。POST 体用 `code` 字段（不是 `src`）。

## 外部依赖

- `gcc`（MinGW-w64 / GCC）：把生成的 C 编译为原生 exe，支持 `-O0/-O1/-O2/-O3`。
- Python 标准库：`http.server`、`urllib`、`subprocess`、`argparse`、`dataclasses`、`ctypes`（Windows ANSI 着色）。
- PyInstaller：仅打包时使用，交付的 `because.exe` 免 Python 运行。
- Chrome DevTools Protocol（9222）：仅测试套件用于浏览器交互与截图核对。
- 无第三方 Python/JS 运行时依赖；前端无框架、无 CDN。

## 入口与数据流

- 入口: `because.py` CLI（`build` / `run` / `compile` / `ui` / `libs` / `config` / `shape` / `version`）与 `because.exe`。
- 数据流: `in::->` 库展开 → `set` 预扫描与 `configure_limits` → 宏展开 → 塑形规则/源码 `rule` 改写 → 因果预处理（`because/since/given/so/why`, `.*`）→ `lex()` → `Parser`（Pratt，动态 `PREC`）→ `Codegen`（含 `shaped_builtin`/`cast_template`/`ctype`）→ 生成 C → GCC → 原生 exe。
- UI 流: `because.exe ui` 启动 7788 端口静态服务与 `/api/*`；编辑器前端通过 `code` 字段提交编译/诊断/补全，前端自动探测端口。

## 值得注意的实现

- `BBig` 为带符号 base-1e9 limb 数组，任意精度整数；`set bigint` 可 `auto/off/on`。
- `try/catch` 使用 `setjmp/longjmp`，含 `try` 的函数在 `-O2/-O3` 下降优化以规避 UB。
- `set` 既是配置开关（`easy/core/raw` 模式、别名、常量、宏），也是 v0.7 起的语言塑形 DSL（`op/rule/builtin/ctype/cast`），支持单条与 JSON 批量、`sit` 别名。
- 编辑器用透明 `textarea` + 高亮层 + gutter + marks/fold-layer；undo/redo 自建 `HIST` 快照栈，因 `setRangeText` 会破坏原生 undo 栈。
- 会话用 `localStorage` 持久化多标签；CDP 后台标签的 `requestAnimationFrame` 节流会让视觉层刷新滞后，测试需清缓存/强制刷新。
- 极简主义 UI：统一 `#tip` + `data-tip` + `bindTips()` 触发式提示（hover 延迟 / mousedown 立即），移除常驻标注，可见提示字号 ≥ 12px，CSS 无渐变。

## 开放问题 / 技术债

- 极简主义 UI 改动为 `editor/app.js`、`editor/index.html`、`editor/style.css` 的工作区改动，需提交并与 `because.exe` 重新打包保持自洽。
- `because.exe`（约 9.52 MB）为二进制交付物且已被 Git 跟踪，每次前端改动都需重打包，否则仓库内 EXE 与源码不一致。
- `check_design` / `check_editor` / `check_gui` / `check_connection` 依赖 7788 服务与 CDP 9222，离线时会 SKIP 或失败；`check_gui` 偶发 CDP 截图超时。
