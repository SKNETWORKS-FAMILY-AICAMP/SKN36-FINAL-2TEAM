"""Phase 1: check AWS, inventory local raw, backfill or collect one approved source."""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import load_dotenv

from data.pipelines.raw_storage import MAX_BYTES, RawStorage, digest

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / 'data/storage/raw'
REGISTRY = ROOT / 'data/configs/raw_sources.json'
TOKEN = re.compile(r'[a-z][a-z0-9_]*')
# Only independently checked, self-contained collector entrypoints are wired here.
PILOTS = {
    'bok_base_rate': ('finance', 'bok_base_rate.csv', 'collect_bok_base_rate.py', ['ECOS_API_KEY']),
    'brokerage_tables': ('finance', 'brokerage_tables.json', 'collect_brokerage_tables.py', []),
    'legal_conversion_articles': ('legal', 'legal_conversion_articles.json', 'collect_legal_conversion_rate.py', ['LAW_API_OC']),
    'brokerage_laws': ('legal', 'brokerage_laws.json', 'collect_brokerage_laws.py', ['LAW_API_OC']),
}


# Existing collectors write root-level files, but manually organized raw files
# may live under the confirmed domain folders. Never guess paths by filename.
BACKFILL_ALIASES = {
    'bok_base_rate': ('finance/bok_base_rate.csv',),
    'brokerage_tables': ('legal/brokerage_tables.json',),
    'brokerage_laws': ('legal/brokerage_laws.json',),
    'legal_conversion_articles': ('legal/legal_conversion_articles.json',),
}


def backfill_candidates(row):
    return (row['path'], *BACKFILL_ALIASES.get(row['id'], ()))


def present_candidates(row):
    return [rel for rel in backfill_candidates(row)
            if (RAW / rel).exists() or (RAW / rel).is_symlink()]


def resolve_backfill(row):
    present = present_candidates(row)
    if not present:
        raise ValueError('Expected raw source missing: ' + ', '.join(backfill_candidates(row)))
    if len(present) != 1:
        raise ValueError('Multiple raw source candidates; reconcile before upload')
    return present[0]


def load_sources(path=REGISTRY):
    data = json.loads(path.read_text(encoding='utf-8'))
    if data['version'] != 1 or not isinstance(data['datasets'], list):
        raise ValueError('Invalid registry')
    result = {}
    for row in data['datasets']:
        name = row['id']
        if not TOKEN.fullmatch(name) or name in result or name not in PILOTS:
            raise ValueError('Unknown or duplicate source; register an adapter first')
        if tuple(row[k] for k in ('domain', 'path', 'collector', 'auth_env')) != PILOTS[name]:
            raise ValueError('Registry does not match verified adapter')
        if row['storage_policy'] not in ('allowed', 'restricted', 'review_required'):
            raise ValueError('Invalid storage policy')
        result[name] = row
    return result


def approved(row):
    ref = row.get('approval_ref')
    if row['storage_policy'] != 'allowed' or not isinstance(ref, str) or not ref.strip():
        raise ValueError('Cloud storage blocked: source approval reference required')


def snapshot(source: Path, target: Path):
    if source.is_symlink() or not source.is_file() or not source.resolve().is_relative_to(RAW.resolve()):
        raise ValueError('Expected raw source missing or unsafe')
    before = source.stat()
    if not 0 < before.st_size <= MAX_BYTES:
        raise ValueError('Empty or oversized source')
    shutil.copyfile(source, target)
    after = source.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError('Source changed during copy')


