"""Monthly Glue dispatch guard. CLI is offline only until the worker is deployed.
One shared S3 claim per KST month. An ambiguous submission consumes the slot.
No automatic Glue retry, RDS write, or service promotion.
"""
from __future__ import annotations

import argparse
import base64
import re
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from data.pipelines import (
    plan_update_batch as planner, run_update_batch as batch,
    plan_collection_schedule as schedule, run_monthly_update_collection as collection,
)

require = planner.require
JOB_NAME = 'escapehome-monthly-update'


def build(config, policy, baseline, current, checkpoints, *, now):
    day, cutoff = schedule.validate(config, policy)
    require(now.utcoffset() is not None, 'TIMEZONE_REQUIRED')
    now = now.astimezone(schedule.KST)
    plan = batch.build(config, baseline, current, checkpoints)
    ready = plan['ready_tasks']
    blocked = [t for t in schedule.PILOT.values() if plan['tasks'][t]['status'] == 'BLOCKED']
    pending = [t for t in plan['affected_tasks'] if t not in ready]
    window = now.day == day and now.time() >= cutoff
    status = ('PILOT_INPUT_REVIEW_REQUIRED' if blocked else
              'NO_READY_TASKS' if not ready else
              'OUTSIDE_MONTHLY_WINDOW' if not window else 'PILOT_DISPATCH_REVIEW_REQUIRED')
    return {'status': status, 'month': now.strftime('%Y-%m'), 'ready_tasks': ready,
            'pending_downstream': pending, 'blocked_pilot_tasks': blocked,
            'proposed_glue_invocations': int(status == 'PILOT_DISPATCH_REVIEW_REQUIRED'),
            'glue_invocations': 0, 's3_written': False, 'rds_written': False,
            'service_eligible': False, 'plan': plan}


def verify_receipts(target, audit, prefix, config, policy, baseline, current, checkpoints, plan, registry):
    claim_key = prefix + '/collection_claim.json'
    claim = audit.read_manifest(target, claim_key)
    result = audit.read_manifest(target, prefix + '/collection_result.json')
    require(claim.get('version') == 1 and claim.get('scope') == 'MONTHLY_PILOT_COLLECTION_CLAIM'
            and claim.get('month') == prefix.split('/')[-1]
            and claim.get('schedule_sha256') == planner.digest(policy)
            and claim.get('baseline_sha256') == planner.digest(baseline)
            and claim.get('checkpoint_sha256') == planner.digest(checkpoints)
            and claim.get('sources') == sorted(schedule.PILOT)
            and claim.get('service_eligible') is False, 'COLLECTION_CLAIM_MISMATCH')
    require(result.get('version') == 1 and result.get('scope') == 'MONTHLY_PILOT_COLLECTION_RESULT'
            and result.get('claim_key') == claim_key and result.get('claim_sha256') == planner.digest(claim)
            and result.get('status') == 'COLLECTION_VERIFIED' and result.get('verification_error') is None
            and result.get('observation_sha256') == planner.digest(current)
            and result.get('glue_invocations') == 0 and result.get('rds_written') is False
            and result.get('service_eligible') is False
            and set(result.get('results', {})) == set(schedule.PILOT), 'COLLECTION_RESULT_MISMATCH')
    for source, task in schedule.PILOT.items():
        row = result['results'][source]
        fp, key = batch.select_latest(current['sources'][source], registry[source]['domain'], source)
        expected = 'RAW_VERIFIED_CHANGED' if task in plan['ready_tasks'] else 'RAW_VERIFIED_UNCHANGED'
        require(row.get('status') == expected and row.get('raw_manifest_key') == key
                and row.get('fingerprint') == fp, 'COLLECTION_SOURCE_MISMATCH')
    return claim, result


DEPLOYMENT_PREFIX = 'deployment/monthly_update/objects'
ASSET_NAMES = {'script_uri': 'worker_bootstrap.py', 'bundle_uri': 'worker.zip',
               'wheels_uri': 'escapehome-worker.gluewheels.zip'}


