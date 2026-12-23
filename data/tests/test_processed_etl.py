import base64
import hashlib
import json
from unittest.mock import Mock

import pytest
from data.pipelines import run_processed_etl as m

RUN = '20261222T091820Z_' + 'a' * 32
PREFIX = 'raw/legal/rental_laws'
MANIFEST = f'{PREFIX}/runs/{RUN}/manifest.json'


def audit_report(mode='local_backfill', key=MANIFEST):
    return {'results': [{'dataset_id': 'rental_laws', 'status': 'VERIFIED', 'runs': [{'manifest_key': key, 'status': 'VERIFIED', 'mode': mode}]}]}


def test_historical_uses_verified_raw(monkeypatch):
    storage = Mock()
    audit = Mock()
    ref = {'key': f'{PREFIX}/objects/' + 'a'*64 + '/rental_laws.json', 'sha256': 'a'*64, 'bytes': 123}
    audit.return_value = {'mode': 'local_backfill', 'files': [ref]}
    monkeypatch.setattr(m.audit, 'read_manifest', audit)
    verify = Mock()
    monkeypatch.setattr(m.audit, 'audit_run', verify)
    assert m.historical(storage, audit_report(), 'rental_laws', 'rental_laws.json')[:2] == (MANIFEST, ref)
    verify.assert_called_once()


@pytest.mark.parametrize('mode,key', [('collect', MANIFEST), ('local_backfill', 'raw/other/manifest.json')])
def test_reject_wrong_run(mode, key):
    with pytest.raises(ValueError, match='HISTORICAL_BACKFILL_NOT_UNIQUE'):
        m.historical(Mock(), audit_report(mode, key), 'rental_laws', 'rental_laws.json')


def test_lineage():
    ref = {'sha256': 'a'*64}
    rows = [{'record_id': 'x', 'source_version': ref['sha256'], 'quality_status': 'WARNING'}]
    m.check_lineage(rows, ref)
    with pytest.raises(ValueError, match='RECORD_ID_INVALID'):
        m.check_lineage(rows*2, ref)
    with pytest.raises(ValueError, match='SOURCE_LINEAGE_MISMATCH'):
        m.check_lineage(rows, {'sha256': 'b'*64})


def candidate(tmp_path):
    path = tmp_path / 'base_rate_history.parquet'
    path.write_bytes(b'fake parquet fixture')
    sha, size = m.digest(path)
    key = f'processed/candidates/finance/base_rate_history/objects/{sha}/{path.name}'
    target = m.CandidateStorage(Mock(), 'test-processed-bucket', '123456789012')
    return path, sha, size, key, target


def test_candidate_immutable_upload(tmp_path):
    p, sha, size, key, target = candidate(tmp_path)
    head = {'ContentLength': size, 'ChecksumSHA256': base64.b64encode(bytes.fromhex(sha)).decode()}
    target._head = Mock(side_effect=[None, head])
    assert target.put(key, p, sha, size) == 'UPLOADED'
    kwargs = target.client.put_object.call_args.kwargs
    assert kwargs['IfNoneMatch'] == '*' and kwargs['ChecksumSHA256'] == head['ChecksumSHA256']


def test_candidate_reuse(tmp_path):
    p, sha, size, key, target = candidate(tmp_path)
    target._head = Mock(return_value={'ContentLength': size, 'ChecksumSHA256': base64.b64encode(bytes.fromhex(sha)).decode()})
    assert target.put(key, p, sha, size) == 'REUSED'
    target.client.put_object.assert_not_called()


@pytest.mark.parametrize('key_change', ['raw', 'digest'])
def test_candidate_bad_key(tmp_path, key_change):
    p, sha, size, key, target = candidate(tmp_path)
    key = key.replace('processed/candidates', 'raw') if key_change == 'raw' else key.replace(sha, '0'*64)
    with pytest.raises(ValueError):
        target.put(key, p, sha, size)
    target.client.put_object.assert_not_called()


def test_candidate_corrupt_existing(tmp_path):
    p, sha, size, key, target = candidate(tmp_path)
    target._head = Mock(return_value={'ContentLength': size, 'ChecksumSHA256': 'bad'})
    with pytest.raises(ValueError, match='CANDIDATE_S3_CHECKSUM_MISMATCH'):
        target.put(key, p, sha, size)
    target.client.put_object.assert_not_called()


def test_publish_manifest_last_and_pending(tmp_path):
    p, sha, size, key, _ = candidate(tmp_path)
    target = Mock()
    src = {'dataset_id': 'bok_base_rate', 'sha256': 'a'*64}
    def write(key, path, *args):
        if key.endswith('manifest.json'):
            record = json.loads(path.read_text(encoding='utf-8'))
            assert record['service_eligible'] is False and record['status'] == 'PROCESSED_CANDIDATE'
            assert record['validation']['status'] == 'PASS_WITH_WARNINGS'
    target.put.side_effect = write
    registry = {'bok_base_rate': {'storage_policy': 'allowed', 'approval_ref': 'team-approved'}}
    manifest = m.publish(target, 'base_rate_history', {'status': 'PASS_WITH_WARNINGS'}, [src], [p], tmp_path, registry)
    assert target.put.call_count == 2 and target.put.call_args_list[0].args[0] == key
    assert manifest.endswith('/manifest.json')


def test_publish_blocks_unapproved(tmp_path):
    p, *_ = candidate(tmp_path)
    target = Mock()
    with pytest.raises(ValueError):
        m.publish(target, 'base_rate_history', {'status': 'PASS'}, [{'dataset_id': 'bok_base_rate'}], [p], tmp_path, {'bok_base_rate': {'storage_policy': 'review_required'}})
    target.put.assert_not_called()


def test_publish_blocks_partial(tmp_path):
    p, *_ = candidate(tmp_path)
    target = Mock()
    with pytest.raises(ValueError, match='ETL_NOT_VALIDATED'):
        m.publish(target, 'base_rate_history', {'status': 'FAIL'}, [], [p], tmp_path, {})
    target.put.assert_not_called()