def collect(row, work: Path) -> Path:
    for key in row['auth_env']:
        if not os.getenv(key):
            raise ValueError(f'Missing collector environment variable: {key}')

    work = work.resolve()
    script = work / 'data/collection' / row['collector']
    script.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / 'data/collection' / row['collector'], script)

    storage_root = work / 'data/storage'
    raw_root = (storage_root / 'raw').resolve()

    # Accept the #120 output and the explicitly registered legacy path.
    relatives = (
        ('finance/bok_base_rate.csv', row['path'])
        if row['id'] == 'bok_base_rate'
        else (row['path'],)
    )
    candidates = [raw_root / rel for rel in dict.fromkeys(relatives)]

    if any(p.exists() or p.is_symlink() for p in candidates):
        raise ValueError('Collector workspace already contains raw output')

    env = {
        k: v for k, v in os.environ.items()
        if not k.upper().startswith('AWS_')
    }
    env['ESCAPEHOME_DATA_STORAGE'] = str(storage_root)
    env['PYTHONUTF8'] = '1'

    subprocess.run(
        [sys.executable, str(script)],
        cwd=work,
        env=env,
        check=True,
        timeout=3600,
        shell=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    present = [p for p in candidates if p.exists() or p.is_symlink()]
    if len(present) > 1:
        raise ValueError('Multiple collector outputs; reconcile before upload')
    if not present:
        raise ValueError('Collector produced no fresh valid raw output')

    out = present[0]
    if (
        out.is_symlink()
        or not out.is_file()
        or not out.resolve().is_relative_to(raw_root)
        or not 0 < out.stat().st_size <= MAX_BYTES
    ):
        raise ValueError('Collector produced no fresh valid raw output')

    return out


def publish(storage, row, mode, *, work):
    approved(row)
    if mode == 'backfill':
        source_path = resolve_backfill(row)
        path = work / row['path']
        snapshot(RAW / source_path, path)
    elif mode == 'collect':
        path = collect(row, work)
        source_path = path.relative_to(
            (work / 'data/storage/raw').resolve()
        ).as_posix()
    else:
        raise ValueError('Invalid mode')
    sha, size = digest(path)
    prefix = f"raw/{row['domain']}/{row['id']}"
    key = f'{prefix}/objects/{sha}/{path.name}'
    result = storage.put(key, path, sha, size)
    run = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '_' + uuid4().hex
    manifest = dict(dataset_id=row['id'], run_id=run, mode=mode,
                    status='RAW_STORED', service_eligible=False,
                    storage_approval_ref=row['approval_ref'], created_at=datetime.now(timezone.utc).isoformat(),
                    source_path=source_path,
                    collector_sha256=digest(work / 'data/collection' / row['collector'])[0] if mode == 'collect' else None,
                    files=[dict(key=key, sha256=sha, bytes=size)],
                    source_validation='COLLECTOR_EXIT_SUCCESS' if mode == 'collect' else 'BACKFILL_FILE_ONLY')
    mpath = work / 'manifest.json'
    mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    mkey = f'{prefix}/runs/{run}/manifest.json'
    storage.put(mkey, mpath, *digest(mpath))
    print(f'{result}: {key}\nRAW STORED: {mkey}')
    return mkey


def inventory():
    sources = load_sources()
    files = sorted(p for p in RAW.rglob('*') if p.is_file() and not p.is_symlink()
                   and p.name != 'README.md' and not any(part.startswith('.') for part in p.relative_to(RAW).parts))
    entries = [dict(path=p.relative_to(RAW).as_posix(), bytes=p.stat().st_size) for p in files]
    coverage = []
    for row in sources.values():
        present = present_candidates(row)
        coverage.append(dict(dataset_id=row['id'], candidates=list(backfill_candidates(row)),
                             present=present, storage_policy=row['storage_policy'],
                             status='MISSING' if not present else 'AMBIGUOUS' if len(present) > 1
                             else 'FOUND_UNVALIDATED'))
    print(json.dumps({'files': entries, 'registered': list(sources),
                      'file_count': len(entries), 'total_bytes': sum(e['bytes'] for e in entries),
                      'backfill_coverage': coverage}, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['check', 'probe', 'inventory', 'backfill', 'collect'])
    parser.add_argument('--dataset')
    args = parser.parse_args()
    try:
        if args.mode == 'inventory':
            inventory()
            return 0
        row = None
        if args.mode in ('backfill', 'collect'):
            row = load_sources().get(args.dataset)
            if row is None:
                raise ValueError('Unknown dataset; use inventory')
            approved(row)
        load_dotenv(ROOT / '.env', override=False)
        session = boto3.Session(region_name=os.getenv('AWS_REGION') or os.getenv('AWS_DEFAULT_REGION') or 'ap-northeast-2')
        config = Config(retries={'mode': 'standard', 'max_attempts': 4})
        storage = RawStorage(session.client('s3', config=config), os.getenv('S3_RAW_BUCKET', ''), os.getenv('S3_RAW_BUCKET_OWNER', ''))
        storage.check()
        print('S3 CONNECTION: PASS')
        if args.mode == 'check':
            return 0
        with tempfile.TemporaryDirectory(prefix='escape-raw-') as tmp:
            work = Path(tmp)
            if args.mode == 'probe':
                path = work / 'probe.txt'
                path.write_bytes(b'escape-home raw pipeline probe v1\n')
                sha, size = digest(path)
                key = f'raw/_connection_check/{sha}/probe.txt'
                print(f'{storage.put(key, path, sha, size)}: {key}')
                print('S3 CHECKSUM: PASS')
            else:
                publish(storage, row, args.mode, work=work)
        return 0
    except ClientError as exc:
        print(f"AWS FAILED: {exc.operation_name} {exc.response['Error']['Code']}", file=sys.stderr)
    except (BotoCoreError, OSError, subprocess.SubprocessError) as exc:
        print(f'PIPELINE FAILED: {type(exc).__name__}', file=sys.stderr)
    except (ValueError, KeyError, TypeError) as exc:
        print(f'PIPELINE FAILED: {exc}', file=sys.stderr)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
