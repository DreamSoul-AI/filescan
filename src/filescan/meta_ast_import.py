"""Import saved schema-v2 Meta AST graphs; never starts a parser or executable."""
from pathlib import Path
import os
import json
from .ast_scanner import AstScanner
from .base import ScannerBase
from .graph_builder import GraphBuilder
from .coverage import bind_coverage, print_coverage, sha256

CAP = {'backend': 'metacall/meta-ast', 'version': '0.7.1', 'commit': 'b8a8f9e7e55d7a076210f907adf1a96171b7738f', 'exe_sha256': 'd9e4c499c42f6081fb160ad49661056465410cbd996ca1efcd779c453eefa708', 'packs': [{'name': 'python', 'sha': 'f7fea50725f93c46075c8bff7ee60cdfb904b5a4', 'url': 'https://github.com/metacall/meta-ast/blob/b8a8f9e7e55d7a076210f907adf1a96171b7738f/src/language/python.rs', 'extensions': ['py', 'pyi']}, {'name': 'javascript', 'sha': '05fc6c18e3bcad4899c554f0f97259102efc7624', 'url': 'https://github.com/metacall/meta-ast/blob/b8a8f9e7e55d7a076210f907adf1a96171b7738f/src/language/javascript.rs', 'extensions': ['js', 'mjs', 'cjs']}, {'name': 'typescript', 'sha': 'c01b4a510f46fe45f734333d267dca5cc144a6fe', 'url': 'https://github.com/metacall/meta-ast/blob/b8a8f9e7e55d7a076210f907adf1a96171b7738f/src/language/typescript.rs', 'extensions': ['ts', 'cts', 'mts']}, {'name': 'tsx', 'sha': 'c606da2e7454fb2f1e627433ee94a9ff5e5a4205', 'url': 'https://github.com/metacall/meta-ast/blob/b8a8f9e7e55d7a076210f907adf1a96171b7738f/src/language/tsx.rs', 'extensions': ['tsx']}, {'name': 'c', 'sha': '3e4a7a6cf09954af64946f1c26f23b4fc87103c6', 'url': 'https://github.com/metacall/meta-ast/blob/b8a8f9e7e55d7a076210f907adf1a96171b7738f/src/language/c.rs', 'extensions': ['c', 'h']}, {'name': 'cpp', 'sha': '1e67d6e53da1c22a3403bddeb7334286b7cc5ac5', 'url': 'https://github.com/metacall/meta-ast/blob/b8a8f9e7e55d7a076210f907adf1a96171b7738f/src/language/cpp.rs', 'extensions': ['cc', 'cpp', 'cxx', 'hpp']}, {'name': 'rust', 'sha': '33281847c943291420a21141cefd88a46e87202b', 'url': 'https://github.com/metacall/meta-ast/blob/b8a8f9e7e55d7a076210f907adf1a96171b7738f/src/language/rust.rs', 'extensions': ['rs']}, {'name': 'go', 'sha': '8aac6afc1a96660339d53c16727487096d542d91', 'url': 'https://github.com/metacall/meta-ast/blob/b8a8f9e7e55d7a076210f907adf1a96171b7738f/src/language/go.rs', 'extensions': ['go']}, {'name': 'ruby', 'sha': '6f91121e063cb724409a8f866e0737432564cc45', 'url': 'https://github.com/metacall/meta-ast/blob/b8a8f9e7e55d7a076210f907adf1a96171b7738f/src/language/ruby.rs', 'extensions': ['rb', 'gemspec']}]}
EXTENSIONS = {"."+ext: pack["name"] for pack in CAP["packs"] for ext in pack["extensions"]}
RELATION_BY_TYPE = {"ownership": "contains", "import": "imports", "reference": "references"}

def key(path):
    return os.path.normcase(str(Path(path).resolve()))

