"""Incremental local region/building chain using the native #79/#81/#82 handlers.

Manual input editions must be independently reviewed. This is not a cloud raw
source binding, storage permission, or service approval. No S3, Glue or DB calls.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path
from types import SimpleNamespace

from data.pipelines import plan_update_batch as planner

MASTER = 'admin_region_master'
BOUNDARY = 'admin_region_boundary'
NAV = 'navigation_building_link'
HOUSING = 'building_composition_age'
ORDER = (MASTER, BOUNDARY, NAV, HOUSING)
DIRECT = ORDER[:3]
DATASETS = {MASTER:'region_master', BOUNDARY:'region_master', NAV:'navigation_building_link'}
PARAMS = {MASTER:{'admin','legal','navigation'}, BOUNDARY:{'sgis','official_mapping','official_source','admin_boundaries'},
          NAV:{'navigation','basic','title'}}
SCOPE = 'REVIEWED_LOCAL_REGION_HOUSING_CHAIN_NOT_CLOUD_RELEASE'
require = planner.require


def plan(config, baseline, current, manual=()):
    impact = planner.plan(config, baseline, current)
    require(isinstance(manual,(list,tuple)) and len(set(manual))==len(manual) and set(manual)<=set(DIRECT), 'INVALID_MANUAL_TASKS')
    selected = set(impact['affected_tasks']) & set(ORDER) | set(manual)
    for task in ORDER:
        if selected.intersection(config['tasks'][task]):
            selected.add(task)
    direct_changed = {task: sorted(d[4:] for d in config['tasks'][task] if d.startswith('raw:') and d[4:] in impact['changed_sources']) for task in ORDER}
    blocked = {name: status for name,status in impact['blocked_sources'].items()
               if any('raw:'+name in config['tasks'][t] for t in ORDER)}
    unsupported = sorted(set(impact['changed_sources']) & {'building_private_common_area'})
    return {'scope':SCOPE,'baseline_sha256':planner.digest(baseline),'current_sha256':planner.digest(current),
            'graph_sha256':planner.digest(config),'selected':[t for t in ORDER if t in selected],
            'manual_tasks':sorted(manual),'direct_changes':direct_changed,'unobserved_sources':blocked,
            'unsupported_changes':unsupported,'service_eligible':False,'cloud_source_binding_verified':False,
            's3_written':False,'rds_written':False,'glue_invocations':0,'checkpoint_advanced':False}


def spec_check(spec):
    require(isinstance(spec,dict) and set(spec)=={'parameters','prior','manual_tasks'}, 'INVALID_CHAIN_SPEC')
    require(set(spec['parameters'])==set(DIRECT) and all(set(spec['parameters'][t])==PARAMS[t] for t in DIRECT), 'INVALID_CHAIN_PARAMETERS')
    require(set(spec['prior'])=={*ORDER,'housing_first'},'INVALID_PRIOR_RUN_SET')
    require(len(set(spec['prior'].values()))==5 and all(isinstance(v,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,150}',v) for v in spec['prior'].values()),'INVALID_PRIOR_RUN_ID')


def params_for(task, spec, runs):
    if task==HOUSING:
        return {'navigation_run':runs[NAV],'region_run':runs[MASTER],'sgis_run':runs[BOUNDARY]}
    params = dict(spec['parameters'][task])
    if task==BOUNDARY:
        params['admin_master']=f'storage/processed/.staging/region_master/runs/{runs[MASTER]}/admin_region_master.parquet'
    if task==NAV:
        params['region_master_run']=runs[MASTER]
    return params


def merge_entries(*groups):
    result={}
    for group in groups:
        for e in group:
            require(set(e)=={'path','sha256','bytes'} and isinstance(e['path'],str) and bool(e['path'])
                    and isinstance(e['sha256'],str) and planner.SHA.fullmatch(e['sha256'])
                    and type(e['bytes']) is int and e['bytes']>=0
                    and not any(x in e['path'].casefold() for x in planner.EXCLUDED), 'INVALID_CHAIN_EVIDENCE')
            require(e['path'] not in result or result[e['path']]==e,'CONFLICTING_CHAIN_EVIDENCE')
            result[e['path']]=e
    return [result[k] for k in sorted(result)]


def require_subset(entries, allowed):
    index={e['path']:e for e in allowed}
    require(all(index.get(e['path'])==e for e in entries),'UNREVIEWED_CHAIN_INPUT')


def change_action(task, decision, before, after):
    changed = before != after
    selected = task in decision['selected']
    direct = bool(decision['direct_changes'][task]) or task in decision['manual_tasks']
    require(not changed or selected,'UNREVIEWED_LOCAL_INPUT_CHANGE')
    require(not direct or changed,'CHANGED_SOURCE_REQUIRES_NEW_LOCAL_INPUT')
    return 'RUN' if changed else 'REUSE'


class Native:
    def __init__(self, root):
        from data.pipelines import native_update_adapters as adapter
        from data.common import manifest, promotion
        self.root=root; self.adapter=adapter; self.manifest=manifest; self.promotion=promotion

    def implementation(self):
        paths=[Path(__file__).resolve(), self.root/'pipelines/native_update_adapters.py']
        for folder in ('handling/region','handling/housing','common'):
            paths.extend(sorted((self.root/folder).glob('*.py')))
        return merge_entries([self.manifest.file_entry(p,self.root) for p in paths])

    def inputs(self,task,params):
        values=self.adapter.normalize(self.root,task,params)
        return self.adapter.native_inputs(self.root,task,SimpleNamespace(**values))

    def inspect(self,task,run,*,expected=None):
        root=self.root; m=self.manifest; p=self.promotion
        p.token(run)
        if task==HOUSING:
            path=p.safe(root,f'validation/{HOUSING}/preview/runs/{run}/preview_report.json')
            doc=m.read_json(path); entries=merge_entries(doc['inputs']); outputs=doc['outputs']; controls=[m.file_entry(path,root)]
        else:
            folder=p.safe(root,f'validation/{DATASETS[task]}/handling/runs/{run}')
            path=folder/'manifest.json'; doc=m.read_json(path); entries=merge_entries(doc['inputs']); outputs=doc['outputs']
            controls=[m.file_entry(folder/n,root) for n in ('manifest.json','schema.json','validation_report.json')]
        if expected is not None:
            require(entries==expected,'NATIVE_CHAIN_INPUT_MISMATCH')
        checked=self.adapter.validate_output(root,task,run,entries)
        require(checked['service_eligible'] is False,'UNEXPECTED_NATIVE_APPROVAL')
        if task!=HOUSING:
            require(checked['reproducibility']=='PASS','NATIVE_REPEAT_REQUIRED')
        evidence=merge_entries(controls,outputs)
        p.verify(root,evidence)
        return {'run_id':run,'inputs':entries,'outputs':merge_entries(outputs),'evidence':evidence}

    def execute(self,task,params,inputs,actor):
        # Native downstream gates require independently reproduced upstream snapshots.
        # Execute two times only for changed stages; never rerun an unchanged stage.
        results=[]; first=self.manifest.new_run_id()
        for run,previous in ((first,None),(self.manifest.new_run_id(),first)):
            require(run!=previous,'DUPLICATE_NATIVE_RUN')
            self.promotion.verify(self.root,inputs)
            values=self.adapter.normalize(self.root,task,params)
            args=SimpleNamespace(**values,actor=actor,previous_run=None if task==HOUSING else previous,run_tests=task!=HOUSING)
            returned=self.adapter.call_native(self.root,task,args,run)
            status=returned.get('status') if isinstance(returned,dict) else returned
            valid={'COMPLETE','PENDING_VALIDATION','PENDING_APPROVAL','RELEASE_READY'} if task!=HOUSING else {'PREVIEW_COMPLETE'}
            require(status in valid,'NATIVE_CHAIN_STAGE_FAILED')
            if task==HOUSING or previous is not None:
                results.append(self.inspect(task,run,expected=inputs))
            self.promotion.verify(self.root,inputs)
        if task==HOUSING:
            repeat_equal(*results)
            return results[-1],results[0]
        return results[-1],None


def repeat_equal(first,repeat):
    require(first['run_id']!=repeat['run_id'] and first['inputs']==repeat['inputs'], 'HOUSING_REPEAT_INPUT_MISMATCH')
    def files(row):
        return {Path(e['path']).name:(e['sha256'],e['bytes']) for e in row['outputs']}
    require(files(first)==files(repeat),'HOUSING_REPEAT_OUTPUT_MISMATCH')


def parent_entry(prior, name):
    matches=[e for e in prior['outputs'] if Path(e['path']).name==name]
    require(len(matches)==1,'CHAIN_PARENT_OUTPUT_MISSING')
    return matches[0]


def verify_relationships(prior):
    master=parent_entry(prior[MASTER],'admin_region_master.parquet')
    for task in (BOUNDARY,NAV):
        require_subset([master],prior[task]['inputs'])
    # Housing preview consumes all three exact native editions, not arbitrary matching row counts.
    for task in DIRECT:
        names={MASTER:'admin_region_master.parquet',BOUNDARY:'admin_region_boundary.parquet',NAV:'building_registry.parquet'}
        require_subset([parent_entry(prior[task],names[task])],prior[HOUSING]['inputs'])
    repeat_equal(prior['housing_first'],prior[HOUSING])


def prepare(root,decision,spec,native):
    spec_check(spec)
    require(decision['selected'] and not decision['unsupported_changes'],'CHAIN_NOT_READY')
    prior={t:native.inspect(HOUSING if t=='housing_first' else t,r) for t,r in spec['prior'].items()}
    verify_relationships(prior)
    # Pin each reviewed external input and the current prior dependency references.
    inputs={t:native.inputs(t,params_for(t,spec,spec['prior'])) for t in ORDER}
    require(inputs[HOUSING]==prior[HOUSING]['inputs'],'PRIOR_HOUSING_INPUT_CHANGED')
    for task in DIRECT:
        # At preparation time parent IDs still point to the prior edition. A
        # directly changed source must therefore supply changed external evidence,
        # rather than borrowing a new parent ID later in the chain.
        change_action(task,decision,prior[task]['inputs'],inputs[task])
    evidence=merge_entries(*(r['evidence'] for r in prior.values()),*inputs.values(),native.implementation())
    native.promotion.verify(root,evidence)
    return {'version':1,'decision':decision,'spec':spec,'prior':prior,'initial_inputs':inputs,'evidence':evidence}


def execute(root,decision,binding,native,*,reviewer,review_ref,save):
    require(all(isinstance(v,str) and 0<len(v.strip())<=n for v,n in ((reviewer,100),(review_ref,500))), 'CHAIN_REVIEW_REQUIRED')
    require(prepare(root,decision,binding['spec'],native)==binding,'CHAIN_BINDING_CHANGED')
    spec=binding['spec']; prior=binding['prior']; runs=dict(spec['prior']); allowed=binding['evidence']; stages={}
    result={'status':'RUNNING','decision':decision,'binding_sha256':planner.digest(binding),'reviewed_by':reviewer,
            'review_ref':review_ref,'stages':stages,'runs':runs,'service_eligible':False,'cloud_source_binding_verified':False,
            's3_written':False,'glue_invocations':0,'rds_written':False,'checkpoint_advanced':False}
    save(result)
    try:
        for task in ORDER:
            params=params_for(task,spec,runs); entries=native.inputs(task,params)
            require_subset(entries,allowed)
            action=change_action(task,decision,prior[task]['inputs'],entries)
            if action=='RUN':
                checked,first=native.execute(task,params,entries,reviewer)
                require(checked['inputs']==entries,'CHAIN_STAGE_INPUT_MISMATCH')
                runs[task]=checked['run_id']; allowed=merge_entries(allowed,checked['evidence'])
                if task==HOUSING:
                    repeat_equal(first,checked); runs['housing_first']=first['run_id']; allowed=merge_entries(allowed,first['evidence'])
            else:
                checked=prior[task]; native.promotion.verify(root,checked['evidence'])
            stages[task]={'action':action,'run_id':runs[task],'outputs':checked['outputs']}
            save(result)
        result['status']='LOCAL_CHAIN_PENDING_REVIEW' if any(r['action']=='RUN' for r in stages.values()) else 'UNCHANGED_LOCAL_CHAIN'
        native.promotion.verify(root,allowed)
    except Exception as exc:
        result.update(status='BLOCKED_REVIEW_REQUIRED',error_type=type(exc).__name__); save(result); raise
    save(result); return result


def main(argv=None):
    from data.common.manifest import read_json,write_json_atomic,new_run_id
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--baseline',required=True,type=Path);p.add_argument('--current',required=True,type=Path)
    mode=p.add_mutually_exclusive_group();mode.add_argument('--prepare',type=Path);mode.add_argument('--execute-local',type=Path)
    p.add_argument('--binding-sha256');p.add_argument('--reviewed-by');p.add_argument('--review-ref')
    a=p.parse_args(argv);root=planner.DATA.resolve();cfg=read_json(root/'configs/update_dependencies.json');base,cur=map(read_json,(a.baseline,a.current))
    spec=read_json(a.prepare) if a.prepare else read_json(a.execute_local)['spec'] if a.execute_local else None
    decision=plan(cfg,base,cur,spec['manual_tasks'] if spec else ())
    print('REGION/HOUSING TASKS:',decision['selected']);print('UNOBSERVED LOCAL SOURCES:',decision['unobserved_sources']);print('UNSUPPORTED CHANGES:',decision['unsupported_changes'])
    if spec is None:
        print('PLAN ONLY: NO PROCESSORS EXECUTED')
    else:
        native=Native(root);out=root/'storage/.runs/region_housing_update'/new_run_id();out.mkdir(parents=True,exist_ok=False)
        if a.prepare:
            binding=prepare(root,decision,spec,native);print('BINDING:',write_json_atomic(out/'binding.json',binding));print('BINDING SHA256:',planner.digest(binding))
        else:
            binding=read_json(a.execute_local);require(planner.digest(binding)==a.binding_sha256,'CHAIN_BINDING_DIGEST_MISMATCH')
            result=execute(root,decision,binding,native,reviewer=a.reviewed_by,review_ref=a.review_ref,save=lambda d:write_json_atomic(out/'report.json',d))
            print('REGION/HOUSING:',result['status']);print('REPORT:',out/'report.json');print('RUNS:',result['runs'])
    print('GLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0\nSERVICE ELIGIBLE: False');return 0


if __name__=='__main__':
    raise SystemExit(main())