def deployment_artifacts(expected):
    """No-VPC RTMS deployment pins all three immutable assets in Processed."""
    artifacts = {}
    for field, name in ASSET_NAMES.items():
        prefix = f"s3://{expected['processed_bucket']}/{DEPLOYMENT_PREFIX}/"
        uri = expected[field]
        match = re.fullmatch(re.escape(prefix) + r'([0-9a-f]{64})/' + re.escape(name), uri)
        require(match is not None, 'CONTENT_ADDRESSED_DEPLOYMENT_ASSET_REQUIRED')
        artifacts[field] = (uri.split('/', 3)[3], match[1])
    require(artifacts['bundle_uri'][1] == expected['bundle_sha256'], 'DEPLOYMENT_BUNDLE_SHA_MISMATCH')
    return artifacts


def verify_deployment_artifacts(target, expected):
    require(target.common == {'Bucket': expected['processed_bucket'], 'ExpectedBucketOwner': expected['owner']},
            'DEPLOYMENT_STORAGE_MISMATCH')
    for key, sha in deployment_artifacts(expected).values():
        head = target._head(key)
        require(head and type(head.get('ContentLength')) is int and head['ContentLength'] > 0
                and head.get('ChecksumSHA256') == base64.b64encode(bytes.fromhex(sha)).decode('ascii'),
                'DEPLOYMENT_ASSET_CHECKSUM_MISMATCH')


def deployment_arguments(expected, *, profile="pilot"):
    """Reject job drift before taking the monthly claim. No AWS mutations.

    `expected` is the independently reviewed deployment contract, not a
    projection of get_job(). Artifact contents and IAM need separate review.
    """
    fields = {'script_uri', 'bundle_uri', 'bundle_sha256', 'wheels_uri',
              'role', 'raw_bucket', 'processed_bucket', 'owner', 'connections'}
    require(isinstance(expected, dict) and set(expected) == fields,
            'TRUSTED_DEPLOYMENT_CONTRACT_REQUIRED')
    bucket = r'[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]'
    uri = r's3://' + bucket + r'/[A-Za-z0-9_./-]+'
    owner = expected['owner']
    require(isinstance(owner, str) and re.fullmatch(r'\d{12}', owner) and
            all(isinstance(expected[k], str) and re.fullmatch(bucket, expected[k])
                for k in ('raw_bucket', 'processed_bucket')) and
            expected['raw_bucket'] != expected['processed_bucket'], 'DEPLOYMENT_BUCKETS_INVALID')
    require(isinstance(expected['role'], str) and
            re.fullmatch(r'arn:aws:iam::' + owner + r':role/[A-Za-z0-9_+=,.@/-]+', expected['role']),
            'DEPLOYMENT_ROLE_INVALID')
    for key, extension in (('script_uri', '.py'), ('bundle_uri', '.zip'), ('wheels_uri', '.gluewheels.zip')):
        value = expected[key]
        require(isinstance(value, str) and re.fullmatch(uri, value) and value.endswith(extension)
                and all(part not in ('', '.', '..') for part in value[5:].split('/')),
                'DEPLOYMENT_ARTIFACT_URI_INVALID')
    require(isinstance(expected['bundle_sha256'], str) and planner.SHA.fullmatch(expected['bundle_sha256']),
            'DEPLOYMENT_BUNDLE_SHA_REQUIRED')
    connections = expected['connections']
    require(isinstance(connections, list) and (bool(connections) or profile == "rtms") and
            all(isinstance(c, str) and re.fullmatch(r'[A-Za-z0-9_.-]{1,255}', c) for c in connections)
            and len(set(connections)) == len(connections), 'DEPLOYMENT_CONNECTION_REVIEW_REQUIRED')
    pinned = {
        '--job-language': 'python',
        '--extra-files': expected['bundle_uri'],
        '--worker-bundle': expected['bundle_uri'].rsplit('/', 1)[-1],
        '--worker-bundle-sha256': expected['bundle_sha256'],
        '--additional-python-modules': expected['wheels_uri'],
        '--python-modules-installer-option': '--no-index',
        '--raw-bucket': expected['raw_bucket'],
        '--processed-bucket': expected['processed_bucket'],
        '--bucket-owner': owner,
    }
    require(profile in ('pilot', 'rtms'), 'INVALID_WORKER_PROFILE')
    if profile == 'rtms':
        pinned['--profile'] = 'rtms'
    if not connections:
        deployment_artifacts(expected)
        # An explicit private S3 temp prefix avoids creating an implicit bucket.
        # The existing AWSGlueServiceRole managed policy covers aws-glue-* temp paths.
        pinned['--TempDir'] = f"s3://{expected['processed_bucket']}/aws-glue-temp/monthly-update/"
        pinned['--scriptLocation'] = expected['script_uri']
    return pinned