def assess(inputs, graphs):
    observed = {key(n['path']): n for g in graphs for n in g.get('nodes', []) if n.get('kind') == 'file'}
    rows=[]
    for raw_path in dict.fromkeys(str(Path(p).resolve()) for p in inputs):
        p=Path(raw_path); language=EXTENSIONS.get(p.suffix.lower())
        state='unknown'; reason='input_unavailable'; actual=observed.get(key(p))
        if not p.is_file():
            pass
        elif actual:
            if language is None or actual.get('language') != language:
                reason='catalog_output_mismatch'
            else:
                state='included'; reason='file_node_in_recorded_output'
        elif language is None:
            state='skipped'; reason='extension_not_in_fixed_catalog'
        else:
            reason='supported_file_missing_from_output'
        rows.append({'path':str(p),'language':language,'state':state,'reason':reason})
    included=sum(r['state']=='included' for r in rows)
    skipped=sum(r['state']=='skipped' for r in rows)
    unknown=sum(r['state']=='unknown' for r in rows)
    if not rows: status='no_inputs'
    elif included==len(rows): status='complete'
    elif included: status='partial'
    elif skipped==len(rows): status='unsupported_inputs'
    else: status='unverified'
    return {'status':status,'analysis_success':status=='complete','tables_available':bool(included),
            'counts':{'requested':len(rows),'included':included,'skipped':skipped,'unknown':unknown},
            'backend':{k:CAP[k] for k in ('backend','version','commit','exe_sha256')},
            'files':rows,
            'scope':'Explicit caller manifest versus recorded file nodes; no directory-discovery or symbol-quality claim'}

def relative_path(path, input_root):
    return Path(path).resolve().relative_to(input_root).as_posix()


def checked_range(path, source_range, input_root):
    data = (input_root / path).read_bytes()
    first, last = source_range["byte_start"], source_range["byte_end"]
    if not 0 <= first < last <= len(data):
        raise ValueError(f'Invalid source byte range: {path}:{first}:{last}')
    first_line = data[:first].count(b"\n") + 1
    last_line = data[:last - 1].count(b"\n") + 1
    if first_line != source_range['start']['line'] + 1:
        raise ValueError(f'Source start line does not match byte range: {path}')
    if data[:last].count(b'\n') != source_range['end']['line']:
        raise ValueError(f'Source end line does not match byte range: {path}')
    return first_line, last_line, first, last


def project_graph(raw, target, ids, input_root):
    if raw['schema_version'] != 2:
        raise ValueError('expected Meta AST schema_version 2')
    language_by_path = {
        node["path"]: node["language"] for node in raw["nodes"] if node["kind"] == "file"
    }
    external_ids = {node['id'] for node in raw['nodes'] if node['kind'] == 'external'}
    node_ids = {}
    for node in raw["nodes"]:
        if node["kind"] in ("data", "external"):
            continue
        if node["kind"] == "file":
            absolute = node["path"]
            path = relative_path(absolute, input_root)
            name = Path(path).name
            kind = "module"
            upstream_kind = "file"
            first = last = byte_start = byte_end = None
            key = f"meta-file:{path}"
        elif node["kind"] == "symbol":
            absolute = node["file_path"]
            path = relative_path(absolute, input_root)
            kind = upstream_kind = node["symbol_kind"]
            name = node["name"]
            first, last, byte_start, byte_end = checked_range(path, node["source_range"], input_root)
            key = f"meta-symbol:{path}:{byte_start}:{byte_end}:{kind}:{name}"
        else:
            raise ValueError(f"Unexpected source node kind: {node['kind']}")
        node_ids[node["id"]] = ids.add_node(target, key, {
            "kind": kind, "name": name, "qualified_name": None,
            "module_path": path, "lineno": first, "end_lineno": last,
            "signature": None, "doc": None,
            "language": language_by_path[absolute], "upstream_kind": upstream_kind,
            "byte_start": byte_start, "byte_end": byte_end,
        })

    for edge in raw["edges"]:
        if edge["kind"] == "flow" or edge["target"] in external_ids:
            continue
        source_id, target_id = node_ids[edge["source"]], node_ids[edge["target"]]
        relation = RELATION_BY_TYPE[edge["kind"]]
        ids.add_edge(target, f"meta-edge:{source_id}:{target_id}:{relation}", {
            "source": source_id, "target": target_id, "relation": relation,
            "lineno": None, "end_lineno": None, "upstream_kind": edge["kind"],
            "confidence": edge["confidence"],
        })



