import hashlib
import io
from unittest.mock import Mock

import pytest
from data.pipelines import run_raw_etl_pilot as m

RUN = '20261222T091820Z_' + 'a' * 32
KEY = f'raw/finance/bok_base_rate/runs/{RUN}/manifest.json'


def report(mode='local_backfill', key=KEY):
    return {'results': [{'dataset_id': 'bok_base_rate', 'status': 'VERIFIED',
                         'runs': [{'status': 'VERIFIED', 'mode': mode, 'manifest_key': key}]}]}


def test_select_historical():
    assert m.select_manifest(report(), 'bok_base_rate') == KEY


@pytest.mark.parametrize('mode,key', [('collect', KEY), ('local_backfill', 'raw/other/manifest.json')])
def test_reject_untrusted_manifest(mode, key):
    with pytest.raises(ValueError):
        m.select_manifest(report(mode, key), 'bok_base_rate')


def test_download_verified(tmp_path):
    data = b'hello'
    storage = Mock(common={'Bucket': 'fake'})
    storage.client.get_object.return_value = {'Body': io.BytesIO(data)}
    ref = dict(key='test', bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
    target = tmp_path / 'raw.csv'
    assert m.download(storage, ref, target).read_bytes() == data
    storage.client.put_object.assert_not_called()


def test_download_corrupt_removed(tmp_path):
    storage = Mock(common={'Bucket': 'fake'})
    storage.client.get_object.return_value = {'Body': io.BytesIO(b'hello')}
    target = tmp_path / 'raw.csv'
    with pytest.raises(ValueError):
        m.download(storage, dict(key='test', bytes=5, sha256='0'*64), target)
    assert not target.exists()


def test_no_overwrite(tmp_path):
    storage = Mock(common={'Bucket': 'fake'})
    storage.client.get_object.return_value = {'Body': io.BytesIO(b'new')}
    target = tmp_path / 'raw.csv'; target.write_bytes(b'old')
    with pytest.raises(FileExistsError):
        m.download(storage, dict(key='test', bytes=3, sha256='0'*64), target)
    assert target.read_bytes() == b'old'
