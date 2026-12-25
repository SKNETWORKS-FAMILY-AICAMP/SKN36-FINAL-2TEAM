"""Fresh culture snapshots -> existing amenity reference handler, local only.

Never fabricates a common preprocessing run or rewrites old manifests. The
three non-culture amenity inputs stay explicitly pinned to a reviewed run.
Administrative assignment, dedup review and final service features are separate.
"""
from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

from data.pipelines import plan_update_batch as planner, run_update_batch as batch

SOURCES = tuple('culture_' + n for n in ('artgallery', 'hall', 'library', 'museum', 'performingplace'))
OTHER = ('stores', 'hospitals', 'pharmacies')
DOMAIN = 'amenities'
require = planner.require


def plan(config, baseline, current):
    impact = planner.plan(config, baseline, current)
    rows = {}
    for name in SOURCES:
        if name in impact['blocked_sources']:
            rows[name] = {'status': 'BLOCKED', 'reason': impact['blocked_sources'][name]}
            continue
        fp, key = batch.select_latest(current['sources'][name], DOMAIN, name)
        old_fp, old_key = batch.select_latest(baseline['sources'][name], DOMAIN, name)
        if fp == old_fp:
            rows[name] = {'status': 'UNCHANGED', 'fingerprint': fp, 'key': key}
            continue
        require(key in impact['changed_sources'].get(name, {}).get(fp, [])
                and batch.raw_stamp(key, DOMAIN, name) > batch.raw_stamp(old_key, DOMAIN, name),
                'CULTURE_NEWEST_SOURCE_NOT_VERIFIED')
        rows[name] = {'status': 'CHANGED_REVIEW_REQUIRED', 'fingerprint': fp, 'key': key}
    # Do not present a mixed reference as a complete update when other amenity
    # raw dependencies changed. Their independent adapters are not wired here.
    others = {'medical_package', 'stores_package', 'amenity_other_local'}
    changed_other = sorted(n for n in others if n in impact['changed_sources']
                           or (n in current['sources'] and current['sources'][n] != baseline['sources'][n]
                               and n in impact['blocked_sources']))
    ready = [name for name, row in rows.items() if row['status'] == 'CHANGED_REVIEW_REQUIRED']
    blocked = any(row['status'] == 'BLOCKED' for row in rows.values()) or bool(changed_other)
    return {'scope': 'CULTURE_SOURCE_UPDATE_AMENITY_REFERENCE_ONLY',
            'status': 'BLOCKED_REVIEW_REQUIRED' if blocked else 'READY_REVIEW_REQUIRED' if ready else 'NO_CHANGED_CULTURE_SOURCES',
            'baseline_sha256': planner.digest(baseline), 'current_sha256': planner.digest(current),
            'sources': rows, 'ready_sources': ready, 'changed_other_sources': changed_other,
            'service_eligible': False, 's3_written': False, 'rds_written': False, 'glue_invocations': 0}


def mixed_plan(config, baseline, current):
    """Reuse both source adapters without running the amenity handler twice."""
    from data.pipelines import run_file_source_update as files
    result = plan(config, baseline, current)
    file_plan = files.plan(config, baseline, current, sources=('stores_package', 'medical_package'))
    result['file_sources'] = file_plan['sources']
    result['ready_file_sources'] = file_plan['ready_sources']
    blocked = any(r['status'] == 'BLOCKED' for r in result['sources'].values())
    blocked = blocked or 'amenity_other_local' in result['changed_other_sources']
    # An unchanged absence of a raw snapshot can only reuse a separately reviewed
    # existing local reference, never be recorded as a verified fresh input.
    pinned_only = []
    for name, row in file_plan['sources'].items():
        if row['status'] == 'BLOCKED':
            if baseline['sources'][name]['status'] == current['sources'][name]['status'] == 'RAW_MISSING':
                pinned_only.append(name)
            else:
                blocked = True
    # A new spatial reference must be reviewed by the downstream spatial handler.
    result['pinned_only_file_sources'] = pinned_only
    result['status'] = ('BLOCKED_REVIEW_REQUIRED' if blocked else 'READY_REVIEW_REQUIRED'
                        if result['ready_sources'] or result['ready_file_sources'] else 'NO_CHANGED_AMENITY_SOURCES')
    result['scope'] = 'MIXED_AMENITY_SOURCE_UPDATE_REFERENCE_ONLY'
    return result


