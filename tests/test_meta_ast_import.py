"""Portable producer/coverage regressions; no native parser is executed by tests."""
import csv
import json
from pathlib import Path
import subprocess

import pytest

from filescan.coverage import read_coverage, sha256
from filescan.meta_ast_import import CAP, _capture_graph, import_recorded_graphs


@pytest.fixture
def sample(tmp_path):
    root = tmp_path / 'source'
    root.mkdir()
    source = root / 'example.h'
    source.write_bytes(b'int ordinary(void);\n')
    graph = tmp_path / 'graph.json'
    raw = {
        'schema_version': 2,
        'nodes': [
            {'id': 0, 'kind': 'file', 'path': str(source), 'language': 'c'},
            {'id': 1, 'kind': 'symbol', 'file_path': str(source), 'name': 'ordinary',
             'symbol_kind': 'declaration', 'source_range': {
                 'byte_start': 0, 'byte_end': 19,
                 'start': {'line': 0, 'column': 0}, 'end': {'line': 0, 'column': 19}}},
        ],
        'edges': [{'source': 0, 'target': 1, 'kind': 'ownership', 'confidence': 1.0}],
    }
    graph.write_text(json.dumps(raw), encoding='utf-8')
    return root, source, graph, tmp_path / 'result'


def test_saved_graph_without_run_evidence_stays_unverified(sample):
    root, source, graph, prefix = sample
    assert import_recorded_graphs(root, [source], [graph], prefix) == 3
    receipt = json.loads(prefix.with_name('result_coverage.json').read_text())
    assert receipt['status'] == 'unverified'
    assert receipt['analysis_success'] is False
    assert receipt['coverage_status'] == 'complete'
    assert 'ordinary' in prefix.with_name('result_nodes.csv').read_text()


def test_dataflow_projection_keeps_references_and_rejects_unknown_kinds(sample, capsys):
    root, source, graph, prefix = sample
    raw = json.loads(graph.read_text())
    raw['nodes'].append({'id': 2, 'kind': 'data', 'name': 'value', 'data_scope': 'parameter'})
    raw['edges'].extend([
        {'source': 2, 'target': 1, 'kind': 'flow', 'confidence': 0.9},
        {'source': 0, 'target': 1, 'kind': 'reference', 'confidence': 1.0},
    ])
    graph.write_text(json.dumps(raw), encoding='utf-8')

    assert import_recorded_graphs(root, [source], [graph], prefix) == 3
    assert 'Projection omitted 1 data nodes and 1 flow edges.' in capsys.readouterr().out
    edges = prefix.with_name('result_edges.csv')
    nodes = prefix.with_name('result_nodes.csv')
    receipt = read_coverage(prefix.with_name('result_coverage.json'), root, nodes, edges)
    assert receipt['projection'] == {'omitted_data_nodes': 1, 'omitted_flow_edges': 1}
    with edges.open(encoding='utf-8', newline='') as stream:
        rows = csv.DictReader(line for line in stream if not line.startswith('#'))
        assert {(row['relation'], row['upstream_kind']) for row in rows} == {
            ('contains', 'ownership'), ('references', 'reference'),
        }

    raw['edges'][-1]['kind'] = 'unknown_edge'
    graph.write_text(json.dumps(raw), encoding='utf-8')
    with pytest.raises(ValueError, match='Unexpected source edge kind: unknown_edge'):
        import_recorded_graphs(root, [source], [graph], prefix.with_name('bad_edge'))
    raw['edges'][-1]['kind'] = 'reference'
    raw['nodes'][-1]['kind'] = 'unknown_node'
    graph.write_text(json.dumps(raw), encoding='utf-8')
    with pytest.raises(ValueError, match='Unexpected source node kind: unknown_node'):
        import_recorded_graphs(root, [source], [graph], prefix.with_name('bad_node'))
    assert not prefix.with_name('bad_edge_coverage.json').exists()
    assert not prefix.with_name('bad_node_coverage.json').exists()


