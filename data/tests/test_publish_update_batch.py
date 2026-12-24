from copy import deepcopy
from types import SimpleNamespace
from pathlib import Path
import hashlib
import json

import pytest

from data.pipelines import publish_update_batch as pub
from data.pipelines import run_update_batch as batch
from data.pipelines import bind_update_checkpoints as bind
from data.pipelines import plan_update_batch as planner

TASK = 'base_rate_history'
SOURCE = 'bok_base_rate'
RAW_KEY = 'raw/finance/bok_base_rate/runs/20261224T000000Z_' + 'a'*32 + '/manifest.json'
REF = {'key': 'raw/finance/bok_base_rate/objects/' + 'b'*64 + '/bok_base_rate.csv', 'sha256': 'b'*64, 'bytes': 11}


def fixture(tmp_path):
    manifest = {'files': [REF]}
    row = {'status': 'PREPARED_LOCAL_CANDIDATE', 'raw_manifest_key': RAW_KEY, 'source_fingerprint': planner.fingerprint([REF]),
           'raw_document_digest': planner.digest(manifest), 'source_ref': REF, 'validation': {'status': 'PASS'},
           'service_eligible': False}
    path = tmp_path / 'base_rate_history.parquet'
    path.write_bytes(b'fixture-only')
    entries = [(path, {'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'bytes': path.stat().st_size})]
    return manifest, row, entries


def test_document_is_stable_and_candidate_only(tmp_path):
    _, row, entries = fixture(tmp_path)
    key, doc = pub.document(TASK, row, 'review', entries)
    assert pub.document(TASK, row, 'review', entries) == (key, doc)
    assert key.startswith('processed/candidates/finance/base_rate_history/runs/')
    assert doc['service_eligible'] is False
    assert doc['sources'][0]['manifest_key'] == RAW_KEY
    assert pub.document(TASK, row, 'different-review', entries)[0] != key


def test_publish_retry_reuses_objects_and_binds_remote(monkeypatch, tmp_path):
    manifest, row, entries = fixture(tmp_path)
    monkeypatch.setattr(batch, 'verify_task', lambda *_: (manifest, REF))
    objects = {}
    def put(key, path, sha, size):
        body = path.read_bytes()
        assert hashlib.sha256(body).hexdigest() == sha and len(body) == size
        if key in objects:
            assert objects[key] == body
            return 'REUSED'
        objects[key] = body
        return 'UPLOADED'
    target = SimpleNamespace(put=put)
    audit = SimpleNamespace(read_manifest=lambda _, key: json.loads(objects[key]))
    monkeypatch.setattr(bind, 'bind_one', lambda task, key, *_: {'raw_manifest_key': RAW_KEY, 'source_fingerprint': row['source_fingerprint']})
    args = (TASK, row, row, {}, {SOURCE: {'approval_ref': 'review'}}, None, target, audit, tmp_path)
    first = pub.publish_one(*args, check_files=lambda *_: entries)
    assert len(objects) == 2
    assert pub.publish_one(*args, check_files=lambda *_: entries) == first
    assert len(objects) == 2


@pytest.mark.parametrize('field,value', [('source_fingerprint', 'wrong'), ('service_eligible', True), ('raw_document_digest', 'wrong')])
def test_mismatch_prevents_writes(monkeypatch, tmp_path, field, value):
    manifest, row, entries = fixture(tmp_path)
    planned = deepcopy(row)
    row[field] = value
    monkeypatch.setattr(batch, 'verify_task', lambda *_: (manifest, REF))
    target = SimpleNamespace(put=lambda *_: pytest.fail('must not write'))
    with pytest.raises(ValueError):
        pub.publish_one(TASK, planned, row, {}, {SOURCE: {'approval_ref': 'review'}}, None, target, None, tmp_path, check_files=lambda *_: entries)


def report_fixture():
    plan = {'ready_tasks': [TASK], 'affected_tasks': [TASK, 'legal_conversion_rules'], 'tasks': {TASK: {}}}
    report = {'version': 1, 'scope': 'LOCAL_PREPARATION_NOT_PUBLISHED_CHECKPOINT', 'plan_sha256': planner.digest(plan),
              'service_eligible': False, 's3_written': False, 'rds_written': False, 'glue_invocations': 0,
              'results': {TASK: {'status': 'PREPARED_LOCAL_CANDIDATE'}}}
    return plan, report


def test_failure_preserves_global_checkpoint_and_downstream(tmp_path):
    plan, report = report_fixture()
    states = []
    def fail(*_):
        raise RuntimeError('simulated')
    result = pub.publish(plan, report, {}, {}, None, None, SimpleNamespace(safe_error=lambda e: type(e).__name__), tmp_path,
                         save=lambda r: states.append(deepcopy(r)), publisher=fail)
    assert result['results'][TASK]['status'] == 'FAILED'
    assert result['pending_downstream'] == ['legal_conversion_rules']
    assert not result['global_checkpoint_advanced'] and not result['rds_written']
    assert states[-1] == result


def test_missing_preparation_never_publishes(tmp_path):
    plan, report = report_fixture()
    report['results'] = {}
    result = pub.publish(plan, report, {}, {}, None, None, None, tmp_path, save=lambda _: None,
                         publisher=lambda *_: pytest.fail('must not publish'))
    assert result['results'][TASK]['status'] == 'PREPARATION_REQUIRED'
    assert not result['s3_publication_attempted']


def test_report_digest_mismatch():
    plan, report = report_fixture()
    report['plan_sha256'] = 'bad'
    with pytest.raises(ValueError, match='EXECUTION_REPORT_MISMATCH'):
        pub.verify_report(plan, report)
