# FileScan 逐语言后端

`scan-language` 使用调用者提供的源码清单。每个输入必须存在于 `ROOT` 下，清单是绝对路径组成的 JSON 数组。JavaScript、TypeScript、TSX 可在同一清单提供同系列的跨语言依赖。对于 C 和 C++，`--language` 指定 `.h` 应按哪种语言解析。Python 继续通过 `scan --ast-only` 扫描项目。

```bash
filescan scan-language ROOT --language javascript --inputs inputs.json \
  --node /path/to/node --typescript /path/to/node_modules/typescript -o result

filescan search ROOT bump --nodes result_nodes.csv --edges result_edges.csv \
  --coverage result_coverage.json
```

## 工具与能力

| 语言 | 固定工具与入口 | 样例核验和边界 |
| --- | --- | --- |
| Python `.py` | Astroid `4.1.1`，`scan --ast-only` | 区分同名方法，验证包内导入、跨文件调用和继承。固定 Meta AST 的 Python 对照不足以接管默认入口。此入口扫描 `.py`。 |
| JavaScript `.js` `.mjs` `.cjs` | TypeScript Compiler API `5.9.3`，显式 Node 和 TypeScript 包路径 | ESM 与 CommonJS 的跨文件调用、导入位置、同名方法。动态回调可产生未解析诊断。可选 TypeScript Language Server 实测定义、文档符号和引用。 |
| TypeScript `.ts` `.mts` `.cts` | 同一 Compiler API，`--config` 可传项目内 `tsconfig.json` | `paths` 别名、类型导入及跨文件调用。LSP 可按相同接口选用，实际 LSP 回归以 JavaScript 样例执行。 |
| TSX `.tsx` | 同一 Compiler API 和项目设置 | 跨文件 JSX 组件静态引用，可与导入位置区分。 |
| C `.c` `.h` | libclang `18.1.1`，`--clang-arg=FLAG` 或 `--compile-commands DIR` | 头文件包含、宏使用、声明与定义、静态调用。依赖具体预处理和编译参数。 |
| C++ `.cc` `.cpp` `.cxx` `.h` `.hpp` | 同一 libclang，显式选择 C++，使用 GCC 风格编译数据库 | 测试头文件中两个重载与类外定义的绑定、继承及 `int` 重载的调用位置。重载可共享限定名，节点 ID、签名和位置区分各重载。 |
| Go `.go` | Go `1.26.8` 的 `go/parser`、`go/types`，`--go /path/to/go` | 测试本模块跨包调用与两个接收者的同名方法。按活动 GOOS、GOARCH 和默认构建约束选文件。清单需包含要分析的包文件，项目 `go.mod` 提供模块前缀。模块替换规则、用户自定义标签和未收录依赖的代码图尚未覆盖。 |
| Rust `.rs` | Tree-sitter `0.25.2`，Rust grammar `0.24.2`，可选 rust-analyzer `0.3.3154` | 已验同文件直接 `impl` 的方法归属、crate 根文件中的简单 `mod`，以及 LSP 补充的跨文件调用。复杂模块解析和宏保留诊断。 |
| Ruby `.rb` `.gemspec` | Tree-sitter `0.25.2`，Ruby grammar `0.23.1`，可选 Ruby LSP `0.26.11` | 已验模块内同名方法、`#` 实例方法、`.` 单例方法、字面量 `require_relative` 及跨文件常量接收者调用。动态接收者、未知常量调用和继承保留诊断。 |

