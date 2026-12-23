"""One-time local archive, based on observed paths. No collection or service promotion.
Reuses live source approvals; explicit upload only. Python 3.12+.
"""
import argparse
import csv
import hashlib
import json
import os
import re
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from uuid import uuid4

import boto3
from botocore.config import Config
from dotenv import load_dotenv

from data.pipelines import run_drive_backfill as drive
from data.pipelines import run_raw_pipeline as raw
from data.pipelines import run_file_downloads as downloads
from data.pipelines import run_snapshot_collectors as snapshots
from data.pipelines.raw_storage import RawStorage, digest, MAX_BYTES

CONFIG = raw.ROOT / 'data/configs/local_backfill_plan.json'
BLOCKED = drive.RESTRICTED | drive.EXCLUDED
RENT_TYPES = {'아파트', '연립·다세대', '단독·다가구', '오피스텔'}


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def registry():
    return {**raw.load_sources(), **downloads.load_sources(), **snapshots.load_sources()}


def approval(row, sources):
    refs = row['approval_sources']
    if not refs or row['id'] in BLOCKED or any(n in BLOCKED for n in refs):
        raise ValueError('EXCLUDED_SOURCE')
    expected = {'stores': ['stores_package'], 'molit_rent': ['rtms_Apt','rtms_RH','rtms_SH','rtms_Offi']}.get(row['id'], [row['id']])
    if refs != expected:
        raise ValueError('SOURCE_MAPPING_MISMATCH')
    records = {}
    for n in refs:
        source = sources[n]
        raw.approved(source)
        if source['domain'] != row['domain']:
            raise ValueError('SOURCE_DOMAIN_MISMATCH')
        records[n] = source['approval_ref']
    return records


def local_file(root, entry):
    rel = entry['path']
    parts = rel.split('/')
    if any(not x or x in ('.','..') or any(c in x for c in '\\:\x00') for x in parts):
        raise ValueError('UNSAFE_PATH')
    blocked_parts = ('cctv', 'emergency_bells', '안전비상벨', '청년삶실태', '가계동향조사', 'youth_life_survey', 'household_income_expenditure_survey')
    if any(term in rel.casefold() for term in blocked_parts):
        raise ValueError('EXCLUDED_PATH')
    path = root.joinpath(*PurePosixPath(rel).parts)
    # Reject explicit symlinks in the entire relative path and escapes (including junctions).
    if any(p.is_symlink() for p in (path, *path.parents) if p != root and p.is_relative_to(root)) or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError('UNSAFE_PATH')
    if not path.is_file() or path.stat().st_size != entry['bytes'] or not 0 < entry['bytes'] <= MAX_BYTES:
        raise ValueError('FILE_MISSING_OR_SIZE_CHANGED')
    return path


def plan(config, root, sources):
    seen = set()
    results = []
    for row in config['datasets']:
        name = row['id']
        if name in seen or not re.fullmatch(r'[a-z][a-z0-9_]*', name) or row['domain'] not in drive.DOMAINS or not row['files']:
            raise ValueError('INVALID_PLAN')
        seen.add(name)
        reason = None
        try:
            approval(row, sources)
            for f in row['files'] + ([row['evidence']] if 'evidence' in row else []):
                local_file(root, f)
            status = 'READY_LOCAL_PARTIAL' if name == 'molit_rent' else 'READY_LOCAL'
        except (ValueError, OSError, KeyError) as exc:
            status = 'BLOCKED'
            reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        results.append(dict(dataset_id=name,status=status,reason=reason,files=len(row['files']),bytes=sum(f['bytes'] for f in row['files']),scope=row['scope'],missing_months=sorted(set(row.get('expected_months',[]))-set(row.get('available_months',[])))))
    return results


