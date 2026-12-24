"""Integrate verified handling snapshots; store only permitted S3 review candidates.

No collection, reprocessing, service approval, promotion or database writes.
Unfinished datasets are deliberately excluded from this entry point.
"""
import argparse
import re
import shutil
import tempfile
from pathlib import Path

from data.common import approval, promotion
from data.common.manifest import new_run_id, now_kst, read_json, sha256_file, write_json_atomic
from data.pipelines import audit_handling_runs as handling

DATA = promotion.DATA
RUNS = {name: handling.RUNS[name] for name in (
    'public_rental_notices', 'youth_policy', 'loan_products',
)}
DEFERRED = ['amenity_reference', 'transit_reference', 'building_composition_age']
# Curated policy data requires a distinct approved storage/source registration.
CANDIDATE_INDEX = 'configs/handling_integration_candidates.json'
CANDIDATE_KEY = re.compile(
    r'processed/candidates/(finance|legal|policy|region|housing|price|amenities|safety|living)/([a-z_]+)/runs/'
    r'(\d{8}T\d{6}Z_[0-9a-f]{32})/manifest\.json'
)
SOURCE_IDS = {'public_rental_notices': 'public_rental_notices'}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def snapshot(dataset, run, root):
    row = handling.audit_one(dataset, run, root=root)
    require(row['status'] == 'VERIFIED_PENDING_APPROVAL', 'NOT_PENDING_REVIEW_CANDIDATE')
    manifest_path, report_path, eligibility_path = approval.paths(root, dataset, run)
    schema_path = report_path.parent / 'schema.json'
    controls = (manifest_path, report_path, schema_path, eligibility_path)
    require(row['control_sha256'] == {p.name: sha256_file(p) for p in controls}, 'CONTROL_CHANGED')
    manifest, report = read_json(manifest_path), read_json(report_path)
    require(manifest['dataset_id'] == dataset and manifest['run_id'] == run, 'SNAPSHOT_ID_MISMATCH')
    require(row['control_sha256'] == {p.name: sha256_file(p) for p in controls}, 'CONTROL_CHANGED')
    return row, manifest, report


def storage_state(dataset, registry):
    """Do not infer permission from service eligibility or prior local checks."""
    source_id = SOURCE_IDS.get(dataset)
    if source_id is None:
        return 'BLOCKED_SOURCE_STORAGE_APPROVAL'
    source = registry.get(source_id)
    if not source or source.get('domain') != 'policy' or source.get('storage_policy') != 'allowed':
        return 'BLOCKED_SOURCE_STORAGE_APPROVAL'
    ref = source.get('approval_ref')
    if not isinstance(ref, str) or not ref.strip():
        return 'BLOCKED_SOURCE_STORAGE_APPROVAL'
    return 'SOURCE_STORAGE_POLICY_ALLOWED'


def verify_source(storage, manifest, registry, root):
    from data.pipelines import audit_raw_backfill as raw_audit
    from data.pipelines import run_processed_etl as etl
    from data.pipelines import run_raw_pipeline as raw
    dataset = 'public_rental_notices'
    source = registry[dataset]
    raw.approved(source)
    require(source['domain'] == 'policy', 'SOURCE_DOMAIN_MISMATCH')
    inputs = [e for e in manifest['inputs'] if e['path'].startswith('storage/raw/policy/public_rental_notices/runs/')]
    require(len(inputs) == 1, 'RAW_INPUT_NOT_UNIQUE')
    expected = inputs[0]
    path = promotion.safe(root, expected['path'])
    require(path.name == 'public_rental_notices.json', 'RAW_FILENAME_MISMATCH')
    native_path = path.parent / 'manifest.json'
    native = read_json(native_path)
    relative = path.relative_to(root / 'storage/raw/policy/public_rental_notices').as_posix()
    require(native.get('dataset_id') == dataset and native.get('run_id') == path.parent.name
            and native.get('status') == 'success' and native.get('files') == [
                {'path': relative, 'sha256': expected['sha256'], 'bytes': expected['bytes']}
            ], 'NATIVE_MANIFEST_MISMATCH')
    audit = raw_audit.audit_dataset(storage, dataset, 'policy', set())
    require(audit['status'] == 'VERIFIED', 'S3_RAW_AUDIT_FAILED')
    matches = []
    for run in audit['runs']:
        if run.get('status') != 'VERIFIED' or run.get('mode') != 'local_backfill':
            continue
        key = run['manifest_key']
        m = raw_audit.read_manifest(storage, key)
        if len(m['files']) != 1:
            continue
        ref = m['files'][0]
        if (ref['sha256'], ref['bytes'], Path(ref['key']).name) != (expected['sha256'], expected['bytes'], path.name):
            continue
        sidecar = m.get('source_evidence') or m.get('source_manifest')
        if not sidecar or sidecar.get('sha256') != sha256_file(native_path):
            continue
        if raw_audit.read_manifest(storage, sidecar['key'], sidecar) != native:
            continue
        if m.get('storage_approval_refs', {}).get(dataset) != source['approval_ref']:
            continue
        matches.append(etl.source_info(dataset, key, ref))
    require(bool(matches), 'MATCHING_APPROVED_S3_RAW_NOT_FOUND')
    # Multiple verified backfills of the identical raw snapshot are equivalent here.
    return sorted(matches, key=lambda x: x['manifest_key'])[0]


