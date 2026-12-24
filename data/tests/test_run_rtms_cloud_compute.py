from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from data.pipelines import run_rtms_cloud_compute as c
from data.pipelines import rtms_cloud_references as r
from test_rtms_cloud_references import fixture
from infra.glue.monthly_update import worker_bootstrap as boot, build_worker_bundle as builder


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    root = tmp_path/'source'; root.mkdir()
    inv = r.build(root, fixture(root))
    doc = dict(version=1, scope=r.SCOPE, inventory=inv, inventory_sha256=r.digest(inv),
               storage_review=dict(reviewed_by='reviewer', review_ref='actual reference evidence'), service_eligible=False)
    sha = r.digest(doc)
    months = c.replay.months('202611')
    parts = [dict(month=m, source=s, manifest_key=f'{s}/{m}', fingerprint='a'*64,
                  ref=dict(sha256='b'*64, bytes=10), counts=dict.fromkeys(c.replay.DISTRICTS, 1))
             for m in months for s in c.replay.SOURCES]
    current = {'sources': {s: {'status':'OBSERVED','snapshots':{'a'*64:[p['manifest_key'] for p in parts if p['source']==s]}}
                           for s in c.replay.SOURCES}}
    selected = dict(status='SOURCE_WINDOW_VERIFIED', months=months, partitions=48, selected=parts)
    prior = dict(status='SOURCE_BOUND_PREPROCESS_PREVIEW', service_eligible=False,
                 fresh_source_binding_verified=True, source_selection=deepcopy(selected))
    config = json.loads((Path(__file__).resolve().parents[1]/'configs/update_dependencies.json').read_text(encoding='utf-8'))
    plan = {'affected_tasks':list(c.CHAIN), 'tasks':{t:{'status':'ADAPTER_REQUIRED'} for t in c.CHAIN}}
    monkeypatch.setattr(c.batch, 'build', lambda *a: plan)
    monkeypatch.setattr(c.replay, 'select', lambda *a: {'status':'READY_FOR_REMOTE_PARTITION_VERIFICATION'})
    monkeypatch.setattr(c.replay, 'verify_selection', lambda *a: deepcopy(selected))
    monkeypatch.setattr(c.planner, 'plan', lambda *a: {'changed_sources':{'rtms_Apt':{}}})
    work = tmp_path/'fresh'; work.mkdir(); monkeypatch.setattr(c.planner, 'DATA', work)
    audit = SimpleNamespace(read_manifest=lambda target,key: doc if key == f'{r.PREFIX}/manifests/{sha}.json' else {})
    saves = []
    def invoke(**kw):
        return c.run(work,config,{},current,{},prior,'202611',{},None,None,audit,
                     reference_sha=sha, save=lambda d:saves.append(deepcopy(d)), **kw)
    return SimpleNamespace(invoke=invoke, selected=selected, prior=prior, current=current,
                           doc=doc, work=work, plan=plan, config=config, saves=saves)


def forbidden(*a, **kw):
    pytest.fail('processor or restore should not run')


def test_known_window_does_not_restore_or_process(scenario):
    result = scenario.invoke(execute=True, restore=forbidden, replay_run=forbidden, native_run=forbidden)
    assert result['status'] == 'NO_NEW_SELECTED_PARTITION_CONTENT'
    assert not result['processors_executed'] and not result['s3_written']
    assert not list(scenario.work.iterdir())


def test_changed_plan_does_not_process(scenario):
    scenario.selected['selected'][0]['ref']['sha256']='c'*64
    result=scenario.invoke(restore=forbidden, replay_run=forbidden, native_run=forbidden)
    assert result['status']=='RTMS_CLOUD_COMPUTE_REVIEW_REQUIRED'
    assert not result['processors_executed']


def test_invalid_reference(scenario):
    scenario.doc['service_eligible']=True
    with pytest.raises(ValueError, match='REFERENCE_MANIFEST_MISMATCH'):
        scenario.invoke()
    assert scenario.saves[-1]['status']=='BLOCKED_REVIEW_REQUIRED'


