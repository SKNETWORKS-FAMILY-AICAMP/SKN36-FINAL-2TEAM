from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from data.pipelines import run_update_batch as batch
from data.pipelines import bind_update_checkpoints as bind
from data.pipelines.plan_update_batch import digest, fingerprint


TASK = 'base_rate_history'
SOURCE = 'bok_base_rate'
PREFIX = 'raw/finance/bok_base_rate'
OLD_RUN = '20261223T000000Z_' + 'a'*32
NEW_RUN = '20261224T000000Z_' + 'b'*32
OLD_KEY = f'{PREFIX}/runs/{OLD_RUN}/manifest.json'
NEW_KEY = f'{PREFIX}/runs/{NEW_RUN}/manifest.json'
OLD_REF = {'key': f'{PREFIX}/objects/' + 'c'*64 + '/bok_base_rate.csv', 'sha256': 'c'*64, 'bytes': 10}
NEW_REF = {'key': f'{PREFIX}/objects/' + 'd'*64 + '/bok_base_rate.csv', 'sha256': 'd'*64, 'bytes': 11}
OLD_FP, NEW_FP = fingerprint([OLD_REF]), fingerprint([NEW_REF])


def fixture():
    config = {'version': 1, 'tasks': {TASK: ['raw:' + SOURCE], 'legal_conversion_rules': [TASK]}}
    baseline = {'version': 1, 'scope': 'RAW_OBSERVATION_NOT_APPLIED_CHECKPOINT', 'graph_sha256': digest(config),
                'sources': {SOURCE: {'status': 'OBSERVED', 'snapshots': {OLD_FP: [OLD_KEY]}}}}
    cp = {'status': 'CANDIDATE_CHECKPOINT_BOUND', 'task': TASK, 'source_id': SOURCE, 'service_eligible': False,
          'raw_manifest_key': OLD_KEY, 'source_fingerprint': OLD_FP, 'candidate_manifest_key': 'previous-candidate'}
    checkpoints = {'version': 1, 'scope': 'CANDIDATE_CHECKPOINTS_NOT_APPLIED_SERVICE_STATE',
                   'graph_sha256': digest(config), 'observation_sha256': digest(baseline),
                   'service_eligible': False, 's3_written': False,
                   'tasks': {TASK: cp, 'legal_conversion_rules': {'status': 'ADAPTER_OR_DEPENDENCY_BINDING_REQUIRED'}}}
    current = deepcopy(baseline)
    current['sources'][SOURCE]['snapshots'][NEW_FP] = [NEW_KEY]
    return config, baseline, current, checkpoints


def test_no_change():
    c, b, _, cp = fixture()
    plan = batch.build(c, b, b, cp)
    assert plan['ready_tasks'] == []
    assert plan['proposed_local_batches'] == plan['glue_invocations'] == 0
    assert plan['tasks'][TASK]['status'] == 'UNCHANGED'


def test_same_bytes_new_manifest_no_execution():
    c, b, _, cp = fixture()
    cur = deepcopy(b)
    cur['sources'][SOURCE]['snapshots'][OLD_FP].append(NEW_KEY)
    assert batch.build(c, b, cur, cp)['tasks'][TASK]['status'] == 'UNCHANGED'


def test_new_input_plans_single_direct_task_and_marks_downstream():
    c, b, cur, cp = fixture()
    plan = batch.build(c, b, cur, cp)
    assert plan['ready_tasks'] == [TASK]
    assert plan['tasks'][TASK]['raw_manifest_key'] == NEW_KEY
    assert plan['tasks']['legal_conversion_rules']['status'] == 'ADAPTER_REQUIRED'
    assert plan['proposed_local_batches'] == 1 and not plan['full_pipeline_ready']


def test_preexisting_unapplied_snapshot_not_silently_skipped():
    c, _, cur, cp = fixture()
    cp['observation_sha256'] = digest(cur)
    plan = batch.build(c, cur, cur, cp)
    assert plan['tasks'][TASK]['reason'] == 'UNAPPLIED_BASELINE_SNAPSHOT_REVIEW'
    assert not plan['ready_tasks']
    assert 'legal_conversion_rules' in plan['affected_tasks']


def test_ambiguous_newest_snapshot_blocks():
    c, b, cur, cp = fixture()
    cur['sources'][SOURCE]['snapshots']['e'*64] = [NEW_KEY.replace('b'*32, 'f'*32)]
    assert batch.build(c, b, cur, cp)['tasks'][TASK]['reason'] == 'AMBIGUOUS_NEWEST_RAW_SNAPSHOT'


def test_removed_manifest_blocks_even_if_same_content_exists():
    c, b, cur, cp = fixture()
    cur['sources'][SOURCE]['snapshots'][OLD_FP] = [NEW_KEY.replace('b'*32, 'f'*32)]
    assert batch.build(c, b, cur, cp)['tasks'][TASK]['reason'] == 'CHECKPOINT_RAW_NOT_OBSERVED'


