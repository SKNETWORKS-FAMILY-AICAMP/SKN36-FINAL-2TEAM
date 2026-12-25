from copy import deepcopy
from types import SimpleNamespace

import pytest

from data.pipelines import resume_update_batch as recovery
from data.pipelines import run_update_batch as batch
from data.pipelines.plan_update_batch import digest
from data.pipelines.update_batch_lock import batch_lock
from test_run_update_batch import fixture, TASK, NEW_KEY, NEW_FP


def example(status='FAILED'):
    config, baseline, current, cp = fixture()
    plan = batch.build(config, baseline, current, cp)
    row = {'status': status, 'service_eligible': False, 'reason': 'TestFailure'}
    report = {'version': 1, 'scope': 'LOCAL_PREPARATION_NOT_PUBLISHED_CHECKPOINT',
              'plan_sha256': digest(plan), 'results': {TASK: row}, 'glue_invocations': 0,
              's3_written': False, 'rds_written': False, 'service_eligible': False}
    return plan, report, current


def prepared():
    return {'status': 'PREPARED_LOCAL_CANDIDATE', 'service_eligible': False,
            'raw_manifest_key': NEW_KEY, 'source_fingerprint': NEW_FP}


def perform(plan, report, current, folder, worker, saves, check=lambda *_: None):
    return recovery.resume(plan, report, current, {}, None, None,
                           SimpleNamespace(safe_error=lambda e: type(e).__name__), folder,
                           worker=worker, check_files=check, save=lambda r: saves.append(deepcopy(r)))


def test_success_is_not_reexecuted(tmp_path):
    p, r, c = example()
    r['results'][TASK] = prepared()
    checks = []
    def fail(*_):
        pytest.fail('successful task rerun')
    result = perform(p, r, c, tmp_path, fail, [], lambda *args: checks.append(args))
    assert result['results'][TASK] == prepared() and len(checks) == 1
    assert not result['recovery_attempts']


def test_retry_archives_failed_workspace_and_preserves_reason(tmp_path):
    p, r, c = example()
    old = tmp_path / TASK
    old.mkdir()
    (old / 'partial.txt').write_text('evidence')
    saves = []
    def worker(*args):
        assert not old.exists()
        assert saves[-1]['results'][TASK]['status'] == 'RECOVERY_RUNNING'
        assert saves[-1]['recovery_attempts'][TASK] == 1
        old.mkdir()
        return prepared()
    result = perform(p, r, c, tmp_path, worker, saves)
    assert result['results'][TASK] == prepared()
    assert result['recovery_previous_results'][TASK]['reason'] == 'TestFailure'
    assert (tmp_path / 'failed_attempts' / TASK / 'initial_attempt/partial.txt').read_text() == 'evidence'
    assert len(saves) == 2 and not result['s3_written']


def test_missing_result_is_eligible(tmp_path):
    p, r, c = example()
    r['results'].clear()
    result = perform(p, r, c, tmp_path, lambda *_: prepared(), [])
    assert result['results'][TASK] == prepared()
    assert result['recovery_previous_results'][TASK] is None


def test_failed_retry_never_retries_again(tmp_path):
    p, r, c = example()
    def fail(*_):
        raise RuntimeError('private message')
    result = perform(p, r, c, tmp_path, fail, [])
    assert result['results'][TASK]['reason'] == 'RuntimeError'
    assert recovery.recovery_plan(p, result, tmp_path) == {TASK: 'RETRY_EXHAUSTED'}
    def never(*_):
        pytest.fail('retry limit ignored')
    assert perform(p, result, c, tmp_path, never, []) == result


def test_interrupted_retry_budget_remains_consumed(tmp_path):
    p, r, c = example()
    saves = []
    def interrupted(*_):
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        perform(p, r, c, tmp_path, interrupted, saves)
    assert recovery.recovery_plan(p, saves[-1], tmp_path) == {TASK: 'RETRY_EXHAUSTED'}


def test_prepared_artifact_corruption_blocks(tmp_path):
    p, r, _ = example()
    r['results'][TASK] = prepared()
    def check(*_):
        raise ValueError('OUTPUT_DIGEST_MISMATCH')
    with pytest.raises(ValueError, match='OUTPUT_DIGEST_MISMATCH'):
        recovery.recovery_plan(p, r, tmp_path, check_files=check)


def test_publication_already_started_blocks_mutation(tmp_path):
    p, r, _ = example()
    (tmp_path / 'publication_attempts').mkdir()
    with pytest.raises(ValueError, match='PUBLICATION_ALREADY_STARTED'):
        recovery.recovery_plan(p, r, tmp_path)


def test_plan_mismatch_blocks(tmp_path):
    p, r, _ = example()
    r['plan_sha256'] = 'invalid'
    with pytest.raises(ValueError, match='EXECUTION_REPORT_MISMATCH'):
        recovery.recovery_plan(p, r, tmp_path)


def test_recovery_rejects_wrong_source(tmp_path):
    p, r, c = example()
    result = perform(p, r, c, tmp_path, lambda *_: {**prepared(), 'raw_manifest_key': 'different'}, [])
    assert result['results'][TASK]['status'] == 'FAILED'


def test_lock_excludes_second_writer_and_releases(tmp_path):
    with batch_lock(tmp_path):
        with pytest.raises(ValueError, match='BATCH_LOCKED_REVIEW_REQUIRED'):
            with batch_lock(tmp_path):
                pytest.fail('concurrent mutation')
    with batch_lock(tmp_path):
        assert (tmp_path / '.batch_mutation.lock').is_dir()
    assert not (tmp_path / '.batch_mutation.lock').exists()


def test_lock_releases_on_exception(tmp_path):
    with pytest.raises(RuntimeError):
        with batch_lock(tmp_path):
            raise RuntimeError
    assert not (tmp_path / '.batch_mutation.lock').exists()


def test_mixed_batch_reuses_success_and_retries_only_failure(tmp_path):
    config, baseline, current, cp = fixture()
    other = 'public_rental_notices'
    config['tasks'][other] = ['raw:' + other]
    old_key = cp['tasks'][TASK]['raw_manifest_key'].replace('raw/finance/bok_base_rate', 'raw/policy/public_rental_notices')
    new_key = NEW_KEY.replace('raw/finance/bok_base_rate', 'raw/policy/public_rental_notices')
    old_fp = cp['tasks'][TASK]['source_fingerprint']
    for obs in (baseline, current):
        obs['graph_sha256'] = digest(config)
        obs['sources'][other] = {'status': 'OBSERVED', 'snapshots': {old_fp: [old_key]}}
    current['sources'][other]['snapshots'][NEW_FP] = [new_key]
    cp.update(graph_sha256=digest(config), observation_sha256=digest(baseline))
    cp['tasks'][other] = {**cp['tasks'][TASK], 'task': other, 'source_id': other, 'raw_manifest_key': old_key}
    plan = batch.build(config, baseline, current, cp)
    _, report, _ = example()
    report.update(plan_sha256=digest(plan), results={TASK: prepared(), other: {'status': 'FAILED', 'service_eligible': False}})
    calls = []
    def worker(task, *_):
        calls.append(task)
        return {**prepared(), 'raw_manifest_key': new_key}
    result = perform(plan, report, current, tmp_path, worker, [])
    assert calls == [other]
    assert result['results'][TASK] == report['results'][TASK]
    assert result['results'][other]['status'] == 'PREPARED_LOCAL_CANDIDATE'
