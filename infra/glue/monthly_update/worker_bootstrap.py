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
MANIFEST = 'bundle_manifest.json'
MAX_BYTES = 16 * 1024 * 1024
SHA = re.compile(r'[0-9a-f]{64}')


def require(ok, code):
    if not ok:
        raise ValueError(code)


def digest(payload):
    return hashlib.sha256(payload).hexdigest()


def extract(bundle, expected_sha, destination):
    require(isinstance(expected_sha, str) and SHA.fullmatch(expected_sha), 'BUNDLE_SHA_REQUIRED')
    require(bundle.is_file() and not bundle.is_symlink() and bundle.stat().st_size <= MAX_BYTES,
            'BUNDLE_FILE_INVALID')
    # Validate the exact bytes that are parsed; the bundle is bounded in size.
    import io
    payload = bundle.read_bytes()
    require(digest(payload) == expected_sha, 'BUNDLE_CHECKSUM_MISMATCH')
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        entries = z.infolist()
        require(len(entries) == len(FILES) + 1 and {e.filename for e in entries} == FILES | {MANIFEST},
                'BUNDLE_FILE_SET_MISMATCH')
        require(all(not e.is_dir() and not stat.S_ISLNK(e.external_attr >> 16) for e in entries)
                and sum(e.file_size for e in entries) <= MAX_BYTES, 'BUNDLE_CONTENT_INVALID')
        manifest = json.loads(z.read(MANIFEST))
        require(manifest.get('version') == 1 and manifest.get('scope') == 'MONTHLY_PILOT_CODE_ONLY'
                and set(manifest['files']) == FILES, 'BUNDLE_MANIFEST_MISMATCH')
        # No extractall: write only a known file set into a new private directory.
        for name in sorted(FILES):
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


def invoke(root, *, check_only, claim_key=None, claim_sha=None, raw_bucket=None, processed_bucket=None, owner=None):
    env = os.environ.copy()
    # The finance processor must use its fresh workspace, not the caller's storage.
    env.pop('ESCAPEHOME_DATA_STORAGE', None)
    env['PYTHONPATH'] = str(root)
    env['PYTHONUTF8'] = '1'
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    if check_only:
        env['AWS_EC2_METADATA_DISABLED'] = 'true'
        # Imports and registry validation only; no network clients are created.
        command = [sys.executable, '-c', CHECK]
    else:
        require(re.fullmatch(r'control/update_batches/monthly/\d{4}-(?:0[1-9]|1[0-2])/glue_claim\.json', claim_key or '')
                and SHA.fullmatch(claim_sha or ''), 'CLAIM_REQUIRED')
        bucket = r'[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]'
        require(re.fullmatch(bucket, raw_bucket or '') and re.fullmatch(bucket, processed_bucket or '')
                and raw_bucket != processed_bucket and re.fullmatch(r'\d{12}', owner or ''), 'BUCKET_CONFIGURATION_REQUIRED')
        env.update(S3_RAW_BUCKET=raw_bucket, S3_PROCESSED_BUCKET=processed_bucket,
                   S3_RAW_BUCKET_OWNER=owner, S3_PROCESSED_BUCKET_OWNER=owner)
        command = [sys.executable, '-m', 'data.pipelines.run_monthly_glue_worker',
                   '--batch-claim-key', claim_key, '--batch-claim-sha256', claim_sha]
    return subprocess.run(command, cwd=root, env=env, shell=False, check=False).returncode


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--worker-bundle', type=Path, required=True)
    p.add_argument('--worker-bundle-sha256', required=True)
    p.add_argument('--check-only', action='store_true')
    for name in ('batch-claim-key', 'batch-claim-sha256', 'raw-bucket', 'processed-bucket', 'bucket-owner'):
        p.add_argument('--' + name)
    args, _ = p.parse_known_args(argv)
    with tempfile.TemporaryDirectory(prefix='escapehome-worker-code-') as folder:
        root = Path(folder).resolve()
        extract(args.worker_bundle, args.worker_bundle_sha256, root)
        print('BUNDLE INTEGRITY: PASS', flush=True)
        return invoke(root, check_only=args.check_only, claim_key=args.batch_claim_key,
                      claim_sha=args.batch_claim_sha256, raw_bucket=args.raw_bucket,
                      processed_bucket=args.processed_bucket, owner=args.bucket_owner)


if __name__ == '__main__':
    raise SystemExit(main())
