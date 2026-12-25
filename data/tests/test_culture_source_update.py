from copy import deepcopy
import hashlib
from types import SimpleNamespace

import pytest
from data.pipelines import run_culture_source_update as u, plan_update_batch as p


def case():
    config={'version':1,'tasks':{'amenity_dong_feature_quality':['raw:'+n for n in (*u.SOURCES,'medical_package','stores_package','amenity_other_local')]}}
    def make(name, day, sha):
        key=f'raw/amenities/{name}/runs/202612{day}T000000Z_'+ 'a'*32+'/manifest.json'
        ref={'key':f'raw/amenities/{name}/objects/{sha}/{name[8:]}.json','sha256':sha,'bytes':12}
        return key,ref,p.fingerprint([ref])
    base={'version':1,'scope':'RAW_OBSERVATION_NOT_APPLIED_CHECKPOINT','graph_sha256':p.digest(config),'sources':{}}
    for name in (*u.SOURCES,'medical_package','stores_package','amenity_other_local'):
        key,_,fp=make(name,'23','a'*64)
        base['sources'][name]={'status':'OBSERVED','snapshots':{fp:[key]}}
    cur=deepcopy(base); name=u.SOURCES[0]; key,ref,fp=make(name,'24','b'*64)
    cur['sources'][name]['snapshots'][fp]=[key]
    native={'dataset_id':name,'status':'success','scope':'national','total_count':3,'pages':1,
            'files':[{'path':name[8:]+'.json','sha256':ref['sha256'],'bytes':ref['bytes']}]}
    side={'key':key.replace('manifest.json','source_manifest.json'),'sha256':'c'*64,'bytes':99}
    doc={'dataset_id':name,'run_id':key.split('/')[-2],'status':'RAW_STORED','service_eligible':False,
         'mode':'collect','storage_approval_ref':'reviewed','files':[ref],'source_manifest':side}
    registry={name:{'domain':'amenities','storage_policy':'allowed','approval_ref':'reviewed'}}
    audit=SimpleNamespace(audit_run=lambda *_:{'status':'VERIFIED'},check_ref=lambda *a,**kw:None,
                          read_manifest=lambda _,k,*a:doc if k==key else native)
    return config,base,cur,registry,audit,doc,native


def test_unchanged():
    cfg,base,_,*_=case()
    assert u.plan(cfg,base,base)['status']=='NO_CHANGED_CULTURE_SOURCES'


def test_changed_only():
    cfg,base,cur,*_=case()
    plan=u.plan(cfg,base,cur)
    assert plan['ready_sources']==[u.SOURCES[0]]
    assert plan['status']=='READY_REVIEW_REQUIRED' and not plan['service_eligible']


def test_other_change_blocks():
    cfg,base,cur,*_=case()
    cur['sources']['medical_package']['snapshots']['f'*64]=['raw/amenities/medical_package/runs/20261224T000000Z_'+'a'*32+'/manifest.json']
    assert u.plan(cfg,base,cur)['status']=='BLOCKED_REVIEW_REQUIRED'


def test_missing_culture_blocks():
    cfg,base,cur,*_=case()
    cur['sources'][u.SOURCES[1]]={'status':'RAW_MISSING','snapshots':{}}
    assert u.plan(cfg,base,cur)['status']=='BLOCKED_REVIEW_REQUIRED'


@pytest.mark.parametrize('bad',[None,'approval','stale','count','native_file','native_scope','historical','sidecar','extra_file'])
def test_source_binding(monkeypatch,bad):
    cfg,base,cur,reg,audit,doc,native=case()
    name=u.SOURCES[0]
    row=u.plan(cfg,base,cur)['sources'][name]
    monkeypatch.setattr(p,'capture_source',lambda *_:base['sources'][name] if bad=='stale' else cur['sources'][name])
    if bad=='approval':reg[name]['storage_policy']='restricted'
    elif bad=='count':native['total_count']=0
    elif bad=='native_file':native['files'][0]['sha256']='f'*64
    elif bad=='native_scope':native['scope']='seoul'
    elif bad=='historical':doc['mode']='local_backfill'
    elif bad=='sidecar':doc['source_manifest']=None
    elif bad=='extra_file':doc['files'].append(doc['files'][0])
    if bad:
        with pytest.raises(ValueError):u.verify_source(name,row,cur,reg,None,audit)
    else:
        result=u.verify_source(name,row,cur,reg,None,audit)
        assert result['records']==3 and result['fingerprint']==row['fingerprint']


