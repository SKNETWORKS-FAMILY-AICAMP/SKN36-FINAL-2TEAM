from copy import deepcopy
from datetime import datetime
import base64
import hashlib
import json
from types import SimpleNamespace

import pytest

from data.pipelines import run_monthly_update_collection as m, plan_update_batch as p
from test_plan_collection_schedule import fixture

NOW = datetime.fromisoformat('2026-12-01T10:00:00+09:00')


class Conflict(Exception):
    response = {'Error': {'Code': 'PreconditionFailed'}}


class Storage:
    common = {'Bucket': 'existing-processed', 'ExpectedBucketOwner': '123456789012'}

    def __init__(self):
        self.client = self
        self.objects = {}

    def put_object(self, **kwargs):
        assert kwargs['IfNoneMatch'] == '*'
        assert kwargs['ExpectedBucketOwner'] == self.common['ExpectedBucketOwner']
        k = kwargs['Key']
        if k in self.objects:
            raise Conflict()
        assert base64.b64encode(hashlib.sha256(kwargs['Body']).digest()).decode() == kwargs['ChecksumSHA256']
        self.objects[k] = kwargs

    def _head(self, key):
        o = self.objects[key]
        return {k: o[k] for k in ('ContentLength', 'ChecksumSHA256')}


def test_one_shared_slot_across_timezones():
    utc = datetime.fromisoformat('2026-11-30T21:00:00+00:00')
    assert m.slot_prefix(utc) == m.slot_prefix(NOW)
    assert m.slot_prefix(NOW).endswith('/2026-12')


def test_full_pilot_only_on_monthly_day():
    assert m.eligible(*fixture(), NOW)[1]
    assert not m.eligible(*fixture(), NOW.replace(day=24))[1]
    assert not m.eligible(*fixture(), NOW.replace(hour=5))[1]


def test_partial_pilot_not_authorized():
    f = fixture()
    f[3]['sources']['bok_base_rate'] = {'status': 'RAW_MISSING', 'snapshots': {}}
    assert not m.eligible(*f, NOW)[1]


def test_claim_conflict():
    s = Storage()
    k = m.slot_prefix(NOW) + '/collection_claim.json'
    m.put_once(s, k, {'claim': 'first'})
    with pytest.raises(ValueError, match='MONTHLY_SLOT_ALREADY_CLAIMED_OR_CONFLICT'):
        m.put_once(s, k, {'claim': 'second'})
    assert json.loads(s.objects[k]['Body']) == {'claim': 'first'}


def test_ambiguous_write_never_authorizes(monkeypatch):
    s = Storage()
    def fail(**kwargs):
        raise TimeoutError()
    monkeypatch.setattr(s, 'put_object', fail)
    with pytest.raises(ValueError, match='CONTROL_WRITE_UNCONFIRMED'):
        m.put_once(s, m.slot_prefix(NOW) + '/collection_claim.json', {})


def test_checksum_mismatch(monkeypatch):
    s = Storage()
    monkeypatch.setattr(s, '_head', lambda k: {'ContentLength': 1, 'ChecksumSHA256': 'bad'})
    with pytest.raises(ValueError, match='CONTROL_WRITE_UNCONFIRMED'):
        m.put_once(s, m.slot_prefix(NOW) + '/collection_claim.json', {})


def test_reject_arbitrary_control_key():
    with pytest.raises(ValueError, match='INVALID_CONTROL_KEY'):
        m.put_once(Storage(), 'raw/anything', {})


def example():
    f = fixture()
    current = f[3]
    after = deepcopy(current)
    registry, docs = {}, {}
    for source in m.PILOT:
        domain = 'finance' if source == 'bok_base_rate' else 'policy'
        filename = 'bok_base_rate.csv' if source == 'bok_base_rate' else 'public_rental_notices.json'
        files = [{'key': f'raw/{domain}/{source}/objects/' + 'b'*64 + '/' + filename, 'sha256': 'b'*64, 'bytes': 123}]
        fp = p.fingerprint(files)
        key = f'raw/{domain}/{source}/runs/20261224T000000Z_' + 'b'*32 + '/manifest.json'
        after['sources'][source]['snapshots'][fp] = [key]
        registry[source] = {'domain': domain}
        docs[key] = {'mode': 'collect', 'dataset_id': source, 'status': 'RAW_STORED', 'files': files}
    audit = SimpleNamespace(safe_error=lambda e: type(e).__name__, read_manifest=lambda _, k: docs[k])
    return f, registry, after, audit


