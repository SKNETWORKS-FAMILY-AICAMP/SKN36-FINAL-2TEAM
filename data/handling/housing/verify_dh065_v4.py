"""Independent DH-065 V4 preview verification; no promotion or approval."""
import argparse
import hashlib
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

TYPES = ('APARTMENT', 'MULTI_FAMILY', 'OFFICETEL', 'DETACHED', 'OTHER')
TARGET = TYPES[:-1]
VALID_AGES = ('NEW', 'MIDDLE', 'OLD')
AGE_COLUMNS = {'MISSING': 'missing_approval_count', 'INVALID': 'invalid_approval_count',
               'FUTURE': 'future_approval_count', 'BOUNDARY_UNCERTAIN': 'uncertain_approval_count'}
FILES = ('building_composition_age.parquet', 'building_population_audit.parquet')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def ratio_ok(value, n, d):
    return value is None if d == 0 else value is not None and math.isclose(value, n / d, rel_tol=0, abs_tol=1e-10)


def check_rows(audit, metrics, master_codes, report):
    groups = defaultdict(Counter)
    totals = Counter()
    keys = set()
    ids = set()
    for row in audit:
        pk = row['registry_pk']
        rid = row['handled_record_id']
        require(bool(pk) and pk not in keys and bool(rid) and rid not in ids, 'Duplicate or missing audit PK')
        keys.add(pk)
        ids.add(rid)
        totals['registry_input'] += 1
        disposition = row['disposition']
        totals['disposition:' + disposition] += 1
        kind = row['housing_type']
        age = row['age_status']
        if age is None:
            require(disposition != 'INCLUDED' and row['primary_use_status'] is None and kind is None, 'Excluded record has unexpected classification')
            continue
        require(age in VALID_AGES or age in AGE_COLUMNS, f'Unknown age status: {age}')
        require(kind is None or kind in TYPES, f'Unknown type: {kind}')
        require(row['type_aggregation_eligible'] is (kind in TYPES), 'Type eligibility mismatch')
        require(row['classification_status'] == row['housing_status'], 'Housing status mismatch')
        primary = row['primary_use_group']
        require(bool(primary) == (row['primary_use_status'] == 'MATCHED_CONFIG_PAIR'), 'Primary status mismatch')
        mixed = row['is_mixed_use']
        require(row['mixed_use_status'] == {True:'MIXED_EVIDENCE', False:'NO_MIXED_EVIDENCE', None:'UNDETERMINED'}[mixed], 'Mixed status mismatch')
        reason = row['classification_reason']
        require(bool(reason) and bool(row['classification_confidence']), 'Missing rule evidence')
        recovered = reason.startswith('MIXED_COMPATIBLE_') or reason == 'MIXED_DETACHED_GROUP_ONLY'
        if recovered:
            require(mixed is True and kind in TARGET, 'Invalid mixed-use recovery')
        totals['eligible_main'] += 1
        totals['housing:' + row['housing_status']] += 1
        totals['age:' + age] += 1
        totals['primary_status:' + row['primary_use_status']] += 1
        totals['mixed_status:' + row['mixed_use_status']] += 1
        totals['primary_group_classified'] += int(bool(primary))
        totals['type_classified'] += int(kind in TYPES)
        totals['target_housing_type_classified'] += int(kind in TARGET)
        totals['mixed_type_recovered'] += int(recovered)
        if primary:
            totals['primary_group:' + primary] += 1
        code = row['admin_dong_id']
        if disposition != 'INCLUDED':
            require(not code, 'Excluded record has assigned region')
            totals['region_excluded'] += 1
            continue
        require(code in master_codes, f'Unknown admin code: {code}')
        totals['included'] += 1
        for scope in ('ALL', kind or 'UNCLASSIFIED'):
            c = groups[code, scope]
            c['total'] += 1
            c['classified'] += int(kind in TYPES)
            c['primary'] += int(bool(primary))
            c['target'] += int(kind in TARGET)
            c['mixed'] += int(mixed is True)
            c[age] += 1
    require(totals['eligible_main'] == totals['included'] + totals['region_excluded'], 'Eligible population reconciliation')
    for key, count in totals.items():
        require(report['counts'].get(key, 0) == count, f'Report count mismatch: {key}')
    for key, count in report['counts'].items():
        if key.startswith(('housing:', 'age:', 'primary_status:', 'mixed_status:', 'primary_group:', 'disposition:')):
            require(totals[key] == count, f'Report has unmatched count: {key}')
    d = totals['eligible_main']
    require(d > 0, 'Empty eligible population')
    pc = report['primary_use_coverage']
    require(pc['denominator'] == d and pc['numerator'] == totals['primary_group_classified'] and ratio_ok(pc['rate'], pc['numerator'], d), 'Primary report ratio')
    require(pc['goal_met'] == (pc['rate'] >= pc['target']) and pc['target'] == .9, 'Primary target mismatch')
    require(ratio_ok(report['type_classification_coverage'], totals['type_classified'], d), 'Type report ratio')
    require(ratio_ok(report['target_housing_type_coverage'], totals['target_housing_type_classified'], d), 'Target report ratio')
    expected = {(code, scope) for code in master_codes for scope in ('ALL', *TYPES)}
    seen = set()
    metric_ids = set()
    for r in metrics:
        code, scope = r['admin_dong_id'], r['housing_type']
        key = (code, scope)
        rid = r['handled_record_id']
        require(key in expected and key not in seen and bool(rid) and rid not in metric_ids, 'Invalid metric PK')
        seen.add(key)
        metric_ids.add(rid)
        c, a = groups[key], groups[code, 'ALL']
        valid = sum(c[k] for k in VALID_AGES)
        fields = {'building_count': c['total'], 'eligible_building_count': a['total'],
                  'classified_count': a['classified'], 'unclassified_count': a['total']-a['classified'],
                  'primary_use_classified_count': a['primary'], 'primary_use_unclassified_count': a['total']-a['primary'],
                  'target_housing_type_count': a['target'], 'mixed_use_detected_count': c['mixed'],
                  'valid_approval_count': valid, 'new_count': c['NEW'], 'old_count': c['OLD']}
        fields.update({col: c[status] for status, col in AGE_COLUMNS.items()})
        for field, value in fields.items():
            require(r[field] == value, f'{key}: {field} mismatch')
        require(ratio_ok(r['primary_use_coverage'], a['primary'], a['total']), f'{key}: primary ratio')
        require(ratio_ok(r['new_ratio'], c['NEW'], valid) and ratio_ok(r['old_ratio'], c['OLD'], valid), f'{key}: age ratios')
        require(ratio_ok(r['type_share'], c['total'], a['classified'] if scope != 'ALL' else 0), f'{key}: type share')
        require(ratio_ok(r['target_housing_type_share'], c['total'], a['target'] if scope in TARGET else 0), f'{key}: target share')
    require(seen == expected, 'Metric region/type coverage mismatch')
    require(len(keys) == report['audit_rows'] and len(seen) == report['metric_rows'], 'Output row count mismatch')
    return dict(totals)