def test_new_other_observation_blocks():
    cfg,base,cur,*_=case()
    base['sources']['medical_package']={'status':'RAW_MISSING','snapshots':{}}
    assert u.plan(cfg,base,cur)['status']=='BLOCKED_REVIEW_REQUIRED'


def test_mixed_run_calls_only_changed_source(monkeypatch,tmp_path):
    import sys
    import json
    from types import ModuleType
    cfg,base,cur,reg,audit,*_=case()
    pkg=ModuleType('data.common');manifest=ModuleType('data.common.manifest');promotion=ModuleType('data.common.promotion')
    def entry(path,root):
        return {'path':path.relative_to(root).as_posix(),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'bytes':path.stat().st_size}
    manifest.file_entry=entry;manifest.read_json=lambda p:json.loads(p.read_text())
    promotion.safe=lambda r,p:r/p;promotion.token=lambda s:s
    def verify(root,entries):
        assert all(entry(root/e['path'],root)==e for e in entries)
    promotion.verify=verify
    monkeypatch.setitem(sys.modules,'data.common',pkg);monkeypatch.setitem(sys.modules,'data.common.manifest',manifest);monkeypatch.setitem(sys.modules,'data.common.promotion',promotion)
    old=tmp_path/'old';old.write_text('prior data')
    calls=[]
    def loader(root,run,*,source_runs=None):
        if source_runs is not None:calls.append(('mixed',dict(source_runs)))
        return {},{},dict.fromkeys(u.SOURCES,'sha256:'+'a'*64),[old],True
    def source(name,row,*_):return {'raw_file':{'sha256':('b' if name==u.SOURCES[0] else 'a')*64}}
    def replay(root,run,name,evidence,raw):
        calls.append(('replay',name));return {'rows':3}
    def handle(args,root):
        calls.append(('handle',dict(args.source_runs)))
        folder=root/'validation/amenity_reference/handling/runs'/args.run_id;folder.mkdir(parents=True)
        (folder/'manifest.json').write_text('{}')
        (folder/'validation_report.json').write_text(json.dumps(dict(status='WARNING',file_integrity='PASS',lineage_integrity='PASS',pytest_status='PASS',reproducibility='NOT_RUN')))
        return {'status':'PENDING_VALIDATION'}
    result=u.execute(tmp_path,cfg,base,cur,reg,None,audit,previous_run='old',reviewer='reviewer',review_ref='evidence',run='new',save=lambda _:None,replayer=replay,source_verifier=source,loader=loader,handler=handle)
    assert [x[0] for x in calls]==['replay','mixed','handle']
    assert calls[0][1]==u.SOURCES[0]
    assert calls[1][1][u.SOURCES[0]]=='new' and calls[1][1]['stores']=='old'
    assert result['status']=='AMENITY_REFERENCE_UPDATED_PENDING_REVIEW' and not result['non_culture_freshness_verified']
    assert not result['regional_aggregation_completed'] and not result['service_eligible']


def medical_change(base,cur):
    from data.pipelines import run_file_source_update as files
    n='medical_package'; sha='b'*64
    key=f'raw/amenities/{n}/runs/20261224T000000Z_'+'b'*32+'/manifest.json'
    ref={'key':f'raw/amenities/{n}/objects/{sha}/medical.zip','sha256':sha,'bytes':12}
    cur['sources'][n]['snapshots'][p.fingerprint([ref])]=[key]
    return key,ref


