from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
import json

import pytest

from data.pipelines import run_scheduled_execution as m
from data.pipelines import run_monthly_update_collection as c
from data.pipelines import run_scheduled_review as sr
from test_scheduled_review import case
from test_plan_collection_schedule import fixture
from test_run_monthly_update_collection import Storage as ClaimStorage

NOW = datetime.fromisoformat('2027-01-01T10:00:00+09:00')
KEY = 'control/coordinator/reviews/2027-01/123-1.json'


def sample(case):
    config, policy, state, current, raw, target, glue, _ = case
    current = deepcopy(current)
    for n in m.API_SOURCES:
        current['sources'][n] = {'status':'RAW_MISSING','snapshots':{}}
    registry = {n:{'storage_policy':'allowed','approval_ref':'approved','auth_env':['TEST_KEY']} for n in m.API_SOURCES}
    return config, policy, state, current, registry, raw, target, glue


def test_api_scope():
    assert len(m.API_SOURCES) == 14
    assert set(c.PILOT) <= set(m.API_SOURCES)
    assert not {'medical_package','stores_package','crime_stats','bus_stops','legal_dong_codes','security_lights','street_lights'} & set(m.API_SOURCES)


def test_collect_calls_existing_executor(case):
    g,p,s,current,registry,raw,target,glue = sample(case)
    def execute(*args, **kw):
        assert set(kw['selected']) == set(m.API_SOURCES) and kw['include_direct']
        assert kw['observer']() == current
        return {'status':'REVIEWED_COLLECTION_VERIFIED_PENDING_ETL'}, current
    result = m.collect(g,p,s,registry,raw,target,None,glue,clock=lambda:NOW,reviewer='team',review_ref='review',executor=execute,environ={'TEST_KEY':'present'},observer=lambda *a,**kw:current)
    assert result['scope']==m.COLLECTION_SCOPE and result['current']==current and result['glue_invocations']==0


@pytest.mark.parametrize('outside,secret,approval,reason', [(True,True,True,'OUTSIDE_MONTHLY_WINDOW'),(False,False,True,'COLLECTOR_SECRET_MISSING'),(False,True,False,'API_SOURCE_APPROVAL_REQUIRED')])
def test_preflight_blocks(case,outside,secret,approval,reason):
    g,p,s,current,registry,raw,target,glue = sample(case)
    if not approval: registry[m.API_SOURCES[0]]['storage_policy']='restricted'
    with pytest.raises(ValueError,match=reason):
        m.collect(g,p,s,registry,raw,target,None,glue,clock=lambda:NOW.replace(day=2) if outside else NOW,reviewer='team',review_ref='review',executor=lambda *a,**kw:pytest.fail('must not collect'),environ={'TEST_KEY':'yes'} if secret else {})
    assert not raw.writes and not target.writes


def report_for(case):
    g,p,s,current,raw,target,glue,_ = case
    report = {'version':1,'scope':m.COLLECTION_SCOPE,'state_sha256':m.planner.digest(s),
              'status':'REVIEWED_COLLECTION_VERIFIED_PENDING_ETL','current':current,
              'collection':{'status':'REVIEWED_COLLECTION_VERIFIED_PENDING_ETL','observation_sha256':m.planner.digest(current),
              'sources':{n:{'status':'READY_FOR_REVIEWED_COLLECTION'} for n in m.API_SOURCES}},
              'glue_invocations':0,'rds_written':False,'service_eligible':False}
    return report


def test_dispatch_pin_and_noop(case):
    g,p,s,current,raw,target,glue,_ = case
    report=report_for(case)
    doc=m.make_dispatch(g,p,s,report,KEY,now=NOW,reviewer='team',review_ref='actual',rtms=None)
    audit=SimpleNamespace(read_manifest=lambda _,key: report if key==KEY else pytest.fail('unexpected'))
    calls=[]
    def dispatcher(*args,**kw):
        calls.append(kw['review'])
        assert args[3] == current and kw['expected_deployment']==s['deployment']
        return {'status':'NO_READY_TASKS','glue_invocations':0}
    result=m.dispatch(g,p,s,{},raw,target,audit,glue,doc,sha=m.planner.digest(doc),clock=lambda:NOW,dispatcher=dispatcher)
    assert result['glue_invocations']==0 and len(calls)==1
    assert sr.put_immutable(target,m.dispatch_key(m.planner.digest(doc)),doc)=='VERIFIED'


