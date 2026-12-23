"""Read-only #121 raw backfill audit. No collectors, PUT, DELETE or service promotion.
Checks committed manifests and S3 server-side full SHA256/size. Python 3.12+.
"""
import argparse
import base64
import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from dotenv import load_dotenv
from data.pipelines import run_local_backfill as local
from data.pipelines import run_local_backfill_phase15 as phase15
from data.pipelines import run_raw_pipeline as raw
from data.pipelines import snapshot_api_worker as api

MAX_MANIFEST_BYTES = 8 * 1024 * 1024
MAX_RUNS = 2000  # bounded one-time audit; refuse silent truncation
TYPES = ('Apt', 'RH', 'SH', 'Offi')
RUN_RE = r'\d{8}T\d{6}Z_[0-9a-f]{32}'


def expected():
    first = local.read_json(local.CONFIG)['datasets']
    second = [r for r in phase15.read_config()['datasets'] if r['id'] in phase15.REVIEWED]
    rows = {r['id']: r['domain'] for r in first + second}
    rows.update({f'rtms_{t}': 'price' for t in TYPES})
    rows['police_station_addresses'] = 'safety'
    rent = next(r for r in first if r['id'] == 'molit_rent')
    return rows, tuple(rent['expected_months'])


def require(condition, code):
    if not condition:
        raise ValueError(code)


def check_ref(storage, ref, prefix, run, *, sidecar=False, cache=None):
    require(isinstance(ref, dict), 'INVALID_REFERENCE')
    key, sha, size = ref.get('key'), ref.get('sha256'), ref.get('bytes')
    require(isinstance(sha, str) and re.fullmatch(r'[0-9a-f]{64}', sha) and type(size) is int and 0 < size <= 4 * 1024**3, 'INVALID_REFERENCE_DIGEST')
    require(isinstance(key, str) and '\\' not in key and '..' not in key.split('/'), 'INVALID_OBJECT_KEY')
    if sidecar:
        require(key == f'{prefix}/runs/{run}/source_manifest.json' or key == f'{prefix}/objects/{sha}/source_evidence.json', 'INVALID_SIDECAR_KEY')
    else:
        require(key.startswith(f'{prefix}/objects/{sha}/') and len(key.split('/')) == len(prefix.split('/')) + 3 and bool(PurePosixPath(key).name), 'OBJECT_PREFIX_MISMATCH')
    identity = (key, sha, size)
    if cache is not None and identity in cache:
        return
    head = storage._head(key)
    checksum = base64.b64encode(bytes.fromhex(sha)).decode('ascii')
    require(head is not None and head.get('ContentLength') == size and head.get('ChecksumSHA256') == checksum, 'OBJECT_MISSING_OR_CHECKSUM_MISMATCH')
    if cache is not None:
        cache.add(identity)


def read_manifest(storage, key, ref=None):
    # Fetch only small metadata objects, never the raw datasets themselves.
    head = storage._head(key)
    require(head is not None and type(head.get('ContentLength')) is int and 0 < head['ContentLength'] <= MAX_MANIFEST_BYTES, 'MANIFEST_SIZE_INVALID')
    if ref is not None:
        require(head['ContentLength'] == ref['bytes'], 'SIDECAR_SIZE_MISMATCH')
    response = storage.client.get_object(**storage.common, Key=key, ChecksumMode='ENABLED')
    body = response['Body']
    try:
        payload = body.read(MAX_MANIFEST_BYTES + 1)
    finally:
        body.close()
    sha = hashlib.sha256(payload).digest()
    require(len(payload) == head['ContentLength'] and base64.b64encode(sha).decode('ascii') == head.get('ChecksumSHA256'), 'MANIFEST_CHECKSUM_MISMATCH')
    if ref is not None:
        require(sha.hex() == ref['sha256'], 'SIDECAR_CHECKSUM_MISMATCH')
    value = json.loads(payload)
    require(isinstance(value, dict), 'INVALID_MANIFEST')
    return value