def test_external_import_is_reported_without_fabricating_a_source_file(sample):
    root, source, graph, prefix = sample
    raw = json.loads(graph.read_text())
    raw['nodes'].append({'id': 2, 'kind': 'external', 'path': '@helper', 'language': 'typescript'})
    raw['edges'].append({'source': 0, 'target': 2, 'kind': 'import', 'confidence': 1.0})
    graph.write_text(json.dumps(raw), encoding='utf-8')

    assert import_recorded_graphs(root, [source], [graph], prefix) == 3
    receipt = json.loads(prefix.with_name('result_coverage.json').read_text())
    assert receipt['projection']['external_dependencies'] == ['@helper']
    assert receipt['projection']['omitted_external_imports'] == 1
    assert '@helper' not in prefix.with_name('result_nodes.csv').read_text()

    raw['edges'][-1]['kind'] = 'reference'
    graph.write_text(json.dumps(raw), encoding='utf-8')
    with pytest.raises(ValueError, match='Unexpected external node in reference edge'):
        import_recorded_graphs(root, [source], [graph], prefix)


def test_mixed_coverage_preserves_supported_graph(sample):
    root, source, graph, prefix = sample
    other = root / 'Widget.cs'
    other.write_text('class Widget {}', encoding='utf-8')
    assert import_recorded_graphs(root, [source, other], [graph], prefix) == 3
    receipt = json.loads(prefix.with_name('result_coverage.json').read_text())
    assert receipt['coverage_status'] == 'partial'
    assert receipt['counts'] == {'requested': 2, 'included': 1, 'skipped': 1, 'unknown': 0}
    assert receipt['files'][1]['state'] == 'skipped'
    assert receipt['files'][1]['language'] is None
    assert 'ordinary' in prefix.with_name('result_nodes.csv').read_text()


def test_pure_unsupported_input_does_not_export_tables(sample):
    root, _, _, prefix = sample
    other = root / 'Widget.cs'
    other.write_text('class Widget {}', encoding='utf-8')
    empty = root.parent / 'empty.json'
    empty.write_text(json.dumps({'schema_version': 2, 'nodes': [], 'edges': []}))
    assert import_recorded_graphs(root, [other], [empty], prefix) == 2
    assert not prefix.with_name('result_nodes.csv').exists()
    receipt = json.loads(prefix.with_name('result_coverage.json').read_text())
    assert receipt['status'] == 'unsupported_inputs'
    assert not receipt['analysis_success']


def capture_with_mock(sample, monkeypatch, mode='success'):
    root, source, graph, prefix = sample

    def producer(command, **kwargs):
        target = Path(command[-1])
        target.write_bytes(graph.read_bytes())
        if mode == 'timeout':
            raise subprocess.TimeoutExpired(command, kwargs['timeout'])
        if mode == 'drift':
            source.write_bytes(source.read_bytes().replace(b'ordinary', b'renamedx'))
        return subprocess.CompletedProcess(command, 7 if mode == 'fail' else 0, b'', b'')

    monkeypatch.setattr(subprocess, 'run', producer)
    return _capture_graph(root, [source], prefix,
                          lambda output: ['controlled-test-producer', str(output)],
                          capture_kind='controlled-substitute', timeout=1)


def test_controlled_capture_is_not_certified_as_native(sample, monkeypatch):
    root, source, _, prefix = sample
    graph, evidence = capture_with_mock(sample, monkeypatch)
    record = json.loads(evidence.read_text())
    assert record['sources_before'] == record['sources_after'] == {str(source): sha256(source)}
    assert record['graphs'] == {str(graph): sha256(graph)}
    assert import_recorded_graphs(root, [source], [graph], prefix, evidence) == 3
    receipt = json.loads(prefix.with_name('result_coverage.json').read_text())
    assert receipt['source_provenance']['hash_comparison'] == 'matched'
    assert receipt['status'] == 'unverified'


@pytest.mark.parametrize('mode', ['fail', 'timeout', 'drift'])
def test_failed_or_drifting_capture_has_no_success_evidence(sample, monkeypatch, mode):
    _, _, _, prefix = sample
    with pytest.raises(ValueError, match='capture failed'):
        capture_with_mock(sample, monkeypatch, mode)
    run_dir, = prefix.parent.glob('result-run-*')
    assert (run_dir / 'failure.json').exists()
    assert not (run_dir / 'run-evidence.json').exists()


