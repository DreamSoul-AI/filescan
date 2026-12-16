import argparse
from pathlib import Path

from ..graph_builder import GraphBuilder
from ..coverage import read_coverage, print_coverage
from ..search_engine import SearchEngine
from ..file_watcher import FileWatcher


DEFAULT_IGNORE_NAME = ".fscanignore"


# =====================================================
# Helpers
# =====================================================

def resolve_ignore_file(root: Path, ignore_arg: str | None):
    if ignore_arg:
        return Path(ignore_arg).expanduser().resolve()
    candidate = root / DEFAULT_IGNORE_NAME
    return candidate if candidate.exists() else None


def resolve_output_prefix(root: Path, output_arg: str | None) -> str:
    if output_arg:
        return output_arg
    # Use scan root folder name by default; for filesystem roots fallback to graph.
    return root.name or "graph"


# =====================================================
# Scan Command
# =====================================================

def cmd_scan(args):
    root = Path(args.root).expanduser().resolve()
    ignore_file = resolve_ignore_file(root, args.ignore_file)
    output_prefix = resolve_output_prefix(root, args.output)

    include_filesystem = not args.ast_only
    include_ast = bool(args.ast or args.ast_only)

    builder = GraphBuilder()
    builder.build(
        [root],
        ignore_file=ignore_file,
        include_filesystem=include_filesystem,
        include_ast=include_ast,
    )

    if include_filesystem:
        builder.export_filesystem(output_prefix)

    if include_ast:
        builder.export_ast(args.output_ast or output_prefix)


# =====================================================
# Watch Command
# =====================================================

def cmd_watch(args):
    root = Path(args.root).expanduser().resolve()
    ignore_file = resolve_ignore_file(root, args.ignore_file)
    output_prefix = resolve_output_prefix(root, args.output)

    watcher = FileWatcher(
        root=root,
        ignore_file=ignore_file,
        output=output_prefix,
        debounce_seconds=args.debounce,
    )

    if args.output_ast:
        watcher.output_ast = Path(args.output_ast).expanduser().resolve()

    try:
        watcher.start()
    except KeyboardInterrupt:
        print("\nWatcher stopped.")


# =====================================================
# Search Command
# =====================================================

def cmd_search(args):
    root = Path(args.root).expanduser().resolve()

    nodes_csv = Path(args.nodes)
    edges_csv = Path(args.edges)

    if getattr(args, 'coverage', None):
        try:
            coverage = read_coverage(args.coverage, root, nodes_csv, edges_csv)
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise SystemExit(f"Coverage receipt rejected: {error}") from error
        print_coverage(coverage, root)
        if not coverage['tables_available']:
            print('No analyzed graph is available; semantic search was not performed.')
            raise SystemExit(2)

    if not nodes_csv.exists() or not edges_csv.exists():
        raise SystemExit("AST graph CSV files not found.")

    # Load AST graph into builder
    builder = GraphBuilder()
    builder.load(nodes_csv, edges_csv, target="ast")

    if not builder.has_ast():
        raise SystemExit("Failed to load AST graph.")

    engine = SearchEngine(root, builder.ast)

    results = engine.search(args.query)

    if not results:
        print("No results found.")
        return

    printed_symbols = set()

    for r in results:
        file_path = r["file"]
        line = r["line"]
        text = r["text"]
        match_type = r.get("match_type", "unknown")
        symbol = r.get("symbol")
        sid = r.get("symbol_id")

        print("=" * 80)
        print(f"[{match_type.upper()}]  {file_path}:{line}")

        if symbol:
            name = symbol.get("qualified_name") or symbol.get("name") or "<unnamed symbol>"
            print(f"Symbol: {name}")
        else:
            print("Symbol: <no semantic symbol>")

        print(f"Code  : {text}")

        # Extract definition once per symbol
        if sid and sid not in printed_symbols:
            printed_symbols.add(sid)
            snippet = builder.extract_node_source(root, sid)
            if snippet:
                source_type = "Declaration" if symbol and symbol.get("kind") == "declaration" else "Definition"
                print(f"\n--- {source_type} Source ---")
                print(snippet.rstrip())
                print(f"--- End {source_type} ---")

        print()

    print("=" * 80)
    print(f"Total results: {len(results)}")


# =====================================================
# Context Command
# =====================================================

