"""Rebuild an RTMS review preview with native, period-limited enrichment.
No S3 access, collection, handling, approval, or service promotion.
"""
from __future__ import annotations

import argparse
import csv
from contextlib import contextmanager
import hashlib
import json
import re
import tempfile
from pathlib import Path, PurePosixPath

DATA = Path(__file__).resolve().parents[1]
PARQUET = 'molit_seoul_rent_cleaned.parquet'
REFERENCES = {
    'LEGAL': 'storage/raw/국토교통부_전국_법정동_20260630.csv',
    'BASIC': 'storage/interim/수도권_건축물대장_기본개요_202610_정제.csv',
    'TITLE': 'storage/interim/수도권_건축물대장_표제부_202610_정제.csv',
}


REFERENCE_FIELDS = {
    'LEGAL': {'법정동코드', '시군구명', '읍면동명', '리명'},
    'BASIC': {'관리_건축물대장_PK', '대장_종류_코드', '결합_지번키', '건물_명', '원본_행'},
    'TITLE': {'관리_건축물대장_PK', '주_부속_구분_코드', '주_용도_코드_명', '기타_용도', '사용승인_일', '원본_행'},
}


def check_reference(root, key):
    path = safe(root, REFERENCES[key])
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.reader(stream, strict=True)
        header = next(reader, [])
        require(len(header) == len(set(header)) and REFERENCE_FIELDS[key] <= set(header),
                f'REFERENCE_{key}_HEADER_INVALID')
        first = next(reader, [])
        require(len(first) == len(header), f'REFERENCE_{key}_EMPTY_OR_MALFORMED')
    return path


@contextmanager
def bound_references(enrich, root, overlays):
    # Keep the original replay implementation unchanged; explicitly bind reviewed files.
    values = {key: check_reference(root, key) for key in REFERENCES}
    values['OUTPUT_DIR'] = overlays
    original = {key: getattr(enrich, key) for key in values}
    try:
        for key, path in values.items():
            setattr(enrich, key, path)
        yield
    finally:
        for key, path in original.items():
            setattr(enrich, key, path)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def safe(base, rel):
    require(isinstance(rel, str) and '\\' not in rel and ':' not in rel, 'UNSAFE_PATH')
    p = PurePosixPath(rel)
    require(not p.is_absolute() and '..' not in p.parts and bool(p.parts), 'UNSAFE_PATH')
    target = base.joinpath(*p.parts)
    require(target.resolve() == target and target.is_file(), 'INPUT_MISSING_OR_UNSAFE')
    return target


def ref(path):
    with path.open('rb') as f:
        sha = hashlib.file_digest(f, 'sha256').hexdigest()
    return {'sha256': sha, 'bytes': path.stat().st_size}


def verify(path, expected):
    require(ref(path) == {k: expected[k] for k in ('sha256', 'bytes')}, 'INPUT_HASH_MISMATCH')


