"""Approved monthly API collection and separately reviewed combined Glue dispatch.
No RDS, service promotion, automatic checkpoint advancement, or second Glue start.
Private S3 is the handoff between separately approved GitHub workflow runs.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, timedelta
import io
import os
from pathlib import Path
import re

from data.pipelines import run_scheduled_review as review
from data.pipelines import run_monthly_update_collection as collection
from data.pipelines import run_monthly_glue_batch as guard
from data.pipelines import plan_update_batch as planner, plan_collection_schedule as schedule

require = planner.require
API_SOURCES = tuple(sorted(n for n, (_, mode) in collection.SCHEDULED_COLLECTORS.items() if mode == 'collect'))
COLLECTION_SCOPE = 'APPROVED_MONTHLY_API_COLLECTION_NOT_ETL'
DISPATCH_SCOPE = 'EXACT_OPERATOR_REVIEWED_DISPATCH_INPUT'
REPORT_PATTERN = re.compile(review.PREFIX + r'/reviews/(\d{4}-(?:0[1-9]|1[0-2]))/[1-9][0-9]{0,19}-[1-9][0-9]{0,9}\.json')
SUCCESS = {'REVIEWED_COLLECTION_VERIFIED_PENDING_ETL', 'NO_REVIEWED_SOURCES_READY'}


def collect(config, policy, state, registry, raw, target, audit, glue, *, clock, reviewer, review_ref,
            executor=collection.execute_reviewed, environ=None, observer=planner.observe):
    now = clock()
    require(guard.reviewed_window(config, policy, now), 'OUTSIDE_MONTHLY_WINDOW')
    review.validate_state(config, policy, state)
    review.verify_deployment(state, raw, target, glue)
    env = os.environ if environ is None else environ
    for name in API_SOURCES:
        row = registry.get(name, {})
        require(row.get('storage_policy') == 'allowed' and row.get('approval_ref'), 'API_SOURCE_APPROVAL_REQUIRED')
        require(all(env.get(k) for k in row.get('auth_env', [])), 'COLLECTOR_SECRET_MISSING')
    first = True
    def checked_observer(*args, **kwargs):
        nonlocal first
        current = observer(*args, **kwargs)
        if first:
            plan = collection.reviewed_plan(config, policy, current, registry, clock(),
                                            selected=list(API_SOURCES), include_direct=True)
            require(all(row['status'] in {'READY_FOR_REVIEWED_COLLECTION', 'MONTHLY_SNAPSHOT_ALREADY_OBSERVED'}
                        for row in plan['sources'].values()), 'API_SOURCE_OBSERVATION_REVIEW_REQUIRED')
            first = False
        return current
    result, current = executor(config, policy, registry, raw, target, audit, repo=planner.DATA.parent,
        clock=clock, reviewer=reviewer, review_ref=review_ref, selected=list(API_SOURCES), include_direct=True,
        observer=checked_observer)
    if current is not None:
        planner.validate_observation(config, current)
    if result['status'] == 'NO_REVIEWED_SOURCES_READY':
        prefix = collection.slot_prefix(now)
        claim_key = prefix + '/review_collection_claim.json'
        if target._head(claim_key) is not None:
            claim = audit.read_manifest(target, claim_key)
            prior = audit.read_manifest(target, prefix + '/review_collection_result.json')
            require(prior.get('status') == 'REVIEWED_COLLECTION_VERIFIED_PENDING_ETL'
                    and prior.get('claim_key') == claim_key
                    and prior.get('claim_sha256') == planner.digest(claim), 'PREVIOUS_COLLECTION_REVIEW_REQUIRED')
        elif target._head(prefix + '/collection_claim.json') is not None:
            claim = audit.read_manifest(target, prefix + '/collection_claim.json')
            require(claim.get('scope') != 'DIRECT_COLLECTION_RESERVED_BY_REVIEWED_BATCH', 'PREVIOUS_COLLECTION_REVIEW_REQUIRED')
    return {'version': 1, 'scope': COLLECTION_SCOPE, 'created_at': now.isoformat(),
            'state_sha256': planner.digest(state), 'status': result['status'], 'collection': result,
            'current': current, 'execution_routing': review.local_batch.routing(config,state['baseline'],current,state['checkpoints']),
            'glue_invocations': 0, 'rds_written': False, 'service_eligible': False}


def verify_report(config, report, state_sha, key, now):
    match = REPORT_PATTERN.fullmatch(key)
    require(match and match[1] == now.astimezone(schedule.KST).strftime('%Y-%m'), 'CURRENT_MONTH_REPORT_REQUIRED')
    require(report.get('version') == 1 and report.get('scope') == COLLECTION_SCOPE
            and report.get('status') in SUCCESS and report.get('state_sha256') == state_sha
            and report.get('glue_invocations') == 0 and report.get('rds_written') is False
            and report.get('service_eligible') is False, 'VERIFIED_COLLECTION_REPORT_REQUIRED')
    require(report['collection']['status'] == report['status'], 'COLLECTION_REPORT_STATUS_MISMATCH')
    planner.validate_observation(config, report['current'])
    require(set(report['collection']['sources']) == set(API_SOURCES)
            and all(row['status'] in {'READY_FOR_REVIEWED_COLLECTION', 'MONTHLY_SNAPSHOT_ALREADY_OBSERVED'}
                    for row in report['collection']['sources'].values()), 'COLLECTION_SOURCE_SCOPE_MISMATCH')
    if report['status'] != 'NO_REVIEWED_SOURCES_READY':
        require(report['collection']['observation_sha256'] == planner.digest(report['current']), 'COLLECTION_OBSERVATION_MISMATCH')
    else:
        require(all(row['status'] == 'MONTHLY_SNAPSHOT_ALREADY_OBSERVED' for row in report['collection']['sources'].values()), 'COLLECTION_NOT_COMPLETE')
    return report['current']


def make_dispatch(config, policy, state, report, key, *, now, reviewer, review_ref, rtms, law=None):
    require(guard.reviewed_window(config, policy, now), 'OUTSIDE_MONTHLY_WINDOW')
    state_sha = planner.digest(state)
    current = verify_report(config, report, state_sha, key, now)
    batch_review = {'observation_sha256': planner.digest(current), 'reviewer': reviewer,
                    'review_ref': review_ref, 'rtms': rtms}
    if law is not None:
        batch_review['law'] = law
    guard.validate_review(batch_review, current, now)
    return {'version': 1, 'scope': DISPATCH_SCOPE, 'state_sha256': state_sha,
            'report_key': key, 'report_sha256': planner.digest(report), 'review': batch_review,
            'service_eligible': False}


def dispatch_key(sha):
    require(isinstance(sha, str) and planner.SHA.fullmatch(sha), 'DISPATCH_SHA_REQUIRED')
    return f'{review.PREFIX}/dispatch/{sha}.json'


def dispatch(config, policy, state, registry, raw, target, audit, glue, doc, *, sha, clock,
             dispatcher=guard.dispatch_reviewed):
    now = clock()
    require(guard.reviewed_window(config, policy, now), 'OUTSIDE_MONTHLY_WINDOW')
    require(planner.digest(doc) == sha and doc.get('version') == 1 and doc.get('scope') == DISPATCH_SCOPE
            and doc.get('state_sha256') == planner.digest(state) and doc.get('service_eligible') is False,
            'DISPATCH_DOCUMENT_MISMATCH')
    key = doc['report_key']
    require(REPORT_PATTERN.fullmatch(key), 'INVALID_REPORT_KEY')
    report = audit.read_manifest(target, key)
    require(planner.digest(report) == doc['report_sha256'], 'REPORT_DIGEST_MISMATCH')
    current = verify_report(config, report, doc['state_sha256'], key, now)
    guard.validate_review(doc['review'], current, now)
    review.verify_deployment(state, raw, target, glue)
    return dispatcher(config, policy, state['baseline'], current, state['checkpoints'], registry,
                      raw, target, audit, glue, expected_deployment=state['deployment'],
                      review=doc['review'], now=now, clock=clock)


def main(argv=None):
    from data.common.manifest import read_json
    from data.pipelines import run_local_backfill as local, run_processed_etl as etl, audit_raw_backfill as audit
    from dotenv import load_dotenv
    import boto3
    from botocore.config import Config
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=['collect', 'prepare-dispatch', 'dispatch'])
    p.add_argument('--state-sha256', default=os.getenv('DATA_PIPELINE_STATE_SHA256', ''))
    p.add_argument('--report-key'); p.add_argument('--dispatch-sha256', default=os.getenv('DATA_PIPELINE_DISPATCH_SHA256', ''))
    p.add_argument('--reviewed-by'); p.add_argument('--review-ref')
    p.add_argument('--direct-only', action='store_true')
    p.add_argument('--reference-sha256'); p.add_argument('--storage-review-ref')
    p.add_argument('--prior-replay', type=Path); p.add_argument('--prior-candidate-key'); p.add_argument('--prior-candidate-sha256')
    p.add_argument('--law-storage-review-ref')
    p.add_argument('--law-prior-candidate-key'); p.add_argument('--law-prior-candidate-sha256')
    a = p.parse_args(argv)
    try:
        if a.mode == 'prepare-dispatch':
            load_dotenv(planner.DATA.parent / '.env', override=False)
        config, policy = (read_json(planner.DATA/'configs'/n) for n in ('update_dependencies.json','update_schedule.json'))
        clock = lambda: datetime.now(schedule.KST)
        # Never take a slot or call a collector outside the existing monthly window.
        require(guard.reviewed_window(config, policy, clock()), 'OUTSIDE_MONTHLY_WINDOW')
        state_key = review.state_key(a.state_sha256)
        raw = local.storage_client(); target = etl.processed_client(raw)
        glue = boto3.client('glue', region_name='ap-northeast-2', config=Config(retries={'total_max_attempts':1,'mode':'standard'}))
        state = audit.read_manifest(target, state_key)
        require(planner.digest(state) == a.state_sha256, 'STATE_DIGEST_MISMATCH')
        review.validate_state(config, policy, state)
        if a.mode == 'prepare-dispatch':
            require(a.report_key and REPORT_PATTERN.fullmatch(a.report_key), 'INVALID_REPORT_KEY')
            report = audit.read_manifest(target, a.report_key)
            rtms = None
            if a.direct_only:
                require(not any((a.reference_sha256,a.storage_review_ref,a.prior_replay,a.prior_candidate_key,a.prior_candidate_sha256)), 'AMBIGUOUS_RTMS_REVIEW')
            else:
                require(a.reference_sha256 and a.storage_review_ref, 'RTMS_REVIEW_REQUIRED_OR_EXPLICIT_DIRECT_ONLY')
                if a.prior_replay:
                    require(not (a.prior_candidate_key or a.prior_candidate_sha256), 'AMBIGUOUS_RTMS_PRIOR')
                    prior = read_json(a.prior_replay)
                    prior = {'replay': {k: prior[k] for k in ('status','service_eligible','fresh_source_binding_verified','source_selection')}}
                else:
                    require(bool(a.prior_candidate_key)==bool(a.prior_candidate_sha256),'RTMS_PRIOR_PIN_INCOMPLETE')
                    prior = {'candidate_key': a.prior_candidate_key,'candidate_sha256': a.prior_candidate_sha256} if a.prior_candidate_key else state.get('candidate_pins',{}).get('rtms')
                    require(prior is not None,'RTMS_PRIOR_REQUIRED')
                rtms = {'end_month': (clock().date().replace(day=1)-timedelta(days=1)).strftime('%Y%m'),
                        'reference_sha256':a.reference_sha256,'storage_review_ref':a.storage_review_ref,'prior':prior}
            law = None
            if a.law_storage_review_ref:
                require(bool(a.law_prior_candidate_key) == bool(a.law_prior_candidate_sha256), 'LAW_PRIOR_PIN_INCOMPLETE')
                law = {'storage_review_ref': a.law_storage_review_ref, 'prior':
                       {'candidate_key': a.law_prior_candidate_key, 'candidate_sha256': a.law_prior_candidate_sha256} if a.law_prior_candidate_key else state.get('candidate_pins',{}).get('law')}
            else:
                require(not (a.law_prior_candidate_key or a.law_prior_candidate_sha256), 'LAW_STORAGE_REVIEW_REQUIRED')
            doc = make_dispatch(config, policy, state, report, a.report_key, now=clock(), reviewer=a.reviewed_by, review_ref=a.review_ref, rtms=rtms, law=law)
            sha = planner.digest(doc)
            review.put_immutable(target, dispatch_key(sha), doc)
            print('DATA_PIPELINE_DISPATCH_SHA256:', sha)
            return 0
        key = review.report_key(clock(), os.getenv('GITHUB_RUN_ID',''), os.getenv('GITHUB_RUN_ATTEMPT',''))
        registry = local.registry()
        # Suppress native logs (including subprocess errors) in this public repository.
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            if a.mode == 'collect':
                # Protected environment approval authorizes the approved API set only.
                actor = os.getenv('GITHUB_ACTOR', '')
                result = collect(config, policy, state, registry, raw, target, audit, glue, clock=clock,
                    reviewer='GitHub protected environment', review_ref=f'approved workflow run {os.environ["GITHUB_RUN_ID"]}; initiator {actor}')
            else:
                doc = audit.read_manifest(target, dispatch_key(a.dispatch_sha256))
                result = dispatch(config, policy, state, registry, raw, target, audit, glue, doc, sha=a.dispatch_sha256, clock=clock)
        review.put_immutable(target, key, result)
        print('PRIVATE REPORT KEY:', key)
        print('MONTHLY EXECUTION:', result['status'])
        print('GLUE INVOCATIONS:', result.get('glue_invocations'))
        print('RDS WRITES: 0\nSERVICE ELIGIBLE: False')
        return int(result['status'] not in (SUCCESS if a.mode == 'collect' else {'NO_READY_TASKS','GLUE_SUBMITTED_NOT_COMPLETED'}))
    except Exception as exc:
        print('MONTHLY EXECUTION BLOCKED:', audit.safe_error(exc))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
