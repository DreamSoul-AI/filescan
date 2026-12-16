# filescan

[简体中文](README_zh.md)

**filescan** exports directory and code structure as queryable node and edge tables. It supports three workflows:

* **Scan a directory.** Use `filescan scan` for files, directories, and parent-child relationships.
* **Scan Python source.** Use `filescan scan --ast` to run the built-in Astroid parser.
* **Scan multilingual source with Meta AST.** [`filescan capture-meta-ast`](#cli-scan-source-with-meta-ast) runs the pinned Meta AST executable and produces a graph, node and edge tables, and a coverage receipt. Use [`filescan import-meta-ast`](#cli-import-a-saved-meta-ast-graph) when you already have a graph.

Instead of nested trees, `filescan` produces **flat node and edge tables** (CSV/JSON) suitable for:

- 🔍 **SQL and Pandas analysis**
- 🤖 **LLM code understanding (token-efficient)**
- 📊 **Static analysis pipelines**
- 🗂️ **Graph algorithms and embeddings**

---

## Why Flat Graphs?

Traditional nested JSON/tree structures are:

- 📈 Verbose and deeply nested
- 🚩 Hard to filter, join, or aggregate
- 💰 Expensive for LLM token usage
- ⚠️ Inefficient for large codebases

`filescan` instead uses **explicit node and edge tables**:

```
nodes.csv     (id, type/kind, name, metadata...)
edges.csv     (id, source, target, relation, ...)
```

**Benefits:**
- ✅ Materialize relationships explicitly
- ✅ Works naturally with SQL, Pandas, DuckDB
- ✅ Lower token overhead for LLMs
- ✅ Great for graph algorithms
- ✅ Deterministic and reproducible

---

## Features

### 📁 Filesystem Scanner

- Recursive directory traversal in deterministic order
- Parent → child edge relationships
- File size and metadata
- Supports `.gitignore`-style ignore rules (`.fscanignore`)
- CSV + JSON export
- Deterministic, collision-safe node IDs

### 🧠 Python AST Scanner

- **Definitions**: Modules, classes, functions, methods
- **Docstrings**: First-line capture for context
- **Signatures**: Function/method parameters (best-effort)
- **Line numbers**: Exact source locations
- **Cross-file relationships**:
  - `contains` — class contains method
  - `imports` — module imports symbol
  - `calls` — function calls another function
  - `inherits` — class inherits from base class
  - `references` — any other reference

### Meta AST Multilingual Scanner

- Run the pinned Meta AST executable on source files and convert the new graph to FileScan node and edge tables.
- Preserve evidence from the same run and use the coverage receipt when searching.

### ⚙️ Core Capabilities

- Multi-root scanning support
- Unified programmatic API
- CLI with multiple commands (`scan`, `watch`, `search`, `context`, `uml`)
- File watcher with auto-rescan
- Hybrid text + semantic search
- Built-in ignore rules (Python-aware defaults)

---

## Installation

### From PyPI

```bash
pip install filescan
```

### Development Mode

```bash
git clone https://github.com/DreamSoul-AI/filescan.git
cd filescan
pip install -e .
```

**Requirements:** Python 3.10+

---

## Quick Start

### CLI: Scan a Directory

```bash
# Scan filesystem structure
filescan scan ./src

# Include Python AST analysis
filescan scan ./src --ast

# Custom output location
filescan scan ./src --ast -o results/myproject
```

**Output:**
```
results/
├── myproject_nodes.csv
├── myproject_edges.csv
├── myproject.json
├── myproject_ast_nodes.csv
├── myproject_ast_edges.csv
└── myproject_ast.json
```

### CLI: Scan Source with Meta AST

Use a FileScan checkout or build that includes `capture-meta-ast`. Have the **Meta AST 0.7.1** executable that matches the pinned SHA-256 available.

Replace `ROOT` with the source directory to scan. Meta AST scans that directory. List the absolute paths of the source files for table generation and verification in `inputs.json`, including every source file the graph references. This example assumes a directory with one C header.

```json
["/absolute/path/to/project/src/example.h"]
```

Use the actual paths in the manifest and for `--executable`. One command scans the source, generates and imports the graph, and writes the tables.

```bash
filescan capture-meta-ast ROOT --inputs inputs.json --executable /path/to/approved/meta-ast -o result --timeout 15
```

The command saves `graph.json` and `run-evidence.json` in a separate run directory. When usable tables are available, it writes `result_nodes.csv`, `result_edges.csv`, `result.json`, and `result_coverage.json`. Replace `ordinary` with the symbol you want to find.

```bash
filescan search ROOT ordinary --nodes result_nodes.csv --edges result_edges.csv --coverage result_coverage.json
```

See [Coverage and language support](#coverage-and-language-support) for the available languages and relationships.

### CLI: Import a Saved Meta AST Graph

Use this when you already have a saved [schema-v2 Meta AST graph](https://github.com/metacall/meta-ast/tree/b8a8f9e7e55d7a076210f907adf1a96171b7738f) and the corresponding source files. Use a checkout or wheel built from a revision that includes these commands. Older PyPI releases may lack them.

From the directory containing your graph and manifest, replace `ROOT` with the source root. `inputs.json` is a JSON array of absolute paths to the source files under that root. Use the actual manifest and graph filenames.

```bash
filescan import-meta-ast ROOT --inputs inputs.json --graph saved-graph.json -o result
```

The command writes node and edge CSVs, a graph JSON and a coverage receipt when usable tables are available. With an old graph and no same-run evidence, expect `UNVERIFIED` and exit code `3` if tables were written. You can still query the tables, with a warning about the unverified source.

```bash
filescan search ROOT ordinary --nodes result_nodes.csv --edges result_edges.csv --coverage result_coverage.json
```

Replace `ordinary` with the symbol to look for. See [Recorded Meta AST graphs](#recorded-meta-ast-graphs) for multiple graphs, same-run evidence and language coverage.

### CLI Per-Language Backends

Run `filescan scan-language ROOT --language LANGUAGE --inputs inputs.json -o result` for JavaScript, TypeScript, TSX, C, C++, Go, Rust, or Ruby. This writes searchable FileScan tables for an explicit list of source files. For Python, run `filescan scan ROOT --ast-only`.

The fixture guide lists the pinned tools, compiler and optional language server settings, supported relations, and reproducible comparisons against fixed Meta AST. [Per-language backend guide](examples/language_backends/README.md)

### CLI: Watch Mode (Auto-Rescan)

```bash
filescan watch ./src --debounce 0.5
```

Re-scans automatically when `.py` files change. Useful during development.

### CLI: Semantic Search

```bash
filescan search ./src "MyClass" \
  --nodes graph_ast_nodes.csv \
  --edges graph_ast_edges.csv
```

Finds all references to `MyClass` in the codebase with semantic context.

### CLI: Export Mermaid UML

```bash
filescan uml ./src -o results/uml.md
```

---

## Library Usage

### Filesystem Scanner

```python
from filescan import GraphBuilder

builder = GraphBuilder()
builder.build(roots=["./data"], include_filesystem=True, include_ast=False)
builder.export_filesystem("output/fs")

print(f"Found {len(builder.filesystem.nodes)} filesystem nodes")
```

### Python AST Scanner

```python
from filescan import GraphBuilder

# Build and export
builder = GraphBuilder()
builder.build(roots=["./src"], include_filesystem=False, include_ast=True, ignore_file=".fscanignore")
builder.export_ast("output/ast")

print(f"Indexed symbols: {len(builder.ast.by_qname)}")
```

### Advanced: GraphBuilder

```python
from filescan import GraphBuilder
from pathlib import Path

# Single-pass builder for both graphs
builder = GraphBuilder()

builder.build(
    roots=[Path("./src"), Path("./tests")],  # Multiple roots
    include_filesystem=True,
    include_ast=True,
    ignore_file=".fscanignore"
)

# Export with custom prefixes
builder.export_filesystem("output/fs")
builder.export_ast("output/ast")

# Access graph data programmatically
fs_nodes = builder.filesystem.nodes
fs_edges = list(builder.filesystem.edges)
ast_nodes = builder.ast.nodes
ast_edges = list(builder.ast.edges)
```

---

## Ignore Rules (`.fscanignore`)

`filescan` supports **gitignore-style patterns** via `pathspec`.

### Resolution order:

1. `--ignore-file` CLI argument (if provided)
2. `./.fscanignore` in working directory (if exists)
3. Built-in defaults (ignore `.git`, `__pycache__`, `.pyc`, etc.)

### Example `.fscanignore`:

```gitignore
# Version control
.git/
.hg/

# IDEs
.vscode/
.idea/
*.swp

# Python
__pycache__/
*.pyc
*.pyo
*.egg-info/
.venv/
venv/

# Build & dist
build/
dist/
*.egg

# Project-specific
node_modules/
.DS_Store
```

Patterns apply to both **filesystem and AST scanning** (ignored files are skipped).

---

## Output Schemas

### Filesystem Graph

**Nodes** (`*_nodes.csv`):

| Field     | Type    | Description                          |
| --------- | ------- | ------------------------------------ |
| `id`      | String  | Unique node identifier (hash-based)  |
| `type`    | Char    | `'d'` (directory) or `'f'` (file)    |
| `name`    | String  | Base name of file/directory          |
| `abs_path`| String  | Absolute file system path            |
| `size`    | Integer | File size in bytes (`null` for dirs) |

**Edges** (`*_edges.csv`):

| Field      | Type    | Description                |
| ---------- | ------- | -------------------------- |
| `id`       | String  | Unique edge identifier     |
| `source`   | String  | Parent node ID             |
| `target`   | String  | Child node ID              |
| `relation` | String  | Always `'contains'`        |

### Python AST Graph

**Nodes** (`*_nodes.csv`):

| Field           | Type    | Description                              |
| --------------- | ------- | ---------------------------------------- |
| `id`            | String  | Unique symbol identifier                 |
| `kind`          | String  | `module`, `class`, `function`, `method`  |
| `name`          | String  | Symbol name (unqualified)                |
| `qualified_name`| String  | Full dotted path (e.g., `module.Class.method`) |
| `module_path`   | String  | File path relative to scan root          |
| `lineno`        | Integer | Starting line number (1-based)           |
| `end_lineno`    | Integer | Ending line number                       |
| `signature`     | String  | Function/method signature (best-effort)  |
| `doc`           | String  | First line of docstring (if present)     |

**Edges** (`*_edges.csv`):

| Field      | Type    | Description                         |
| ---------- | ------- | ----------------------------------- |
| `id`       | String  | Unique edge identifier              |
| `source`   | String  | Source node ID                      |
| `target`   | String  | Target node ID                      |
| `relation` | String  | Relationship type (see below)       |
| `lineno`   | Integer | Line where relationship occurs      |
| `end_lineno`| Integer | End line of relationship            |

**Relation Types:**

- **`contains`** — Parent symbol contains child (class → method, module → class)
- **`imports`** — Module imports a symbol
- **`calls`** — Function/method calls another
- **`inherits`** — Class inherits from base class
- **`references`** — Other semantic reference

---

## Use Cases

### 1. LLM-Based Code Understanding

Feed flat CSVs to Claude/GPT for code analysis without token bloat:

```python
nodes_csv, edges_csv = scan_project(root)
context = build_context_for_llm(nodes_csv, edges_csv)
response = llm.analyze(context)
```

### 2. Static Analysis & Code Quality

Use SQL/DuckDB for queries:

```sql
-- Find all functions with no docstring
SELECT name, qualified_name, module_path
FROM ast_nodes
WHERE kind = 'function' AND doc IS NULL;

-- Find unused classes (no incoming calls/references)
SELECT n.name
FROM ast_nodes n
LEFT JOIN ast_edges e ON n.id = e.target
WHERE n.kind = 'class' AND e.id IS NULL;
```

### 3. Refactoring & Architecture

Build dependency graphs, identify circular imports, plan migrations.

### 4. Embeddings & Search

Compute embeddings per node, build semantic search indexes.

### 5. Data Pipelines

Load into Pandas for custom analysis:

```python
import pandas as pd

nodes = pd.read_csv("ast_nodes.csv")
edges = pd.read_csv("ast_edges.csv")

# Classes per module
classes_per_module = nodes[nodes['kind'] == 'class'].groupby('module_path').size()
print(classes_per_module)
```

---

## Commands Reference

### `filescan scan`

Run filesystem and/or AST scan.

```bash
filescan scan <ROOT> [OPTIONS]
```

**Options:**

- `--ignore-file FILE` — Use custom ignore file
- `--ast` — Include Python AST scan (default: filesystem only)
- `--ast-only` — Skip filesystem, only scan AST
- `-o, --output PREFIX` — Output file prefix (default: `graph`)
- `--output-ast PREFIX` — Separate prefix for AST output

**Examples:**

```bash
# Filesystem only
filescan scan ./src -o results/fs

# Both filesystem and AST
filescan scan ./src --ast -o results/project

# Custom ignore file
filescan scan ./src --ast --ignore-file .scanignore -o results/custom
```

### `filescan watch`

Watch a project directory and auto-scan on Python file changes.

```bash
filescan watch <ROOT> [OPTIONS]
```

**Options:**

- `--ignore-file FILE` — Use custom ignore file
- `-o, --output PREFIX` — Output file prefix (default: `graph`)
- `--output-ast PREFIX` — Separate prefix for AST output
- `--debounce SECONDS` — Debounce interval (default: `0.5`)

**Example:**

```bash
# Watch for changes, rescan every 0.5 seconds
filescan watch ./src -o results/live --debounce 0.5
```

Press `Ctrl+C` to stop watching.

### `filescan search`

Search an existing AST graph with semantic context.

```bash
filescan search <ROOT> <QUERY> --nodes <FILE> --edges <FILE>
```

**Required:**

- `<ROOT>` — Project root (must match AST scan root)
- `<QUERY>` — Search query (symbol name)
- `--nodes FILE` — Path to AST nodes CSV
- `--edges FILE` — Path to AST edges CSV

**Example:**

```bash
filescan search ./src "MyClass" \
  --nodes graph_ast_nodes.csv \
  --edges graph_ast_edges.csv
```

**Output:**

Shows all occurrences with semantic context:
- Match type (definition, call, reference, import, inherit)
- File path and line number
- Source code context
- Definition source (if available)

### Recorded Meta AST graphs

Import preserves symbol kinds, source ranges and supported edges. FileScan does not install or download parsers, grammar packages or executables. `filescan scan --ast` still uses the built-in Python scanner.

- Repeat `--graph` for multiple saved graphs. Import rejects sources outside the manifest. Coverage applies to the manifest, even when text search finds other files under `ROOT`.
- With `search --coverage`, FileScan checks the receipt against the root, current source bytes and both tables. Omitting the flag keeps the existing search behavior.

#### Same-run source evidence

Pass `--run-evidence RECORD` when you already have the native run's before/after source hashes, graph hashes and pinned producer identity. Keep an old graph unverified if its original evidence is missing.

For a new capture, follow [Scan Source with Meta AST](#cli-scan-source-with-meta-ast). A nonzero producer exit, timeout, invalid output, or source change leaves a failure record.

#### Coverage and language support

| Result | Meaning |
| --- | --- |
| `COMPLETE` | All listed inputs included and same-run source and graph evidence matched |
| `PARTIAL` | Some inputs skipped or unknown. Available tables were kept |
| `UNVERIFIED` | Graph and source version not verified. Searches warn when using historical tables |
| `UNSUPPORTED_INPUTS` | No listed input supported. No analyzed tables produced |

Import/capture exit codes are `0` for complete, `3` for partial or unverified with tables, `2` when there are no analyzed tables, and `1` on rejection or execution failure. COMPLETE describes input coverage and provenance. Individual symbols or relationships may still be missing. A successful search only confirms that the query ran.

The pinned backend lists Python, JavaScript, TypeScript, TSX, C, C++, Rust, Go and Ruby. Native capture and search were verified on a C header. Saved C/C++ declarations and definitions were also imported and searched. End-to-end coverage for the other listed languages has yet to be established. The backend excludes C#, F# and VB.NET.

The adapter accepts file and symbol nodes plus ownership and import edges. It rejects other graph forms. Unsupported files in a mixed project are reported separately, and their text matches carry no semantic labels.

### `filescan uml`

Build AST graph and export a Mermaid class diagram markdown file.

```bash
filescan uml <ROOT> [OPTIONS]
```

**Options:**

- `--ignore-file FILE` 鈥?Use custom ignore file
- `-o, --output FILE` 鈥?Output markdown path (default: `graph_uml.md`)
- `--show-private` 鈥?Include private methods in class diagrams
- `--module-path-filter TEXT` 鈥?Include only nodes whose `module_path` contains `TEXT`
- `--title TEXT` 鈥?Markdown title (default: `AST UML`)

**Example:**

```bash
filescan uml ./src -o results/uml.md --module-path-filter "core/"
```

---

## Development

### Project Structure

```
filescan/
├── src/filescan/
│   ├── __init__.py              # Public API
│   ├── base.py                  # ScannerBase (ID generation, ignore handling)
│   ├── scanner.py               # Filesystem scanner
│   ├── ast_scanner.py           # Python AST scanner (astroid)
│   ├── graph_builder.py         # Unified builder
│   ├── search_engine.py         # Hybrid search (ripgrep + AST)
│   ├── file_watcher.py          # File change watcher
│   ├── utils.py                 # Utilities
│   ├── commands/
│   │   └── cli.py               # CLI entry point
│   └── default.fscanignore      # Built-in ignore rules
├── tests/                        # Unit tests
├── examples/                     # Usage examples
└── pyproject.toml
```

### Running Tests

```bash
pytest tests/
```

### Running Examples

```bash
python examples/scan_self.py
python examples/search_self.py
python -m examples.watch_self
```

### Building & Publishing

```bash
# Build wheel
python -m build

# Upload to PyPI
python -m twine upload dist/*
```

---

## Comparison to Alternatives

| Feature | `filescan` | AST-only tools | Tree JSON | `ripgrep` |
| --- | --- | --- | --- | --- |
| Filesystem structure | ✅ | ❌ | ❌ | ❌ |
| Python AST | ✅ | ✅ | ❌ | ❌ |
| Flat graph design | ✅ | ❌ | ❌ | ❌ |
| CSV/SQL-friendly | ✅ | ❌ | ❌ | ✅ |
| Cross-file semantics | ✅ | ~Some | ❌ | ❌ |
| CLI + Library | ✅ | ~Some | ❌ | ❌ |
| LLM-optimized | ✅ | ❌ | ❌ | ❌ |

---

## Architecture Notes

### Deterministic IDs

All node and edge IDs are **generated deterministically** from content hashes. This ensures:

- ✅ Reproducible scans (same input → same IDs)
- ✅ Collision detection and handling
- ✅ Stable linking across multiple scans

### Two-Pass AST Scanning

1. **Pass 1 — Definitions:** Collect all module/class/function definitions across all Python files
2. **Pass 2 — Relationships:** Resolve cross-file imports, calls, inherits, and references

This ensures all semantic relationships are resolvable in a single pass.

### Hybrid Search

The search engine combines:

- **ripgrep** for fast text search
- **AST index** for semantic enrichment

Results are ranked by semantic priority (definition > call > reference > import).

---

## Performance

Typical scan times (on modern hardware):

| Target | Filesystem | AST | Combined |
| --- | --- | --- | --- |
| 1K files | ~50ms | ~200ms | ~250ms |
| 10K files | ~200ms | ~2s | ~2.2s |
| 100K files | ~2s | ~20s | ~22s |

`filescan` is designed for **sub-second iteration** during development via `watch` mode.

---

## Limitations & Known Issues

- AST signatures are best-effort (lambda functions, comprehensions may be incomplete)
- Dynamically resolved imports (e.g., `__import__`, exec) are not captured
- Relationship extraction depends on static analysis (no runtime tracing)
- Search is file-relative; cross-filesystem projects need unified root

---

## Contributing

Contributions welcome! Open issues or PRs on [GitHub](https://github.com/DreamSoul-AI/filescan).

---

## License

MIT License — see [LICENSE](LICENSE) file.

---

## Support

- 📖 **Documentation:** See this README and examples/
- 🐛 **Report Issues:** [GitHub Issues](https://github.com/DreamSoul-AI/filescan/issues)
- 💬 **Discussions:** [GitHub Discussions](https://github.com/DreamSoul-AI/filescan/discussions)

---

**Made with ❤️ by [DreamSoul](https://github.com/DreamSoul-AI)**