def verify_source(name, selected, current, registry, raw, audit):
    require(name in SOURCES and selected['status'] in ('CHANGED_REVIEW_REQUIRED', 'UNCHANGED'), 'CULTURE_SOURCE_INVALID')
    policy = registry[name]
    approval = policy.get('approval_ref')
    require(policy.get('domain') == DOMAIN and policy.get('storage_policy') == 'allowed'
            and isinstance(approval, str) and approval.strip(), 'CULTURE_SOURCE_STORAGE_REVIEW_REQUIRED')
    live = planner.capture_source(name, registry, raw, audit, set())
    require(live == current['sources'][name] and batch.select_latest(live, DOMAIN, name) == (selected['fingerprint'], selected['key']),
            'CULTURE_LIVE_SOURCE_CHANGED')
    prefix = f'raw/{DOMAIN}/{name}'
    key = selected['key']; run = key.split('/')[-2]
    require(audit.audit_run(raw, prefix, name, key, set())['status'] == 'VERIFIED', 'CULTURE_RAW_AUDIT_FAILED')
    doc = audit.read_manifest(raw, key)
    require(doc.get('dataset_id') == name and doc.get('run_id') == run and doc.get('status') == 'RAW_STORED'
            and doc.get('service_eligible') is False and (doc.get('storage_approval_ref') or doc.get('storage_approval_refs',{}).get(name)) == approval,
            'CULTURE_RAW_MANIFEST_INVALID')
    files = doc['files']
    require(len(files) == 1 and planner.fingerprint(files) == selected['fingerprint'], 'CULTURE_FILE_SET_MISMATCH')
    ref = {k: files[0][k] for k in ('key', 'sha256', 'bytes')}
    audit.check_ref(raw, ref, prefix, run)
    evidence = {'source': name, 'key': key, 'fingerprint': selected['fingerprint'], 'raw_manifest_sha256': planner.digest(doc),
                'raw_file': ref, 'storage_approval_ref': approval}
    if selected['status'] == 'UNCHANGED':
        return evidence
    filename = name[8:] + '.json'
    require(doc.get('mode') == 'collect' and Path(ref['key']).name == filename, 'CULTURE_NATIVE_COLLECTION_REQUIRED')
    side = doc.get('source_manifest')
    require(isinstance(side, dict) and side['key'] == f'{prefix}/runs/{run}/source_manifest.json', 'CULTURE_NATIVE_MANIFEST_REQUIRED')
    audit.check_ref(raw, side, prefix, run, sidecar=True)
    native = audit.read_manifest(raw, side['key'], side)
    require(native.get('dataset_id') == name and native.get('status') == 'success' and native.get('scope') == 'national'
            and native.get('files') == [{'path': filename, 'sha256': ref['sha256'], 'bytes': ref['bytes']}]
            and type(native.get('total_count')) is int and native['total_count'] > 0
            and type(native.get('pages')) is int and native['pages'] > 0, 'CULTURE_NATIVE_COVERAGE_MISMATCH')
    return dict(evidence, native_manifest_sha256=planner.digest(native), native_manifest=side, records=native['total_count'])


def replay(root, run, name, evidence, raw, *, download=None, processor=None):
    from data.common.manifest import file_entry, read_json
    from data.common.promotion import safe, verify, token
    from data.common.preprocessing_d06_d07_d08 import Source, process
    if download is None:
        from data.pipelines.run_raw_etl_pilot import download
    processor = processor or process
    token(run)
    base = safe(root, f'storage/interim/amenities/d06_d07_d08/runs/{run}')
    reject = safe(root, f'storage/rejected/amenities/d06_d07_d08/runs/{run}')
    require(not (base/name).exists() and not (reject/name).exists(), 'CULTURE_PREPROCESS_ALREADY_EXISTS')
    with tempfile.TemporaryDirectory(prefix='eh-culture-') as tmp:
        src_root = Path(tmp).resolve()
        stamp = batch.raw_stamp(evidence['key'], DOMAIN, name)
        target = src_root/'raw'/'culture'/stamp[:8]/(name[8:]+'.json')
        download(raw, evidence['raw_file'], target)
        entry = file_entry(target, src_root)
        require(all(entry[k] == evidence['raw_file'][k] for k in ('sha256','bytes')), 'CULTURE_DOWNLOAD_HASH_MISMATCH')
        rows = json.loads(target.read_text(encoding='utf-8-sig'))
        require(isinstance(rows,list) and len(rows) == evidence['records'] and all(isinstance(x,dict) and x for x in rows), 'CULTURE_DOWNLOADED_COVERAGE_MISMATCH')
        del rows
        source = Source(src_root)
        try:
            report = processor(source, name, base, 'parquet', rejected_out=reject, run_id=run)
        finally:
            source.close()
        verify(src_root,[entry])
    folder=base/name
    m=read_json(folder/'manifest.json')
    require(report['result'] in ('PASS','WARNING') and report['limited_test'] is None
            and report['input_records'] == evidence['records'] and report['reconciliation_difference']==0
            and report['accepted'] == report['output_records'] > 0
            and m['source_sha256']==evidence['raw_file']['sha256'] and m['run_id']==run,
            'CULTURE_PREPROCESS_VALIDATION_FAILED')
    verify(folder,m['files'])
    return {'run_id':run, 'rows':report['output_records'], 'quality':report['result'],
            'manifest':file_entry(folder/'manifest.json',root), 'source':evidence}


