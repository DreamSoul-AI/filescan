# filescan

[English](README.md)

**filescan** 把目录结构和代码结构导出为可查询的节点表和边表。当前用法包括：

* **扫描目录结构**。用 `filescan scan` 列出文件和目录及其从属关系。
* **扫描 Python 源码**。用 `filescan scan --ast` 调用内置 Astroid 解析器。
* **用 Meta AST 从源码扫描多语言项目**。用 [`filescan capture-meta-ast`](#用-meta-ast-扫描源码) 启动固定版本的 Meta AST，直接从源码生成图、节点表、关系表和覆盖回执。手头已有图时，可用 [`filescan import-meta-ast`](#导入-meta-ast-图) 导入。

不同于传统的嵌套树结构，`filescan` 生成的是稳定的 **节点 + 边 列表**，使输出结果：

* 易于查询
* 适用于 CSV / SQL / Pandas 等数据处理流程
* 更高效地用于 LLM 输入
* 适合图分析和代码理解

文件系统和代码结构共用节点表和边表的输出形式。

---

## 为什么使用扁平图结构？

传统树结构：

* 层级嵌套深
* 冗长
* 难以筛选
* 不适合大规模处理
* 在 LLM 中 token 消耗高

`filescan` 使用扁平图模型：

```text
nodes.csv
edges.csv
```

关系通过 ID 显式表示，而不是嵌套结构。

优势：

* 机器友好
* 易查询
* Token 高效
* 天然适合 AI 工作流

---

## 功能特性

### 📁 文件系统扫描

* 递归遍历目录
* 稳定、确定性的输出顺序
* 显式父子关系边
* 支持 `.gitignore` 风格过滤
* CSV / JSON 导出
* 稳定的数值 ID

---

### 🧠 Python AST 扫描

* 模块检测
* 类检测
* 函数与方法检测
* 支持嵌套定义
* 函数签名提取（尽力而为）
* 文档字符串首行提取
* 跨文件语义关系：

  * `contains`（包含）
  * `imports`（导入）
  * `calls`（调用）
  * `inherits`（继承）
  * `references`（引用）

---

### Meta AST 多语言扫描

* 从源码运行固定版本的 Meta AST，并将本轮生成的图转换成 FileScan 的节点表和关系表。
* 保存同轮源码和图的核验依据，搜索时可读取覆盖回执。

### ⚙ 通用特性

* 统一的图结构 schema
* 文件系统与 AST 扫描 API 一致
* 支持 CLI 和库调用
* 专为自动化与 AI 工作流设计

---

## 安装

```bash
pip install filescan
```

开发模式安装：

```bash
pip install -e .
```

---

## 快速开始（CLI）

### 文件系统扫描（默认）

扫描当前目录：

```bash
filescan scan .
```

扫描指定目录：

```bash
filescan scan ./data
```

导出为 JSON：

```bash
```

指定输出路径：

```bash
filescan scan ./data -o out/tree
```

输出结果：

```text
out/
├── tree_nodes.csv
└── tree_edges.csv
```

---

### Python AST 扫描

扫描 Python 源码：

```bash
filescan scan ./src --ast
```

导出为 JSON：

```bash
```

指定输出路径：

```bash
filescan scan ./src --ast -o out/symbols
```

Mermaid UML 导出：

```bash
filescan uml ./src -o out/uml.md
```

输出结果：

```text
out/
├── symbols_nodes.csv
└── symbols_edges.csv
```

### 用 Meta AST 扫描源码

使用包含 `capture-meta-ast` 的 FileScan 源码检出或构建包，并准备与固定 SHA-256 匹配的 **Meta AST 0.7.1** 可执行文件。

将 `ROOT` 换成待扫描的源码根目录。Meta AST 扫描这个目录。`inputs.json` 是用于产表和核验的源码清单，填写该目录下源文件的绝对路径，涵盖图中涉及的文件。以下以一个包含 C 标头的目录为例。

```json
["/absolute/path/to/project/src/example.h"]
```

将示例路径和 `--executable` 换成实际路径。从源码扫描、产图、导入和生成表由这一条命令完成。

```bash
filescan capture-meta-ast ROOT --inputs inputs.json --executable /path/to/approved/meta-ast -o result --timeout 15
```

命令会在独立的运行目录保存 `graph.json` 和 `run-evidence.json`。有可用数据时，输出 `result_nodes.csv`、`result_edges.csv`、`result.json` 和 `result_coverage.json`，可立即查询。将 `ordinary` 换成要查的符号。

```bash
filescan search ROOT ordinary --nodes result_nodes.csv --edges result_edges.csv --coverage result_coverage.json
```

可用语言和关系范围见 [覆盖结果与语言范围](#覆盖结果与语言范围)。

### 导入 Meta AST 图

已有 [Meta AST schema-v2 图](https://github.com/metacall/meta-ast/tree/b8a8f9e7e55d7a076210f907adf1a96171b7738f) 及对应源码时，可以直接导入。使用已包含这些命令的源码检出或该版本构建的 wheel。旧 PyPI 版本可能没有这些命令。

在保存图和清单的目录执行。将 `ROOT` 换成源码根目录，`inputs.json` 填写该目录下所需源码文件的绝对路径组成的 JSON 数组，两个输入文件名按实际调整。

```bash
filescan import-meta-ast ROOT --inputs inputs.json --graph saved-graph.json -o result
```

有可用数据时，命令会写出节点 CSV、关系 CSV、图 JSON 和覆盖回执。没有同轮证据的旧图即使产表，也会显示 `UNVERIFIED` 并返回退出码 `3`。仍可查询这些表，搜索会提示源码版本未核实。

```bash
filescan search ROOT ordinary --nodes result_nodes.csv --edges result_edges.csv --coverage result_coverage.json
```

把 `ordinary` 换成要查的符号。多个图、同轮证据和语言覆盖见 [Meta AST 导入参考](#meta-ast-导入参考)。

### 用语言后端扫描源码

`filescan scan-language ROOT --language LANGUAGE --inputs inputs.json -o result` 接受显式清单，产出可以直接交给 `filescan search` 的节点表、关系表和覆盖回执。JavaScript、TypeScript、TSX、C、C++、Go、Rust 和 Ruby 可按语言运行。Python 使用已有的 `filescan scan ROOT --ast-only`。

工具版本、编译参数、可选 LSP、逐语言样例和复验命令见 [语言后端与验收](examples/language_backends/README.md)。

---

## 忽略规则（`.fscanignore`）

`filescan` 使用 `pathspec` 支持 **gitignore 风格规则**。

### 规则解析顺序：

1. 如果指定 `--ignore-file`，优先使用
2. 当前工作目录下的 `./.fscanignore`
3. 内置默认忽略规则

忽略规则适用于：

* 文件系统扫描
* AST 扫描（被忽略的 Python 文件不会被解析）

### 示例 `.fscanignore`

```gitignore
.git/
.idea/
build/
dist/
__pycache__/
*.pyc
```

---

## 输出格式

两种扫描都会生成：

* `*_nodes.csv`
* `*_edges.csv`
* 可选 JSON

CSV 文件中包含 schema 元数据注释。

---

## 文件系统图 Schema

### 节点（Nodes）

| 字段     | 描述                    |
| ------ | --------------------- |
| `id`   | 唯一整数 ID               |
| `type` | `'d'` = 目录，`'f'` = 文件 |
| `name` | 文件或目录名称               |
| `size` | 文件大小（目录为 `null`）      |

### 边（Edges）

| 字段         | 描述             |
| ---------- | -------------- |
| `id`       | 唯一边 ID         |
| `source`   | 父节点 ID         |
| `target`   | 子节点 ID         |
| `relation` | 固定为 `contains` |

---

## Python AST 图 Schema

### 节点（Nodes）

| 字段               | 描述                                      |
| ---------------- | --------------------------------------- |
| `id`             | 唯一符号 ID                                 |
| `kind`           | `module`, `class`, `function`, `method` |
| `name`           | 符号名称                                    |
| `qualified_name` | 完整限定名                                   |
| `module_path`    | 相对于扫描根目录的文件路径                           |
| `lineno`         | 起始行号（1-based）                           |
| `end_lineno`     | 结束行号                                    |
| `signature`      | 函数签名                                    |
| `doc`            | 文档字符串首行                                 |

### 边（Edges）

| 关系           | 含义       |
| ------------ | -------- |
| `contains`   | 父符号包含子符号 |
| `imports`    | 模块导入符号   |
| `calls`      | 函数调用符号   |
| `inherits`   | 类继承关系    |
| `references` | 符号引用关系   |

---

## Meta AST 导入参考

导入保留图中的符号类别、源码范围和已支持的关系。FileScan 不会自动安装或下载解析器、语法包和可执行程序。`filescan scan --ast` 仍使用内置的 Python 扫描器。

原生 `reference` 投影为 `references`。已知的 data 节点、flow 边及外部依赖导入会从源码表中省略，回执会记录数量和未解析的外部依赖。未知关系仍会被拒绝。

- 有多个已保存图时重复传入 `--graph`。图包含清单外的源码会被拒绝。覆盖结果以清单为准，文本搜索仍可能命中 `ROOT` 下的其他文件。
- 使用 `search --coverage` 时，FileScan 会对照回执检查根目录、当前源码字节和两张表。省略该参数时沿用原搜索行为。

### 同轮源码证据

已有原生运行记录包含执行前后的源码哈希、图哈希和固定程序身份时，传入 `--run-evidence RECORD`。缺少原始证据的旧图保留为未核实。

从源码重新采集时，按[用 Meta AST 扫描源码](#用-meta-ast-扫描源码)执行。程序异常退出、超时、输出无效或源码变化时会留下失败记录。

### 覆盖结果与语言范围

| **结果** | **含义** |
| --- | --- |
| `COMPLETE` | 清单全部纳入，同轮源码和图的证据匹配 |
| `PARTIAL` | 部分输入跳过或未知，保留可用表 |
| `UNVERIFIED` | 图对应的源码版本未核实，搜索旧表会显示提示 |
| `UNSUPPORTED_INPUTS` | 清单没有受支持的输入，未生成已分析的表 |

导入和采集的退出码为 `0` 完整、`3` 部分或未核实但有表、`2` 无已分析的表、`1` 被拒或执行失败。COMPLETE 只说明输入和来源证据通过核对，符号和关系仍可能有缺漏。搜索成功仅说明查询已执行。

固定后端列出 Python、JavaScript、TypeScript、TSX、C、C++、Rust、Go、Ruby。已对一个 C 标头验证原生采集和搜索，并对已保存的 C/C++ 图验证声明与定义的导入和搜索。其余所列语言尚无本轮端到端验收依据。该后端不支持 C#、F# 和 VB.NET。

适配器接收 `file`、`symbol` 节点和 `ownership`、`import` 关系，拒绝其他图类型。混合项目中不支持的文件会单独报告，其文本命中不带语义标签。

---

## 库方式使用

### 文件系统扫描

```python
from filescan import GraphBuilder

builder = GraphBuilder()
builder.build(roots=["data"], include_filesystem=True, include_ast=False)
builder.export_filesystem("out/tree")
```

---

### Python AST 扫描

```python
from filescan import GraphBuilder

builder = GraphBuilder()
builder.build(
    roots=["src"],
    include_filesystem=False,
    include_ast=True,
    ignore_file=".fscanignore",
)
builder.export_ast("out/symbols")
```

---

### 程序化访问

```python
from filescan import GraphBuilder

builder = GraphBuilder().build(
    roots=["src"],
    include_filesystem=True,
    include_ast=True,
)

print(len(builder.filesystem.nodes))
print(len(builder.ast.nodes))
```

---

## 面向 AI 与数据管线设计

`filescan` 特别适用于：

* LLM 代码理解
* Token 高效的项目摘要
* 静态分析
* 代码图生成
* SQL / Pandas / DuckDB 数据处理
* 重构工具
* 跨文件语义分析

相比嵌套 JSON 树结构，扁平图结构在以下场景中更高效：

* 输入到 LLM
* 关系查询与 join
* 图算法处理
* 构建代码嵌入向量

`filescan` 的核心理念是：

> 用机器友好的图结构替代人类可视化树结构，构建可扩展的 AI 原生代码分析工作流。

---

## 开发

项目采用 `src/` 结构。

运行示例：

```bash
python examples/scan_data.py
```

或：

```bash
python -m examples.scan_data
```

---

## License

MIT License
