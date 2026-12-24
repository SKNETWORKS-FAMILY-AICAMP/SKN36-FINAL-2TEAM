"""Read-only S3 -> isolated local ETL pilot. No collection or service promotion."""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath

from dotenv import load_dotenv
from data.pipelines import audit_raw_backfill as audit
from data.pipelines import run_local_backfill as local
from data.pipelines import run_raw_pipeline as raw

SOURCES = {'bok_base_rate': 'finance', 'public_rental_notices': 'policy'}
MAX_INPUT = 64 * 1024**2


def require(ok, code):
    if not ok:
        raise ValueError(code)


def select_manifest(report, dataset):
    """Use the verified historical backfill, not a small pilot collection."""
    rows = [r for r in report['results'] if r['dataset_id'] == dataset]
    require(len(rows) == 1 and rows[0]['status'] == 'VERIFIED', 'AUDIT_DATASET_NOT_VERIFIED')
    prefix = f'raw/{SOURCES[dataset]}/{dataset}'
    candidates = [r['manifest_key'] for r in rows[0]['runs']
                  if r['status'] == 'VERIFIED' and r.get('mode') == 'local_backfill']
    require(len(candidates) == 1, 'HISTORICAL_BACKFILL_NOT_UNIQUE')
    key = candidates[0]
    require(re.fullmatch(re.escape(prefix) + f'/runs/{audit.RUN_RE}/manifest.json', key), 'MANIFEST_KEY_INVALID')
    return key


def download(storage, ref, path, *, max_input=MAX_INPUT):
    """Recompute full SHA256 while downloading; never use existing local raw."""
    require(type(ref['bytes']) is int and 0 < ref['bytes'] <= max_input, 'PILOT_SIZE_LIMIT')
    path.parent.mkdir(parents=True, exist_ok=True)
    response = storage.client.get_object(**storage.common, Key=ref['key'], ChecksumMode='ENABLED')
    body = response['Body']
    digest, size = hashlib.sha256(), 0
    created = False
    try:
        with path.open('xb') as out:
            created = True
            while chunk := body.read(1024 * 1024):
                size += len(chunk)
                require(size <= ref['bytes'], 'RAW_SIZE_MISMATCH')
                digest.update(chunk)
                out.write(chunk)
        require(size == ref['bytes'] and digest.hexdigest() == ref['sha256'], 'RAW_SHA256_OR_SIZE_MISMATCH')
    except BaseException:
        if created:
            path.unlink(missing_ok=True)
        raise
    finally:
        body.close()
    return path


def finance(root, source):
    """Run the actual repo scripts under a fresh data/storage tree."""
    import pyarrow.parquet as pq
    paths = ('data/preprocessing/preprocess_bok_base_rate.py',
             'data/handling/finance/handle_base_rate.py')
    for name in paths:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(raw.ROOT / name, target)
        # The scripts use paths relative to __file__, so production files are not touched.
        subprocess.run([sys.executable, '-B', str(target)], cwd=root,
                       check=True, timeout=300)
    interim = root / 'data/storage/interim/finance/bok_base_rate_cleaned.parquet'
    output = root / 'data/storage/processed/.staging/finance_legal/base_rate_history.parquet'
    cleaned, handled = pq.read_table(interim), pq.read_table(output)
    cleaned.validate(full=True)
    handled.validate(full=True)
    require(cleaned.num_rows == handled.num_rows > 0, 'FINANCE_ROW_COUNT_MISMATCH')
    require(set(handled['source_version'].to_pylist()) == {source['sha256']}, 'FINANCE_LINEAGE_MISMATCH')
    require(len(set(handled['handled_record_id'].to_pylist())) == handled.num_rows, 'FINANCE_DUPLICATE_ID')
    require(set(handled['handling_quality_status'].to_pylist()) == {'PASS'}, 'FINANCE_QUALITY_FAIL')
    dates = handled['base_date'].to_pylist()
    missing = (max(dates) - min(dates)).days + 1 - len(set(dates))
    return dict(status='PASS_WITH_WARNINGS' if missing or 'WARNING' in handled['quality_status'].to_pylist() else 'PASS',
                rows=handled.num_rows, columns=handled.num_columns, missing_dates=missing,
                output=output.relative_to(root).as_posix())


