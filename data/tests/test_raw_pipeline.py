import base64
import json
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

from data.pipelines import run_raw_pipeline as pipeline
from data.pipelines.raw_storage import RawStorage, digest


def err(code):
    return ClientError({'Error': {'Code': code}}, 'S3')


@pytest.fixture
def setup(tmp_path):
    path = tmp_path / 'test.csv'
    path.write_bytes(b'a,b\n1,2\n')
    sha, size = digest(path)
    head = {'ContentLength': size, 'ChecksumSHA256': base64.b64encode(bytes.fromhex(sha)).decode()}
    client = Mock()
    storage = RawStorage(client, 'test-bucket', '123456789012')
    return storage, client, path, sha, size, head


def test_connection(setup):
    storage, client, *_ = setup
    storage.check()
    client.head_bucket.assert_called_once_with(Bucket='test-bucket', ExpectedBucketOwner='123456789012')


def test_put_new(setup):
    storage, client, path, sha, size, head = setup
    client.head_object.side_effect = [err('404'), head]
    assert storage.put('raw/a', path, sha, size) == 'UPLOADED'
    kwargs = client.put_object.call_args.kwargs
    assert kwargs['IfNoneMatch'] == '*'
    assert kwargs['ChecksumSHA256'] == head['ChecksumSHA256']
    assert kwargs['ExpectedBucketOwner'] == '123456789012'


def test_reuse(setup):
    storage, client, path, sha, size, head = setup
    client.head_object.return_value = head
    assert storage.put('raw/a', path, sha, size) == 'REUSED'
    client.put_object.assert_not_called()


def test_existing_bad_checksum(setup):
    storage, client, path, sha, size, head = setup
    client.head_object.return_value = {**head, 'ChecksumSHA256': 'bad'}
    with pytest.raises(ValueError):
        storage.put('raw/a', path, sha, size)
    client.put_object.assert_not_called()


def test_conditional_race(setup):
    storage, client, path, sha, size, head = setup
    client.head_object.side_effect = [err('404'), head]
    client.put_object.side_effect = err('412')
    assert storage.put('raw/a', path, sha, size) == 'REUSED'


def test_access_denied(setup):
    storage, client, path, sha, size, head = setup
    client.head_object.side_effect = err('403')
    with pytest.raises(ClientError):
        storage.put('raw/a', path, sha, size)
    client.put_object.assert_not_called()


def test_post_upload_mismatch(setup):
    storage, client, path, sha, size, head = setup
    client.head_object.side_effect = [err('404'), {**head, 'ContentLength': 0}]
    with pytest.raises(ValueError):
        storage.put('raw/a', path, sha, size)


@pytest.mark.parametrize('key,size', [('processed/a', 1), ('raw/../a', 1), ('raw/a', 0), ('raw/a', 5*1024**3)])
def test_reject_bad_upload(setup, key, size):
    storage, client, path, sha, _, head = setup
    with pytest.raises(ValueError):
        storage.put(key, path, sha, size)
    client.put_object.assert_not_called()


def test_unapproved_sources_blocked():
    rows = pipeline.load_sources()
    assert set(rows) == set(pipeline.PILOTS)
    for row in rows.values():
        unapproved = {**row, 'storage_policy': 'review_required', 'approval_ref': None}
        with pytest.raises(ValueError, match='Cloud storage blocked'):
            pipeline.approved(unapproved)


def test_approved_source_allowed():
    row = {**pipeline.load_sources()['bok_base_rate'],
           'storage_policy': 'allowed', 'approval_ref': 'test only'}
    pipeline.approved(row)


@pytest.mark.parametrize('policy,ref', [('restricted','x'), ('review_required','x'), ('allowed',None), ('allowed',' ')])
def test_approval(policy, ref):
    with pytest.raises(ValueError):
        pipeline.approved(dict(storage_policy=policy, approval_ref=ref))


def test_backfill_manifest(tmp_path, monkeypatch):
    raw = tmp_path / 'raw'; raw.mkdir()
    work = tmp_path / 'work'; work.mkdir()
    monkeypatch.setattr(pipeline, 'RAW', raw)
    row = {**pipeline.load_sources()['bok_base_rate'], 'storage_policy':'allowed', 'approval_ref':'test only'}
    (raw / row['path']).write_bytes(b'a,b\n1,2\n')
    storage = Mock(); storage.put.return_value = 'UPLOADED'
    pipeline.publish(storage, row, 'backfill', work=work)
    assert storage.put.call_count == 2
    manifest = json.loads((work / 'manifest.json').read_text())
    assert manifest['service_eligible'] is False
    assert manifest['source_validation'] == 'BACKFILL_FILE_ONLY'
    assert manifest['files'][0]['key'].startswith('raw/finance/bok_base_rate/objects/')


def test_failed_upload_no_manifest(tmp_path, monkeypatch):
    raw = tmp_path / 'raw'; raw.mkdir()
    work = tmp_path / 'work'; work.mkdir()
    monkeypatch.setattr(pipeline, 'RAW', raw)
    row = {**pipeline.load_sources()['bok_base_rate'], 'storage_policy':'allowed', 'approval_ref':'test only'}
    (raw / row['path']).write_bytes(b'x')
    storage = Mock(); storage.put.side_effect = ValueError('failed')
    with pytest.raises(ValueError):
        pipeline.publish(storage, row, 'backfill', work=work)
    assert not (work / 'manifest.json').exists()


def test_missing_source(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, 'RAW', tmp_path)
    with pytest.raises(ValueError):
        pipeline.snapshot(tmp_path / 'missing', tmp_path / 'out')