def cmd_context(args):
    """
    Concatenate FS and AST CSV graphs into one context file.
    """

    fs_nodes = Path(args.fs_nodes)
    fs_edges = Path(args.fs_edges)

    if not fs_nodes.exists() or not fs_edges.exists():
        raise SystemExit("Filesystem graph CSV files not found.")

    ast_nodes = Path(args.ast_nodes) if args.ast_nodes else None
    ast_edges = Path(args.ast_edges) if args.ast_edges else None

    if (ast_nodes is None) != (ast_edges is None):
        raise SystemExit("Provide both --ast-nodes and --ast-edges, or neither.")

    if ast_nodes and (not ast_nodes.exists() or not ast_edges.exists()):
        raise SystemExit("AST graph CSV files not found.")

    out_path = Path(args.output)

    builder = GraphBuilder()

    builder.export_context_merged(
        output_path=out_path,
        fs_nodes_path=fs_nodes,
        fs_edges_path=fs_edges,
        ast_nodes_path=ast_nodes,
        ast_edges_path=ast_edges,
    )

    print(f"Wrote context to: {out_path}")


# =====================================================
# UML Command
# =====================================================

def cmd_uml(args):
    root = Path(args.root).expanduser().resolve()
    ignore_file = resolve_ignore_file(root, args.ignore_file)

    builder = GraphBuilder()
    builder.build(
        [root],
        ignore_file=ignore_file,
        include_filesystem=False,
        include_ast=True,
    )

    output = builder.export_ast_mermaid(
        args.output,
        show_private=args.show_private,
        module_path_filter=args.module_path_filter,
        title=args.title,
    )

    print(f"Wrote Mermaid UML to: {output}")


# =====================================================
# CLI
# =====================================================

def cmd_import_meta_ast(args):
    import json
    from ..meta_ast_import import import_recorded_graphs
    try:
        inputs = json.loads(Path(args.inputs).read_text(encoding='utf-8-sig'))
        if not isinstance(inputs, list) or not all(isinstance(p, str) for p in inputs):
            raise ValueError('inputs must be a JSON array of source file paths')
        result = import_recorded_graphs(args.root, inputs, args.graph, args.output, args.run_evidence)
    except (OSError, ValueError, KeyError, TypeError, AssertionError) as error:
        raise SystemExit(f"Recorded Meta AST import rejected: {error}") from error
    if result:
        raise SystemExit(result)


def cmd_capture_meta_ast(args):
    import json
    from ..meta_ast_import import capture_native_graph
    try:
        inputs = json.loads(Path(args.inputs).read_text(encoding='utf-8-sig'))
        if not isinstance(inputs, list) or not all(isinstance(p, str) for p in inputs):
            raise ValueError('inputs must be a JSON array of source paths')
        result = capture_native_graph(args.root, inputs, args.executable, args.output, args.timeout)
    except (OSError, ValueError, KeyError, TypeError, AssertionError) as error:
        raise SystemExit(f"Meta AST capture rejected: {error}") from error
    if result:
        raise SystemExit(result)


