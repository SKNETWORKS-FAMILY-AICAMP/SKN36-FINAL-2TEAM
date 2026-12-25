from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
import hashlib
import pytest

from data.pipelines import run_reviewed_local_batch as local
from data.pipelines import run_scheduled_review as state
from infra.glue.monthly_update import deploy_monthly_job as deploy
from test_plan_collection_schedule import fixture
from test_scheduled_review import case
from test_deploy_monthly_job import setup, Target, Glue

NOW=datetime.fromisoformat('2026-12-25T21:00:00+09:00')


def test_routes_all_tasks_without_execution():
    cfg,_,b,c,cp=fixture()
    r=local.routing(cfg,b,c,cp)
    assert len(r['tasks'])==21
    assert set(r['tasks'])==set(cfg['tasks'])
    assert sum(t['mode']=='SINGLE_GLUE_REVIEWED' for t in r['tasks'].values())==6
    assert sum(t['mode']=='LOCAL_REVIEW_REQUIRED' for t in r['tasks'].values())==12
    assert sum(t['mode']=='REFERENCE_ONLY_NOT_FRESH_ETL' for t in r['tasks'].values())==3
    assert r['glue_invocations']==0 and not r['service_eligible']


def contract(steps):
    cfg,_,b,c,cp=fixture()
    d={'version':1, 'baseline_sha256':local.planner.digest(b),'current_sha256':local.planner.digest(c),
       'checkpoint_sha256':local.planner.digest(cp),'reviewer':'team','review_ref':'approved test fixture','steps':steps}
    return cfg,b,c,cp,d,local.planner.digest(d)


def test_fixed_local_order_and_failure_stop():
    args=contract({'regional_candidate':{'binding':{}},'finance_rules':{'reviews':{}},'region_housing':{'binding':{}}})
    seen=[]; saved=[]; receipts=[]
    def run(step,spec,rid,completed,save):
        seen.append(step)
        return {'status':'LOCAL_CHAIN_PENDING_REVIEW' if step=='region_housing' else 'FAILED', 'service_eligible':False}
    with pytest.raises(ValueError,match='LOCAL_BATCH_STAGE_NOT_VALIDATED'):
        local.execute(*args,native=SimpleNamespace(run=run),new_id=lambda:'run',save=lambda d:saved.append(deepcopy(d)),save_step=lambda *a:receipts.append(a) or {'path':'report'})
    assert seen==['region_housing','finance_rules']
    assert saved[-1]['status']=='LOCAL_BATCH_BLOCKED_REVIEW_REQUIRED'
    assert len(receipts)==1 and saved[-1]['steps']['region_housing']['status']=='LOCAL_CHAIN_PENDING_REVIEW'


def test_local_batch_completed_not_approved():
    args=contract({'regional_candidate':{'binding':{}}})
    r=local.execute(*args,native=SimpleNamespace(run=lambda *a:{'status':'REGIONAL_CANDIDATE_ASSEMBLED','service_eligible':False}),new_id=lambda:'run',save=lambda d:None,save_step=lambda *a:{'path':'report'})
    assert r['status']=='LOCAL_BATCH_COMPLETED_PENDING_REVIEW' and not r['global_checkpoint_advanced'] and not r['service_eligible']


@pytest.mark.parametrize('steps',[{'shell':{}},{'finance_rules':{'reviews':{},'command':'bad'}},{'file_reference':{'reviews':{'stores_package':{}},'safety_reference_run':None}}, {'file_reference':{'reviews':{'crime_stats':{}},'safety_reference_run':None}}])
def test_unsupported_scope_blocks_before_native(steps):
    with pytest.raises(ValueError):local.review_check(*contract(steps))


def test_tampered_review():
    cfg,b,c,cp,d,pin=contract({'regional_candidate':{'binding':{}}})
    d['review_ref']='changed'
    with pytest.raises(ValueError,match='LOCAL_BATCH_REVIEW_PIN_REQUIRED'):local.review_check(cfg,b,c,cp,d,pin)


class UpgradableGlue(Glue):
    def __init__(self):super().__init__();self.updates=0;self.history=[]
    def get_job_runs(self,**kw):return {'JobRuns':self.history}
    def update_job(self,JobName,JobUpdate):
        self.updates+=1;self.job={'Name':JobName,**deepcopy(JobUpdate)};return {'JobName':JobName}


def revised(contract,paths):
    new=deepcopy(contract)
    p=paths['bundle_uri'];p.write_bytes(b'new-bundle')
    sha=hashlib.sha256(p.read_bytes()).hexdigest()
    new['bundle_sha256']=sha;new['bundle_uri']=f"s3://{new['processed_bucket']}/{deploy.guard.DEPLOYMENT_PREFIX}/{sha}/worker.zip"
    return new


