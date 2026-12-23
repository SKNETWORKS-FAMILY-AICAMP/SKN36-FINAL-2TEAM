"""One-time Phase 15 local-only archive. Never runs collectors or changes schedules.
Python 3.12+. Optional pyosmium is required for full PBF parse.
"""
import argparse
import importlib.util
import json
import re
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from uuid import uuid4

from dotenv import load_dotenv
from data.pipelines import run_local_backfill as local
from data.pipelines import run_drive_backfill as drive
from data.pipelines import run_file_downloads as download
from data.pipelines import run_raw_pipeline as raw
from data.pipelines.raw_storage import digest

CONFIG = raw.ROOT / 'data/configs/local_backfill_phase15.json'
REVIEWED = frozenset({'hospitals', 'pharmacies', 'seoul_bus_stops', 'seoul_bus_routes', 'walk_network', 'osm'})
REGISTRY_ONLY = frozenset({'brokerage_tables', 'rental_documents', 'rental_guidelines', 'standard_contracts'})


def approval(row, sources, confirmed, ref):
    name = row['id']
    if name in local.BLOCKED or name not in REVIEWED | REGISTRY_ONLY:
        raise ValueError('SOURCE_NOT_ALLOWED')
    registry_id = row.get('registry_id')
    expected = 'medical_package' if name in ('hospitals', 'pharmacies') else name if name in REGISTRY_ONLY else None
    if registry_id != expected:
        raise ValueError('SOURCE_MAPPING_MISMATCH')
    records = {}
    if registry_id:
        source = sources[registry_id]
        raw.approved(source)
        if source['domain'] != row['domain']:
            raise ValueError('SOURCE_DOMAIN_MISMATCH')
        records[registry_id] = source['approval_ref']
    if name in REVIEWED:
        if row['approval_mode'] != 'reviewed' or name not in confirmed or not ref.strip():
            raise ValueError('LOCAL_SOURCE_CONFIRMATION_REQUIRED')
        records['local_source_confirmation'] = ref
    elif row['approval_mode'] != 'registry':
        raise ValueError('INVALID_APPROVAL_MODE')
    return records


def read_config():
    config = local.read_json(CONFIG)
    ids = [r['id'] for r in config['datasets']]
    if config['version'] != 1 or set(ids) != REVIEWED | REGISTRY_ONLY or len(ids) != len(set(ids)):
        raise ValueError('INVALID_PHASE15_INVENTORY')
    return config


def validate_pbf(path):
    try:
        import osmium
    except ImportError:
        raise ValueError('OSMIUM_REQUIRED') from None
    class Count(osmium.SimpleHandler):
        def __init__(self):
            super().__init__()
            self.counts = Counter()
        def node(self, obj): self.counts['nodes'] += 1
        def way(self, obj): self.counts['ways'] += 1
        def relation(self, obj): self.counts['relations'] += 1
    h = Count()
    # Full file read without building a routing graph or keeping objects in RAM.
    h.apply_file(str(path), locations=False)
    if not all(h.counts[n] > 0 for n in ('nodes','ways','relations')):
        raise ValueError('PBF_EMPTY_ENTITY_TYPE')
    return {'scope':'full_osmium_parse_not_geographic_coverage', **h.counts}


def validate(path, entry):
    fmt = entry['format']
    if fmt in ('csv','xlsx'):
        # Reuse bounded CSV sample/XLSX CRC check. Walk-network schema and
        # coordinate coverage are checked downstream, not claimed here.
        return download.inspect_file(path, dict(format=fmt,headers=entry.get('headers', [])))
    if fmt == 'pdf':
        with path.open('rb') as f:
            if f.read(5) != b'%PDF-': raise ValueError('INVALID_PDF_HEADER')
            f.seek(max(0,path.stat().st_size-2048))
            if b'%%EOF' not in f.read(): raise ValueError('INVALID_PDF_EOF')
        return {'scope':'PDF_header_and_EOF'}
    if fmt == 'json':
        data = local.read_json(path)
        if not isinstance(data,(list,dict)) or not data: raise ValueError('EMPTY_OR_INVALID_JSON')
        return {'scope':'JSON_structure','entries':len(data)}
    if fmt == 'pbf':
        return validate_pbf(path)
    raise ValueError('UNSUPPORTED_FORMAT')


def plan(config, root, sources, confirmed, ref):
    out=[]
    for row in config['datasets']:
        status, reason = 'READY_LOCAL', None
        try:
            approval(row,sources,confirmed,ref)
        except (ValueError,KeyError):
            status,reason='APPROVAL_REQUIRED','LOCAL_OR_REGISTRY_APPROVAL_REQUIRED'
        if status=='READY_LOCAL':
            try:
                for entry in row['files']: local.local_file(root,entry)
            except (ValueError,OSError):
                status,reason='BLOCKED','FILE_MISSING_OR_UNSAFE_OR_SIZE_CHANGED'
        if status=='READY_LOCAL' and row['id']=='osm' and importlib.util.find_spec('osmium') is None:
            status,reason='DEPENDENCY_REQUIRED','OSMIUM_REQUIRED'
        out.append(dict(dataset_id=row['id'],status=status,reason=reason,files=len(row['files']),bytes=sum(e['bytes'] for e in row['files'])))
    return out


