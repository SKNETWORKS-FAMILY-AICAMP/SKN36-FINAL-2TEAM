"""Mocked integration: no AWS network, no processors or paid Glue."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from data.pipelines import (
    run_monthly_glue_batch as g, run_monthly_glue_worker as w,
    run_monthly_update as coordinator, plan_update_batch as p,
    run_rtms_cloud_compute as rtms,
)
from test_run_monthly_glue_batch import setup_case, NOW, DEPLOYMENT, submit


@pytest.fixture
def case():
    def make(changed=None, rtms_action='RUN'):
        config, policy, baseline, current, cp, registry, raw, target, audit, glue = setup_case(changed)
        raw = SimpleNamespace(common={'Bucket': DEPLOYMENT['raw_bucket'], 'ExpectedBucketOwner': DEPLOYMENT['owner']})
        target.common = {'Bucket': DEPLOYMENT['processed_bucket'], 'ExpectedBucketOwner': DEPLOYMENT['owner']}
        glue.job['NonOverridableArguments']['--profile'] = 'rtms'
        audit.safe_error = lambda exc: type(exc).__name__
        selected = {'test_selection': 'pinned_window'}
        review = {'observation_sha256': p.digest(current), 'reviewer':'team', 'review_ref':'reviewed input evidence',
                  'rtms': None if rtms_action == 'NOT_REVIEWED' else {'end_month':'202612', 'reference_sha256':'d'*64,
                    'storage_review_ref':'reviewed aggregate evidence', 'prior':{'replay':{
                        'status':'SOURCE_BOUND_PREPROCESS_PREVIEW', 'service_eligible':False,
                        'fresh_source_binding_verified':True, 'source_selection':{}}}}}
        plan = g.batch.build(config, baseline, current, cp)
        decision = {'plan':plan, 'rtms_action':rtms_action,
                    'rtms_selection_sha256':None if rtms_action=='NOT_REVIEWED' else p.digest(selected),
                    'pending_downstream':[t for t in plan['affected_tasks'] if t not in plan['ready_tasks']]}
        args=(config,policy,baseline,current,cp,registry,raw,target,audit,glue)
        def preflight(*a, **kw): return decision
        def dispatch(**kw):
            defaults=dict(expected_deployment=deepcopy(DEPLOYMENT), review=review, now=NOW, clock=lambda:NOW,
                          observer=lambda *a, **k:current, verifier=lambda *a:None, preflight=preflight)
            defaults.update(kw)
            return g.dispatch_reviewed(*args, **defaults)
        key=g.collection.slot_prefix(NOW)+'/glue_claim.json'
        return SimpleNamespace(args=args, dispatch=dispatch, review=review, decision=decision, key=key,
            target=target,audit=audit,glue=glue,selected=selected,preflight=preflight)
    return make


def test_both_unchanged_zero_glue_and_no_claim(case):
    c=case(set(), 'UNCHANGED')
    assert c.dispatch()['status']=='NO_READY_TASKS'
    assert not c.glue.calls and c.key not in c.target.objects


@pytest.mark.parametrize('changed', [set(), {'bok_base_rate'}, {'bok_base_rate','public_rental_notices'}])
def test_rtms_and_direct_share_one_monthly_slot(case, changed):
    c=case(changed)
    assert c.dispatch()['glue_invocations']==1
    claim=c.audit.read_manifest(c.target,c.key)
    assert claim['scope']==g.REVIEWED_CLAIM and claim['rtms_action']=='RUN'
    assert len(claim['tasks'])==len(changed)
    with pytest.raises(ValueError,match='MONTHLY_SLOT_ALREADY_CLAIMED'):
        c.dispatch()
    assert len(c.glue.calls)==1


def test_pilot_profile_cannot_dispatch_reviewed(case):
    c=case(); del c.glue.job['NonOverridableArguments']['--profile']
    with pytest.raises(ValueError,match='GLUE_JOB_CONFIGURATION_MISMATCH'):
        c.dispatch()
    assert not c.glue.calls and c.key not in c.target.objects


def test_prior_window_must_be_previous_completed_month(case):
    c=case(); c.review['rtms']['end_month']='202611'
    with pytest.raises(ValueError,match='RTMS_WINDOW_OR_STORAGE_REVIEW_INVALID'):
        c.dispatch()


def test_review_bound_to_exact_observation(case):
    c=case(); c.review['observation_sha256']='0'*64
    with pytest.raises(ValueError,match='EXACT_BATCH_REVIEW_REQUIRED'):
        c.dispatch()


def test_outside_window_no_cloud(case):
    c=case()
    assert c.dispatch(now=NOW.replace(day=2), observer=lambda *a, **kw:pytest.fail('AWS'))['status']=='OUTSIDE_MONTHLY_WINDOW'


def test_preflight_uses_cloud_compute_dry_run(case):
    c=case(); config,policy,baseline,current,cp,registry,raw,target,audit,_=c.args
    def dry(*a,**kw):
        assert not kw.get('execute') and not kw.get('store_candidate')
        return {'status':'RTMS_CLOUD_COMPUTE_REVIEW_REQUIRED','processors_executed':False,'s3_written':False,
                'stages':{'source_selection':c.selected}}
    plan=g.reviewed_preflight(config,policy,baseline,current,cp,registry,raw,target,audit,c.review,now=NOW,compute=dry)
    assert plan==c.decision


def run_worker(c,tmp_path,calls,**kwargs):
    config,policy,baseline,current,cp,registry,raw,target,audit,_=c.args
    claim=audit.read_manifest(target,c.key)
    def execute(plan,*args,**kw):
        calls.append(('direct',plan['ready_tasks'])); return {'results':{}}
    def publish(*a,**kw): return {'results':{}}
    def advance(config,baseline,current,cp,plan,*a):
        return cp, {'outcomes':dict.fromkeys(plan['ready_tasks'],'TASK_CHECKPOINT_ADVANCED')}
    def compute(*a,**kw):
        assert kw['execute'] and kw['store_candidate']; calls.append(('rtms',kw['reference_sha']))
        selection=c.selected
        kw['save']({'stages':{'source_selection':selection}})
        return {'status':rtms.STORED,'service_eligible':False,'stages':{'source_selection':selection},
                'publication':{'status':'PROCESSED_CANDIDATE_STORED','service_eligible':False,
                               'processed_manifest_key':'candidate','manifest_sha256':'a'*64}}
    defaults=dict(profile='rtms',reviewed_preflight=c.preflight,rtms_runner=compute,
                  verifier=lambda *a:None,executor=execute,publisher=publish,advancer=advance,save=lambda *a:None)
    defaults.update(kwargs)
    return w.run(config,policy,registry,raw,target,audit,c.key,p.digest(claim),tmp_path,**defaults)


def test_single_runtime_direct_then_rtms(case,tmp_path):
    c=case(); c.dispatch(); calls=[]
    out=run_worker(c,tmp_path,calls)
    assert [x[0] for x in calls]==['direct','rtms']
    assert out['status']=='REVIEWED_CANDIDATES_COMPLETED_PENDING_REVIEW'
    assert out['additional_glue_invocations']==0 and not out['service_eligible'] and not out['rds_written']
    assert out['rtms_publication']['processed_manifest_key']=='candidate'
    assert len(c.glue.calls)==1
    with pytest.raises(ValueError,match='MONTHLY_SLOT_ALREADY_CLAIMED'):
        run_worker(c,tmp_path,[])


def test_unchanged_rtms_never_runs_with_changed_direct(case,tmp_path):
    c=case({'bok_base_rate'},'UNCHANGED'); c.dispatch()
    out=run_worker(c,tmp_path,[],rtms_runner=lambda *a,**kw:pytest.fail('RTMS must not run'))
    assert out['status']=='REVIEWED_CANDIDATES_COMPLETED_PENDING_REVIEW'
    assert 'rtms_publication' not in out


def test_worker_preflight_drift_blocks_before_processing(case,tmp_path):
    c=case(); c.dispatch()
    with pytest.raises(ValueError,match='REVIEWED_WORKER_PREFLIGHT_CHANGED'):
        run_worker(c,tmp_path,[],reviewed_preflight=lambda *a,**kw:dict(c.decision,rtms_selection_sha256='e'*64))
    assert not any(k.endswith('/worker_claim.json') for k in c.target.objects)


def test_rtms_failure_persists_worker_result_without_retry(case,tmp_path):
    c=case(); c.dispatch()
    def fail(*a,**kw): raise RuntimeError('not logged')
    out=run_worker(c,tmp_path,[],rtms_runner=fail)
    assert out['status']=='WORKER_FAILED_REVIEW_REQUIRED' and out['reason']=='RuntimeError'
    assert c.audit.read_manifest(c.target,c.key.replace('glue_claim','worker_result'))==out
    assert len(c.glue.calls)==1


def test_adopt_binds_candidate_selection_and_does_not_advance_native_checkpoint(case,tmp_path,monkeypatch):
    c=case(); c.dispatch(); out=run_worker(c,tmp_path,[])
    config,policy,baseline,current,cp,registry,raw,target,audit,_=c.args
    def advance(*args): return out['candidate_checkpoints'],out['advancement']
    doc={'source_selection':c.selected,'plan_sha256':out['plan_sha256'],'reference_sha256':'d'*64,
         'storage_review':rtms.storage_attestation(c.review['reviewer'],c.review['rtms']['storage_review_ref'])}
    key=out['rtms_publication']['processed_manifest_key']
    # Use the real immutable control receipts and a fixture for the separate candidate validator.
    import json
    result_key=c.key.replace('glue_claim','worker_result')
    out['rtms_publication']['manifest_sha256']=p.digest(doc)
    c.target.objects[result_key]['Body']=json.dumps(out).encode()
    orig=audit.read_manifest
    audit.read_manifest=lambda target,k:doc if k==key else orig(target,k)
    monkeypatch.setattr(rtms,'load_prior_candidate',lambda *a: {'source_selection':c.selected})
    updated,report=coordinator.adopt(config,policy,baseline,cp,registry,raw,target,audit,'2027-01',advancer=advance)
    assert report['rtms_candidate_pin']=={'candidate_key':key,'candidate_sha256':p.digest(doc)}
    assert not report['rtms_checkpoint_advanced'] and not report['global_checkpoint_advanced']
    assert updated==cp
    doc['source_selection']={'tampered':True}
    with pytest.raises(ValueError,match='RTMS_CANDIDATE_BINDING_MISMATCH'):
        coordinator.adopt(config,policy,baseline,cp,registry,raw,target,audit,'2027-01',advancer=advance)
