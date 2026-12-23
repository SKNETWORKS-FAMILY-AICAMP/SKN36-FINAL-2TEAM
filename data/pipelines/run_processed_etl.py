"""Historical S3 raw ETL, candidate publishing only. No RDS or source collection."""
import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from uuid import uuid4

from botocore.exceptions import ClientError
from dotenv import load_dotenv
from data.pipelines import audit_raw_backfill as audit
from data.pipelines import run_local_backfill as local
from data.pipelines import run_raw_etl_pilot as pilot
from data.pipelines import run_raw_pipeline as raw
from data.pipelines.raw_storage import RawStorage, digest, MAX_BYTES

DOMAINS = {**pilot.SOURCES, 'rental_laws': 'legal', 'brokerage_laws': 'legal', 'legal_dong_codes': 'region'}
OUTPUT_NAMES = {
    'bus_network_reference': ('transport', ('bus_stop_master.parquet', 'bus_route_master.parquet', 'bus_route_node_master.parquet', 'bus_route_stop.parquet', 'bus_stop_crosswalk_candidate.parquet', 'lineage.parquet')),
    'amenity_facility_master': ('amenities', ('amenity_facility_master.parquet', 'amenity_duplicate_candidate.parquet', 'lineage.parquet')),
    'legal_region_master': ('region', ('legal_region_master.parquet',)),
    'base_rate_history': ('finance', ('base_rate_history.parquet',)),
    'public_rental_notices': ('policy', ('public_rental_notices.parquet', 'public_rental_supplies.parquet')),
    'legal_conversion_rules': ('finance', ('legal_conversion_rules.jsonl',)),
}
STAGING = Path('data/storage/processed/.staging')


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def historical(storage, report, dataset, filename):
    rows = [r for r in report['results'] if r['dataset_id'] == dataset]
    require(len(rows) == 1 and rows[0]['status'] == 'VERIFIED', 'AUDIT_DATASET_NOT_VERIFIED')
    prefix = f'raw/{DOMAINS[dataset]}/{dataset}'
    keys = [r['manifest_key'] for r in rows[0]['runs'] if r['status'] == 'VERIFIED' and r.get('mode') == 'local_backfill']
    require(len(keys) == 1 and re.fullmatch(re.escape(prefix) + f'/runs/{audit.RUN_RE}/manifest.json', keys[0]), 'HISTORICAL_BACKFILL_NOT_UNIQUE')
    key = keys[0]
    audit.audit_run(storage, prefix, dataset, key, set())
    manifest = audit.read_manifest(storage, key)
    require(manifest.get('mode') == 'local_backfill' and len(manifest['files']) == 1, 'HISTORICAL_SOURCE_REQUIRED')
    ref = manifest['files'][0]
    require(PurePosixPath(ref['key']).name == filename, 'HISTORICAL_FILENAME_MISMATCH')
    return key, ref, manifest


def source_info(dataset, key, ref):
    return {'dataset_id': dataset, 'manifest_key': key, 'key': ref['key'], 'sha256': ref['sha256'], 'bytes': ref['bytes']}


def run_script(root, relative, *, module=False):
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(raw.ROOT / relative, target)
    # -m resolves the copied package from the isolated workspace, not the production tree.
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        'PATH', 'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'TMPDIR', 'HOME',
        'USERPROFILE', 'LOCALAPPDATA', 'APPDATA', 'SYSTEMDRIVE', 'LANG', 'LC_ALL',
        'LD_LIBRARY_PATH', 'VIRTUAL_ENV', 'PYTHONUTF8', 'PYTHONIOENCODING',
    }}
    command = [sys.executable, '-B']
    if module:
        command += ['-m', '.'.join(Path(relative).with_suffix('').parts)]
    else:
        command += [str(target)]
    subprocess.run(command, cwd=root, env=env, check=True, timeout=300)