def validate_deployment(job, expected, *, profile="pilot"):
    pinned = deployment_arguments(expected, profile=profile)
    connections = expected['connections']
    # Keep the existing pilot cost envelope; RTMS capacity must be qualified before execution.
    require(job.get('Name') == JOB_NAME and job.get('Command', {}).get('Name') == 'glueetl'
            and job.get('Command', {}).get('ScriptLocation') == expected['script_uri']
            and job.get('Command', {}).get('PythonVersion') == '3'
            and job.get('Role') == expected['role'] and job.get('GlueVersion') == '5.0'
            and job.get('WorkerType') == 'G.1X' and job.get('NumberOfWorkers') == 2
            and job.get('Timeout') == 10 and job.get('MaxRetries') == 0
            and job.get('ExecutionProperty', {}).get('MaxConcurrentRuns') == 1
            and job.get('JobRunQueuingEnabled', False) is False
            and job.get('ExecutionClass', 'STANDARD') == 'STANDARD'
            and sorted((job.get('Connections') or {}).get('Connections', [])) == sorted(connections)
            and job.get('NonOverridableArguments') == pinned
            and not job.get('DefaultArguments'), 'GLUE_JOB_CONFIGURATION_MISMATCH')
    return pinned


def dispatch(config, policy, baseline, current, checkpoints, registry, raw, target, audit, glue,
             *, expected_deployment, now, clock, observer=planner.observe, verifier=batch.verify_task):
    """Integration entrypoint for a deployed, reviewed worker; not wired to CLI yet.

    expected_deployment must come from trusted deployment configuration. IAM must
    restrict starts and deletion of claims. A failure never releases a claim.
    """
    decision = build(config, policy, baseline, current, checkpoints, now=now)
    if decision['status'] != 'PILOT_DISPATCH_REVIEW_REQUIRED':
        return decision
    prefix = collection.slot_prefix(now)
    plan = decision['plan']
    claim, receipt = verify_receipts(target, audit, prefix, config, policy, baseline, current,
                                     checkpoints, plan, registry)
    # Fresh observation timestamps differ; compare the source identities, not time.
    live = observer(config, registry, raw, audit, now=clock().isoformat())
    planner.validate_observation(config, live)
    require(live['sources'] == current['sources'], 'LIVE_RAW_OBSERVATION_CHANGED')
    for task in decision['ready_tasks']:
        verifier(task, plan['tasks'][task], live, registry, raw, target, audit)
    validate_deployment(glue.get_job(JobName=JOB_NAME)['Job'], expected_deployment)
    actual = clock()
    require(collection.slot_prefix(actual) == prefix and
            build(config, policy, baseline, current, checkpoints, now=actual)['status'] == decision['status'],
            'MONTHLY_WINDOW_CHANGED')
    key = prefix + '/glue_claim.json'
    doc = {'version': 1, 'scope': 'MONTHLY_PILOT_GLUE_CLAIM', 'claim_id': uuid4().hex,
           'month': decision['month'], 'created_at': actual.isoformat(), 'job_name': JOB_NAME,
           'collection_claim_sha256': planner.digest(claim), 'collection_result_sha256': planner.digest(receipt),
           'plan_sha256': planner.digest(plan), 'tasks': [plan['tasks'][t] for t in decision['ready_tasks']],
           'pending_downstream': decision['pending_downstream'], 'service_eligible': False,
           'rds_written': False,
           'context': {'baseline': baseline, 'current': current, 'checkpoints': checkpoints}}
    # Exactly one API attempt; no retry here. Caller must configure botocore
    # total_max_attempts=1 on the Glue client (also for ambiguous network failures).
    retry = getattr(getattr(glue, 'meta', None), 'config', None)
    require(retry is not None and retry.retries.get('total_max_attempts') == 1,
            'GLUE_CLIENT_RETRIES_MUST_BE_DISABLED')
    collection.put_once(target, key, doc)
    result = {'version': 1, 'scope': 'MONTHLY_PILOT_GLUE_SUBMISSION', 'claim_key': key,
              'claim_sha256': planner.digest(doc), 'job_name': JOB_NAME, 'service_eligible': False,
              'rds_written': False, 'submission_attempts': 1}
    try:
        response = glue.start_job_run(JobName=JOB_NAME, JobRunQueuingEnabled=False,
                                     Arguments={'--batch-claim-key': key, '--batch-claim-sha256': planner.digest(doc)})
        run_id = response.get('JobRunId')
        require(isinstance(run_id, str) and bool(run_id), 'GLUE_RUN_ID_MISSING')
        result.update(status='GLUE_SUBMITTED_NOT_COMPLETED', job_run_id=run_id, glue_invocations=1)
    except Exception:
        result.update(status='SUBMISSION_UNCONFIRMED_REVIEW_REQUIRED', glue_invocations=None)
    # A failed receipt write also leaves the claim intact. No automatic re-submit.
    collection.put_once(target, prefix + '/glue_result.json', result)
    return result