def publication_evidence(row, manifest, report):
    return {
        'status': 'PENDING_APPROVAL',
        'quality': report['status'],
        'handling_run_id': row['run_id'],
        'handling_control_sha256': row['control_sha256'],
        'approval_states': row['approval_states'],
        'warnings': report['unresolved_warnings'],
        'handling_outputs': manifest['outputs'],
        'service_eligible': False,
        'lineage_storage': 'LOCAL_VERIFIED_ONLY',
        'scope': 'VERIFIED_EXISTING_HANDLING_SNAPSHOT',
    }


def publish_public_rental(storage, target, registry, root, row, manifest, report):
    from data.pipelines import run_processed_etl as etl
    source = verify_source(storage, manifest, registry, root)
    dataset = row['dataset_id']
    names = etl.OUTPUT_NAMES[dataset][1]
    outputs = {Path(e['path']).name: e for e in manifest['outputs']}
    require(set(outputs) == set(names) | {'lineage.parquet'}, 'OUTPUT_SET_MISMATCH')
    evidence = publication_evidence(row, manifest, report)
    with tempfile.TemporaryDirectory(prefix='escape-handling-integration-') as folder:
        work = Path(folder).resolve()
        paths = []
        for name in names:
            entry = outputs[name]
            dest = work / name
            shutil.copyfile(promotion.safe(root, entry['path']), dest)
            require(dest.stat().st_size == entry['bytes'] and sha256_file(dest) == entry['sha256'],
                    'SNAPSHOT_COPY_MISMATCH')
            paths.append(dest)
        # Recheck the evidence before using the existing immutable candidate publisher.
        current, _, _ = snapshot(dataset, row['run_id'], root)
        require(current == row, 'SNAPSHOT_CHANGED')
        return etl.publish(target, dataset, evidence, [source], paths, work, registry)


def run_one(dataset, run, *, root, registry, store=False, connect=None):
    row = {'dataset_id': dataset, 'run_id': run, 'service_eligible': False,
           'storage_status': 'NOT_ATTEMPTED'}
    try:
        audit, manifest, report = snapshot(dataset, run, root)
        row.update(local_status=audit['status'], quality=audit['quality'], outputs=audit['outputs'])
        row['storage_status'] = storage_state(dataset, registry)
        if store and row['storage_status'] == 'SOURCE_STORAGE_POLICY_ALLOWED':
            storage, target = connect()
            key = publish_public_rental(storage, target, registry, root, audit, manifest, report)
            row.update(storage_status='PROCESSED_CANDIDATE_STORED', processed_manifest_key=key)
    except Exception as exc:
        code = str(exc)
        # Avoid writing absolute paths, source data or credentials into error logs.
        row.update(storage_status='FAILED', reason=code if code.isascii() and code.replace('_', '').isalnum() and len(code) <= 120 else type(exc).__name__)
        row.setdefault('local_status', 'BLOCKED')
    return row


def candidate_keys(root):
    config = read_json(root / CANDIDATE_INDEX)
    keys = config['manifest_keys']
    require(config['version'] == 1 and isinstance(keys, list) and 0 < len(keys) <= 100,
            'CANDIDATE_INDEX_INVALID')
    matches = [CANDIDATE_KEY.fullmatch(key) if isinstance(key, str) else None for key in keys]
    require(all(matches), 'CANDIDATE_MANIFEST_KEY_INVALID')
    require(len({(m[1], m[2]) for m in matches}) == len(keys), 'DUPLICATE_CANDIDATE_DATASET')
    return keys