def main():
    import pyarrow.parquet as pq
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', default='dh065_classification_v4_20261222_122902')
    parser.add_argument('--repeat-id', default='dh065_v4_repeat_20261222_123210')
    args = parser.parse_args()
    for v in (args.run_id, args.repeat_id):
        require(Path(v).name == v and v not in ('.','..'), 'Invalid run ID')
    require(args.run_id != args.repeat_id, 'Repeat run must be distinct')
    root = Path('data').resolve()
    base = root / 'validation/building_composition_age/preview'
    first, repeat = [base / 'runs' / run for run in (args.run_id, args.repeat_id)]
    reports = [json.loads((p/'preview_report.json').read_text(encoding='utf-8')) for p in (first, repeat)]
    for r, run in zip(reports, (args.run_id,args.repeat_id)):
        require(r['run_id'] == run and r['status'] == 'PREVIEW_COMPLETE', 'Preview run status mismatch')
        require(r['policy_status'] == 'DRAFT' and r['service_eligible'] is False, 'Unexpected service policy')
        require(r['input_integrity'] == r['aggregation_reconciliation'] == 'PASS', 'Preview checks not passed')
    require(reports[0]['inputs'] == reports[1]['inputs'], 'Input evidence differs')
    hashes = {}
    for name in FILES:
        actual = []
        for folder, report in zip((first,repeat), reports):
            file = folder / name
            expected = next(e for e in report['outputs'] if Path(e['path']).name == name)
            h = digest(file)
            require(h == expected['sha256'] and file.stat().st_size == expected['bytes'], f'{file}: integrity failed')
            actual.append(h)
        require(actual[0] == actual[1], f'{name}: reproducibility failed')
        hashes[name] = actual[0]
    print('PASS: Output integrity and repeat hashes')
    master = root / 'storage/processed/.staging/region_master/runs/region79_20261219_211606_first_repeat/admin_region_master.parquet'
    entry = next(e for e in reports[0]['inputs'] if Path(e['path']).name == master.name)
    require(digest(master) == entry['sha256'] and master.stat().st_size == entry['bytes'], 'Master integrity failed')
    codes = pq.read_table(master, columns=['admin_dong_id']).column('admin_dong_id').to_pylist()
    require(len(codes) == len(set(codes)) == 427 and all(codes), 'Master coverage mismatch')
    cols = ['registry_pk','handled_record_id','disposition','housing_type','age_status','admin_dong_id',
            'type_aggregation_eligible','classification_status','housing_status','primary_use_group','primary_use_status',
            'is_mixed_use','mixed_use_status','classification_reason','classification_confidence']
    audit = (row for batch in pq.ParquetFile(first / FILES[1]).iter_batches(batch_size=65536, columns=cols) for row in batch.to_pylist())
    metrics = pq.read_table(first / FILES[0]).to_pylist()
    totals = check_rows(audit, metrics, set(codes), reports[0])
    require(totals['registry_input'] == 603151 and totals['eligible_main'] == 567876 and totals['included'] == 537901, 'Frozen V4 population differs')
    print('PASS: PK uniqueness, all region/type rows, age and NULL denominators')
    print('PASS: Primary and target coverage, mixed-use flags and reconciliation')
    evidence = {'run_id':args.run_id,'repeat_id':args.repeat_id,'status':'PASS','output_sha256':hashes,
                'counts':totals,'metric_rows':len(metrics),'master_codes':len(codes),
                'checks':['output_integrity','reproducibility','pk_uniqueness','region_type_aggregation','age_denominators','coverage_and_mixed_flags'],
                'policy_status':'DRAFT','service_eligible':False,'full_lineage_validation':'NOT_RUN',
                'blocked_dependencies':reports[0]['blocked_dependencies']}
    dest = base / 'verification' / args.run_id / 'output_validation.json'
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(evidence, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(f'OUTPUT VALIDATION: PASS\nEVIDENCE: {dest}')

if __name__ == '__main__':
    main()