def verify_run_evidence(evidence_path, sources, graph_paths):
    if evidence_path is None:
        return {'status': 'unverified', 'reason': 'missing_native_run_input_evidence'}
    evidence = json.loads(Path(evidence_path).read_text(encoding='utf-8-sig'))
    if evidence.get('schema_version') != 1:
        raise ValueError('unsupported run-evidence schema')
    if evidence.get('capture_status') != 'succeeded' or evidence.get('exit') != 0:
        raise ValueError('run evidence does not describe a successful producer')
    for graph in graph_paths:
        if evidence['graphs'].get(str(graph)) != sha256(graph):
            raise ValueError('recorded graph differs from run evidence: '+str(graph))
    for source in sources:
        name = str(source)
        before = evidence['sources_before'].get(name)
        after = evidence['sources_after'].get(name)
        if before is None or before != after or before != sha256(source):
            raise ValueError('source differs from native-run input evidence: '+name)
    # Synthetic ledgers may exercise comparisons but cannot certify archived native runs.
    if evidence.get('capture_kind') != 'native-run':
        return {'status': 'unverified', 'reason': 'non_native_test_evidence',
                'hash_comparison': 'matched', 'evidence_sha256': sha256(evidence_path)}
    if not evidence.get('run_id') or any(evidence['backend'].get(k) != CAP[k]
            for k in ('backend', 'version', 'commit', 'exe_sha256')):
        raise ValueError('native run identity/backend missing or mismatched')
    return {'status': 'matched', 'reason': 'native_run_input_hashes_match',
            'run_id': evidence['run_id'], 'evidence_sha256': sha256(evidence_path)}