def run_example(s, worker, *, before=None, after_hook=None, clock=None):
    f, registry, after, audit = example()
    if after_hook:
        after_hook(after)
    def preflight(*a, **kw):
        if before:
            before()
    return m.execute(*f, registry, None, s, audit, repo=None, now=NOW,
                     preflight=preflight, worker=worker, observer=lambda *a, **kw: after, clock=clock)


def test_two_collectors_once_and_duplicate_no_dispatch():
    s, calls = Storage(), []
    r, after = run_example(s, lambda source, _: calls.append(source))
    assert calls == sorted(m.PILOT)
    assert r['status'] == 'COLLECTION_VERIFIED' and r['glue_invocations'] == 0
    assert len(s.objects) == 2 and after is not None
    with pytest.raises(ValueError, match='MONTHLY_SLOT_ALREADY_CLAIMED_OR_CONFLICT'):
        run_example(s, lambda source, _: calls.append(source))
    assert calls == sorted(m.PILOT)


def test_preflight_failure_no_claim_or_worker():
    s, calls = Storage(), []
    def fail():
        raise ValueError('CHECKPOINT_CHANGED')
    with pytest.raises(ValueError, match='CHECKPOINT_CHANGED'):
        run_example(s, lambda *a: calls.append(a), before=fail)
    assert not s.objects and not calls


def test_window_closes_during_preflight():
    s, calls = Storage(), []
    with pytest.raises(ValueError, match='MONTHLY_WINDOW_CHANGED'):
        run_example(s, lambda *a: calls.append(a), clock=lambda: NOW.replace(day=2))
    assert not s.objects and not calls


def test_failure_consumes_slot_and_reports_review():
    s = Storage()
    def worker(source, _):
        if source == 'bok_base_rate':
            raise RuntimeError('do not log this')
    r, _ = run_example(s, worker)
    assert r['status'] == 'REVIEW_REQUIRED'
    assert r['results']['bok_base_rate'] == {'status': 'FAILED', 'reason': 'RuntimeError'}
    assert len(s.objects) == 2


def test_missing_new_manifest_blocks_completion():
    s = Storage()
    def hook(after):
        after['sources']['bok_base_rate'] = fixture()[3]['sources']['bok_base_rate']
    r, _ = run_example(s, lambda *a: None, after_hook=hook)
    assert r['status'] == 'REVIEW_REQUIRED' and r['verification_error'] == 'ValueError'


def test_new_manifest_same_content_is_unchanged():
    f, registry, after, audit = example()
    for source, task in m.schedule.PILOT.items():
        before = f[3]['sources'][source]['snapshots']
        old_key = next(iter(before.values()))[0]
        fp = next(k for k in after['sources'][source]['snapshots'] if k != 'a'*64)
        new_key = after['sources'][source]['snapshots'][fp][0]
        f[2]['sources'][source]['snapshots'] = {fp: [old_key]}
        f[3]['sources'][source]['snapshots'] = {fp: [old_key]}
        f[4]['tasks'][task]['source_fingerprint'] = fp
        after['sources'][source]['snapshots'] = {fp: [old_key, new_key]}
    f[4]['observation_sha256'] = p.digest(f[2])
    r, _ = m.execute(*f, registry, None, Storage(), audit, repo=None, now=NOW,
                     preflight=lambda *a, **kw: None, worker=lambda *a: None,
                     observer=lambda *a, **kw: after)
    assert r['status'] == 'COLLECTION_VERIFIED'
    assert all(row['status'] == 'RAW_VERIFIED_UNCHANGED' for row in r['results'].values())
    assert r['glue_invocations'] == 0
