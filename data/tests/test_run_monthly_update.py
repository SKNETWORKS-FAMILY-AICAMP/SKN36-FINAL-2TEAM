from copy import deepcopy
from types import SimpleNamespace
import json

import pytest

from data.pipelines import run_monthly_update as u
from test_plan_collection_schedule import fixture
from test_run_monthly_glue_batch import NOW, DEPLOYMENT, Glue
from test_run_monthly_update_collection import Storage, example
from test_run_monthly_glue_worker import setup, invoke


def test_dry_overview_reports_remaining_scope():
    result = u.overview(*fixture(), now=NOW)
    assert result['status'] == 'PILOT_COLLECTION_REVIEW_REQUIRED'
    assert len(result['manual_review_sources']) == 38 and len(result['task_status']) == 21
    assert result['glue_invocations'] == 0 and not result['full_pipeline_ready']


def run_case(*, unchanged=False, fail=False, bad_job=False, wrong_bucket=False, outside=False):
    f, registry, post, audit = example()
    if unchanged:
        for source in u.schedule.PILOT:
            old = f[3]['sources'][source]['snapshots']['a'*64]
            domain = registry[source]['domain']
            post['sources'][source]['snapshots'] = {'a'*64: old + [f'raw/{domain}/{source}/runs/20270101T000000Z_'+'b'*32+'/manifest.json']}
    raw = SimpleNamespace(common={'Bucket': DEPLOYMENT['raw_bucket'], 'ExpectedBucketOwner': DEPLOYMENT['owner']})
    target = Storage(); target.common = {'Bucket': DEPLOYMENT['processed_bucket'], 'ExpectedBucketOwner': DEPLOYMENT['owner']}
    if wrong_bucket:
        raw.common['Bucket'] = 'wrong'
    glue = Glue()
    if bad_job:
        glue.job['Timeout'] = 99
    saved, calls = {}, []
    live = f[3]
    def observer(*args, **kwargs):
        calls.append('observe')
        return live if calls.count('observe') == 1 else post
    original = audit.read_manifest
    audit.read_manifest = lambda storage, key: json.loads(target.objects[key]['Body']) if storage is target else original(storage, key)
    def collect_batch(*args, **kwargs):
        if unchanged:
            # Receipt already represents content-identical collection; no dispatcher writes.
            calls.append('collect')
            return {'status':'COLLECTION_VERIFIED'}, post
        def collect(source, repo):
            calls.append(source)
            if fail: raise RuntimeError()
        return u.collection.execute(*args, **kwargs, worker=collect, preflight=lambda *a, **k: None)
    def dispatch(*args, **kwargs):
        return u.guard.dispatch(*args, **kwargs, verifier=lambda *a: None)
    def invoke_case():
        return u.execute(*f, registry, raw, target, audit, glue,
                         deployment=deepcopy(DEPLOYMENT), repo=None,
                         clock=lambda: NOW.replace(day=2) if outside else NOW,
                         save=lambda k, v: saved.update({k: v}), observe=observer,
                         collect_batch=collect_batch, dispatch=dispatch)
    return invoke_case, calls, saved, glue, target


def test_one_collection_and_one_dispatch():
    run, calls, saved, glue, target = run_case()
    result = run()
    assert result['status'] == 'GLUE_SUBMITTED_NOT_COMPLETED'
    assert len(glue.calls) == 1 and len(target.objects) == 4
    assert all(calls.count(source) == 1 for source in u.schedule.PILOT)
    assert saved['post_collection_observation'] and saved['dispatch_result'] == result


def test_no_changes_no_glue():
    run, calls, _, glue, _ = run_case(unchanged=True)
    result = run()
    assert result['status'] == 'NO_READY_TASKS' and not glue.calls


def test_partial_collection_blocks_dispatch():
    run, _, saved, glue, _ = run_case(fail=True)
    assert run()['status'] == 'COLLECTION_REVIEW_REQUIRED' and not glue.calls
    assert saved['collection_result']['status'] == 'REVIEW_REQUIRED'


@pytest.mark.parametrize('kwargs,match', [({'bad_job': True},'GLUE_JOB_CONFIGURATION_MISMATCH'),
    ({'wrong_bucket':True},'DEPLOYMENT_STORAGE_MISMATCH'), ({'outside':True},'MONTHLY_PILOT_NOT_READY')])
def test_block_before_collect(kwargs, match):
    run, calls, _, glue, target = run_case(**kwargs)
    with pytest.raises(ValueError, match=match):
        run()
    assert not calls and not glue.calls and not target.objects


def adoption_case(tmp_path):
    s = setup()
    case, key, claim = s
    result = invoke(s, tmp_path, [])
    config, policy, baseline, current, cp, registry, raw, target, audit, _ = case
    def advancer(*args):
        return deepcopy(result['candidate_checkpoints']), deepcopy(result['advancement'])
    return (config, policy, baseline, cp, registry, raw, target, audit, NOW.strftime('%Y-%m')), result, advancer


def test_adopt_verifies_receipt_without_writes(tmp_path):
    args, result, advancer = adoption_case(tmp_path)
    before = deepcopy(args[6].objects)
    updated, report = u.adopt(*args, advancer=advancer)
    assert updated == result['candidate_checkpoints']
    assert report['status'] == 'DIRECT_CHECKPOINTS_VERIFIED_PENDING_DOWNSTREAM'
    assert report['pending_downstream'] and not report['global_checkpoint_advanced']
    assert args[6].objects == before


def test_adopt_rejects_changed_context(tmp_path):
    args, _, advancer = adoption_case(tmp_path)
    args[3]['extra'] = True
    with pytest.raises(ValueError, match='ADOPTION_CONTEXT_MISMATCH'):
        u.adopt(*args, advancer=advancer)


def test_adopt_rejects_unverified_checkpoint(tmp_path):
    args, _, _ = adoption_case(tmp_path)
    with pytest.raises(ValueError, match='WORKER_CHECKPOINT_RECHECK_FAILED'):
        u.adopt(*args, advancer=lambda *a: ({}, {}))


def test_adopt_rejects_partial_worker(tmp_path):
    args, result, advancer = adoption_case(tmp_path)
    result['status'] = 'PARTIAL_FAILURE_REVIEW_REQUIRED'
    key = 'control/update_batches/monthly/'+args[-1]+'/worker_result.json'
    args[6].objects[key]['Body'] = json.dumps(result).encode()
    with pytest.raises(ValueError, match='WORKER_RESULT_REVIEW_REQUIRED'):
        u.adopt(*args, advancer=advancer)
