# filescan

**filescan** 是一个轻量级 Python 工具，用于扫描：

* 📁 **文件系统结构**
* 🧠 **Python 语义结构（AST）**

并将它们导出为**扁平图结构（Flat Graph）表示**。

不同于传统的嵌套树结构，`filescan` 生成的是稳定的 **节点 + 边 列表**，使输出结果：

* 易于查询
* 适用于 CSV / SQL / Pandas 等数据处理流程
* 更高效地用于 LLM 输入
* 适合图分析和代码理解

文件系统扫描与 AST 扫描采用统一的图模型设计。

---

# 为什么使用扁平图结构？

传统树结构：

* 层级嵌套深
* 冗长
* 难以筛选
* 不适合大规模处理
* 在 LLM 中 token 消耗高

`filescan` 使用扁平图模型：

```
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

# 功能特性

## 📁 文件系统扫描

* 递归遍历目录
* 稳定、确定性的输出顺序
* 显式父子关系边
* 支持 `.gitignore` 风格过滤
* CSV / JSON 导出
* 稳定的数值 ID

---

## 🧠 Python AST 扫描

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

## ⚙ 通用特性

* 统一的图结构 schema
* 文件系统与 AST 扫描 API 一致
* 支持 CLI 和库调用
* 专为自动化与 AI 工作流设计

---

# 安装

```bash
pip install filescan
```

开发模式安装：

```bash
pip install -e .
```

---

# 快速开始（CLI）

## 文件系统扫描（默认）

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

```
out/
├── tree_nodes.csv
└── tree_edges.csv
```

---

## Python AST 扫描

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

```
out/
├── symbols_nodes.csv
└── symbols_edges.csv
```

---

# 忽略规则（`.fscanignore`）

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

# 输出格式

两种扫描都会生成：

* `*_nodes.csv`
* `*_edges.csv`
* 可选 JSON

CSV 文件中包含 schema 元数据注释。

---

# 文件系统图 Schema

## 节点（Nodes）

| 字段     | 描述                    |
| ------ | --------------------- |
| `id`   | 唯一整数 ID               |
| `type` | `'d'` = 目录，`'f'` = 文件 |
| `name` | 文件或目录名称               |
| `size` | 文件大小（目录为 `null`）      |

## 边（Edges）

| 字段         | 描述             |
| ---------- | -------------- |
| `id`       | 唯一边 ID         |
| `source`   | 父节点 ID         |
| `target`   | 子节点 ID         |
| `relation` | 固定为 `contains` |

---

# Python AST 图 Schema

## 节点（Nodes）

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

## 边（Edges）

| 关系           | 含义       |
| ------------ | -------- |
| `contains`   | 父符号包含子符号 |
| `imports`    | 模块导入符号   |
| `calls`      | 函数调用符号   |
| `inherits`   | 类继承关系    |
| `references` | 符号引用关系   |

---

# 库方式使用

## 文件系统扫描

```python
from filescan import GraphBuilder

builder = GraphBuilder()
builder.build(roots=["data"], include_filesystem=True, include_ast=False)
builder.export_filesystem("out/tree")
```

---

## Python AST 扫描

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

## 程序化访问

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

# 面向 AI 与数据管线设计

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

# 开发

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

# License

MIT License


# 导入 Meta AST 图

Python 仍是默认 AST 扫描器。新增的可选入口可以读取已保存的
[Meta AST schema-v2 图](https://github.com/metacall/meta-ast/tree/b8a8f9e7e55d7a076210f907adf1a96171b7738f)，
保留原生符号类别、源码范围和已支持的关系。FileScan 不自动安装或下载解析器、语法包或可执行程序。

`inputs.json` 是 ROOT 内本次源文件绝对路径的 JSON 数组。覆盖结果只对应这份明确清单，
不代表文本搜索根目录下的所有文件都已分析。

```bash
filescan import-meta-ast ROOT --inputs inputs.json --graph saved-graph.json -o result
filescan search ROOT ordinary --nodes result_nodes.csv --edges result_edges.csv --coverage result_coverage.json
```

多个图可重复传入 `--graph`。导入生成节点 CSV、关系 CSV、JSON 和绑定覆盖回执；
图包含清单外的源码时会拒绝导入。搜索核对回执的根目录、当前源文件字节与两张表。
不传 `--coverage` 时沿用已有搜索行为。

## 同轮源码证据

旧图本身不能证明它由当前源码生成。已有原生运行记录包含执行前后源码哈希、图哈希和固定程序身份时，
可以传入 `--run-evidence RECORD`。不能事后生成清单来认证旧图。

新一次获准的运行可以用采集命令，在执行前后采样并直接接入产表：

```bash
filescan capture-meta-ast ROOT --inputs inputs.json --executable /path/to/approved/meta-ast -o result --timeout 15
```

程序必须显式提供，且 SHA256 与固定的 Meta AST 0.7.1 制品相同，不会自动下载。
执行仍遵守当前宿主权限和正常防护。每次运行保留独立目录；程序失败、超时、输出损坏或源码漂移时，
只保留失败记录，不生成成功运行证据。

| 结果 | 如何理解 |
| --- | --- |
| `COMPLETE` | 清单全部纳入，同轮原生源码与图证据匹配；不代表所有符号和语义关系都完整 |
| `PARTIAL` | 部分输入跳过或未知，保留可用图数据 |
| `UNVERIFIED` | 图与源码版本未核实，可查看历史表，但搜索明确提示不能核实当前源码 |
| `UNSUPPORTED_INPUTS` | 清单没有受支持的输入，不生成已分析的表 |

导入/采集退出码：0 为完整，3 为部分或未核实但有表，2 为无已分析的表，1 为证据被拒或执行失败。
搜索退出成功只表示查询执行了，不表示所有语言分析成功。

固定后端列出 Python、JavaScript、TypeScript、TSX、C、C++、Rust、Go、Ruby。
当前真实原生采集和搜索验证了一个 C 标头，已存 C/C++ 图的声明、定义导入及搜索也已验证，
不据此声称九种语言都完成端到端验收。该后端不支持 C#、F#、VB.NET。
适配器目前接收 file/symbol 节点与 ownership/import 关系，其他图类型明确拒绝，不猜造关系。
混合项目中的不支持输入会单独显示，文本命中不会获得不存在的语义标签。原 Python 扫描及其关系不变。

以上命令适用于从本次修订构建的源码或 wheel；旧 PyPI 版本可能不含这些命令。
新的 PyPI 分发属于单独的版本发布步骤。