def inspect(root, replay_id):
    require(bool(re.fullmatch(r'\d{8}T\d{6}_[0-9a-f]{4}', replay_id)), 'REPLAY_ID_INVALID')
    base = root / 'storage/.runs/rtms_source_replay' / replay_id
    report_path = safe(base, 'report.json')
    report = read(report_path)
    require(report.get('status') == 'SOURCE_BOUND_PREPROCESS_PREVIEW'
            and report.get('scope') == 'RTMS_REVIEW_ONLY_NO_ENRICHMENT'
            and report.get('fresh_source_binding_verified') is True
            and report.get('building_enrichment_performed') is False
            and report.get('service_eligible') is False, 'REPLAY_STATUS_INVALID')
    selection = report['source_selection']
    from data.pipelines.run_rtms_source_replay import months, SOURCES, DISTRICTS
    window = selection['months']
    require(len(window) == 12 and window == months(window[-1])
            and selection['status'] == 'SOURCE_WINDOW_VERIFIED'
            and selection['partitions'] == 48, 'SOURCE_WINDOW_INVALID')
    selected = selection['selected']
    require(len(selected) == 48 and {(r['month'], r['source']) for r in selected}
            == {(m, s) for m in window for s in SOURCES}, 'SOURCE_PARTITIONS_INVALID')
    index = {(r['month'], r['source']): r for r in selected}
    require(all(set(r['counts']) == DISTRICTS and all(type(v) is int and v >= 0 for v in r['counts'].values()) for r in selected), 'SOURCE_COUNTS_INVALID')
    evidence = {report_path: ref(report_path)}
    paths = []
    spans = report['row_spans']
    require([r['month'] for r in spans] == window, 'REPLAY_MONTHS_INVALID')
    for row in spans:
        m = row['month']
        require(row['combined_path'] == f'inputs/수도권_전월세_실거래가_{m}.csv'
                and row['overlay_path'] == f'inputs/서울특별시_전월세_실거래가_{m}_보강.csv', 'REPLAY_PATH_INVALID')
        require(len(row['row_spans']) == 4 and {r['source'] for r in row['row_spans']} == set(SOURCES), 'REPLAY_SPANS_INVALID')
        for r in row['row_spans']:
            source = index[m, r['source']]
            require(r['month'] == m and r['source_ref'] == source['ref'] and r['manifest_key'] == source['manifest_key']
                    and r['rows'] == sum(source['counts'].values()), 'REPLAY_SOURCE_LINEAGE_MISMATCH')
        require(row['rows'] == sum(r['rows'] for r in row['row_spans']), 'REPLAY_ROW_COUNT_INVALID')
        for field, digest_field in (('combined_path', 'combined_raw'), ('overlay_path', 'identity_overlay')):
            p = safe(base, row[field]); verify(p, row[digest_field]); evidence[p] = ref(p)
        paths.append((m, safe(base, row['combined_path'])))
    outputs = report['outputs']
    expected_names = {f"{report['preprocess_run']}/{n}" for n in (PARQUET, 'manifest.json', 'schema.json', 'validation_report.json', 'rejected/rejected_records.jsonl')}
    require(len(outputs) == len(expected_names) and {e['path'] for e in outputs} == expected_names, 'REPLAY_OUTPUT_SET_INVALID')
    for e in outputs:
        p = safe(base, e['path']); verify(p, e); evidence[p] = ref(p)
    manifest = read(safe(base, f"{report['preprocess_run']}/manifest.json"))
    validation = read(safe(base, f"{report['preprocess_run']}/validation_report.json"))
    require(manifest['run_id'] == validation['run_id'] == PurePosixPath(report['preprocess_run']).name
            and manifest['records'] == report['records'] == sum(m['accepted'] for m in validation['months']) > 0
            and [m['reference_period'].replace('-', '') for m in validation['months']] == window
            and all(m['input'] == s['rows'] and m['reconciliation_difference'] == 0 for m,s in zip(validation['months'],spans)), 'REPLAY_RECONCILIATION_FAILED')
    implementations = report['implementation']
    require({e['path'] for e in implementations} == {'pipelines/run_rtms_source_replay.py','preprocessing/preprocess_seoul_rent.py','integration/enrich_rent.py'} and len(implementations) == 3, 'REPLAY_IMPLEMENTATION_SET_INVALID')
    for e in implementations:
        p = safe(root,e['path']); verify(p,e); evidence[p] = ref(p)
    for key in REFERENCES:
        p = check_reference(root, key); evidence[p] = ref(p)
    for name in ('integration/enrich_rent.py', 'preprocessing/preprocess_seoul_rent.py', 'pipelines/prepare_rtms_enriched_interim.py'):
        p = safe(root, name); evidence[p] = ref(p)
    return report, paths, evidence


def validate_result(folder, paths, report, previous):
    import pyarrow.parquet as pq
    manifest = read(folder/'manifest.json'); validation = read(folder/'validation_report.json')
    require(manifest['run_id'] == validation['run_id'] == folder.name, 'NATIVE_RUN_ID_MISMATCH')
    require([r['reference_period'].replace('-', '') for r in validation['months']] == [m for m,_ in paths], 'NATIVE_WINDOW_MISMATCH')
    require(all(r['input'] == s['rows'] and r['reconciliation_difference'] == 0 for r,s in zip(validation['months'],report['row_spans'])), 'NATIVE_COUNT_MISMATCH')
    require(manifest['records'] == report['records'] == sum(r['accepted'] for r in validation['months'])
            == pq.ParquetFile(folder/PARQUET).metadata.num_rows, 'NATIVE_ACCEPTED_COUNT_CHANGED')
    columns = ['record_id', 'source_version', 'source_row_hash', 'source_row_number', 'deposit_won', 'monthly_rent_won', 'contract_type', 'cancellation_status']
    before = pq.ParquetFile(previous).iter_batches(columns=columns, batch_size=32768)
    after = pq.ParquetFile(folder/PARQUET).iter_batches(columns=columns, batch_size=32768)
    for a,b in zip(before, after, strict=True):
        require(a.equals(b), 'NATIVE_ORIGINAL_VALUES_CHANGED')
    return manifest['records']


