"""Verified collector entrypoints, isolated full-run validation, immutable raw publishing."""
import argparse
import csv
from collections import Counter
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import boto3
from botocore.config import Config
from dotenv import load_dotenv
from data.pipelines import run_raw_pipeline as raw
from data.pipelines import snapshot_api_worker as api
from data.pipelines import prevention_pdf_validation as prevention
from data.pipelines.raw_storage import RawStorage, digest, MAX_BYTES

REGISTRY = raw.ROOT / 'data/configs/snapshot_sources.json'
# PDF collectors retrieve known editions, not a discovery feed for future editions.
SPECS = {
    'prevention_official_pdfs': ('legal', 'collect_prevention_pdfs.py', (), (), 'fixed_edition'),
    'rental_laws': ('legal', 'collect_rental_laws.py', ('LAW_API_OC',), (), 'snapshot'),
    'public_rental_notices': ('policy', 'collect_public_rental_notices.py', ('PUBLIC_DATA_API_KEY',), (), 'snapshot'),
    'rental_documents': ('legal', 'collect_rental_documents.py', (), ('rental_law_guide.pdf', 'real_estate_agent_act.pdf'), 'fixed_edition'),
    'rental_guidelines': ('legal', 'collect_rental_guidelines.py', (), ('rental_contract_leaflet.pdf', 'rental_checklist_20250828.pdf', 'rental_safety_333_20250828.pdf', 'rental_risk_20260310.pdf'), 'fixed_edition'),
    'standard_contracts': ('legal', 'collect_standard_contracts.py', (), ('standard_contract_20231006.pdf', 'standard_contract_20230418.pdf', 'standard_contract_20221121.pdf'), 'fixed_edition'),
    **{f'culture_{n}': ('amenities', 'collect_cultural_facilities.py', ('CULTURE_API_KEY', 'CULTURE_API_URL'), (), 'snapshot') for n in api.CULTURE},
    **{f'rtms_{n}': ('price', 'collect_molit_rent.py', ('MOLIT_API_KEY',), (), 'rolling_three_completed_months') for n in api.RTMS},
}

API_DATASETS = frozenset({f'culture_{n}' for n in api.CULTURE} | {f'rtms_{n}' for n in api.RTMS})


def load_sources(path=REGISTRY):
    config = json.loads(path.read_text(encoding='utf-8-sig'))
    if config['version'] != 1 or not isinstance(config['datasets'], list):
        raise ValueError('INVALID_SNAPSHOT_REGISTRY')
    rows = {}
    for row in config['datasets']:
        name = row['id']
        if name not in SPECS or name in rows or row['storage_policy'] not in ('allowed','restricted','review_required'):
            raise ValueError('INVALID_SNAPSHOT_SOURCE')
        domain, script, keys, names, cadence = SPECS[name]
        rows[name] = {**row, 'domain': domain, 'collector': script, 'auth_env': list(keys), 'cadence': cadence}
    if set(rows) != set(SPECS):
        raise ValueError('INCOMPLETE_SNAPSHOT_REGISTRY')
    return rows


def safe_file(path, root):
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError('MISSING_OR_UNSAFE_OUTPUT')
    sha, size = digest(path)
    if not 0 < size <= MAX_BYTES:
        raise ValueError('INVALID_OUTPUT_SIZE')
    return sha, size


