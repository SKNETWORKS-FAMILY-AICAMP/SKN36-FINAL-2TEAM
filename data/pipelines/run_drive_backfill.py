"""#121: plan or explicitly backfill existing Google Drive files via Drive for desktop."""
import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import load_dotenv

from data.pipelines.raw_storage import MAX_BYTES, RawStorage, digest

ROOT = Path(__file__).resolve().parents[2]
PLAN = ROOT / 'data/configs/drive_backfill_inventory.json'
RESTRICTED = {'youth_life_survey', 'household_income_expenditure_survey'}
EXCLUDED = {'cctv', 'cctv_seoul', 'emergency_bells', 'emergency_bells_seoul'}
DOMAINS = {'finance', 'legal', 'housing', 'price', 'region', 'amenities', 'transport', 'safety', 'policy', 'demographics', 'living'}


def component(value):
    if not isinstance(value, str) or not value or value in {'.', '..'} or any(c in value for c in '/\\:\x00'):
        raise ValueError('Unsafe path component')
    return value


def load_plan(path=PLAN):
    plan = json.loads(path.read_text(encoding='utf-8-sig'))
    if plan['version'] != 1:
        raise ValueError('Unknown inventory version')
    seen = set()
    for row in plan['datasets']:
        name = row['id']
        if not re.fullmatch(r'[a-z][a-z0-9_]*', name) or name in seen or name in RESTRICTED or name in EXCLUDED:
            raise ValueError('Invalid, duplicate or restricted source')
        seen.add(name)
        if row['domain'] not in DOMAINS or row['kind'] not in ('raw_candidate', 'excluded'):
            raise ValueError('Invalid dataset classification')
        if row['storage_policy'] not in ('allowed', 'review_required', 'restricted'):
            raise ValueError('Invalid storage policy')
        for part in row['folder'].split('/'):
            component(part)
        names = set()
        if not row['files']:
            raise ValueError('Empty dataset inventory')
        for f in row['files']:
            filename = component(f['name'])
            if filename.casefold() in names or type(f['bytes']) is not int or f['bytes'] <= 0:
                raise ValueError('Invalid or duplicate inventory file')
            names.add(filename.casefold())
    return plan


def require_approval(row):
    ref = row.get('approval_ref')
    if (row['id'] in RESTRICTED or row['id'] in EXCLUDED or row['kind'] != 'raw_candidate' or row['storage_policy'] != 'allowed'
            or not isinstance(ref, str) or not ref.strip()):
        raise ValueError('Backfill blocked: raw classification and documented source approval required')


def source_path(root, row, f):
    path = root.joinpath(*PurePosixPath(row['folder']).parts, f['name'])
    if not path.resolve().is_relative_to(root.resolve()) or path.is_symlink():
        raise ValueError('Source escapes Drive root or is a symbolic link')
    return path


def inspect(root, row, f):
    try:
        path = source_path(root, row, f)
        if not path.is_file():
            return 'MISSING', None
        size = path.stat().st_size
        if size != f['bytes']:
            return 'SIZE_MISMATCH', size
        if size > MAX_BYTES:
            return 'MULTIPART_REQUIRED', size
        return 'FOUND_SIZE_MATCH', size
    except (OSError, ValueError):
        return 'UNREADABLE_OR_UNSAFE', None


def inventory(root, plan):
    rows = []
    for row in plan['datasets']:
        entries = []
        for f in row['files']:
            status, size = inspect(root, row, f)
            entries.append(dict(name=f['name'], expected_bytes=f['bytes'], local_bytes=size, status=status))
        rows.append(dict(dataset_id=row['id'], kind=row['kind'], storage_policy=row['storage_policy'],
                         folder=row['folder'], files=entries))
    return dict(inventory_version=plan['version'], scope='metadata only; no source bytes read or uploaded',
                datasets=rows, unresolved=plan['unresolved'])


def copy_verified(source, target, size):
    before = source.stat()
    if before.st_size != size or not 0 < size <= MAX_BYTES:
        raise ValueError('Source size changed or unsupported')
    shutil.copyfile(source, target)
    after = source.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or target.stat().st_size != size:
        raise ValueError('Source changed during snapshot')
    return digest(target)


