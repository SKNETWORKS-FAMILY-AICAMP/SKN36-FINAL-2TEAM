"""Monthly routing and explicit, review-pinned local execution. No cloud job starts.

Only fixed existing handlers are invoked. Local references stay on the operator
machine. A report is not approval, publication or a consumed raw checkpoint.
"""
from __future__ import annotations

import argparse
from pathlib import Path
from data.pipelines import plan_update_batch as planner, run_update_batch as direct

require = planner.require
CLOUD = {'base_rate_history', 'public_rental_notices', 'rental_law_snapshot',
         'rent_parcel_link', 'regional_rent', 'admin_dong_rent_stats'}
LOCAL = {
    'legal_conversion_rules': 'finance_rules', 'brokerage_fee_rules': 'finance_rules',
    'law_review_corpus': 'law_corpus', 'admin_region_master': 'region_housing',
    'admin_region_boundary': 'region_housing', 'navigation_building_link': 'region_housing',
    'building_composition_age': 'region_housing', 'amenity_dong_feature_quality': 'amenity_features',
    'transit_facility_features': 'transit_facility', 'crime_district_reference': 'file_reference',
    'admin_dong_features': 'regional_candidate', 'regional_recommendation_candidates': 'regional_candidate',
}
REFERENCE_ONLY = {'crime_city_reference', 'police_district_reference', 'safety_aggregate_features'}
ORDER = ('region_housing','finance_rules','law_corpus','file_reference','amenity_reference',
         'amenity_features','bus_reference','transit_facility','regional_candidate')
FIELDS = {
    'region_housing': {'binding'}, 'finance_rules': {'reviews'},
    'law_corpus': {'prior_run','manifest_sha','report_sha'},
    'file_reference': {'reviews','safety_reference_run'},
    'amenity_reference': {'previous_run','file_reviews','previous_source_runs'},
    'amenity_features': {'review'}, 'bus_reference': {'file_report','route_run','route_pin'},
    'transit_facility': {'file_report','bus_report','reference'}, 'regional_candidate': {'binding'},
}
SUCCESS = {
    'region_housing': {'LOCAL_CHAIN_PENDING_REVIEW','UNCHANGED_LOCAL_CHAIN'},
    'finance_rules': {'FINANCE_RULE_CANDIDATES_PENDING_REVIEW'},
    'law_corpus': {'LAW_CORPUS_LOCAL_CANDIDATE_PENDING_REVIEW'},
    'file_reference': {'FILE_PREPROCESSING_PENDING_HANDLING_REVIEW'},
    'amenity_reference': {'AMENITY_REFERENCE_UPDATED_PENDING_REVIEW'},
    'amenity_features': {'AMENITY_FEATURE_CANDIDATE_PENDING_REVIEW'},
    'bus_reference': {'BUS_REFERENCE_CANDIDATES_PENDING_REVIEW'},
    'transit_facility': {'OFFICIAL_FACILITY_REVALIDATED_PENDING_REVIEW'},
    'regional_candidate': {'REGIONAL_CANDIDATE_ASSEMBLED','NO_REGIONAL_TABLE_CHANGES','NO_REGIONAL_REPLACEMENTS'},
}
FOLDERS = {'file_reference':'file_source_update','bus_reference':'bus_reference_update'}


def routing(config, baseline, current, checkpoints):
    plan = direct.build(config,baseline,current,checkpoints)
    require(set(config['tasks']) == CLOUD | set(LOCAL) | REFERENCE_ONLY,'MONTHLY_ROUTE_GRAPH_CHANGED')
    rows = {}
    for task, row in plan['tasks'].items():
        if task in CLOUD:
            mode = 'SINGLE_GLUE_REVIEWED'
            handler = 'direct' if task in direct.bind.SPECS else 'law' if task=='rental_law_snapshot' else 'rtms'
        elif task in LOCAL:
            mode, handler = 'LOCAL_REVIEW_REQUIRED', LOCAL[task]
        else:
            mode, handler = 'REFERENCE_ONLY_NOT_FRESH_ETL', 'safety_snapshot'
        rows[task] = {'mode':mode,'handler':handler,'affected':task in plan['affected_tasks'], 'plan_status':row['status']}
    return {'version':1,'scope':'MONTHLY_ROUTING_NOT_COMPLETION','plan_sha256':planner.digest(plan),
            'tasks':rows,'blocked_sources':plan['unresolved_sources'], 'service_eligible':False,
            'glue_invocations':0,'rds_written':False}


