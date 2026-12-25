"""Exact, reviewed reference files for RTMS compute; never publish service data.

Default: offline inventory. Explicit store binds a reviewed inventory SHA to
immutable private S3 objects. Restore verifies every downloaded byte. No Glue,
collection, handling, DB, or storage approval inference.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import tempfile

PREFIX = 'processed/references/rtms'
SCOPE = 'RTMS_COMPUTE_REFERENCES_NOT_ASSEMBLY_OR_SERVICE_RELEASE'
MAX_BYTES = 4 * 1024**3
SHA = re.compile(r'[0-9a-f]{64}')
TOKEN = re.compile(r'[A-Za-z0-9_-]{1,100}')
BLOCKED = ('security_lights', 'street_lights', 'gtfs', 'cctv', 'emergency_bells', '안전비상벨', '가로등', '보안등')
ENRICHMENT = (
    'storage/raw/국토교통부_전국_법정동_20260630.csv',
    'storage/interim/수도권_건축물대장_기본개요_202610_정제.csv',
    'storage/interim/수도권_건축물대장_표제부_202610_정제.csv',
)
LEGAL_ALIAS = 'storage/raw/국토교통부_전국 법정동_20260630.csv'
ANNEX_ZIP = 'storage/raw/국토교통부_건축물대장_부속지번+(2026년+10월).zip'
HISTORY = 'storage/raw/KIKcd_B.20261026'
CONTROL = {'manifest.json', 'schema.json', 'validation_report.json'}
TABLES = {
    'region_master': {'admin_region_master.parquet', 'legal_region_master.parquet', 'legal_admin_mapping.parquet'},
    'navigation_building_link': {'building_registry.parquet', 'navigation_building_parcel_mapping.parquet', 'navigation_buildings.parquet'},
}


def require(ok, code):
    if not ok:
        raise ValueError(code)


def canonical(doc):
    return json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def digest(doc):
    return hashlib.sha256(canonical(doc)).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def path_for(root, name):
    require(isinstance(name, str) and '\\' not in name and ':' not in name and '\x00' not in name
            and all(x not in ('', '.', '..') for x in name.split('/'))
            and not any(x in name.casefold() for x in BLOCKED), 'UNSAFE_REFERENCE_PATH')
    p = root.joinpath(*PurePosixPath(name).parts)
    require(p.resolve() == p and p.is_relative_to(root), 'UNSAFE_REFERENCE_PATH')
    return p


def entry(root, name):
    path = path_for(root, name)
    require(path.is_file() and 0 <= path.stat().st_size <= MAX_BYTES, 'REFERENCE_MISSING_OR_TOO_LARGE')
    with path.open('rb') as f:
        sha = hashlib.file_digest(f, 'sha256').hexdigest()
    return {'path': name, 'sha256': sha, 'bytes': path.stat().st_size}


def checked(root, expected):
    require(entry(root, expected['path']) == expected, 'REFERENCE_HASH_OR_SIZE_MISMATCH')


def parameters(ref):
    p, a = ref['parcel_parameters'], ref['admin_parameters']
    require(not p['spatial_run'] and not p['sgis_run'], 'SPATIAL_REFERENCE_NOT_SUPPORTED')
    require(p['region_run'] == a['region_run'] and p['building_run'] == a['building_run'], 'REFERENCE_GEOGRAPHY_MISMATCH')
    out = {k: a[k] for k in ('region_run', 'building_run', 'sgis_run', 'road_csv')}
    out['annex_run'] = p['annex_run']
    require(all(isinstance(out[k], str) and TOKEN.fullmatch(out[k]) for k in ('region_run','building_run','sgis_run','annex_run')), 'INVALID_REFERENCE_RUN')
    require(isinstance(out['road_csv'], str) and out['road_csv'].startswith('storage/raw/전월세_실거래가/')
            and out['road_csv'].endswith('.csv') and len(PurePosixPath(out['road_csv']).parts) == 4, 'INVALID_ROAD_CSV')
    return out


def allowed(name, p):
    if name in {*ENRICHMENT, LEGAL_ALIAS, ANNEX_ZIP, HISTORY, p['road_csv']}:
        return True
    annex = f"storage/interim/housing/{p['annex_run']}/"
    if name.startswith(annex):
        return name[len(annex):] in CONTROL | {'building_annex_parcels.parquet'}
    for dataset, run, tables in (
        ('region_master', p['region_run'], TABLES['region_master']),
        ('region_master', p['sgis_run'], {'admin_region_boundary.parquet'}),
        ('navigation_building_link', p['building_run'], TABLES['navigation_building_link']),
    ):
        val = f'validation/{dataset}/handling/runs/{run}/'
        stage = f'storage/processed/.staging/{dataset}/runs/{run}/'
        if name.startswith(val):
            return name[len(val):] in CONTROL
        if name.startswith(stage):
            return name[len(stage):] in tables
    return name.startswith('storage/interim/') and PurePosixPath(name).name == 'juso_seoul_navigation_building_cleaned.parquet'


def generated(name, dataset, run):
    return name.startswith(f'validation/{dataset}/handling/runs/{run}/') or name.startswith(f'storage/processed/.staging/{dataset}/runs/{run}/')


def build(root, ref):
    root = root.resolve()
    p = parameters(ref)
    entries = {}
    def remember(e):
        name = e['path']
        require(allowed(name, p), 'UNREVIEWED_REFERENCE_SCOPE: ' + name)
        checked(root, e)
        require(name not in entries or entries[name] == e, 'CONFLICTING_REFERENCE')
        entries[name] = e
    for name in ENRICHMENT:
        remember(entry(root, name))
    enrichment_id = ref['enrichment_run']
    require(TOKEN.fullmatch(enrichment_id), 'INVALID_ENRICHMENT_RUN')
    enriched = read(path_for(root, f'storage/.runs/rtms_enriched/{enrichment_id}/report.json'))
    interim = enriched['interim']
    require(enriched.get('status') == 'NATIVE_ENRICHED_INTERIM_REVIEW_REQUIRED'
            and re.fullmatch(r'storage/interim/price/[0-9a-f]{64}', interim), 'INVALID_ENRICHMENT_RECEIPT')
    prior = {e['path']: e for e in enriched['inputs']}
    require(all(prior.get(name) == entries[name] for name in ENRICHMENT), 'ENRICHMENT_REFERENCE_CHANGED')
    # Reuse exact input lists from verified native runs, omitting only the
    # generated rental inputs that the next replay will rebuild.
    for dataset, rid in (('rent_parcel_link', ref['parcel_run']), ('admin_dong_rent', ref['admin_run'])):
        require(TOKEN.fullmatch(rid), 'INVALID_NATIVE_RUN')
        folder = f'validation/{dataset}/handling/runs/{rid}'
        m = read(path_for(root, folder + '/manifest.json'))
        r = read(path_for(root, folder + '/validation_report.json'))
        require(m['run_id'] == r['run_id'] == rid and m['dataset_id'] == r['dataset_id'] == dataset
                and m['status'] == 'PENDING_APPROVAL' and r['status'] in ('PASS','WARNING')
                and all(r.get(k) == 'PASS' for k in ('file_integrity','lineage_integrity','pytest_status')), 'UNVERIFIED_NATIVE_INPUTS')
        if dataset == 'admin_dong_rent':
            require(r['reproducibility'] == 'PASS', 'ADMIN_REPRODUCIBILITY_REQUIRED')
        for e in m['inputs']:
            name = e['path']
            if dataset == 'rent_parcel_link' and name.startswith(interim + '/'):
                continue
            if dataset == 'admin_dong_rent' and any(generated(name, d, v) for d,v in (
                ('rent_parcel_link', ref['parcel_run']), ('regional_rent', ref['regional_run']))):
                continue
            remember(e)
    # Annex validator verifies its full manifest, including the source ZIP.
    name = f"storage/interim/housing/{p['annex_run']}/manifest.json"
    remember(entry(root, name))
    annex = read(path_for(root, name))
    require(annex['run_id'] == p['annex_run'], 'ANNEX_RUN_MISMATCH')
    for e in annex['inputs'] + annex['outputs']:
        remember(e)
    require({*ENRICHMENT, HISTORY, ANNEX_ZIP, p['road_csv']} <= set(entries), 'REQUIRED_REFERENCE_MISSING')
    doc = {'version': 1, 'scope': SCOPE, 'parameters': p, 'files': [entries[k] for k in sorted(entries)],
           'service_eligible': False, 'independent_storage_review_required': True}
    validate(doc)
    return doc


def validate(doc):
    require(doc.get('version') == 1 and doc.get('scope') == SCOPE and doc.get('service_eligible') is False
            and doc.get('independent_storage_review_required') is True, 'INVALID_REFERENCE_INVENTORY')
    p = doc['parameters']
    require(set(p) == {'region_run','building_run','sgis_run','road_csv','annex_run'}, 'INVALID_REFERENCE_PARAMETERS')
    parameters({'parcel_parameters': dict(p, sgis_run=None, spatial_run=None), 'admin_parameters': p})
    files = doc['files']
    require(isinstance(files, list) and 0 < len(files) <= 100 and len({e['path'] for e in files}) == len(files), 'INVALID_REFERENCE_FILE_SET')
    for e in files:
        require(set(e) == {'path','sha256','bytes'} and SHA.fullmatch(e['sha256'])
                and type(e['bytes']) is int and 0 <= e['bytes'] <= MAX_BYTES and allowed(e['path'], p), 'INVALID_REFERENCE_ENTRY')
        # Pure path checks also run before any cloud read or write.
        name = e['path']
        require('\\' not in name and ':' not in name and '\x00' not in name and all(x not in ('','.','..') for x in name.split('/'))
                and not any(x in name.casefold() for x in BLOCKED), 'UNSAFE_REFERENCE_PATH')
    names = {e['path'] for e in files}
    required = {*ENRICHMENT, HISTORY, ANNEX_ZIP, p['road_csv']}
    required.update(f"storage/interim/housing/{p['annex_run']}/{n}" for n in CONTROL | {'building_annex_parcels.parquet'})
    for dataset, run, tables in (('region_master', p['region_run'], TABLES['region_master']),
                                 ('region_master', p['sgis_run'], {'admin_region_boundary.parquet'}),
                                 ('navigation_building_link', p['building_run'], TABLES['navigation_building_link'])):
        required.update(f'validation/{dataset}/handling/runs/{run}/{n}' for n in CONTROL)
        required.update(f'storage/processed/.staging/{dataset}/runs/{run}/{n}' for n in tables)
    require(required <= names and sum(PurePosixPath(n).name == 'juso_seoul_navigation_building_cleaned.parquet' for n in names) == 1, 'REQUIRED_REFERENCE_MISSING')
    return doc


def object_key(e):
    return f"{PREFIX}/objects/{e['sha256']}/blob"


def remote_check(target, key, sha, size):
    h = target._head(key)
    require(h and h.get('ContentLength') == size and h.get('ChecksumSHA256') == base64.b64encode(bytes.fromhex(sha)).decode(), 'REFERENCE_REMOTE_MISMATCH')


def put(target, key, path, sha, size):
    require(re.fullmatch(PREFIX + r'/(objects/[0-9a-f]{64}/blob|manifests/[0-9a-f]{64}\.json)', key), 'INVALID_REFERENCE_KEY')
    with path.open('rb') as body:
        require(hashlib.file_digest(body, 'sha256').hexdigest() == sha and path.stat().st_size == size, 'REFERENCE_CHANGED_BEFORE_UPLOAD')
        body.seek(0)
        if target._head(key) is not None:
            remote_check(target, key, sha, size)
            return 'REUSED'
        try:
            target.client.put_object(**target.common, Key=key, Body=body, ContentLength=size,
                ChecksumSHA256=base64.b64encode(bytes.fromhex(sha)).decode(), IfNoneMatch='*')
        except Exception as exc:
            if getattr(exc, 'response', {}).get('Error', {}).get('Code') not in ('412','PreconditionFailed'):
                raise
        remote_check(target, key, sha, size)
    return 'VERIFIED'


def publish(root, target, doc, *, approved_sha, reviewer, review_ref):
    validate(doc)
    require(approved_sha == digest(doc) and 0 < len(reviewer.strip()) <= 100 and 0 < len(review_ref.strip()) <= 500, 'EXACT_STORAGE_REVIEW_REQUIRED')
    for e in doc['files']:
        checked(root, e)
    result = {'version':1, 'scope':SCOPE, 'inventory':doc, 'inventory_sha256':approved_sha,
              'storage_review':{'reviewed_by':reviewer.strip(), 'review_ref':review_ref.strip(), 'independent_license_verification_performed':False},
              'service_eligible':False}
    for e in doc['files']:
        status = put(target, object_key(e), path_for(root,e['path']), e['sha256'], e['bytes'])
        print(e['path'], '|', status, flush=True)
    payload = canonical(result)
    sha = hashlib.sha256(payload).hexdigest()
    key = f'{PREFIX}/manifests/{sha}.json'
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)/'manifest.json'; p.write_bytes(payload)
        put(target,key,p,sha,len(payload))
    return key, sha


def restore(target, doc, root, *, expected_sha):
    require(digest(doc) == expected_sha and doc.get('scope') == SCOPE and doc.get('service_eligible') is False, 'REFERENCE_MANIFEST_MISMATCH')
    inv = validate(doc['inventory'])
    require(doc['inventory_sha256'] == digest(inv) and doc.get('storage_review',{}).get('reviewed_by') and doc['storage_review'].get('review_ref'), 'REFERENCE_REVIEW_MISSING')
    root = root.resolve()
    require(root.is_dir(), 'RESTORE_ROOT_REQUIRED')
    # No overwrite; precheck all objects before any restore.
    for e in inv['files']:
        require(not path_for(root,e['path']).exists(), 'REFERENCE_DESTINATION_EXISTS')
        remote_check(target, object_key(e), e['sha256'], e['bytes'])
    for e in inv['files']:
        p = path_for(root,e['path']); p.parent.mkdir(parents=True, exist_ok=True)
        body = target.client.get_object(**target.common, Key=object_key(e), ChecksumMode='ENABLED')['Body']
        h, n, created = hashlib.sha256(), 0, False
        try:
            with p.open('xb') as f:
                created = True
                while chunk := body.read(1024*1024):
                    n += len(chunk); require(n <= e['bytes'], 'REFERENCE_DOWNLOAD_SIZE_MISMATCH'); h.update(chunk); f.write(chunk)
            require(n == e['bytes'] and h.hexdigest() == e['sha256'], 'REFERENCE_DOWNLOAD_HASH_MISMATCH')
        except BaseException:
            if created: p.unlink(missing_ok=True)
            raise
        finally:
            body.close()
    return inv['parameters']


def main(argv=None):
    from data.common.manifest import new_run_id, write_json_atomic
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--reference', type=Path, required=True)
    p.add_argument('--store', action='store_true')
    p.add_argument('--approved-sha256', default='')
    p.add_argument('--reviewed-by', default=''); p.add_argument('--review-ref', default='')
    a = p.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    doc = build(root, read(a.reference))
    out = root/'storage/.runs/rtms_cloud_references'/new_run_id()/'inventory.json'
    write_json_atomic(out, doc)
    for e in doc['files']:
        print(f"{e['path']} | {e['bytes']:,} bytes | STORAGE_REVIEW_REQUIRED")
    print('REFERENCE FILES:',len(doc['files']))
    print('TOTAL BYTES:',sum(e['bytes'] for e in doc['files']))
    print('INVENTORY SHA256:',digest(doc))
    print('REPORT:',out)
    if a.store:
        require(a.approved_sha256 == digest(doc) and a.reviewed_by.strip() and a.review_ref.strip(), 'EXACT_STORAGE_REVIEW_REQUIRED')
        from dotenv import load_dotenv
        from data.pipelines import run_local_backfill as local, run_processed_etl as etl
        load_dotenv(root.parent/'.env', override=False)
        target = etl.processed_client(local.storage_client())
        key, sha = publish(root,target,doc,approved_sha=a.approved_sha256,reviewer=a.reviewed_by,review_ref=a.review_ref)
        print('REFERENCE MANIFEST:',key,'SHA256:',sha)
    else:
        print('DRY RUN: NO AWS CONNECTION OR WRITE')
    print('GLUE INVOCATIONS: 0\nRDS WRITES: 0\nSERVICE ELIGIBLE: False')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