def import_recorded_graphs(root, inputs, graph_paths, output, run_evidence=None):
    root = Path(root).resolve()
    paths = [Path(p).resolve() for p in inputs]
    if not paths or len(set(paths)) != len(paths):
        raise ValueError('input manifest must contain unique files')
    if any(not p.is_file() or not p.is_relative_to(root) for p in paths):
        raise ValueError('every input must be an existing file under root')
    graph_paths = [Path(p).resolve() for p in graph_paths]
    recorded = [json.loads(p.read_text(encoding='utf-8-sig')) for p in graph_paths]
    allowed = {key(p) for p in paths}
    omitted_data_nodes = omitted_flow_edges = omitted_external_imports = 0
    external_dependencies = []
    for graph in recorded:
        if graph.get('schema_version') != 2:
            raise ValueError('expected Meta AST schema_version 2')
        node_kinds = {}
        for node in graph['nodes']:
            kind = node['kind']
            if node['id'] in node_kinds:
                raise ValueError('graph contains a duplicate node ID')
            node_kinds[node['id']] = kind
            if kind == 'data':
                omitted_data_nodes += 1
                continue
            if kind == 'external':
                if not isinstance(node.get('path'), str) or not node['path']:
                    raise ValueError('external node lacks a dependency specifier')
                external_dependencies.append(node['path'])
                continue
            if kind not in ('file', 'symbol'):
                raise ValueError(f'Unexpected source node kind: {kind}')
            path = node.get('path') if kind == 'file' else node.get('file_path')
            if path is None or key(path) not in allowed:
                raise ValueError('graph node source outside explicit input manifest')
        for edge in graph['edges']:
            kind = edge['kind']
            if kind != 'flow' and kind not in RELATION_BY_TYPE:
                raise ValueError(f'Unexpected source edge kind: {kind}')
            endpoints = (node_kinds.get(edge['source']), node_kinds.get(edge['target']))
            if None in endpoints:
                raise ValueError('graph edge endpoint is missing')
            if 'external' in endpoints:
                if kind != 'import' or endpoints != ('file', 'external'):
                    raise ValueError(f'Unexpected external node in {kind} edge')
                omitted_external_imports += 1
                continue
            if kind == 'flow':
                omitted_flow_edges += 1
            elif 'data' in endpoints:
                raise ValueError(f'Unexpected data node in {kind} edge')
    provenance = verify_run_evidence(run_evidence, paths, graph_paths)
    coverage = assess(paths, recorded)
    coverage['source_provenance'] = provenance
    if omitted_data_nodes or omitted_flow_edges or external_dependencies:
        coverage['projection'] = {
            'omitted_data_nodes': omitted_data_nodes,
            'omitted_flow_edges': omitted_flow_edges,
        }
    if external_dependencies:
        coverage['projection'].update(omitted_external_nodes=len(external_dependencies),
                                      omitted_external_imports=omitted_external_imports,
                                      external_dependencies=sorted(set(external_dependencies)))
    prefix = Path(output).resolve().with_suffix('')
    prefix.parent.mkdir(parents=True, exist_ok=True)
    nodes = prefix.with_name(prefix.name+'_nodes.csv')
    edges = prefix.with_name(prefix.name+'_edges.csv')
    receipt = prefix.with_name(prefix.name+'_coverage.json')
    if coverage['tables_available']:
        builder = GraphBuilder()
        builder.ast.node_schema = list(AstScanner.NODE_SCHEMA)
        builder.ast.node_schema[1] = ('kind', 'FileScan module or native Meta AST symbol kind')
        builder.ast.node_schema.extend([
            ('language', 'Native file language'), ('upstream_kind', 'Unmodified Meta AST kind'),
            ('byte_start', 'First UTF-8 byte of symbol'), ('byte_end', 'Exclusive UTF-8 byte limit of symbol'),
        ])
        builder.ast.edge_schema = list(AstScanner.EDGE_SCHEMA) + [
            ('upstream_kind', 'Native graph relation'), ('confidence', 'Native relation confidence'),
        ]
        ids = ScannerBase([])
        for graph in recorded:
            project_graph(graph, builder.ast, ids, root)
        builder.export_ast(prefix)
        bound = bind_coverage(coverage, root, nodes, edges)
    else:
        bound = bind_coverage(coverage, root)
    bound['recorded_graphs'] = {str(p): sha256(p) for p in graph_paths}
    receipt.write_text(json.dumps(bound, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print_coverage(bound, root)
    if coverage['tables_available']:
        print('Nodes: '+str(nodes))
        print('Edges: '+str(edges))
    print('Coverage: '+str(receipt))
    return 0 if bound['analysis_success'] else 3 if bound['tables_available'] else 2


def _capture_graph(root, inputs, prefix, command_factory, *, capture_kind,
                   timeout=15, executable=None):
    """Capture one bounded process with before/after inputs; test doubles stay labeled."""
    import subprocess
    import uuid
    root = Path(root).resolve()
    sources = [Path(p).resolve() for p in inputs]
    if not sources or len(set(sources)) != len(sources) or any(
            not p.is_file() or not p.is_relative_to(root) for p in sources):
        raise ValueError('capture inputs must be unique existing files under root')
    prefix = Path(prefix).resolve()
    run_dir = prefix.parent / (prefix.name+'-run-'+uuid.uuid4().hex[:10])
    run_dir.mkdir(parents=True)
    graph = run_dir / 'graph.json'
    before = {str(p): sha256(p) for p in sources}
    record = {'schema_version': 1, 'capture_kind': capture_kind,
              'run_id': run_dir.name, 'backend': ({k: CAP[k] for k in
              ('backend', 'version', 'commit', 'exe_sha256')} if capture_kind == 'native-run'
              else {'backend': 'controlled-substitute'}),
              'sources_before': before}
    try:
        if executable is not None and sha256(executable) != CAP['exe_sha256']:
            raise ValueError('executable is not the pinned official artifact')
        command = list(map(str, command_factory(graph)))
        record['command'] = command
        result = subprocess.run(command, cwd=root, capture_output=True, timeout=timeout)
        (run_dir/'stdout.txt').write_bytes(result.stdout)
        (run_dir/'stderr.txt').write_bytes(result.stderr)
        record['exit'] = result.returncode
        record['sources_after'] = {str(p): sha256(p) for p in sources}
        if result.returncode != 0:
            raise ValueError('producer exited '+str(result.returncode))
        if record['sources_after'] != before:
            raise ValueError('source changed during graph generation')
        if executable is not None and sha256(executable) != CAP['exe_sha256']:
            raise ValueError('executable changed during graph generation')
        data = json.loads(graph.read_text(encoding='utf-8-sig'))
        if not isinstance(data, dict) or data.get('schema_version') != 2 or not isinstance(data.get('nodes'), list) or not isinstance(data.get('edges'), list):
            raise ValueError('producer did not write a schema-v2 graph')
        record['graphs'] = {str(graph): sha256(graph)}
        record['capture_status'] = 'succeeded'
        evidence = run_dir/'run-evidence.json'
        evidence.write_text(json.dumps(record, indent=2)+'\n', encoding='utf-8')
        return graph, evidence
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        record['capture_status'] = 'failed'
        record['error'] = str(error)
        record['sources_after'] = {str(p): sha256(p) if p.is_file() else None for p in sources}
        if isinstance(error, subprocess.TimeoutExpired):
            (run_dir/'stdout.txt').write_bytes(error.stdout or b'')
            (run_dir/'stderr.txt').write_bytes(error.stderr or b'')
        (run_dir/'failure.json').write_text(json.dumps(record, indent=2)+'\n', encoding='utf-8')
        raise ValueError('capture failed; see '+str(run_dir/'failure.json')+': '+str(error)) from error


def capture_native_graph(root, inputs, executable, output, timeout=15):
    """Explicitly invoke only the pinned official program, then import this run."""
    executable = Path(executable).resolve()
    graph, evidence = _capture_graph(root, inputs, output,
        lambda target: [executable, 'graph', Path(root).resolve(), '--format', 'json', '-o', target],
        capture_kind='native-run', timeout=timeout, executable=executable)
    return import_recorded_graphs(root, inputs, [graph], output, evidence)
