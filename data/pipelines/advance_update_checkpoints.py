"""Advance only remotely verified direct-task candidate checkpoints; keep global baseline.

Read-only AWS verification. No Glue, collection, publication, DB or service release.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from pathlib import Path

from data.pipelines import bind_update_checkpoints as bind
from data.pipelines import plan_update_batch as planner
from data.pipelines import publish_update_batch as pub
from data.pipelines import run_update_batch as batch

require = planner.require


def validate_publication(plan, execution, publication):
    pub.verify_report(plan, execution)
    require(publication.get('version') == 1
            and publication.get('scope') == 'PARTIAL_DIRECT_CANDIDATE_PUBLICATION_NOT_GLOBAL_CHECKPOINT'
            and publication.get('plan_sha256') == planner.digest(plan)
            and publication.get('execution_report_sha256') == planner.digest(execution)
            and publication.get('service_eligible') is False
            and publication.get('global_checkpoint_advanced') is False
            and publication.get('rds_written') is False
            and publication.get('glue_invocations') == 0
            and publication.get('pending_downstream') == [t for t in plan['affected_tasks'] if t not in bind.SPECS]
            and isinstance(publication.get('results'), dict)
            and set(publication['results']) <= set(plan['ready_tasks']), 'PUBLICATION_REPORT_MISMATCH')


def advance(config, baseline, current, checkpoints, plan, execution, publication,
            registry, raw, target, audit, *, rebind=bind.bind_one):
    require(batch.build(config, baseline, current, checkpoints) == plan, 'PLAN_CHANGED')
    validate_publication(plan, execution, publication)
    result = deepcopy(checkpoints)
    receipts = result.setdefault('applied_receipts', {})
    outcomes = {}
    for task in plan['ready_tasks']:
        row = publication['results'].get(task, {})
        if row.get('status') != 'PUBLISHED_CHECKPOINT_RECEIPT':
            outcomes[task] = 'PUBLICATION_REQUIRED'
            continue
        try:
            planned = plan['tasks'][task]
            prepared = execution['results'][task]
            key = row['candidate_manifest_key']
            require(prepared.get('status') == 'PREPARED_LOCAL_CANDIDATE'
                    and row.get('service_eligible') is False, 'PREPARATION_OR_RECEIPT_INVALID')
            actual = rebind(task, key, current, registry, raw, target, audit)
            require(actual == row['checkpoint'] and actual['candidate_manifest_key'] == key
                    and actual['raw_manifest_key'] == planned['raw_manifest_key']
                    and actual['source_fingerprint'] == planned['source_fingerprint']
                    and actual['raw_document_digest'] == prepared['raw_document_digest'], 'RECEIPT_BINDING_MISMATCH')
            # The receipt must describe the exact output manifest, not another candidate
            # that happens to use the same raw source. Reconstruct from prepared identities.
            files = [(Path(e['path']), e) for e in prepared['artifacts']]
            by_name = {p.name: (p, e) for p, e in files}
            names = bind.SPECS[task][3]
            require(len(files) == len(names) and set(by_name) == set(names), 'OUTPUT_SET_MISMATCH')
            expected_key, expected_doc = pub.document(task, prepared, registry[bind.SPECS[task][1]]['approval_ref'], [by_name[n] for n in names])
            require(key == expected_key and actual['candidate_document_digest'] == planner.digest(expected_doc), 'RECEIPT_OUTPUT_MISMATCH')
            require(actual['service_eligible'] is False and actual['status'] == 'CANDIDATE_CHECKPOINT_BOUND', 'RECEIPT_STATUS_INVALID')
            result['tasks'][task] = deepcopy(actual)
            receipts[task] = {'checkpoint_sha256': planner.digest(actual), 'raw_manifest_key': actual['raw_manifest_key'],
                              'source_fingerprint': actual['source_fingerprint'], 'candidate_manifest_key': key,
                              'publication_sha256': planner.digest(publication)}
            outcomes[task] = 'TASK_CHECKPOINT_ADVANCED'
        except Exception as exc:
            outcomes[task] = 'BLOCKED_' + audit.safe_error(exc)
    _, order = planner.graph(config)
    result['bound_tasks'] = [t for t in order if result['tasks'][t]['status'] == 'CANDIDATE_CHECKPOINT_BOUND']
    # The observation_sha256 remains tied to the initial baseline. Never suppress unsupported work.
    followup = batch.build(config, baseline, current, result)
    report = {'version': 1, 'outcomes': outcomes, 'previous_checkpoint_sha256': planner.digest(checkpoints),
              'checkpoint_sha256': planner.digest(result), 'global_checkpoint_advanced': False,
              'remaining_ready_tasks': followup['ready_tasks'], 'pending_downstream': [t for t in followup['affected_tasks'] if t not in bind.SPECS],
              'service_eligible': False, 's3_written': False, 'rds_written': False, 'glue_invocations': 0}
    return result, report


def main(argv=None):
    from data.common.manifest import read_json, write_json_atomic, new_run_id
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-root', type=Path, default=planner.DATA)
    for name in ('baseline', 'current', 'checkpoints', 'plan', 'publication'):
        p.add_argument('--' + name, type=Path, required=True)
    a = p.parse_args(argv)
    root = a.data_root.resolve()
    config = read_json(root / 'configs/update_dependencies.json')
    baseline, current, checkpoints, plan, publication = map(read_json, (a.baseline, a.current, a.checkpoints, a.plan, a.publication))
    execution = read_json(a.plan.resolve().parent / 'execution_report.json')
    require(batch.build(config, baseline, current, checkpoints) == plan, 'PLAN_CHANGED')
    validate_publication(plan, execution, publication)
    if not any(r.get('status') == 'PUBLISHED_CHECKPOINT_RECEIPT' for r in publication['results'].values()):
        print('NO VERIFIED RECEIPTS: NO CHECKPOINT ADVANCEMENT')
        return int(bool(plan['ready_tasks']))
    from dotenv import load_dotenv
    from data.pipelines import run_local_backfill as local, run_processed_etl as etl, audit_raw_backfill as audit
    load_dotenv(root.parent / '.env', override=False)
    raw = local.storage_client()
    target = etl.processed_client(raw)
    updated, report = advance(config, baseline, current, checkpoints, plan, execution, publication, local.registry(), raw, target, audit)
    folder = root / 'storage/.runs/update_checkpoints' / new_run_id()
    folder.mkdir(parents=True, exist_ok=False)
    for task, status in report['outcomes'].items():
        print(task, '|', status)
    print('CHECKPOINT:', write_json_atomic(folder / 'candidate_checkpoints.json', updated))
    print('REPORT:', write_json_atomic(folder / 'advance_report.json', report))
    print('PENDING DOWNSTREAM:', report['pending_downstream'])
    print('GLOBAL CHECKPOINT ADVANCED: False\nGLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0')
    return int(any(s != 'TASK_CHECKPOINT_ADVANCED' for s in report['outcomes'].values()))


if __name__ == '__main__':
    raise SystemExit(main())
