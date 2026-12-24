"""Single-runtime monthly candidate worker. No Glue starts, collectors or RDS.
Requires extracted, trusted repository source and dependencies in the runtime.
No live dispatch or deployment is enabled by this module.
"""
from __future__ import annotations

import argparse
import re
import tempfile
from datetime import datetime
from pathlib import Path

from data.pipelines import (
    advance_update_checkpoints as advance,
    bind_update_checkpoints as bind,
    plan_update_batch as planner,
    publish_update_batch as publication,
    run_monthly_glue_batch as guard,
    run_monthly_update_collection as collection,
    run_update_batch as batch,
)

require = planner.require
CLAIM_KEY = re.compile(r'control/update_batches/monthly/(\d{4}-(?:0[1-9]|1[0-2]))/glue_claim\.json')


def verify_claim(config, policy, target, audit, registry, key, sha):
    match = CLAIM_KEY.fullmatch(key)
    require(match is not None and re.fullmatch(r'[0-9a-f]{64}', sha), 'INVALID_WORKER_ARGUMENT')
    claim = audit.read_manifest(target, key)
    require(planner.digest(claim) == sha and claim.get('version') == 1
            and claim.get('scope') == 'MONTHLY_PILOT_GLUE_CLAIM'
            and claim.get('month') == match[1] and claim.get('job_name') == guard.JOB_NAME
            and claim.get('service_eligible') is False and claim.get('rds_written') is False,
            'WORKER_CLAIM_MISMATCH')
    when = datetime.fromisoformat(claim['created_at'])
    prefix = key.rsplit('/', 1)[0]
    require(collection.slot_prefix(when) == prefix, 'CLAIM_MONTH_MISMATCH')
    context = claim['context']
    require(set(context) == {'baseline', 'current', 'checkpoints'}, 'CLAIM_CONTEXT_MISMATCH')
    baseline, current, checkpoints = (context[k] for k in ('baseline', 'current', 'checkpoints'))
    decision = guard.build(config, policy, baseline, current, checkpoints, now=when)
    plan = decision['plan']
    require(decision['status'] == 'PILOT_DISPATCH_REVIEW_REQUIRED'
            and claim['plan_sha256'] == planner.digest(plan)
            and claim['tasks'] == [plan['tasks'][t] for t in plan['ready_tasks']]
            and claim['pending_downstream'] == decision['pending_downstream'], 'CLAIM_PLAN_MISMATCH')
    c, r = guard.verify_receipts(target, audit, prefix, config, policy, baseline, current, checkpoints, plan, registry)
    require(claim['collection_claim_sha256'] == planner.digest(c)
            and claim['collection_result_sha256'] == planner.digest(r), 'CLAIM_COLLECTION_MISMATCH')
    return prefix, context, plan


def run(config, policy, registry, raw, target, audit, key, sha, folder, *,
        verifier=batch.verify_task, executor=batch.execute, publisher=publication.publish,
        advancer=advance.advance, save):
    prefix, context, plan = verify_claim(config, policy, target, audit, registry, key, sha)
    baseline, current, checkpoints = (context[k] for k in ('baseline', 'current', 'checkpoints'))
    # Recheck the exact committed inputs, not a mutable latest pointer.
    for task in plan['ready_tasks']:
        verifier(task, plan['tasks'][task], current, registry, raw, target, audit)
    collection.put_once(target, prefix + '/worker_claim.json', {
        'version': 1, 'scope': 'MONTHLY_WORKER_CLAIM', 'glue_claim_key': key,
        'glue_claim_sha256': sha, 'service_eligible': False, 'rds_written': False})
    # No automatic worker restart. A failure after the claim requires operator review.
    result = {'version': 1, 'scope': 'MONTHLY_WORKER_RESULT_NOT_SERVICE_RELEASE',
              'glue_claim_key': key, 'glue_claim_sha256': sha, 'plan_sha256': planner.digest(plan),
              'service_eligible': False, 'rds_written': False, 'additional_glue_invocations': 0,
              'global_checkpoint_advanced': False, 'pending_downstream': [t for t in plan['affected_tasks'] if t not in bind.SPECS]}
    try:
        execution = executor(plan, current, registry, raw, target, audit, folder,
                             save=lambda d: save('execution', d))
        pub = publisher(plan, execution, current, registry, raw, target, audit, folder,
                        save=lambda d: save('publication', d))
        updated, report = advancer(config, baseline, current, checkpoints, plan, execution, pub,
                                   registry, raw, target, audit)
        result.update(execution=execution, publication=pub, candidate_checkpoints=updated,
                      advancement=report)
        complete = (set(report['outcomes']) == set(plan['ready_tasks']) and
                    all(v == 'TASK_CHECKPOINT_ADVANCED' for v in report['outcomes'].values()))
        result['status'] = ('DIRECT_TASKS_COMPLETED_DOWNSTREAM_PENDING' if result['pending_downstream']
                            else 'DIRECT_TASKS_COMPLETED') if complete else 'PARTIAL_FAILURE_REVIEW_REQUIRED'
    except Exception as exc:
        result.update(status='WORKER_FAILED_REVIEW_REQUIRED', reason=audit.safe_error(exc))
    # Write once, then verify by rereading the checksummed object. No global pointer update.
    save('worker_result', result)
    result_key = prefix + '/worker_result.json'
    collection.put_once(target, result_key, result)
    require(audit.read_manifest(target, result_key) == result, 'WORKER_RESULT_MISMATCH')
    return result


def main(argv=None):
    from data.common.manifest import read_json, write_json_atomic
    from data.pipelines import run_local_backfill as local, run_processed_etl as etl, audit_raw_backfill as audit
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--batch-claim-key', required=True)
    parser.add_argument('--batch-claim-sha256', required=True)
    # Glue injects its own arguments. Only the fixed claim arguments affect this worker.
    args, _ = parser.parse_known_args(argv)
    require(CLAIM_KEY.fullmatch(args.batch_claim_key) is not None and
            re.fullmatch(r'[0-9a-f]{64}', args.batch_claim_sha256), 'INVALID_WORKER_ARGUMENT')
    config = read_json(planner.DATA / 'configs/update_dependencies.json')
    policy = read_json(planner.DATA / 'configs/update_schedule.json')
    raw = local.storage_client()
    target = etl.processed_client(raw)
    # The runtime must be isolated and contain no previous outputs or API credentials.
    with tempfile.TemporaryDirectory(prefix='escapehome-glue-worker-') as directory:
        folder = Path(directory)
        result = run(config, policy, local.registry(), raw, target, audit,
                     args.batch_claim_key, args.batch_claim_sha256, folder,
                     save=lambda name, doc: write_json_atomic(folder / (name + '.json'), doc))
        print('WORKER STATUS:', result['status'], flush=True)
        print('PENDING DOWNSTREAM:', result['pending_downstream'], flush=True)
        print('ADDITIONAL GLUE INVOCATIONS: 0\nRDS WRITES: 0', flush=True)
        return int(result['status'] not in {'DIRECT_TASKS_COMPLETED', 'DIRECT_TASKS_COMPLETED_DOWNSTREAM_PENDING'})


if __name__ == '__main__':
    raise SystemExit(main())
