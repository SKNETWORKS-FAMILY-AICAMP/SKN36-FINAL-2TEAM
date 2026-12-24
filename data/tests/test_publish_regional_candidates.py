import hashlib

import pytest

from data.pipelines.publish_regional_candidates import (
    TABLES, snapshot_plan, review_attestation, candidate_document, publish_one,
)

RUN = '20261224T095711_2287'
SHA = 'a' * 64


def assembly():
    tables = {name: {'path': f'storage/processed/{name}/{filename}', 'sha256': SHA,
                     'bytes': 10, 'rows': 1, 'key': ['id']}
              for name, (_, filename) in TABLES.items()}
    return {'dataset_id': 'regional_recommendation_candidates', 'run_id': RUN,
            'status': 'REGIONAL_CANDIDATE_ASSEMBLED', 'service_eligible': False,
            's3_written': False, 'rds_written': False, 'promotion_performed': False,
            'excluded_datasets': ['security_lights', 'street_lights'],
            'rent_audit': {'status': 'VERIFIED_PENDING_APPROVAL'}, 'housing_policy_status': 'DRAFT',
            'created_at': '2026-12-24T09:57:11+09:00', 'candidate_tables': tables,
            'inputs': [{k: entry[k] for k in ('path', 'sha256', 'bytes')} for entry in tables.values()],
            'outputs': []}


def test_default_blocks_combined_safety_table():
    rows = snapshot_plan(assembly(), RUN)
    assert len(rows) == 9
    assert [r['dataset_id'] for r in rows if r['storage_status'] != 'REVIEW_REQUIRED'] == ['admin_dong_features']


def test_explicit_aggregate_review_selects_all_nine():
    assert all(r['storage_status'] == 'REVIEW_REQUIRED' for r in snapshot_plan(assembly(), RUN, include_safety_aggregates=True))


@pytest.mark.parametrize('field,value', [('service_eligible', True), ('excluded_datasets', []), ('s3_written', True), ('rent_audit', {'status': 'BLOCKED'})])
def test_invalid_snapshot(field, value):
    m = assembly()
    m[field] = value
    with pytest.raises(ValueError):
        snapshot_plan(m, RUN)


@pytest.mark.parametrize('part', ['security_lights', 'street_lights', 'gtfs', 'cctv', 'emergency_bells', 'raw'])
def test_forbidden_path(part):
    m = assembly()
    entry = m['candidate_tables']['admin_region_master']
    entry['path'] = f'storage/{part}/admin_region_master.parquet'
    m['inputs'][0]['path'] = entry['path']
    with pytest.raises(ValueError, match='FORBIDDEN_TABLE_PATH'):
        snapshot_plan(m, RUN)


def test_hash_not_bound_to_evidence():
    m = assembly()
    m['candidate_tables']['admin_region_master']['sha256'] = 'b'*64
    with pytest.raises(ValueError, match='TABLE_NOT_BOUND'):
        snapshot_plan(m, RUN)


@pytest.mark.parametrize('actor,ref,confirm', [(None, 'review', True), ('A', '', True), ('A', 'review', False)])
def test_requires_real_review_reference(actor, ref, confirm):
    with pytest.raises(ValueError):
        review_attestation(actor, ref, confirm)


def test_manifest_identity_stable_and_separate_from_service_approval():
    m = assembly()
    row = snapshot_plan(m, RUN)[0]
    review = review_attestation('reviewer', 'review-note-1', True)
    key, doc = candidate_document(row, m, SHA, review)
    assert (key, doc) == candidate_document(row, m, SHA, review)
    assert key.startswith('processed/candidates/region/admin_region_master/runs/20261224T005711Z_')
    assert doc['service_eligible'] is False
    assert doc['raw_source_identity_independently_revalidated'] is False
    assert candidate_document(row, m, SHA, {**review, 'review_ref': 'review-note-2'})[0] != key


def test_publish_writes_only_exact_candidate_and_manifest(tmp_path):
    m = assembly()
    row = snapshot_plan(m, RUN)[0]
    path = tmp_path / 'data.parquet'
    path.write_bytes(b'candidate')
    row.update(sha256=hashlib.sha256(path.read_bytes()).hexdigest(), bytes=path.stat().st_size)
    class Target:
        def __init__(self): self.objects = {}
        def put(self, key, path, sha, size):
            content = path.read_bytes()
            assert hashlib.sha256(content).hexdigest() == sha and len(content) == size
            if key in self.objects:
                assert self.objects[key] == content
                return 'REUSED'
            self.objects[key] = content
            return 'UPLOADED'
    target = Target()
    def check(target, key, doc):
        assert key in target.objects
        assert doc['files'][0]['key'] in target.objects
    review = review_attestation('reviewer', 'review-note-1', True)
    a = publish_one(target, row, m, SHA, review, path=path, verify_remote=check)
    b = publish_one(target, row, m, SHA, review, path=path, verify_remote=check)
    assert len(target.objects) == 2
    assert a['object_status'] == 'UPLOADED' and b['object_status'] == 'REUSED'
    assert b['manifest_status'] == 'REUSED'


def test_blocked_table_does_not_write():
    m = assembly()
    row = snapshot_plan(m, RUN)[-1]
    with pytest.raises(ValueError, match='TABLE_STORAGE_BLOCKED'):
        publish_one(None, row, m, SHA, {}, path=None, verify_remote=None)


def test_publish_requires_storage_attestation():
    m = assembly()
    row = snapshot_plan(m, RUN)[0]
    with pytest.raises(ValueError, match='EXPLICIT_PRIVATE_S3_REVIEW_REQUIRED'):
        publish_one(None, row, m, SHA, {}, path=None, verify_remote=None)
