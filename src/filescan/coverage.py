"""Read explicitly supplied coverage evidence for existing graph tables."""
import hashlib
import json
from pathlib import Path


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def bind_coverage(report, root, nodes=None, edges=None):
    """Bind recorded evidence to its actual root, sources and exported tables."""
    result = json.loads(json.dumps(report))
    provenance = result.setdefault('source_provenance', {
        'status': 'unverified', 'reason': 'missing_native_run_input_evidence'})
    if provenance['status'] != 'matched' and result['counts']['included']:
        result['coverage_status'] = result.get('coverage_status', result['status'])
        result['status'] = 'unverified'
        result['analysis_success'] = False
    result['binding'] = {
        'root': str(Path(root).resolve()),
        'sources': {row['path']: sha256(row['path']) for row in result['files']},
        'tables': {name: sha256(path) for name, path in (('nodes', nodes), ('edges', edges)) if path is not None},
    }
    return result


def read_coverage(path, root, nodes, edges):
    report = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    binding = report['binding']
    root = Path(root).resolve()
    if Path(binding['root']).resolve() != root:
        raise ValueError('scan root does not match receipt')
    rows = report['files']
    if not isinstance(rows, list) or not rows:
        raise ValueError('receipt has no explicit input list')
    seen = set()
    counts = {'requested': len(rows), 'included': 0, 'skipped': 0, 'unknown': 0}
    for row in rows:
        source = Path(row['path']).resolve()
        state = row['state']
        if state not in ('included', 'skipped', 'unknown'):
            raise ValueError('unknown coverage state')
        if not source.is_relative_to(root) or source in seen:
            raise ValueError('input outside scan root or duplicate input')
        seen.add(source)
        if sha256(source) != binding['sources'][row['path']]:
            raise ValueError('source bytes changed: '+str(source))
        counts[state] += 1
    if counts != report['counts']:
        raise ValueError('coverage counts do not match file list')
    expected = ('complete' if counts['included'] == len(rows) else
                'partial' if counts['included'] else
                'unsupported_inputs' if counts['skipped'] == len(rows) else 'unverified')
    provenance = report.get('source_provenance')
    if not isinstance(provenance, dict) or provenance.get('status') not in ('matched', 'unverified'):
        raise ValueError('receipt lacks valid source provenance')
    if provenance['status'] != 'matched' and counts['included']:
        expected = 'unverified'
    if report['status'] != expected or report['analysis_success'] != (expected == 'complete'):
        raise ValueError('coverage status does not match file list')
    if report['tables_available'] != bool(counts['included']):
        raise ValueError('table availability does not match coverage')
    if report['tables_available']:
        for name, table in (('nodes', nodes), ('edges', edges)):
            if sha256(table) != binding['tables'][name]:
                raise ValueError('graph table does not match receipt: '+name)
    return report


def print_coverage(report, root):
    counts = report['counts']
    print('[COVERAGE '+report['status'].upper()+'] '+
          f"{counts['included']}/{counts['requested']} inputs included; " +
          f"{counts['skipped']} skipped; {counts['unknown']} unknown")
    print('Coverage applies to the receipt input list, not every file under the search root.')
    projection = report.get('projection')
    if projection and (projection['omitted_data_nodes'] or projection['omitted_flow_edges']):
        print(f"Projection omitted {projection['omitted_data_nodes']} data nodes and "
              f"{projection['omitted_flow_edges']} flow edges.")
    if projection and projection.get('omitted_external_nodes'):
        print(f"Projection omitted {projection['omitted_external_nodes']} external dependency nodes and "
              f"{projection['omitted_external_imports']} unresolved import edges.")
    if report.get('coverage_status'):
        print('Input inclusion: '+report['coverage_status'].upper()+' (not source-version verification)')
    provenance = report['source_provenance']
    print('Source provenance: '+provenance['status']+' ('+provenance.get('reason', 'native_run_input_hashes_match')+')')
    if provenance['status'] != 'matched' and report['counts']['included']:
        print('Historical graph symbols are not verified against current source bytes.')
    for row in report['files']:
        if row['state'] != 'included':
            path = Path(row['path']).resolve()
            language = row.get('language') or 'unknown language'
            print(f"  {row['state']}: {path.relative_to(root)} [{path.suffix or '<no suffix>'}; {language}] {row['reason']}")
