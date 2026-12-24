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


@pytest.fixture
def completed_compute(tmp_path):
    from datetime import datetime, timezone
    root = tmp_path.resolve()
    months = c.replay.months('202611')
    selection = {'status':'SOURCE_WINDOW_VERIFIED', 'months':months, 'partitions':48,
                 'selected':[{'month':m,'source':s} for m in months for s in c.replay.SOURCES],
                 'service_eligible':False}
    def write(name, value):
        path = root/name; path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value if isinstance(value, bytes) else r.canonical(value))
        return r.entry(root, name)
    write('storage/.runs/rtms_source_replay/replay1/report.json',
          dict(status='SOURCE_BOUND_PREPROCESS_PREVIEW', fresh_source_binding_verified=True,
               service_eligible=False, source_selection=selection, records=123))
    stages = {'source_selection':selection,'replay':{'run_id':'replay1','records':123}}
    runs = {}
    for task, name, dataset in zip(c.CHAIN, ('parcel','regional','admin'),
                                   ('rent_parcel_link','regional_rent','admin_dong_rent')):
        run = name+'1'
        file = c.STATS_FILE if name=='admin' else 'other.parquet'
        entry = write(f'storage/processed/.staging/{dataset}/runs/{run}/{file}',b'aggregate fixture')
        inputs = [write(f'inputs/{name}.json',{'count':1})]
        repro = 'PASS' if name=='admin' else 'NOT_RUN'
        native = dict(native_run_id=run,dataset_id=dataset,service_eligible=False,reproducibility=repro)
        stages[task]={'binding':{'inputs':inputs},'repeat' if name=='admin' else 'first':native}
        runs[name]=native
        folder=f'validation/{dataset}/handling/runs/{run}/'
        write(folder+'manifest.json',dict(dataset_id=dataset,run_id=run,status='PENDING_APPROVAL',
            created_at=datetime(2026,12,24,tzinfo=timezone.utc).isoformat(), inputs=inputs,outputs=[entry]))
        write(folder+'validation_report.json',dict(dataset_id=dataset,run_id=run,status='PASS',
            file_integrity='PASS',lineage_integrity='PASS',pytest_status='PASS',reproducibility=repro,
            results={file:{'status':'PASS','records':40992}}))
        write(folder+'schema.json',{'schema_kind':'observed_output_schema'})
    receipt=dict(version=1,scope=c.SCOPE,status=c.COMPLETE,processors_executed=True,
                 service_eligible=False,rds_written=False,checkpoint_advanced=False,
                 stages=stages,native_runs=runs,reference_sha256='a'*64,plan_sha256='b'*64)
    class CandidateStore:
        def __init__(self): self.objects={}
        def put(self,key,path,sha,size):
            import hashlib
            payload=path.read_bytes()
            assert len(payload)==size and hashlib.sha256(payload).hexdigest()==sha
            if key in self.objects:
                assert self.objects[key]==payload
                return 'REUSED'
            self.objects[key]=payload
            return 'UPLOADED'
    target=CandidateStore()
    audit=SimpleNamespace(read_manifest=lambda t,k:json.loads(t.objects[k]),
                          check_ref=lambda t,e,p,run: e['key'] in t.objects or pytest.fail('object missing'))
    def evidence(root, receipt):
        return c.candidate_evidence(root,receipt,validate_stats=lambda p,m,n:n)
    def publish(**kwargs):
        defaults=dict(reviewer='operator',review_ref='reviewed derivative storage',recheck=lambda:selection,evidence=evidence)
        defaults.update(kwargs)
        return c.persist_candidate(root,receipt,target,audit,**defaults)
    return SimpleNamespace(root=root,receipt=receipt,target=target,publish=publish)


def test_aggregate_only_immutable_commit(completed_compute):
    case=completed_compute
    result=case.publish()
    key=result['processed_manifest_key']; manifest=json.loads(case.target.objects[key])
    assert result['rows']==40992 and not result['service_eligible']
    assert len(case.target.objects)==2 and manifest['files'][0]['key'].endswith('/admin_dong_rent_stats.parquet')
    assert manifest['prior_replay']['source_selection']==case.receipt['stages']['source_selection']
    assert not manifest['full_lineage_retained_in_s3'] and not manifest['checkpoint_advanced']
    again=case.publish()
    assert again['processed_manifest_key']==key and again['object_status']==again['manifest_status']=='REUSED'
    assert len(case.target.objects)==2


def test_no_storage_without_review(completed_compute):
    with pytest.raises(ValueError,match='EXPLICIT_AGGREGATE_STORAGE_REVIEW_REQUIRED'):
        completed_compute.publish(review_ref='')
    assert not completed_compute.target.objects


def test_no_storage_when_source_changes(completed_compute):
    with pytest.raises(ValueError,match='RTMS_SOURCE_CHANGED_BEFORE_PUBLICATION'):
        completed_compute.publish(recheck=lambda:{})
    assert not completed_compute.target.objects


def test_no_storage_when_aggregate_changes(completed_compute):
    path=completed_compute.root/'storage/processed/.staging/admin_dong_rent/runs/admin1'/c.STATS_FILE
    path.write_bytes(b'tampered')
    with pytest.raises(ValueError,match='REFERENCE_HASH_OR_SIZE_MISMATCH'):
        completed_compute.publish()
    assert not completed_compute.target.objects


def test_no_storage_when_admin_gate_fails(completed_compute):
    path=completed_compute.root/'validation/admin_dong_rent/handling/runs/admin1/validation_report.json'
    report=json.loads(path.read_text()); report['reproducibility']='FAIL'; path.write_text(json.dumps(report))
    with pytest.raises(ValueError,match='RTMS_NATIVE_PUBLICATION_QUALITY_FAILED'):
        completed_compute.publish()
    assert not completed_compute.target.objects


def test_same_window_never_calls_publisher(scenario):
    result=scenario.invoke(execute=True,reviewer='a',review_ref='b',store_candidate=True,
                           storage_review_ref='actual review',publisher=forbidden)
    assert result['status']=='NO_NEW_SELECTED_PARTITION_CONTENT' and not result['s3_written']


def test_cannot_store_on_dry_run(scenario):
    with pytest.raises(ValueError,match='STORE_REQUIRES_EXPLICIT_COMPUTE'):
        scenario.invoke(store_candidate=True,storage_review_ref='actual review',reviewer='a',publisher=forbidden)


def test_prior_candidate_pin(completed_compute):
    case=completed_compute
    result=case.publish()
    audit=SimpleNamespace(read_manifest=lambda t,k:json.loads(t.objects[k]),
                          check_ref=lambda t,e,p,run: e['key'] in t.objects or pytest.fail('object missing'))
    prior=c.load_prior_candidate(case.target,audit,result['processed_manifest_key'],result['manifest_sha256'])
    assert prior['source_selection']==case.receipt['stages']['source_selection']
    with pytest.raises(ValueError,match='RTMS_PRIOR_CANDIDATE_MISMATCH'):
        c.load_prior_candidate(case.target,audit,result['processed_manifest_key'],'e'*64)