REVIEWED_CLAIM = 'MONTHLY_REVIEWED_GLUE_CLAIM'
REVIEWED_SUBMISSION = 'MONTHLY_REVIEWED_GLUE_SUBMISSION'


def reviewed_window(config, policy, now):
    day, cutoff = schedule.validate(config, policy)
    require(now.utcoffset() is not None, 'TIMEZONE_REQUIRED')
    when = now.astimezone(schedule.KST)
    return when.day == day and when.time() >= cutoff


def validate_review(review, current, now):
    require(isinstance(review, dict) and set(review) in ({'observation_sha256', 'reviewer', 'review_ref', 'rtms'},
                            {'observation_sha256', 'reviewer', 'review_ref', 'rtms', 'law'})
            and review['observation_sha256'] == planner.digest(current), 'EXACT_BATCH_REVIEW_REQUIRED')
    require(all(isinstance(review[k], str) and 0 < len(review[k].strip()) <= limit
                for k, limit in (('reviewer', 100), ('review_ref', 500))), 'EXACT_BATCH_REVIEW_REQUIRED')
    if 'law' in review:
        from data.pipelines import law_candidate_update as law
        law.validate_review(review['law'])
    spec = review['rtms']
    if spec is None:
        return
    require(isinstance(spec, dict) and set(spec) == {'end_month', 'reference_sha256', 'prior', 'storage_review_ref'},
            'RTMS_REVIEW_CONTRACT_INVALID')
    last = (now.astimezone(schedule.KST).date().replace(day=1) - timedelta(days=1)).strftime('%Y%m')
    require(spec['end_month'] == last and isinstance(spec['reference_sha256'], str)
            and planner.SHA.fullmatch(spec['reference_sha256']) and isinstance(spec['storage_review_ref'], str)
            and 0 < len(spec['storage_review_ref'].strip()) <= 500, 'RTMS_WINDOW_OR_STORAGE_REVIEW_INVALID')
    prior = spec['prior']
    require(isinstance(prior, dict) and set(prior) in ({'replay'}, {'candidate_key', 'candidate_sha256'}),
            'RTMS_PRIOR_PIN_REQUIRED')
    if 'replay' in prior:
        require(isinstance(prior['replay'], dict) and set(prior['replay']) == {
            'status', 'service_eligible', 'fresh_source_binding_verified', 'source_selection'}, 'RTMS_PRIOR_REPLAY_INVALID')


def reviewed_preflight(config, policy, baseline, current, checkpoints, registry, raw, target, audit,
                       review, *, now, compute=None):
    """Read-only preflight for already collected inputs; never recollect them."""
    validate_review(review, current, now)
    plan = batch.build(config, baseline, current, checkpoints)
    action, selection_sha = 'NOT_REVIEWED', None
    spec = review['rtms']
    if spec is not None:
        from data.pipelines import run_rtms_cloud_compute as rtms
        prior = spec['prior']
        prior = prior['replay'] if 'replay' in prior else rtms.load_prior_candidate(
            target, audit, prior['candidate_key'], prior['candidate_sha256'])
        result = (compute or rtms.run)(planner.DATA, config, baseline, current, checkpoints, prior,
            spec['end_month'], registry, raw, target, audit, reference_sha=spec['reference_sha256'],
            save=lambda _: None)
        require(result['status'] in {'NO_NEW_SELECTED_PARTITION_CONTENT', 'RTMS_CLOUD_COMPUTE_REVIEW_REQUIRED'}
                and result['processors_executed'] is False and result['s3_written'] is False, 'RTMS_PREFLIGHT_FAILED')
        action = 'RUN' if result['status'] == 'RTMS_CLOUD_COMPUTE_REVIEW_REQUIRED' else 'UNCHANGED'
        selection_sha = planner.digest(result['stages']['source_selection'])
    result = {'plan': plan, 'rtms_action': action, 'rtms_selection_sha256': selection_sha,
              'pending_downstream': [t for t in plan['affected_tasks'] if t not in plan['ready_tasks']]}
    if 'law' in review:
        from data.pipelines import law_candidate_update as law
        result['law_decision'] = law.preflight(config, baseline, current, registry, raw, target, audit, review['law'])
    return result