def execute(root, config, baseline, current, registry, raw, audit, *, previous_run, reviewer, review_ref,
            run, save, replayer=replay, source_verifier=verify_source, loader=None, handler=None,
            file_reviews=None, previous_source_runs=None, file_verifier=None, file_replayer=None):
    from data.common.manifest import file_entry
    from data.common.promotion import safe, token, verify
    token(previous_run); token(run)
    require(run != previous_run and isinstance(reviewer,str) and 0<len(reviewer.strip())<=100
            and isinstance(review_ref,str) and 0<len(review_ref.strip())<=500, 'AMENITY_INPUT_REVIEW_REQUIRED')
    mixed = file_reviews is not None
    require(mixed or previous_source_runs is None, 'MIXED_SOURCE_RUNS_REQUIRE_FILE_REVIEW_MODE')
    result=mixed_plan(config,baseline,current) if mixed else plan(config,baseline,current)
    if mixed:
        from data.pipelines import run_file_source_update as files
        require(isinstance(file_reviews, dict) and set(file_reviews)==set(result['ready_file_sources']),
                'ALL_CHANGED_AMENITY_FILE_SOURCES_REQUIRE_REVIEW')
        file_verifier = file_verifier or files.verify_source
        file_replayer = file_replayer or files.replay
    if result['status'] in ('NO_CHANGED_CULTURE_SOURCES','NO_CHANGED_AMENITY_SOURCES'):
        save(result); return result
    require(result['status']=='READY_REVIEW_REQUIRED', 'CULTURE_PLAN_BLOCKED')
    if loader is None:
        from data.handling.amenities.input_contract import load_inputs as loader
    if handler is None:
        from data.handling.amenities.run_amenity_handling import run as handler
    if previous_source_runs is None:
        _,_,versions,paths,_=loader(root,previous_run)
    else:
        require(isinstance(previous_source_runs,dict) and set(previous_source_runs)==set((*OTHER,*SOURCES)),
                'AMENITY_PREVIOUS_SOURCE_RUN_MAP_INVALID')
        require(all(token(v) != run for v in previous_source_runs.values()), 'AMENITY_NEW_RUN_ALREADY_REFERENCED')
        _,_,versions,paths,_=loader(root,previous_run,source_runs=previous_source_runs)
    pinned=[file_entry(p,root) for p in paths]
    evidence={name:source_verifier(name, row, current, registry, raw, audit) for name,row in result['sources'].items()}
    for name in SOURCES:
        if result['sources'][name]['status']=='UNCHANGED':
            require(versions[name]=='sha256:'+evidence[name]['raw_file']['sha256'], 'UNCHANGED_CULTURE_REFERENCE_NOT_BOUND')
    source_runs=dict(previous_source_runs) if previous_source_runs is not None else {name:previous_run for name in (*OTHER,*SOURCES)}
    file_evidence = {}
    if mixed:
        for name in result['ready_file_sources']:
            row = result['file_sources'][name]
            bound = file_verifier(name,row,current,registry,raw,audit)
            review = files.validate_review(file_reviews[name],name,bound,initial=row['status']=='INITIAL_REVIEW_REQUIRED')
            file_evidence[name] = (bound,review)
    result.update(status='RUNNING',review={'reviewer':reviewer,'review_ref':review_ref},
                  pinned_input_files=pinned, source_evidence=evidence, source_runs=source_runs,
                  preprocessing={}, non_culture_freshness_verified=False, regional_aggregation_completed=False)
    if mixed:
        result['file_preprocessing'] = {}
        result['file_source_evidence'] = {n: {'source': e, 'review': r} for n,(e,r) in file_evidence.items()}
    save(result)
    try:
        for name,(bound,review) in file_evidence.items():
            outputs = file_replayer(root,run,name,bound,review,raw)
            require(set(outputs)==set(files.SOURCES[name][1]), 'AMENITY_FILE_OUTPUT_SET_MISMATCH')
            require(file_verifier(name,result['file_sources'][name],current,registry,raw,audit)==bound,
                    'AMENITY_FILE_SOURCE_CHANGED')
            for output in outputs:
                require(outputs[output]['run_id']==run, 'AMENITY_FILE_RUN_MISMATCH')
                source_runs[output]=run
            result['file_preprocessing'][name] = outputs
            save(result)
        for name in result['ready_sources']:
            result['preprocessing'][name]=replayer(root,run,name,evidence[name],raw)
            source_runs[name]=run
            save(result)
        verify(root,pinned)
        loader(root,previous_run,source_runs=source_runs)
        require(all(source_verifier(n,result['sources'][n],current,registry,raw,audit)==evidence[n] for n in SOURCES), 'CULTURE_SOURCE_CHANGED_BEFORE_HANDLING')
        require(all(file_verifier(n,result['file_sources'][n],current,registry,raw,audit)==e for n,(e,_) in file_evidence.items()), 'AMENITY_FILE_CHANGED_BEFORE_HANDLING')
        args=SimpleNamespace(preprocess_run=previous_run,source_runs=source_runs,run_id=run,previous_run=None,actor=reviewer,run_tests=True)
        handled=handler(args,root=root)
        require(handled['status'] in ('PENDING_VALIDATION','PENDING_REVIEW'), 'AMENITY_REFERENCE_HANDLING_FAILED')
        verify(root,pinned)
        require(all(source_verifier(n,result['sources'][n],current,registry,raw,audit)==evidence[n] for n in SOURCES), 'CULTURE_SOURCE_CHANGED_DURING_HANDLING')
        require(all(file_verifier(n,result['file_sources'][n],current,registry,raw,audit)==e for n,(e,_) in file_evidence.items()), 'AMENITY_FILE_CHANGED_DURING_HANDLING')
        # Native quality tests must actually have passed; reproduction remains pending.
        from data.common.manifest import read_json
        folder=safe(root,f'validation/amenity_reference/handling/runs/{run}')
        validation=read_json(folder/'validation_report.json')
        require(validation['status'] in ('PASS','WARNING') and all(validation.get(k)=='PASS' for k in ('file_integrity','lineage_integrity','pytest_status')), 'AMENITY_REFERENCE_QUALITY_FAILED')
        result.update(status='AMENITY_REFERENCE_UPDATED_PENDING_REVIEW', handling_run=run,
                      handling_manifest=file_entry(folder/'manifest.json',root), reproducibility=validation['reproducibility'])
    except Exception as exc:
        result.update(status='BLOCKED_REVIEW_REQUIRED',error_type=type(exc).__name__)
        save(result);raise
    save(result);return result


