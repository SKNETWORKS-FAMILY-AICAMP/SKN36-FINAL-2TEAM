"""Prepare/deploy only the S3-only monthly Glue job definition; never start it.

The default is offline. --deploy writes three content-addressed code/runtime
artifacts to the existing processed bucket and creates a single job if absent.
No IAM/VPC/bucket/scheduler creation, Glue execution, or service promotion.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path
import shutil
import zipfile

from data.pipelines import run_monthly_glue_batch as guard
from infra.glue.monthly_update import build_worker_bundle as source, build_worker_wheels as wheels

REGION = 'ap-northeast-2'
require = guard.require


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def save(path, doc):
    with path.open('x', encoding='utf-8') as f:
        json.dump(doc, f, indent=2, ensure_ascii=False)
        f.write('\n')


def verify_wheel_archive(folder):
    manifest = read(folder / 'wheel_manifest.json')
    require(manifest.get('scope') == 'GLUE_5_0_CP311_LINUX_X86_64_WHEEL_ARTIFACT'
            and manifest.get('archive') == guard.ASSET_NAMES['wheels_uri'], 'WHEEL_MANIFEST_MISMATCH')
    archive = folder / manifest['archive']
    records = wheels.inspect_wheels(folder / 'wheels')
    require(records == manifest['wheels'] and {'shapely','pyproj','pyshp','pytest','numpy'} <= {r['name'] for r in records},
            'RTMS_RUNTIME_WHEELS_REQUIRED')
    require(wheels.sha(archive) == manifest['archive_sha256'], 'WHEEL_ARCHIVE_HASH_MISMATCH')
    expected_lock = ''.join(f"{r['name']}=={r['version']} --hash=sha256:{r['sha256']}\n" for r in sorted(records, key=lambda x: x['name']))
    require((folder/'requirements.lock').read_text(encoding='utf-8') == expected_lock, 'WHEEL_LOCK_MISMATCH')
    with zipfile.ZipFile(archive) as z:
        require(len(z.namelist()) == len(records) and set(z.namelist()) == {r['filename'] for r in records}, 'WHEEL_ARCHIVE_FILE_SET_MISMATCH')
        for r in records:
            require(z.getinfo(r['filename']).file_size == r['bytes'], 'WHEEL_ARCHIVE_SIZE_MISMATCH')
            with z.open(r['filename']) as f:
                require(hashlib.file_digest(f, 'sha256').hexdigest() == r['sha256'], 'WHEEL_ARCHIVE_MEMBER_MISMATCH')
    return archive


def job_spec(contract):
    spec = {
        'Name': guard.JOB_NAME,
        'Description': 'EscapeHome monthly S3 candidate ETL (reviewed inputs only; no RDS)',
        'Role': contract['role'],
        'Command': {'Name':'glueetl', 'ScriptLocation':contract['script_uri'], 'PythonVersion':'3'},
        'GlueVersion':'5.0', 'WorkerType':'G.1X', 'NumberOfWorkers':2,
        'Timeout':10, 'MaxRetries':0, 'ExecutionClass':'STANDARD',
        'ExecutionProperty': {'MaxConcurrentRuns':1}, 'JobRunQueuingEnabled':False,
        'NonOverridableArguments': guard.deployment_arguments(contract, profile='rtms'),
    }
    require(contract['connections'] == [], 'S3_ONLY_DEPLOYMENT_REQUIRED')
    guard.validate_deployment(spec, contract, profile='rtms')
    return spec


def prepare(root, wheel_dir, out, owner, raw_bucket, processed_bucket):
    archive = verify_wheel_archive(wheel_dir)
    out.mkdir(parents=True, exist_ok=False)
    paths = {'script_uri':out/guard.ASSET_NAMES['script_uri'], 'bundle_uri':out/guard.ASSET_NAMES['bundle_uri'], 'wheels_uri':archive}
    shutil.copyfile(root/'infra/glue/monthly_update/worker_bootstrap.py', paths['script_uri'])
    source.build(root, paths['bundle_uri'], profile='rtms')
    hashes = {k:wheels.sha(p) for k,p in paths.items()}
    contract = {'owner':owner, 'raw_bucket':raw_bucket, 'processed_bucket':processed_bucket,
                'role':f'arn:aws:iam::{owner}:role/AWSGlueServiceRole-EscapeHome', 'connections':[],
                'bundle_sha256':hashes['bundle_uri']}
    contract.update({k:f's3://{processed_bucket}/{guard.DEPLOYMENT_PREFIX}/{hashes[k]}/{name}' for k,name in guard.ASSET_NAMES.items()})
    spec = job_spec(contract)
    save(out/'deployment.json', contract)
    save(out/'job_definition.json', spec)
    return contract, spec, paths


def verify_bucket(s3, bucket, owner):
    args = {'Bucket':bucket,'ExpectedBucketOwner':owner}
    s3.head_bucket(**args)
    require(s3.get_bucket_location(**args)['LocationConstraint'] == REGION, 'BUCKET_REGION_MISMATCH')
    block = s3.get_public_access_block(**args)['PublicAccessBlockConfiguration']
    require(all(block.get(k) is True for k in ('BlockPublicAcls','IgnorePublicAcls','BlockPublicPolicy','RestrictPublicBuckets')), 'PUBLIC_ACCESS_BLOCK_REQUIRED')
    rules = s3.get_bucket_encryption(**args)['ServerSideEncryptionConfiguration']['Rules']
    # KMS requires a separate role/key permissions review. Don't infer it from S3 rights.
    require(rules and all(r.get('ApplyServerSideEncryptionByDefault',{}).get('SSEAlgorithm') == 'AES256' for r in rules), 'SSE_S3_REQUIRED_OR_KMS_REVIEW')


def put_asset(target, key, path, sha):
    size = path.stat().st_size
    require(0 < size <= 1024**3 and wheels.sha(path) == sha, 'DEPLOYMENT_LOCAL_ASSET_CHANGED')
    checksum = base64.b64encode(bytes.fromhex(sha)).decode('ascii')
    def verify(head):
        require(head and head.get('ContentLength') == size and head.get('ChecksumSHA256') == checksum, 'DEPLOYMENT_ASSET_CHECKSUM_MISMATCH')
    head = target._head(key)
    if head is not None:
        verify(head)
        return 'REUSED'
    try:
        with path.open('rb') as f:
            target.client.put_object(**target.common, Key=key, Body=f, ContentLength=size, ChecksumSHA256=checksum, IfNoneMatch='*')
    except Exception as exc:
        if getattr(exc,'response',{}).get('Error',{}).get('Code') not in ('412','PreconditionFailed'):
            raise
    verify(target._head(key))
    return 'VERIFIED'


def deploy(contract, spec, paths, *, target, glue):
    require(spec == job_spec(contract), 'JOB_SPEC_MISMATCH')
    require(target.common == {'Bucket':contract['processed_bucket'],'ExpectedBucketOwner':contract['owner']}, 'DEPLOYMENT_STORAGE_MISMATCH')
    # No job updates: an existing differently configured definition requires review.
    try:
        existing = glue.get_job(JobName=guard.JOB_NAME)['Job']
    except Exception as exc:
        if getattr(exc,'response',{}).get('Error',{}).get('Code') != 'EntityNotFoundException':
            raise
        existing = None
    if existing is not None:
        guard.validate_deployment(existing, contract, profile='rtms')
        guard.verify_deployment_artifacts(target, contract)
        return 'EXISTING_JOB_VERIFIED'
    for field, (key, sha) in guard.deployment_artifacts(contract).items():
        print('ASSET:', field, put_asset(target,key,paths[field],sha), flush=True)
    guard.verify_deployment_artifacts(target, contract)
    result = glue.create_job(**spec)
    require(result.get('Name') == guard.JOB_NAME, 'JOB_CREATION_UNCONFIRMED')
    guard.validate_deployment(glue.get_job(JobName=guard.JOB_NAME)['Job'], contract, profile='rtms')
    return 'JOB_DEFINITION_CREATED_AND_VERIFIED'


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--owner', required=True)
    p.add_argument('--raw-bucket', required=True)
    p.add_argument('--processed-bucket', required=True)
    p.add_argument('--wheel-dir', type=Path, required=True)
    p.add_argument('--output-dir', type=Path, required=True)
    p.add_argument('--deploy', action='store_true', help='Explicitly upload code/runtime assets and create job definition only')
    a = p.parse_args(argv)
    root = Path(__file__).resolve().parents[3]
    out = a.output_dir.resolve()
    require(not out.is_relative_to(root), 'DEPLOYMENT_OUTPUT_OUTSIDE_REPO_REQUIRED')
    contract, spec, paths = prepare(root,a.wheel_dir.resolve(),out,a.owner,a.raw_bucket,a.processed_bucket)
    print('DEPLOYMENT CONTRACT:',out/'deployment.json',flush=True)
    print('WORKER BUNDLE SHA256:',contract['bundle_sha256'],flush=True)
    if not a.deploy:
        print('DEPLOYMENT: OFFLINE_PLAN_ONLY\nS3 WRITES: 0\nGLUE JOBS CREATED: 0')
    else:
        import boto3
        from botocore.config import Config
        from dotenv import load_dotenv
        from data.pipelines.raw_storage import RawStorage
        load_dotenv(root/'.env',override=False)
        session = boto3.Session(region_name=REGION)
        cfg = Config(retries={'total_max_attempts':1,'mode':'standard'})
        require(session.client('sts',config=cfg).get_caller_identity()['Account'] == a.owner, 'AWS_ACCOUNT_MISMATCH')
        s3 = session.client('s3',config=cfg)
        for bucket in (a.raw_bucket,a.processed_bucket):
            verify_bucket(s3,bucket,a.owner)
        target = RawStorage(s3,a.processed_bucket,a.owner)
        status = deploy(contract,spec,paths,target=target,glue=session.client('glue',config=cfg))
        save(out/'deployment_receipt.json',{'status':status,'job_name':guard.JOB_NAME,'contract':contract,
             'glue_invocations':0,'rds_written':False,'service_eligible':False,'runtime_e2e_verified':False})
        print('DEPLOYMENT:',status)
    print('GLUE INVOCATIONS: 0\nRDS WRITES: 0\nSERVICE ELIGIBLE: False')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