def publish(storage, root, row, work):
    require_approval(row)
    if any(inspect(root, row, f)[0] != 'FOUND_SIZE_MATCH' for f in row['files']):
        raise ValueError('Dataset incomplete or metadata changed; refresh inventory before upload')
    prefix = f"raw/{row['domain']}/{row['id']}"
    entries = []
    for f in row['files']:
        path = source_path(root, row, f)
        snapshot = work / 'snapshot.bin'
        sha, size = copy_verified(path, snapshot, f['bytes'])
        key = f"{prefix}/objects/{sha}/{f['name']}"
        result = storage.put(key, snapshot, sha, size)
        snapshot.unlink()
        entries.append(dict(key=key, sha256=sha, bytes=size, source_path=f"{row['folder']}/{f['name']}"))
        print(f'{result}: {key}')
    run = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '_' + uuid4().hex
    manifest = dict(dataset_id=row['id'], run_id=run, mode='drive_backfill', status='RAW_STORED',
                    service_eligible=False, source_validation='DRIVE_METADATA_SIZE_AND_LOCAL_SHA256_ONLY',
                    drive_folder_id=row['drive_folder_id'], storage_approval_ref=row['approval_ref'],
                    created_at=datetime.now(timezone.utc).isoformat(), files=entries)
    path = work / 'manifest.json'
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    key = f'{prefix}/runs/{run}/manifest.json'
    storage.put(key, path, *digest(path))
    print(f'RAW STORED: {key}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['inventory', 'backfill'])
    parser.add_argument('--drive-root', type=Path, required=True)
    parser.add_argument('--dataset')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    try:
        root = args.drive_root.resolve(strict=True)
        if not root.is_dir():
            raise ValueError('Drive root must be a directory')
        plan = load_plan()
        if args.mode == 'inventory':
            report = inventory(root, plan)
            if args.report:
                args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
            for row in report['datasets']:
                found = sum(f['status'] == 'FOUND_SIZE_MATCH' for f in row['files'])
                print(f"{row['dataset_id']}: {found}/{len(row['files'])} | {row['kind']} | {row['storage_policy']}")
            if args.report:
                print(f'REPORT: {args.report}')
            return 0
        row = next((x for x in plan['datasets'] if x['id'] == args.dataset), None)
        if row is None:
            raise ValueError('Select one known dataset with --dataset')
        require_approval(row)
        if any(inspect(root, row, f)[0] != 'FOUND_SIZE_MATCH' for f in row['files']):
            raise ValueError('Dataset incomplete or metadata changed')
        load_dotenv(ROOT / '.env', override=False)
        session = boto3.Session(region_name=os.getenv('AWS_REGION') or os.getenv('AWS_DEFAULT_REGION') or 'ap-northeast-2')
        client = session.client('s3', config=Config(retries={'mode':'standard','max_attempts':4}))
        storage = RawStorage(client, os.getenv('S3_RAW_BUCKET',''), os.getenv('S3_RAW_BUCKET_OWNER',''))
        storage.check()
        block = client.get_public_access_block(**storage.common)['PublicAccessBlockConfiguration']
        if not all(block.get(k) is True for k in ('BlockPublicAcls','IgnorePublicAcls','BlockPublicPolicy','RestrictPublicBuckets')):
            raise ValueError('Raw bucket public access protection incomplete')
        rules = client.get_bucket_encryption(**storage.common)['ServerSideEncryptionConfiguration']['Rules']
        if not rules or not all(r.get('ApplyServerSideEncryptionByDefault', {}).get('SSEAlgorithm') in ('AES256','aws:kms','aws:kms:dsse') for r in rules):
            raise ValueError('Raw bucket encryption not verified')
        with tempfile.TemporaryDirectory(prefix='escape-drive-raw-') as tmp:
            publish(storage, root, row, Path(tmp))
        return 0
    except ClientError as exc:
        print(f"AWS FAILED: {exc.operation_name} {exc.response['Error']['Code']}", file=sys.stderr)
    except (OSError, BotoCoreError) as exc:
        print(f'PIPELINE FAILED: {type(exc).__name__}', file=sys.stderr)
    except (ValueError, KeyError, TypeError) as exc:
        print(f'PIPELINE FAILED: {exc}', file=sys.stderr)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