def main(argv=None):
    from data.common.manifest import read_json,write_json_atomic,new_run_id
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('baseline','current'):
        p.add_argument('--'+key,type=Path,required=True)
    p.add_argument('--execute-local',action='store_true')
    p.add_argument('--previous-preprocess-run');p.add_argument('--reviewed-by',default='');p.add_argument('--review-ref',default='')
    p.add_argument('--file-reviews',type=Path,help='Private exact reviewed medical/store input contracts; enable mixed mode')
    p.add_argument('--previous-source-runs',type=Path,help='Private map of eight prior native preprocessing run IDs')
    a=p.parse_args(argv);root=planner.DATA
    if a.previous_source_runs and not a.file_reviews:p.error('--previous-source-runs requires --file-reviews')
    config=read_json(root/'configs/update_dependencies.json');baseline,current=map(read_json,(a.baseline,a.current))
    result=mixed_plan(config,baseline,current) if a.file_reviews else plan(config,baseline,current)
    for n,row in {**result['sources'], **result.get('file_sources',{})}.items():print(n,'|',row['status'])
    rid=new_run_id();path=root/'storage/.runs/culture_source_update'/rid/'report.json'
    save=lambda doc:write_json_atomic(path,doc)
    save(result)
    if a.execute_local and result['status']=='READY_REVIEW_REQUIRED':
        require(a.previous_preprocess_run and a.reviewed_by.strip() and a.review_ref.strip(), 'AMENITY_INPUT_REVIEW_REQUIRED')
        from dotenv import load_dotenv
        from data.pipelines import run_local_backfill as local,audit_raw_backfill as audit
        load_dotenv(root.parent/'.env',override=False)
        result=execute(root,config,baseline,current,local.registry(),local.storage_client(),audit,previous_run=a.previous_preprocess_run,
                       reviewer=a.reviewed_by,review_ref=a.review_ref,run=rid,save=save,
                       file_reviews=read_json(a.file_reviews) if a.file_reviews else None,
                       previous_source_runs=read_json(a.previous_source_runs) if a.previous_source_runs else None)
    print('CULTURE UPDATE:',result['status']);print('REPORT:',path)
    print('S3 WRITES: 0\nGLUE INVOCATIONS: 0\nRDS WRITES: 0\nSERVICE ELIGIBLE: False')
    return int(result['status']=='BLOCKED_REVIEW_REQUIRED')


if __name__=='__main__':
    raise SystemExit(main())
