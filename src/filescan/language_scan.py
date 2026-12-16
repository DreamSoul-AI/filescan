"""Run explicit language backends and export the common FileScan tables."""
import bisect
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from .ast_scanner import AstScanner
from .base import ScannerBase
from .coverage import bind_coverage, print_coverage, sha256
from .graph_builder import GraphBuilder


TYPESCRIPT_VERSION = '5.9.3'
GO_VERSION = 'go1.26.8'
TYPESCRIPT_EXTENSIONS = {
    'javascript': {'.js', '.mjs', '.cjs'},
    'typescript': {'.ts', '.mts', '.cts'},
    'tsx': {'.tsx'},
}
TYPESCRIPT_LANGUAGE = {ext: name for name, extensions in TYPESCRIPT_EXTENSIONS.items() for ext in extensions}
LANGUAGE_EXTENSIONS = {
    **TYPESCRIPT_EXTENSIONS, 'c': {'.c', '.h'}, 'cpp': {'.cc', '.cpp', '.cxx', '.h', '.hpp'},
    'go': {'.go'}, 'rust': {'.rs'}, 'ruby': {'.rb', '.gemspec'},
}


class SourcePositions:
    """Translate exclusive UTF-8 ranges to one-based lines and byte columns."""

    def __init__(self, data):
        self.data = data
        self.line_offsets = [0, *(match.end() for match in re.finditer(b'\n', data))]

    def range(self, start, end):
        if not 0 <= start < end <= len(self.data):
            raise ValueError(f'invalid source byte range: {start}:{end}')
        first = bisect.bisect_right(self.line_offsets, start)
        last = bisect.bisect_right(self.line_offsets, end - 1)
        return first, last, start - self.line_offsets[first - 1], end - self.line_offsets[last - 1]