def dispatch_reviewed(config, policy, baseline, current, checkpoints, registry, raw, target, audit, glue,
                      *, expected_deployment, review, now, clock, observer=planner.observe,
                      verifier=batch.verify_task, preflight=reviewed_preflight):
    """One shared monthly Glue slot for already collected, explicitly reviewed inputs.

    The old pilot path uses the same glue_claim key, so it cannot also start a job.
    Unsupported tasks remain pending. No scheduler or collection is invoked here.
    """
    if not reviewed_window(config, policy, now):
        return {'status':'OUTSIDE_MONTHLY_WINDOW','glue_invocations':0,'service_eligible':False,'rds_written':False}
    validate_review(review, current, now)
    # Compare a fresh observation to the exact reviewed snapshot. Preserve its original digest.
    live = observer(config, registry, raw, audit, now=clock().isoformat())
    planner.validate_observation(config, live)
    require(live['sources'] == current['sources'], 'LIVE_RAW_OBSERVATION_CHANGED')
    decision = preflight(config, policy, baseline, current, checkpoints, registry, raw, target, audit, review, now=now)
    plan = decision['plan']
    if not plan['ready_tasks'] and decision['rtms_action'] != 'RUN' and decision.get('law_decision', {}).get('action') != 'RUN':
        return {'status':'NO_READY_TASKS','glue_invocations':0,'service_eligible':False,'rds_written':False,
                'pending_downstream':decision['pending_downstream'], 'rtms_action':decision['rtms_action']}
    for task in plan['ready_tasks']:
        verifier(task, plan['tasks'][task], current, registry, raw, target, audit)
    validate_deployment(glue.get_job(JobName=JOB_NAME)['Job'], expected_deployment, profile='rtms')
    require(raw.common == {'Bucket':expected_deployment['raw_bucket'],'ExpectedBucketOwner':expected_deployment['owner']}
            and target.common == {'Bucket':expected_deployment['processed_bucket'],'ExpectedBucketOwner':expected_deployment['owner']},
            'DEPLOYMENT_STORAGE_MISMATCH')
    if not expected_deployment['connections']:
        verify_deployment_artifacts(target, expected_deployment)
    if 'law' in review:
        from data.pipelines import law_candidate_update as law
        law.verify_deployed_bundle(target, expected_deployment, deployment_artifacts)
    retry = getattr(getattr(glue, 'meta', None), 'config', None)
    require(retry is not None and retry.retries.get('total_max_attempts') == 1, 'GLUE_CLIENT_RETRIES_MUST_BE_DISABLED')
    actual = clock(); prefix = collection.slot_prefix(actual)
    require(prefix == collection.slot_prefix(now) and reviewed_window(config, policy, actual), 'MONTHLY_WINDOW_CHANGED')
    key = prefix + '/glue_claim.json'
    doc = {'version':1,'scope':REVIEWED_CLAIM,'claim_id':uuid4().hex,'month':prefix.rsplit('/',1)[-1],
           'created_at':actual.isoformat(),'job_name':JOB_NAME,'schedule_sha256':planner.digest(policy),
           'plan_sha256':planner.digest(plan),'tasks':[plan['tasks'][t] for t in plan['ready_tasks']],
           'pending_downstream':decision['pending_downstream'],'rtms_action':decision['rtms_action'],
           'rtms_selection_sha256':decision['rtms_selection_sha256'],'review':review,
           'context':{'baseline':baseline,'current':current,'checkpoints':checkpoints},
           'service_eligible':False,'rds_written':False}
    if 'law' in review:
        doc['law_decision'] = decision['law_decision']
    sha = planner.digest(doc)
    collection.put_once(target, key, doc)
    result = {'version':1,'scope':REVIEWED_SUBMISSION,'claim_key':key,'claim_sha256':sha,'job_name':JOB_NAME,
              'service_eligible':False,'rds_written':False,'submission_attempts':1}
    try:
        response = glue.start_job_run(JobName=JOB_NAME, JobRunQueuingEnabled=False,
                                     Arguments={'--batch-claim-key':key,'--batch-claim-sha256':sha})
        run_id = response.get('JobRunId')
        require(isinstance(run_id, str) and bool(run_id), 'GLUE_RUN_ID_MISSING')
        result.update(status='GLUE_SUBMITTED_NOT_COMPLETED',job_run_id=run_id,glue_invocations=1)
    except Exception:
        result.update(status='SUBMISSION_UNCONFIRMED_REVIEW_REQUIRED',glue_invocations=None)
    collection.put_once(target, prefix+'/glue_result.json', result)
    return result


