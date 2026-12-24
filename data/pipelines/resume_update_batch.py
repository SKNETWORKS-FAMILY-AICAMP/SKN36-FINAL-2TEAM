"""Resume a saved local batch once per failed/missing task, before publication.

Python 3.12+. Dry-run by default. No collection, S3 PUT, Glue or DB.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from pathlib import Path

from data.pipelines import plan_update_batch as planner
from data.pipelines import publish_update_batch as pub
from data.pipelines import run_update_batch as batch
from data.pipelines.update_batch_lock import batch_lock

require = planner.require


def recovery_plan(plan, report, folder, *, check_files=pub.prepared_files):
    pub.verify_report(plan, report)
    require(not (folder / 'publication_attempts').exists(), 'PUBLICATION_ALREADY_STARTED')
    retries = report.get('recovery_attempts', {})
    require(isinstance(retries, dict) and set(retries) <= set(plan['ready_tasks'])
            and all(type(n) is int and n == 1 for n in retries.values()), 'RECOVERY_HISTORY_INVALID')
    result = {}
    for task in plan['ready_tasks']:
        row = report['results'].get(task)
        if row is not None:
            require(isinstance(row, dict) and row.get('service_eligible') is False,
                    'EXECUTION_RESULT_INVALID')
            status = row.get('status')
        else:
            status = 'MISSING'
        if status == 'PREPARED_LOCAL_CANDIDATE':
            planned = plan['tasks'][task]
            require(row['raw_manifest_key'] == planned['raw_manifest_key']
                    and row['source_fingerprint'] == planned['source_fingerprint'], 'PREPARED_INPUT_MISMATCH')
            require(not (folder / task).is_symlink(), 'UNSAFE_RETRY_WORKSPACE')
            check_files(task, row, folder / task)
            result[task] = 'REUSE_PREPARED'
        elif status in {'FAILED', 'MISSING', 'RECOVERY_RUNNING'}:
            result[task] = 'RETRY_EXHAUSTED' if task in retries else 'RETRY_READY'
        else:
            raise ValueError('EXECUTION_RESULT_STATUS_INVALID')
    return result


def resume(plan, report, current, registry, raw, target, audit, folder, *, save,
           worker=batch.prepare_one, check_files=pub.prepared_files):
    actions = recovery_plan(plan, report, folder, check_files=check_files)
    result = deepcopy(report)
    retries = result.setdefault('recovery_attempts', {})
    for task, action in actions.items():
        if action != 'RETRY_READY':
            continue
        # Reserve the sole retry before touching the workspace. A crash consumes it.
        retries[task] = 1
        result.setdefault('recovery_previous_results', {})[task] = deepcopy(result['results'].get(task))
        result['results'][task] = {'status': 'RECOVERY_RUNNING', 'service_eligible': False}
        save(result)
        try:
            path = folder / task
            require(not path.is_symlink(), 'UNSAFE_RETRY_WORKSPACE')
            if path.exists():
                require(path.is_dir(), 'UNSAFE_RETRY_WORKSPACE')
                archive = folder / 'failed_attempts' / task
                # Do not follow an existing symlink or overwrite previous evidence.
                for parent in (archive.parent, archive):
                    require(not parent.is_symlink(), 'UNSAFE_RETRY_ARCHIVE')
                    parent.mkdir(exist_ok=True)
                dest = archive / 'initial_attempt'
                require(not dest.exists() and not dest.is_symlink(), 'RETRY_ARCHIVE_EXISTS')
                path.rename(dest)
            outcome = worker(task, plan['tasks'][task], current, registry, raw, target, audit, folder)
            require(outcome.get('status') == 'PREPARED_LOCAL_CANDIDATE'
                    and outcome.get('service_eligible') is False
                    and outcome.get('raw_manifest_key') == plan['tasks'][task]['raw_manifest_key']
                    and outcome.get('source_fingerprint') == plan['tasks'][task]['source_fingerprint'], 'RECOVERY_OUTPUT_INVALID')
            check_files(task, outcome, path)
        except Exception as exc:
            outcome = {'status': 'FAILED', 'reason': audit.safe_error(exc), 'service_eligible': False}
        result['results'][task] = outcome
        save(result)
    return result


def main(argv=None):
    from data.common.manifest import read_json, write_json_atomic, now_kst
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-root', type=Path, default=planner.DATA)
    for name in ('baseline', 'current', 'checkpoints', 'plan'):
        p.add_argument('--' + name, type=Path, required=True)
    p.add_argument('--execute-local', action='store_true')
    a = p.parse_args(argv)
    root = a.data_root.resolve()
    config = read_json(root / 'configs/update_dependencies.json')
    baseline, current, checkpoints, plan = map(read_json, (a.baseline, a.current, a.checkpoints, a.plan))
    require(batch.build(config, baseline, current, checkpoints) == plan, 'PLAN_CHANGED')
    plan_path = a.plan.resolve()
    folder = plan_path.parent
    require(plan_path.name == 'batch_plan.json' and folder.parent == (root / 'storage/.runs/update_execution').resolve(), 'INVALID_BATCH_PLAN_PATH')
    print('GLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0')
    if not plan['ready_tasks']:
        print('NO READY TASKS: NO RECOVERY')
        return 0
    with batch_lock(folder):
        report_path = folder / 'execution_report.json'
        report = read_json(report_path)
        actions = recovery_plan(plan, report, folder)
        for task, action in actions.items():
            print(task, '|', action)
        if 'RETRY_READY' not in actions.values() or not a.execute_local:
            print('NO PROCESSORS EXECUTED')
            return int('RETRY_EXHAUSTED' in actions.values())
        from dotenv import load_dotenv
        from data.pipelines import run_local_backfill as local, run_processed_etl as etl, audit_raw_backfill as audit
        load_dotenv(root.parent / '.env', override=False)
        raw = local.storage_client()
        target = etl.processed_client(raw)
        def save(value):
            write_json_atomic(report_path, {**value, 'updated_at': now_kst()})
        result = resume(plan, report, current, local.registry(), raw, target, audit, folder, save=save)
        for task, row in result['results'].items():
            print(task, '|', row['status'], '|', row.get('reason', ''))
        print('REPORT:', report_path)
        return int(any(result['results'].get(t, {}).get('status') != 'PREPARED_LOCAL_CANDIDATE'
                       for t in plan['ready_tasks']))


if __name__ == '__main__':
    raise SystemExit(main())