def test_prior_receipt_requires_complete_observed_window(scenario):
    scenario.prior['source_selection']['selected'].pop()
    with pytest.raises(ValueError, match='INVALID_RTMS_SELECTION_WINDOW'):
        scenario.invoke()


def test_prior_key_missing(scenario):
    scenario.prior['source_selection']['selected'][0]['manifest_key']='unknown'
    with pytest.raises(ValueError, match='PRIOR_OR_CURRENT_SOURCE_NOT_OBSERVED'):
        scenario.invoke()


def test_block_reference_change(scenario, monkeypatch):
    scenario.selected['selected'][0]['ref']['sha256']='c'*64
    monkeypatch.setattr(c.planner,'plan',lambda *a:{'changed_sources':{'detached_road_csv':{}}})
    with pytest.raises(ValueError, match='OTHER_COMPUTE_DEPENDENCY_CHANGED'):
        scenario.invoke(execute=True,restore=forbidden)


def test_fresh_work_required(scenario):
    scenario.selected['selected'][0]['ref']['sha256']='c'*64
    (scenario.work/'storage/raw').mkdir(parents=True)
    with pytest.raises(ValueError, match='FRESH_WORKSPACE_REQUIRED'):
        scenario.invoke(execute=True,reviewer='a',review_ref='b',restore=forbidden)


def test_complete_changed_chain_order_and_repeat(scenario):
    scenario.selected['selected'][0]['ref']['sha256']='c'*64
    calls=[]
    def restore(*a, **kw):
        calls.append('restore'); return scenario.doc['inventory']['parameters']
    def replay(root, path, selection, raw, recheck):
        assert recheck()==selection; calls.append('replay')
        return {'status':'SOURCE_BOUND_PREPROCESS_PREVIEW','source_selection':selection,'records':4}
    def enrich(root, rid, reviewer, review_ref):
        calls.append('enrich'); return {'status':'NATIVE_ENRICHED_INTERIM_REVIEW_REQUIRED','records':4,'interim':'storage/interim/price/new'}, root/'receipt.json'
    def native(root, plan, task, params, reviewer, reference, *, repeat=False, save):
        calls.append(task); rid=task+'-run'
        assert repeat==(task==c.CHAIN[-1])
        if task==c.CHAIN[-1]:
            assert params['price_run']==c.CHAIN[1]+'-run' and params['rent_run']==c.CHAIN[0]+'-run'
        result={'native_run_id':rid,'reproducibility':'PASS' if repeat else 'NOT_RUN','service_eligible':False}
        save(task,result); return result
    out=scenario.invoke(execute=True,reviewer='a',review_ref='b',new_id=lambda:'r1',restore=restore,replay_run=replay,enrich_run=enrich,native_run=native)
    assert calls==['restore','replay','enrich',*c.CHAIN]
    assert out['status']=='RTMS_CLOUD_REFERENCE_COMPUTE_COMPLETED_PENDING_REVIEW'
    assert not out['checkpoint_advanced'] and not out['regional_assembly_completed']


def test_expanded_bundle_is_separate(tmp_path):
    root=tmp_path/'src'; root.mkdir()
    for name in boot.RTMS_FILES:
        p=root/name; p.parent.mkdir(parents=True,exist_ok=True); p.write_text('x=1' if p.suffix=='.py' else '{}')
    out=tmp_path/'bundle.zip'; sha=builder.build(root,out,profile='rtms')
    manifest=boot.extract(out,sha,tmp_path/'restored',profile='rtms')
    assert manifest['scope']=='RTMS_COMPUTE_CODE_ONLY'
    assert set(manifest['files'])==boot.RTMS_FILES
    with pytest.raises(ValueError,match='BUNDLE_FILE_SET_MISMATCH'):
        boot.extract(out,sha,tmp_path/'bad')
    with pytest.raises(ValueError,match='RTMS_LIVE_DISPATCH_NOT_CONNECTED'):
        boot.invoke(tmp_path,check_only=False,profile='rtms')
