"""Fresh rental-law source -> local RAG review corpus, reusing pinned documents.
No embedding, cloud writes, approval, legal decision or checkpoint advancement.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date
import json
from pathlib import Path
import shutil
import tempfile

from data.pipelines import plan_update_batch as planner, run_law_source_replay as replay
from data.pipelines import finance_legal_local_adapters as fl

require = planner.require
TASK = 'law_review_corpus'
DOC_SOURCES = {'prevention_official_pdfs', 'rental_documents', 'rental_guidelines', 'standard_contracts'}
SUPPLEMENT_SOURCES = {'brokerage_laws', 'legal_conversion_articles'}
REFERENCES = DOC_SOURCES | SUPPLEMENT_SOURCES
SUPPLEMENT_FILES = {'brokerage_laws_cleaned.jsonl', 'legal_conversion_articles_cleaned.jsonl'}
LAW_FILES = {'law_records.jsonl', 'law_article_nodes.jsonl'}
RECORD_FILES = LAW_FILES | {'law_supplemental_review.jsonl', 'document_records.jsonl'}
OUTPUTS = RECORD_FILES | {'law_hierarchy_links.jsonl', 'law_reference_links.jsonl',
                          'document_quality_review.jsonl', 'legal_rag_corpus.jsonl'}
HANDLERS = ('handle_law_duplicates', 'handle_law_hierarchy', 'handle_law_references',
            'handle_document_quality', 'build_rag_corpus')
CODE = {'handling/legal/common.py', 'common/validation.py', 'common/manifest.py',
        'common/redaction.py', *(f'handling/legal/{n}.py' for n in HANDLERS)}
STATUSES = {'SEARCH_CANDIDATE','CONTEXT_ONLY','REVIEW_REQUIRED','DUPLICATE_REFERENCE_ONLY','FUTURE_EXCLUDED'}


def plan(config, baseline, current):
    require(set(config['tasks'][TASK]) == {'rental_law_snapshot', *(f'raw:{n}' for n in DOC_SOURCES)},
            'RAG_GRAPH_CHANGED')
    impact = planner.plan(config, baseline, current)
    require(REFERENCES <= current['sources'].keys(), 'RAG_REFERENCE_SOURCE_SCOPE_CHANGED')
    changed = sorted(REFERENCES & impact['changed_sources'].keys())
    unmonitored = {k:v for k,v in impact['blocked_sources'].items() if k in REFERENCES}
    choice = replay.select(config, baseline, current)
    status = ('REFERENCE_REBUILD_REQUIRED' if changed else
              'LAW_SOURCE_BLOCKED' if choice['status'] == 'BLOCKED' else
              'UNCHANGED_IN_OBSERVED_SCOPE' if choice['status'] == 'NO_OBSERVED_CHANGE' else
              'REVIEWED_REFERENCE_REQUIRED')
    return {'status':status, 'law_selection':choice, 'changed_references':changed,
            'unmonitored_references':unmonitored, 'baseline_sha256':planner.digest(baseline),
            'current_sha256':planner.digest(current), 'service_eligible':False}


def read_rows(path):
    with Path(path).open(encoding='utf-8-sig') as f:
        rows = [json.loads(line) for line in f if line.strip()]
    require(all(isinstance(r,dict) for r in rows), 'RAG_INVALID_ROW')
    return rows


def index(rows, key):
    out = {}
    for r in rows:
        rid = r.get(key)
        require(isinstance(rid,str) and rid.strip() and rid not in out, 'RAG_INVALID_OR_DUPLICATE_ID')
        out[rid] = r
    return out


def verify_corpus(tables, reference_date):
    """Reconcile all record/link keys, statuses and conservative retrieval gates."""
    require(set(tables) == OUTPUTS, 'RAG_OUTPUT_SET_MISMATCH')
    records = index([r for n in sorted(RECORD_FILES) for r in tables[n]], 'handled_record_id')
    corpus = index(tables['legal_rag_corpus.jsonl'], 'handled_record_id')
    require(records and set(records) == set(corpus), 'RAG_CORPUS_COVERAGE_MISMATCH')
    require(all(tables[n] for n in RECORD_FILES), 'RAG_INPUT_RECORDS_EMPTY')
    refs = index(tables['law_reference_links.jsonl'], 'reference_id')
    hierarchy = index(tables['law_hierarchy_links.jsonl'], 'handled_record_id')
    quality = index(tables['document_quality_review.jsonl'], 'handled_record_id')
    law_ids = set(index(tables['law_records.jsonl'],'handled_record_id'))
    node_ids = set(index(tables['law_article_nodes.jsonl'],'handled_record_id'))
    doc_ids = set(index(tables['document_records.jsonl'],'handled_record_id'))
    require(set(hierarchy) == law_ids and set(quality) == doc_ids, 'RAG_RELATION_COVERAGE_MISMATCH')
    index(tables['law_hierarchy_links.jsonl'],'relation_id'); index(tables['document_quality_review.jsonl'],'review_id')
    refs_by_source = defaultdict(set)
    for r in refs.values():
        refs_by_source[r["source_handled_record_id"]].add(r["reference_id"])
        require(r['source_handled_record_id'] in law_ids | node_ids and
                set(r['candidate_record_ids']) <= law_ids and r.get('reference_verified') is False and
                r.get('service_eligible') is False, 'RAG_REFERENCE_MISMATCH')
    for r in hierarchy.values():
        require((r.get('parent_id') is None or r['parent_id'] in law_ids) and
                set(r.get('ancestor_ids',[])) <= law_ids, 'RAG_HIERARCHY_MISMATCH')
    for r in quality.values():
        require(r.get('service_eligible') is False and r.get('legal_authority_verified') is False,
                'RAG_DOCUMENT_QUALITY_UNSAFE')
    for r in records.values():
        require(r.get('service_eligible',False) is False, 'RAG_SOURCE_SERVICE_ENABLED')
    counts = Counter()
    for rid,r in corpus.items():
        require(r.get('service_eligible') is False and r.get('legal_authority_verified') is False and
                r.get('search_status') in STATUSES, 'RAG_UNSAFE_CORPUS')
        parent = r.get('parent_id')
        require((parent is None or parent in corpus and parent != rid) and
                set(r.get('ancestor_ids') or []) <= corpus.keys() and rid not in (r.get('ancestor_ids') or []) and
                set(r.get('reference_candidate_ids') or []) == refs_by_source[rid], 'RAG_DANGLING_REFERENCE')
        if rid in hierarchy:
            require(parent == hierarchy[rid].get('parent_id') and
                    (r.get('ancestor_ids') or []) == hierarchy[rid].get('ancestor_ids',[]), 'RAG_CORPUS_HIERARCHY_MISMATCH')
        visited = {rid}
        while parent is not None:
            require(parent in corpus and parent not in visited,'RAG_PARENT_CYCLE_OR_MISSING')
            visited.add(parent); parent = corpus[parent].get('parent_id')
        if rid in quality:
            require(r['search_status'] == quality[rid]['search_status'], 'RAG_DOCUMENT_STATUS_MISMATCH')
        # Candidate retrieval list is stricter than the corpus; future/duplicate/empty rows remain excluded.
        effective = r.get('effective_from')
        future = bool(effective and date.fromisoformat(effective) > reference_date) or r.get('effective_status') == 'FUTURE'
        if r['search_status'] == 'SEARCH_CANDIDATE' and not future and r.get('duplicate_status') != 'EXACT_DUPLICATE' and all(
                isinstance(r.get(k),str) and r[k].strip() for k in ('original_text','search_text')):
            counts['search_candidates_pending_approval'] += 1
        counts[r['search_status']] += 1
    return dict(counts)


def reference_inputs(root, run, manifest_sha, report_sha):
    from data.common.manifest import file_entry, read_json
    from data.common.promotion import safe, verify, token
    token(run)
    folder = safe(root, f'validation/legal_rag/handling/runs/{run}')
    mp, rp = folder/'manifest.json', folder/'validation_report.json'
    control = [file_entry(p,root) for p in (mp,rp)]
    require([e['sha256'] for e in control] == [manifest_sha, report_sha], 'RAG_REFERENCE_CONTROL_HASH_MISMATCH')
    manifest, report = map(read_json,(mp,rp))
    require(all(d.get('dataset_id')=='legal_rag' and d.get('run_id')==run for d in (manifest,report)) and
            report.get('status') in ('PASS','WARNING') and report.get('service_eligibility')=='PENDING' and
            all(report.get(k)=='PASS' for k in ('file_integrity','pytest_status','reproducibility','lineage_integrity')),
            'RAG_REFERENCE_RUN_NOT_VERIFIED')
    prior_dir = f'storage/processed/.staging/legal_rag/runs/{run}'
    docs = [e for e in manifest['outputs'] if e['path']==prior_dir+'/document_records.jsonl']
    require(len(docs)==1, 'RAG_REFERENCE_DOCUMENT_MASTER_REQUIRED')
    # Match only explicit, prior manifest-bound local supplemental inputs, never latest glob.
    supplements = [e for e in manifest['inputs'] if Path(e['path']).name in SUPPLEMENT_FILES]
    require(len(supplements)==len(SUPPLEMENT_FILES) and {Path(e['path']).name for e in supplements}==SUPPLEMENT_FILES and
            all(e['path'].startswith('storage/interim/legal/') for e in supplements), 'RAG_REFERENCE_SUPPLEMENT_SET_MISMATCH')
    entries = control+docs+supplements
    require(len({e['path'] for e in entries})==len(entries), 'RAG_DUPLICATE_EVIDENCE')
    verify(root,entries)
    return entries, docs[0], supplements


def execute(root, config, baseline, current, registry, raw, audit, *, prior_run, manifest_sha,
            report_sha, reviewer, review_ref, run):
    from data.common.manifest import file_entry, write_json_atomic
    from data.common.promotion import safe, verify, token
    require(all(isinstance(v,str) and 0<len(v.strip())<=500 for v in (reviewer,review_ref)), 'RAG_REFERENCE_REVIEW_REQUIRED')
    choice = plan(config,baseline,current)
    require(choice['status']=='REVIEWED_REFERENCE_REQUIRED', 'RAG_NOT_READY')
    entries, docs, supplements = reference_inputs(root,prior_run,manifest_sha,report_sha)
    code = [file_entry(safe(root,n),root) for n in sorted(CODE)]
    out = safe(root,f'storage/.runs/law_corpus_update/{token(run)}')
    require(not out.exists(), 'RAG_OUTPUT_EXISTS')
    # Fresh raw source verification and native law handler are reused, not a stale corpus.
    law_folder = safe(root,f'storage/.runs/law_source_replay/{run}')
    law = replay.execute(root,law_folder,run,choice['law_selection'],current,registry,raw,audit)
    require(law['status']=='SOURCE_BOUND_LOCAL_REPLAY_PENDING_REVIEW' and law['source_binding_verified'] is True and
            law['service_eligible'] is False and law['selection']==choice['law_selection'] and
            {e['path'] for e in law['outputs']}=={f'storage/.runs/law_source_replay/{run}/{n}' for n in LAW_FILES},
            'RAG_FRESH_LAW_REPLAY_REQUIRED')
    entries += [file_entry(law_folder/'report.json',root),*law['outputs'],*code]
    verify(root,entries)
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='rag-',dir=out.parent) as temp:
        work = Path(temp)/'repo'; data=work/'data'; interim=data/'storage/interim/legal'; stage=data/'storage/processed/.staging/legal_rag/runs'/run
        stage.mkdir(parents=True); interim.mkdir(parents=True)
        for e in code:
            p=data/e['path'];p.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(root/e['path'],p)
        for e in law['outputs']+[docs]+supplements:
            name=Path(e['path']).name
            target=(interim if name in SUPPLEMENT_FILES else stage)/name
            shutil.copyfile(safe(root,e['path']),target)
            require(file_entry(target,data)['sha256']==e['sha256'], 'RAG_INPUT_COPY_MISMATCH')
        for n in HANDLERS:
            fl.invoke(work,'data.handling.legal.'+n,run)
        require({p.name for p in stage.iterdir()}==OUTPUTS, 'RAG_NATIVE_OUTPUT_SET_MISMATCH')
        tables={n:read_rows(stage/n) for n in sorted(OUTPUTS)}
        stats=verify_corpus(tables,date.fromisoformat(law['source']['reference_date']))
        # Reconcile exact direct lineage. Original raw law lineage remains in the source replay;
        # document and supplemental origin remains in the pinned prior native manifest.
        links=[]; source_map={Path(e['path']).name:e for e in law['outputs']+[docs]+supplements}
        for name in sorted(RECORD_FILES):
            if name!='law_supplemental_review.jsonl':
                require(tables[name]==read_rows(safe(root,source_map[name]['path'])), 'RAG_PINNED_RECORDS_CHANGED')
                for row in tables[name]:
                    links.append({'handled_record_id':row['handled_record_id'],'input_record_id':row['handled_record_id'],
                                  'input':source_map[name]})
            else:
                source_rows={}
                for n in SUPPLEMENT_FILES:
                    e=source_map[n]
                    for k,row in index(read_rows(safe(root,e['path'])),'record_id').items():
                        key=(row['source_dataset_id'],k)
                        require(key not in source_rows,'RAG_SUPPLEMENT_ID_DUPLICATE')
                        source_rows[key]=(row,e)
                seen=set()
                for row in tables[name]:
                    k=(row['source_dataset_id'],row['input_record_id']); require(k in source_rows and k not in seen,'RAG_SUPPLEMENT_LINEAGE_MISMATCH')
                    old,e=source_rows[k]; require(all(row.get(f)==v for f,v in old.items()),'RAG_SUPPLEMENT_SOURCE_MUTATED')
                    seen.add(k);links.append({'handled_record_id':row['handled_record_id'],'input_record_id':k[1],'input':e})
                require(seen==set(source_rows),'RAG_SUPPLEMENT_LINEAGE_INCOMPLETE')
        require(len(links)==len(tables['legal_rag_corpus.jsonl']) and
                set(index(links,'handled_record_id'))==set(index(tables['legal_rag_corpus.jsonl'],'handled_record_id')),
                'RAG_LINEAGE_COVERAGE_MISMATCH')
        (stage/'candidate_lineage.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False,sort_keys=True)+'\n' for r in sorted(links,key=lambda x:x['handled_record_id'])),encoding='utf-8')
        require(replay.verify_source(choice['law_selection'],current,registry,raw,audit)==law['source'],'RAG_LAW_SOURCE_CHANGED')
        verify(root,entries)
        result=Path(temp)/'result'; result.mkdir(); outputs=[]
        for name in sorted(OUTPUTS|{'candidate_lineage.jsonl'}):
            shutil.copyfile(stage/name,result/name)
            require(file_entry(stage/name,stage)['sha256']==file_entry(result/name,result)['sha256'],'RAG_OUTPUT_COPY_MISMATCH')
            e=file_entry(result/name,root);e['path']=(out/name).relative_to(root).as_posix();outputs.append(e)
        doc={'status':'LAW_CORPUS_LOCAL_CANDIDATE_PENDING_REVIEW','run_id':run,'task':TASK,'plan':choice,
             'reference_date':law['source']['reference_date'],'law_source':law['source'],'prior_legal_run':prior_run,
             'reference_review':{'reviewer':reviewer,'review_ref':review_ref},'inputs':entries,'outputs':outputs,
             'rows':{n:len(v) for n,v in tables.items()},'search_status':stats,'lineage_rows':len(links),
             'documents_reused':True,'supplements_reused':True,'reference_freshness_verified':False,
             'reproducibility':'NOT_RUN','service_eligible':False,'embedding_written':False,'s3_written':False,
             'checkpoint_advanced':False,'glue_invocations':0,'rds_written':False}
        write_json_atomic(result/'report.json',doc);verify(root,entries);result.rename(out)
    return doc


def main(argv=None):
    from data.common.manifest import read_json,new_run_id
    p=argparse.ArgumentParser(description=__doc__)
    for n in ('baseline','current'):p.add_argument('--'+n,type=Path,required=True)
    p.add_argument('--execute-local',action='store_true')
    for n in ('prior-run','manifest-sha256','report-sha256','reviewed-by','review-ref'):p.add_argument('--'+n)
    a=p.parse_args(argv); root=planner.DATA.resolve(); cfg=read_json(root/'configs/update_dependencies.json')
    base,cur=map(read_json,(a.baseline,a.current)); decision=plan(cfg,base,cur)
    print('LAW CORPUS:',decision['status']);print('CHANGED REFERENCES:',decision['changed_references']);print('UNMONITORED REFERENCES:',sorted(decision['unmonitored_references']))
    if a.execute_local and decision['status']=='REVIEWED_REFERENCE_REQUIRED':
        if not all((a.prior_run,a.manifest_sha256,a.report_sha256,a.reviewed_by,a.review_ref)):p.error('Pinned prior native run and explicit reference review required')
        from dotenv import load_dotenv
        from data.pipelines import run_local_backfill as local,audit_raw_backfill as audit
        load_dotenv(root.parent/'.env',override=False);run=new_run_id()
        doc=execute(root,cfg,base,cur,local.registry(),local.storage_client(),audit,prior_run=a.prior_run,
                    manifest_sha=a.manifest_sha256,report_sha=a.report_sha256,reviewer=a.reviewed_by,review_ref=a.review_ref,run=run)
        print('LAW CORPUS:',doc['status']);print('REPORT:',root/'storage/.runs/law_corpus_update'/run/'report.json')
    print('GLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0\nSERVICE ELIGIBLE: False')
    return int(a.execute_local and decision['status'] in ('REFERENCE_REBUILD_REQUIRED','LAW_SOURCE_BLOCKED'))


if __name__=='__main__':raise SystemExit(main())