def review_check(config, baseline, current, checkpoints, review, pin):
    require(isinstance(review,dict) and set(review)=={'version','baseline_sha256','current_sha256','checkpoint_sha256','reviewer','review_ref','steps'}
            and review['version']==1 and planner.digest(review)==pin, 'LOCAL_BATCH_REVIEW_PIN_REQUIRED')
    require((review['baseline_sha256'],review['current_sha256'],review['checkpoint_sha256'])==tuple(map(planner.digest,(baseline,current,checkpoints))), 'LOCAL_BATCH_OBSERVATION_CHANGED')
    require(all(isinstance(review[k],str) and 0<len(review[k].strip())<=n for k,n in (('reviewer',100),('review_ref',500))), 'LOCAL_BATCH_REVIEW_REQUIRED')
    steps=review['steps']; require(isinstance(steps,dict) and steps and set(steps)<=set(ORDER),'LOCAL_BATCH_STEP_INVALID')
    for k,spec in steps.items():
        require(isinstance(spec,dict) and set(spec)==FIELDS[k],'LOCAL_BATCH_PARAMETER_SET_INVALID')
        for key,parent in (('file_report','file_reference'),('bus_report','bus_reference')):
            if spec.get(key)=='THIS_BATCH':
                require(parent in steps and ORDER.index(parent)<ORDER.index(k),'LOCAL_BATCH_PARENT_NOT_SELECTED')
    # Store and medical packages are handled by the mixed amenity chain, not twice.
    if 'file_reference' in steps:
        require(isinstance(steps['file_reference']['reviews'],dict) and steps['file_reference']['reviews'] and set(steps['file_reference']['reviews'])<={'bus_stops','crime_stats'},'LOCAL_BATCH_FILE_SCOPE_INVALID')
        require('crime_stats' not in steps['file_reference']['reviews'] or bool(steps['file_reference']['safety_reference_run']), 'LOCAL_BATCH_CRIME_REFERENCE_REQUIRED')
    routing(config,baseline,current,checkpoints)
    return steps


def report_input(root, name, pin, completed):
    from data.common.manifest import read_json, file_entry
    from data.common.promotion import safe, token, verify
    if pin == 'THIS_BATCH':
        require(name in completed,'LOCAL_BATCH_PARENT_NOT_COMPLETED')
        pin = completed[name]['report']
    require(isinstance(pin,dict) and set(pin)=={'run_id','sha256'} and planner.SHA.fullmatch(pin['sha256']), 'LOCAL_BATCH_REPORT_PIN_INVALID')
    path=safe(root,f"storage/.runs/{FOLDERS[name]}/{token(pin['run_id'])}/report.json")
    entry=file_entry(path,root); require(entry['sha256']==pin['sha256'],'LOCAL_BATCH_PARENT_CHANGED')
    doc=read_json(path); verify(root,[entry]); return doc, pin