def publish(storage,root,row,sources,confirmed,ref,work):
    refs=approval(row,sources,confirmed,ref)
    keys={k for s in sources.values() for k in s.get('auth_env',[]) if k.endswith(('_KEY','_OC'))}
    prefix=f"raw/{row['domain']}/{row['id']}"
    entries=[]
    for i,entry in enumerate(row['files']):
        name=PurePosixPath(entry['path']).name
        # Retain suffix for pyosmium/openpyxl file format detection.
        target=work / f'{i}_{name}'
        sha,size=drive.copy_verified(local.local_file(root,entry),target,entry['bytes'])
        result=validate(target,entry)
        local.check_secrets(target,keys)
        entries.append((target,dict(key=f'{prefix}/objects/{sha}/{name}',sha256=sha,bytes=size,source_path=entry['path'],validation=result)))
    for path,item in entries:
        item['storage_result']=storage.put(item['key'],path,item['sha256'],item['bytes'])
    run=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'_'+uuid4().hex
    manifest=dict(dataset_id=row['id'],run_id=run,mode='local_backfill_phase15',status='RAW_STORED',service_eligible=False,
        created_at=datetime.now(timezone.utc).isoformat(),scope=row['scope'],source_url=row['source_url'],license=row['license'],
        license_conditions=row.get('conditions'),storage_approval_refs=refs,source_validation='LOCAL_FILE_SIZE_SHA256_AND_FORMAT_NOT_SERVICE_APPROVAL',files=[i for _,i in entries])
    path=work/'manifest.json';path.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    key=f'{prefix}/runs/{run}/manifest.json';storage.put(key,path,*digest(path))
    return key


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=['plan','backfill'])
    p.add_argument('--root',type=Path,required=True)
    p.add_argument('--report',type=Path,required=True)
    p.add_argument('--confirm-local-source',action='append',default=[],choices=sorted(REVIEWED))
    p.add_argument('--approval-ref',default='')
    p.add_argument('--dataset',action='append',choices=sorted(REVIEWED|REGISTRY_ONLY))
    p.add_argument('--all-ready',action='store_true')
    a=p.parse_args(argv)
    if bool(a.confirm_local_source)!=bool(a.approval_ref.strip()): p.error('Confirmation and approval reference must be given together')
    if a.mode=='backfill' and not (a.dataset or a.all_ready): p.error('Select datasets or --all-ready')
    if a.dataset and a.all_ready or a.mode=='plan' and a.all_ready: p.error('Invalid selection')
    root=a.root.resolve(strict=True)
    if not root.is_dir(): p.error('Invalid root directory')
    config=read_config(); sources=local.registry(); confirmed=set(a.confirm_local_source)
    if a.dataset: config['datasets']=[r for r in config['datasets'] if r['id'] in a.dataset]
    metas=plan(config,root,sources,confirmed,a.approval_ref)
    results=[]
    a.report.parent.mkdir(parents=True,exist_ok=True)
    with a.report.open('x',encoding='utf-8') as report:
        if a.mode=='plan': results=metas
        else:
            load_dotenv(raw.ROOT/'.env',override=False)
            ready=any(m['status']=='READY_LOCAL' for m in metas)
            storage=local.storage_client() if ready else None
            for row,meta in zip(config['datasets'],metas):
                if meta['status']!='READY_LOCAL': results.append(meta); continue
                try:
                    with tempfile.TemporaryDirectory(prefix='eh-phase15-') as tmp:
                        key=publish(storage,root,row,sources,confirmed,a.approval_ref,Path(tmp))
                    results.append({**meta,'status':'RAW_STORED','manifest_key':key})
                except Exception as exc:
                    code=str(exc) if isinstance(exc,ValueError) and re.fullmatch('[A-Z_]{3,80}',str(exc)) else type(exc).__name__
                    results.append({**meta,'status':'FAIL','reason':code})
        for result in results:
            print(f"{result['dataset_id']}: {result['status']} | files={result['files']}"+(f" | {result['reason']}" if result.get('reason') else ''),flush=True)
        summary=dict(Counter(r['status'] for r in results))
        json.dump(dict(mode=a.mode,summary=summary,results=results,held=config['held'],missing=config['missing'],excluded=config['excluded']),report,ensure_ascii=False,indent=2)
    print(f'SUMMARY: {json.dumps(summary)}\nREPORT: {a.report}')
    return int(a.mode=='backfill' and any(r['status']=='FAIL' or (a.dataset and r['status']!='RAW_STORED') for r in results))


if __name__=='__main__':
    raise SystemExit(main())