def audit_run(storage, prefix, dataset, key, cache):
    run = key.split('/')[-2]
    m = read_manifest(storage, key)
    require(m.get('dataset_id') == dataset and m.get('run_id') == run and m.get('status') == 'RAW_STORED' and m.get('service_eligible') is False, 'MANIFEST_ID_OR_STATUS_MISMATCH')
    files = m.get('files')
    require(isinstance(files, list) and bool(files), 'EMPTY_FILE_LIST')
    for ref in files:
        check_ref(storage, ref, prefix, run, cache=cache)
    require(len({f['key'] for f in files}) == len(files), 'DUPLICATE_FILE_REFERENCE')
    native = None
    for field in ('source_manifest', 'source_evidence'):
        ref = m.get(field)
        if ref is not None:
            check_ref(storage, ref, prefix, run, sidecar=True, cache=cache)
            if field == 'source_manifest' and dataset.startswith('rtms_'):
                native = read_manifest(storage, ref['key'], ref)
    months = []
    if dataset == 'molit_rent':
        months = m.get('available_months')
        require(isinstance(months, list) and bool(months) and len(set(months)) == len(months) == len(files), 'LOCAL_RENT_MONTH_MISMATCH')
        require(all(isinstance(v, str) and re.fullmatch(r'20\d{2}(0[1-9]|1[0-2])', v) for v in months), 'LOCAL_RENT_MONTH_MISMATCH')
        require({PurePosixPath(f['key']).name for f in files} == {f'수도권_전월세_실거래가_{month}.csv' for month in months}, 'LOCAL_RENT_MONTH_MISMATCH')
    elif dataset.startswith('rtms_'):
        require(native is not None and native.get('status') == 'success' and native.get('dataset_id') == dataset and native.get('scope') == 'seoul' and native.get('service') == dataset[5:], 'RTMS_NATIVE_MANIFEST_REQUIRED')
        parts = native.get('partitions')
        require(isinstance(parts, dict) and bool(parts), 'RTMS_PARTITIONS_MISSING')
        for month, counts in parts.items():
            require(re.fullmatch(r'20\d{2}(0[1-9]|1[0-2])', month) and isinstance(counts, dict) and set(counts) == set(api.SEOUL) and all(type(v) is int and v >= 0 for v in counts.values()), 'RTMS_DISTRICT_COVERAGE_MISMATCH')
        months = sorted(parts)
        require({PurePosixPath(f['key']).name for f in files} == {f'{dataset}_{month}.csv' for month in months}, 'RTMS_MONTH_FILE_MISMATCH')
        if 'requested_months' in m:
            require(m['requested_months'] == months, 'RTMS_REQUESTED_MONTH_MISMATCH')
        require(native.get('files') == [{'path': PurePosixPath(f['key']).name, 'sha256': f['sha256'], 'bytes': f['bytes']} for f in files], 'RTMS_NATIVE_FILE_MISMATCH')
    return {'manifest_key': key, 'status': 'VERIFIED', 'files': len(files), 'months': months, 'mode': m.get('mode')}


def safe_error(exc):
    code = str(exc) if isinstance(exc, ValueError) else ''
    return code if re.fullmatch(r'[A-Z_]{3,100}', code) else type(exc).__name__


def audit_dataset(storage, dataset, domain, cache):
    prefix = f'raw/{domain}/{dataset}'
    result = {'dataset_id': dataset, 'runs': []}
    try:
        paginator = storage.client.get_paginator('list_objects_v2')
        keys = []
        for page in paginator.paginate(**storage.common, Prefix=f'{prefix}/runs/'):
            for obj in page.get('Contents', []):
                key = obj['Key']
                if re.fullmatch(re.escape(prefix) + f'/runs/{RUN_RE}/manifest.json', key):
                    keys.append(key)
                    require(len(keys) <= MAX_RUNS, 'AUDIT_RUN_LIMIT_EXCEEDED')
        for key in sorted(set(keys)):
            try:
                result['runs'].append(audit_run(storage, prefix, dataset, key, cache))
            except Exception as exc:
                result['runs'].append({'manifest_key': key, 'status': 'FAIL', 'reason': safe_error(exc)})
        result['status'] = 'MISSING' if not keys else 'FAIL' if any(r['status'] != 'VERIFIED' for r in result['runs']) else 'VERIFIED'
    except Exception as exc:
        result.update(status='FAIL', reason=safe_error(exc))
    return result


def coverage(results, months):
    verified = {r['dataset_id']: {m for run in r['runs'] if run['status'] == 'VERIFIED' for m in run['months']} for r in results}
    return {m: {t: 'API_MANIFEST_VERIFIED' if m in verified.get(f'rtms_{t}', set()) else 'LOCAL_ARCHIVE_VERIFIED' if m in verified.get('molit_rent', set()) else 'MISSING' for t in TYPES} for m in months}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args(argv)
    rows, months = expected()
    args.report.parent.mkdir(parents=True, exist_ok=True)
    with args.report.open('x', encoding='utf-8') as report:
        load_dotenv(raw.ROOT / '.env', override=False)
        storage = local.storage_client()
        cache = set()
        results = []
        for dataset, domain in rows.items():
            row = audit_dataset(storage, dataset, domain, cache)
            results.append(row)
            print(f"{dataset}: {row['status']} | manifests={len(row['runs'])}", flush=True)
        matrix = coverage(results, months)
        counts = dict(Counter(r['status'] for r in results))
        covered = sum(v != 'MISSING' for types in matrix.values() for v in types.values())
        output = dict(created_at=datetime.now(timezone.utc).isoformat(), scope='raw_manifest_and_s3_checksum_not_service_approval', summary=counts, verified_references=len(cache), rent_covered_slots=covered, rent_expected_slots=len(months)*len(TYPES), rent_coverage=matrix, results=results)
        json.dump(output, report, ensure_ascii=False, indent=2)
    print(f'SUMMARY: {json.dumps(counts)}\nRENT COVERAGE: {covered}/{len(months)*len(TYPES)}\nREPORT: {args.report}')
    return int(any(r['status'] != 'VERIFIED' for r in results) or covered != len(months)*len(TYPES))


if __name__ == '__main__':
    raise SystemExit(main())