def test_mismatched_checkpoint_scope():
    c, b, cur, cp = fixture()
    cp['observation_sha256'] = 'bad'
    with pytest.raises(ValueError, match='CHECKPOINT_SCOPE_MISMATCH'):
        batch.build(c, b, cur, cp)


def test_missing_source_not_unchanged():
    c, b, cur, cp = fixture()
    cur['sources'][SOURCE] = {'status': 'RAW_MISSING', 'snapshots': {}}
    assert batch.build(c, b, cur, cp)['tasks'][TASK]['reason'] == 'RAW_MISSING'


def test_two_direct_tasks_one_batch():
    c, b, cur, cp = fixture()
    task = source = 'public_rental_notices'
    c['tasks'][task] = ['raw:' + source]
    old = OLD_KEY.replace(PREFIX, 'raw/policy/public_rental_notices')
    new = NEW_KEY.replace(PREFIX, 'raw/policy/public_rental_notices')
    for obs in (b, cur):
        obs['graph_sha256'] = digest(c)
        obs['sources'][source] = {'status': 'OBSERVED', 'snapshots': {OLD_FP: [old]}}
    cur['sources'][source]['snapshots'][NEW_FP] = [new]
    cp.update(graph_sha256=digest(c), observation_sha256=digest(b))
    cp['tasks'][task] = {**cp['tasks'][TASK], 'task': task, 'source_id': source, 'raw_manifest_key': old}
    result = batch.build(c, b, cur, cp)
    assert set(result['ready_tasks']) == {TASK, task}
    assert result['proposed_local_batches'] == 1


def verified_fixture(monkeypatch):
    c, b, cur, cp = fixture()
    plan = batch.build(c, b, cur, cp)
    monkeypatch.setattr(bind, 'bind_one', lambda *_: cp['tasks'][TASK])
    raw_doc = {'dataset_id': SOURCE, 'run_id': NEW_RUN, 'mode': 'collect', 'status': 'RAW_STORED',
               'service_eligible': False, 'storage_approval_ref': 'review', 'files': [NEW_REF]}
    registry = {SOURCE: {'domain': 'finance', 'storage_policy': 'allowed', 'approval_ref': 'review'}}
    audit = SimpleNamespace(audit_run=lambda *_: {'status': 'VERIFIED'}, read_manifest=lambda *_: raw_doc,
                            check_ref=lambda *_: None, safe_error=lambda e: str(e))
    return plan, cur, registry, raw_doc, audit


def test_preflight_verified_exact_manifest(monkeypatch):
    p, cur, reg, doc, audit = verified_fixture(monkeypatch)
    assert batch.verify_task(TASK, p['tasks'][TASK], cur, reg, None, None, audit) == (doc, NEW_REF)


@pytest.mark.parametrize('field,value,reason', [('mode', 'local_backfill', 'BACKFILL_OR_HISTORICAL_REVIEW_REQUIRED'),
    ('storage_approval_ref', 'old', 'RAW_STORAGE_APPROVAL_CHANGED'), ('files', [OLD_REF], 'RAW_FINGERPRINT_CHANGED'),
    ('service_eligible', True, 'RAW_MANIFEST_MISMATCH')])
def test_preflight_blocks_mismatch(monkeypatch, field, value, reason):
    p, cur, reg, doc, audit = verified_fixture(monkeypatch)
    doc[field] = value
    with pytest.raises(ValueError, match=reason):
        batch.verify_task(TASK, p['tasks'][TASK], cur, reg, None, None, audit)


def test_success_records_prepared_not_applied(monkeypatch, tmp_path):
    p, cur, reg, doc, audit = verified_fixture(monkeypatch)
    reports = []
    result = batch.execute(p, cur, reg, None, None, audit, tmp_path, save=lambda r: reports.append(deepcopy(r)),
                           adapter=lambda *a: ({'status': 'PASS'}, [{'sha256': 'c'*64, 'bytes': 100}]))
    assert len(reports) == 2
    assert result['results'][TASK]['status'] == 'PREPARED_LOCAL_CANDIDATE'
    assert result['glue_invocations'] == 0 and not result['s3_written'] and not result['service_eligible']


def test_preflight_failure_never_runs_adapter(monkeypatch, tmp_path):
    p, cur, reg, doc, audit = verified_fixture(monkeypatch)
    doc['mode'] = 'backfill'
    def fail(*_):
        pytest.fail('adapter must not run')
    result = batch.execute(p, cur, reg, None, None, audit, tmp_path, save=lambda r: None, adapter=fail)
    assert result['results'][TASK]['status'] == 'FAILED'


def test_adapter_failure_not_success(monkeypatch, tmp_path):
    p, cur, reg, doc, audit = verified_fixture(monkeypatch)
    def fail(*_):
        raise RuntimeError('adapter error')
    result = batch.execute(p, cur, reg, None, None, audit, tmp_path, save=lambda r: None, adapter=fail)
    assert result['results'][TASK]['status'] == 'FAILED'
    assert result['s3_written'] is False
