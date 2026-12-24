import base64
import hashlib
import io
import json
from unittest.mock import Mock

import pytest

from data.common.storage import describe_file
from data.pipelines import run_s3_dataset as pipeline


@pytest.fixture
def scenario(monkeypatch, tmp_path):
    raw_bytes = b'example raw csv\n'
    sha = hashlib.sha256(raw_bytes).hexdigest()
    run_id = '20261223T033515Z_d7e4f944a36c407793efc2e41ac2f68b'
    key = f'{pipeline.PREFIX}/runs/{run_id}/manifest.json'
    object_key = f'{pipeline.PREFIX}/objects/{sha}/bok_base_rate.csv'
    row = dict(id=pipeline.DATASET, domain='finance', storage_policy='allowed', approval_ref='test only')
    manifest = dict(dataset_id=pipeline.DATASET, run_id=run_id, mode='collect', status='RAW_STORED',
                    service_eligible=False, source_validation='COLLECTOR_EXIT_SUCCESS',
                    storage_approval_ref=row['approval_ref'], files=[dict(key=object_key, sha256=sha, bytes=len(raw_bytes))])
    objects = {key: json.dumps(manifest).encode(), object_key: raw_bytes}
    storage = Mock()
    storage.common = {'Bucket': 'test-bucket'}
    def head(k):
        if k not in objects:
            return None
        body = objects[k]
        return dict(ContentLength=len(body), ChecksumSHA256=base64.b64encode(hashlib.sha256(body).digest()).decode())
    storage._head.side_effect = head
    storage.client.get_object.side_effect = lambda **kw: {'Body': io.BytesIO(objects[kw['Key']])}
    monkeypatch.setattr(pipeline, 'load_dotenv', lambda *a, **kw: None)
    monkeypatch.setattr(pipeline, 'git_commit', lambda *a: 'test')
    monkeypatch.setattr(pipeline, 'git_worktree_dirty', lambda: False)
    monkeypatch.setattr(pipeline.raw, 'load_sources', lambda: {pipeline.DATASET: row})
    monkeypatch.setattr(pipeline.local, 'storage_client', lambda: storage)
    target = Mock()
    monkeypatch.setattr(pipeline.processed, 'processed_client', lambda s: target)
    publish = Mock(return_value='processed/candidate-manifest')
    monkeypatch.setattr(pipeline.processed, 'publish', publish)
    collect = Mock(return_value=key)
    monkeypatch.setattr(pipeline.raw, 'publish', collect)
    executed = []
    def fake_stage(spec, workspace):
        executed.append(spec['name'])
        outputs = []
        for relative in spec['outputs']:
            p = workspace / relative
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b'test output')
            outputs.append(describe_file(workspace, relative))
        return dict(stage=spec['name'], status='PASS', outputs=outputs)
    monkeypatch.setattr(pipeline, 'execute_stage', fake_stage)
    validation = Mock(return_value=dict(status='PASS', rows=1, columns=43))
    monkeypatch.setattr(pipeline, 'validate_finance', validation)
    return dict(key=key, row=row, manifest=manifest, objects=objects, object_key=object_key,
                storage=storage, target=target, publish=publish, collect=collect,
                executed=executed, root=tmp_path, validation=validation)


def test_existing_manifest(scenario):
    s = scenario
    report = pipeline.run(manifest_key=s['key'], root=s['root'], store_candidates=True)
    assert report['status'] == 'PENDING_VALIDATION'
    assert report['service_eligible'] is False
    assert report['file_integrity'] == 'PASS'
    assert report['processed_manifest_key'] == 'processed/candidate-manifest'
    assert s['executed'] == ['preprocess', 'handle']
    s['collect'].assert_not_called()
    s['publish'].assert_called_once()
    args = s['publish'].call_args.args
    assert args[0] is s['target'] and args[1] == 'base_rate_history'
    assert args[4][0].name == 'base_rate_history.parquet'
    saved = next(s['root'].rglob('s3_pipeline_report.json'))
    assert json.loads(saved.read_text(encoding='utf-8')) == report


def test_collect_once(scenario):
    s = scenario
    report = pipeline.run(collect=True, root=s['root'])
    assert report['raw_manifest_key'] == s['key']
    s['collect'].assert_called_once()
    s['publish'].assert_not_called()
    assert s['executed'] == ['preprocess', 'handle']


def test_bad_manifest_key(scenario):
    s = scenario
    with pytest.raises(ValueError, match='RAW_MANIFEST_KEY_INVALID'):
        pipeline.run(manifest_key='raw/other/manifest.json', root=s['root'])
    s['storage']._head.assert_not_called()
    s['publish'].assert_not_called()


def test_blocked_storage_policy(scenario):
    s = scenario
    s['row']['storage_policy'] = 'restricted'
    with pytest.raises(ValueError, match='Cloud storage blocked'):
        pipeline.run(manifest_key=s['key'], root=s['root'], store_candidates=True)
    s['storage'].check.assert_not_called()
    s['publish'].assert_not_called()


@pytest.mark.parametrize('field,value', [('mode', 'local_backfill'), ('service_eligible', True),
                                        ('storage_approval_ref', 'other'), ('dataset_id', 'other')])
def test_invalid_manifest(scenario, field, value):
    s = scenario
    s['manifest'][field] = value
    s['objects'][s['key']] = json.dumps(s['manifest']).encode()
    with pytest.raises(ValueError):
        pipeline.run(manifest_key=s['key'], root=s['root'], store_candidates=True)
    assert s['executed'] == []
    s['publish'].assert_not_called()


def test_corrupt_raw(scenario):
    s = scenario
    s['objects'][s['object_key']] = b'x' * len(s['objects'][s['object_key']])
    with pytest.raises(ValueError, match='RAW_SHA256_OR_SIZE_MISMATCH'):
        pipeline.run(manifest_key=s['key'], root=s['root'], store_candidates=True)
    assert s['executed'] == []
    s['publish'].assert_not_called()
    assert not list(s['root'].rglob('bok_base_rate.csv'))
    report = json.loads(next(s['root'].rglob('s3_pipeline_report.json')).read_text(encoding='utf-8'))
    assert report['status'] == 'FAILED'
    assert report['error']['stage'] == 'raw_download'


def test_validation_failure_blocks_upload(scenario):
    s = scenario
    s['validation'].side_effect = ValueError('quality failure')
    with pytest.raises(ValueError, match='quality failure'):
        pipeline.run(manifest_key=s['key'], root=s['root'], store_candidates=True)
    s['publish'].assert_not_called()