def verify_existing_candidate(target, key, *, read_manifest, check_ref):
    match = CANDIDATE_KEY.fullmatch(key)
    require(match is not None, 'CANDIDATE_MANIFEST_KEY_INVALID')
    domain, dataset, run = match.groups()
    row = {'dataset_id': dataset, 'domain': domain, 'run_id': run,
           'processed_manifest_key': key, 'service_eligible': False}
    try:
        manifest = read_manifest(target, key)
        require(manifest.get('dataset_id') == dataset and manifest.get('domain') == domain
                and manifest.get('run_id') == run and manifest.get('status') == 'PROCESSED_CANDIDATE'
                and manifest.get('service_eligible') is False, 'CANDIDATE_ID_OR_STATUS_MISMATCH')
        files = manifest.get('files')
        require(isinstance(files, list) and bool(files), 'CANDIDATE_FILES_MISSING')
        require(all(isinstance(e, dict) and isinstance(e.get('key'), str) for e in files),
                'CANDIDATE_FILE_INVALID')
        require(len({e['key'] for e in files}) == len(files), 'CANDIDATE_DUPLICATE_OBJECT')
        require(len({e['key'].split('/')[-1] for e in files}) == len(files), 'CANDIDATE_DUPLICATE_FILENAME')
        prefix = f'processed/candidates/{domain}/{dataset}'
        for entry in files:
            check_ref(target, entry, prefix, run)
        # Only the immutable processed objects are verified, not raw lineage or approval.
        row.update(storage_status='EXISTING_CANDIDATE_VERIFIED', files=files,
                   validation_scope=manifest.get('validation_scope'),
                   source_approval_revalidated=False, service_approval_revalidated=False)
    except Exception as exc:
        code = str(exc)
        row.update(storage_status='FAILED', reason=code if re.fullmatch(r'[A-Z0-9_]{3,120}', code)
                   else type(exc).__name__)
    return row


def report_existing(root, target, *, read_manifest, check_ref):
    results = [verify_existing_candidate(target, key, read_manifest=read_manifest, check_ref=check_ref)
               for key in candidate_keys(root)]
    for row in results:
        print(f"{row['dataset_id']} | {row['storage_status']} | files={len(row.get('files', []))} | {row.get('reason', '')}")
    path = root / 'storage/.runs/handling_integration' / new_run_id() / 'integration_report.json'
    path.parent.mkdir(parents=True, exist_ok=False)
    write_json_atomic(path, {'created_at': now_kst(), 'mode': 'EXISTING_S3_CANDIDATES',
                             'results': results, 'deferred_datasets': DEFERRED,
                             'service_eligible': False, 'rds_written': False,
                             's3_written': False, 'promotion_performed': False})
    print(f'REPORT: {path}')
    return int(any(r['storage_status'] != 'EXISTING_CANDIDATE_VERIFIED' for r in results))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', choices=RUNS)
    parser.add_argument('--store-candidates', action='store_true')
    parser.add_argument('--verify-existing', action='store_true', help='Verify pinned S3 candidates without uploading')
    args = parser.parse_args(argv)
    if args.verify_existing and (args.dataset or args.store_candidates):
        parser.error('--verify-existing cannot be combined with --dataset or --store-candidates')
    from data.pipelines import run_local_backfill as local, run_processed_etl as etl
    from dotenv import load_dotenv
    load_dotenv(DATA.parent / '.env', override=False)
    if args.verify_existing:
        from data.pipelines import audit_raw_backfill as raw_audit
        target = etl.processed_client(local.storage_client())
        return report_existing(DATA, target, read_manifest=raw_audit.read_manifest, check_ref=raw_audit.check_ref)
    registry = local.registry()
    clients = []

    def connect():
        if not clients:
            storage = local.storage_client()
            clients.extend((storage, etl.processed_client(storage)))
        return clients

    selected = {args.dataset: RUNS[args.dataset]} if args.dataset else RUNS
    results = [run_one(n, run, root=DATA, registry=registry, store=args.store_candidates, connect=connect)
               for n, run in selected.items()]
    for row in results:
        print(f"{row['dataset_id']} | {row['local_status']} | {row['storage_status']} | {row.get('processed_manifest_key', row.get('reason', ''))}")
    path = DATA / 'storage/.runs/handling_integration' / new_run_id() / 'integration_report.json'
    path.parent.mkdir(parents=True, exist_ok=False)
    write_json_atomic(path, {'created_at': now_kst(), 'results': results, 'deferred_datasets': DEFERRED,
                             'service_eligible': False, 'rds_written': False, 'promotion_performed': False})
    print(f'REPORT: {path}')
    return int(any(r['storage_status'] == 'FAILED' or (args.store_candidates and r['storage_status'] != 'PROCESSED_CANDIDATE_STORED') for r in results))


if __name__ == '__main__':
    raise SystemExit(main())
