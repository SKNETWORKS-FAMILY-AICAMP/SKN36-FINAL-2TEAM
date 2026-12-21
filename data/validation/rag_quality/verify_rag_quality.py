"""Read-only retrieval quality audit. No promotion, text export or embedding."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
import json
from pathlib import Path

DATA = Path(__file__).resolve().parents[2]
EXPECTED = {
    'finance_legal': 'base_rate_history.parquet legal_conversion_rules.jsonl brokerage_fee_rules.parquet',
    'legal_rag': 'law_records law_article_nodes law_supplemental_review law_hierarchy_links law_reference_links document_records document_quality_review legal_rag_corpus',
    'contract_risk': 'contract_clause_master contract_field_master contract_special_terms contract_clause_relations contract_risk_types contract_risk_rules contract_checklist contract_law_links contract_rule_evidence_review',
    'fraud_cases': 'precedent_master precedent_law_links precedent_reference_links prevention_case_master contract_case_links contract_precedent_links contract_rule_case_evidence fraud_case_documents',
    'policy_eligibility': 'policy_eligibility_rules',
}
EXPECTED = {k: {n if '.' in n else n + '.jsonl' for n in v.split()} for k, v in EXPECTED.items()}
CHECKS = ('file_integrity', 'pytest_status', 'reproducibility', 'lineage_integrity')
STATUS = {'SEARCH_CANDIDATE', 'CONTEXT_ONLY', 'REVIEW_REQUIRED', 'DUPLICATE_REFERENCE_ONLY', 'FUTURE_EXCLUDED'}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def record_key(name):
    return {'law_reference_links.jsonl': 'reference_id', 'law_hierarchy_links.jsonl': 'relation_id',
            'document_quality_review.jsonl': 'review_id'}.get(name, 'handled_record_id')


def index_rows(rows, key):
    result = {}
    for row in rows:
        value = row.get(key)
        require(isinstance(value, str) and bool(value.strip()), f'Missing/invalid {key}')
        require(value not in result, f'Duplicate {key}')
        result[value] = row
    return result


def nonempty_text(value):
    return isinstance(value, str) and bool(value.strip())


def classify(dataset, name, row, reference_date):
    # Never infer approval from a technical quality status.
    if dataset == 'fraud_cases':
        return 'EXCLUDED', 'RESTRICTED_PII_LICENSE_REVIEW'
    if dataset == 'finance_legal':
        return 'STRUCTURED_LOOKUP_ONLY', 'EXACT_NUMERIC_LOOKUP'
    if dataset == 'policy_eligibility':
        return 'STRUCTURED_LOOKUP_ONLY', 'OFFICIAL_CONDITIONS_BLOCKED'
    if dataset == 'contract_risk':
        return 'REVIEW_REQUIRED', 'CONTRACT_LEGAL_BASIS_UNVERIFIED'
    if name != 'legal_rag_corpus.jsonl':
        return 'CONTEXT_ONLY', 'ALREADY_REPRESENTED_IN_CORPUS_OR_RELATION'
    status = row['search_status']
    require(status in STATUS, 'Unknown search_status')
    effective = row.get('effective_from')
    if effective is not None:
        require(isinstance(effective, str), 'Invalid effective_from type')
        if date.fromisoformat(effective) > reference_date:
            return 'EXCLUDED', 'FUTURE_EFFECTIVE_DATE'
    if status in {'FUTURE_EXCLUDED', 'DUPLICATE_REFERENCE_ONLY'} or row.get('effective_status') == 'FUTURE':
        return 'EXCLUDED', status if status in {'FUTURE_EXCLUDED','DUPLICATE_REFERENCE_ONLY'} else 'FUTURE_EFFECTIVE_STATUS'
    if status == 'SEARCH_CANDIDATE':
        if not nonempty_text(row.get('search_text')) or not nonempty_text(row.get('original_text')):
            return 'REVIEW_REQUIRED', 'EMPTY_SEARCH_TEXT'
        return status, 'UPSTREAM_SEARCH_CANDIDATE_PENDING_APPROVAL'
    return status, 'UPSTREAM_' + status


def assert_blocked(dataset, name, row):
    if 'service_eligible' in row:
        require(row['service_eligible'] is False, 'Unexpected service eligibility')
    if dataset in {'fraud_cases', 'policy_eligibility'} or name == 'legal_rag_corpus.jsonl':
        require(row.get('service_eligible') is False, 'Missing service block')
    if dataset == 'policy_eligibility':
        require(row.get('decision_enabled') is False and row.get('official_basis_verified') is False
                and row.get('eligibility_result') == 'UNKNOWN', 'Unsafe policy rule')
    if dataset == 'fraud_cases':
        require(row.get('pii_review_status') == 'HUMAN_REVIEW_PENDING', 'Unexpected PII review state')
        if name == 'fraud_case_documents.jsonl':
            require(row.get('rag_target') is False and row.get('embedding_target') is False
                    and row.get('text') is None and row.get('retrieval_scope') == 'INTERNAL_REVIEW_ONLY', 'Unsafe fraud document')
    if dataset == 'contract_risk':
        for key in ('legal_basis_verified', 'automatic_decision_allowed'):
            if key in row:
                require(row[key] is False, 'Unexpected contract decision or authority')


def legal_refs(files):
    corpus = index_rows(files['legal_rag_corpus.jsonl'], 'handled_record_id')
    sources = [r for name in ('law_records', 'law_article_nodes', 'law_supplemental_review', 'document_records') for r in files[name + '.jsonl']]
    require(set(index_rows(sources, 'handled_record_id')) == set(corpus), 'Corpus/source ID coverage mismatch')
    refs = index_rows(files['law_reference_links.jsonl'], 'reference_id')
    for r in corpus.values():
        require(r.get('parent_id') is None or r['parent_id'] in corpus, 'Missing parent')
        require(set(r.get('ancestor_ids') or []) <= corpus.keys(), 'Missing ancestor')
        require(set(r.get('reference_candidate_ids') or []) <= refs.keys(), 'Missing reference ID')
    for r in refs.values():
        require(r['source_handled_record_id'] in corpus and set(r['candidate_record_ids']) <= corpus.keys(), 'Invalid law reference')
    return corpus


def contract_refs(files, corpus):
    # The contract module uses handled_record_id, relation_id, link_id or review_id.
    ids = {}
    for name, rows in files.items():
        for row in rows:
            rid = next((row[k] for k in ('handled_record_id','relation_id','link_id','review_id') if row.get(k)), None)
            require(isinstance(rid, str) and rid not in ids, 'Duplicate/missing contract ID')
            ids[rid] = row
    for row in ids.values():
        for key in ('source_record_ids','contract_source_candidate_ids','guidance_candidate_ids','law_link_ids','source_record_id','target_record_id','candidate_record_ids','law_candidate_ids'):
            values = row.get(key) or []
            values = [values] if isinstance(values, str) else values
            allowed = corpus if key in {'candidate_record_ids','law_candidate_ids'} else ids
            require(set(values) <= allowed.keys(), f'Unknown contract reference: {key}')
    return ids


def approval_check(rows, dataset, run, output_hashes):
    chosen = [a for a in rows if a.get('dataset_id') == dataset and a.get('run_id') == run]
    require(chosen, 'Missing run approval records')
    covered = set()
    for a in chosen:
        require(a.get('eligibility_status') == 'PENDING' and a.get('service_eligible') is False, 'Unexpected approval state')
        hashes = a['output_sha256']
        require(hashes and hashes.items() <= output_hashes.items(), 'Approval hash mismatch')
        covered.update(hashes)
    require({p for p in output_hashes if not p.endswith('/lineage.parquet')} <= covered, 'Approval output coverage incomplete')
    return len(chosen)


def audit(root, fraud_root, cfg):
    from data.common.manifest import read_json, file_entry
    from data.common.promotion import safe, verify, staging
    from data.common.validation import read_records
    from data.common.metadata import get_schema
    require(set(cfg['runs']) == set(EXPECTED), 'Unexpected dataset selection')
    reference_date = date.fromisoformat(cfg['reference_date'])
    evidence, datasets, all_rows = [], {}, {}
    candidates, excluded = [], []
    def remember(base, paths):
        entries = [file_entry(p, base) for p in paths]
        evidence.extend((base, e) for e in entries)
        return entries
    for ds in ('finance_legal','legal_rag','contract_risk','policy_eligibility','fraud_cases'):
        run=cfg['runs'][ds]
        base = fraud_root if ds == 'fraud_cases' else root
        folder = base / 'validation' / ds / 'handling' / 'runs' / run
        stage = staging(ds, run).as_posix()
        mp, rp, sp = (folder / n for n in ('manifest.json','validation_report.json','schema.json'))
        ap = folder.parent.parent / 'service_eligibility.json'
        m, r, schema, approvals = map(read_json, (mp,rp,sp,ap))
        remember(base, (mp,rp,sp,ap))
        require(all(x['dataset_id'] == ds and x['run_id'] == run for x in (m,r)), 'Run identity mismatch')
        require(r['status'] in {'PASS','WARNING'} and all(r.get(k) == 'PASS' for k in CHECKS), f'{ds}: upstream checks failed')
        require(r['service_eligibility'] == 'PENDING', 'Unexpected upstream service state')
        entries = m['outputs']
        hashes = {e['path']:e['sha256'] for e in entries}
        require(len(hashes) == len(entries) and all(str(Path(p).parent.as_posix()) == stage for p in hashes), 'Output path mismatch')
        require({Path(p).name for p in hashes} == EXPECTED[ds] | {'lineage.parquet'}, 'Unexpected output list')
        verify(base, entries)
        evidence.extend((base,e) for e in entries)
        # Verify the immutable inputs actually used by the handling run.
        verify(base, m['inputs'])
        evidence.extend((base,e) for e in m['inputs'])
        approval_count = approval_check(approvals['approvals'],ds,run,hashes)
        files, stats, keys = {}, {}, {}
        for e in entries:
            p = safe(base,e['path']); name = p.name
            require(schema['files'][name] == get_schema(p), f'{ds}/{name}: schema mismatch')
            rows = read_records(p)
            if name == 'lineage.parquet':
                lineage = rows
                continue
            require(rows, f'{ds}/{name}: empty output')
            key = record_key(name)
            if ds == 'contract_risk':
                key = next(k for k in ('handled_record_id','relation_id','link_id','review_id') if rows[0].get(k))
            ids = index_rows(rows,key); keys[name] = set(ids)
            files[name] = rows
            expected = (r.get('results',{}).get(name,{}).get('records') or r.get('outputs',{}).get(name,{}).get('records') or r.get('output_records',{}).get(Path(name).stem) or e.get('records'))
            if expected is not None:
                require(len(rows) == expected, f'{ds}/{name}: count mismatch')
            if name in r.get('results',{}):
                require(r['results'][name]['status'] == 'PASS', 'Failed upstream record validation')
            counts, reasons = Counter(), Counter()
            for rid,row in ids.items():
                assert_blocked(ds,name,row)
                category, reason = classify(ds,name,row,reference_date)
                counts[category]+=1; reasons[reason]+=1
                if ds != 'fraud_cases':
                    target = candidates if category == 'SEARCH_CANDIDATE' else excluded
                    target.append({'dataset_id':ds,'run_id':run,'file':name,'record_id':rid,'classification':category,'reason':reason,'service_eligible':False})
            stats[name] = {'records':len(rows),'classification':dict(counts),'reasons':dict(reasons),
                           'null_counts':{k:sum(x.get(k) is None for x in rows) for k in sorted(set().union(*(x.keys() for x in rows)))},
                           'blank_text_counts':{k:sum(isinstance(x.get(k),str) and not x[k].strip() for x in rows) for k in ('original_text','search_text','text','eligibility_text')}}
            if ds == 'fraud_cases':
                # Counts only: no restricted IDs, source text or paths in public audit outputs.
                excluded.append({'dataset_id':ds,'run_id':run,'file':name,'record_id':None,'records':len(rows),'classification':'EXCLUDED','reason':'RESTRICTED_PII_LICENSE_REVIEW','service_eligible':False})
        require(lineage, 'Missing lineage rows')
        if 'lineage_records' in r:
            require(len(lineage)==r['lineage_records'], 'Lineage count mismatch')
        if ds=='legal_rag':
            corpus_rows=files['legal_rag_corpus.jsonl']
            require(len(corpus_rows)==r['corpus_records'] and dict(Counter(x['search_status'] for x in corpus_rows))==r['search_status'], 'Corpus statistics mismatch')
        if ds=='contract_risk':
            require(sum(len(v) for v in files.values())==r['total_records'], 'Contract count mismatch')
        targets = set().union(*keys.values())
        covered = {x['handled_record_id'] for x in lineage}
        require(covered <= targets, 'Unknown lineage output ID')
        required = (keys['legal_rag_corpus.jsonl'] if ds == 'legal_rag' else
                    targets - keys['base_rate_history.parquet'] if ds == 'finance_legal' else targets)
        require(required <= covered, 'Incomplete lineage coverage')
        if ds in {'finance_legal','legal_rag'}:
            # These legacy lineage tables have no output_file column. Verify input IDs
            # against the exact, already hash-checked source snapshots.
            source_ids = {}
            allowed_inputs = {e['path'] for e in m['inputs']}
            def source_index(src):
                require(src in allowed_inputs, 'Unknown lineage source file')
                if src not in source_ids:
                    source_ids[src] = {x['record_id'] for x in read_records(safe(base,src))}
                return source_ids[src]
            for edge in lineage:
                require(edge['input_record_id'] in source_index(edge['input_file']), 'Missing legacy lineage input ID')
            if ds == 'finance_legal':
                rate_inputs = [p for p in allowed_inputs if Path(p).name == 'bok_base_rate_cleaned.parquet']
                require(len(rate_inputs)==1, 'Missing base rate source snapshot')
                rate_ids = source_index(rate_inputs[0])
                require(all(x.get('input_record_id') in rate_ids and x.get('source_version') for x in files['base_rate_history.parquet']), 'Missing base rate provenance')
        if ds in {'policy_eligibility','fraud_cases'}:
            by_path = {e['path'] for e in m['inputs']} | set(hashes)
            source_ids = {}
            for edge in lineage:
                src = edge['input_file']; out = edge['output_file']
                require(src in by_path and out in hashes and edge['handled_record_id'] in keys[Path(out).name], 'Invalid lineage edge path')
                if src not in source_ids:
                    source_ids[src] = {v for x in read_records(safe(base,src)) for k in ('record_id','handled_record_id') if (v:=x.get(k))}
                require(edge['input_record_id'] in source_ids[src], 'Missing lineage input ID')
        all_rows[ds] = files
        datasets[ds] = {'run_id':run,'status':'PASS','records':sum(len(v) for v in files.values()),'files':stats,'lineage_rows':len(lineage),'pending_approval_records':approval_count,'upstream_warnings':r.get('unresolved_warnings',[]),'blocked_dependencies':[k for k,v in r.items() if v=='BLOCKED']}
        if ds == 'fraud_cases':
            context = read_json(folder / 'run_context.json')
            summary = read_json(folder / 'fraud_cases_summary.json')
            repro = read_json(folder / 'reproducibility_check.json')
            remember(base,[folder / n for n in ('run_context.json','fraud_cases_summary.json','reproducibility_check.json')])
            require(all(context['upstream'][k]['run_id']==cfg['runs'][k] for k in ('legal_rag','contract_risk')), 'Fraud upstream mismatch')
            require(context['service_status']=='INTERNAL_REVIEW_ONLY_PENDING_PII_AND_LICENSE_REVIEW' and not summary['pii_residual_check']['confirmed_counts'], 'Restricted data review gate failed')
            require(repro['data_files']==repro['lineage']=='PASS','Fraud reproducibility failed')
            datasets[ds]['pii_name_candidates']=summary['pii_residual_check']['name_candidate_count']
            # Confirm the restricted copies are byte-identical to the current upstream runs.
            selected = [e for e in m['inputs'] if e['path'].startswith('storage/processed/.staging/') or e['path'].startswith('validation/contract_risk/') or e['path'].startswith('validation/legal_rag/')]
            public = {e['path']:e for b,e in evidence if b==root}
            require(selected and all(e['path'] in public and e['sha256']==public[e['path']]['sha256'] for e in selected), 'Restricted upstream copy mismatch')
        if ds == 'contract_risk':
            require(m['upstream_run_id']==cfg['runs']['legal_rag'], 'Contract upstream mismatch')
        if ds == 'policy_eligibility':
            require(r.get('official_condition_review')=='BLOCKED', 'Official review gate missing')
        print(ds, 'PASS', datasets[ds]['records'])
    corpus = legal_refs(all_rows['legal_rag'])
    contract_refs(all_rows['contract_risk'],corpus)
    # Validate file-specific edges in the contract lineage, including the law run.
    contract_dir = root / staging('contract_risk',cfg['runs']['contract_risk'])
    contract_files = all_rows['contract_risk']
    contract_keys = {name:{next(r[k] for k in ('handled_record_id','relation_id','link_id','review_id') if r.get(k)) for r in rows} for name,rows in contract_files.items()}
    legal_keys = {name:{r[record_key(name)] for r in rows} for name,rows in all_rows['legal_rag'].items()}
    for edge in read_records(contract_dir/'lineage.parquet'):
        require(edge['handled_record_id'] in contract_keys[edge['output_file']], 'Invalid contract lineage output')
        ds=edge['input_dataset_id']; name=edge['input_file']; sid=edge['input_record_id']
        if ds=='PROJECT_CONFIG':
            require(edge['relation_type']=='PROJECT_DEFINITION' and safe(root,name).is_file(), 'Invalid project definition')
        else:
            require(ds in {'legal_rag','contract_risk'} and edge['input_run_id']==cfg['runs'][ds], 'Invalid contract lineage run')
            require(sid in (legal_keys if ds=='legal_rag' else contract_keys)[name], 'Invalid contract lineage input')
    # Bind the prior official checks to the exact current law and contract runs.
    legal_run=cfg['runs']['legal_rag']; contract_run=cfg['runs']['contract_risk']
    dp=root/'validation/legal_rag/detail_verification/runs'/cfg['legal_detail_run']/'detail_verification_report.json'
    lp=root/'validation/contract_risk/relink_verification/runs'/cfg['contract_relink_run']/'relink_verification_report.json'
    d,l=read_json(dp),read_json(lp)
    remember(root,(dp,lp))
    require(d['source_run_id']==legal_run and d['reference_date']==cfg['reference_date'] and set(d['edition_counts'])=={'MATCH'}, 'Official detail evidence mismatch')
    require(all(set(v)=={'MATCH'} for v in d['detail_counts'].values()), 'Official detail incomplete')
    require(l['status']=='PASS' and l['new_legal_run_id']==legal_run and l['new_contract_run_id']==contract_run and l['detail_verification_run_id']==cfg['legal_detail_run'], 'Contract relink evidence mismatch')
    for doc in (d,l):
        verify(root,doc['outputs']); evidence.extend((root,e) for e in doc['outputs'])
    # The relink audit's historical config hash intentionally predates #112. Verify selected
    # run evidence, not mutable historical config or superseded legacy runs.
    current_paths={e['path']:e for b,e in evidence if b==root}
    for doc in (d,l):
        matched=[e for e in doc['inputs'] if e['path'] in current_paths]
        require(matched and all(e['sha256']==current_paths[e['path']]['sha256'] for e in matched), 'Official evidence hash mismatch')
    for b in (root,fraud_root):
        verify(b,[e for base,e in evidence if base==b])
    report={'status':'PASS_WITH_RESTRICTIONS','reference_date':cfg['reference_date'],'datasets':datasets,'legal_detail_run':cfg['legal_detail_run'],'contract_relink_run':cfg['contract_relink_run'],'search_candidate_count':len(candidates),'classification_counts':dict(Counter(x['classification'] for x in candidates)+Counter({k:sum(x.get('records',1) for x in excluded if x['classification']==k) for k in {x['classification'] for x in excluded}})),'service_eligible_count':0,'classification_scope':'All output data rows, excluding lineage; fraud exclusions aggregated','limitations':['Observed schema and prior official comparison evidence, not a new legal review','Financial base-rate rows use direct source IDs rather than separate lineage edges','Contract case_integration_status remains BLOCKED in its original report','Policy official_condition_review remains BLOCKED','Fraud PII/license restrictions remain; no restricted record IDs exported','No service approval, chunking, embeddings, DB load or retrieval performance test']}
    # Omit restricted input entries and paths; retain only aggregate audit evidence.
    return report,candidates,excluded,[e for b,e in evidence if b==root]


def main():
    import yaml
    from data.common.manifest import new_run_id, file_entry, write_manifest, write_json_atomic
    from data.handling.legal.fraud_cases_inputs import restricted_root, load_config
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fraud-root',default='C:/FHI_restricted/fraud_cases')
    args=parser.parse_args()
    root=DATA.resolve()
    config=root/'configs/rag_quality.yaml'
    cfg=yaml.safe_load(config.read_text(encoding='utf-8-sig'))
    fraud=restricted_root(args.fraud_root,load_config()['approved_restricted_roots'])
    from data.handling.restricted_storage import sync_problems
    require(not sync_problems(fraud), 'Restricted root must not be synchronized or shared')
    report,candidates,excluded,evidence=audit(root,fraud,cfg)
    run=new_run_id(); out=root/'validation/rag_quality/runs'/run
    out.mkdir(parents=True,exist_ok=False)
    for name,rows in [('retrieval_candidates.jsonl',candidates),('excluded_records.jsonl',excluded)]:
        (out/name).write_bytes(''.join(json.dumps(r,ensure_ascii=False,sort_keys=True,allow_nan=False)+'\n' for r in rows).encode('utf-8'))
    report['run_id']=run
    write_json_atomic(out/'rag_quality_report.json',report)
    write_manifest(out/'manifest.json',{'dataset_id':'rag_quality','run_id':run,'status':report['status'],'inputs':list({e['path']:e for e in [*evidence,file_entry(config,root),file_entry(Path(__file__).resolve(),root)]}.values()),'outputs':[file_entry(p,root) for p in sorted(out.iterdir())],'restricted_evidence':'Verified in place; file paths and IDs omitted','service_eligibility':'PENDING'})
    print('RUN ID:',run,'| STATUS:',report['status'])
    print('SEARCH CANDIDATES:',len(candidates),'| SERVICE ELIGIBLE: 0')
    print('OUTPUT:',out)


if __name__=='__main__':
    main()
