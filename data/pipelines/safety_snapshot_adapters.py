"""Validate four existing local safety candidate references; never recompute or publish.

Read only the exact safety manifest, selected output Parquet files and two geography
outputs. Raw CCTV/bell files and GTFS are not opened. Python 3.11+.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

from data.pipelines import plan_update_batch as planner

SNAPSHOT_TASKS = {
    'crime_city_reference': 'crime_city_reference.parquet',
    'crime_district_reference': 'crime_district_reference.parquet',
    'police_district_reference': 'police_district_reference.parquet',
    'safety_aggregate_features': 'safety_dong_features_candidate.parquet',
}
LIGHTS = {'security_lights', 'street_lights'}
GEOGRAPHY = ('admin_region_master.parquet', 'admin_region_boundary.parquet')
COUNT_COLS = ('cctv_observed_record_count', 'cctv_observed_unit_count', 'emergency_bells_observed_record_count')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def indexed(entries):
    require(isinstance(entries, list) and bool(entries), 'SAFETY_MANIFEST_ENTRIES_INVALID')
    result = {}
    for entry in entries:
        require(isinstance(entry, dict) and isinstance(entry.get('path'), str)
                and isinstance(entry.get('sha256'), str) and planner.SHA.fullmatch(entry['sha256'])
                and type(entry.get('bytes')) is int and entry['bytes'] >= 0, 'SAFETY_MANIFEST_ENTRY_INVALID')
        path = entry['path']
        require(path not in result, 'SAFETY_DUPLICATE_MANIFEST_PATH')
        require(not any(t in path.casefold() for t in (*LIGHTS, 'gtfs')), 'SAFETY_EXCLUDED_DATASET')
        result[path] = entry
    return result


def by_name(entries, name):
    matches = [e for p, e in entries.items() if Path(p).name == name]
    require(len(matches) == 1, 'SAFETY_REFERENCE_MISSING_OR_AMBIGUOUS:' + name)
    return matches[0]


def parquet_columns(path):
    import pyarrow.parquet as pq
    # These are small aggregate/reference tables, not facility-level raw datasets.
    pf = pq.ParquetFile(path)
    names = pf.schema_arrow.names
    require(len(names) == len(set(names)), 'SAFETY_DUPLICATE_COLUMNS')
    require(not any(any(t in c.casefold() for t in LIGHTS) for c in names), 'SAFETY_EXCLUDED_COLUMNS')
    if path.name in GEOGRAPHY:
        columns = ['admin_dong_id']
    elif path.name == SNAPSHOT_TASKS['safety_aggregate_features']:
        columns = list(names)
    else:
        columns = ['record_id'] + [c for c in ('admin_dong_id', 'safety_score', 'service_eligible', 'crime_count') if c in names]
    require(set(columns) <= set(names), 'SAFETY_REQUIRED_COLUMNS_MISSING')
    table = pf.read(columns=columns)
    require(table.num_rows == pf.metadata.num_rows, 'SAFETY_PARQUET_COUNT_MISMATCH')
    return table.to_pydict()


def dong_ids(columns):
    ids = columns.get('admin_dong_id')
    require(isinstance(ids, list) and len(ids) == 427 and all(isinstance(x, str) and re.fullmatch(r'11\d{8}', x) for x in ids)
            and len(set(ids)) == 427, 'SAFETY_GEOGRAPHY_DOMAIN_INVALID')
    return set(ids)


def validate_table(task, cols, geography):
    require(isinstance(cols, dict) and cols and all(isinstance(x, list) for x in cols.values()), 'SAFETY_TABLE_INVALID')
    require(not any(any(t in c.casefold() for t in LIGHTS) for c in cols), 'SAFETY_EXCLUDED_COLUMNS')
    sizes = {len(x) for x in cols.values()}
    require(len(sizes) == 1 and next(iter(sizes)) > 0, 'SAFETY_TABLE_ROW_COUNT_INVALID')
    if task == 'safety_aggregate_features':
        require(set(cols) == {'admin_dong_id', *COUNT_COLS}, 'SAFETY_AGGREGATE_SCHEMA_MISMATCH')
        require(dong_ids(cols) == geography, 'SAFETY_AGGREGATE_GEOGRAPHY_MISMATCH')
        # The source aggregation uses nullable Int64: no observed record or
        # verified unit count is unknown, not zero. Preserve NULL unchanged.
        for name in COUNT_COLS:
            invalid = sum(x is not None and (type(x) is not int or x < 0) for x in cols[name])
            require(invalid == 0, f'SAFETY_AGGREGATE_COUNT_INVALID:{name}:invalid_rows={invalid}')
    else:
        ids = cols.get('record_id')
        require(isinstance(ids, list) and all(isinstance(x, str) and x.strip() for x in ids)
                and len(set(ids)) == len(ids), 'SAFETY_REFERENCE_KEY_INVALID')
        for col in ('admin_dong_id', 'safety_score'):
            require(col not in cols or all(x is None for x in cols[col]), 'SAFETY_UNVERIFIED_DONG_OR_SCORE')
        require('service_eligible' not in cols or all(x is False for x in cols['service_eligible']), 'SAFETY_SERVICE_APPROVAL_NOT_ALLOWED')
        require('crime_count' not in cols or all(x is None or (type(x) is int and x >= 0) for x in cols['crime_count']), 'SAFETY_CRIME_COUNT_INVALID')
    return next(iter(sizes))


def inspect_snapshot(root, run, *, reader=parquet_columns):
    from data.common.manifest import file_entry, read_json
    from data.common.promotion import safe, verify, token
    root = Path(root).resolve()
    require(isinstance(run, str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,150}', run), 'SAFETY_RUN_ID_INVALID')
    token(run)
    folder = safe(root, f'storage/.runs/safety_handling/{run}')
    manifest_path = safe(root, (folder / 'manifest.json').relative_to(root).as_posix())
    manifest_entry = file_entry(manifest_path, root)
    doc = read_json(manifest_path)
    require(isinstance(doc, dict) and doc.get('dataset_id') == 'safety_reference_candidate'
            and doc.get('run_id') == run and doc.get('status') == 'PREVIEW_COMPLETE'
            and doc.get('service_eligible') is False, 'SAFETY_SNAPSHOT_INVALID')
    excluded = doc.get('excluded_datasets')
    require(isinstance(excluded, list) and all(isinstance(x, str) for x in excluded)
            and set(excluded) == LIGHTS, 'SAFETY_EXCLUSION_POLICY_MISSING')
    inputs, outputs = indexed(doc.get('inputs')), indexed(doc.get('outputs'))
    require(not set(inputs) & set(outputs), 'SAFETY_INPUT_OUTPUT_OVERLAP')
    refs = [by_name(inputs, n) for n in GEOGRAPHY]
    output_refs = {task: by_name(outputs, name) for task, name in SNAPSHOT_TASKS.items()}
    for task, entry in output_refs.items():
        require(safe(root, entry['path']) == folder / SNAPSHOT_TASKS[task], 'SAFETY_OUTPUT_SCOPE_INVALID')
    for entry in refs:
        require(safe(root, entry['path']).is_relative_to(root / 'storage/processed/.staging/region_master/runs'), 'SAFETY_GEOGRAPHY_SCOPE_INVALID')
    selected = [manifest_entry, *refs, *output_refs.values()]
    # No traversal of ancestor/raw references: only exact consumed local outputs are verified.
    verify(root, selected)
    master, boundary = [dong_ids(reader(safe(root, e['path']))) for e in refs]
    require(master == boundary, 'SAFETY_BOUNDARY_MASTER_MISMATCH')
    results = {}
    for task, entry in output_refs.items():
        columns = reader(safe(root, entry['path']))
        rows = validate_table(task, columns, master)
        results[task] = {'status': 'LOCAL_SNAPSHOT_REFERENCE_VERIFIED', 'rows': rows, 'output': entry,
                         'service_eligible': False, 'fresh_source_binding_verified': False}
        if task == 'safety_aggregate_features':
            results[task]['null_counts'] = {name: sum(x is None for x in columns[name]) for name in COUNT_COLS}
    verify(root, selected)
    return {'scope': 'EXISTING_LOCAL_SAFETY_REFERENCES_ONLY', 'run_id': run,
            'results': results, 'manifest': manifest_entry, 'geography': refs,
            'raw_inputs_read': False, 'full_ancestral_verification': False, 'processors_executed': 0,
            'service_eligible': False, 'glue_invocations': 0, 's3_writes': 0, 'rds_writes': 0}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-root', type=Path, default=planner.DATA)
    p.add_argument('--run-id', required=True)
    a = p.parse_args(argv)
    try:
        result = inspect_snapshot(a.data_root, a.run_id)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        p.exit(1, f'SAFETY SNAPSHOT BLOCKED: {type(exc).__name__}: {exc}\n')
    for task, row in result['results'].items():
        print(task, '|', row['status'], '| ROWS:', row['rows'])
        for name, count in row.get('null_counts', {}).items():
            print('  NULL PRESERVED:', name, '=', count)
    print('SAFETY SNAPSHOT REFERENCES:', len(result['results']))
    print('FRESH SOURCE BINDING VERIFIED: False\nRAW INPUTS READ: False\nPROCESSORS EXECUTED: 0')
    print('SERVICE ELIGIBLE: False\nGLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
