from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from data.pipelines import advance_update_checkpoints as advance
from data.pipelines import publish_update_batch as pub
from data.pipelines import run_update_batch as batch
from data.pipelines import plan_update_batch as planner
from test_run_update_batch import fixture, TASK, SOURCE, NEW_KEY, NEW_FP, NEW_REF


def case():
    config, baseline, current, checkpoints = fixture()
    plan = batch.build(config, baseline, current, checkpoints)
    raw_digest = 'e' * 64
    prepared = {'status': 'PREPARED_LOCAL_CANDIDATE', 'raw_manifest_key': NEW_KEY,
                'source_fingerprint': NEW_FP, 'raw_document_digest': raw_digest,
                'source_ref': NEW_REF, 'validation': {'status': 'PASS'},
                'artifacts': [{'path': 'data/storage/processed/.staging/finance_legal/base_rate_history.parquet',
                               'sha256': 'f'*64, 'bytes': 99, 'rows': 3}], 'service_eligible': False}
    registry = {SOURCE: {'approval_ref': 'review'}}
    key, doc = pub.document(TASK, prepared, 'review', [(Path(e['path']), e) for e in prepared['artifacts']])
    cp = {**checkpoints['tasks'][TASK], 'candidate_manifest_key': key, 'candidate_document_digest': planner.digest(doc),
          'raw_document_digest': raw_digest, 'raw_manifest_key': NEW_KEY, 'source_fingerprint': NEW_FP}
    execution = {'version': 1, 'scope': 'LOCAL_PREPARATION_NOT_PUBLISHED_CHECKPOINT', 'plan_sha256': planner.digest(plan),
                 'service_eligible': False, 's3_written': False, 'rds_written': False, 'glue_invocations': 0,
                 'results': {TASK: prepared}}
    publication = {'version': 1, 'scope': 'PARTIAL_DIRECT_CANDIDATE_PUBLICATION_NOT_GLOBAL_CHECKPOINT',
                   'plan_sha256': planner.digest(plan), 'execution_report_sha256': planner.digest(execution),
                   'service_eligible': False, 'global_checkpoint_advanced': False, 'rds_written': False,
                   'glue_invocations': 0, 'pending_downstream': ['legal_conversion_rules'],
                   'results': {TASK: {'status': 'PUBLISHED_CHECKPOINT_RECEIPT', 'candidate_manifest_key': key,
                                      'checkpoint': deepcopy(cp), 'service_eligible': False}}}
    audit = SimpleNamespace(safe_error=lambda e: str(e))
    return (config, baseline, current, checkpoints, plan, execution, publication, registry, None, None, audit), cp


def test_success_skips_reprocessing_but_retains_downstream():
    args, cp = case()
    result, report = advance.advance(*args, rebind=lambda *_: cp)
    c, b, cur, old = args[:4]
    assert result['tasks'][TASK] == cp
    assert result['observation_sha256'] == old['observation_sha256']
    assert old['tasks'][TASK] != cp
    assert report['remaining_ready_tasks'] == []
    assert report['pending_downstream'] == ['legal_conversion_rules']
    assert not report['global_checkpoint_advanced']
    assert batch.build(c, b, cur, result)['tasks'][TASK]['status'] == 'UNCHANGED'


def test_failed_publication_leaves_checkpoint_and_retry():
    args, _ = case()
    args[6]['results'][TASK] = {'status': 'FAILED'}
    result, report = advance.advance(*args, rebind=lambda *_: pytest.fail('unexpected network call'))
    assert result['tasks'] == args[3]['tasks']
    assert report['remaining_ready_tasks'] == [TASK]


def test_remote_mismatch_blocks():
    args, cp = case()
    result, report = advance.advance(*args, rebind=lambda *_: {**cp, 'source_fingerprint': '0'*64})
    assert result['tasks'] == args[3]['tasks']
    assert report['outcomes'][TASK] == 'BLOCKED_RECEIPT_BINDING_MISMATCH'


def test_wrong_candidate_output_blocks_even_when_receipt_matches():
    args, cp = case()
    cp['candidate_document_digest'] = '0'*64
    args[6]['results'][TASK]['checkpoint'] = deepcopy(cp)
    result, report = advance.advance(*args, rebind=lambda *_: cp)
    assert result['tasks'] == args[3]['tasks']
    assert report['outcomes'][TASK] == 'BLOCKED_RECEIPT_OUTPUT_MISMATCH'


def test_publication_not_bound_to_execution_rejected():
    args, cp = case()
    args[6]['execution_report_sha256'] = 'bad'
    with pytest.raises(ValueError, match='PUBLICATION_REPORT_MISMATCH'):
        advance.advance(*args, rebind=lambda *_: cp)


def test_receipt_does_not_authorize_missing_raw():
    args, cp = case()
    result, _ = advance.advance(*args, rebind=lambda *_: cp)
    c, b, cur = args[:3]
    cur['sources'][SOURCE]['snapshots'][NEW_FP] = [NEW_KEY.replace('b'*32, 'a'*32)]
    assert batch.build(c, b, cur, result)['tasks'][TASK]['reason'] == 'CHECKPOINT_RAW_NOT_OBSERVED'


def test_changed_receipt_digest_rejected():
    args, cp = case()
    result, _ = advance.advance(*args, rebind=lambda *_: cp)
    result['applied_receipts'][TASK]['checkpoint_sha256'] = 'bad'
    assert batch.build(*args[:3], result)['tasks'][TASK]['reason'] == 'CHECKPOINT_RAW_NOT_OBSERVED'


def test_next_new_snapshot_is_ready_after_checkpoint_advance():
    args, cp = case()
    result, _ = advance.advance(*args, rebind=lambda *_: cp)
    c, b, cur = args[:3]
    next_key = NEW_KEY.replace('20261224T000000Z', '20261225T000000Z')
    cur['sources'][SOURCE]['snapshots']['1'*64] = [next_key]
    plan = batch.build(c, b, cur, result)
    assert plan['ready_tasks'] == [TASK]
    assert plan['tasks'][TASK]['raw_manifest_key'] == next_key
    assert plan['tasks'][TASK]['previous_checkpoint'] == cp


def test_no_ready_tasks_never_rebinds():
    args, _ = case()
    c, b, _, checkpoints = args[:4]
    plan = batch.build(c, b, b, checkpoints)
    execution = {**args[5], 'plan_sha256': planner.digest(plan), 'results': {}}
    publication = {**args[6], 'plan_sha256': planner.digest(plan), 'execution_report_sha256': planner.digest(execution),
                   'pending_downstream': [], 'results': {}}
    result, report = advance.advance(c, b, b, checkpoints, plan, execution, publication, *args[7:],
                                     rebind=lambda *_: pytest.fail('unexpected network call'))
    assert result['tasks'] == checkpoints['tasks']
    assert not report['outcomes'] and not report['remaining_ready_tasks']
