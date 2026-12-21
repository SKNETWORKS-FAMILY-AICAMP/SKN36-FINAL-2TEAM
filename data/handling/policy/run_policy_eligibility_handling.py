"""Run DH-043 structural handling; official review remains a hard gate."""
import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

import yaml

from data.common.manifest import file_entry, new_run_id, read_json, write_json_atomic
from data.common.metadata import generate_metadata
from data.common.promotion import DATA, require, safe, staging, token, verify
from data.common.validation import read_records
from data.handling.policy import handle_policy_eligibility as h

DATASET = 'policy_eligibility'
CONFIG = 'configs/policy_eligibility.yaml'
EXPECTED = {
    'youth_policy': {'policy_master.jsonl', 'policy_region_mapping.parquet'},
    'loan_products': {'loan_products.parquet'},
    'public_rental_notices': {'public_rental_notices.parquet'},
}


def load_inputs(root):
    cfg = yaml.safe_load(safe(root, CONFIG).read_text(encoding='utf-8'))
    require(cfg['dataset_id'] == DATASET and cfg['rule_version'] == h.VERSION, 'Configuration mismatch')
    require(set(cfg['upstream']) == set(EXPECTED), 'Unexpected datasets')
    inputs = [CONFIG, 'handling/policy/handle_policy_eligibility.py', 'handling/policy/run_policy_eligibility_handling.py']
    paths, rows = {}, {}
    for dataset, spec in sorted(cfg['upstream'].items()):
        run = token(spec['run_id'])
        require(set(spec['files']) == EXPECTED[dataset] and len(spec['files']) == len(EXPECTED[dataset]), 'Unexpected files')
        meta = Path('validation') / dataset / 'handling' / 'runs' / run
        mp, rp = [(meta / n).as_posix() for n in ('manifest.json', 'validation_report.json')]
        manifest, report = read_json(safe(root, mp)), read_json(safe(root, rp))
        for d in (manifest, report):
            require(d['dataset_id'] == dataset and d['run_id'] == run, 'Upstream identity mismatch')
        require(manifest['status'] == 'PENDING_APPROVAL' and report['status'] in {'PASS', 'WARNING'}, 'Upstream not ready for internal review')
        require(all(report.get(k) == 'PASS' for k in ('file_integrity', 'pytest_status', 'reproducibility', 'lineage_integrity')), 'Upstream quality check failed')
        require(report.get('service_eligibility') == 'PENDING', 'Unexpected upstream approval state')
        entries = {e['path']: e for e in manifest['outputs']}
        require(len(entries) == len(manifest['outputs']), 'Duplicate manifest entries')
        inputs.extend([mp, rp])
        for name in sorted(spec['files']):
            path = (staging(dataset, run) / name).as_posix()
            verify(root, [entries[path]])
            records = read_records(safe(root, path))
            check = report['results'][name]
            require(check['status'] == 'PASS' and check['records'] == len(records) and records, 'Upstream count or validation mismatch')
            paths[name], rows[name] = path, records
            inputs.append(path)
    return cfg, inputs, paths, rows


def relations_for(output, rows, paths, outpath):
    policy = h.unique(rows['policy_master.jsonl'], 'policy_id')
    region = h.unique(rows['policy_region_mapping.parquet'], 'policy_id')
    loan = h.unique(rows['loan_products.parquet'], 'product_id')
    notice = h.unique(rows['public_rental_notices.parquet'], 'notice_id')
    edges = []
    for row in output:
        def edge(name, src, kind):
            edges.append(dict(output_file=outpath, handled_record_id=row['handled_record_id'],
                              input_file=paths[name], input_record_id=src['handled_record_id'], relation_type=kind))
        key, kind = row['subject_id'], row['subject_type']
        if kind == 'PUBLIC_RENTAL_NOTICE':
            edge('public_rental_notices.parquet', notice[key], 'SOURCE_RECORD')
        else:
            pid = row['policy_id']
            if kind == 'LOAN':
                edge('loan_products.parquet', loan[key], 'SOURCE_RECORD')
            edge('policy_master.jsonl', policy[pid], 'SOURCE_RECORD' if kind == 'POLICY' else 'POLICY_REFERENCE')
            edge('policy_region_mapping.parquet', region[pid], 'REGION_REFERENCE')
            for ancestor in row['ancestor_policy_ids']:
                edge('policy_master.jsonl', policy[ancestor], 'INHERITANCE_REFERENCE')
    return edges


def normalized_lineage(path, outpath):
    return Counter((r['handled_record_id'], r['input_file'], r['input_record_id'], r['relation_type'])
                   for r in read_records(path) if r['output_file'] == outpath)


