import base64
from copy import deepcopy
from datetime import datetime
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from data.pipelines import run_scheduled_review as s
from data.pipelines import run_monthly_glue_batch as g
from infra.glue.monthly_update import deploy_monthly_job as d
from test_plan_collection_schedule import fixture
from test_run_monthly_glue_batch import DEPLOYMENT


class Storage:
    def __init__(self, bucket, owner):
        self.common = {'Bucket': bucket, 'ExpectedBucketOwner': owner}
        self.client = self
        self.objects = {}
        self.writes = []

    def _head(self, key):
        return self.objects.get(key)

    def put_object(self, Key, Body, ContentLength, ChecksumSHA256, IfNoneMatch, **kwargs):
        assert IfNoneMatch == '*' and kwargs['ExpectedBucketOwner'] == self.common['ExpectedBucketOwner']
        assert Key not in self.objects
        assert ContentLength == len(Body)
        assert ChecksumSHA256 == base64.b64encode(hashlib.sha256(Body).digest()).decode()
        self.objects[Key] = {'ContentLength': ContentLength, 'ChecksumSHA256': ChecksumSHA256}
        self.writes.append(Key)


@pytest.fixture
def case():
    config, policy, baseline, current, checkpoints = fixture()
    contract = deepcopy(DEPLOYMENT)
    contract['connections'] = []
    for field, name in g.ASSET_NAMES.items():
        sha = hashlib.sha256(name.encode()).hexdigest()
        contract[field] = f"s3://{contract['processed_bucket']}/{g.DEPLOYMENT_PREFIX}/{sha}/{name}"
        if field == 'bundle_uri':
            contract['bundle_sha256'] = sha
    state = s.state_document(config, policy, baseline, checkpoints, contract)
    raw = Storage(contract['raw_bucket'], contract['owner'])
    target = Storage(contract['processed_bucket'], contract['owner'])
    for key, sha in g.deployment_artifacts(contract).values():
        target.objects[key] = {'ContentLength': 10, 'ChecksumSHA256':base64.b64encode(bytes.fromhex(sha)).decode()}
    glue = SimpleNamespace(get_job=lambda **kwargs: {'Job': d.job_spec(contract)})
    now = datetime.fromisoformat('2027-01-01T06:00:00+09:00')
    return config, policy, state, current, raw, target, glue, now


def test_review_no_execution(case):
    config, policy, state, current, raw, target, glue, now = case
    registry = {}
    result = s.review(config, policy, state, registry, raw, target, None, glue,
                      now=now, observer=lambda *args, **kwargs: current)
    assert result['status'] == 'REVIEW_PLAN_READY_NOT_EXECUTED'
    assert result['current'] == current and result['state_sha256'] == s.planner.digest(state)
    assert result['collectors_executed'] == result['glue_invocations'] == 0
    assert not result['rds_written'] and not result['global_checkpoint_advanced']
    assert not target.writes and not raw.writes


def test_drift_blocks_observation(case):
    config, policy, state, current, raw, target, glue, now = case
    target.objects.clear()
    with pytest.raises(ValueError, match='DEPLOYMENT_ASSET_CHECKSUM_MISMATCH'):
        s.review(config, policy, state, {}, raw, target, None, glue, now=now,
                 observer=lambda *a, **kw: pytest.fail('must not observe'))


def test_immutable_state_and_report(case):
    _, _, state, _, _, target, _, now = case
    key = s.state_key(s.planner.digest(state))
    assert s.put_immutable(target, key, state) == 'VERIFIED'
    assert s.put_immutable(target, key, state) == 'REUSED'
    report = s.report_key(now, '1','1')
    assert report.endswith('/2027-01/1-1.json')
    assert s.put_immutable(target, report, {'count': 0}) == 'VERIFIED'
    with pytest.raises(ValueError, match='REVIEW_OBJECT_CHECKSUM_MISMATCH'):
        s.put_immutable(target, report, {'count': 1})
    assert target.writes == [key, report]


@pytest.mark.parametrize('key', ['../a', 'control/coordinator/state/x.json', 'control/coordinator/reviews/2027-13/1-1.json', 'processed/candidates/price/a'])
def test_no_other_writes(case,key):
    target = case[5]
    with pytest.raises(ValueError,match='INVALID_REVIEW_OBJECT_KEY'):
        s.put_immutable(target,key,{})
    assert not target.writes


def test_invalid_state(case):
    config, policy, state, *_ = case
    state['checkpoints']['observation_sha256'] = 'f'*64
    with pytest.raises(ValueError,match='CHECKPOINT_SCOPE_MISMATCH'):
        s.validate_state(config,policy,state)


def test_workflow_and_policy_scope():
    import json
    import yaml
    root=Path(__file__).resolve().parents[2]
    workflow=yaml.load((root/'.github/workflows/data-monthly-review.yml').read_text(), Loader=yaml.BaseLoader)
    assert set(workflow['on']) == {'schedule','workflow_dispatch'}
    job=workflow['jobs']['review']
    assert job['environment']=='data-pipeline' and job['if']=="github.ref == 'refs/heads/dev'"
    assert job['permissions']=={'contents':'read','id-token':'write'}
    assert any('--require-hashes' in step.get('run','') for step in job['steps'])
    assert workflow['on']['schedule']==[{'cron':'0 6 1 * *','timezone':'Asia/Seoul'}]
    policy=json.loads((root/'infra/glue/monthly_update/github_review_policy.json').read_text())
    statements=policy['Statement']
    assert all(s['Effect']=='Allow' for s in statements)
    writes=[s for s in statements if s['Action']=='s3:PutObject']
    assert len(writes)==1 and writes[0]['Resource'].endswith('/control/coordinator/reviews/*')
    assert writes[0]['Condition']=={'StringEquals':{'s3:if-none-match':'*'}}
    assert 'StartJobRun' not in json.dumps(policy)
