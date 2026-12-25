"""One monthly entrypoint: plan, collect/dispatch, or adopt verified receipts.

Default is offline, no collection, no Glue starts, no cloud writes. Explicit
pilot execution requires an independently reviewed, already deployed job.
The remaining graph is reported, not treated as processed or service approved.
"""
from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
import re

from data.pipelines import (
    advance_update_checkpoints as advance,
    bind_update_checkpoints as bind,
    plan_update_batch as planner,
    plan_collection_schedule as schedule,
    run_monthly_glue_batch as guard,
    run_monthly_glue_worker as worker,
    run_monthly_update_collection as collection,
)

require = planner.require
MONTH = re.compile(r'\d{4}-(?:0[1-9]|1[0-2])')


def overview(config, policy, baseline, current, checkpoints, *, now):
    review, ready = collection.eligible(config, policy, baseline, current, checkpoints, now)
    decision = guard.build(config, policy, baseline, current, checkpoints, now=now)
    plan = decision['plan']
    return {
        'scope': 'MONTHLY_PILOT_COORDINATION_NOT_FULL_AUTOMATION',
        'status': 'PILOT_COLLECTION_REVIEW_REQUIRED' if ready else decision['status'],
        'next_monthly_window': review['next_monthly_window'],
        'collection_proposed': review['proposed_sources'],
        'manual_review_sources': [n for n, r in review['sources'].items() if r['mode'] == 'manual_review'],
        'unresolved_sources': plan['unresolved_sources'],
        'ready_tasks': plan['ready_tasks'], 'pending_downstream': decision['pending_downstream'],
        'task_status': {n: r['status'] for n, r in plan['tasks'].items()},
        'glue_invocations': 0, 's3_written': False, 'rds_written': False,
        'service_eligible': False, 'global_checkpoint_advanced': False,
        'full_pipeline_ready': False,
    }


def validate_storage(raw, target, deployment):
    require(raw.common == {'Bucket': deployment['raw_bucket'], 'ExpectedBucketOwner': deployment['owner']}
            and target.common == {'Bucket': deployment['processed_bucket'], 'ExpectedBucketOwner': deployment['owner']},
            'DEPLOYMENT_STORAGE_MISMATCH')


def execute(config, policy, baseline, current, checkpoints, registry, raw, target, audit, glue,
            *, deployment, repo, clock, save, observe=planner.observe,
            collect_batch=collection.execute, dispatch=guard.dispatch):
    # Before claiming a collection slot, verify job and bucket settings and live eligibility.
    now = clock()
    require(collection.eligible(config, policy, baseline, current, checkpoints, now)[1], 'MONTHLY_PILOT_NOT_READY')
    guard.validate_deployment(glue.get_job(JobName=guard.JOB_NAME)['Job'], deployment)
    validate_storage(raw, target, deployment)
    retry = getattr(getattr(glue, 'meta', None), 'config', None)
    require(retry is not None and retry.retries.get('total_max_attempts') == 1, 'GLUE_CLIENT_RETRIES_MUST_BE_DISABLED')
    live = observe(config, registry, raw, audit, now=clock().isoformat())
    planner.validate_observation(config, live)
    actual = clock()
    require(collection.slot_prefix(actual) == collection.slot_prefix(now)
            and collection.eligible(config, policy, baseline, live, checkpoints, actual)[1], 'LIVE_MONTHLY_PILOT_NOT_READY')
    save('pre_collection_observation', live)
    result, post = collect_batch(config, policy, baseline, live, checkpoints, registry, raw, target, audit,
                                 repo=repo, now=actual, clock=clock, observer=observe)
    save('collection_result', result)
    if post is not None:
        save('post_collection_observation', post)
    if result['status'] != 'COLLECTION_VERIFIED' or post is None:
        return {'status': 'COLLECTION_REVIEW_REQUIRED', 'glue_invocations': 0,
                'service_eligible': False, 'rds_written': False}
    # Use the exact post-collection observation bound to the immutable receipt.
    now = clock()
    require(collection.slot_prefix(now) == collection.slot_prefix(actual), 'MONTHLY_WINDOW_CHANGED')
    outcome = dispatch(config, policy, baseline, post, checkpoints, registry, raw, target, audit, glue,
                       expected_deployment=deployment, now=now, clock=clock, observer=observe)
    save('dispatch_result', outcome)
    return outcome


