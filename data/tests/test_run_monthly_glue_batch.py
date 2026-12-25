from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
import json

import pytest

from data.pipelines import run_monthly_glue_batch as g, plan_update_batch as p
from data.pipelines import run_monthly_update_collection as m
from test_plan_collection_schedule import fixture
from test_run_monthly_update_collection import Storage

NOW = datetime.fromisoformat('2027-01-01T10:00:00+09:00')
SCRIPT = 's3://test-assets/worker.py'
DEPLOYMENT = {'script_uri': SCRIPT, 'bundle_uri': 's3://test-assets/source.zip',
              'bundle_sha256': 'a'*64, 'wheels_uri': 's3://test-assets/runtime.gluewheels.zip',
              'role': 'arn:aws:iam::123456789012:role/worker', 'owner': '123456789012',
              'raw_bucket': 'test-raw', 'processed_bucket': 'test-processed',
              'connections': ['reviewed-private-connection']}
PINNED = {'--job-language':'python','--extra-files': DEPLOYMENT['bundle_uri'],
          '--worker-bundle':'source.zip','--worker-bundle-sha256':DEPLOYMENT['bundle_sha256'],
          '--additional-python-modules':DEPLOYMENT['wheels_uri'],'--python-modules-installer-option':'--no-index',
          '--raw-bucket':DEPLOYMENT['raw_bucket'],'--processed-bucket':DEPLOYMENT['processed_bucket'],
          '--bucket-owner':DEPLOYMENT['owner']}


class Glue:
    def __init__(self):
        self.calls = []
        self.meta = SimpleNamespace(config=SimpleNamespace(retries={'total_max_attempts': 1}))
        self.job = {'Name': g.JOB_NAME, 'Command': {'ScriptLocation': SCRIPT,'Name':'glueetl','PythonVersion':'3'},
                    'MaxRetries': 0, 'ExecutionProperty': {'MaxConcurrentRuns': 1}, 'JobRunQueuingEnabled': False,
                    'Role':DEPLOYMENT['role'],'GlueVersion':'5.0','WorkerType':'G.1X','NumberOfWorkers':2,'Timeout':10,
                    'Connections':{'Connections':DEPLOYMENT['connections'][:]}, 'NonOverridableArguments':deepcopy(PINNED)}

    def get_job(self, **kwargs):
        return {'Job': self.job}

    def start_job_run(self, **kwargs):
        self.calls.append(kwargs)
        return {'JobRunId': 'jr_test'}


def setup_case(changed=None):
    if changed is None:
        changed = set(g.schedule.PILOT)
    config, policy, baseline, current, cp = fixture()
    registry, results = {}, {}
    for source, task in g.schedule.PILOT.items():
        domain = 'finance' if source == 'bok_base_rate' else 'policy'
        registry[source] = {'domain': domain}
        key = f'raw/{domain}/{source}/runs/20270101T000000Z_' + 'b'*32 + '/manifest.json'
        fp = 'b'*64 if source in changed else 'a'*64
        current['sources'][source]['snapshots'].setdefault(fp, []).append(key)
        results[source] = {'status': 'RAW_VERIFIED_CHANGED' if source in changed else 'RAW_VERIFIED_UNCHANGED',
                           'raw_manifest_key': key, 'fingerprint': fp}
    target = Storage()
    prefix = m.slot_prefix(NOW)
    claim = {'version': 1, 'scope': 'MONTHLY_PILOT_COLLECTION_CLAIM', 'month': '2027-01',
             'schedule_sha256': p.digest(policy), 'baseline_sha256': p.digest(baseline),
             'checkpoint_sha256': p.digest(cp), 'sources': sorted(g.schedule.PILOT), 'service_eligible': False}
    result = {'version': 1, 'scope': 'MONTHLY_PILOT_COLLECTION_RESULT', 'claim_key': prefix+'/collection_claim.json',
              'claim_sha256': p.digest(claim), 'status': 'COLLECTION_VERIFIED', 'verification_error': None,
              'observation_sha256': p.digest(current), 'glue_invocations': 0, 'rds_written': False,
              'service_eligible': False, 'results': results}
    m.put_once(target, prefix+'/collection_claim.json', claim)
    m.put_once(target, prefix+'/collection_result.json', result)
    audit = SimpleNamespace(read_manifest=lambda s, k: json.loads(s.objects[k]['Body']))
    return (config, policy, baseline, current, cp, registry, None, target, audit, Glue())


def submit(case, **kwargs):
    defaults = dict(expected_deployment=deepcopy(DEPLOYMENT), now=NOW, clock=lambda: NOW,
                    observer=lambda *a, **k: case[3], verifier=lambda *a: None)
    defaults.update(kwargs)
    return g.dispatch(*case, **defaults)