def test_equal_length_rename_rejected_against_captured_input(sample, monkeypatch):
    root, source, _, prefix = sample
    graph, evidence = capture_with_mock(sample, monkeypatch)
    old = source.read_bytes()
    renamed = old.replace(b'ordinary', b'renamedx')
    assert len(old) == len(renamed) and old.count(b'\n') == renamed.count(b'\n')
    source.write_bytes(renamed)
    with pytest.raises(ValueError, match='source differs'):
        import_recorded_graphs(root, [source], [graph], prefix, evidence)
    assert not prefix.with_name('result_coverage.json').exists()


def test_failed_run_record_cannot_certify_matching_bytes(sample, monkeypatch):
    root, source, _, prefix = sample
    graph, evidence = capture_with_mock(sample, monkeypatch)
    record = json.loads(evidence.read_text())
    record['capture_status'] = 'failed'
    evidence.write_text(json.dumps(record))
    with pytest.raises(ValueError, match='successful producer'):
        import_recorded_graphs(root, [source], [graph], prefix, evidence)


def test_receipt_is_bound_to_exact_table_bytes(sample):
    root, source, graph, prefix = sample
    import_recorded_graphs(root, [source], [graph], prefix)
    nodes = prefix.with_name('result_nodes.csv')
    edges = prefix.with_name('result_edges.csv')
    receipt = prefix.with_name('result_coverage.json')
    read_coverage(receipt, root, nodes, edges)
    nodes.write_bytes(nodes.read_bytes() + b'\n')
    with pytest.raises(ValueError, match='graph table does not match'):
        read_coverage(receipt, root, nodes, edges)


def test_graph_sources_must_belong_to_explicit_manifest(sample):
    root, source, graph, prefix = sample
    other = root / 'other.h'
    other.write_text('int other(void);')
    with pytest.raises(ValueError, match='outside explicit input manifest'):
        import_recorded_graphs(root, [other], [graph], prefix)
    assert not prefix.with_name('result_coverage.json').exists()

@pytest.mark.parametrize('change', [{'byte_start': -1}, {'byte_end': 9999}, {'start': {'line': 3, 'column': 0}}])
def test_invalid_source_range_is_rejected(sample, change):
    root, source, graph, prefix = sample
    raw = json.loads(graph.read_text())
    raw['nodes'][1]['source_range'].update(change)
    graph.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match='range'):
        import_recorded_graphs(root, [source], [graph], prefix)
    assert not prefix.with_name('result_nodes.csv').exists()


def test_optimized_cli_does_not_skip_source_range_validation(sample):
    import os
    import sys
    root, source, graph, prefix = sample
    raw = json.loads(graph.read_text())
    raw['nodes'][1]['source_range']['byte_end'] = 9999
    graph.write_text(json.dumps(raw))
    manifest = root.parent / 'inputs.json'
    manifest.write_text(json.dumps([str(source)]))
    env = os.environ.copy()
    env['PYTHONPATH'] = str(Path(__file__).resolve().parents[1] / 'src')
    result = subprocess.run([
        sys.executable, '-B', '-O', '-m', 'filescan.commands.cli', 'import-meta-ast',
        str(root), '--inputs', str(manifest), '--graph', str(graph), '-o', str(prefix),
    ], capture_output=True, text=True, env=env, timeout=10)
    assert result.returncode != 0
    assert 'Invalid source byte range' in result.stderr
    assert not prefix.with_name('result_nodes.csv').exists()

@pytest.mark.skipif(__import__('os').name == 'nt', reason='distinct case-sensitive files require a POSIX filesystem')
def test_case_distinct_sources_do_not_share_coverage_key(tmp_path):
    from filescan.meta_ast_import import assess
    upper, lower = tmp_path / 'A.h', tmp_path / 'a.h'
    upper.write_text('int upper(void);')
    lower.write_text('int lower(void);')
    result = assess([upper, lower], [{'nodes': [{'kind': 'file', 'path': str(upper), 'language': 'c'}]}])
    assert [row['state'] for row in result['files']] == ['included', 'unknown']
    assert result['counts']['included'] == 1


@pytest.mark.skipif(__import__('os').name != 'nt', reason='case-insensitive lookup is Windows-specific')
def test_windows_case_alias_retains_file_lookup(sample):
    from filescan.meta_ast_import import assess
    _, source, _, _ = sample
    result = assess([source], [{'nodes': [{'kind': 'file', 'path': str(source).upper(), 'language': 'c'}]}])
    assert result['files'][0]['state'] == 'included'