安装所需的 Python 后端可用 `python -m pip install '.[clang,rust,ruby]'`。Node、TypeScript 和 Go 使用命令行传入的本地工具。C/C++ 可重复传入 `--clang-arg`，或在 `--compile-commands` 目录提供 `compile_commands.json`。数据库中同一翻译单元需要一个明确的命令条目，缺项或多项都会记录在覆盖回执。[Clang 编译数据库规范](https://clang.llvm.org/docs/JSONCompilationDatabase.html)

JavaScript、TypeScript、TSX、Rust 和 Ruby 可用 `--lsp-config PATH` 指定本地 stdio 语言服务器。配置文件中的 `command` 为参数数组，`initializationOptions` 可选。以下用 TypeScript Language Server `5.1.3` 和 `tsserver` `5.9.3` 作为实测组合。 [LSP 3.17](https://microsoft.github.io/language-server-protocol/specifications/lsp/3.17/specification/) · [TypeScript Language Server](https://github.com/typescript-language-server/typescript-language-server)

```json
{
  "command": ["/path/to/node", "/path/to/typescript-language-server/lib/cli.mjs", "--stdio"],
  "initializationOptions": {"tsserver": {"path": "/path/to/typescript/lib/tsserver.js"}}
}
```

Rust 样例自带 `rust-project.json`，使用 standalone 版 `rust-analyzer` 可复验，JSON 配置可用 `{"command":["/path/to/rust-analyzer"], "initializationOptions":{"checkOnSave":false,"cargo":{"sysroot":null},"procMacro":{"enable":false}}}`。该样例仅使用本地模块，无需工具链或依赖下载。 [rust-analyzer 固定发布](https://github.com/rust-lang/rust-analyzer/releases/tag/2026-12-14)

Ruby 实测使用 Ruby `3.4.13` 与 `ruby-lsp` `0.26.11`，JSON 配置可用 `{"command":["/path/to/ruby-lsp"]}`，Windows 可在参数数组中提供 `ruby.exe` 和 CLI 脚本。Ruby LSP 按项目使用本机的 Ruby、gems 和 Bundler 设置。 [Ruby LSP gem](https://rubygems.org/gems/ruby-lsp/versions/0.26.11)

启用 LSP 后，FileScan 从 AST 确定调用位置，用 `textDocument/definition` 核实目标。只有唯一匹配到清单内的函数或方法时才补出 `calls`。编译器与 LSP 的冲突记录在回执，表中使用编译器绑定。客户端等 rust-analyzer 和 Ruby LSP 报告索引完成再查询。Ruby 只补显式常量接收者且与单例方法所属常量一致的调用，以过滤服务器按方法名回退的候选。

## 产物与复验

- `*_nodes.csv` 和 `*_edges.csv` 使用 FileScan 表结构。行号从 1 开始，附加列给出从 0 开始的 UTF-8 字节位置。带位置的关系只在匹配到实际源码位置时由 `search` 使用。
- `*_coverage.json` 记录显式输入、对应表、后端版本和诊断。退出码 `0` 表示入清单文件均有分析结果，`3` 表示部分有结果，`2` 表示没有可查询的图。进程或配置错误返回 `1`。调用目标的完整性以诊断和具体边为依据。
- 独立命令每次重新扫描清单。文件新增时更新清单，改名或删除时同步替换路径。可选 LSP 会话只在本次命令内运行，复验脚本另外测试同一 LSP 会话的 `didChange`。

```bash
python examples/language_backends/verify.py \
  --node /path/to/node --typescript /path/to/node_modules/typescript \
  --go /path/to/go --meta-ast /path/to/pinned/meta-ast \
  --lsp-config /path/to/typescript-lsp.json \
  --rust-lsp-config /path/to/rust-lsp.json --ruby-lsp-config /path/to/ruby-lsp.json \
  --output /path/to/results
```

复验脚本将样例复制到新的输出子目录，用固定 Meta AST `0.7.1` 和各语言后端分析同一份源码。它保留命令输出、表格和 `verification.json`，验证实际搜索、修改源码后的位置、新增与删除文件以及重复全量刷新。三个 LSP 参数均可独立启用，分别验证定义、引用结果、文档符号和增量 `didChange`。 [固定 Meta AST 源码](https://github.com/metacall/meta-ast/tree/b8a8f9e7e55d7a076210f907adf1a96171b7738f) · [FileScan Issue #2](https://github.com/DreamSoul-AI/filescan/issues/2)

## 同源样例结果

以下结果记录于 Windows x64，使用 Python 3.13、Node 24.20 和上表中的固定后端。九种语言均通过修改、新增、删除及重复全量刷新验证。三种实测语言服务器均通过跨文件引用、文档符号和增量 `didChange`，内存中的改动未写入样例。

| 样例 | FileScan 语言入口实际查询 | 固定 Meta AST 实际查询 |
| --- | --- | --- |
| Python `bump` | 定义、调用 | 定义、引用 |
| JavaScript `bump` | ESM 和 CommonJS 均有调用，另有 ESM 导入。注释保持未知 | 两处引用 |
| TypeScript `bump` | 路径别名导入及跨文件调用 | 定义，别名导入未解析 |
| TSX `Badge` | 导入及 JSX 组件引用 | 定义，使用位置未知 |
| C `bump` | 声明、定义、调用 | 声明、定义、引用 |
| C++ `run` | 两组声明和定义，调用绑定到 `int` 重载 | 声明、定义、引用 |
| Go `Bump` | 定义及跨包调用 | 定义，调用位置未知 |
| Rust `run`、`bump` | 两个 `run` 有各自归属。启用 LSP 后查询 `bump` 得到跨文件调用 | 可查询两个 `run` 定义，文件层级归属 |
| Ruby `run`、`bump` | 两个 `run` 有各自归属。启用 LSP 后 `Helper.bump` 标为调用，动态接收者及 `Missing.bump` 的两处命中保持未知 | 可查询两个 `run` 定义，文件层级归属 |