def cmd_scan_language(args):
    import json
    from ..language_scan import scan_language

    try:
        inputs = json.loads(Path(args.inputs).read_text(encoding='utf-8-sig'))
        if not isinstance(inputs, list) or not all(isinstance(path, str) for path in inputs):
            raise ValueError('inputs must be a JSON array of source paths')
        result = scan_language(args.root, inputs, args.language, args.output, node=args.node,
                               typescript=args.typescript, config=args.config, clang_args=args.clang_arg,
                               compile_commands=args.compile_commands, go=args.go,
                               lsp_config=args.lsp_config, timeout=args.timeout)
    except (OSError, ValueError, KeyError, TypeError, ImportError) as error:
        raise SystemExit(f'Language scan failed: {error}') from error
    if result:
        raise SystemExit(result)


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)

    # ----------------------
    # scan
    # ----------------------
    scan = sub.add_parser("scan", help="Run filesystem and/or AST scan")
    scan.add_argument("root", nargs="?", default=".", help="Root directory to scan")
    scan.add_argument("--ignore-file")
    scan.add_argument("--ast", action="store_true", help="Include AST scan")
    scan.add_argument("--ast-only", action="store_true", help="Only run AST scan")
    scan.add_argument("-o", "--output", default=None)
    scan.add_argument("--output-ast", help="Separate output prefix for AST scan")
    scan.set_defaults(func=cmd_scan)

    # ----------------------
    # watch
    # ----------------------
    watch = sub.add_parser("watch", help="Watch project and auto-rescan")
    watch.add_argument("root", help="Root directory to watch")
    watch.add_argument("--ignore-file")
    watch.add_argument("-o", "--output", default=None)
    watch.add_argument("--output-ast")
    watch.add_argument("--debounce", type=float, default=0.5)
    watch.set_defaults(func=cmd_watch)

    # ----------------------
    # search
    # ----------------------
    search = sub.add_parser("search", help="Search existing AST graph")
    search.add_argument("root", help="Project root (must match AST scan root)")
    search.add_argument("query", help="Search query")
    search.add_argument("--nodes", required=True, help="Path to AST *_nodes.csv")
    search.add_argument("--edges", required=True, help="Path to AST *_edges.csv")
    search.add_argument("--coverage", help="Coverage JSON bound to this root, sources and graph tables")
    search.set_defaults(func=cmd_search)

    # ----------------------
    # context
    # ----------------------
    context = sub.add_parser(
        "context",
        help="Concatenate FS/AST CSV graphs into one context file",
    )
    context.add_argument("--fs-nodes", required=True)
    context.add_argument("--fs-edges", required=True)
    context.add_argument("--ast-nodes")
    context.add_argument("--ast-edges")
    context.add_argument("-o", "--output", required=True)
    context.set_defaults(func=cmd_context)

    # ----------------------
    # uml
    # ----------------------
    uml = sub.add_parser("uml", help="Export Mermaid class diagram from AST graph")
    uml.add_argument("root", help="Root directory to scan")
    uml.add_argument("--ignore-file")
    uml.add_argument(
        "-o",
        "--output",
        default="graph_uml.md",
        help="Path to output markdown file",
    )
    uml.add_argument(
        "--show-private",
        action="store_true",
        help="Include private methods in class diagrams",
    )
    uml.add_argument(
        "--module-path-filter",
        help="Only include AST nodes whose module_path contains this text",
    )
    uml.add_argument(
        "--title",
        default="AST UML",
        help="Markdown title",
    )
    uml.set_defaults(func=cmd_uml)

    recorded = sub.add_parser('import-meta-ast', help='Import saved Meta AST graphs without running a parser')
    recorded.add_argument('root', help='Root for recorded source paths')
    recorded.add_argument('--inputs', required=True, help='JSON array of explicitly requested source paths')
    recorded.add_argument('--graph', required=True, action='append', help='Saved schema-v2 graph JSON; repeat as needed')
    recorded.add_argument('-o', '--output', required=True, help='Prefix for tables and bound coverage receipt')
    recorded.add_argument('--run-evidence', help='Existing native-run before/after input hashes and graph hashes; never reconstructed after the run')
    recorded.set_defaults(func=cmd_import_meta_ast)

    capture = sub.add_parser('capture-meta-ast', help='Explicitly run pinned Meta AST and capture same-run input/graph evidence')
    capture.add_argument('root')
    capture.add_argument('--inputs', required=True, help='JSON array of requested source paths')
    capture.add_argument('--executable', required=True, help='Explicit approved official executable; SHA256 must match pinned artifact')
    capture.add_argument('--timeout', type=float, default=15)
    capture.add_argument('-o', '--output', required=True)
    capture.set_defaults(func=cmd_capture_meta_ast)

    language = sub.add_parser('scan-language', help='Analyze explicit sources with a language backend')
    language.add_argument('root')
    from ..language_scan import LANGUAGE_EXTENSIONS
    language.add_argument('--language', required=True, choices=LANGUAGE_EXTENSIONS)
    language.add_argument('--inputs', required=True, help='JSON array of source paths')
    language.add_argument('--node', help='Path to the Node.js executable')
    language.add_argument('--typescript', help='Path to the installed TypeScript compiler package')
    language.add_argument('--config', help='Optional tsconfig.json under the project root')
    language.add_argument('--clang-arg', action='append', default=[], help='Clang argument; pass as --clang-arg=FLAG')
    language.add_argument('--compile-commands', help='Directory containing compile_commands.json')
    language.add_argument('--go', help='Path to the Go toolchain executable')
    language.add_argument('--lsp-config', help='JSON configuration of an explicit stdio language server')
    language.add_argument('--timeout', type=float, default=60, help='Subprocess timeout in seconds')
    language.add_argument('-o', '--output', required=True, help='Prefix for tables and bound coverage receipt')
    language.set_defaults(func=cmd_scan_language)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