def adopt(config, policy, baseline, checkpoints, registry, raw, target, audit, month, *,
          verify_claim=worker.verify_claim, advancer=advance.advance):
    """Reconstruct direct checkpoints from remote evidence; no AWS writes or global baseline change."""
    require(isinstance(month, str) and MONTH.fullmatch(month), 'INVALID_MONTH')
    prefix = 'control/update_batches/monthly/' + month
    key = prefix + '/glue_claim.json'
    claim = audit.read_manifest(target, key)
    sha = planner.digest(claim)
    reviewed = claim.get('scope') == guard.REVIEWED_CLAIM
    if reviewed:
        checked_prefix, context, plan, _ = guard.verify_reviewed_context(config, policy, claim, key, sha)
    else:
        checked_prefix, context, plan = verify_claim(config, policy, target, audit, registry, key, sha)
    require(checked_prefix == prefix and context['baseline'] == baseline and context['checkpoints'] == checkpoints,
            'ADOPTION_CONTEXT_MISMATCH')
    submission = audit.read_manifest(target, prefix + '/glue_result.json')
    require(submission.get('scope') == (guard.REVIEWED_SUBMISSION if reviewed else 'MONTHLY_PILOT_GLUE_SUBMISSION')
            and submission.get('version') == 1 and submission.get('claim_key') == key
            and submission.get('claim_sha256') == sha and submission.get('job_name') == guard.JOB_NAME
            and submission.get('status') == 'GLUE_SUBMITTED_NOT_COMPLETED'
            and submission.get('submission_attempts') == submission.get('glue_invocations') == 1
            and isinstance(submission.get('job_run_id'), str) and bool(submission['job_run_id'])
            and submission.get('service_eligible') is False and submission.get('rds_written') is False,
            'SUBMISSION_REVIEW_REQUIRED')
    marker = audit.read_manifest(target, prefix + '/worker_claim.json')
    require(marker == {'version': 1, 'scope': 'MONTHLY_WORKER_CLAIM', 'glue_claim_key': key,
                       'glue_claim_sha256': sha, 'service_eligible': False, 'rds_written': False}, 'WORKER_CLAIM_INVALID')
    result = audit.read_manifest(target, prefix + '/worker_result.json')
    pending = claim['pending_downstream'] if reviewed else [t for t in plan['affected_tasks'] if t not in bind.SPECS]
    require(result.get('version') == 1 and result.get('scope') == 'MONTHLY_WORKER_RESULT_NOT_SERVICE_RELEASE'
            and result.get('glue_claim_key') == key and result.get('glue_claim_sha256') == sha
            and result.get('plan_sha256') == planner.digest(plan)
            and result.get('service_eligible') is False and result.get('rds_written') is False
            and result.get('global_checkpoint_advanced') is False and result.get('additional_glue_invocations') == 0
            and result.get('pending_downstream') == pending
            and result.get('status') == ('REVIEWED_CANDIDATES_COMPLETED_PENDING_REVIEW' if reviewed else
                ('DIRECT_TASKS_COMPLETED_DOWNSTREAM_PENDING' if pending else 'DIRECT_TASKS_COMPLETED')),
            'WORKER_RESULT_REVIEW_REQUIRED')
    current = context['current']
    updated, report = advancer(config, baseline, current, checkpoints, plan, result['execution'],
                               result['publication'], registry, raw, target, audit)
    require(updated == result['candidate_checkpoints'] and report == result['advancement']
            and set(report['outcomes']) == set(plan['ready_tasks'])
            and all(s == 'TASK_CHECKPOINT_ADVANCED' for s in report['outcomes'].values()), 'WORKER_CHECKPOINT_RECHECK_FAILED')
    rtms_pin = None
    law_pin = None
    if reviewed:
        require(result.get('execution_profile') == 'rtms' and result.get('rtms_action') == claim['rtms_action']
                and result.get('rtms_selection_sha256') == claim['rtms_selection_sha256'], 'RTMS_WORKER_RESULT_MISMATCH')
        if claim['rtms_action'] == 'RUN':
            from data.pipelines import run_rtms_cloud_compute as rtms
            pub = result['rtms_publication']
            require(pub.get('status') == 'PROCESSED_CANDIDATE_STORED' and pub.get('service_eligible') is False, 'RTMS_PUBLICATION_REQUIRED')
            key = pub['processed_manifest_key']; sha = pub['manifest_sha256']
            prior = rtms.load_prior_candidate(target, audit, key, sha)
            doc = audit.read_manifest(target, key)
            require(planner.digest(prior['source_selection']) == claim['rtms_selection_sha256']
                    and planner.digest(doc) == sha and doc.get('plan_sha256') == claim['plan_sha256']
                    and doc.get('reference_sha256') == claim['review']['rtms']['reference_sha256']
                    and doc.get('storage_review') == rtms.storage_attestation(claim['review']['reviewer'],
                        claim['review']['rtms']['storage_review_ref']), 'RTMS_CANDIDATE_BINDING_MISMATCH')
            rtms_pin = {'candidate_key': key, 'candidate_sha256': sha}
        else:
            require('rtms_publication' not in result, 'UNPLANNED_RTMS_PUBLICATION')
    if reviewed and 'law_decision' in claim:
        from data.pipelines import law_candidate_update as law
        require(result.get('law_decision') == claim['law_decision'], 'LAW_WORKER_RESULT_MISMATCH')
        if claim['law_decision']['action'] == 'RUN':
            pub = result['law_publication']
            require(pub.get('status') == 'PROCESSED_CANDIDATE_STORED' and pub.get('service_eligible') is False, 'LAW_PUBLICATION_REQUIRED')
            law_pin = {k: pub[k] for k in ('candidate_key', 'candidate_sha256')}
            doc = law.load_candidate(target, audit, law_pin)
            require(doc['source_evidence'] == claim['law_decision']['source']
                    and doc['storage_review'] == {'reviewer':claim['review']['reviewer'], 'review_ref':claim['review']['review_ref'],
                    'storage_review_ref':claim['review']['law']['storage_review_ref']}, 'LAW_CANDIDATE_BINDING_MISMATCH')
        else:
            require('law_publication' not in result, 'UNPLANNED_LAW_PUBLICATION')
    else:
        require('law_publication' not in result, 'UNPLANNED_LAW_PUBLICATION')
    return updated, {'status': 'DIRECT_CHECKPOINTS_VERIFIED_PENDING_DOWNSTREAM' if pending else 'DIRECT_CHECKPOINTS_VERIFIED',
                     **({'rtms_candidate_pin': rtms_pin, 'rtms_checkpoint_advanced': False} if reviewed else {}),
                     **({'law_candidate_pin': law_pin, 'law_checkpoint_advanced': False} if reviewed and 'law_decision' in claim else {}),
                     'worker_result_sha256': planner.digest(result), 'month': month,
                     'advancement': report, 'pending_downstream': pending,
                     'service_eligible': False, 'global_checkpoint_advanced': False,
                     's3_written': False, 'glue_invocations': 0, 'rds_written': False}


