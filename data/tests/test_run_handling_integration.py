from data.pipelines import run_handling_integration as integration


def allowed():
    return {'public_rental_notices': {'domain': 'policy', 'storage_policy': 'allowed', 'approval_ref': 'test-ref'}}


def test_only_completed_scope():
    assert set(integration.RUNS) == {'youth_policy', 'loan_products', 'public_rental_notices'}
    assert set(integration.DEFERRED).isdisjoint(integration.RUNS)


def test_curated_policy_is_blocked():
    for dataset in ('youth_policy', 'loan_products'):
        assert integration.storage_state(dataset, allowed()) == 'BLOCKED_SOURCE_STORAGE_APPROVAL'


def test_missing_or_unapproved_registry():
    for registry in ({}, {'public_rental_notices': {'domain': 'policy', 'storage_policy': 'allowed'}}):
        assert integration.storage_state('public_rental_notices', registry) == 'BLOCKED_SOURCE_STORAGE_APPROVAL'


def fake_snapshot(dataset, run, root):
    return ({'status': 'VERIFIED_PENDING_APPROVAL', 'quality': 'WARNING', 'outputs': 3}, {}, {})


def test_local_mode_never_connects(monkeypatch, tmp_path):
    monkeypatch.setattr(integration, 'snapshot', fake_snapshot)
    def fail():
        raise AssertionError('Unexpected connection')
    row = integration.run_one('public_rental_notices', 'r1', root=tmp_path, registry=allowed(), connect=fail)
    assert row['storage_status'] == 'SOURCE_STORAGE_POLICY_ALLOWED'
    assert row['service_eligible'] is False


def test_unapproved_dataset_never_connects(monkeypatch, tmp_path):
    monkeypatch.setattr(integration, 'snapshot', fake_snapshot)
    def fail():
        raise AssertionError('Unexpected connection')
    row = integration.run_one('loan_products', 'r1', root=tmp_path, registry=allowed(), store=True, connect=fail)
    assert row['storage_status'] == 'BLOCKED_SOURCE_STORAGE_APPROVAL'


def test_failed_audit_never_connects(monkeypatch, tmp_path):
    def blocked(*args, **kwargs):
        raise ValueError('INPUT_INTEGRITY_FAILED')
    monkeypatch.setattr(integration, 'snapshot', blocked)
    def fail():
        raise AssertionError('Unexpected connection')
    row = integration.run_one('public_rental_notices', 'r1', root=tmp_path, registry=allowed(), store=True, connect=fail)
    assert row['local_status'] == 'BLOCKED'
    assert row['storage_status'] == 'FAILED'
    assert row['reason'] == 'INPUT_INTEGRITY_FAILED'


def test_approved_storage_uses_existing_publisher(monkeypatch, tmp_path):
    monkeypatch.setattr(integration, 'snapshot', fake_snapshot)
    calls = []
    def publish(*args):
        calls.append(args)
        return 'processed/candidates/policy/public_rental_notices/runs/test/manifest.json'
    monkeypatch.setattr(integration, 'publish_public_rental', publish)
    row = integration.run_one('public_rental_notices', 'r1', root=tmp_path, registry=allowed(), store=True, connect=lambda: ('raw', 'processed'))
    assert row['storage_status'] == 'PROCESSED_CANDIDATE_STORED'
    assert row['service_eligible'] is False
    assert len(calls) == 1


KEY = 'processed/candidates/finance/base_rate_history/runs/20261223T034310Z_9e196157a5b944668f9e256d7d4b5c85/manifest.json'


def candidate_manifest():
    return {'dataset_id': 'base_rate_history', 'domain': 'finance', 'run_id': KEY.split('/')[-2],
            'status': 'PROCESSED_CANDIDATE', 'service_eligible': False,
            'files': [{'key': 'processed/candidates/finance/base_rate_history/objects/' + 'a'*64 + '/base_rate_history.parquet',
                       'sha256': 'a'*64, 'bytes': 123}]}


def test_existing_candidate_is_read_only():
    checks = []
    manifest = candidate_manifest()
    row = integration.verify_existing_candidate(object(), KEY, read_manifest=lambda *_: manifest,
                                                check_ref=lambda *args: checks.append(args))
    assert row['storage_status'] == 'EXISTING_CANDIDATE_VERIFIED'
    assert row['service_eligible'] is False
    assert row['source_approval_revalidated'] is False
    assert len(checks) == 1


def test_existing_candidate_checksum_failure():
    def fail(*args):
        raise ValueError('OBJECT_MISSING_OR_CHECKSUM_MISMATCH')
    row = integration.verify_existing_candidate(None, KEY, read_manifest=lambda *_: candidate_manifest(), check_ref=fail)
    assert row['storage_status'] == 'FAILED'
    assert row['reason'] == 'OBJECT_MISSING_OR_CHECKSUM_MISMATCH'


def test_existing_candidate_rejects_service_status():
    manifest = candidate_manifest()
    manifest['service_eligible'] = True
    row = integration.verify_existing_candidate(None, KEY, read_manifest=lambda *_: manifest, check_ref=lambda *_: None)
    assert row['storage_status'] == 'FAILED'


def test_existing_candidate_rejects_duplicate_object():
    manifest = candidate_manifest()
    manifest['files'] *= 2
    row = integration.verify_existing_candidate(None, KEY, read_manifest=lambda *_: manifest, check_ref=lambda *_: None)
    assert row['reason'] == 'CANDIDATE_DUPLICATE_OBJECT'


def test_index_rejects_duplicate_dataset(tmp_path):
    import json
    import pytest
    path = tmp_path / integration.CANDIDATE_INDEX
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({'version': 1, 'manifest_keys': [KEY, KEY]}), encoding='utf-8')
    with pytest.raises(ValueError, match='DUPLICATE_CANDIDATE_DATASET'):
        integration.candidate_keys(tmp_path)