def policy(root, storage, manifest, source):
    """Restore the collector's native manifest and pointer without any API call."""
    from data.common.manifest import publish_latest_success
    from data.handling.policy.run_public_rental_handling import execute
    sidecar = manifest.get('source_evidence') or manifest.get('source_manifest')
    require(sidecar is not None, 'NOTICE_NATIVE_MANIFEST_MISSING')
    native = audit.read_manifest(storage, sidecar['key'], sidecar)
    require(native.get('dataset_id') == 'public_rental_notices' and native.get('status') == 'success', 'NOTICE_NATIVE_STATUS')
    run_id = native.get('run_id')
    require(isinstance(run_id, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,100}', run_id), 'NOTICE_NATIVE_RUN_ID')
    relative = f'runs/{run_id}/public_rental_notices.json'
    require(native.get('files') == [dict(path=relative, sha256=source['sha256'], bytes=source['bytes'])], 'NOTICE_NATIVE_FILES_MISMATCH')
    base = root / 'data/storage/raw/policy/public_rental_notices'
    download(storage, source, base / relative)
    native_path = download(storage, sidecar, base / f'runs/{run_id}/manifest.json')
    publish_latest_success(base, native_path, native)
    report, counts = execute('s3_raw_etl_pilot', root=root / 'data', run_tests=False)
    require(report['status'] == 'PENDING_APPROVAL', 'NOTICE_PIPELINE_NOT_PENDING')
    return dict(status='PENDING_APPROVAL', counts=counts, stages=report['stages'], run_id=report['run_id'])


def run_one(storage, report, dataset, root):
    key = select_manifest(report, dataset)
    prefix = f'raw/{SOURCES[dataset]}/{dataset}'
    audit.audit_run(storage, prefix, dataset, key, set())
    manifest = audit.read_manifest(storage, key)
    require(manifest.get('mode') == 'local_backfill' and len(manifest['files']) == 1, 'PILOT_BACKFILL_REQUIRED')
    source = manifest['files'][0]
    filename = {'bok_base_rate': 'bok_base_rate.csv', 'public_rental_notices': 'public_rental_notices.json'}[dataset]
    require(PurePosixPath(source['key']).name == filename, 'PILOT_FILENAME_MISMATCH')
    root.mkdir(parents=True, exist_ok=False)
    if dataset == 'bok_base_rate':
        download(storage, source, root / 'data/storage/raw/finance' / filename)
        result = finance(root, source)
    else:
        result = policy(root, storage, manifest, source)
    return {**result, 'dataset_id': dataset, 'manifest_key': key, 'source_sha256': source['sha256'], 'service_eligible': False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--audit-report', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--dataset', choices=SOURCES, action='append')
    args = parser.parse_args(argv)
    report = json.loads(args.audit_report.read_text(encoding='utf-8-sig'))
    datasets = list(dict.fromkeys(args.dataset or SOURCES))
    for dataset in datasets:
        select_manifest(report, dataset)
    root = args.output_dir.resolve()
    require(not root.is_relative_to(raw.ROOT.resolve()), 'OUTPUT_MUST_BE_OUTSIDE_REPOSITORY')
    root.mkdir(parents=True, exist_ok=False)
    load_dotenv(raw.ROOT / '.env', override=False)
    storage = local.storage_client()
    results = []
    for dataset in datasets:
        try:
            result = run_one(storage, report, dataset, root / dataset)
        except Exception as exc:
            result = dict(dataset_id=dataset, status='FAIL', error_type=type(exc).__name__, reason=audit.safe_error(exc), service_eligible=False)
        results.append(result)
        print(f"{dataset}: {result['status']} | {result.get('reason') or result.get('rows') or result.get('counts', '')}", flush=True)
    path = root / 'etl_pilot_report.json'
    path.write_text(json.dumps(dict(scope='S3_READ_ONLY_LOCAL_ETL_PILOT', results=results), ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'REPORT: {path}')
    return int(any(r['status'] == 'FAIL' for r in results))


if __name__ == '__main__':
    raise SystemExit(main())
