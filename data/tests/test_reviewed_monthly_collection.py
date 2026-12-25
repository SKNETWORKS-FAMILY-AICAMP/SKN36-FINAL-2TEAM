from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace

import pytest

from data.pipelines import run_monthly_update_collection as m, plan_update_batch as p
from test_plan_collection_schedule import fixture
from test_run_monthly_update_collection import Storage

NOW = datetime.fromisoformat('2027-01-01T10:00:00+09:00')
NAME = 'rtms_Apt'
FILE = 'medical_package'


def scenario(name=NAME, *, missing=False, unchanged=False):
    graph, policy, _, before, _ = fixture()
    domain = 'price' if name == NAME else 'amenities'
    source = {'domain': domain, 'storage_policy': 'allowed', 'approval_ref': 'review-1'}
    registry = {name: source}
    def manifest(char, stamp):
        files = [{'key': f'raw/{domain}/{name}/objects/{char*64}/file.csv', 'sha256': char*64, 'bytes': 10}]
        run = stamp+'_'+char*32
        key = f'raw/{domain}/{name}/runs/{run}/manifest.json'
        return key, p.fingerprint(files), dict(dataset_id=name, run_id=run, status='RAW_STORED',
                    service_eligible=False, storage_approval_ref='review-1', mode=m.REVIEWED_COLLECTORS[name][1], files=files)
    old, old_fp, _ = manifest('a', '20261224T010000Z')
    new, fp, doc = manifest('a' if unchanged else 'b', '20270101T010000Z')
    before['sources'][name] = {'status':'RAW_MISSING' if missing else 'OBSERVED', 'snapshots': {} if missing else {old_fp:[old]}}
    after = deepcopy(before)
    after['sources'][name]['status'] = 'OBSERVED'
    after['sources'][name]['snapshots'].setdefault(fp, []).append(new)
    return graph, policy, before, after, registry, doc, new


def invoke(case, *, storage=None, calls=None, collector=None, **kw):
    graph, policy, before, after, registry, doc, key = case
    audit = SimpleNamespace(safe_error=lambda e: str(e), read_manifest=lambda raw,k: doc if k == key else pytest.fail('unexpected key'))
    storage = storage if storage is not None else Storage()
    calls = calls if calls is not None else []
    observed = iter([before, after])
    return m.execute_reviewed(graph, policy, registry, None, storage, audit, repo=None, clock=lambda:NOW,
        reviewer='reviewer', review_ref='ref', selected=list(registry),
        observer=lambda *a,**k:next(observed), collector=collector or (lambda n,r,**k:calls.append(n)), **kw)


def test_coverage_and_no_pilot_overlap():
    g,s,_,o,_ = fixture()
    r = m.reviewed_plan(g,s,o,{},NOW)
    assert len(r['sources']) == 17 and len(r['manual_only_sources']) == 21
    assert not set(m.REVIEWED_COLLECTORS) & set(m.PILOT)
    assert not r['ready_sources']


@pytest.mark.parametrize('missing,unchanged,status', [(False,False,'RAW_VERIFIED_CHANGED'),(False,True,'RAW_VERIFIED_UNCHANGED'),(True,False,'RAW_INITIAL_SNAPSHOT_VERIFIED_REVIEW_REQUIRED')])
def test_verified_collection(missing,unchanged,status):
    storage,calls=Storage(),[]
    r,_=invoke(scenario(missing=missing,unchanged=unchanged),storage=storage,calls=calls)
    assert r['status']=='REVIEWED_COLLECTION_VERIFIED_PENDING_ETL'
    assert r['results'][NAME]['status']==status and calls==[NAME]
    assert len(storage.objects)==2 and r['glue_invocations']==0 and not r['service_eligible']
    with pytest.raises(ValueError,match='MONTHLY_SLOT_ALREADY_CLAIMED'):
        invoke(scenario(),storage=storage,calls=calls)
    assert calls==[NAME]


def test_existing_month_skips():
    c=scenario();c[2]['sources'][NAME]=deepcopy(c[3]['sources'][NAME])
    storage,calls=Storage(),[]
    r,_=invoke(c,storage=storage,calls=calls)
    assert r['status']=='NO_REVIEWED_SOURCES_READY' and not storage.objects and not calls


def test_large_requires_explicit_optin():
    c=scenario(FILE);c[4][FILE]['large']=True
    r,_=invoke(c)
    assert r['sources'][FILE]['status']=='LARGE_DOWNLOAD_REVIEW_REQUIRED'
    r,_=invoke(c,allow_large=True)
    assert r['results'][FILE]['status']=='RAW_VERIFIED_CHANGED'


def test_approval_mismatch_blocks():
    c=scenario();c[5]['storage_approval_ref']='wrong'
    r,_=invoke(c)
    assert r['status']=='REVIEWED_COLLECTION_REVIEW_REQUIRED'
    assert r['results'][NAME]['reason']=='COLLECTED_RAW_IDENTITY_MISMATCH'


def test_removed_history_blocks():
    c=scenario();c[3]['sources'][NAME]['snapshots']={p.fingerprint(c[5]['files']):[c[6]]}
    r,_=invoke(c)
    assert r['results'][NAME]['reason']=='RAW_HISTORY_CHANGED'


def test_failure_has_no_retry():
    calls=[]
    def collect(n,r,**kw):
        calls.append(n);raise TimeoutError('timeout')
    r,_=invoke(scenario(),collector=collect)
    assert calls==[NAME] and r['status']=='REVIEWED_COLLECTION_REVIEW_REQUIRED'


def test_unsupported_source_rejected():
    g,s,b,o,_=fixture()
    with pytest.raises(ValueError,match='UNSUPPORTED_REVIEWED_SOURCE'):
        m.reviewed_plan(g,s,o,{},NOW,selected=['security_lights'])


def test_off_schedule_no_collection():
    g,s,b,a,registry,*_=scenario()
    r=m.reviewed_plan(g,s,b,registry,NOW.replace(day=2),selected=[NAME])
    assert r['sources'][NAME]['status']=='OUTSIDE_MONTHLY_WINDOW' and not r['ready_sources']
