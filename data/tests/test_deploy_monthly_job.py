from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import base64
import hashlib

import pytest

from data.pipelines import run_monthly_glue_batch as g
from infra.glue.monthly_update import deploy_monthly_job as d
from test_run_monthly_glue_batch import DEPLOYMENT


@pytest.fixture
def setup(tmp_path):
    contract = deepcopy(DEPLOYMENT)
    contract['connections'] = []
    paths = {}
    for field, name in g.ASSET_NAMES.items():
        path = tmp_path / name
        path.write_bytes(field.encode())
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        contract[field] = f"s3://{contract['processed_bucket']}/{g.DEPLOYMENT_PREFIX}/{sha}/{name}"
        paths[field] = path
        if field == 'bundle_uri':
            contract['bundle_sha256'] = sha
    return contract, paths


class Missing(Exception):
    response = {'Error': {'Code':'EntityNotFoundException'}}


class Target:
    def __init__(self, contract):
        self.common = {'Bucket':contract['processed_bucket'],'ExpectedBucketOwner':contract['owner']}
        self.objects = {}
        self.client = self
        self.writes = []

    def _head(self,key):
        return self.objects.get(key)

    def put_object(self, Key, Body, ContentLength, ChecksumSHA256, IfNoneMatch, **kwargs):
        assert kwargs == self.common and IfNoneMatch == '*'
        assert Key not in self.objects
        data = Body.read()
        assert len(data) == ContentLength
        assert base64.b64encode(hashlib.sha256(data).digest()).decode() == ChecksumSHA256
        self.objects[Key] = {'ContentLength':ContentLength,'ChecksumSHA256':ChecksumSHA256}
        self.writes.append(Key)


class Glue:
    def __init__(self):
        self.job = None
        self.creates = 0

    def get_job(self, JobName):
        assert JobName == g.JOB_NAME
        if self.job is None:
            raise Missing()
        return {'Job':self.job}

    def create_job(self, **spec):
        self.creates += 1
        self.job = deepcopy(spec)
        return {'Name':spec['Name']}


def test_no_vpc_only_rtms(setup):
    contract, _ = setup
    spec = d.job_spec(contract)
    assert 'Connections' not in spec
    assert spec['Timeout'] == 10 and spec['NumberOfWorkers'] == 2
    assert spec['MaxRetries'] == 0
    assert spec['NonOverridableArguments']['--TempDir'] == 's3://test-processed/aws-glue-temp/monthly-update/'
    assert spec['NonOverridableArguments']['--scriptLocation'] == contract['script_uri']
    with pytest.raises(ValueError,match='DEPLOYMENT_CONNECTION_REVIEW_REQUIRED'):
        g.validate_deployment(spec,contract)
    spec['Connections'] = {'Connections':['unexpected']}
    with pytest.raises(ValueError,match='GLUE_JOB_CONFIGURATION_MISMATCH'):
        g.validate_deployment(spec,contract,profile='rtms')


def test_unpinned_assets_rejected(setup):
    contract, _ = setup
    contract['script_uri'] = 's3://test-processed/worker.py'
    with pytest.raises(ValueError,match='CONTENT_ADDRESSED_DEPLOYMENT_ASSET_REQUIRED'):
        d.job_spec(contract)


def test_create_and_verify_once(setup):
    contract,paths=setup
    target,glue=Target(contract),Glue()
    spec=d.job_spec(contract)
    assert d.deploy(contract,spec,paths,target=target,glue=glue)=='JOB_DEFINITION_CREATED_AND_VERIFIED'
    assert len(target.writes)==3 and glue.creates==1
    assert d.deploy(contract,spec,paths,target=target,glue=glue)=='EXISTING_JOB_VERIFIED'
    assert len(target.writes)==3 and glue.creates==1


def test_existing_drift_no_update(setup):
    contract,paths=setup
    target,glue=Target(contract),Glue()
    spec=d.job_spec(contract)
    glue.job=dict(spec,Timeout=60)
    with pytest.raises(ValueError,match='GLUE_JOB_CONFIGURATION_MISMATCH'):
        d.deploy(contract,spec,paths,target=target,glue=glue)
    assert not target.writes and not glue.creates


def test_changed_remote_artifact(setup):
    contract,paths=setup
    target,glue=Target(contract),Glue()
    spec=d.job_spec(contract)
    d.deploy(contract,spec,paths,target=target,glue=glue)
    target.objects[target.writes[0]]['ChecksumSHA256']='bad'
    with pytest.raises(ValueError,match='DEPLOYMENT_ASSET_CHECKSUM_MISMATCH'):
        g.verify_deployment_artifacts(target,contract)
    with pytest.raises(ValueError,match='DEPLOYMENT_ASSET_CHECKSUM_MISMATCH'):
        d.deploy(contract,spec,paths,target=target,glue=glue)
    assert len(target.writes)==3 and glue.creates==1


def test_reuse_preexisting_assets(setup):
    contract,paths=setup
    target,glue=Target(contract),Glue()
    field,(key,sha)=next(iter(g.deployment_artifacts(contract).items()))
    assert d.put_asset(target,key,paths[field],sha)=='VERIFIED'
    assert d.deploy(contract,d.job_spec(contract),paths,target=target,glue=glue)=='JOB_DEFINITION_CREATED_AND_VERIFIED'
    assert len(target.writes)==3


def test_wheel_archive_review(tmp_path):
    from test_worker_wheels import wheel
    from infra.glue.monthly_update import build_worker_wheels as w
    folder=tmp_path/'wheels';folder.mkdir()
    for name in w.REQUIRED | {'shapely','pyproj','pyshp','pytest','numpy'}:
        wheel(folder,name)
    w.pack(folder,tmp_path)
    assert d.verify_wheel_archive(tmp_path).is_file()
    (tmp_path/'requirements.lock').write_text('changed',encoding='utf-8')
    with pytest.raises(ValueError,match='WHEEL_LOCK_MISMATCH'):
        d.verify_wheel_archive(tmp_path)