class Native:
    def __init__(self, root, config, baseline, current, registry, raw, target, audit, reviewer, review_ref):
        self.root=root; self.cfg=config; self.base=baseline; self.cur=current
        self.registry=registry; self.raw=raw; self.target=target; self.audit=audit
        self.reviewer=reviewer; self.review_ref=review_ref

    def run(self, step, spec, run, completed, save):
        root,cfg,b,c,reg,raw,target,audit=(self.root,self.cfg,self.base,self.cur,self.registry,self.raw,self.target,self.audit)
        actor,reason=self.reviewer,self.review_ref
        if step=='region_housing':
            from data.pipelines import run_region_housing_update as m
            binding=spec['binding']; decision=m.plan(cfg,b,c,binding['spec']['manual_tasks'])
            return m.execute(root,decision,binding,m.Native(root),reviewer=actor,review_ref=reason,save=save)
        if step=='finance_rules':
            from data.pipelines import run_finance_rule_update as m
            p=m.plan(cfg,b,c); reviews=spec['reviews']
            require(isinstance(reviews,dict) and reviews and set(reviews)<=set(m.SOURCES) and all(p['tasks'][t]['status']=='REVIEW_REQUIRED' for t in reviews),'LOCAL_BATCH_FINANCE_NOT_READY')
            results={}
            for task,doc in sorted(reviews.items()):
                result=m.execute(root,task,p['tasks'][task],c,reg,raw,target,audit,review=doc,run=run)
                require(result['status']=='FINANCE_RULE_CANDIDATE_PENDING_REVIEW' and result['service_eligible'] is False,'LOCAL_BATCH_FINANCE_FAILED')
                results[task]=result;save({'completed':results})
            return {'status':'FINANCE_RULE_CANDIDATES_PENDING_REVIEW','completed':results,'service_eligible':False}
        if step=='law_corpus':
            from data.pipelines import run_law_corpus_update as m
            return m.execute(root,cfg,b,c,reg,raw,audit,**spec,reviewer=actor,review_ref=reason,run=run)
        if step=='file_reference':
            from data.pipelines import run_file_source_update as m
            result=m.execute(root,cfg,b,c,reg,raw,audit,**spec,run=run,save=save)
            require(set(result.get('completed',{}))==set(spec['reviews']),'LOCAL_BATCH_FILE_PROCESSING_INCOMPLETE')
            if 'crime_stats' in spec['reviews']:
                require(result['completed']['crime_stats'].get('handling',{}).get('status')=='CRIME_DISTRICT_REFERENCE_PENDING_REVIEW','LOCAL_BATCH_CRIME_HANDLING_INCOMPLETE')
            return result
        if step=='amenity_reference':
            from data.pipelines import run_culture_source_update as m
            return m.execute(root,cfg,b,c,reg,raw,audit,**spec,reviewer=actor,review_ref=reason,run=run,save=save)
        if step=='amenity_features':
            from data.pipelines import run_amenity_feature_update as m
            return m.run(root,spec['review'],run,execute=True)
        if step=='bus_reference':
            from data.pipelines import run_bus_reference_update as m
            f,_=report_input(root,'file_reference',spec['file_report'],completed)
            return m.execute(root,cfg,b,c,f,route_run=spec['route_run'],route_pin=spec['route_pin'],reviewed_by=actor,review_ref=reason,run=run,registry=reg,raw=raw,audit=audit)
        if step=='transit_facility':
            from data.pipelines import run_transit_facility_update as m
            f,_=report_input(root,'file_reference',spec['file_report'],completed)
            _,bp=report_input(root,'bus_reference',spec['bus_report'],completed)
            return m.execute(root,cfg,b,c,f,bus_run=bp['run_id'],bus_pin=bp['sha256'],reference=spec['reference'],run=run,registry=reg,raw=raw,audit=audit)
        if step=='regional_candidate':
            from data.pipelines import run_regional_candidate_update as m
            return m.compose(root,spec['binding'],run,execute=True)
        raise ValueError('LOCAL_BATCH_STEP_INVALID')