def execute(actor, run=None, previous=None, run_tests=False, root=DATA):
    root = Path(root).resolve()
    run = token(run or new_run_id())
    require(actor.strip(), 'Actor required')
    cfg, inputs, paths, rows = load_inputs(root)
    snapshots = [file_entry(safe(root, p), root) for p in inputs]
    base = staging(DATASET, run)
    outpath = (base / h.OUTPUT).as_posix()
    folder = root / 'validation' / DATASET / 'handling' / 'runs' / run
    require(not (root / base).exists() and not folder.exists(), 'Existing run')
    if previous:
        previous = token(previous)
        require(previous != run, 'Same run')
        pm = read_json(root / 'validation' / DATASET / 'handling' / 'runs' / previous / 'manifest.json')
        require(pm['dataset_id'] == DATASET and pm['run_id'] == previous and pm['inputs'] == snapshots, 'Previous inputs differ')
        verify(root, pm['outputs'])
    output = h.build(rows['policy_master.jsonl'], rows['policy_region_mapping.parquet'], rows['loan_products.parquet'], rows['public_rental_notices.parquet'])
    expected = sum(len(rows[n]) for n in ('policy_master.jsonl', 'loan_products.parquet', 'public_rental_notices.parquet'))
    require(len(output) == expected and len({r['rule_id'] for r in output}) == expected, 'Output count/ID mismatch')
    require(all(r['eligibility_result'] == 'UNKNOWN' and not r['decision_enabled'] and not r['service_eligible'] and not r['official_basis_verified'] for r in output), 'Unsafe decision')
    out = safe(root, outpath)
    out.parent.mkdir(parents=True, exist_ok=False)
    out.write_bytes(''.join(json.dumps(r, ensure_ascii=False, sort_keys=True, allow_nan=False) + '\n' for r in output).encode('utf-8'))
    require(read_records(out) == output, 'Output round-trip mismatch')
    edges = relations_for(output, rows, paths, outpath)
    # Compare exact input versions again before producing provenance.
    verify(root, snapshots)
    test_status = 'NOT_RUN'
    if run_tests:
        test_status = 'PASS' if subprocess.run([sys.executable, '-m', 'pytest', 'data/tests/test_policy_eligibility_handling.py', '-q', '-p', 'no:cacheprovider'], cwd=root.parent, check=False).returncode == 0 else 'FAIL'
    warnings = [
        'Structural candidates only; original official texts have not been independently verified.',
        'All rules are UNKNOWN and decision_enabled=false; upstream approval remains pending.',
        'Public rental eligibility must be taken from each official notice, not inferred from policy master.',
        'Age scope, track precedence, textual exceptions, duplicate-support semantics and external reference values require review.',
    ]
    report = generate_metadata(DATASET, run, inputs, [h.OUTPUT], root=root, actor=actor,
        id_columns={**{p: 'handled_record_id' for p in paths.values()}, outpath: 'handled_record_id'},
        relations=edges, results={h.OUTPUT: {'status': 'PASS', 'records': expected, 'errors': {}}},
        features={'DH-043': [h.OUTPUT]}, previous_run=previous, pytest_status=test_status, warnings=warnings,
        definitions=[('conditions', 'Source track/condition tree; original qualifiers retained', 'Internal review only'), ('eligibility_result', 'Always UNKNOWN until official review', 'Prevent unsafe automatic decisions')])
    lineage_path = root / base / 'lineage.parquet'
    current_lineage = normalized_lineage(lineage_path, outpath)
    require(sum(current_lineage.values()) == len(edges), 'Unexpected lineage rows')
    lineage_repro = 'NOT_RUN'
    if previous:
        prevbase = staging(DATASET, previous)
        old = normalized_lineage(root / prevbase / 'lineage.parquet', (prevbase / h.OUTPUT).as_posix())
        lineage_repro = 'PASS' if old == current_lineage else 'FAIL'
    # Pending approval has no review fingerprint yet. Finalize the report with a hard gate
    # recognized by common validation.check_quality, before any review may begin.
    report['official_condition_review'] = 'BLOCKED'
    report['lineage_reproducibility'] = lineage_repro
    if lineage_repro == 'FAIL': report['status'] = 'FAIL'
    write_json_atomic(folder / 'validation_report.json', report)
    summary = {'run_id': run, 'upstream': cfg['upstream'], 'records': len(output),
               'subject_counts': dict(Counter(r['subject_type'] for r in output)),
               'track_count': sum(len(r['conditions']['tracks']) for r in output if r['conditions']),
               'review_reasons': dict(Counter(x for r in output for x in r['review_reasons'])),
               'lineage_rows': len(edges), 'decision_enabled_count': 0,
               'official_basis_verified_count': 0, 'service_eligible_count': 0}
    write_json_atomic(folder / 'policy_eligibility_summary.json', summary)
    write_json_atomic(folder / 'reproducibility_check.json', {'previous_run_id': previous, 'run_id': run, 'data_files': report['reproducibility'], 'lineage': lineage_repro})
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print('FILE INTEGRITY:', report['file_integrity'], '| TESTS:', test_status, '| DATA REPRO:', report['reproducibility'], '| LINEAGE REPRO:', lineage_repro)
    print('OFFICIAL CONDITION REVIEW: BLOCKED | SERVICE ELIGIBILITY: PENDING')
    if report['status'] == 'FAIL' or (previous and (report['reproducibility'] != 'PASS' or lineage_repro != 'PASS')):
        raise ValueError('Quality or reproducibility failed')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--actor', required=True)
    parser.add_argument('--run-id')
    parser.add_argument('--previous-run')
    parser.add_argument('--run-tests', action='store_true')
    args = parser.parse_args()
    execute(args.actor, args.run_id, args.previous_run, args.run_tests)


if __name__ == '__main__':
    main()