def test_existing_job_upgrade_reuses_assets(setup):
    old,paths=setup; t,g=Target(old),UpgradableGlue()
    deploy.deploy(old,deploy.job_spec(old),paths,target=t,glue=g)
    new=revised(old,paths)
    assert deploy.deploy(new,deploy.job_spec(new),paths,target=t,glue=g,previous=old,clock=lambda:NOW)=='JOB_DEFINITION_UPDATED_AND_VERIFIED'
    assert g.creates==g.updates==1 and len(t.writes)==4
    assert deploy.deploy(new,deploy.job_spec(new),paths,target=t,glue=g,previous=old,clock=lambda:NOW)=='EXISTING_JOB_VERIFIED'
    assert g.updates==1 and len(t.writes)==4


@pytest.mark.parametrize('active',['RUNNING','WAITING','STARTING','UNKNOWN'])
def test_upgrade_no_active_job(setup,active):
    old,paths=setup;t,g=Target(old),UpgradableGlue()
    deploy.deploy(old,deploy.job_spec(old),paths,target=t,glue=g)
    new=revised(old,paths);g.history=[{'JobRunState':active}]
    with pytest.raises(ValueError,match='GLUE_JOB_NOT_IDLE'):
        deploy.deploy(new,deploy.job_spec(new),paths,target=t,glue=g,previous=old,clock=lambda:NOW)
    assert g.updates==0 and len(t.writes)==3


def test_replacement_drift_and_schedule(setup):
    old,paths=setup;t,g=Target(old),UpgradableGlue()
    deploy.deploy(old,deploy.job_spec(old),paths,target=t,glue=g)
    new=revised(old,paths)
    with pytest.raises(ValueError,match='OUTSIDE_MONTHLY'):deploy.deploy(new,deploy.job_spec(new),paths,target=t,glue=g,previous=old,clock=lambda:NOW.replace(day=1))
    g.job['Timeout']=60
    with pytest.raises(ValueError,match='GLUE_JOB_CONFIGURATION_MISMATCH'):deploy.deploy(new,deploy.job_spec(new),paths,target=t,glue=g,previous=old,clock=lambda:NOW)
    assert g.updates==0 and len(t.writes)==3


def test_rotate_keeps_baseline_and_cp(case):
    cfg,policy,old,_,raw,target,glue,_=case
    new=state.rotate(cfg,policy,old,old['deployment'],raw,target,glue)
    assert new==old and not target.writes


def test_adopt_requires_actual_success_and_preserves_baseline(case):
    cfg,policy,old,_,raw,target,glue,_=case
    month='2027-01';key='control/update_batches/monthly/'+month+'/glue_claim.json'
    claim={'example':'claim'};sha=local.planner.digest(claim)
    sub={'job_name':deploy.guard.JOB_NAME,'job_run_id':'jr_test','claim_key':key,'claim_sha256':sha}
    audit=SimpleNamespace(read_manifest=lambda t,k:claim if k==key else sub)
    run={'Id':'jr_test','JobName':deploy.guard.JOB_NAME,'JobRunState':'RUNNING','Arguments':{'--batch-claim-key':key,'--batch-claim-sha256':sha}}
    glue.get_job_run=lambda **kw:{'JobRun':run}
    with pytest.raises(ValueError,match='GLUE_RUN_NOT_VERIFIED_SUCCEEDED'):
        state.adopt(cfg,policy,old,{},raw,target,audit,glue,month,adopter=lambda *a:pytest.fail('must not adopt'))
    run['JobRunState']='SUCCEEDED'
    pin={'candidate_key':'processed/candidates/legal/rental_law_snapshot/runs/20270101T000000Z_'+'a'*32+'/manifest.json','candidate_sha256':'b'*64}
    result, receipt=state.adopt(cfg,policy,old,{},raw,target,audit,glue,month,adopter=lambda *a:(old['checkpoints'],{'service_eligible':False,'global_checkpoint_advanced':False,'law_candidate_pin':pin}))
    assert result['baseline']==old['baseline'] and result['candidate_pins']=={'law':pin} and not target.writes


def test_state_invalid_candidate_pin(case):
    cfg,policy,old,*_=case
    old['candidate_pins']={'law':{'candidate_key':'bad','candidate_sha256':'a'*64}}
    with pytest.raises(ValueError,match='INVALID_STATE_CANDIDATE_PIN'):state.validate_state(cfg,policy,old)


def test_missing_same_batch_parent_blocked():
    args=contract({'bus_reference':{'file_report':'THIS_BATCH','route_run':'run','route_pin':'a'*64}})
    with pytest.raises(ValueError,match='LOCAL_BATCH_PARENT_NOT_SELECTED'):
        local.review_check(*args)


def test_upgrade_checks_all_pages():
    class Paged:
        def get_job_runs(self,**kw):
            if 'NextToken' not in kw:return {'JobRuns':[{'JobRunState':'SUCCEEDED'}],'NextToken':'next'}
            return {'JobRuns':[{'JobRunState':'WAITING'}]}
    with pytest.raises(ValueError,match='GLUE_JOB_NOT_IDLE'):deploy.require_idle(Paged())
