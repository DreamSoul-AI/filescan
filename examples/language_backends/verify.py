"""Reproduce the per-language FileScan and fixed Meta AST comparisons."""
import argparse
from collections import Counter
import csv
import json
import os
from pathlib import Path
import re
from shutil import copytree
import subprocess
import sys
from tempfile import mkdtemp


CASES = {
    'python': ('pkg/worker.py', 'bump', 'CALLS', 'extra.py', 'def extra():\n    return 1\n'),
    'javascript': ('app.js', 'bump', 'CALLS', 'extra.js', 'export function extra() { return 1; }\n'),
    'typescript': ('app.ts', 'bump', 'CALLS', 'extra.ts', 'export function extra() { return 1; }\n'),
    'tsx': ('app.tsx', 'Badge', 'REFERENCES', 'extra.tsx', 'export function extra() { return null; }\n'),
    'c': ('worker.c', 'bump', 'CALLS', 'extra.c', 'int extra(void) { return 1; }\n'),
    'cpp': ('worker.cpp', 'run', 'CALLS', 'extra.cpp', 'int extra() { return 1; }\n'),
    'go': ('worker.go', 'Bump', 'CALLS', 'extra.go', 'package fixture\nfunc Extra() int { return 1 }\n'),
    'rust': ('lib.rs', 'run', 'DEFINITION', 'extra.rs', 'pub fn extra() -> i32 { 1 }\n'),
    'ruby': ('worker.rb', 'run', 'DEFINITION', 'extra.rb', 'def extra\n  1\nend\n'),
}
LSP_CASES = {
    'javascript': ('helper.js', b'bump(value)', '\nexport function added() {}\n'),
    'rust': ('helper.rs', b'bump(value)', '\npub fn added() {}\n'),
    'ruby': ('helper.rb', b'bump(value)', '\ndef added\nend\n'),
}


def check(condition, detail):
    if not condition:
        raise ValueError(detail)


def symbol_names(symbols):
    names = set()
    for symbol in symbols:
        names.add(symbol['name'])
        names.update(symbol_names(symbol.get('children', [])))
    return names


def csv_rows(path):
    with path.open(encoding='utf-8', newline='') as stream:
        return list(csv.DictReader(line for line in stream if not line.startswith('#')))


def table(prefix, name):
    return prefix.with_name(f'{prefix.name}_{name}.csv')