def validate_outputs(name, base):
    domain, _, _, names, _ = SPECS[name]
    if names:
        paths = [base / n for n in names]
        if {p.name for p in base.glob('*.pdf')} != set(names):
            raise ValueError('PDF_SET_MISMATCH')
        for path in paths:
            safe_file(path, base)
            with path.open('rb') as stream:
                if stream.read(5) != b'%PDF-':
                    raise ValueError('INVALID_PDF_HEADER')
                stream.seek(max(0, path.stat().st_size - 2048))
                if b'%%EOF' not in stream.read():
                    raise ValueError('INVALID_PDF_EOF')
        return paths, None
    dataset = base / domain / name
    manifests = list(dataset.glob('runs/*/manifest.json'))
    if len(manifests) != 1:
        raise ValueError('EXPECTED_ONE_FRESH_RUN')
    mp = manifests[0]
    safe_file(mp, base)
    m = json.loads(mp.read_text(encoding='utf-8'))
    path = mp.parent / (name + '.json')
    sha, size = safe_file(path, base)
    if m.get('dataset_id') != name or m.get('status') != 'success' or m.get('run_id') != mp.parent.name:
        raise ValueError('SOURCE_MANIFEST_NOT_SUCCESS')
    root = base.parent.parent if name == 'rental_laws' else dataset
    if m.get('files') != [{'path': path.relative_to(root).as_posix(), 'sha256': sha, 'bytes': size}]:
        raise ValueError('SOURCE_MANIFEST_MISMATCH')
    payload = json.loads(path.read_text(encoding='utf-8'))
    if name == 'rental_laws':
        if not isinstance(payload, list) or len(payload) != 16 or not all(isinstance(x, dict) and x for x in payload) or m.get('expected_count') != 16 or m.get('collected_count') != 16 or m.get('failed_count') != 0:
            raise ValueError('LAW_COVERAGE_MISMATCH')
    else:
        import hashlib
        items = payload.get('items') if isinstance(payload, dict) else None
        if not isinstance(items, list) or not all(isinstance(x, dict) and x for x in items) or payload.get('dataset_id') != name or payload.get('total_count') != len(items) or m.get('total_count') != len(items):
            raise ValueError('NOTICE_COVERAGE_MISMATCH')
        semantic = hashlib.sha256(json.dumps(items, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()
        if m.get('items_sha256') != semantic or payload.get('items_sha256') != semantic:
            raise ValueError('NOTICE_DIGEST_MISMATCH')
    return [path], mp


def validate_api_outputs(name, folder, reference, requested=None):
    if requested is not None and name not in {f'rtms_{n}' for n in api.RTMS}:
        raise ValueError('MONTHS_ONLY_FOR_RTMS')
    selected = api.selected_months(reference, requested)
    mp = folder / 'manifest.json'
    safe_file(mp, folder)
    manifest = json.loads(mp.read_text(encoding='utf-8'))
    if manifest.get('status') != 'success' or manifest.get('dataset_id') != name:
        raise ValueError('API_MANIFEST_NOT_SUCCESS')
    if name.startswith('culture_'):
        expected = [name[8:] + '.json']
    else:
        expected = [f'{name}_{month}.csv' for month in selected]
    paths = [folder / filename for filename in expected]
    entries = []
    for path in paths:
        sha, size = safe_file(path, folder)
        entries.append(dict(path=path.name, sha256=sha, bytes=size))
    if manifest.get('files') != entries or {p.name for p in folder.iterdir()} != set(expected + ['manifest.json']):
        raise ValueError('API_FILE_SET_MISMATCH')
    if name.startswith('culture_'):
        rows = json.loads(paths[0].read_text(encoding='utf-8'))
        if (not isinstance(rows, list) or not all(isinstance(r, dict) and r for r in rows)
                or manifest.get('scope') != 'national' or manifest.get('total_count') != len(rows)):
            raise ValueError('CULTURE_COVERAGE_MISMATCH')
    else:
        parts = manifest.get('partitions', {})
        if (manifest.get('scope') != 'seoul' or manifest.get('service') != name[5:]
                or manifest.get('reference_date') != reference.isoformat()
                or set(parts) != set(selected)):
            raise ValueError('RTMS_SCOPE_MISMATCH')
        header = manifest.get('header', [])
        if header[:3] != ['계약년월', 'LAWD_CD', '주택유형'] or not {'sggCd', 'dealYear', 'dealMonth'}.issubset(header) or header[-1:] != ['기타필드_JSON'] or len(set(header)) != len(header):
            raise ValueError('RTMS_HEADER_MISMATCH')
        labels = {'Apt':'아파트', 'RH':'연립·다세대', 'SH':'단독·다가구', 'Offi':'오피스텔'}
        label = labels[name[5:]]
        for month, path in zip(selected, paths):
            counts = parts[month]
            if set(counts) != set(api.SEOUL) or any(type(v) is not int or v < 0 for v in counts.values()):
                raise ValueError('RTMS_PARTITIONS_INCOMPLETE')
            observed = Counter()
            with path.open(encoding='utf-8-sig', newline='') as f:
                reader = csv.reader(f)
                if next(reader, None) != header:
                    raise ValueError('RTMS_HEADER_MISMATCH')
                for row in reader:
                    if (len(row) != len(header) or row[0] != month or row[1] not in api.SEOUL
                            or row[2] != label or row[header.index('sggCd')].strip() != row[1]
                            or row[header.index('dealYear')].strip() != month[:4]
                            or row[header.index('dealMonth')].strip().zfill(2) != month[4:]):
                        raise ValueError('RTMS_ROW_SCOPE_MISMATCH')
                    observed[row[1]] += 1
            if any(observed[k] != v for k, v in counts.items()):
                raise ValueError('RTMS_COUNT_MISMATCH')
    return paths, mp


def collect(row, work, requested=None):
    if requested is not None and row['id'] not in {f'rtms_{n}' for n in api.RTMS}:
        raise ValueError('MONTHS_ONLY_FOR_RTMS')
    missing = [k for k in row['auth_env'] if not os.getenv(k)]
    if missing:
        raise ValueError('MISSING_ENV')
    script = work / 'data/collection' / row['collector']
    script.parent.mkdir(parents=True)
    shutil.copyfile(raw.ROOT / 'data/collection' / row['collector'], script)
    common = work / 'data/common'
    common.mkdir()
    for name in ('manifest.py', 'redaction.py'):
        shutil.copyfile(raw.ROOT / 'data/common' / name, common / name)
    # Do not pass AWS credentials, other collector keys, or arbitrary PYTHONPATH.
    system_keys = {'PATH','SYSTEMROOT','WINDIR','TEMP','TMP','HOME','USERPROFILE','APPDATA','LOCALAPPDATA','SYSTEMDRIVE','COMSPEC','LANG','LC_ALL','SSL_CERT_FILE','REQUESTS_CA_BUNDLE'}
    env = {k:v for k,v in os.environ.items() if k.upper() in system_keys or k in row['auth_env']}
    env['PYTHONPATH'] = str(work)
    env['PYTHONUTF8'] = '1'
    if row['id'] == 'prevention_official_pdfs':
        config = work / 'data/configs/sources.yaml'
        config.parent.mkdir()
        shutil.copyfile(raw.ROOT / 'data/configs/sources.yaml', config)
    if row['id'] in API_DATASETS:
        worker = work / 'snapshot_api_worker.py'
        shutil.copyfile(Path(api.__file__), worker)
        reference = datetime.now(api.KST).date()
        output = work / 'api_output'
        command = [sys.executable, str(worker), row['id'], str(script), str(output), reference.isoformat()]
        if requested is not None:
            command += api.selected_months(reference, requested)
    else:
        command = [sys.executable, str(script)]
    try:
        subprocess.run(command, cwd=work, env=env, check=True, timeout=3600, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except subprocess.CalledProcessError as exc:
        if row['id'] in API_DATASETS:
            diagnostic = work / 'worker_failure.json'
            try:
                if diagnostic.is_symlink() or diagnostic.stat().st_size > 4096:
                    raise ValueError('INVALID_DIAGNOSTIC')
                record = json.loads(diagnostic.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                record = None
            print(f'WORKER FAILED: {api.format_failure(record)} | exit_code={exc.returncode}', file=sys.stderr)
        raise
    if row['id'] in API_DATASETS:
        paths, manifest = validate_api_outputs(row['id'], output, reference, requested)
    elif row['id'] == 'prevention_official_pdfs':
        paths, manifest = prevention.validate(work / 'data/storage/raw/legal/prevention_cases/pdfs', config)
    else:
        paths, manifest = validate_outputs(row['id'], work / 'data/storage/raw')
    # Check JSON outputs for exact secret values before any cloud writes.
    for path in [*paths, *([manifest] if manifest else [])]:
        if path.suffix in {'.json', '.csv'}:
            text = path.read_text(encoding='utf-8-sig')
            if any(os.environ[k] in text for k in row['auth_env']):
                raise ValueError('SECRET_IN_OUTPUT')
    return paths, manifest, script


def publish(storage, row, paths, native_manifest, script, work, requested=None):
    if requested is not None and (row['id'] not in {f'rtms_{n}' for n in api.RTMS} or native_manifest is None):
        raise ValueError('INVALID_HISTORICAL_PUBLISH')
    if requested is not None:
        native = json.loads(native_manifest.read_text(encoding='utf-8'))
        if (native.get('status') != 'success' or native.get('dataset_id') != row['id']
                or set(native.get('partitions', {})) != set(requested)):
            raise ValueError('INVALID_HISTORICAL_PUBLISH')
    raw.approved(row)
    prefix = f"raw/{row['domain']}/{row['id']}"
    run = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '_' + uuid4().hex
    entries = []
    # Hash all outputs before starting publishing. Commit record is written last.
    for path in paths:
        sha, size = safe_file(path, work)
        entries.append((path, dict(key=f'{prefix}/objects/{sha}/{path.name}', sha256=sha, bytes=size)))
    for path, entry in entries:
        storage.put(entry['key'], path, entry['sha256'], entry['bytes'])
    native = None
    if native_manifest:
        sha, size = safe_file(native_manifest, work)
        key = f'{prefix}/runs/{run}/source_manifest.json'
        storage.put(key, native_manifest, sha, size)
        native = dict(key=key, sha256=sha, bytes=size)
    manifest = dict(dataset_id=row['id'], run_id=run, mode='historical_backfill' if requested is not None else 'collect', status='RAW_STORED', service_eligible=False,
                    storage_approval_ref=row['approval_ref'], created_at=datetime.now(timezone.utc).isoformat(),
                    collector_sha256=digest(script)[0], source_validation='FULL_COLLECTOR_OUTPUT_CHECK',
                    cadence=row['cadence'], source_manifest=native, files=[e for _,e in entries])
    if requested is not None:
        manifest['requested_months'] = sorted(requested)
        manifest['scope'] = 'seoul'
    if row['id'] in API_DATASETS:
        manifest['adapter_sha256'] = digest(work / 'snapshot_api_worker.py')[0]
    if row['id'] == 'prevention_official_pdfs':
        manifest['source_config_sha256'] = digest(work / 'data/configs/sources.yaml')[0]
    target = work / 'publish_manifest.json'
    target.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    key = f'{prefix}/runs/{run}/manifest.json'
    storage.put(key, target, *digest(target))
    return key


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['collect'])
    parser.add_argument('--dataset', required=True, choices=sorted(SPECS))
    parser.add_argument('--month', action='append', help='RTMS only: explicit completed YYYYMM; repeat up to 12')
    args = parser.parse_args(argv)
    if args.month is not None:
        if args.dataset not in {f'rtms_{n}' for n in api.RTMS}:
            parser.error('--month is available only for RTMS')
        try:
            api.selected_months(datetime.now(api.KST).date(), args.month)
        except ValueError:
            parser.error('Invalid, duplicate or non-completed YYYYMM')
    try:
        row = load_sources()[args.dataset]
        raw.approved(row)
        load_dotenv(raw.ROOT / '.env', override=False)
        session = boto3.Session(region_name=os.getenv('AWS_REGION') or os.getenv('AWS_DEFAULT_REGION') or 'ap-northeast-2')
        storage = RawStorage(session.client('s3', config=Config(retries={'mode':'standard','max_attempts':4})), os.getenv('S3_RAW_BUCKET',''), os.getenv('S3_RAW_BUCKET_OWNER',''))
        storage.check()
        with tempfile.TemporaryDirectory(prefix='eh-snapshot-') as tmp:
            work = Path(tmp)
            paths, manifest, script = collect(row, work, args.month)
            key = publish(storage, row, paths, manifest, script, work, args.month)
        print(f'RAW STORED: {key}')
        return 0
    except Exception as exc:
        # Never emit upstream request URLs or exception payloads with credentials.
        print(f'SNAPSHOT FAILED: {type(exc).__name__}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