def export_language_graph(root, sources, data, language, output):
    """Project backend records, with qualified ownership and exact occurrence sites."""
    positions = {path: SourcePositions(content) for path, content in sources.items()}
    languages = {path: TYPESCRIPT_LANGUAGE.get(path.suffix.lower(), language) for path in sources}
    skipped = {Path(path).resolve() for path in data['failed_files']}
    if not skipped.issubset(sources):
        raise ValueError('backend returned a failed file outside the source list')

    builder = GraphBuilder()
    graph = builder.ast
    graph.node_schema = list(AstScanner.NODE_SCHEMA) + [
        ('language', 'Language selected for analysis'),
        ('byte_start', 'First UTF-8 byte of symbol'),
        ('byte_end', 'Exclusive UTF-8 byte limit of symbol'),
    ]
    graph.node_schema[1] = ('kind', 'Normalized language backend symbol kind')
    graph.edge_schema = list(AstScanner.EDGE_SCHEMA) + [
        ('column', 'Zero-based UTF-8 byte column of occurrence'),
        ('end_column', 'Exclusive UTF-8 byte column of occurrence'),
    ]
    graph.edge_schema[3] = ('relation', 'contains | imports | calls | creates | inherits | references | defines')
    ids = ScannerBase([])
    node_ids = {}
    for path in sorted(sources.keys() - skipped):
        relative = path.relative_to(root).as_posix()
        node_ids[str(path)] = ids.add_node(graph, f'file:{relative}', {
            'kind': 'module', 'name': path.name, 'qualified_name': relative,
            'module_path': relative, 'language': languages[path],
        })

    symbols = {symbol['id']: symbol for symbol in data['symbols']}
    if len(symbols) != len(data['symbols']):
        raise ValueError('backend returned a duplicate symbol ID')
    visiting = set()

    def add_symbol(identifier):
        if identifier in node_ids:
            return node_ids[identifier]
        if identifier in visiting:
            raise ValueError('backend returned a cyclic symbol hierarchy')
        visiting.add(identifier)
        symbol = symbols[identifier]
        path = Path(symbol['path']).resolve()
        relative = path.relative_to(root).as_posix()
        start, end = symbol['start'], symbol['end']
        first, last, _, _ = positions[path].range(start, end)
        parent_id = add_symbol(symbol['parent'] or str(path))
        parent = graph.nodes[parent_id]
        separator = '::' if parent['kind'] == 'module' else symbol.get('separator', '.')
        name, kind = symbol['name'], symbol['kind']
        node_id = ids.add_node(graph, f'symbol:{relative}:{start}:{end}:{kind}:{name}', {
            'kind': kind, 'name': name, 'qualified_name': parent['qualified_name'] + separator + name,
            'module_path': relative, 'lineno': first, 'end_lineno': last, 'language': languages[path],
            'byte_start': start, 'byte_end': end, 'signature': symbol.get('signature'),
        })
        node_ids[identifier] = node_id
        ids.add_edge(graph, f'contains:{parent_id}:{node_id}', {
            'source': parent_id, 'target': node_id, 'relation': 'contains',
        })
        visiting.remove(identifier)
        return node_id

    if symbols.keys() & node_ids.keys():
        raise ValueError('backend returned a symbol ID that collides with a file')
    for identifier in symbols:
        add_symbol(identifier)

    for relation in data['relations']:
        path = Path(relation['path']).resolve()
        start, end = relation['start'], relation['end']
        first, last, column, end_column = positions[path].range(start, end)
        source = node_ids.get(relation['source'])
        target = node_ids.get(relation['target'])
        if source is None or target is None:
            continue
        if graph.nodes[source]['module_path'] != path.relative_to(root).as_posix():
            raise ValueError('relation occurrence is outside its source file')
        kind = relation['kind']
        ids.add_edge(graph, f'{kind}:{source}:{target}:{start}:{end}', {
            'source': source, 'target': target, 'relation': kind,
            'lineno': first, 'end_lineno': last, 'column': column, 'end_column': end_column,
        })

    diagnostics = data['diagnostics']
    counts = {'requested': len(sources), 'included': len(sources) - len(skipped),
              'skipped': 0, 'unknown': len(skipped)}
    report = {
        'backend': data['backend'], 'diagnostics': diagnostics,
        'files': [
            {'path': str(path), 'language': languages[path],
             'state': 'unknown' if path in skipped else 'included',
             'reason': 'backend_did_not_include_file' if path in skipped else 'parsed_by_language_backend'}
            for path in sorted(sources)
        ],
        'counts': counts, 'tables_available': bool(counts['included']),
        'status': 'complete' if not skipped else 'partial' if counts['included'] else 'unverified',
        'analysis_success': not skipped,
        'source_provenance': {'status': 'matched', 'reason': 'source_input_bytes_match_capture'},
        'scope': 'Explicit input files. Diagnostics describe gaps in semantic analysis.',
    }
    original_hashes = {str(path): hashlib.sha256(content).hexdigest() for path, content in sources.items()}
    prefix = Path(output).resolve().with_suffix('')
    prefix.parent.mkdir(parents=True, exist_ok=True)
    output_nodes = prefix.with_name(prefix.name + '_nodes.csv')
    output_edges = prefix.with_name(prefix.name + '_edges.csv')
    output_receipt = prefix.with_name(prefix.name + '_coverage.json')
    with TemporaryDirectory(prefix='.filescan-', dir=prefix.parent) as stage:
        staged = Path(stage) / 'graph'
        nodes = staged.with_name('graph_nodes.csv')
        edges = staged.with_name('graph_edges.csv')
        receipt = staged.with_name('graph_coverage.json')
        builder.export_ast(staged)
        tables = (nodes, edges) if report['tables_available'] else ()
        bound = bind_coverage(report, root, *tables)
        if bound['binding']['sources'] != original_hashes:
            raise ValueError('source bytes changed during language analysis')
        receipt.write_text(json.dumps(bound, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        nodes.replace(output_nodes)
        edges.replace(output_edges)
        receipt.replace(output_receipt)
    print_coverage(bound, root)
    if report['tables_available']:
        print('Nodes: ' + str(output_nodes))
        print('Edges: ' + str(output_edges))
    if diagnostics:
        print(f'Backend diagnostics: {len(diagnostics)}')
    print('Coverage: ' + str(output_receipt))
    return 0 if not skipped else 3 if counts['included'] else 2


def run_backend(command, request, root, timeout, name, env=None):
    try:
        process = subprocess.run(command, cwd=root, env=env, input=json.dumps(request),
                                 capture_output=True, encoding='utf-8',
                                 check=True, timeout=timeout)
    except subprocess.CalledProcessError as error:
        raise ValueError(error.stderr.strip() or f'{name} backend failed') from error
    except subprocess.TimeoutExpired as error:
        raise ValueError(f'{name} backend exceeded {timeout:g} seconds') from error
    return json.loads(process.stdout)


def scan_typescript(root, inputs, *, node, typescript, config, timeout):
    if node is None or typescript is None:
        raise ValueError('the TypeScript backend requires --node and --typescript')
    node, typescript = Path(node).resolve(strict=True), Path(typescript).resolve(strict=True)
    config = Path(config).resolve(strict=True) if config is not None else None
    if config is not None and not config.is_relative_to(root):
        raise ValueError('TypeScript config must be under the scan root')
    config_hash = sha256(config) if config is not None else None
    request = {'inputs': [str(path) for path in inputs], 'config': str(config) if config else None,
               'version': TYPESCRIPT_VERSION}
    runner = Path(__file__).with_name('typescript_backend.cjs')
    result = run_backend([str(node), str(runner), str(typescript)], request, root, timeout, 'TypeScript')
    if config is not None and sha256(config) != config_hash:
        raise ValueError('TypeScript config changed during analysis')
    return result


def scan_go(root, sources, executable, timeout):
    if executable is None:
        raise ValueError('the Go backend requires --go')
    go = Path(executable).resolve(strict=True)
    runner = Path(__file__).with_name('go_backend.go')
    request = {'root': str(root), 'inputs': [str(path) for path in sources], 'version': GO_VERSION}
    env = {**os.environ, 'GO111MODULE': 'off', 'GOTOOLCHAIN': 'local', 'GOPROXY': 'off', 'GOFLAGS': ''}
    module = root / 'go.mod'
    before = sha256(module) if module.is_file() else None
    result = run_backend([str(go), 'run', str(runner)], request, root, timeout, 'Go', env)
    if before != (sha256(module) if module.is_file() else None):
        raise ValueError('go.mod changed during analysis')
    return result


def scan_language(root, inputs, language, output, *, node=None, typescript=None, config=None,
                  clang_args=(), compile_commands=None, go=None, lsp_config=None, timeout=60):
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError('scan root must be a directory')
    paths = [Path(path).resolve(strict=True) for path in inputs]
    if not paths or len(set(paths)) != len(paths) or any(not path.is_file() or not path.is_relative_to(root)
                                                       for path in paths):
        raise ValueError('inputs must be unique existing files under the scan root')
    extensions = LANGUAGE_EXTENSIONS[language]
    if not extensions.intersection(path.suffix.lower() for path in paths):
        raise ValueError(f'inputs must contain a {language} file')
    compatible = TYPESCRIPT_LANGUAGE if language in TYPESCRIPT_EXTENSIONS else extensions
    if any(path.suffix.lower() not in compatible for path in paths):
        raise ValueError(f'input extensions are incompatible with the {language} backend')
    if not 0 < timeout < float('inf'):
        raise ValueError('timeout must be a finite positive number')
    if (clang_args or compile_commands) and language not in ('c', 'cpp'):
        raise ValueError('--clang-arg and --compile-commands are available for C and C++')
    if go and language != 'go':
        raise ValueError('--go is available for Go')
    if lsp_config and language not in (*TYPESCRIPT_EXTENSIONS, 'rust', 'ruby'):
        raise ValueError('--lsp-config is available for JavaScript, TypeScript, TSX, Rust and Ruby')
    sources = {path: path.read_bytes() for path in sorted(paths)}
    for source in sources.values():
        source.decode('utf-8-sig')
    if language in TYPESCRIPT_EXTENSIONS:
        result = scan_typescript(root, sources, node=node, typescript=typescript, config=config, timeout=timeout)
    else:
        if node or typescript or config:
            raise ValueError('--node, --typescript and --config are available for JavaScript, TypeScript and TSX')
        if language in ('c', 'cpp'):
            from .clang_backend import scan_clang
            result = scan_clang(sources, language, clang_args, compile_commands)
        elif language == 'go':
            result = scan_go(root, sources, go, timeout)
        else:
            from .tree_sitter_backend import scan_tree_sitter
            result = scan_tree_sitter(root, sources, language)
    if lsp_config:
        from .lsp_backend import augment_calls

        settings = json.loads(Path(lsp_config).read_text(encoding='utf-8-sig'))
        positions = {path: SourcePositions(content) for path, content in sources.items()}
        languages = {path: TYPESCRIPT_LANGUAGE.get(path.suffix.lower(), language) for path in sources}
        languages = {path: 'typescriptreact' if name == 'tsx' else name for path, name in languages.items()}
        augment_calls(root, positions, result, languages, settings, timeout)
    return export_language_graph(root, sources, result, language, output)