def main(argv=None):
    from data.common.manifest import read_json, write_json_atomic, new_run_id
    p = argparse.ArgumentParser(description=__doc__)
    for key in ('baseline', 'current', 'checkpoints'):
        p.add_argument('--' + key, type=Path, required=True)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--execute-pilot', action='store_true')
    mode.add_argument('--dispatch-reviewed', action='store_true', help='Dispatch one job for exact reviewed, already collected inputs')
    mode.add_argument('--adopt-month')
    mode.add_argument('--review-sources', action='store_true', help='Offline reviewed-source collection plan')
    mode.add_argument('--collect-reviewed', action='store_true', help='Explicit monthly reviewed-source collection, no Glue')
    p.add_argument('--source', action='append', help='Select reviewed source; repeat for a group')
    p.add_argument('--allow-large', action='store_true')
    p.add_argument('--reviewed-by', default='')
    p.add_argument('--review-ref', default='')
    p.add_argument('--deployment', type=Path, help='Reviewed existing deployment contract')
    p.add_argument('--batch-review', type=Path, help='Exact reviewed observation and optional RTMS input contract')
    a = p.parse_args(argv)
    if (a.source or a.allow_large or a.reviewed_by or a.review_ref) and not (a.review_sources or a.collect_reviewed):
        p.error('Reviewed source options require --review-sources or --collect-reviewed')
    if (a.execute_pilot or a.dispatch_reviewed) and not a.deployment:
        p.error('Dispatch requires --deployment')
    if bool(a.batch_review) != a.dispatch_reviewed:
        p.error('--dispatch-reviewed requires --batch-review and vice versa')
    root = planner.DATA
    config, policy = (read_json(root / 'configs' / n) for n in ('update_dependencies.json', 'update_schedule.json'))
    baseline, current, checkpoints = map(read_json, (a.baseline, a.current, a.checkpoints))
    clock = lambda: datetime.now(schedule.KST)
    folder = root / 'storage/.runs/monthly_update' / new_run_id()
    folder.mkdir(parents=True, exist_ok=False)
    def save(name, doc):
        write_json_atomic(folder / (name + '.json'), doc)
    plan = overview(config, policy, baseline, current, checkpoints, now=clock())
    save('overview', plan)
    if a.review_sources or a.collect_reviewed:
        from data.pipelines import run_local_backfill as local
        registry = local.registry()
        result = collection.reviewed_plan(config, policy, current, registry, clock(),
                                          selected=a.source, allow_large=a.allow_large)
        if a.collect_reviewed:
            from dotenv import load_dotenv
            from data.pipelines import run_processed_etl as etl, audit_raw_backfill as audit
            try:
                now = clock().astimezone(schedule.KST)
                day, cutoff = schedule.validate(config, policy)
                require(now.day == day and now.time() >= cutoff, 'OUTSIDE_MONTHLY_WINDOW')
                load_dotenv(root.parent / '.env', override=False)
                raw = local.storage_client()
                target = etl.processed_client(raw)
                result, post = collection.execute_reviewed(
                    config, policy, registry, raw, target, audit, repo=root.parent, clock=clock,
                    reviewer=a.reviewed_by, review_ref=a.review_ref, selected=a.source, allow_large=a.allow_large)
                if post is not None:
                    save('post_collection_observation', post)
            except Exception as exc:
                result = dict(result, status='BLOCKED_OR_UNCONFIRMED_REVIEW_REQUIRED',
                              reason=audit.safe_error(exc), s3_written=None)
        else:
            result['status'] = 'REVIEWED_SOURCE_COLLECTION_PLAN_ONLY'
        for name, row in result['sources'].items():
            print(f"{name} | {row['status']}")
        print('REVIEWED COLLECTOR ADAPTERS:', len(collection.REVIEWED_COLLECTORS))
        print('OTHER MANUAL-ONLY SOURCES:', len(result['manual_only_sources']))
    elif not a.execute_pilot and not a.adopt_month and not a.dispatch_reviewed:
        result = plan
    else:
        from dotenv import load_dotenv
        from data.pipelines import run_local_backfill as local, run_processed_etl as etl, audit_raw_backfill as audit
        try:
            if a.execute_pilot:
                require(collection.eligible(config, policy, baseline, current, checkpoints, clock())[1], 'MONTHLY_PILOT_NOT_READY')
            elif a.adopt_month:
                require(MONTH.fullmatch(a.adopt_month), 'INVALID_MONTH')
            else:
                require(guard.reviewed_window(config, policy, clock()), 'OUTSIDE_MONTHLY_WINDOW')
                guard.validate_review(read_json(a.batch_review), current, clock())
            load_dotenv(root.parent / '.env', override=False)
            raw = local.storage_client()
            target = etl.processed_client(raw)
            registry = local.registry()
            if a.adopt_month:
                updated, result = adopt(config, policy, baseline, checkpoints, registry, raw, target, audit, a.adopt_month)
                save('candidate_checkpoints', updated)
            else:
                import boto3
                from botocore.config import Config
                glue = boto3.client('glue', region_name='ap-northeast-2', config=Config(retries={'total_max_attempts': 1, 'mode': 'standard'}))
                if a.dispatch_reviewed:
                    result = guard.dispatch_reviewed(config, policy, baseline, current, checkpoints, registry, raw, target, audit, glue,
                        expected_deployment=read_json(a.deployment), review=read_json(a.batch_review), now=clock(), clock=clock)
                else:
                    result = execute(config, policy, baseline, current, checkpoints, registry, raw, target, audit, glue,
                                     deployment=read_json(a.deployment), repo=root.parent, clock=clock, save=save)
        except Exception as exc:
            result = {'status': 'BLOCKED_OR_UNCONFIRMED_REVIEW_REQUIRED', 'reason': audit.safe_error(exc),
                      'service_eligible': False, 'rds_written': False,
                      'glue_invocations': None if (a.execute_pilot or a.dispatch_reviewed) else 0,
                      'global_checkpoint_advanced': False}
    save('report', result)
    print('MONTHLY UPDATE:', result['status'])
    print('PENDING DOWNSTREAM:', result.get('pending_downstream', plan['pending_downstream']))
    print('MANUAL REVIEW SOURCES:', len(plan['manual_review_sources']))
    print('GLUE INVOCATIONS:', result.get('glue_invocations'))
    print('RDS WRITES: 0\nSERVICE ELIGIBLE: False')
    print('REPORT:', folder / 'report.json')
    if a.collect_reviewed:
        return int(result['status'] not in {'REVIEWED_COLLECTION_VERIFIED_PENDING_ETL', 'NO_REVIEWED_SOURCES_READY'})
    if a.execute_pilot or a.dispatch_reviewed:
        return int(result['status'] not in {'GLUE_SUBMITTED_NOT_COMPLETED', 'NO_READY_TASKS'})
    return int(result['status'] == 'BLOCKED_OR_UNCONFIRMED_REVIEW_REQUIRED')


if __name__ == '__main__':
    raise SystemExit(main())