def validate(row, path, entry, evidence, sources):
    mode = row['validator']
    if mode == 'file_sample':
        downloads.inspect_file(path, sources[row['id']])
    elif mode == 'stores':
        # The locally extracted Seoul CSV is not the nationwide ZIP artifact.
        for encoding in ('utf-8-sig', 'cp949'):
            try:
                with path.open(encoding=encoding, newline='') as f:
                    reader = csv.DictReader(f)
                    required = {'상가업소번호','상호명','시도명','경도','위도'}
                    if not required.issubset(reader.fieldnames or []):
                        raise ValueError('STORE_HEADER_MISMATCH')
                    count = 0
                    for record in reader:
                        if record.get('시도명') != '서울특별시' or not record.get('상가업소번호') or None in record or any(v is None for v in record.values()):
                            raise ValueError('STORE_SCOPE_OR_ROW_MISMATCH')
                        count += 1
                    if not count:
                        raise ValueError('STORE_EMPTY')
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ValueError('STORE_ENCODING_UNSUPPORTED')
    elif mode == 'culture':
        data, summary = read_json(path), read_json(evidence)
        facility = row['id'][8:]
        item = summary['facilities'][facility]
        if (summary.get('test_mode') is not False or summary.get('complete') is not True or item.get('complete') is not True or item.get('error') or not isinstance(data,list) or not data or not all(isinstance(x,dict) and x for x in data) or item.get('api_total_count') != len(data) or item.get('collected_count') != len(data)):
            raise ValueError('CULTURE_INCOMPLETE')
    elif mode == 'notice':
        data, manifest = read_json(path), read_json(evidence)
        items = data['items']
        semantic = hashlib.sha256(json.dumps(items,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')).hexdigest()
        sha, size = digest(path)
        original = PurePosixPath(entry['path'])
        expected = dict(path='/'.join(original.parts[-3:]),sha256=sha,bytes=size)
        if (manifest.get('status') != 'success' or manifest.get('dataset_id') != row['id'] or manifest.get('run_id') != original.parent.name or manifest.get('files') != [expected] or data.get('dataset_id') != row['id'] or not isinstance(items,list) or not all(isinstance(x,dict) for x in items) or manifest.get('total_count') != len(items) or data.get('total_count') != len(items) or semantic != manifest.get('items_sha256') or semantic != data.get('items_sha256')):
            raise ValueError('NOTICE_MANIFEST_MISMATCH')
    elif mode == 'rent':
        month = PurePosixPath(entry['path']).stem[-6:]
        if month not in row['available_months']:
            raise ValueError('RENT_MONTH_MISMATCH')
        with path.open(encoding='utf-8-sig',newline='') as f:
            reader = csv.DictReader(f)
            required = {'계약년월','LAWD_CD','주택유형','sggCd','dealYear','dealMonth'}
            if not required.issubset(reader.fieldnames or []):
                raise ValueError('RENT_HEADER_MISMATCH')
            seen = set()
            for item in reader:
                if (None in item or any(v is None for v in item.values()) or item['계약년월'] != month or not re.fullmatch(r'(11|28|41)[0-9]{3}', item['LAWD_CD']) or item['sggCd'].strip() != item['LAWD_CD'] or item['주택유형'] not in RENT_TYPES or item['dealYear'].strip()!=month[:4] or item['dealMonth'].strip().zfill(2)!=month[4:]):
                    raise ValueError('RENT_ROW_MISMATCH')
                seen.add(item['주택유형'])
            if seen != RENT_TYPES:
                raise ValueError('RENT_TYPE_COVERAGE_MISMATCH')
    elif mode == 'metadata':
        if PurePosixPath(entry['path']).suffix == '.json' and not isinstance(read_json(path),(dict,list)):
            raise ValueError('INVALID_JSON')
        if PurePosixPath(entry['path']).suffix == '.csv':
            with path.open(encoding='utf-8-sig',newline='') as f:
                reader = csv.reader(f)
                if not next(reader,[]) or not next(reader,[]):
                    raise ValueError('EMPTY_CSV')
    else:
        raise ValueError('UNKNOWN_VALIDATOR')


def check_secrets(path, keys):
    values = [os.environ[k].encode('utf-8') for k in keys if len(os.environ.get(k, '')) >= 8]
    if not values:
        return
    overlap = max(map(len, values)) - 1
    tail = b''
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            data = tail + chunk
            if any(v in data for v in values):
                raise ValueError('SECRET_IN_SOURCE')
            tail = data[-overlap:]


def publish(storage, root, row, sources, work):
    refs = approval(row,sources)
    keys = {key for source in sources.values() for key in source.get('auth_env', []) if key.endswith(('_KEY', '_OC'))}
    evidence = None
    if 'evidence' in row:
        evidence = work/'source_evidence.json'
        e = row['evidence']
        drive.copy_verified(local_file(root,e),evidence,e['bytes'])
        check_secrets(evidence, keys)
    entries = []
    prefix = f"raw/{row['domain']}/{row['id']}"
    run = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'_'+uuid4().hex
    # Validate every copied file before the first PUT, including multi-month archives.
    for i, entry in enumerate(row['files']):
        path = work/f'file_{i}'
        sha,size = drive.copy_verified(local_file(root,entry),path,entry['bytes'])
        validate(row,path,entry,evidence,sources)
        check_secrets(path, keys)
        name = PurePosixPath(entry['path']).name
        entries.append((path,dict(key=f'{prefix}/objects/{sha}/{name}',sha256=sha,bytes=size,source_path=entry['path'])))
    for path,item in entries:
        storage.put(item['key'],path,item['sha256'],item['bytes'])
    evidence_info = None
    if evidence:
        sha,size = digest(evidence)
        key = f'{prefix}/objects/{sha}/source_evidence.json'
        storage.put(key,evidence,sha,size)
        evidence_info = dict(key=key,sha256=sha,bytes=size,source_path=row['evidence']['path'])
    manifest = dict(dataset_id=row['id'],run_id=run,mode='local_backfill',status='RAW_STORED',service_eligible=False,
                    created_at=datetime.now(timezone.utc).isoformat(),scope=row['scope'],source_validation='LOCAL_PATH_SIZE_SHA256_AND_SOURCE_SPECIFIC_CHECKS_NOT_SERVICE_APPROVAL',
                    storage_approval_refs=refs,files=[e for _,e in entries],source_evidence=evidence_info,
                    available_months=row.get('available_months'),missing_months=sorted(set(row.get('expected_months',[]))-set(row.get('available_months',[]))),source_format=row.get('source_format'))
    target=work/'manifest.json';target.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    key=f'{prefix}/runs/{run}/manifest.json';storage.put(key,target,*digest(target))
    return key


def storage_client():
    session=boto3.Session(region_name=os.getenv('AWS_REGION') or os.getenv('AWS_DEFAULT_REGION') or 'ap-northeast-2')
    client=session.client('s3',config=Config(retries={'mode':'standard','max_attempts':4}))
    storage=RawStorage(client,os.getenv('S3_RAW_BUCKET',''),os.getenv('S3_RAW_BUCKET_OWNER',''))
    storage.check()
    block=client.get_public_access_block(**storage.common)['PublicAccessBlockConfiguration']
    if not all(block.get(k) is True for k in ('BlockPublicAcls','IgnorePublicAcls','BlockPublicPolicy','RestrictPublicBuckets')):
        raise ValueError('PUBLIC_ACCESS_BLOCK_REQUIRED')
    rules=client.get_bucket_encryption(**storage.common)['ServerSideEncryptionConfiguration']['Rules']
    if not rules or not all(r.get('ApplyServerSideEncryptionByDefault',{}).get('SSEAlgorithm') in ('AES256','aws:kms','aws:kms:dsse') for r in rules):
        raise ValueError('ENCRYPTION_REQUIRED')
    return storage


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=['plan','backfill'])
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--report',type=Path,required=True)
    parser.add_argument('--all-ready',action='store_true')
    args=parser.parse_args(argv)
    if args.all_ready != (args.mode=='backfill'):
        parser.error('Use --all-ready only with explicit backfill')
    root=args.root.resolve(strict=True)
    if not root.is_dir(): parser.error('root is not a directory')
    config=read_json(CONFIG); sources=registry()
    rows=plan(config,root,sources); results=[]
    # No network in plan. Reserve report before any AWS access; never overwrite.
    args.report.parent.mkdir(parents=True, exist_ok=True)
    with args.report.open('x',encoding='utf-8') as report:
        if args.mode=='plan': results=rows
        else:
            load_dotenv(raw.ROOT/'.env',override=False)
            storage=storage_client()
            for r,meta in zip(config['datasets'],rows):
                if meta['status'] not in ('READY_LOCAL','READY_LOCAL_PARTIAL'):
                    results.append(meta);continue
                try:
                    with tempfile.TemporaryDirectory(prefix='eh-local-') as tmp:
                        key=publish(storage,root,r,sources,Path(tmp))
                    results.append({**meta,'status':'RAW_STORED','manifest_key':key})
                except Exception as exc:
                    reason = str(exc) if isinstance(exc, ValueError) and re.fullmatch(r'[A-Z_]{3,80}', str(exc)) else None
                    results.append({**meta,'status':'FAIL','error_type':type(exc).__name__,'reason':reason})
        for r in results: print(f"{r['dataset_id']}: {r['status']} | files={r['files']}" + (f" | {r.get('reason') or r.get('error_type')}" if r.get('reason') or r.get('error_type') else ''),flush=True)
        summary=dict(Counter(r['status'] for r in results))
        json.dump(dict(mode=args.mode,results=results,summary=summary,held=config['held'],missing_exact_source=config['missing_exact_source'],excluded=config['excluded']),report,ensure_ascii=False,indent=2)
    print(f'SUMMARY: {json.dumps(summary)}\nREPORT: {args.report}')
    return int(args.mode=='backfill' and any(r['status']!='RAW_STORED' for r in results))


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except (OSError,ValueError,KeyError,TypeError) as exc:
        print(f'LOCAL BACKFILL FAILED: {type(exc).__name__}',file=sys.stderr)
        raise SystemExit(1) from None
