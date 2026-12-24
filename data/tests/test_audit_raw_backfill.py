import base64
import hashlib
import io
import json
from unittest.mock import Mock

import pytest
from data.pipelines import audit_raw_backfill as m

RUN = '20261222T091820Z_' + 'a' * 32


class Storage:
    def __init__(self):
        self.objects = {}
        self.common = {'Bucket': 'test', 'ExpectedBucketOwner': '123456789012'}
        self.client = Mock()
        self.client.get_object.side_effect = lambda **kw: {'Body': io.BytesIO(self.objects[kw['Key']])}
        self.client.get_paginator.return_value.paginate.side_effect = lambda **kw: [{'Contents': [{'Key': k} for k in self.objects if k.startswith(kw['Prefix'])]}]

    def _head(self, key):
        if key not in self.objects:
            return None
        data = self.objects[key]
        return {'ContentLength': len(data), 'ChecksumSHA256': base64.b64encode(hashlib.sha256(data).digest()).decode()}

    def file(self, prefix, name, data):
        sha = hashlib.sha256(data).hexdigest()
        key = f'{prefix}/objects/{sha}/{name}'
        self.objects[key] = data
        return {'key': key, 'sha256': sha, 'bytes': len(data)}

    def metadata(self, key, value):
        data = json.dumps(value).encode()
        self.objects[key] = data
        return {'key': key, 'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data)}


def make_run(s, dataset='crime_stats', domain='safety', months=None):
    prefix = f'raw/{domain}/{dataset}'
    key = f'{prefix}/runs/{RUN}/manifest.json'
    meta = dict(dataset_id=dataset, run_id=RUN, status='RAW_STORED', service_eligible=False, mode='collect')
    if dataset.startswith('rtms_'):
        files = [s.file(prefix, f'{dataset}_{month}.csv', b'raw data') for month in months]
        native = dict(dataset_id=dataset, status='success', scope='seoul', service=dataset[5:], partitions={month: dict.fromkeys(m.api.SEOUL, 0) for month in months}, files=[dict(path=f['key'].split('/')[-1], sha256=f['sha256'], bytes=f['bytes']) for f in files])
        meta['source_manifest'] = s.metadata(f'{prefix}/runs/{RUN}/source_manifest.json', native)
        meta['requested_months'] = months
    elif dataset == 'molit_rent':
        files = [s.file(prefix, f'수도권_전월세_실거래가_{month}.csv', b'raw data') for month in months]
        meta['available_months'] = months
    else:
        files = [s.file(prefix, 'data.csv', b'raw data')]
    meta['files'] = files
    s.metadata(key, meta)
    return key, meta


def test_expected():
    rows, months = m.expected()
    assert len(rows) == 26 and len(months) == 12
    assert not {'cctv', 'emergency_bells', 'brokerage_tables', 'youth_life_survey'} & set(rows)


def test_verify_only_metadata_reads():
    s = Storage(); key, meta = make_run(s)
    result = m.audit_dataset(s, 'crime_stats', 'safety', set())
    assert result['status'] == 'VERIFIED'
    assert [c.kwargs['Key'] for c in s.client.get_object.call_args_list] == [key]
    s.client.put_object.assert_not_called()
    s.client.delete_object.assert_not_called()


def test_missing_object():
    s = Storage(); key, meta = make_run(s)
    del s.objects[meta['files'][0]['key']]
    result = m.audit_dataset(s, 'crime_stats', 'safety', set())
    assert result['status'] == 'FAIL' and result['runs'][0]['reason'] == 'OBJECT_MISSING_OR_CHECKSUM_MISMATCH'


def test_changed_object_same_size():
    s = Storage(); key, meta = make_run(s)
    s.objects[meta['files'][0]['key']] = b'bad data'
    assert m.audit_dataset(s, 'crime_stats', 'safety', set())['status'] == 'FAIL'


def test_foreign_reference_blocked():
    s = Storage(); key, meta = make_run(s)
    meta['files'][0]['key'] = 'raw/other/foreign/objects/' + meta['files'][0]['sha256'] + '/data.csv'
    s.metadata(key, meta)
    assert m.audit_dataset(s, 'crime_stats', 'safety', set())['runs'][0]['reason'] == 'OBJECT_PREFIX_MISMATCH'


def test_no_manifest():
    s = Storage()
    assert m.audit_dataset(s, 'crime_stats', 'safety', set())['status'] == 'MISSING'


def test_rtms_and_archive_coverage():
    s = Storage()
    make_run(s, 'rtms_Apt', 'price', ['202511'])
    make_run(s, 'molit_rent', 'price', ['202512'])
    results = [m.audit_dataset(s, n, 'price', set()) for n in ['rtms_Apt', 'molit_rent']]
    assert all(r['status'] == 'VERIFIED' for r in results)
    c = m.coverage(results, ['202511', '202512'])
    assert c['202511']['Apt'] == 'API_MANIFEST_VERIFIED'
    assert c['202511']['RH'] == 'MISSING'
    assert set(c['202512'].values()) == {'LOCAL_ARCHIVE_VERIFIED'}


def test_rtms_missing_district():
    s = Storage(); key, meta = make_run(s, 'rtms_Apt', 'price', ['202511'])
    ref = meta['source_manifest']; native = json.loads(s.objects[ref['key']])
    native['partitions']['202511'].pop(next(iter(m.api.SEOUL)))
    meta['source_manifest'] = s.metadata(ref['key'], native)
    s.metadata(key, meta)
    assert m.audit_dataset(s, 'rtms_Apt', 'price', set())['runs'][0]['reason'] == 'RTMS_DISTRICT_COVERAGE_MISMATCH'


def test_manifest_invalid_checksum():
    s = Storage(); key, _ = make_run(s)
    s.client.get_object.return_value = None
    s.client.get_object.side_effect = lambda **kw: {'Body': io.BytesIO(b'fake')}
    assert m.audit_dataset(s, 'crime_stats', 'safety', set())['runs'][0]['reason'] == 'MANIFEST_CHECKSUM_MISMATCH'


def test_metadata_too_large_no_get():
    s = Storage(); key, _ = make_run(s)
    s.objects[key] = b'x' * (m.MAX_MANIFEST_BYTES + 1)
    assert m.audit_dataset(s, 'crime_stats', 'safety', set())['runs'][0]['reason'] == 'MANIFEST_SIZE_INVALID'
    s.client.get_object.assert_not_called()