def jsonl(path):
    rows = [json.loads(line) for line in path.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
    require(rows and all(isinstance(row, dict) for row in rows), 'JSONL_EMPTY_OR_INVALID')
    return rows


def check_lineage(rows, ref, id_col='record_id'):
    ids = [r.get(id_col) for r in rows]
    require(all(isinstance(i, str) and i for i in ids) and len(ids) == len(set(ids)), 'RECORD_ID_INVALID')
    require({r.get('source_version') for r in rows} == {ref['sha256']}, 'SOURCE_LINEAGE_MISMATCH')
    require(all(r.get('quality_status') in ('PASS', 'WARNING') for r in rows), 'SOURCE_QUALITY_INVALID')


def finance(storage, report, root):
    key, ref, _ = historical(storage, report, 'bok_base_rate', 'bok_base_rate.csv')
    root.mkdir(parents=True, exist_ok=False)
    pilot.download(storage, ref, root / 'data/storage/raw/finance/bok_base_rate.csv')
    result = pilot.finance(root, ref)
    return result, [source_info('bok_base_rate', key, ref)], [root / result['output']]


def policy(storage, report, root):
    key, ref, manifest = historical(storage, report, 'public_rental_notices', 'public_rental_notices.json')
    root.mkdir(parents=True, exist_ok=False)
    result = pilot.policy(root, storage, manifest, ref)
    require([s['stage'] for s in result['stages']] == ['collect', 'preprocess', 'handle', 'validate', 'metadata'] and all(s['status'] in ('PASS', 'WARNING') for s in result['stages']), 'POLICY_STAGE_FAILURE')
    folder = root / STAGING / 'public_rental_notices/runs' / result['run_id']
    paths = [folder / name for name in OUTPUT_NAMES['public_rental_notices'][1]]
    import pyarrow.parquet as pq
    for p in paths:
        table = pq.read_table(p)
        table.validate(full=True)
        require(table.num_rows == result['counts']['output_rows'][p.name] > 0, 'POLICY_OUTPUT_COUNT_MISMATCH')
    return result, [source_info('public_rental_notices', key, ref)], paths


def conversion(storage, report, finance_root, finance_sources):
    # Existing preprocessor explicitly expects the full rental_laws.json, not the compact article extract.
    key, ref, _ = historical(storage, report, 'rental_laws', 'rental_laws.json')
    pilot.download(storage, ref, finance_root / 'data/storage/raw/legal/rental_laws.json')
    run_script(finance_root, 'data/preprocessing/preprocess_legal_conversion_rate.py')
    rows = jsonl(finance_root / 'data/storage/interim/legal/legal_conversion_articles_cleaned.jsonl')
    check_lineage(rows, ref)
    require(len(rows) == 2 and {(r['law_id'], r['article_code']) for r in rows} == {('001248', '000702'), ('004950', '000900')}, 'CONVERSION_ARTICLE_MISMATCH')
    # Force imports to the workspace so the handler cannot read the repo's old base rate output.
    for name in ('data', 'data/handling', 'data/handling/finance'):
        (finance_root / name / '__init__.py').touch(exist_ok=True)
    run_script(finance_root, 'data/handling/finance/handle_rent_conversion.py', module=True)
    output = finance_root / STAGING / 'finance_legal/legal_conversion_rules.jsonl'
    rules = jsonl(output)
    require(len(rules) == 1 and rules[0]['handling_quality_status'] in ('PASS', 'WARNING'), 'CONVERSION_RULE_INVALID')
    rule = rules[0]
    require(rule.get('reference_date') == '2026-12-18', 'HISTORICAL_REFERENCE_DATE_CHANGED')
    require({r['record_id'] for r in rule['source_records']} == {r['record_id'] for r in rows} and {r['source_version'] for r in rule['source_records']} == {ref['sha256']}, 'CONVERSION_LINEAGE_MISMATCH')
    return {'status': 'PASS_WITH_WARNINGS', 'rows': 1, 'reference_date': rule['reference_date'], 'warning': 'HISTORICAL_LAW_EDITION_AND_REFERENCE_DATE_REVIEW_REQUIRED'}, [*finance_sources, source_info('rental_laws', key, ref)], [output]


def brokerage(storage, report, root):
    key, ref, _ = historical(storage, report, 'brokerage_laws', 'brokerage_laws.json')
    root.mkdir(parents=True, exist_ok=False)
    pilot.download(storage, ref, root / 'data/storage/raw/legal/brokerage_laws.json')
    run_script(root, 'data/preprocessing/preprocess_brokerage_laws.py')
    rows = jsonl(root / 'data/storage/interim/legal/brokerage_laws_cleaned.jsonl')
    check_lineage(rows, ref)
    # The handling job also needs an approved brokerage table. Never treat interim as processed.
    return {'status': 'PREPROCESS_PASS_HANDLING_BLOCKED', 'rows': len(rows), 'reason': 'BROKERAGE_TABLE_APPROVAL_AND_INPUT_REQUIRED'}, [source_info('brokerage_laws', key, ref)], []


class CandidateStorage(RawStorage):
    """Immutable processed/candidates/ only. RawStorage.put is intentionally not reused."""
    def put(self, key, path, sha, size):
        require(re.fullmatch(r'processed/candidates/[a-z_]+/[a-z_]+/(objects/[0-9a-f]{64}/[a-z_]+\.(parquet|jsonl)|runs/\d{8}T\d{6}Z_[0-9a-f]{32}/manifest\.json)', key), 'CANDIDATE_KEY_INVALID')
        require(0 < size <= MAX_BYTES and re.fullmatch(r'[0-9a-f]{64}', sha), 'CANDIDATE_SIZE_OR_HASH_INVALID')
        require('/objects/' not in key or f'/objects/{sha}/' in key, 'CANDIDATE_KEY_DIGEST_MISMATCH')
        require(digest(path) == (sha, size), 'CANDIDATE_FILE_CHANGED')
        checksum = base64.b64encode(bytes.fromhex(sha)).decode('ascii')
        def verify():
            head = self._head(key)
            require(head and head.get('ContentLength') == size and head.get('ChecksumSHA256') == checksum, 'CANDIDATE_S3_CHECKSUM_MISMATCH')
        if self._head(key) is not None:
            verify()
            return 'REUSED'
        try:
            with path.open('rb') as body:
                self.client.put_object(**self.common, Key=key, Body=body, ContentLength=size, ChecksumSHA256=checksum, IfNoneMatch='*')
        except ClientError as exc:
            if exc.response['Error']['Code'] not in ('412', 'PreconditionFailed'):
                raise
            verify()
            return 'REUSED'
        verify()
        return 'UPLOADED'


def processed_client(storage):
    target = CandidateStorage(storage.client, os.environ.get('S3_PROCESSED_BUCKET', ''), os.environ.get('S3_PROCESSED_BUCKET_OWNER', ''))
    require(target.common['Bucket'] != storage.common['Bucket'], 'RAW_AND_PROCESSED_BUCKET_MUST_DIFFER')
    target.check()
    block = target.client.get_public_access_block(**target.common)['PublicAccessBlockConfiguration']
    require(all(block.get(k) is True for k in ('BlockPublicAcls', 'IgnorePublicAcls', 'BlockPublicPolicy', 'RestrictPublicBuckets')), 'PUBLIC_ACCESS_BLOCK_REQUIRED')
    rules = target.client.get_bucket_encryption(**target.common)['ServerSideEncryptionConfiguration']['Rules']
    require(rules and all(r.get('ApplyServerSideEncryptionByDefault', {}).get('SSEAlgorithm') in ('AES256', 'aws:kms', 'aws:kms:dsse') for r in rules), 'ENCRYPTION_REQUIRED')
    return target


def publish(target, dataset, result, sources, paths, root, registry):
    require(result['status'] in ('PASS', 'PASS_WITH_WARNINGS', 'PENDING_APPROVAL'), 'ETL_NOT_VALIDATED')
    domain, names = OUTPUT_NAMES[dataset]
    require(tuple(p.name for p in paths) == names, 'CANDIDATE_OUTPUT_SET_MISMATCH')
    approvals = {}
    for source in sources:
        row = registry[source['dataset_id']]
        raw.approved(row)
        approvals[source['dataset_id']] = row['approval_ref']
    prefix = f'processed/candidates/{domain}/{dataset}'
    entries = []
    for path in paths:
        require(path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root.resolve()), 'CANDIDATE_PATH_INVALID')
        sha, size = digest(path)
        entries.append((path, dict(key=f'{prefix}/objects/{sha}/{path.name}', sha256=sha, bytes=size)))
    for path, entry in entries:
        target.put(entry['key'], path, entry['sha256'], entry['bytes'])
    run = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '_' + uuid4().hex
    manifest = dict(dataset_id=dataset, domain=domain, run_id=run, status='PROCESSED_CANDIDATE', service_eligible=False,
                    validation_scope='ETL_PILOT_NOT_FINAL_SERVICE_VALIDATION', validation=result, sources=sources, storage_approval_refs=approvals,
                    files=[entry for _, entry in entries], created_at=datetime.now(timezone.utc).isoformat())
    path = root / f'{dataset}_{run}_candidate_manifest.json'
    with path.open('x', encoding='utf-8') as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    key = f'{prefix}/runs/{run}/manifest.json'
    target.put(key, path, *digest(path))
    return key


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--audit-report', required=True, type=Path)
    p.add_argument('--output-dir', required=True, type=Path)
    p.add_argument('--store-candidates', action='store_true', help='Explicitly write only verified candidates to S3 Processed')
    a = p.parse_args(argv)
    report = json.loads(a.audit_report.read_text(encoding='utf-8-sig'))
    root = a.output_dir.resolve()
    require(not root.is_relative_to(raw.ROOT.resolve()), 'OUTPUT_MUST_BE_OUTSIDE_REPOSITORY')
    root.mkdir(parents=True, exist_ok=False)
    load_dotenv(raw.ROOT / '.env', override=False)
    storage = local.storage_client()
    target = processed_client(storage) if a.store_candidates else None
    registry = local.registry() if target else {}
    results = []
    finance_sources = None
    for dataset in ('base_rate_history', 'public_rental_notices', 'legal_conversion_rules', 'brokerage_laws'):
        try:
            if dataset == 'base_rate_history':
                result, sources, paths = finance(storage, report, root / 'finance')
                finance_sources = sources
            elif dataset == 'public_rental_notices':
                result, sources, paths = policy(storage, report, root / 'policy')
            elif dataset == 'legal_conversion_rules':
                require(finance_sources is not None, 'BASE_RATE_DEPENDENCY_FAILED')
                result, sources, paths = conversion(storage, report, root / 'finance', finance_sources)
            else:
                result, sources, paths = brokerage(storage, report, root / 'brokerage')
            row = dict(dataset_id=dataset, **result, sources=sources, service_eligible=False)
            if target and paths:
                row['processed_manifest_key'] = publish(target, dataset, result, sources, paths, root, registry)
            results.append(row)
        except Exception as exc:
            row = dict(dataset_id=dataset, status='FAIL', reason=audit.safe_error(exc), service_eligible=False)
            results.append(row)
        print(f"{dataset}: {row['status']} | {row.get('processed_manifest_key') or row.get('reason') or row.get('rows') or row.get('counts', '')}", flush=True)
    # Local archive has no native collection success manifest; do not fabricate one.
    results.append(dict(dataset_id='rental_laws_full_rag', status='BLOCKED_NATIVE_MANIFEST', service_eligible=False))
    print('rental_laws_full_rag: BLOCKED_NATIVE_MANIFEST')
    output = root / 'processed_etl_report.json'
    output.write_text(json.dumps({'scope': 'HISTORICAL_ETL_PILOT_NOT_RDS', 'results': results}, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'REPORT: {output}')
    return int(any(r['status'] == 'FAIL' for r in results))


if __name__ == '__main__':
    raise SystemExit(main())