def verify_reviewed_context(config, policy, claim, key, sha):
    require(re.fullmatch(r'control/update_batches/monthly/\d{4}-(0[1-9]|1[0-2])/glue_claim\.json',key)
            and planner.digest(claim)==sha and claim.get('version')==1 and claim.get('scope')==REVIEWED_CLAIM
            and claim.get('job_name')==JOB_NAME and claim.get('service_eligible') is False
            and claim.get('rds_written') is False and claim.get('schedule_sha256')==planner.digest(policy), 'REVIEWED_CLAIM_INVALID')
    when = datetime.fromisoformat(claim['created_at']); prefix=collection.slot_prefix(when)
    require(key==prefix+'/glue_claim.json' and claim['month']==prefix.rsplit('/',1)[-1]
            and reviewed_window(config, policy, when),'CLAIM_MONTH_MISMATCH')
    context=claim['context']
    require(set(context)=={'baseline','current','checkpoints'},'CLAIM_CONTEXT_MISMATCH')
    validate_review(claim['review'],context['current'],when)
    plan=batch.build(config,context['baseline'],context['current'],context['checkpoints'])
    require(('law' in claim['review']) == ('law_decision' in claim), 'LAW_CLAIM_SCOPE_MISMATCH')
    if 'law_decision' in claim:
        d = claim['law_decision']
        require(isinstance(d, dict) and set(d) == {'action', 'source'}
                and ((d['action'] == 'RUN' and isinstance(d['source'], dict))
                     or (d['action'] == 'UNCHANGED' and d['source'] is None)), 'LAW_CLAIM_INVALID')
    require(claim['plan_sha256']==planner.digest(plan) and claim['tasks']==[plan['tasks'][t] for t in plan['ready_tasks']]
            and claim['pending_downstream']==[t for t in plan['affected_tasks'] if t not in plan['ready_tasks']]
            and claim['rtms_action'] in {'RUN','UNCHANGED','NOT_REVIEWED'}
            and (claim['rtms_action']=='NOT_REVIEWED')==(claim['review']['rtms'] is None)
            and (claim['rtms_selection_sha256'] is None if claim['rtms_action']=='NOT_REVIEWED' else
                 isinstance(claim['rtms_selection_sha256'],str) and planner.SHA.fullmatch(claim['rtms_selection_sha256']))
            and (bool(plan['ready_tasks']) or claim['rtms_action']=='RUN' or claim.get('law_decision', {}).get('action') == 'RUN'),'REVIEWED_CLAIM_PLAN_MISMATCH')
    return prefix, context, plan, when


def main(argv=None):
    from data.common.manifest import read_json
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-root', type=Path, default=planner.DATA)
    for name in ('baseline', 'current', 'checkpoints'):
        p.add_argument('--' + name, type=Path, required=True)
    a = p.parse_args(argv)
    config = read_json(a.data_root / 'configs/update_dependencies.json')
    policy = read_json(a.data_root / 'configs/update_schedule.json')
    result = build(config, policy, *map(read_json, (a.baseline, a.current, a.checkpoints)), now=datetime.now(schedule.KST))
    print('GLUE GUARD:', result['status'])
    print('READY TASKS:', len(result['ready_tasks']))
    print('PENDING DOWNSTREAM:', result['pending_downstream'])
    print('PROPOSED GLUE INVOCATIONS:', result['proposed_glue_invocations'])
    print('LIVE DISPATCH ENABLED: False\nGLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
