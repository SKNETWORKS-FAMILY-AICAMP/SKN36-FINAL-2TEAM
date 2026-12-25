from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path

import pytest

from data.pipelines import plan_collection_schedule as s, plan_update_batch as p


def fixture():
    root = Path(__file__).resolve().parents[1]
    graph = json.loads((root / 'configs/update_dependencies.json').read_text())
    schedule = json.loads((root / 'configs/update_schedule.json').read_text())
    sources, tasks = p.graph(graph)
    obs = {'version': 1, 'scope': 'RAW_OBSERVATION_NOT_APPLIED_CHECKPOINT', 'graph_sha256': p.digest(graph),
           'sources': {name: {'status': 'SOURCE_NOT_REGISTERED', 'snapshots': {}} for name in sources}}
    checkpoints = {'version': 1, 'scope': 'CANDIDATE_CHECKPOINTS_NOT_APPLIED_SERVICE_STATE',
                   'graph_sha256': p.digest(graph), 'service_eligible': False, 's3_written': False,
                   'tasks': {t: {'status': 'ADAPTER_OR_DEPENDENCY_BINDING_REQUIRED'} for t in tasks}}
    for source, task in s.PILOT.items():
        domain = 'finance' if source == 'bok_base_rate' else 'policy'
        key = f'raw/{domain}/{source}/runs/20261223T000000Z_' + 'a'*32 + '/manifest.json'
        obs['sources'][source] = {'status': 'OBSERVED', 'snapshots': {'a'*64: [key]}}
        checkpoints['tasks'][task] = {'status': 'CANDIDATE_CHECKPOINT_BOUND', 'task': task, 'source_id': source,
                                    'service_eligible': False, 'raw_manifest_key': key, 'source_fingerprint': 'a'*64,
                                    'candidate_manifest_key': 'previous-candidate'}
    checkpoints['observation_sha256'] = p.digest(obs)
    return graph, schedule, obs, deepcopy(obs), checkpoints


def plan(f, stamp='2026-12-01T10:00:00+09:00'):
    return s.build(*f, as_of=datetime.fromisoformat(stamp))


def test_full_coverage_and_pilot_only():
    r = plan(fixture())
    assert len(r['sources']) == 40
    assert set(r['proposed_sources']) == set(s.PILOT)
    assert r['proposed_collection_batches'] == 1
    assert sum(row['mode'] == 'manual_review' for row in r['sources'].values()) == 38
    assert not r['execution_ready'] and not r['scheduler_deployed'] and not r['collection_slot_receipts_verified']
    assert r['collectors_executed'] == r['glue_invocations'] == 0 and not r['s3_written'] and not r['rds_written']


def test_before_window():
    r = plan(fixture(), '2026-12-01T05:59:59+09:00')
    assert not r['proposed_sources'] and r['proposed_collection_batches'] == 0
    assert r['next_monthly_window'] == '2026-12-01T06:00:00+09:00'


def test_exact_window_and_utc():
    r = plan(fixture(), '2026-11-30T21:00:00+00:00')
    assert r['next_monthly_window'] == '2027-01-01T06:00:00+09:00'
    assert r['sources']['bok_base_rate']['slot'] == 'bok_base_rate:2026-12'


def test_no_naive_time():
    with pytest.raises(ValueError, match='TIMEZONE_REQUIRED'):
        plan(fixture(), '2026-12-01T06:00:00')


def test_stable_slot_not_execution_receipt():
    f = fixture()
    a, b = plan(f), plan(f, '2026-12-01T20:00:00+09:00')
    assert a['sources']['bok_base_rate']['slot'] == b['sources']['bok_base_rate']['slot']
    assert not a['collection_slot_receipts_verified']


def test_pending_new_input_blocks_further_collection_proposal():
    f = fixture()
    row = f[3]['sources']['bok_base_rate']
    row['snapshots']['b'*64] = ['raw/finance/bok_base_rate/runs/20261224T000000Z_' + 'b'*32 + '/manifest.json']
    r = plan(f)
    assert r['sources']['bok_base_rate']['status'] == 'BLOCKED_PENDING_INPUT_REVIEW'
    assert r['proposed_sources'] == ['public_rental_notices']


def test_missing_source_blocks_pilot():
    f = fixture()
    f[3]['sources']['public_rental_notices'] = {'status': 'RAW_MISSING', 'snapshots': {}}
    r = plan(f)
    assert r['sources']['public_rental_notices']['status'] == 'BLOCKED_PENDING_INPUT_REVIEW'


@pytest.mark.parametrize('change,reason', [('missing','SCHEDULE_GRAPH_SCOPE_MISMATCH'), ('unsupported','UNSUPPORTED_AUTOMATIC_SOURCE'), ('timezone','INVALID_SCHEDULE_SCOPE'), ('time','INVALID_SCHEDULE_TIME'), ('pilot','PILOT_ADAPTER_SCOPE_CHANGED')])
def test_invalid_schedule(change, reason):
    f = fixture()
    config = f[1]
    if change == 'missing': config['sources'].pop('bok_base_rate')
    if change == 'unsupported': config['sources']['rtms_Apt']['mode'] = 'pilot_plan_only'
    if change == 'timezone': config['timezone'] = 'UTC'
    if change == 'time': config['monthly_time'] = '25:00'
    if change == 'pilot': config['sources']['bok_base_rate']['mode'] = 'manual_review'
    with pytest.raises(ValueError, match=reason): plan(f)


def test_no_proposal_on_other_days():
    r = plan(fixture(), '2026-12-24T10:00:00+09:00')
    assert r['proposed_collection_batches'] == 0
    assert r['next_monthly_window'] == '2027-01-01T06:00:00+09:00'


def test_configurable_monthly_day():
    f = fixture()
    f[1]['monthly_day'] = 15
    r = plan(f, '2026-12-15T06:00:00+09:00')
    assert r['proposed_collection_batches'] == 1
    assert r['next_monthly_window'] == '2027-01-15T06:00:00+09:00'


@pytest.mark.parametrize('day', [0, 29, True, '1'])
def test_invalid_monthly_day(day):
    f = fixture()
    f[1]['monthly_day'] = day
    with pytest.raises(ValueError, match='INVALID_MONTHLY_DAY'):
        plan(f)
