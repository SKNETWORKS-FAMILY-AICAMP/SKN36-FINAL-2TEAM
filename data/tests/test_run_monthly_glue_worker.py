from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from data.pipelines import run_monthly_glue_worker as w, plan_update_batch as p
from test_run_monthly_glue_batch import setup_case, submit, NOW


def setup(changed=None):
    config, policy, baseline, current, cp, registry, raw, target, audit, glue = case = setup_case(changed)
    submit(case)
    key = w.collection.slot_prefix(NOW) + '/glue_claim.json'
    claim = audit.read_manifest(target, key)
    audit.safe_error = lambda exc: type(exc).__name__
    return case, key, claim


def invoke(setup_result, folder, calls, **kwargs):
    case, key, claim = setup_result
    config, policy, _, _, _, registry, raw, target, audit, _ = case
    def execute(plan, *args, **kw):
        calls.append(('execute', plan['ready_tasks']))
        return {'results': {}}
    def publish(plan, *args, **kw):
        calls.append(('publish', plan['ready_tasks']))
        return {'results': {}}
    def advance(config, baseline, current, cp, plan, *args):
        calls.append(('advance', plan['ready_tasks']))
        return cp, {'outcomes': {t: 'TASK_CHECKPOINT_ADVANCED' for t in plan['ready_tasks']}}
    defaults = dict(verifier=lambda *a: calls.append(('verify', a[0])), executor=execute,
                    publisher=publish, advancer=advance, save=lambda *a: None)
    defaults.update(kwargs)
    return w.run(config, policy, registry, raw, target, audit, key, p.digest(claim), folder, **defaults)


def test_two_tasks_one_worker_no_child_jobs(tmp_path):
    setup_result = setup()
    calls = []
    out = invoke(setup_result, tmp_path, calls)
    assert [x[0] for x in calls] == ['verify', 'verify', 'execute', 'publish', 'advance']
    assert len(calls[2][1]) == 2
    assert out['status'] == 'DIRECT_TASKS_COMPLETED_DOWNSTREAM_PENDING'
    assert 'legal_conversion_rules' in out['pending_downstream']
    assert out['additional_glue_invocations'] == 0
    assert not out['rds_written'] and not out['service_eligible'] and not out['global_checkpoint_advanced']
    assert len(setup_result[0][-1].calls) == 1


def test_one_changed_task(tmp_path):
    calls = []
    invoke(setup({'bok_base_rate'}), tmp_path, calls)
    assert calls[1] == ('execute', ['base_rate_history'])


def test_duplicate_claim_blocks_processing(tmp_path):
    s = setup(); invoke(s, tmp_path, [])
    calls = []
    with pytest.raises(ValueError, match='MONTHLY_SLOT_ALREADY_CLAIMED'):
        invoke(s, tmp_path, calls)
    assert all(c[0] == 'verify' for c in calls)


def test_wrong_digest_blocks(tmp_path):
    case, key, claim = setup()
    claim = deepcopy(claim); claim['month'] = '2028-01'
    calls = []
    with pytest.raises(ValueError, match='WORKER_CLAIM_MISMATCH'):
        invoke((case, key, claim), tmp_path, calls)
    assert calls == []


def test_context_tampering_blocks_even_if_digest_matches(tmp_path):
    case, key, claim = setup()
    claim['context']['current']['created_at'] = 'tampered'
    case[7].objects[key]['Body'] = json.dumps(claim).encode()
    with pytest.raises(ValueError, match='CLAIM_PLAN_MISMATCH'):
        invoke((case, key, claim), tmp_path, [])


def test_preflight_failure_no_worker_claim(tmp_path):
    s = setup()
    def fail(*a): raise ValueError('RAW_CHECKSUM_CHANGED')
    with pytest.raises(ValueError, match='RAW_CHECKSUM_CHANGED'):
        invoke(s, tmp_path, [], verifier=fail)
    assert not any(k.endswith('/worker_claim.json') for k in s[0][7].objects)


def test_execution_exception_records_failure(tmp_path):
    def fail(*a, **k): raise RuntimeError('secret not logged')
    out = invoke(setup(), tmp_path, [], executor=fail)
    assert out['status'] == 'WORKER_FAILED_REVIEW_REQUIRED' and out['reason'] == 'RuntimeError'
    assert 'candidate_checkpoints' not in out


def test_partial_advancement_not_success(tmp_path):
    def partial(config, baseline, current, cp, plan, *args):
        return cp, {'outcomes': {'base_rate_history': 'TASK_CHECKPOINT_ADVANCED', 'public_rental_notices': 'PUBLICATION_REQUIRED'}}
    out = invoke(setup(), tmp_path, [], advancer=partial)
    assert out['status'] == 'PARTIAL_FAILURE_REVIEW_REQUIRED'
    assert not out['global_checkpoint_advanced']


def test_unexpected_claim_key_rejected():
    with pytest.raises(ValueError, match='INVALID_WORKER_ARGUMENT'):
        w.verify_claim(None, None, None, None, None, 'raw/test/manifest.json', 'a'*64)