def run_cli(label, args):
    result = subprocess.run([sys.executable, '-B', '-m', 'filescan.commands.cli', *map(str, args)],
                            capture_output=True, encoding='utf-8', timeout=120,
                            env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
    label.with_suffix('.stdout.txt').write_text(result.stdout, encoding='utf-8')
    label.with_suffix('.stderr.txt').write_text(result.stderr, encoding='utf-8')
    check(result.returncode == 0, f'{label.name} exited {result.returncode}: {result.stderr.strip()}')
    return result.stdout


def semantic_search(root, query, prefix, *, with_coverage):
    args = ['search', root, query, '--nodes', table(prefix, 'nodes'), '--edges', table(prefix, 'edges')]
    if with_coverage:
        args += ['--coverage', prefix.with_name(prefix.name + '_coverage.json')]
    output = run_cli(prefix.with_name(prefix.name + '-search'), args)
    rows = re.findall(r'^\[([A-Z]+)\]\s+(.+):(\d+)$', output, flags=re.MULTILINE)
    return [{'relation': relation, 'path': Path(path).resolve().relative_to(root).as_posix(), 'line': int(line)}
            for relation, path, line in rows]


def verify_case(language, destination, options):
    from filescan.language_scan import LANGUAGE_EXTENSIONS

    fixture = destination / language
    fixture.mkdir()
    root = fixture / language
    copytree(Path(__file__).resolve().parent / language, root)
    main_name, query, expected, extra_name, extra_source = CASES[language]
    extensions = LANGUAGE_EXTENSIONS.get(language, {'.py'})
    manifest = fixture / 'inputs.json'

    flags = []
    if language in ('javascript', 'typescript', 'tsx'):
        flags += ['--node', options.node, '--typescript', options.typescript]
        if language == 'typescript':
            flags += ['--config', root / 'tsconfig.json']
        if language == 'javascript' and options.lsp_config:
            flags += ['--lsp-config', options.lsp_config]
    elif language == 'go':
        flags += ['--go', options.go]
    elif language == 'cpp':
        flags += ['--compile-commands', fixture]

    def write_manifest():
        paths = sorted(str(file) for file in root.rglob('*') if file.is_file() and file.suffix in extensions)
        manifest.write_text(json.dumps(paths), encoding='utf-8')
        if language == 'cpp':
            commands = [{'directory': str(root), 'file': Path(path).name,
                         'arguments': ['clang++', '-std=c++20', '-I.', '-c', Path(path).name,
                                       '-o', Path(path).with_suffix('.o').name]}
                        for path in paths if Path(path).suffix == '.cpp']
            (fixture / 'compile_commands.json').write_text(json.dumps(commands), encoding='utf-8')

    def scan(name):
        write_manifest()
        prefix = fixture / name
        command = (['scan', root, '--ast-only'] if language == 'python' else
                   ['scan-language', root, '--language', language, '--inputs', manifest, *flags])
        run_cli(prefix, [*command, '-o', prefix])
        nodes = csv_rows(table(prefix, 'nodes'))
        edges = csv_rows(table(prefix, 'edges'))
        return prefix, nodes, edges

    base, nodes, edges = scan('candidate')
    candidate_search = semantic_search(root, query, base, with_coverage=language != 'python')
    check(any(row['relation'] == expected for row in candidate_search), f'{language}: missing {expected} for {query}')

    native = fixture / 'meta-ast'
    run_cli(native, ['capture-meta-ast', root, '--inputs', manifest, '--executable', options.meta_ast, '-o', native])
    native_search = semantic_search(root, query, native, with_coverage=True)
    native_receipt = json.loads(native.with_name('meta-ast_coverage.json').read_text(encoding='utf-8'))

    names = {(row['name'], row['qualified_name']) for row in nodes}
    call_kinds = Counter(edge['relation'] for edge in edges)
    if language in ('python', 'javascript', 'typescript', 'rust', 'ruby', 'go'):
        method = 'Run' if language == 'go' else 'run'
        separator = '#' if language == 'ruby' else '.'
        for parent in ('Worker', 'Other'):
            check(any(name == method and qualified.endswith(f'{parent}{separator}{method}')
                      for name, qualified in names), f'{language}: {parent} method ownership missing')
    if language == 'javascript':
        by_site = {(row['path'], row['line']): row['relation'] for row in candidate_search}
        check(by_site.get(('app.js', 5)) == 'UNKNOWN' and by_site.get(('app.js', 6)) == 'CALLS'
              and by_site.get(('common.cjs', 3)) == 'CALLS', 'javascript: imprecise call-site search')
        coverage = json.loads(base.with_name('candidate_coverage.json').read_text(encoding='utf-8'))
        if options.lsp_config:
            statuses = Counter(row['status'] for row in coverage['backend']['lsp']['calls'])
            check(statuses == {'matched': 2, 'unresolved': 1}, f'JavaScript LSP bindings: {statuses}')
    if language == 'cpp':
        by_id = {row['id']: row for row in nodes}
        signatures = [by_id[edge['target']]['signature'] for edge in edges if edge['relation'] == 'calls']
        check(call_kinds['defines'] == 2 and signatures == ['int (int)'], 'cpp: incorrect overload binding')
    if language in ('rust', 'ruby'):
        coverage = json.loads(base.with_name('candidate_coverage.json').read_text(encoding='utf-8'))
        check(coverage['diagnostics'] and call_kinds['calls'] == 0 and call_kinds['imports'] == 1,
              f'{language}: structural coverage must report the missing call binding')

    main = root / main_name
    original = main.read_bytes()
    extra = root / extra_name
    try:
        main.write_bytes(b'\n' + original)
        modified, changed_nodes, _ = scan('modified')
        baseline_lines = [int(row['lineno']) for row in nodes if row['module_path'] == main_name and row['lineno']]
        changed_lines = [int(row['lineno']) for row in changed_nodes if row['module_path'] == main_name and row['lineno']]
        check(changed_lines == [line + 1 for line in baseline_lines], f'{language}: modified positions did not refresh')
        if language != 'python':
            from filescan.coverage import read_coverage

            try:
                read_coverage(base.with_name('candidate_coverage.json'), root, table(base, 'nodes'), table(base, 'edges'))
            except ValueError as error:
                check('source bytes changed' in str(error), f'{language}: unexpected stale receipt error: {error}')
            else:
                raise ValueError(f'{language}: stale receipt was accepted')
        extra.write_text(extra_source, encoding='utf-8')
        _, added_nodes, _ = scan('added')
        check(any(row['module_path'] == extra_name and row['name'].lower() == 'extra' for row in added_nodes),
              f'{language}: new input symbol missing')
        extra.unlink()
        deleted, deleted_nodes, _ = scan('deleted')
        check(all(row['module_path'] != extra_name for row in deleted_nodes), f'{language}: deleted input retained')
        check(all(table(modified, part).read_bytes() == table(deleted, part).read_bytes()
                  for part in ('nodes', 'edges')), f'{language}: full refresh output differs for identical source inputs')
    finally:
        main.write_bytes(original)
        extra.unlink(missing_ok=True)
        write_manifest()

    result = {'candidate_nodes': len(nodes), 'candidate_relations': dict(call_kinds), 'candidate_search': candidate_search,
              'meta_ast_nodes': len(csv_rows(table(native, 'nodes'))), 'meta_ast_search': native_search,
              'meta_ast_projection': native_receipt.get('projection', {}), 'full_refresh': 'passed'}
    lsp_config = {'javascript': options.lsp_config, 'rust': options.rust_lsp_config, 'ruby': options.ruby_lsp_config}.get(language)
    if lsp_config:
        if language != 'javascript':
            lsp = fixture / 'candidate-lsp'
            run_cli(lsp, ['scan-language', root, '--language', language, '--inputs', manifest, '--lsp-config', lsp_config, '-o', lsp])
            lsp_hits = semantic_search(root, 'bump', lsp, with_coverage=True)
            calls = [row for row in lsp_hits if row['relation'] == 'CALLS']
            check(len(calls) == 1 and calls[0]['path'] == main_name, f'{language}: expected exactly one bound call')
            coverage = json.loads(lsp.with_name('candidate-lsp_coverage.json').read_text(encoding='utf-8'))
            counters = Counter(call['status'] for call in coverage['backend']['lsp']['calls'])
            expected = {'supplemented': 1, 'unresolved': 1} if language == 'ruby' else {'supplemented': 1}
            check(counters == expected, f'{language}: unexpected LSP bindings: {counters}')
            result['lsp_search'] = lsp_hits
        settings = json.loads(lsp_config.read_text(encoding='utf-8-sig'))
        result['lsp'] = verify_incremental_lsp(language, root, settings)
    return result


def verify_incremental_lsp(language, root, settings):
    from filescan.language_scan import SourcePositions
    from filescan.lsp_backend import _file_uri, _position, language_server

    helper_name, call, change = LSP_CASES[language]
    fixture = root / CASES[language][0]
    helper = root / helper_name
    uri = fixture.as_uri()
    original = fixture.read_bytes()
    document = {'uri': uri}
    with language_server(settings['command'], root, 30) as server:
        info = server.initialize(root, settings.get('initializationOptions'))
        capabilities = info['capabilities']
        synchronization = capabilities['textDocumentSync']
        check((synchronization.get('change') if isinstance(synchronization, dict) else synchronization) == 2,
              'the selected LSP must advertise incremental document synchronization')
        for path in (fixture, helper):
            server.notify('textDocument/didOpen', {'textDocument': {'uri': path.as_uri(), 'languageId': language,
                                                                  'version': 1, 'text': path.read_text(encoding='utf-8')}})
        server.wait_for_workspace(info)
        names = server.request('textDocument/documentSymbol', {'textDocument': document})
        check({'Worker', 'Other'} <= symbol_names(names), 'LSP class symbols missing')
        references = server.request('textDocument/references', {'textDocument': document,
                                    'position': _position(SourcePositions(original), original.index(call), server.encoding),
                                    'context': {'includeDeclaration': True}}) or []
        cross_file = any(_file_uri(item['uri']) == helper for item in references)
        check(cross_file, 'LSP cross-file reference missing')
        eof = {'line': original.count(b'\n'), 'character': 0}
        server.notify('textDocument/didChange', {'textDocument': {**document, 'version': 2}, 'contentChanges': [
            {'range': {'start': eof, 'end': eof}, 'text': change},
        ]})
        changed = server.request('textDocument/documentSymbol', {'textDocument': document})
        check(any(item['name'] == 'added' for item in changed), 'LSP didChange did not refresh the open document')
    check(fixture.read_bytes() == original, 'LSP wrote to the fixture')
    return {'incremental_did_change': 'passed', 'reference_count': len(references), 'cross_file_reference': cross_file,
            'server': info.get('serverInfo'), 'position_encoding': server.encoding}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('node', 'typescript', 'go', 'meta-ast', 'output', 'lsp-config', 'rust-lsp-config', 'ruby-lsp-config'):
        parser.add_argument('--' + option, type=lambda value: Path(value).resolve(), required=not option.endswith('lsp-config'))
    options = parser.parse_args()
    options.output.mkdir(parents=True, exist_ok=True)
    destination = Path(mkdtemp(prefix='language-verification-', dir=options.output))
    results, failures = {}, {}
    for language in CASES:
        try:
            results[language] = verify_case(language, destination, options)
            print(f'{language}: passed', flush=True)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            failures[language] = str(error)
            print(f'{language}: {error}', file=sys.stderr, flush=True)
    report = destination / 'verification.json'
    report.write_text(json.dumps({'results': results, 'failures': failures}, indent=2) + '\n', encoding='utf-8')
    print(report, flush=True)
    return bool(failures)


if __name__ == '__main__':
    raise SystemExit(main())