def execute(root, replay_id, reviewer, review_ref):
    require(root == DATA, 'NATIVE_CODE_ROOT_MISMATCH')
    require(reviewer.strip() and review_ref.strip(), 'REVIEW_ATTESTATION_REQUIRED')
    report, paths, evidence = inspect(root, replay_id)
    from data.common.manifest import new_run_id
    from data.integration import enrich_rent as enrich
    from data.preprocessing import preprocess_seoul_rent as pp
    import pyarrow as pa
    import pyarrow.parquet as pq
    require(enrich.BUILDING_SNAPSHOT == '202610', 'NATIVE_REFERENCE_CONTRACT_CHANGED')
    receipts = root/'storage/.runs/rtms_enriched'
    run = new_run_id(); receipt = receipts/run
    price = root/'storage/interim/price'
    require(price.resolve()==price and receipts.resolve()==receipts and not receipt.exists(), 'OUTPUT_SCOPE_INVALID')
    # Short temp path for Windows; native preprocessor also creates a 64-character run directory.
    with tempfile.TemporaryDirectory(prefix='rt-', dir=root/'storage') as temp:
        work = Path(temp).resolve(); overlays = work/'overlays'; overlays.mkdir()
        pairs = []
        with bound_references(enrich, root, overlays):
            for month, source in paths:
                enrich.run(source, month)
                pairs.append((month, overlays/pp.INPUT_NAME.format(month), source))
        native = pp.run(pairs, work/'pp', pa, pq)
        previous = safe(root/'storage/.runs/rtms_source_replay'/replay_id, f"{report['preprocess_run']}/{PARQUET}")
        records = validate_result(native, paths, report, previous)
        for p, expected in evidence.items(): verify(p, expected)
        output_refs = [dict(path=p.relative_to(native).as_posix(), **ref(p)) for p in sorted(native.rglob('*')) if p.is_file()]
        dest = price/native.name
        require(not dest.exists(), 'NATIVE_INTERIM_ALREADY_EXISTS')
        # Preserve the exact generated overlays, to support native input lineage inspection.
        receipt.mkdir(parents=True, exist_ok=False)
        overlay_refs = [dict(path=p.relative_to(overlays).as_posix(), **ref(p)) for p in sorted(overlays.iterdir())]
        overlays.rename(receipt/'overlays')
        price.mkdir(parents=True, exist_ok=True)
        native.rename(dest)
        result = dict(status='NATIVE_ENRICHED_INTERIM_REVIEW_REQUIRED', replay_id=replay_id, records=records,
                      interim=dest.relative_to(root).as_posix(), reviewer=reviewer, review_ref=review_ref,
                      review_scope='OPERATOR_ATTESTATION_NOT_INDEPENDENT_APPROVAL', building_snapshot='202610',
                      building_enrichment_months=[m for m,_ in paths if m=='202610'],
                      inputs=[dict(path=p.relative_to(root).as_posix(), **e) for p,e in evidence.items()],
                      outputs=output_refs, overlays=overlay_refs, service_eligible=False, handling_ready=False,
                      checkpoint_advanced=False, s3_written=False, rds_written=False, glue_invocations=0)
        (receipt/'report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return result, receipt/'report.json'


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--replay-run', required=True)
    p.add_argument('--execute-local', action='store_true')
    p.add_argument('--reviewed-by', default=''); p.add_argument('--review-ref', default='')
    args=p.parse_args(argv)
    try:
        if args.execute_local:
            result, receipt=execute(DATA,args.replay_run,args.reviewed_by,args.review_ref)
            print('RTMS ENRICHMENT:',result['status'],'| ROWS:',result['records'])
            print('INTERIM:',result['interim']); print('REPORT:',receipt)
        else:
            report, paths, evidence=inspect(DATA,args.replay_run)
            print('RTMS ENRICHMENT PREFLIGHT: PASS | MONTHS:',len(paths),'| ROWS:',report['records'])
            print('BUILDING REFERENCE: 202610 ONLY | NO PROCESSORS EXECUTED')
        return 0
    except Exception as e:
        message=str(e); print('RTMS ENRICHMENT BLOCKED:',message if re.fullmatch(r'[A-Z_]{3,120}',message) else type(e).__name__); return 1
    finally:
        print('GLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0')


if __name__=='__main__': raise SystemExit(main())