def test_no_change_never_connects():
    case = setup_case(set())
    out = submit(case, observer=lambda *a, **k: pytest.fail('network'))
    assert out['status'] == 'NO_READY_TASKS' and out['glue_invocations'] == 0
    assert len(case[7].objects) == 2 and not case[9].calls


def test_changed_two_tasks_one_glue_call():
    case = setup_case()
    out = submit(case)
    assert out['status'] == 'GLUE_SUBMITTED_NOT_COMPLETED'
    assert out['glue_invocations'] == 1 and len(case[9].calls) == 1
    claim = json.loads(case[7].objects[m.slot_prefix(NOW)+'/glue_claim.json']['Body'])
    assert len(claim['tasks']) == 2 and 'legal_conversion_rules' in claim['pending_downstream']
    assert not claim['rds_written'] and not claim['service_eligible']


def test_duplicate_month_never_calls_twice():
    case = setup_case()
    submit(case)
    with pytest.raises(ValueError, match='MONTHLY_SLOT_ALREADY_CLAIMED'):
        submit(case)
    assert len(case[9].calls) == 1


def test_single_change_one_call():
    case = setup_case({'bok_base_rate'})
    assert submit(case)['glue_invocations'] == 1
    claim = json.loads(case[7].objects[m.slot_prefix(NOW)+'/glue_claim.json']['Body'])
    assert len(claim['tasks']) == 1


def test_outside_window():
    case = setup_case()
    assert submit(case, now=NOW.replace(day=2))['status'] == 'OUTSIDE_MONTHLY_WINDOW'
    assert not case[9].calls


def test_receipt_mismatch_blocks_before_claim():
    case = setup_case()
    case[3]['created_at'] = 'changed'
    with pytest.raises(ValueError, match='COLLECTION_RESULT_MISMATCH'):
        submit(case)
    assert len(case[7].objects) == 2 and not case[9].calls


def test_live_change_blocks():
    case = setup_case()
    live = deepcopy(case[3]); live['sources']['bok_base_rate']['snapshots'].clear()
    with pytest.raises(ValueError):
        submit(case, observer=lambda *a, **k: live)
    assert len(case[7].objects) == 2 and not case[9].calls


@pytest.mark.parametrize('field,value', [('MaxRetries', 1), ('ExecutionProperty', {'MaxConcurrentRuns': 2}), ('JobRunQueuingEnabled', True)])
def test_wrong_job_settings_block(field, value):
    case = setup_case()
    case[9].job[field] = value
    with pytest.raises(ValueError, match='GLUE_JOB_CONFIGURATION_MISMATCH'):
        submit(case)
    assert len(case[7].objects) == 2 and not case[9].calls


def test_sdk_retry_disabled_before_claim():
    case = setup_case()
    case[9].meta.config.retries = {'total_max_attempts': 2}
    with pytest.raises(ValueError, match='GLUE_CLIENT_RETRIES_MUST_BE_DISABLED'):
        submit(case)
    assert len(case[7].objects) == 2 and not case[9].calls


def test_uncertain_start_consumes_slot():
    case = setup_case()
    def fail(**kwargs):
        case[9].calls.append(kwargs)
        raise TimeoutError()
    case[9].start_job_run = fail
    out = submit(case)
    assert out['status'] == 'SUBMISSION_UNCONFIRMED_REVIEW_REQUIRED' and out['glue_invocations'] is None
    with pytest.raises(ValueError, match='MONTHLY_SLOT_ALREADY_CLAIMED'):
        submit(case)
    assert len(case[9].calls) == 1


@pytest.mark.parametrize('field,value', [('GlueVersion','4.0'),('NumberOfWorkers',10),('Timeout',60),
    ('WorkerType','G.2X'),('Role','another-role'),('Connections',{}),('DefaultArguments',{'--extra-py-files':'s3://bad/code.zip'})])
def test_deployment_drift_blocks(field,value):
    case=setup_case(); case[9].job[field]=value
    with pytest.raises(ValueError,match='GLUE_JOB_CONFIGURATION_MISMATCH'): submit(case)
    assert len(case[7].objects)==2 and not case[9].calls


@pytest.mark.parametrize('arg', list(PINNED))
def test_immutable_arg_missing_blocks(arg):
    case=setup_case(); case[9].job['NonOverridableArguments'].pop(arg)
    with pytest.raises(ValueError,match='GLUE_JOB_CONFIGURATION_MISMATCH'): submit(case)
    assert not case[9].calls and len(case[7].objects)==2


def test_no_trusted_contract_blocks():
    case=setup_case()
    with pytest.raises(ValueError,match='TRUSTED_DEPLOYMENT_CONTRACT_REQUIRED'): submit(case,expected_deployment={})
    assert not case[9].calls