def execute(config, baseline, current, checkpoints, review, pin, *, native, new_id, save, save_step):
    steps=review_check(config,baseline,current,checkpoints,review,pin)
    report={'version':1,'scope':'REVIEWED_LOCAL_BATCH_NOT_SERVICE_RELEASE','status':'RUNNING','review_sha256':pin,
            'steps':{},'service_eligible':False,'s3_written':False,'rds_written':False,'glue_invocations':0,
            'global_checkpoint_advanced':False}
    save(report)
    try:
        for step in ORDER:
            if step not in steps:continue
            run=new_id(); report['steps'][step]={'run_id':run,'status':'RUNNING'};save(report)
            doc=native.run(step,steps[step],run,report['steps'],lambda d:save_step(step,run,d,False))
            require(doc.get('status') in SUCCESS[step] and doc.get('service_eligible') is False
                    and doc.get('s3_written',False) is False and doc.get('rds_written',False) is False
                    and doc.get('glue_invocations',0)==0,'LOCAL_BATCH_STAGE_NOT_VALIDATED')
            receipt=save_step(step,run,doc,True)
            report['steps'][step]={'run_id':run,'status':doc['status'],'report':receipt}
            save(report)
        report['status']='LOCAL_BATCH_COMPLETED_PENDING_REVIEW'
    except Exception as exc:
        report.update(status='LOCAL_BATCH_BLOCKED_REVIEW_REQUIRED',error_type=type(exc).__name__)
        save(report);raise
    save(report);return report


def main(argv=None):
    from data.common.manifest import new_run_id,read_json,write_json_atomic,file_entry
    p=argparse.ArgumentParser(description=__doc__)
    for n in ('baseline','current','checkpoints'):p.add_argument('--'+n,type=Path,required=True)
    p.add_argument('--review',type=Path);p.add_argument('--review-sha256');p.add_argument('--execute-local',action='store_true')
    a=p.parse_args(argv);root=planner.DATA.resolve();config=read_json(root/'configs/update_dependencies.json');b,c,cp=map(read_json,(a.baseline,a.current,a.checkpoints))
    route=routing(config,b,c,cp)
    if not a.execute_local:
        require(not (a.review or a.review_sha256),'LOCAL_BATCH_EXECUTE_FLAG_REQUIRED')
        for t,r in route['tasks'].items():print(t,'|',r['mode'],'|',r['plan_status'])
        print('ROUTING ONLY: NO PROCESSORS EXECUTED')
    else:
        require(a.review and a.review_sha256,'LOCAL_BATCH_REVIEW_PIN_REQUIRED')
        doc=read_json(a.review);review_check(config,b,c,cp,doc,a.review_sha256)
        from dotenv import load_dotenv
        from data.pipelines import run_local_backfill as local,run_processed_etl as etl,audit_raw_backfill as audit
        from data.pipelines.update_batch_lock import batch_lock
        from data.common.promotion import safe
        load_dotenv(root.parent/'.env',override=False);raw=local.storage_client();target=etl.processed_client(raw)
        out=safe(root,f'storage/.runs/reviewed_local_batch/{new_run_id()}');out.mkdir(parents=True,exist_ok=False)
        native=Native(root,config,b,c,local.registry(),raw,target,audit,doc['reviewer'],doc['review_ref'])
        def save_step(step,run,result,final):
            # Only existing native report locations are used as inter-step inputs.
            path=out/(step+'.json');write_json_atomic(path,result)
            if final and step in FOLDERS:
                native_path=safe(root,f'storage/.runs/{FOLDERS[step]}/{run}/report.json')
                if step=='file_reference':
                    require(not native_path.exists(),'LOCAL_BATCH_NATIVE_REPORT_EXISTS')
                    write_json_atomic(native_path,result)
                require(read_json(native_path)==result,'LOCAL_BATCH_NATIVE_REPORT_MISMATCH')
                return {'run_id':run,'sha256':file_entry(native_path,root)['sha256']}
            return file_entry(path,root)
        with batch_lock(out.parent):
            result=execute(config,b,c,cp,doc,a.review_sha256,native=native,new_id=new_run_id,
                save=lambda d:write_json_atomic(out/'report.json',d),save_step=save_step)
        print('LOCAL BATCH:',result['status']);print('REPORT:',out/'report.json')
    print('GLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0\nSERVICE ELIGIBLE: False');return 0


if __name__=='__main__':raise SystemExit(main())