def test_collect_isolated(tmp_path, monkeypatch):
    root = tmp_path / 'repo'; root.mkdir()
    work = tmp_path / 'work'; work.mkdir()
    collection = root / 'data/collection'; collection.mkdir(parents=True)
    monkeypatch.setattr(pipeline, 'ROOT', root)
    monkeypatch.setenv('ECOS_API_KEY', 'synthetic')
    monkeypatch.setenv('AWS_ACCESS_KEY_ID', 'synthetic')
    script = collection / 'collect_bok_base_rate.py'
    script.write_text("from pathlib import Path\nimport os\nassert 'AWS_ACCESS_KEY_ID' not in os.environ\nassert os.environ['ECOS_API_KEY'] == 'synthetic'\np = Path(__file__).resolve().parents[2] / 'data/storage/raw/bok_base_rate.csv'\np.parent.mkdir(parents=True)\np.write_text('fake output')\n")
    row = {**pipeline.load_sources()['bok_base_rate'], 'storage_policy':'allowed', 'approval_ref':'test only'}
    storage = Mock(); storage.put.return_value = 'UPLOADED'
    pipeline.publish(storage, row, 'collect', work=work)
    assert storage.put.call_count == 2
    assert not (root / 'data/storage/raw').exists()
    manifest = json.loads((work / 'manifest.json').read_text())
    assert manifest['collector_sha256'] == digest(script)[0]


def test_collect_no_output(tmp_path, monkeypatch):
    root = tmp_path / 'repo'; root.mkdir()
    work = tmp_path / 'work'; work.mkdir()
    collection = root / 'data/collection'; collection.mkdir(parents=True)
    monkeypatch.setattr(pipeline, 'ROOT', root)
    (collection / 'collect_brokerage_tables.py').write_text('pass\n')
    row = {**pipeline.load_sources()['brokerage_tables'], 'storage_policy':'allowed', 'approval_ref':'test only'}
    storage = Mock()
    with pytest.raises(ValueError, match='no fresh'):
        pipeline.publish(storage, row, 'collect', work=work)
    storage.put.assert_not_called()


def test_real_botocore_parameter_model(setup):
    import boto3
    from botocore.stub import Stubber, ANY
    storage, _, path, sha, size, head = setup
    client = boto3.client('s3', region_name='ap-northeast-2', aws_access_key_id='test', aws_secret_access_key='test')
    storage.client = client
    kwargs = dict(Bucket='test-bucket', ExpectedBucketOwner='123456789012', Key='raw/a')
    with Stubber(client) as stub:
        stub.add_client_error('head_object', service_error_code='404', expected_params={**kwargs, 'ChecksumMode':'ENABLED'})
        stub.add_response('put_object', {}, {**kwargs, 'Body':ANY, 'ContentLength':size, 'ChecksumSHA256':head['ChecksumSHA256'], 'IfNoneMatch':'*'})
        stub.add_response('head_object', head, {**kwargs, 'ChecksumMode':'ENABLED'})
        assert storage.put('raw/a', path, sha, size) == 'UPLOADED'
        stub.assert_no_pending_responses()


@pytest.mark.parametrize('dataset,alias', [
    ('bok_base_rate', 'finance/bok_base_rate.csv'),
    ('brokerage_tables', 'legal/brokerage_tables.json'),
    ('brokerage_laws', 'legal/brokerage_laws.json'),
    ('legal_conversion_articles', 'legal/legal_conversion_articles.json'),
])
def test_backfill_alias(tmp_path, monkeypatch, dataset, alias):
    raw = tmp_path / 'raw'; raw.mkdir()
    work = tmp_path / 'work'; work.mkdir()
    monkeypatch.setattr(pipeline, 'RAW', raw)
    row = {**pipeline.load_sources()[dataset], 'storage_policy':'allowed', 'approval_ref':'test only'}
    src = raw / alias
    src.parent.mkdir(parents=True)
    src.write_bytes(b'example')
    storage = Mock()
    storage.put.return_value = 'UPLOADED'
    pipeline.publish(storage, row, 'backfill', work=work)
    manifest = json.loads((work / 'manifest.json').read_text())
    assert manifest['source_path'] == alias
    assert manifest['files'][0]['sha256'] == digest(src)[0]


def test_backfill_ambiguous(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, 'RAW', tmp_path)
    row = pipeline.load_sources()['bok_base_rate']
    (tmp_path / row['path']).write_bytes(b'old')
    alias = tmp_path / 'finance/bok_base_rate.csv'
    alias.parent.mkdir()
    alias.write_bytes(b'new')
    with pytest.raises(ValueError, match='Multiple raw'):
        pipeline.resolve_backfill(row)


@pytest.mark.parametrize('policy,ref', [('review_required', None), ('allowed', 'test only')])
def test_inventory_coverage(tmp_path, monkeypatch, capsys, policy, ref):
    rows = pipeline.load_sources()
    rows['bok_base_rate'] = {**rows['bok_base_rate'], 'storage_policy': policy, 'approval_ref': ref}
    monkeypatch.setattr(pipeline, 'load_sources', lambda: rows)
    monkeypatch.setattr(pipeline, 'RAW', tmp_path)
    (tmp_path / 'finance').mkdir()
    (tmp_path / 'finance/bok_base_rate.csv').write_bytes(b'test')
    pipeline.inventory()
    result = json.loads(capsys.readouterr().out)
    assert result['file_count'] == 1 and result['total_bytes'] == 4
    coverage = {x['dataset_id']:x for x in result['backfill_coverage']}
    assert coverage['bok_base_rate']['status'] == 'FOUND_UNVALIDATED'
    assert coverage['bok_base_rate']['storage_policy'] == policy
    assert coverage['brokerage_laws']['status'] == 'MISSING'
