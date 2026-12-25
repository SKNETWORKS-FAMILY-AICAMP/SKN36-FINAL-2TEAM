"""Monthly observation and private review handoff; never collect or start Glue.

Seed immutable operator-reviewed state once from local files. The scheduled
runner reads the pinned state, validates the existing deployment, observes
approved raw manifests, and stores one private review report. No checkpoint
advancement or service approval. Python 3.11+.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import redirect_stdout
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import re

from data.pipelines import plan_update_batch as planner, run_update_batch as batch
from data.pipelines import plan_collection_schedule as schedule
from data.pipelines import run_monthly_update_collection as collection
from data.pipelines import run_monthly_glue_batch as guard

PREFIX = 'control/coordinator'
SCOPE = 'PINNED_COORDINATOR_REVIEW_STATE_NOT_APPLIED_CHECKPOINT'
REPORT_SCOPE = 'MONTHLY_METADATA_REVIEW_NOT_ETL_OR_SERVICE_RELEASE'
MAX_BYTES = 8 * 1024 * 1024
require = planner.require


def canonical(doc):
    return json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def validate_state(config, policy, state):
    require(set(state) == {'version', 'scope', 'baseline', 'checkpoints', 'deployment', 'service_eligible'}
            and state['version'] == 1 and state['scope'] == SCOPE
            and state['service_eligible'] is False, 'INVALID_REVIEW_STATE')
    schedule.validate(config, policy)
    baseline = state['baseline']
    batch.build(config, baseline, baseline, state['checkpoints'])
    contract = state['deployment']
    require(contract.get('connections') == [], 'S3_ONLY_DEPLOYMENT_REQUIRED')
    guard.deployment_arguments(contract, profile='rtms')
    guard.deployment_artifacts(contract)
    return state


def state_document(config, policy, baseline, checkpoints, deployment):
    return validate_state(config, policy, {'version': 1, 'scope': SCOPE,
        'baseline': baseline, 'checkpoints': checkpoints, 'deployment': deployment,
        'service_eligible': False})


def state_key(sha):
    require(isinstance(sha, str) and planner.SHA.fullmatch(sha), 'STATE_SHA_REQUIRED')
    return f'{PREFIX}/state/{sha}.json'


def report_key(now, run_id, attempt):
    require(now.utcoffset() is not None and re.fullmatch(r'[1-9][0-9]{0,19}', run_id or '')
            and re.fullmatch(r'[1-9][0-9]{0,9}', attempt or ''), 'INVALID_REVIEW_RUN_ID')
    return f'{PREFIX}/reviews/{now.astimezone(schedule.KST):%Y-%m}/{run_id}-{attempt}.json'


def put_immutable(target, key, doc):
    require(re.fullmatch(PREFIX + r'/((?:state|dispatch)/[0-9a-f]{64}\.json|reviews/\d{4}-(?:0[1-9]|1[0-2])/[1-9][0-9]{0,19}-[1-9][0-9]{0,9}\.json)', key), 'INVALID_REVIEW_OBJECT_KEY')
    payload = canonical(doc)
    require(0 < len(payload) <= MAX_BYTES, 'REVIEW_DOCUMENT_TOO_LARGE')
    sha = hashlib.sha256(payload).hexdigest()
    if '/state/' in key or '/dispatch/' in key:
        require(key.rsplit('/', 1)[-1] == sha + '.json', 'STATE_KEY_MISMATCH')
    checksum = base64.b64encode(bytes.fromhex(sha)).decode('ascii')
    def verified(head):
        require(head and head.get('ContentLength') == len(payload) and head.get('ChecksumSHA256') == checksum,
                'REVIEW_OBJECT_CHECKSUM_MISMATCH')
    head = target._head(key)
    if head is not None:
        verified(head)
        return 'REUSED'
    try:
        target.client.put_object(**target.common, Key=key, Body=payload,
            ContentLength=len(payload), ChecksumSHA256=checksum,
            ContentType='application/json', IfNoneMatch='*')
    except Exception as exc:
        if getattr(exc, 'response', {}).get('Error', {}).get('Code') not in {'412', 'PreconditionFailed'}:
            raise
        verified(target._head(key))
        return 'REUSED'
    verified(target._head(key))
    return 'VERIFIED'


def verify_deployment(state, raw, target, glue):
    d = state['deployment']
    require(raw.common == {'Bucket': d['raw_bucket'], 'ExpectedBucketOwner': d['owner']}
            and target.common == {'Bucket': d['processed_bucket'], 'ExpectedBucketOwner': d['owner']},
            'REVIEW_STORAGE_MISMATCH')
    guard.validate_deployment(glue.get_job(JobName=guard.JOB_NAME)['Job'], d, profile='rtms')
    guard.verify_deployment_artifacts(target, d)


def review(config, policy, state, registry, raw, target, audit, glue, *, now, observer=planner.observe):
    validate_state(config, policy, state)
    verify_deployment(state, raw, target, glue)
    baseline, checkpoints = state['baseline'], state['checkpoints']
    # Existing observer logs source IDs. Keep all private metadata in S3 instead.
    with redirect_stdout(io.StringIO()):
        current = observer(config, registry, raw, audit, now=now.isoformat())
    planner.validate_observation(config, current)
    impact = planner.plan(config, baseline, current)
    direct = batch.build(config, baseline, current, checkpoints)
    pilot = schedule.build(config, policy, baseline, current, checkpoints, as_of=now)
    others = collection.reviewed_plan(config, policy, current, registry, now)
    return {'version': 1, 'scope': REPORT_SCOPE, 'status': 'REVIEW_PLAN_READY_NOT_EXECUTED',
        'created_at': now.isoformat(), 'state_sha256': planner.digest(state), 'current': current,
        'impact': impact, 'direct_plan': direct, 'pilot_schedule': pilot,
        'reviewed_collection_plan': others, 'collectors_executed': 0, 'glue_invocations': 0,
        'rds_written': False, 'service_eligible': False, 'global_checkpoint_advanced': False}


def main(argv=None):
    from data.common.manifest import read_json
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='mode', required=True)
    seed = sub.add_parser('seed', help='Operator only: pin exact reviewed local state in private S3')
    for name in ('baseline', 'checkpoints', 'deployment'):
        seed.add_argument('--' + name, type=Path, required=True)
    run = sub.add_parser('observe', help='Review-only scheduled run; one immutable private report')
    run.add_argument('--state-sha256', default=os.getenv('DATA_PIPELINE_STATE_SHA256', ''))
    run.add_argument('--run-id', default=os.getenv('GITHUB_RUN_ID', ''))
    run.add_argument('--attempt', default=os.getenv('GITHUB_RUN_ATTEMPT', ''))
    a = p.parse_args(argv)
    config, policy = (read_json(planner.DATA/'configs'/name) for name in ('update_dependencies.json','update_schedule.json'))
    now = datetime.now(schedule.KST)
    from data.pipelines import run_local_backfill as local, run_processed_etl as etl, audit_raw_backfill as audit
    try:
        import boto3
        from botocore.config import Config
        if a.mode == 'seed':
            from dotenv import load_dotenv
            load_dotenv(planner.DATA.parent/'.env', override=False)
            state = state_document(config, policy, *map(read_json, (a.baseline,a.checkpoints,a.deployment)))
        else:
            state_key(a.state_sha256)
            key = report_key(now, a.run_id, a.attempt)
        raw = local.storage_client()
        target = etl.processed_client(raw)
        glue = boto3.client('glue', region_name='ap-northeast-2', config=Config(retries={'total_max_attempts':1,'mode':'standard'}))
        if a.mode == 'seed':
            verify_deployment(state, raw, target, glue)
            sha = planner.digest(state)
            print('STATE STORAGE:', put_immutable(target, state_key(sha), state))
            print('DATA_PIPELINE_STATE_SHA256:', sha)
        else:
            state = audit.read_manifest(target, state_key(a.state_sha256))
            require(planner.digest(state) == a.state_sha256, 'STATE_DIGEST_MISMATCH')
            result = review(config, policy, state, local.registry(), raw, target, audit, glue, now=now)
            put_immutable(target, key, result)
            # Deliberately no raw keys, fingerprints, documents or operator info in public logs.
            print('REVIEW REPORT STORED: PASS')
            print('CHANGED SOURCES:', len(result['impact']['changed_sources']))
            print('UNRESOLVED SOURCES:', len(result['impact']['blocked_sources']))
            print('DIRECT READY TASKS:', len(result['direct_plan']['ready_tasks']))
            print('REVIEWED COLLECTION READY:', len(result['reviewed_collection_plan']['ready_sources']))
        print('COLLECTORS EXECUTED: 0\nGLUE INVOCATIONS: 0\nRDS WRITES: 0\nSERVICE ELIGIBLE: False')
        return 0
    except Exception as exc:
        print('COORDINATOR REVIEW FAILED:', audit.safe_error(exc))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
