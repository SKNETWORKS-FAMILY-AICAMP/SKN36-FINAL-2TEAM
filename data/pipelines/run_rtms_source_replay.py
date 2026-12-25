"""Read-only S3 RTMS -> existing Seoul rent preprocessing, review-only local output.

Select exact monthly partitions, never concatenate multiple editions of one partition.
The compatibility overlay copies original fields only; no enrichment is fabricated.
No handling, approval, S3 publication, checkpoint advancement or Glue invocation.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path, PurePosixPath

from data.pipelines import plan_update_batch as planner, run_update_batch as batch

TYPES = {'Apt': '아파트', 'RH': '연립·다세대', 'SH': '단독·다가구', 'Offi': '오피스텔'}
SOURCES = tuple('rtms_' + t for t in TYPES)
DISTRICTS = frozenset('11110 11140 11170 11200 11215 11230 11260 11290 11305 11320 11350 11380 11410 11440 11470 11500 11530 11545 11560 11590 11620 11650 11680 11710 11740'.split())
HEADER = ('계약년월','LAWD_CD','주택유형','sggCd','sggNm','umdNm','aptNm','mhouseNm','offiNm','houseType','jibun','buildYear','floor','excluUseAr','totalFloorAr','dealYear','dealMonth','dealDay','deposit','monthlyRent','contractTerm','contractType','useRRRight','preDeposit','preMonthlyRent','기타필드_JSON')
EXTRA = ('원본_행','보강_시군구명','보강_대장_사용승인연도','보강_내비_참고건물명','보강_판정_JSON')
MONTH = re.compile(r'20\d{2}(0[1-9]|1[0-2])')


def require(ok, code):
    if not ok:
        raise ValueError(code)


def months(end):
    require(isinstance(end, str) and MONTH.fullmatch(end), 'RTMS_END_MONTH_INVALID')
    n = int(end[:4]) * 12 + int(end[4:]) - 1
    result = [f'{v//12:04d}{v%12+1:02d}' for v in range(n-11, n+1)]
    require(all(MONTH.fullmatch(m) for m in result), 'RTMS_WINDOW_INVALID')
    return result


def select(config, baseline, current):
    require(set('raw:'+s for s in SOURCES) <= set(config['tasks']['rent_parcel_link']), 'RTMS_GRAPH_CHANGED')
    impact = planner.plan(config, baseline, current)
    blocked = {s: impact['blocked_sources'][s] for s in SOURCES if s in impact['blocked_sources']}
    changed = {s: impact['changed_sources'][s] for s in SOURCES if s in impact['changed_sources']}
    return dict(status='BLOCKED' if blocked else 'READY_FOR_REMOTE_PARTITION_VERIFICATION' if changed else 'NO_OBSERVED_CHANGE',
                blocked_sources=blocked, changed_sources=changed, baseline_sha256=planner.digest(baseline),
                current_sha256=planner.digest(current), service_eligible=False)


def inspect_run(source, fp, key, approval, raw, audit):
    prefix = f'raw/price/{source}'
    stamp = batch.raw_stamp(key, 'price', source)
    run = key.split('/')[-2]
    require(audit.audit_run(raw,prefix,source,key,set())['status']=='VERIFIED','RTMS_RAW_AUDIT_FAILED')
    doc = audit.read_manifest(raw,key)
    require(doc.get('dataset_id')==source and doc.get('run_id')==run and doc.get('status')=='RAW_STORED'
            and doc.get('service_eligible') is False and doc.get('mode') in ('collect','historical_backfill')
            and (doc.get('storage_approval_ref') or doc.get('storage_approval_refs',{}).get(source))==approval,
            'RTMS_RAW_MANIFEST_INVALID')
    files=doc['files']
    require(planner.fingerprint(files)==fp,'RTMS_RAW_FINGERPRINT_MISMATCH')
    side=doc.get('source_manifest')
    require(isinstance(side,dict) and side.get('key')==f'{prefix}/runs/{run}/source_manifest.json','RTMS_NATIVE_MANIFEST_REQUIRED')
    audit.check_ref(raw,side,prefix,run,sidecar=True)
    native=audit.read_manifest(raw,side['key'],side)
    require(native.get('status')=='success' and native.get('dataset_id')==source and native.get('scope')=='seoul'
            and native.get('service')==source[5:] and native.get('housing_type')==TYPES[source[5:]]
            and native.get('header')==list(HEADER),'RTMS_NATIVE_SCHEMA_MISMATCH')
    reference=native.get('reference_date')
    require(isinstance(reference,str) and date.fromisoformat(reference).isoformat()==reference,'RTMS_REFERENCE_DATE_INVALID')
    parts=native.get('partitions')
    require(isinstance(parts,dict) and bool(parts) and all(MONTH.fullmatch(m) and m<reference[:7].replace('-','')
            and isinstance(c,dict) and set(c)==DISTRICTS and all(type(v) is int and v>=0 for v in c.values())
            for m,c in parts.items()),'RTMS_PARTITION_COVERAGE_INVALID')
    refs={PurePosixPath(f['key']).name:f for f in files}
    require(set(refs)=={f'{source}_{m}.csv' for m in parts} and native.get('files')==[
        {'path':PurePosixPath(f['key']).name,'sha256':f['sha256'],'bytes':f['bytes']} for f in files], 'RTMS_NATIVE_FILES_MISMATCH')
    return [dict(source=source,month=m,stamp=stamp,manifest_key=key,fingerprint=fp,
                 manifest_sha256=planner.digest(doc),native_manifest_sha256=planner.digest(native),
                 native_ref={k:side[k] for k in ('key','sha256','bytes')},approval_ref=approval,
                 ref={k:refs[f'{source}_{m}.csv'][k] for k in ('key','sha256','bytes')},counts=parts[m])
            for m in sorted(parts)]


def latest(entries, window):
    selected=[]
    for m in window:
        for source in SOURCES:
            choices=[x for x in entries if x['month']==m and x['source']==source]
            if not choices:
                continue
            newest=max(x['stamp'] for x in choices)
            tied=[x for x in choices if x['stamp']==newest]
            require(len({(x['ref']['sha256'],x['ref']['bytes'],planner.digest(x['counts'])) for x in tied})==1,
                    'RTMS_AMBIGUOUS_MONTH_EDITION')
            selected.append(sorted(tied,key=lambda x:x['manifest_key'])[-1])
    return selected


def verify_selection(selection,baseline,current,registry,raw,audit,window):
    require(selection['status'] in ('READY_FOR_REMOTE_PARTITION_VERIFICATION','NO_OBSERVED_CHANGE')
            and selection['baseline_sha256']==planner.digest(baseline)
            and selection['current_sha256']==planner.digest(current),'RTMS_SELECTION_INVALID')
    all_rows=[]; prior=[]
    for source in SOURCES:
        policy=registry.get(source,{})
        approval=policy.get('approval_ref')
        require(policy.get('domain')=='price' and policy.get('storage_policy')=='allowed'
                and isinstance(approval,str) and approval.strip(),'RTMS_STORAGE_REVIEW_REQUIRED')
        live=planner.capture_source(source,registry,raw,audit,set())
        require(live==current['sources'][source],'RTMS_OBSERVATION_STALE')
        before=baseline['sources'][source]['snapshots']
        prior_keys={k:fp for fp,keys in before.items() for k in keys}
        live_keys={k:fp for fp,keys in live['snapshots'].items() for k in keys}
        require(all(live_keys.get(k)==fp for k,fp in prior_keys.items()),'RTMS_BASELINE_MANIFEST_MISSING_OR_CHANGED')
        for fp,keys in live['snapshots'].items():
            for key in keys:
                rows=inspect_run(source,fp,key,approval,raw,audit)
                all_rows.extend(rows)
                if key in prior_keys:
                    prior.extend(rows)
    picked=latest(all_rows,window)
    have={(r['month'],r['source']) for r in picked}
    missing=[f'{m}:{s}' for m in window for s in SOURCES if (m,s) not in have]
    if missing:
        return dict(status='BLOCKED_INCOMPLETE_WINDOW',missing=missing,months=window,partitions=len(picked))
    previous={(r['month'],r['source']):(r['ref']['sha256'],r['ref']['bytes'],r['counts']) for r in latest(prior,window)}
    changed=[f"{r['month']}:{r['source']}" for r in picked if previous.get((r['month'],r['source'])) != (r['ref']['sha256'],r['ref']['bytes'],r['counts'])]
    return dict(status='SOURCE_WINDOW_VERIFIED' if changed else 'NO_SELECTED_PARTITION_CHANGE', months=window,
                partitions=len(picked),changed_partitions=changed,selected=picked,service_eligible=False)


def file_ref(path):
    with path.open('rb') as f:
        sha=hashlib.file_digest(f,'sha256').hexdigest()
    return dict(sha256=sha,bytes=path.stat().st_size)


def bridge(month, records, raw, overlay):
    """Make legacy input pair and row-span lineage from exact downloaded source CSVs."""
    require(len(records)==len(SOURCES) and {r['source'] for r,_ in records}==set(SOURCES),'RTMS_MONTH_TYPE_COVERAGE')
    number=0; lineage=[]
    raw.parent.mkdir(parents=True,exist_ok=True); overlay.parent.mkdir(parents=True,exist_ok=True)
    with raw.open('x',encoding='utf-8-sig',newline='') as rf, overlay.open('x',encoding='utf-8-sig',newline='') as of:
        rw=csv.writer(rf); ow=csv.writer(of); rw.writerow(HEADER); ow.writerow((*HEADER,*EXTRA))
        for meta,path in sorted(records,key=lambda x:x[0]['source']):
            ref=meta['ref']; counts=Counter({d:0 for d in DISTRICTS}); start=number+1
            require(meta['month']==month and file_ref(path)=={k:ref[k] for k in ('sha256','bytes')},'RTMS_DOWNLOAD_HASH_MISMATCH')
            with path.open(encoding='utf-8-sig',newline='') as f:
                reader=csv.DictReader(f,strict=True)
                require(tuple(reader.fieldnames or ())==HEADER,'RTMS_CSV_HEADER_MISMATCH')
                for row in reader:
                    require(None not in row and all(isinstance(v,str) for v in row.values()),'RTMS_CSV_ROW_INVALID')
                    district=row['LAWD_CD'].strip()
                    require(district in DISTRICTS and row['sggCd'].strip()==district and row['계약년월'].strip()==month
                            and row['dealYear'].strip()==month[:4] and row['dealMonth'].strip().zfill(2)==month[4:]
                            and row['주택유형']==TYPES[meta['source'][5:]],'RTMS_CSV_PARTITION_MISMATCH')
                    counts[district]+=1; number+=1
                    values=tuple(row[k] for k in HEADER); rw.writerow(values)
                    # No inferred address/approval year or name. Explicit identity overlay only.
                    ow.writerow((*values,number,'','','','{}'))
            require(dict(counts)==meta['counts'],'RTMS_DISTRICT_COUNT_MISMATCH')
            require(file_ref(path)=={k:ref[k] for k in ('sha256','bytes')},'RTMS_DOWNLOAD_CHANGED')
            lineage.append(dict(source=meta['source'],month=month,source_ref=ref,manifest_key=meta['manifest_key'],
                                combined_first_row=start if number>=start else None,combined_last_row=number if number>=start else None,
                                source_first_row=1 if number>=start else None,rows=number-start+1))
    require(number>0,'RTMS_EMPTY_MONTH')
    return dict(month=month,rows=number,combined_raw=file_ref(raw),identity_overlay=file_ref(overlay),row_spans=lineage)


def execute(root,out,verified,raw,*,download=None,preprocess=None,recheck):
    require(verified['status']=='SOURCE_WINDOW_VERIFIED' and not out.exists()
            and out.parent==root/'storage/.runs/rtms_source_replay' and re.fullmatch(r'[A-Za-z0-9_-]{1,80}',out.name), 'RTMS_OUTPUT_SCOPE_INVALID')
    require(out.resolve()==out,'RTMS_UNSAFE_OUTPUT')
    if download is None:
        from data.pipelines.run_raw_etl_pilot import download
    implementation=[]
    if preprocess is None:
        require(root==planner.DATA,'RTMS_CODE_ROOT_MISMATCH')
        for rel in ('pipelines/run_rtms_source_replay.py','preprocessing/preprocess_seoul_rent.py','integration/enrich_rent.py'):
            implementation.append(dict(path=rel,**file_ref(root/rel)))
        import pyarrow as pa
        import pyarrow.parquet as pq
        from data.preprocessing import preprocess_seoul_rent as pp
        from data.integration.enrich_rent import SOURCE_FIELDS, EXTRA as native_extra
        require(tuple(SOURCE_FIELDS)==HEADER and tuple(native_extra)==EXTRA,'RTMS_LEGACY_CONTRACT_CHANGED')
        preprocess=lambda pairs,dest: pp.run(pairs,dest,pa,pq)
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='rtms-',dir=out.parent) as temp:
        stage=Path(temp)/'result'; stage.mkdir(); pairs=[]; lineage=[]
        for month in verified['months']:
            with tempfile.TemporaryDirectory(prefix='rtms-src-') as folder:
                records=[]
                for meta in verified['selected']:
                    if meta['month']!=month: continue
                    path=Path(folder)/f"{meta['source']}_{month}.csv"
                    download(raw,meta['ref'],path)
                    records.append((meta,path))
                merged=stage/'inputs'/f'수도권_전월세_실거래가_{month}.csv'
                overlay=stage/'inputs'/f'서울특별시_전월세_실거래가_{month}_보강.csv'
                info=bridge(month,records,merged,overlay)
                info.update(combined_path=merged.relative_to(stage).as_posix(),overlay_path=overlay.relative_to(stage).as_posix())
                lineage.append(info); pairs.append((month,overlay,merged))
        result=preprocess(pairs,stage/'interim')
        require(result.resolve().is_relative_to((stage/'interim').resolve()) and result.is_dir(),'RTMS_PREPROCESS_OUTPUT_INVALID')
        manifest=json.loads((result/'manifest.json').read_text(encoding='utf-8-sig'))
        validation=json.loads((result/'validation_report.json').read_text(encoding='utf-8-sig'))
        require(manifest['run_id']==validation['run_id']==result.name and [m['reference_period'].replace('-','') for m in validation['months']]==verified['months']
                and all(m['input']==l['rows'] and m['reconciliation_difference']==0 for m,l in zip(validation['months'],lineage))
                and manifest['records']==sum(m['accepted'] for m in validation['months'])>0,'RTMS_PREPROCESS_RECONCILIATION_FAILED')
        require(all(file_ref(stage/l['combined_path'])==l['combined_raw'] and file_ref(stage/l['overlay_path'])==l['identity_overlay'] for l in lineage),'RTMS_BRIDGE_INPUT_CHANGED')
        require(all(file_ref(root/e['path'])=={k:e[k] for k in ('sha256','bytes')} for e in implementation),'RTMS_CODE_CHANGED')
        require(recheck()==verified,'RTMS_SOURCE_CHANGED_DURING_REPLAY')
        outputs=[dict(path=p.relative_to(stage).as_posix(),**file_ref(p)) for p in sorted(result.rglob('*')) if p.is_file()]
        report=dict(version=1,status='SOURCE_BOUND_PREPROCESS_PREVIEW',scope='RTMS_REVIEW_ONLY_NO_ENRICHMENT',source_selection=verified,
                    row_spans=lineage,implementation=implementation,preprocess_run=result.relative_to(stage).as_posix(),outputs=outputs,records=manifest['records'],
                    fresh_source_binding_verified=True,building_enrichment_performed=False,handling_ready=False,
                    blocked_dependencies=['REVIEWED_BUILDING_ENRICHMENT','NATIVE_HANDLING_INPUT_BINDING','INDEPENDENT_QUALITY_APPROVAL'],
                    service_eligible=False,checkpoint_advanced=False,glue_invocations=0,s3_written=False,rds_written=False)
        (stage/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        require(not out.exists(),'RTMS_OUTPUT_EXISTS'); stage.rename(out)
    return report


def main(argv=None):
    from data.common.manifest import read_json,new_run_id
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-root',type=Path,default=planner.DATA); p.add_argument('--baseline',type=Path,required=True); p.add_argument('--current',type=Path,required=True)
    p.add_argument('--end-month',help='Explicit last completed month YYYYMM; selects trailing 12 months')
    modes=p.add_mutually_exclusive_group(); modes.add_argument('--verify-source',action='store_true'); modes.add_argument('--execute-local',action='store_true')
    a=p.parse_args(argv); root=a.data_root.resolve()
    if (a.verify_source or a.execute_local) and not a.end_month: p.error('--end-month required for remote verification or replay')
    try:
        cfg=read_json(root/'configs/update_dependencies.json'); baseline,current=map(read_json,(a.baseline,a.current))
        selection=select(cfg,baseline,current); print('RTMS SOURCE PLAN:',selection['status'])
        if selection['status']=='BLOCKED':
            print('BLOCKED SOURCES:',selection['blocked_sources']); return 1
        if not (a.verify_source or (a.execute_local and selection['status']=='READY_FOR_REMOTE_PARTITION_VERIFICATION')):
            print('NO PROCESSORS EXECUTED'); return 0
        window=months(a.end_month)
        from dotenv import load_dotenv
        from data.pipelines import run_local_backfill as local,audit_raw_backfill as audit
        load_dotenv(root.parent/'.env',override=False); registry,raw=local.registry(),local.storage_client()
        def check(): return verify_selection(selection,baseline,current,registry,raw,audit,window)
        verified=check(); print('RTMS WINDOW:',verified['status'],'| PARTITIONS:',verified['partitions'])
        if verified.get('missing'): print('MISSING:',verified['missing']); return 1
        if a.execute_local and verified['status']=='SOURCE_WINDOW_VERIFIED':
            out=root/'storage/.runs/rtms_source_replay'/new_run_id(); report=execute(root,out,verified,raw,recheck=check)
            print('RTMS REPLAY:',report['status'],'| ROWS:',report['records']); print('REPORT:',out/'report.json')
        else: print('NO PROCESSORS EXECUTED')
        return 0
    except Exception as exc:
        code=str(exc); print('RTMS SOURCE REPLAY BLOCKED:',code if re.fullmatch(r'[A-Z_]{3,120}',code) else type(exc).__name__); return 1
    finally: print('GLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0')


if __name__=='__main__': raise SystemExit(main())