def test_mixed_plan_combines_culture_and_medical():
    cfg,base,cur,*_=case();medical_change(base,cur)
    result=u.mixed_plan(cfg,base,cur)
    assert result['status']=='READY_REVIEW_REQUIRED'
    assert result['ready_sources']==[u.SOURCES[0]] and result['ready_file_sources']==['medical_package']


def test_mixed_plan_missing_is_explicitly_pinned():
    cfg,base,cur,*_=case()
    for obs in (base,cur):obs['sources']['stores_package']={'status':'RAW_MISSING','snapshots':{}}
    result=u.mixed_plan(cfg,base,cur)
    assert result['pinned_only_file_sources']==['stores_package'] and result['status']=='READY_REVIEW_REQUIRED'


def test_mixed_plan_other_change_blocks():
    cfg,base,cur,*_=case();cur['sources']['amenity_other_local']={'status':'RAW_MISSING','snapshots':{}}
    assert u.mixed_plan(cfg,base,cur)['status']=='BLOCKED_REVIEW_REQUIRED'


def test_mixed_execution_file_and_culture_once(monkeypatch,tmp_path):
    import sys,json
    from types import ModuleType
    cfg,base,cur,reg,audit,*_=case(); key,ref=medical_change(base,cur)
    pkg=ModuleType('data.common');manifest=ModuleType('data.common.manifest');promotion=ModuleType('data.common.promotion')
    def entry(path,root):return {'path':path.relative_to(root).as_posix(),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'bytes':path.stat().st_size}
    manifest.file_entry=entry;manifest.read_json=lambda p:json.loads(p.read_text())
    promotion.safe=lambda r,p:r/p;promotion.token=lambda s:s
    promotion.verify=lambda r,entries:None
    for n,m in [('data.common',pkg),('data.common.manifest',manifest),('data.common.promotion',promotion)]:monkeypatch.setitem(sys.modules,n,m)
    old=tmp_path/'old';old.write_text('prior');calls=[]
    def loader(root,run,*,source_runs=None):
        if source_runs is not None:calls.append(('mixed',dict(source_runs)))
        return {},{},dict.fromkeys(u.SOURCES,'sha256:'+'a'*64),[old],True
    def source(name,row,*_):return {'raw_file':{'sha256':('b' if name==u.SOURCES[0] else 'a')*64}}
    def replay(root,run,name,evidence,raw):calls.append(('culture',name));return {'rows':3}
    def file_verifier(*args):return {'raw_manifest_key':key,'raw_file':ref}
    def file_replayer(root,run,name,*args):
        calls.append(('file',name));return {n:{'run_id':run} for n in ('hospitals','pharmacies')}
    def handler(args,root):
        calls.append(('handle',dict(args.source_runs)))
        folder=root/'validation/amenity_reference/handling/runs'/args.run_id;folder.mkdir(parents=True)
        (folder/'manifest.json').write_text('{}')
        (folder/'validation_report.json').write_text(json.dumps(dict(status='WARNING',file_integrity='PASS',lineage_integrity='PASS',pytest_status='PASS',reproducibility='NOT_RUN')))
        return {'status':'PENDING_VALIDATION'}
    review={'raw_manifest_key':key,'raw_sha256':ref['sha256'],'reference_period':'2026-12','reviewed_by':'reviewer','review_ref':'evidence','allow_initial':False}
    result=u.execute(tmp_path,cfg,base,cur,reg,None,audit,previous_run='old',reviewer='reviewer',review_ref='evidence',run='new',save=lambda _:None,
        replayer=replay,source_verifier=source,loader=loader,handler=handler,file_reviews={'medical_package':review},file_verifier=file_verifier,file_replayer=file_replayer)
    assert [x[0] for x in calls]==['file','culture','mixed','handle']
    assert calls[-1][1]['hospitals']==calls[-1][1]['pharmacies']==calls[-1][1][u.SOURCES[0]]=='new'
    assert calls[-1][1]['stores']=='old' and result['regional_aggregation_completed'] is False
