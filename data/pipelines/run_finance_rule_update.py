"""Reviewed finance-rule replay: exact source evidence, no cloud writes.

Brokerage tables remain local-only until storage rights are confirmed. Conversion
articles use the existing fixed-edition formula gate; a new edition requires a
policy/code review, never an automatic legal decision.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import tempfile
from types import SimpleNamespace

from data.pipelines import plan_update_batch as planner, run_update_batch as batch
from data.pipelines import bind_update_checkpoints as bind, finance_legal_local_adapters as fl

require = planner.require
BROKERAGE = 'brokerage_fee_rules'
CONVERSION = 'legal_conversion_rules'
SOURCES = {BROKERAGE: 'brokerage_laws', CONVERSION: 'legal_conversion_articles'}
BROKERAGE_ARTICLES = {'공인중개사법': '003200', '공인중개사법 시행령': '002702', '공인중개사법 시행규칙': '002000'}
ORDINANCE = '서울특별시 주택 중개보수 등에 관한 조례'
CONVERSION_ARTICLES = {'001248': '000702', '004950': '000900'}
CONVERSION_NAMES = {'001248': '주택임대차보호법', '004950': '주택임대차보호법 시행령'}
MAX_JSON = 32 * 1024 * 1024


def plan(config, baseline, current):
    impact = planner.plan(config, baseline, current)
    require(set(config['tasks'][BROKERAGE]) == {'raw:brokerage_laws', 'raw:brokerage_tables'} and
            set(config['tasks'][CONVERSION]) == {'base_rate_history', 'raw:legal_conversion_articles'},
            'FINANCE_RULE_GRAPH_CHANGED')
    result = {}
    for task, source in SOURCES.items():
        if source in impact['blocked_sources']:
            result[task] = {'status': 'BLOCKED', 'reason': impact['blocked_sources'][source]}
            continue
        if task not in impact['affected_tasks']:
            result[task] = {'status': 'UNCHANGED'}
            continue
        fp, key = batch.select_latest(current['sources'][source], 'legal', source)
        old_fp, old_key = batch.select_latest(baseline['sources'][source], 'legal', source)
        if fp != old_fp:
            require(key in impact['changed_sources'].get(source, {}).get(fp, []) and
                    batch.raw_stamp(key, 'legal', source) > batch.raw_stamp(old_key, 'legal', source),
                    'FINANCE_RULE_LATEST_SOURCE_NOT_VERIFIED')
        if task == CONVERSION and 'bok_base_rate' in impact['blocked_sources']:
            result[task] = {'status': 'BLOCKED', 'reason': impact['blocked_sources']['bok_base_rate']}
            continue
        result[task] = {'status': 'REVIEW_REQUIRED', 'source': source, 'raw_manifest_key': key,
                        'fingerprint': fp, 'source_changed': fp != old_fp,
                        'dependency': 'LOCAL_ONLY_BROKERAGE_TABLE' if task == BROKERAGE else 'LATEST_BOUND_BASE_RATE_CANDIDATE'}
    return {'version': 1, 'scope': 'FINANCE_RULE_LOCAL_CANDIDATE_NOT_SERVICE_RELEASE',
            'baseline_sha256': planner.digest(baseline), 'current_sha256': planner.digest(current),
            'tasks': result, 'service_eligible': False, 's3_written': False,
            'rds_written': False, 'glue_invocations': 0, 'checkpoint_advanced': False}


def verify_source(task, selected, current, registry, raw, audit):
    source = SOURCES[task]
    require(selected.get('status') == 'REVIEW_REQUIRED' and selected.get('source') == source,
            'FINANCE_RULE_SOURCE_NOT_READY')
    policy = registry.get(source, {}); approval = policy.get('approval_ref')
    require(policy.get('domain') == 'legal' and policy.get('storage_policy') == 'allowed' and approval,
            'FINANCE_RULE_SOURCE_APPROVAL_REQUIRED')
    live = planner.capture_source(source, registry, raw, audit, set())
    fp, key = selected['fingerprint'], selected['raw_manifest_key']
    require(live == current['sources'][source] and batch.select_latest(live, 'legal', source) == (fp, key),
            'FINANCE_RULE_SOURCE_CHANGED')
    prefix = f'raw/legal/{source}'; run = key.split('/')[-2]
    require(audit.audit_run(raw, prefix, source, key, set())['status'] == 'VERIFIED', 'FINANCE_RULE_RAW_AUDIT_FAILED')
    doc = audit.read_manifest(raw, key)
    require(doc.get('dataset_id') == source and doc.get('run_id') == run and doc.get('status') == 'RAW_STORED'
            and doc.get('service_eligible') is False and doc.get('mode') == 'collect'
            and doc.get('source_validation') == 'COLLECTOR_EXIT_SUCCESS' and doc.get('storage_approval_ref') == approval
            and planner.SHA.fullmatch(doc.get('collector_sha256') or ''), 'FINANCE_RULE_NATIVE_COLLECTION_REQUIRED')
    refs = doc['files']
    require(len(refs) == 1 and planner.fingerprint(refs) == fp and
            PurePosixPath(refs[0]['key']).name == source + '.json' and 0 < refs[0]['bytes'] <= MAX_JSON,
            'FINANCE_RULE_FILE_SET_INVALID')
    ref = {k: refs[0][k] for k in ('key', 'sha256', 'bytes')}
    audit.check_ref(raw, ref, prefix, run)
    return {'source': source, 'raw_manifest_key': key, 'raw_manifest_sha256': planner.digest(doc),
            'fingerprint': fp, 'raw_file': ref, 'storage_approval_ref': approval,
            'collector_sha256': doc['collector_sha256']}


def article_code(article):
    number = str(article.get('조문번호') or '')
    branch = str(article.get('조문가지번호') or '0')
    require(number.isascii() and number.isdigit() and 1 <= len(number) <= 4 and
            branch.isascii() and branch.isdigit() and 1 <= len(branch) <= 2, 'FINANCE_RULE_ARTICLE_CODE_INVALID')
    return number.zfill(4) + branch.zfill(2)


def iso(value):
    require(type(value) in (str, int) and re.fullmatch(r'\d{8}', str(value)), 'FINANCE_RULE_EDITION_DATE_INVALID')
    return datetime.strptime(str(value), '%Y%m%d').date().isoformat()


def checked_payload(task, payload, source_sha):
    """Validate fresh collector format, including all expected articles/ordinance.

    The conversion collector returns direct articles, not the old full-law JSON.
    A missing MST or URL stays NULL; do not manufacture official identifiers.
    """
    require(isinstance(payload, list) and len(payload) == (4 if task == BROKERAGE else 2),
            'FINANCE_RULE_SOURCE_COVERAGE_MISMATCH')
    seen = set(); normalized = []
    for i, item in enumerate(payload):
        require(isinstance(item, dict) and item.get('source') == '국가법령정보센터', 'FINANCE_RULE_SOURCE_PROVIDER_INVALID')
        if '자치법규' in item:
            require(task == BROKERAGE, 'FINANCE_RULE_UNEXPECTED_ORDINANCE')
            law = item['자치법규']; meta = law['자치법규기본정보']
            name = meta['자치법규명']; require(isinstance(name, str) and ''.join(name.split()) == ''.join(ORDINANCE.split()) and isinstance(law.get('조문'), dict) and law['조문'].get('조'), 'BROKERAGE_ORDINANCE_INVALID')
            iso(meta['시행일자']); identity = ORDINANCE
        else:
            meta, article = item['기본정보'], item['조문단위']
            name = meta['법령명_한글']; code = article_code(article)
            require(isinstance(article.get('조문내용'), str) and article['조문내용'].strip() and article.get('조문키'),
                    'FINANCE_RULE_ARTICLE_EMPTY')
            effective = iso(meta['시행일자'])
            if task == BROKERAGE:
                require(BROKERAGE_ARTICLES.get(name) == code, 'BROKERAGE_ARTICLE_MISMATCH')
                identity = name
            else:
                law_id = str(meta['법령ID']).zfill(6)
                require(CONVERSION_ARTICLES.get(law_id) == code and CONVERSION_NAMES.get(law_id) == name, 'CONVERSION_ARTICLE_MISMATCH')
                identity = law_id
                article_date = iso(article['조문시행일자']) if article.get('조문시행일자') else None
                rid = planner.digest([law_id, code, effective, source_sha, article['조문키']])
                normalized.append(dict(record_id=rid, law_id=law_id, law_mst=None, law_name=name,
                    article_code=code, article_key=article['조문키'], effective_from=effective,
                    article_effective_from=article_date, effective_to=None, effective_to_status='UNVERIFIED',
                    source_dataset_id='legal_conversion_articles', source_file_name='legal_conversion_articles.json',
                    source_record_id=article['조문키'], source_row_number=None, source_locator=f'$[{i}].조문단위',
                    source_version=source_sha, source_url=None, preprocessing_version='direct-article-v1',
                    quality_status='WARNING', article_structure=article))
        require(identity not in seen, 'FINANCE_RULE_DUPLICATE_ARTICLE'); seen.add(identity)
    expected = set(BROKERAGE_ARTICLES) | {ORDINANCE} if task == BROKERAGE else set(CONVERSION_ARTICLES)
    require(seen == expected, 'FINANCE_RULE_ARTICLE_SET_MISMATCH')
    return normalized


def check_review(task, review, evidence):
    fields = {'reviewed_by', 'review_ref', 'raw_manifest_key', 'raw_sha256'}
    fields |= {'table_sha256'} if task == BROKERAGE else {'rate_candidate_key', 'rate_candidate_sha256'}
    require(isinstance(review, dict) and set(review) == fields, 'FINANCE_RULE_REVIEW_CONTRACT_REQUIRED')
    require(review['raw_manifest_key'] == evidence['raw_manifest_key'] and review['raw_sha256'] == evidence['raw_file']['sha256'],
            'FINANCE_RULE_REVIEW_SOURCE_MISMATCH')
    require(all(isinstance(review[k], str) and 0 < len(review[k].strip()) <= limit
                for k, limit in [('reviewed_by',100), ('review_ref',500)]), 'FINANCE_RULE_REVIEW_REQUIRED')
    for field in fields & {'table_sha256','rate_candidate_sha256'}:
        require(isinstance(review[field], str) and planner.SHA.fullmatch(review[field]), 'FINANCE_RULE_DEPENDENCY_PIN_REQUIRED')
    return review


def verify_rate(current, registry, raw, target, audit, review):
    live = planner.capture_source('bok_base_rate', registry, raw, audit, set())
    require(live == current['sources']['bok_base_rate'], 'FINANCE_RULE_RATE_OBSERVATION_CHANGED')
    cp = bind.bind_one('base_rate_history', review['rate_candidate_key'], current, registry, raw, target, audit)
    require(cp['candidate_document_digest'] == review['rate_candidate_sha256'], 'FINANCE_RULE_RATE_CANDIDATE_HASH_MISMATCH')
    fp, _ = batch.select_latest(current['sources']['bok_base_rate'], 'finance', 'bok_base_rate')
    require(cp['source_fingerprint'] == fp, 'FINANCE_RULE_RATE_CANDIDATE_STALE')
    return cp


def conversion_output(rows, rate_path, source_sha, dest):
    import pyarrow.parquet as pq
    from data.handling.finance import handle_rent_conversion as handler
    # Fail closed on new editions or formula drift. Keep the original reviewed
    # reference date; never claim it validates legal application on today's date.
    rule = handler.build_rule(rows)
    require(all(r['source_version'] == source_sha for r in rule['source_records']), 'CONVERSION_SOURCE_LINEAGE_INVALID')
    rate = handler.get_base_rate(pq.read_table(rate_path), handler.REFERENCE_DATE)
    require(rate is not None, 'CONVERSION_FIXED_REFERENCE_RATE_MISSING')
    result = dest / 'legal_conversion_rules.jsonl'
    result.write_text(json.dumps(rule, ensure_ascii=False, sort_keys=True)+'\n', encoding='utf-8')
    require(json.loads(result.read_text(encoding='utf-8')) == rule, 'CONVERSION_READBACK_MISMATCH')
    return {'rows': {result.name: 1}, 'policy_reference_date': handler.REFERENCE_DATE.isoformat(),
            'rate_on_policy_reference_date': str(rate), 'legal_rate_on_policy_reference_date': str(handler.calculate_legal_rate(rate)),
            'historical_application_verified': False, 'current_legal_validity_verified': False,
            'missing_mst_preserved': True}


def execute(root, task, selected, current, registry, raw, target, audit, *, review, run, download=None):
    from data.common.manifest import file_entry, read_json, write_json_atomic
    from data.common.promotion import safe, verify, token
    if download is None:
        from data.pipelines.run_raw_etl_pilot import download
    evidence = verify_source(task, selected, current, registry, raw, audit)
    check_review(task, review, evidence)
    out = safe(root, f'storage/.runs/finance_rule_update/{token(run)}/{task}')
    require(not out.exists(), 'FINANCE_RULE_OUTPUT_EXISTS')
    dependency = None; entries = []
    if task == BROKERAGE:
        # Raw table is not approved for S3. Explicit content pin, local read only.
        table = safe(root, 'storage/raw/legal/brokerage_tables.json')
        table_ref = file_entry(table, root)
        require(table_ref['sha256'] == review['table_sha256'] and 0 < table_ref['bytes'] <= MAX_JSON, 'BROKERAGE_TABLE_PIN_MISMATCH')
        entries = [table_ref, *[file_entry(safe(root,n),root) for n in fl.TASKS[task]]]
        dependency = {'storage_policy':'LOCAL_ONLY', 'table':table_ref}
    else:
        dependency = verify_rate(current, registry, raw, target, audit, review)
        entries = [file_entry(safe(root,n),root) for n in ('handling/finance/handle_rent_conversion.py','handling/finance/handle_base_rate.py')]
    verify(root, entries)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='finrule-', dir=safe(root, 'storage/.runs')) as directory:
        temp = Path(directory); source = temp / (SOURCES[task]+'.json')
        download(raw, evidence['raw_file'], source)
        ref = file_entry(source, root)
        require(all(ref[k] == evidence['raw_file'][k] for k in ('sha256','bytes')), 'FINANCE_RULE_DOWNLOAD_HASH_MISMATCH')
        payload = json.loads(source.read_text(encoding='utf-8-sig'))
        normalized = checked_payload(task, payload, ref['sha256'])
        dest = temp/'result'; dest.mkdir()
        if task == BROKERAGE:
            # Reuse native isolated adapter, never mutate existing staging paths.
            work = temp/'data'; work.mkdir()
            for item in entries:
                path = safe(work,item['path']); path.parent.mkdir(parents=True,exist_ok=True); shutil.copyfile(safe(root,item['path']),path)
            verify(work,entries)
            law_path = work/'storage/raw/legal/brokerage_laws.json'; shutil.copyfile(source,law_path)
            require(file_entry(law_path,work)['sha256']==ref['sha256'],'FINANCE_RULE_COPY_MISMATCH')
            args=SimpleNamespace(laws=law_path,tables=work/table_ref['path'])
            native=work/'storage/.runs/native_update_artifacts'/task/run
            pinned=fl.inputs(work,task,args)
            require(fl.run(work,task,args,run,native)['status']==fl.STATUS,'BROKERAGE_REPLAY_FAILED')
            fl.validate(work,task,run,native,pinned)
            report=read_json(native/'report.json')
            for e in report['outputs']:
                path=safe(work,e['path']); copied=dest/path.name; shutil.copyfile(path,copied)
                require(all(file_entry(copied,root)[k]==e[k] for k in ('sha256','bytes')),'BROKERAGE_COPY_MISMATCH')
            detail={'rows':report['rows'],'legal_reference_status':'UNVERIFIED'}
        else:
            rate_ref=dependency['candidate_files'][0]; rate_path=temp/'base_rate_history.parquet'
            download(target,rate_ref,rate_path)
            rate_entry=file_entry(rate_path,root)
            require(all(rate_entry[k]==rate_ref[k] for k in ('sha256','bytes')),'FINANCE_RULE_RATE_DOWNLOAD_HASH_MISMATCH')
            detail=conversion_output(normalized,rate_path,ref['sha256'],dest)
            require(verify_rate(current,registry,raw,target,audit,review)==dependency,'FINANCE_RULE_RATE_CHANGED')
        require(verify_source(task,selected,current,registry,raw,audit)==evidence,'FINANCE_RULE_SOURCE_CHANGED_DURING_REPLAY')
        verify(root,entries)
        refs=[]
        for path in sorted(dest.iterdir()):
            entry=file_entry(path,root); entry['path']=(out/path.name).relative_to(root).as_posix(); refs.append(entry)
        result={'version':1,'status':'FINANCE_RULE_CANDIDATE_PENDING_REVIEW','task':task,'run_id':run,
                'source':evidence,'review':review,'dependency':dependency,'inputs':entries,'outputs':refs,**detail,
                'source_binding_verified':True,'reproducibility':'NOT_RUN','service_eligible':False,
                'checkpoint_advanced':False,'glue_invocations':0,'s3_written':False,'rds_written':False}
        write_json_atomic(dest/'report.json',result)
        require(not out.exists(),'FINANCE_RULE_OUTPUT_EXISTS'); dest.rename(out)
    return result


def main(argv=None):
    from data.common.manifest import read_json,new_run_id,write_json_atomic
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--baseline',required=True,type=Path); p.add_argument('--current',required=True,type=Path)
    p.add_argument('--reviews',type=Path,help='Exact private reviewed input pins; omit for offline plan')
    a=p.parse_args(argv); root=planner.DATA.resolve()
    config=read_json(root/'configs/update_dependencies.json'); baseline,current=map(read_json,(a.baseline,a.current))
    result=plan(config,baseline,current); run=new_run_id(); result['completed']={}
    path=root/'storage/.runs/finance_rule_update'/run/'plan.json'
    write_json_atomic(path,result)
    if a.reviews:
        from dotenv import load_dotenv
        from data.pipelines import run_local_backfill as local, run_processed_etl as etl, audit_raw_backfill as audit
        reviews=read_json(a.reviews)
        require(isinstance(reviews,dict) and set(reviews)<=set(SOURCES) and all(result['tasks'][t]['status']=='REVIEW_REQUIRED' for t in reviews),'FINANCE_RULE_REVIEW_SCOPE_INVALID')
        load_dotenv(root.parent/'.env',override=False); raw=local.storage_client(); registry=local.registry(); target=etl.processed_client(raw)
        for task,review in sorted(reviews.items()):
            result['completed'][task]=execute(root,task,result['tasks'][task],current,registry,raw,target,audit,review=review,run=run)
            write_json_atomic(path,result)
    for task,row in result['tasks'].items(): print(task,'|',row['status'])
    print('PROCESSED TASKS:',len(result['completed'])); print('REPORT:',path)
    print('GLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0\nSERVICE ELIGIBLE: False')
    return 0


if __name__=='__main__': raise SystemExit(main())
