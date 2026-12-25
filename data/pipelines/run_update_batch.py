"""Prepare one incremental candidate batch locally, using verified direct adapters.

Dry run by default. No collection, S3 PUT, Glue start, service promotion or DB.
Only base_rate_history and public_rental_notices have direct execution adapters.
Python 3.12+.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path, PurePosixPath

from data.pipelines import bind_update_checkpoints as bind
from data.pipelines import plan_update_batch as planner


def require(ok, code):
    if not ok:
        raise ValueError(code)


def raw_stamp(key, domain, source):
    prefix = f'raw/{domain}/{source}/runs/'
    match = re.fullmatch(re.escape(prefix) + r'(\d{8}T\d{6}Z)_[0-9a-f]{32}/manifest\.json', key)
    require(match is not None, 'RAW_MANIFEST_KEY_INVALID')
    return match[1]


def select_latest(row, domain, source):
    """Use commit order, not UUID order; ambiguous newest content fails closed."""
    entries = [(raw_stamp(key, domain, source), fp, key)
               for fp, keys in row['snapshots'].items() for key in keys]
    require(bool(entries), 'NO_VERIFIED_RAW_SNAPSHOT')
    stamp = max(x[0] for x in entries)
    latest = [(fp, key) for ts, fp, key in entries if ts == stamp]
    require(len({fp for fp, _ in latest}) == 1, 'AMBIGUOUS_NEWEST_RAW_SNAPSHOT')
    return sorted(latest)[-1]


def build(config, baseline, current, checkpoints):
    _, order = planner.graph(config)
    observed = planner.plan(config, baseline, current)
    require(checkpoints.get('version') == 1
            and checkpoints.get('scope') == 'CANDIDATE_CHECKPOINTS_NOT_APPLIED_SERVICE_STATE'
            and checkpoints.get('graph_sha256') == planner.digest(config)
            and checkpoints.get('observation_sha256') == planner.digest(baseline)
            and checkpoints.get('service_eligible') is False
            and checkpoints.get('s3_written') is False
            and set(checkpoints['tasks']) == set(order), 'CHECKPOINT_SCOPE_MISMATCH')
    rows, impacted = {}, set(observed['affected_tasks'])
    for task in order:
        if task not in bind.SPECS:
            continue
        domain, source, _, _ = bind.SPECS[task]
        require(config['tasks'][task] == [f'raw:{source}'], 'DIRECT_ADAPTER_GRAPH_CHANGED')
        cp = checkpoints['tasks'][task]
        row = {'task': task, 'source_id': source, 'status': 'BLOCKED'}
        rows[task] = row
        try:
            require(cp.get('status') == 'CANDIDATE_CHECKPOINT_BOUND'
                    and cp.get('task') == task and cp.get('source_id') == source
                    and cp.get('service_eligible') is False, 'CANDIDATE_CHECKPOINT_REQUIRED')
            before, after = baseline['sources'][source], current['sources'][source]
            require(source not in observed['blocked_sources'], observed['blocked_sources'].get(source, 'RAW_BLOCKED'))
            old_fp, old_key = cp['source_fingerprint'], cp['raw_manifest_key']
            # A verified publication may advance a single task without consuming
            # the global raw baseline (unsupported downstream still needs it).
            receipt = checkpoints.get('applied_receipts', {}).get(task, {})
            applied = (receipt.get('checkpoint_sha256') == planner.digest(cp)
                       and receipt.get('raw_manifest_key') == old_key
                       and receipt.get('source_fingerprint') == old_fp
                       and receipt.get('candidate_manifest_key') == cp['candidate_manifest_key'])
            require((old_key in before['snapshots'].get(old_fp, []) or applied)
                    and old_key in after['snapshots'].get(old_fp, []), 'CHECKPOINT_RAW_NOT_OBSERVED')
            fp, key = select_latest(after, domain, source)
            if fp == old_fp:
                # Even when a newer manifest repeats the applied bytes, no work is needed.
                row.update(status='UNCHANGED', reason='CANDIDATE_INPUT_CONTENT_MATCH')
                continue
            impacted.add(task)
            require(raw_stamp(key, domain, source) > raw_stamp(old_key, domain, source), 'RAW_ORDER_NOT_NEWER')
            # A previously observed but unapplied snapshot is not automatically a fresh update.
            require(fp in observed['changed_sources'].get(source, {}), 'UNAPPLIED_BASELINE_SNAPSHOT_REVIEW')
            row.update(status='READY_FOR_LOCAL_PREFLIGHT', raw_manifest_key=key,
                       source_fingerprint=fp, previous_checkpoint=cp)
        except (ValueError, KeyError, TypeError) as exc:
            reason = str(exc)
            row['reason'] = reason if re.fullmatch(r'[A-Z_]{3,100}', reason) else type(exc).__name__
    # Propagate impact even if a direct task is blocked; unsupported downstream is not success.
    for task in order:
        if any(d in impacted for d in config['tasks'][task] if not d.startswith('raw:')):
            impacted.add(task)
    for task in order:
        if task not in rows:
            rows[task] = {'task': task, 'status': 'ADAPTER_REQUIRED' if task in impacted else 'NOT_SELECTED_ADAPTER_REQUIRED'}
    ready = [t for t in order if rows[t]['status'] == 'READY_FOR_LOCAL_PREFLIGHT']
    return {'version': 1, 'scope': 'DIRECT_CANDIDATE_BATCH_LOCAL_ONLY',
            'graph_sha256': planner.digest(config), 'baseline_sha256': planner.digest(baseline),
            'current_sha256': planner.digest(current), 'checkpoint_sha256': planner.digest(checkpoints),
            'tasks': {t: rows[t] for t in order}, 'ready_tasks': ready,
            'affected_tasks': [t for t in order if t in impacted],
            'unresolved_sources': observed['blocked_sources'],
            'proposed_local_batches': int(bool(ready)), 'glue_invocations': 0,
            's3_written': False, 'rds_written': False, 'service_eligible': False,
            'full_pipeline_ready': False}


def verify_task(task, row, current, registry, raw, target, audit):
    """Rebind the old checkpoint, then validate the exact new raw manifest."""
    domain, source, filename, _ = bind.SPECS[task]
    previous = row['previous_checkpoint']
    actual = bind.bind_one(task, previous['candidate_manifest_key'], current, registry, raw, target, audit)
    require(actual == previous, 'PREVIOUS_CHECKPOINT_CHANGED')
    source_row = registry.get(source, {})
    approval = source_row.get('approval_ref')
    require(source_row.get('domain') == domain and source_row.get('storage_policy') == 'allowed'
            and isinstance(approval, str) and bool(approval.strip()), 'SOURCE_STORAGE_REVIEW_REQUIRED')
    key = row['raw_manifest_key']
    raw_stamp(key, domain, source)
    prefix = f'raw/{domain}/{source}'
    require(audit.audit_run(raw, prefix, source, key, set())['status'] == 'VERIFIED', 'RAW_AUDIT_FAILED')
    m = audit.read_manifest(raw, key)
    require(m.get('dataset_id') == source and m.get('run_id') == key.split('/')[-2]
            and m.get('status') == 'RAW_STORED' and m.get('service_eligible') is False, 'RAW_MANIFEST_MISMATCH')
    require(m.get('mode') == 'collect', 'BACKFILL_OR_HISTORICAL_REVIEW_REQUIRED')
    require((m.get('storage_approval_ref') or m.get('storage_approval_refs', {}).get(source)) == approval,
            'RAW_STORAGE_APPROVAL_CHANGED')
    files = m['files']
    require(isinstance(files, list) and len(files) == 1 and PurePosixPath(files[0]['key']).name == filename,
            'RAW_FILE_SET_MISMATCH')
    fp = planner.fingerprint(files)
    require(fp == row['source_fingerprint'] and key in current['sources'][source]['snapshots'].get(fp, []),
            'RAW_FINGERPRINT_CHANGED')
    audit.check_ref(raw, files[0], prefix, m['run_id'])
    return m, {k: files[0][k] for k in ('key', 'sha256', 'bytes')}


def prepare(task, manifest, ref, raw, workspace):
    """Use the existing processors without rerunning collectors or using stale local raw."""
    from data.pipelines import run_raw_etl_pilot as pilot
    import pyarrow.parquet as pq
    workspace.mkdir(parents=True, exist_ok=False)
    if task == 'base_rate_history':
        pilot.download(raw, ref, workspace / 'data/storage/raw/finance/bok_base_rate.csv')
        result = pilot.finance(workspace, ref)
        folder = workspace / 'data/storage/processed/.staging/finance_legal'
    elif task == 'public_rental_notices':
        result = pilot.policy(workspace, raw, manifest, ref)
        folder = workspace / 'data/storage/processed/.staging/public_rental_notices/runs' / result['run_id']
    else:
        raise ValueError('ADAPTER_REQUIRED')
    require(result['status'] in {'PASS', 'PASS_WITH_WARNINGS', 'PENDING_APPROVAL'}, 'LOCAL_VALIDATION_FAILED')
    artifacts = []
    from data.common.manifest import file_entry
    for name in bind.SPECS[task][3]:
        path = folder / name
        require(path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(workspace.resolve()),
                'OUTPUT_MISSING_OR_UNSAFE')
        table = pq.read_table(path)
        table.validate(full=True)
        require(table.num_rows > 0, 'EMPTY_OUTPUT_REVIEW_REQUIRED')
        artifacts.append({**file_entry(path, workspace), 'rows': table.num_rows})
    return result, artifacts


def prepare_one(task, row, current, registry, raw, target, audit, folder, *, adapter=prepare):
    manifest, ref = verify_task(task, row, current, registry, raw, target, audit)
    validation, artifacts = adapter(task, manifest, ref, raw, folder / task)
    return {'status': 'PREPARED_LOCAL_CANDIDATE', 'source_fingerprint': row['source_fingerprint'],
            'raw_manifest_key': row['raw_manifest_key'], 'raw_document_digest': planner.digest(manifest),
            'source_ref': ref, 'validation': validation, 'artifacts': artifacts,
            'service_eligible': False}


def execute(plan, current, registry, raw, target, audit, folder, *, save, adapter=prepare):
    """One local batch; no hidden retries or checkpoint advancement on preparation."""
    result = {'version': 1, 'scope': 'LOCAL_PREPARATION_NOT_PUBLISHED_CHECKPOINT',
              'plan_sha256': planner.digest(plan), 'results': {}, 'glue_invocations': 0,
              's3_written': False, 'rds_written': False, 'service_eligible': False}
    save(result)
    for task in plan['ready_tasks']:
        try:
            outcome = prepare_one(task, plan['tasks'][task], current, registry, raw, target, audit,
                                  folder, adapter=adapter)
        except Exception as exc:
            outcome = {'status': 'FAILED', 'reason': audit.safe_error(exc), 'service_eligible': False}
        result['results'][task] = outcome
        save(result)
    return result


def main(argv=None):
    from data.common.manifest import new_run_id, now_kst, read_json, write_json_atomic
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-root', type=Path, default=planner.DATA)
    p.add_argument('--baseline', type=Path, required=True)
    p.add_argument('--current', type=Path, required=True)
    p.add_argument('--checkpoints', type=Path, required=True)
    p.add_argument('--execute-local', action='store_true', help='Explicitly prepare new candidates on local disk; no cloud writes')
    a = p.parse_args(argv)
    root = a.data_root.resolve()
    config = read_json(root / 'configs/update_dependencies.json')
    baseline, current, checkpoints = map(read_json, (a.baseline, a.current, a.checkpoints))
    plan = build(config, baseline, current, checkpoints)
    folder = root / 'storage/.runs/update_execution' / new_run_id()
    folder.mkdir(parents=True, exist_ok=False)
    print('PLAN:', write_json_atomic(folder / 'batch_plan.json', plan))
    for task, row in plan['tasks'].items():
        if task in bind.SPECS or task in plan['affected_tasks']:
            print(f"{task} | {row['status']} | {row.get('reason', '')}")
    print('READY TASKS:', len(plan['ready_tasks']))
    print('AFFECTED TASKS:', plan['affected_tasks'])
    print('LOCAL BATCH COUNT:', int(a.execute_local and bool(plan['ready_tasks'])))
    print('GLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0')
    if not a.execute_local or not plan['ready_tasks']:
        print('NO PROCESSORS EXECUTED')
        return 0
    from dotenv import load_dotenv
    from data.pipelines import run_local_backfill as local, run_processed_etl as etl, audit_raw_backfill as audit
    load_dotenv(root.parent / '.env', override=False)
    raw = local.storage_client()
    target = etl.processed_client(raw)
    def save(result):
        write_json_atomic(folder / 'execution_report.json', {**result, 'updated_at': now_kst()})
    from data.pipelines.update_batch_lock import batch_lock
    with batch_lock(folder):
        result = execute(plan, current, local.registry(), raw, target, audit, folder, save=save)
    for task, row in result['results'].items():
        print(f"{task} | {row['status']} | {row.get('reason', '')}")
    print('REPORT:', folder / 'execution_report.json')
    return int(any(row['status'] == 'FAILED' for row in result['results'].values()))


if __name__ == '__main__':
    raise SystemExit(main())
