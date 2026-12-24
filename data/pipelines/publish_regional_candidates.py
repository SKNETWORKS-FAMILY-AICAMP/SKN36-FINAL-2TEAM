"""Publish explicitly reviewed regional snapshot tables, not raw sources or service releases."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

# Only the nine outputs of assemble_regional_candidates are eligible for this adapter.
TABLES = {
    'admin_region_master': ('region', 'admin_region_master.parquet'),
    'admin_region_boundary': ('region', 'admin_region_boundary.parquet'),
    'building_composition_age': ('housing', 'building_composition_age.parquet'),
    'admin_dong_rent_stats': ('price', 'admin_dong_rent_stats.parquet'),
    'amenity_dong_feature_quality': ('amenities', 'amenity_dong_feature_quality.parquet'),
    'crime_district_reference': ('safety', 'crime_district_reference.parquet'),
    'crime_city_reference': ('safety', 'crime_city_reference.parquet'),
    'police_district_reference': ('safety', 'police_district_reference.parquet'),
    'admin_dong_features': ('living', 'admin_dong_features_candidate.parquet'),
}
EXCLUDED = {'security_lights', 'street_lights'}
RUN_PATTERN = r'\d{8}T\d{6}_[0-9a-f]{4}'
BLOCKED_PATH_PARTS = ('security_lights', 'street_lights', 'gtfs', 'cctv', 'emergency_bells')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def snapshot_plan(manifest, run, *, include_safety_aggregates=False):
    require(re.fullmatch(RUN_PATTERN, run), 'INVALID_ASSEMBLY_RUN')
    require(manifest.get('dataset_id') == 'regional_recommendation_candidates'
            and manifest.get('run_id') == run
            and manifest.get('status') == 'REGIONAL_CANDIDATE_ASSEMBLED'
            and manifest.get('service_eligible') is False
            and manifest.get('promotion_performed') is False
            and manifest.get('s3_written') is False
            and manifest.get('rds_written') is False, 'INVALID_ASSEMBLY_SNAPSHOT')
    require(set(manifest.get('excluded_datasets', [])) == EXCLUDED, 'EXCLUSION_POLICY_MISMATCH')
    require(manifest.get('rent_audit', {}).get('status') in {
        'VERIFIED_PENDING_APPROVAL', 'VERIFIED_PROMOTION_READY'}, 'RENT_AUDIT_BLOCKED')
    tables = manifest['candidate_tables']
    require(set(tables) == set(TABLES), 'TABLE_SET_MISMATCH')
    require(len({e['path'] for e in tables.values()}) == len(TABLES), 'DUPLICATE_TABLE_PATH')
    evidence = {e['path']: e for e in manifest['inputs'] + manifest['outputs']}
    result = []
    for name, (domain, filename) in TABLES.items():
        entry = tables[name]
        path = entry['path']
        require(isinstance(path, str) and path.split('/')[-1] == filename
                and not any(term in path.casefold() for term in BLOCKED_PATH_PARTS)
                and not path.startswith('storage/raw/'), 'FORBIDDEN_TABLE_PATH')
        require(type(entry['bytes']) is int and entry['bytes'] > 0
                and re.fullmatch(r'[0-9a-f]{64}', entry['sha256'])
                and type(entry['rows']) is int and entry['rows'] > 0, 'INVALID_TABLE_METADATA')
        ref = {k: entry[k] for k in ('path', 'sha256', 'bytes')}
        require(evidence.get(path) == ref, 'TABLE_NOT_BOUND_TO_ASSEMBLY_EVIDENCE')
        # The combined wide table includes CCTV/bell aggregate features. Raw records are never eligible.
        allowed = name != 'admin_dong_features' or include_safety_aggregates
        result.append({'dataset_id': name, 'domain': domain, **entry,
                       'storage_status': 'REVIEW_REQUIRED' if allowed else 'SAFETY_AGGREGATE_REVIEW_REQUIRED'})
    return result


def review_attestation(reviewed_by, review_ref, confirm_private_s3):
    require(confirm_private_s3 is True, 'EXPLICIT_PRIVATE_S3_REVIEW_REQUIRED')
    require(isinstance(reviewed_by, str) and 0 < len(reviewed_by.strip()) <= 100
            and isinstance(review_ref, str) and 0 < len(review_ref.strip()) <= 500,
            'REVIEWER_AND_EVIDENCE_REFERENCE_REQUIRED')
    return {'type': 'OPERATOR_ATTESTED_TEAM_REVIEW', 'reviewed_by': reviewed_by.strip(),
            'review_ref': review_ref.strip(), 'scope': 'EXACT_DERIVED_SNAPSHOT_PRIVATE_S3_ONLY',
            'underlying_source_and_derivative_storage_review_attested': True,
            'independent_license_verification_performed': False}


def candidate_document(row, assembly, assembly_sha, review):
    dataset, domain = row['dataset_id'], row['domain']
    prefix = f'processed/candidates/{domain}/{dataset}'
    file_ref = {'key': f"{prefix}/objects/{row['sha256']}/{Path(row['path']).name}",
                'sha256': row['sha256'], 'bytes': row['bytes']}
    document = {
        'dataset_id': dataset, 'domain': domain, 'status': 'PROCESSED_CANDIDATE',
        'service_eligible': False, 'validation_scope': 'LOCAL_ASSEMBLY_OPERATOR_REVIEWED_STORAGE_ONLY',
        'assembly_run_id': assembly['run_id'], 'assembly_sha256': assembly_sha,
        'assembly_created_at': assembly['created_at'], 'storage_review': review,
        'raw_source_identity_independently_revalidated': False,
        'housing_policy_status': assembly['housing_policy_status'],
        'excluded_datasets': sorted(EXCLUDED), 'files': [file_ref],
        'rows': row['rows'], 'key': row['key'],
    }
    # Stable identity: a retry of the exact reviewed snapshot reuses both object and manifest.
    when = datetime.fromisoformat(assembly['created_at'])
    require(when.utcoffset() is not None, 'ASSEMBLY_TIMEZONE_REQUIRED')
    canonical = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    run = when.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '_' + hashlib.sha256(canonical).hexdigest()[:32]
    document['run_id'] = run
    return f'{prefix}/runs/{run}/manifest.json', document


def publish_one(target, row, assembly, assembly_sha, review, *, path, verify_remote):
    require(row['storage_status'] == 'REVIEW_REQUIRED', 'TABLE_STORAGE_BLOCKED')
    require(review == review_attestation(review.get('reviewed_by'), review.get('review_ref'),
                                         review.get('underlying_source_and_derivative_storage_review_attested')),
            'INVALID_STORAGE_REVIEW')
    key, document = candidate_document(row, assembly, assembly_sha, review)
    entry = document['files'][0]
    object_status = target.put(entry['key'], path, entry['sha256'], entry['bytes'])
    payload = json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2).encode('utf-8')
    with tempfile.TemporaryDirectory(prefix='escape-regional-candidate-') as directory:
        manifest_path = Path(directory) / 'manifest.json'
        manifest_path.write_bytes(payload)
        manifest_status = target.put(key, manifest_path, hashlib.sha256(payload).hexdigest(), len(payload))
    verify_remote(target, key, document)
    return {'dataset_id': row['dataset_id'], 'storage_status': 'PROCESSED_CANDIDATE_STORED',
            'object_status': object_status, 'manifest_status': manifest_status,
            'processed_manifest_key': key, 'service_eligible': False}


STORED = 'PROCESSED_CANDIDATE_STORED'
REUSED = 'PROCESSED_CANDIDATE_REUSED'


def table_identity(row):
    return (row['dataset_id'], row['domain'], Path(row['path']).name,
            row['sha256'], row['bytes'], row['rows'], row.get('columns'), tuple(row['key']))


def reuse_plan(rows, previous, load_assembly):
    """Compare exact table bytes and reconstruct prior immutable remote references.

    A reused table keeps its original manifest and source binding. It does not
    acquire new provenance, storage approval, or service eligibility.
    """
    require(previous.get('service_eligible') is False and previous.get('rds_written') is False
            and previous.get('glue_invocations') == 0, 'INVALID_PREVIOUS_STORAGE_REPORT')
    old, old_sha = load_assembly(previous['assembly_run_id'])
    require(old_sha == previous['assembly_sha256'], 'PREVIOUS_ASSEMBLY_HASH_MISMATCH')
    old_rows = {r['dataset_id']: r for r in snapshot_plan(old, old['run_id'], include_safety_aggregates=True)}
    results = previous['results']
    require(isinstance(results, list) and len(results) == len(TABLES)
            and {r['dataset_id'] for r in results} == set(TABLES)
            and all(r.get('storage_status') in {STORED, REUSED} and r.get('service_eligible') is False
                    for r in results), 'PREVIOUS_STORAGE_INCOMPLETE')
    by_name = {r['dataset_id']: r for r in results}
    reused = {}
    for row in rows:
        name = row['dataset_id']
        if table_identity(row) != table_identity(old_rows[name]):
            continue
        prior = by_name[name]
        if prior['storage_status'] == STORED:
            origin, origin_sha, review = old, old_sha, previous['storage_review']
        else:
            origin, origin_sha = load_assembly(prior['origin_assembly_run_id'])
            require(origin_sha == prior['origin_assembly_sha256'], 'REUSE_ORIGIN_HASH_MISMATCH')
            review = prior['origin_storage_review']
        require(isinstance(review, dict) and review == review_attestation(
            review.get('reviewed_by'), review.get('review_ref'),
            review.get('underlying_source_and_derivative_storage_review_attested')),
            'INVALID_PREVIOUS_STORAGE_REVIEW')
        origin_rows = {r['dataset_id']: r for r in snapshot_plan(origin, origin['run_id'], include_safety_aggregates=True)}
        origin_row = origin_rows[name]
        require(table_identity(origin_row) == table_identity(row), 'REUSE_TABLE_IDENTITY_MISMATCH')
        key, document = candidate_document(origin_row, origin, origin_sha, review)
        require(prior['processed_manifest_key'] == key, 'REUSE_MANIFEST_KEY_MISMATCH')
        reused[name] = (key, document, {
            'dataset_id': name, 'storage_status': REUSED, 'processed_manifest_key': key,
            'origin_assembly_run_id': origin['run_id'], 'origin_assembly_sha256': origin_sha,
            'origin_storage_review': review, 'reuse_scope': 'EXACT_TABLE_BYTES_NOT_NEW_SOURCE_BINDING',
            'service_eligible': False,
        })
    return reused


def main(argv=None):
    from data.common.manifest import file_entry, new_run_id, now_kst, read_json, write_json_atomic
    from data.common.promotion import safe, verify

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--assembly-run', required=True)
    parser.add_argument('--data-root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--store-candidates', action='store_true')
    parser.add_argument('--previous-storage-report', type=Path, help='Reuse exact unchanged tables from a complete prior regional storage receipt')
    parser.add_argument('--confirm-private-s3', action='store_true', help='Attest actual review of underlying sources and exact derived snapshots for private S3')
    parser.add_argument('--include-safety-aggregates', action='store_true', help='Also attest that CCTV/bell aggregate features may be stored (never raw)')
    parser.add_argument('--reviewed-by')
    parser.add_argument('--review-ref')
    args = parser.parse_args(argv)
    root = args.data_root.resolve()
    require(re.fullmatch(RUN_PATTERN, args.assembly_run), 'INVALID_ASSEMBLY_RUN')
    manifest_path = safe(root, f'storage/.runs/handling_integration/{args.assembly_run}/manifest.json')
    snapshot = file_entry(manifest_path, root)
    assembly = read_json(manifest_path)
    rows = snapshot_plan(assembly, args.assembly_run, include_safety_aggregates=args.include_safety_aggregates)
    review = review_attestation(args.reviewed_by, args.review_ref, args.confirm_private_s3) if args.store_candidates else None
    # Validate all direct assembly evidence before any network write. This does not re-run handling.
    entries = {e['path']: e for e in assembly['inputs'] + assembly['outputs'] + [snapshot]}
    verify(root, list(entries.values()))
    reused, prior_entry = {}, None
    if args.previous_storage_report:
        prior_path = args.previous_storage_report.resolve()
        require(prior_path.is_relative_to(root), 'PREVIOUS_STORAGE_REPORT_OUTSIDE_ROOT')
        rel = prior_path.relative_to(root).as_posix()
        require(re.fullmatch(r'storage/\.runs/regional_storage/' + RUN_PATTERN + r'/report\.json', rel),
                'INVALID_PREVIOUS_STORAGE_REPORT_PATH')
        prior_entry = file_entry(safe(root, rel), root)
        previous = read_json(prior_path)
        def load_assembly(run):
            require(isinstance(run, str) and re.fullmatch(RUN_PATTERN, run), 'INVALID_ORIGIN_RUN')
            path = safe(root, f'storage/.runs/handling_integration/{run}/manifest.json')
            entry = file_entry(path, root)
            doc = read_json(path)
            require(doc.get('run_id') == run, 'ORIGIN_RUN_MISMATCH')
            verify(root, [entry])
            return doc, entry['sha256']
        reused = reuse_plan(rows, previous, load_assembly)
        verify(root, [prior_entry])
    changed = [r for r in rows if r['dataset_id'] not in reused]
    print('REGIONAL STORAGE PREFLIGHT: PASS')
    for row in rows:
        status = 'REUSE_PENDING_REMOTE_VERIFICATION' if row['dataset_id'] in reused else row['storage_status']
        print(f"{row['dataset_id']} | {row['rows']:,} rows | {status}")
    print('UNCHANGED TABLES:', len(reused))
    print('CHANGED OR NEW TABLES:', len(changed))
    if not args.store_candidates:
        print('DRY RUN: NO AWS CONNECTION OR WRITE')
        return 0

    if prior_entry is not None:
        require(all(r['storage_status'] == 'REVIEW_REQUIRED' for r in changed), 'CHANGED_TABLE_STORAGE_REVIEW_REQUIRED')

    from dotenv import load_dotenv
    from data.pipelines import run_local_backfill as local, run_processed_etl as etl, audit_raw_backfill as audit
    load_dotenv(root.parent / '.env', override=False)
    target = etl.processed_client(local.storage_client())

    def verify_remote(storage, key, expected):
        require(audit.read_manifest(storage, key) == expected, 'REMOTE_MANIFEST_MISMATCH')
        prefix = key.split('/runs/')[0]
        for entry in expected['files']:
            audit.check_ref(storage, entry, prefix, expected['run_id'])

    # Verify every reused object and original manifest before publishing any change.
    for key, document, _ in reused.values():
        verify_remote(target, key, document)
    if prior_entry is not None:
        verify(root, [prior_entry, snapshot])
    results = []
    for row in rows:
        if row['dataset_id'] in reused:
            result = reused[row['dataset_id']][2]
            results.append(result)
            print(f"{row['dataset_id']} | {REUSED} | {result['processed_manifest_key']}")
            continue
        if row['storage_status'] != 'REVIEW_REQUIRED':
            results.append({'dataset_id': row['dataset_id'], 'storage_status': row['storage_status'], 'service_eligible': False})
            continue
        try:
            verify(root, [snapshot])
            result = publish_one(target, row, assembly, snapshot['sha256'], review,
                                 path=safe(root, row['path']), verify_remote=verify_remote)
        except Exception as exc:
            # Don't expose credentials or arbitrary source content in logs.
            result = {'dataset_id': row['dataset_id'], 'storage_status': 'FAILED',
                      'reason': audit.safe_error(exc), 'service_eligible': False}
        results.append(result)
        print(f"{row['dataset_id']} | {result['storage_status']} | {result.get('processed_manifest_key', result.get('reason', ''))}")
    report = root / 'storage/.runs/regional_storage' / new_run_id() / 'report.json'
    write_json_atomic(report, {'assembly_run_id': args.assembly_run, 'assembly_sha256': snapshot['sha256'],
                              'created_at': now_kst(), 'results': results, 'storage_review': review,
                              'previous_storage_report': prior_entry,
                              'reused_tables': len(reused), 'changed_tables': len(changed),
                              'service_eligible': False, 'rds_written': False, 'glue_invocations': 0})
    print('REPORT:', report)
    return int(any(r['storage_status'] not in {STORED, REUSED} for r in results))


if __name__ == '__main__':
    raise SystemExit(main())
