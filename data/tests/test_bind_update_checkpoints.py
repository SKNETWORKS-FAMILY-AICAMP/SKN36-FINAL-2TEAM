from copy import deepcopy
from types import SimpleNamespace

import pytest

from data.pipelines import bind_update_checkpoints as b
from data.pipelines.plan_update_batch import digest, fingerprint

RUN = '20261223T000000Z_' + 'a'*32
RAW_PREFIX = 'raw/finance/bok_base_rate'
PREFIX = 'processed/candidates/finance/base_rate_history'
KEY = f'{PREFIX}/runs/{RUN}/manifest.json'
RAW_KEY = f'{RAW_PREFIX}/runs/{RUN}/manifest.json'


def fixture():
    ref = {'key': RAW_PREFIX + '/objects/' + 'b'*64 + '/bok_base_rate.csv', 'sha256': 'b'*64, 'bytes': 10}
    raw = {'dataset_id': 'bok_base_rate', 'run_id': RUN, 'status': 'RAW_STORED', 'service_eligible': False,
           'storage_approval_ref': 'review-1', 'files': [ref]}
    candidate = {'dataset_id': 'base_rate_history', 'domain': 'finance', 'run_id': RUN,
                 'status': 'PROCESSED_CANDIDATE', 'service_eligible': False, 'validation': {'status': 'PASS'},
                 'storage_approval_refs': {'bok_base_rate': 'review-1'},
                 'sources': [{'dataset_id': 'bok_base_rate', 'manifest_key': RAW_KEY, **ref}],
                 'files': [{'key': PREFIX + '/objects/' + 'c'*64 + '/base_rate_history.parquet', 'sha256': 'c'*64, 'bytes': 20}]}
    config = {'version': 1, 'tasks': {'base_rate_history': ['raw:bok_base_rate'], 'downstream': ['base_rate_history']}}
    observation = {'version': 1, 'scope': 'RAW_OBSERVATION_NOT_APPLIED_CHECKPOINT', 'graph_sha256': digest(config),
                   'sources': {'bok_base_rate': {'status': 'OBSERVED', 'snapshots': {fingerprint([ref]): [RAW_KEY]}}}}
    registry = {'bok_base_rate': {'domain': 'finance', 'storage_policy': 'allowed', 'approval_ref': 'review-1'}}
    audit = SimpleNamespace(read_manifest=lambda _, key: {KEY: candidate, RAW_KEY: raw}[key],
                            audit_run=lambda *args: {'status': 'VERIFIED'}, check_ref=lambda *args: None,
                            safe_error=lambda exc: str(exc))
    return config, observation, registry, candidate, raw, audit


def test_exact_candidate_checkpoint():
    config, obs, reg, _, _, audit = fixture()
    result = b.build(config, obs, [KEY], reg, None, None, audit)
    assert result['bound_tasks'] == ['base_rate_history']
    assert result['tasks']['downstream']['status'] == 'ADAPTER_OR_DEPENDENCY_BINDING_REQUIRED'
    assert result['glue_invocations'] == 0 and result['service_eligible'] is False


@pytest.mark.parametrize('change', ['candidate_approval', 'raw_approval', 'registry', 'extra_raw', 'source_hash', 'source_key', 'service', 'quality', 'observation', 'remote'])
def test_blocks_inconsistent_binding(change):
    config, obs, reg, c, raw, audit = fixture()
    if change == 'candidate_approval': c['storage_approval_refs'] = {}
    elif change == 'raw_approval': raw['storage_approval_ref'] = 'changed'
    elif change == 'registry': reg['bok_base_rate']['storage_policy'] = 'review_required'
    elif change == 'extra_raw': raw['files'].append(deepcopy(raw['files'][0]))
    elif change == 'source_hash': c['sources'][0]['sha256'] = 'd'*64
    elif change == 'source_key': c['sources'][0]['manifest_key'] = KEY
    elif change == 'service': c['service_eligible'] = True
    elif change == 'quality': c['validation']['status'] = 'FAIL'
    elif change == 'observation': obs['sources']['bok_base_rate']['snapshots'] = {'d'*64: [RAW_KEY]}
    elif change == 'remote':
        def fail(*args): raise ValueError('CHECKSUM_MISMATCH')
        audit.check_ref = fail
    result = b.build(config, obs, [KEY], reg, None, None, audit)
    assert result['tasks']['base_rate_history']['status'] == 'CHECKPOINT_BLOCKED'
    assert result['bound_tasks'] == []


def test_duplicate_index_blocks():
    config, obs, reg, _, _, audit = fixture()
    result = b.build(config, obs, [KEY, KEY], reg, None, None, audit)
    assert result['tasks']['base_rate_history']['status'] == 'CANDIDATE_NOT_UNIQUE'


def test_new_observation_does_not_change_applied_binding():
    config, obs, reg, _, _, audit = fixture()
    obs['sources']['bok_base_rate']['snapshots']['e'*64] = [RAW_KEY.replace('a'*32, 'e'*32)]
    result = b.build(config, obs, [KEY], reg, None, None, audit)
    assert result['tasks']['base_rate_history']['source_fingerprint'] != 'e'*64


def test_policy_binding():
    config, obs, reg, candidate, raw, _ = fixture()
    task = source = 'public_rental_notices'
    p = f'processed/candidates/policy/{task}'
    rp = f'raw/policy/{source}'
    key = f'{p}/runs/{RUN}/manifest.json'
    rk = f'{rp}/runs/{RUN}/manifest.json'
    ref = {'key': f'{rp}/objects/' + 'b'*64 + '/public_rental_notices.json', 'sha256': 'b'*64, 'bytes': 10}
    raw.update(dataset_id=source, files=[ref])
    candidate.update(dataset_id=task, domain='policy', validation={'status': 'PENDING_APPROVAL'},
                     storage_approval_refs={source: 'review-1'},
                     sources=[{'dataset_id': source, 'manifest_key': rk, **ref}],
                     files=[{'key': f'{p}/objects/' + 'c'*64 + '/' + name, 'sha256': 'c'*64, 'bytes': 20}
                            for name in b.SPECS[task][3]])
    config['tasks'] = {task: [f'raw:{source}']}
    obs.update(graph_sha256=digest(config), sources={source: {'status': 'OBSERVED', 'snapshots': {fingerprint([ref]): [rk]}}})
    reg = {source: {'domain': 'policy', 'storage_policy': 'allowed', 'approval_ref': 'review-1'}}
    audit = SimpleNamespace(read_manifest=lambda _, k: {key: candidate, rk: raw}[k],
                            audit_run=lambda *args: {'status': 'VERIFIED'}, check_ref=lambda *args: None,
                            safe_error=lambda exc: str(exc))
    result = b.build(config, obs, [key], reg, None, None, audit)
    assert result['bound_tasks'] == [task]
    candidate['files'].pop()
    assert b.build(config, obs, [key], reg, None, None, audit)['bound_tasks'] == []


def test_local_backfill_source_path_is_metadata():
    config, obs, reg, _, raw, audit = fixture()
    raw['files'][0]['source_path'] = 'storage/raw/finance/bok_base_rate.csv'
    assert b.build(config, obs, [KEY], reg, None, None, audit)['bound_tasks'] == ['base_rate_history']