@pytest.mark.parametrize('kind', ['tampered','old','failed','not_complete'])
def test_report_blocks(case,kind):
    g,p,s,current,*_=case
    report=report_for(case);key=KEY
    if kind=='tampered': report['collection']['observation_sha256']='f'*64
    if kind=='old': key=KEY.replace('2027-01','2026-12')
    if kind=='failed': report['status']='REVIEWED_COLLECTION_REVIEW_REQUIRED'
    if kind=='not_complete': report['collection']['sources'].pop(m.API_SOURCES[0])
    with pytest.raises(ValueError): m.make_dispatch(g,p,s,report,key,now=NOW,reviewer='team',review_ref='actual',rtms=None)


def test_direct_reservation_blocks_legacy():
    g,p,_,current,_=fixture()
    n='bok_base_rate'; domain='finance'; fp='b'*64
    current['sources'][n]={'status':'RAW_MISSING','snapshots':{}}
    registry={n:{'domain':domain,'storage_policy':'allowed','approval_ref':'review'}}
    files=[{'key':f'raw/{domain}/{n}/objects/{fp}/bok_base_rate.csv','sha256':fp,'bytes':10}]
    rid='20270101T010000Z_'+'b'*32; key=f'raw/{domain}/{n}/runs/{rid}/manifest.json'
    after=deepcopy(current);after['sources'][n]={'status':'OBSERVED','snapshots':{m.planner.fingerprint(files):[key]}}
    doc={'dataset_id':n,'run_id':rid,'mode':'collect','status':'RAW_STORED','service_eligible':False,'storage_approval_ref':'review','files':files}
    obs=iter([current,after]); calls=[]
    class Store(ClaimStorage):
        def _head(self,key): return super()._head(key) if key in self.objects else None
    storage=Store(); audit=SimpleNamespace(read_manifest=lambda *a:doc,safe_error=str)
    result,_=c.execute_reviewed(g,p,registry,None,storage,audit,repo=None,clock=lambda:NOW,reviewer='team',review_ref='actual',selected=[n],include_direct=True,observer=lambda *a,**kw:next(obs),collector=lambda name,*a,**kw:calls.append(name))
    assert result['status']=='REVIEWED_COLLECTION_VERIFIED_PENDING_ETL' and calls==[n] and len(storage.objects)==3
    with pytest.raises(ValueError,match='MONTHLY_SLOT_ALREADY_CLAIMED'):
        c.put_once(storage,c.slot_prefix(NOW)+'/collection_claim.json',{'legacy':True})


def test_execution_workflow_and_iam():
    from pathlib import Path
    import yaml
    root=Path(__file__).resolve().parents[2]
    w=yaml.load((root/'.github/workflows/data-monthly-execution.yml').read_text(),Loader=yaml.BaseLoader)
    assert w['on']['schedule']==[{'cron':'0 6 1 * *','timezone':'Asia/Seoul'}]
    job=w['jobs']['execute']; assert job['environment']=='data-pipeline-execute'
    assert job['if']=="github.ref == 'refs/heads/dev'"
    assert job['permissions']=={'contents':'read','id-token':'write'}
    steps=job['steps']; assert 'secrets.MOLIT_API_KEY' in str(steps[-2]['env']) and 'secrets.' not in str(steps[-1])
    policy=json.loads((root/'infra/glue/monthly_update/github_execution_policy.json').read_text())
    writes=[s for s in policy['Statement'] if s['Action']=='s3:PutObject']
    assert all(s['Condition']=={'StringEquals':{'s3:if-none-match':'*'}} for s in writes)
    raw=next(s for s in writes if s['Sid']=='WriteApprovedAPIObjectsOnly')
    assert len(raw['Resource'])==14 and {x.split('/')[-2] for x in raw['Resource']}==set(m.API_SOURCES)
    assert not any('/processed/candidates/' in str(s['Resource']) for s in writes)
    assert sum(s['Action']=='glue:StartJobRun' for s in policy['Statement'])==1
    trust=json.loads((root/'infra/glue/monthly_update/github_execution_trust.json').read_text())
    assert trust['Statement'][0]['Condition']['StringEquals']['token.actions.githubusercontent.com:sub'].endswith(':environment:data-pipeline-execute')
