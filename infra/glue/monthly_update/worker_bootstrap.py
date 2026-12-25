"""Extract a SHA256-pinned code-only bundle and run the single-runtime worker.

--check-only imports and validates config without creating an AWS client.
Python 3.11 syntax compatible; actual Glue runtime must be tested separately.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import zipfile


def _paths(folder, names, suffix='.py'):
    return {f'data/{folder}/{name}{suffix}' for name in names.split()}


# No globbing of the repository: no raw data, validation artifacts, API keys,
# GTFS, CCTV/bell records, or lighting datasets are bundled.
FILES = frozenset().union(
    _paths('common', 'approval manifest metadata pipeline promotion redaction storage validation'),
    _paths('pipelines', '''advance_update_checkpoints bind_update_checkpoints plan_collection_schedule
        plan_update_batch publish_update_batch resume_update_batch run_update_batch update_batch_lock
        run_monthly_update_collection run_monthly_glue_batch run_monthly_glue_worker
        audit_handling_runs audit_raw_backfill raw_storage run_drive_backfill run_file_downloads
        run_local_backfill run_local_backfill_phase15 run_raw_etl_pilot run_raw_pipeline
        run_snapshot_collectors snapshot_api_worker file_download_sources prevention_pdf_validation
        run_processed_etl run_handling_integration'''),
    _paths('preprocessing', 'preprocess_bok_base_rate preprocess_public_rental_notices'),
    _paths('handling/finance', 'handle_base_rate'),
    _paths('handling/policy', 'run_public_rental_handling handle_public_rental_notices'),
    _paths('configs', '''update_dependencies update_schedule raw_sources download_sources
        snapshot_sources handling_integration_candidates local_backfill_plan
        local_backfill_phase15 drive_backfill_inventory''', '.json'),
)
# Separate reviewed compute profile; legacy direct pilot remains unchanged.
RTMS_FILES = FILES | frozenset().union(
    _paths('pipelines', '''rtms_cloud_references run_rtms_cloud_compute run_rtms_source_replay
        prepare_rtms_enriched_interim run_rtms_local_chain native_update_adapters
        finance_legal_local_adapters finance_legal_candidate_references
        safety_snapshot_adapters regional_assembly_adapters law_candidate_update run_law_source_replay'''),
    _paths('preprocessing', '''preprocess_seoul_rent prepare_seoul_building_annex_parcels
        subset_building_data extract_official_admin_codes preprocess_seoul_sgis_boundary preprocess_rental_laws'''),
    _paths('integration', '''enrich_rent assign_rent_current_admin_dongs map_legal_admin_dongs
        link_navigation_buildings link_rent_parcels enrich_detached_rent_roads map_sgis_admin_dongs'''),
    _paths('handling/price', '''run_rent_parcel_link run_seoul_rent_benchmarks
        run_seoul_admin_dong_rent_stats aggregate_seoul_rent_benchmarks'''),
    _paths('handling/legal', 'handle_laws common'),
    _paths('handling/housing', 'run_navigation_building_link'),
    _paths('handling/region', 'run_sgis_admin_mapping'),
    _paths('tests', 'test_rent_parcel_link test_seoul_rent_benchmarks test_seoul_admin_dong_rent_stats'),
)
PROFILES = {'pilot': (FILES, 'MONTHLY_PILOT_CODE_ONLY'),
            'rtms': (RTMS_FILES, 'RTMS_COMPUTE_CODE_ONLY')}
MANIFEST = 'bundle_manifest.json'
MAX_BYTES = 16 * 1024 * 1024
SHA = re.compile(r'[0-9a-f]{64}')


def require(ok, code):
    if not ok:
        raise ValueError(code)


def digest(payload):
    return hashlib.sha256(payload).hexdigest()


def extract(bundle, expected_sha, destination, *, profile="pilot"):
    require(profile in PROFILES, "UNKNOWN_BUNDLE_PROFILE")
    files, scope = PROFILES[profile]
    require(isinstance(expected_sha, str) and SHA.fullmatch(expected_sha), 'BUNDLE_SHA_REQUIRED')
    require(bundle.is_file() and not bundle.is_symlink() and bundle.stat().st_size <= MAX_BYTES,
            'BUNDLE_FILE_INVALID')
    # Validate the exact bytes that are parsed; the bundle is bounded in size.
    import io
    payload = bundle.read_bytes()
    require(digest(payload) == expected_sha, 'BUNDLE_CHECKSUM_MISMATCH')
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        entries = z.infolist()
        require(len(entries) == len(files) + 1 and {e.filename for e in entries} == files | {MANIFEST},
                'BUNDLE_FILE_SET_MISMATCH')
        require(all(not e.is_dir() and not stat.S_ISLNK(e.external_attr >> 16) for e in entries)
                and sum(e.file_size for e in entries) <= MAX_BYTES, 'BUNDLE_CONTENT_INVALID')
        manifest = json.loads(z.read(MANIFEST))
        require(manifest.get('version') == 1 and manifest.get('scope') == scope
                and set(manifest['files']) == files, 'BUNDLE_MANIFEST_MISMATCH')
        # No extractall: write only a known file set into a new private directory.
        for name in sorted(files):
            data = z.read(name)
            require(manifest['files'][name] == {'sha256': digest(data), 'bytes': len(data)},
                    'BUNDLE_MEMBER_CHECKSUM_MISMATCH')
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open('xb') as f:
                f.write(data)
    return manifest


CHECK = '''
from pathlib import Path
import boto3, pyarrow, openpyxl, dotenv, requests, yaml
from data.common.manifest import read_json
from data.pipelines import run_monthly_glue_worker, run_monthly_glue_batch, run_local_backfill, run_processed_etl
from data.pipelines import plan_update_batch, plan_collection_schedule
from data.handling.policy import run_public_rental_handling
root = Path.cwd() / 'data/configs'
graph = read_json(root / 'update_dependencies.json')
policy = read_json(root / 'update_schedule.json')
plan_update_batch.graph(graph)
plan_collection_schedule.validate(graph, policy)
registry = run_local_backfill.registry()
for name in ('bok_base_rate', 'public_rental_notices'):
    assert registry[name]['storage_policy'] == 'allowed' and registry[name]['approval_ref']
print('ISOLATED IMPORT AND CONFIG CHECK: PASS', flush=True)
'''


RTMS_CHECK = CHECK + """
import pytest, shapely, pyproj, shapefile
from data.pipelines import run_rtms_cloud_compute, prepare_rtms_enriched_interim, native_update_adapters, law_candidate_update
from data.handling.price import run_rent_parcel_link, run_seoul_rent_benchmarks, run_seoul_admin_dong_rent_stats
print('RTMS NATIVE HANDLER IMPORT CHECK: PASS', flush=True)
"""


def invoke(root, *, check_only, claim_key=None, claim_sha=None, raw_bucket=None, processed_bucket=None, owner=None, profile='pilot'):
    require(profile in PROFILES, 'INVALID_WORKER_PROFILE')
    env = os.environ.copy()
    # The finance processor must use its fresh workspace, not the caller's storage.
    env.pop('ESCAPEHOME_DATA_STORAGE', None)
    env['PYTHONPATH'] = str(root)
    env['PYTHONUTF8'] = '1'
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    if check_only:
        env['AWS_EC2_METADATA_DISABLED'] = 'true'
        # Imports and registry validation only; no network clients are created.
        command = [sys.executable, '-c', RTMS_CHECK if profile == 'rtms' else CHECK]
    else:
        require(re.fullmatch(r'control/update_batches/monthly/\d{4}-(?:0[1-9]|1[0-2])/glue_claim\.json', claim_key or '')
                and SHA.fullmatch(claim_sha or ''), 'CLAIM_REQUIRED')
        bucket = r'[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]'
        require(re.fullmatch(bucket, raw_bucket or '') and re.fullmatch(bucket, processed_bucket or '')
                and raw_bucket != processed_bucket and re.fullmatch(r'\d{12}', owner or ''), 'BUCKET_CONFIGURATION_REQUIRED')
        env.update(S3_RAW_BUCKET=raw_bucket, S3_PROCESSED_BUCKET=processed_bucket,
                   S3_RAW_BUCKET_OWNER=owner, S3_PROCESSED_BUCKET_OWNER=owner)
        command = [sys.executable, '-m', 'data.pipelines.run_monthly_glue_worker',
                   '--batch-claim-key', claim_key, '--batch-claim-sha256', claim_sha, '--execution-profile', profile]
    return subprocess.run(command, cwd=root, env=env, shell=False, check=False).returncode


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--worker-bundle', type=Path, required=True)
    p.add_argument('--worker-bundle-sha256', required=True)
    p.add_argument('--check-only', action='store_true')
    p.add_argument('--profile', choices=sorted(PROFILES), default='pilot')
    p.add_argument('--workspace', type=Path, help='Extract RTMS code into a new persistent workspace; no AWS')
    for name in ('batch-claim-key', 'batch-claim-sha256', 'raw-bucket', 'processed-bucket', 'bucket-owner'):
        p.add_argument('--' + name)
    args, _ = p.parse_known_args(argv)
    if args.workspace is not None:
        require(args.profile == 'rtms' and not args.check_only and not any((args.batch_claim_key, args.batch_claim_sha256)),
                'RTMS_WORKSPACE_EXTRACTION_ONLY')
        root = args.workspace.resolve()
        root.mkdir(parents=True, exist_ok=False)
        extract(args.worker_bundle, args.worker_bundle_sha256, root, profile=args.profile)
        print('RTMS WORKSPACE EXTRACTED:', root, flush=True)
        return 0
    with tempfile.TemporaryDirectory(prefix='escapehome-worker-code-') as folder:
        root = Path(folder).resolve()
        extract(args.worker_bundle, args.worker_bundle_sha256, root, profile=args.profile)
        print('BUNDLE INTEGRITY: PASS', flush=True)
        return invoke(root, check_only=args.check_only, claim_key=args.batch_claim_key,
                      claim_sha=args.batch_claim_sha256, raw_bucket=args.raw_bucket,
                      processed_bucket=args.processed_bucket, owner=args.bucket_owner, profile=args.profile)


if __name__ == '__main__':
    raise SystemExit(main())
