"""Mocked source-bound candidate publication and single-runtime dispatch."""
from copy import deepcopy
import hashlib
import io
import json
from types import SimpleNamespace
import zipfile

import pytest

from data.pipelines import law_candidate_update as law
from data.pipelines import plan_update_batch as p, run_monthly_glue_batch as g
from data.pipelines import run_monthly_update as coordinator
from test_law_source_replay import fixture
from test_native_update_adapters import manifest_stub, promotion_stub
from test_reviewed_monthly_glue import case, run_worker


def test_candidate_and_prior_skip(monkeypatch, tmp_path, manifest_stub, promotion_stub):
    config, base, current, reg, audit, _, _, _ = fixture(monkeypatch)
    spec = {'prior': None, 'storage_review_ref': 'actual source and derivative storage review'}
    expected = law.preflight(config, base, current, reg, None, None, audit, spec)
    assert expected['action'] == 'RUN'
    source = expected['source']
    folder = tmp_path / 'storage/.runs/law_source_replay/run1'
    folder.mkdir(parents=True)
    row = {'handled_record_id': 'article', 'record_id': 'raw-row', 'input_record_id': 'raw-row',
           'source_version': source['raw_file']['sha256'], 'record_type': 'article',
           'handling_quality_status': 'WARNING', 'service_eligible': False}
    node = {'handled_record_id': 'node', 'article_id': 'article', 'input_record_id': 'raw-row',
            'handling_quality_status': 'PASS', 'service_eligible': False}
    (folder/'law_records.jsonl').write_text(json.dumps(row)+'\n')
    (folder/'law_article_nodes.jsonl').write_text(json.dumps(node)+'\n')
    report = {'status': 'SOURCE_BOUND_LOCAL_REPLAY_PENDING_REVIEW', 'source_binding_verified': True,
              'task': law.replay.TASK, 'service_eligible': False, 'run_id': 'run1', 'source': source,
              'outputs': [manifest_stub.file_entry(folder/n,tmp_path) for n in law.FILES],
              'rows': dict.fromkeys(law.FILES,1), 'implementation': [], 'selection': law.replay.select(config,base,current),
              'reproducibility':'NOT_RUN'}
    objects = {}
    def put(key, path, sha, size):
        data = path.read_bytes()
        assert hashlib.sha256(data).hexdigest() == sha and len(data)==size
        assert key not in objects or objects[key] == data
        objects[key] = data
    def read(target,key,*args): return json.loads(objects[key]) if key in objects else orig(target,key,*args)
    orig=audit.read_manifest
    audit.read_manifest=read
    target=SimpleNamespace(put=put)
    review={'reviewer':'team','review_ref':'review evidence'}
    pin=law.publish(tmp_path,report,target,audit,expected_source=source,review=review,reference=spec)
    assert pin['status']=='PROCESSED_CANDIDATE_STORED' and len(objects)==3 and not pin['service_eligible']
    spec['prior']={k:pin[k] for k in ('candidate_key','candidate_sha256')}
    assert law.preflight(config,base,current,reg,None,target,audit,spec)=={'action':'UNCHANGED','source':None}
    # Mutating candidate identity must not silently skip work.
    spec['prior']['candidate_sha256']='f'*64
    with pytest.raises(ValueError,match='LAW_CANDIDATE_MISMATCH'):
        law.preflight(config,base,current,reg,None,target,audit,spec)


def test_changed_law_cannot_start_old_worker(monkeypatch, case):
    c=case(set(),'NOT_REVIEWED')
    c.review['law']={'prior':None,'storage_review_ref':'rights review'}
    c.decision['law_decision']={'action':'RUN','source':{'test':'source'}}
    def reject(*a): raise ValueError('LAW_WORKER_UPGRADE_REQUIRED')
    monkeypatch.setattr(law,'verify_deployed_bundle',reject)
    with pytest.raises(ValueError,match='LAW_WORKER_UPGRADE_REQUIRED'):
        c.dispatch()
    assert not c.glue.calls and c.key not in c.target.objects


def test_law_only_same_monthly_job(monkeypatch,case,tmp_path):
    c=case(set(),'NOT_REVIEWED')
    c.review['law']={'prior':None,'storage_review_ref':'rights review'}
    c.decision['law_decision']={'action':'RUN','source':{'test':'source'}}
    monkeypatch.setattr(law,'verify_deployed_bundle',lambda *a:None)
    assert c.dispatch()['glue_invocations']==1
    calls=[]
    manifest={'source_evidence':c.decision['law_decision']['source'],'storage_review':{'reviewer':'team','review_ref':'reviewed input evidence','storage_review_ref':'rights review'}}
    pin={'candidate_key':'candidate','candidate_sha256':p.digest(manifest)}
    def law_runner(*args,**kwargs):
        calls.append(('law',kwargs['expected']))
        return dict(pin,status='PROCESSED_CANDIDATE_STORED',service_eligible=False)
    result=run_worker(c,tmp_path,calls,law_runner=law_runner)
    assert [x[0] for x in calls]==['direct','law']
    assert result['status']=='REVIEWED_CANDIDATES_COMPLETED_PENDING_REVIEW'
    assert result['law_publication']['candidate_sha256']==pin['candidate_sha256']
    monkeypatch.setattr(law,'load_candidate',lambda *a:manifest)
    config,policy,baseline,current,cp,registry,raw,target,audit,_=c.args
    _, report=coordinator.adopt(config,policy,baseline,cp,registry,raw,target,audit,'2027-01',advancer=lambda *a:(result['candidate_checkpoints'],result['advancement']))
    assert report['law_candidate_pin']==pin and not report['law_checkpoint_advanced']
    with pytest.raises(ValueError,match='MONTHLY_SLOT_ALREADY_CLAIMED'):
        c.dispatch()
    assert len(c.glue.calls)==1


def test_law_unchanged_no_glue(case):
    c=case(set(),'NOT_REVIEWED')
    c.review['law']={'prior':None,'storage_review_ref':'review'}
    c.decision['law_decision']={'action':'UNCHANGED','source':None}
    assert c.dispatch()['status']=='NO_READY_TASKS' and not c.glue.calls


def test_bundle_gate(monkeypatch,tmp_path):
    monkeypatch.setattr(p,'DATA',tmp_path)
    required={'pipelines/law_candidate_update.py','pipelines/run_law_source_replay.py',
              'pipelines/run_monthly_glue_batch.py','pipelines/run_monthly_glue_worker.py',
              *law.replay.fl.TASKS[law.replay.TASK]}
    for n in required:
        path=tmp_path/n;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('# test\n')
    def archive(names):
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w') as z:
            for n in names: z.writestr('data/'+n,b'# test\r\n')
        payload=buf.getvalue()
        t=SimpleNamespace(common={},_head=lambda k:{'ContentLength':len(payload)},client=SimpleNamespace(get_object=lambda **k:{'Body':io.BytesIO(payload)}))
        return t, lambda c:{'bundle_uri':('key',hashlib.sha256(payload).hexdigest())}
    target,artifacts=archive(required)
    law.verify_deployed_bundle(target,{'connections':[]},artifacts)
    target,artifacts=archive(required-{'pipelines/law_candidate_update.py'})
    with pytest.raises(ValueError,match='LAW_WORKER_UPGRADE_REQUIRED'):
        law.verify_deployed_bundle(target,{'connections':[]},artifacts)
