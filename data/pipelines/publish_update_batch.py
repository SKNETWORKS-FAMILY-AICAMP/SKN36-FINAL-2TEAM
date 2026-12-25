"""Publish prepared direct-update candidates, with immutable retry receipts.

No collection, processing, Glue invocation, global watermark advancement or RDS.
Use the existing CandidateStorage for exact content-addressed publication.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from pathlib import Path, PurePosixPath

from data.pipelines import bind_update_checkpoints as bind
from data.pipelines import plan_update_batch as planner
from data.pipelines import run_update_batch as batch

require = planner.require


def prepared_files(task, row, workspace):
    from data.common.manifest import file_entry
    from data.common.storage import safe_path
    import pyarrow.parquet as pq

    names = bind.SPECS[task][3]
    artifacts = row['artifacts']
    require(isinstance(artifacts, list) and len(artifacts) == len(names), 'OUTPUT_SET_MISMATCH')
    by_name = {PurePosixPath(e['path']).name: e for e in artifacts}
    require(set(by_name) == set(names), 'OUTPUT_SET_MISMATCH')
    require(row['validation'].get('status') in {'PASS', 'PASS_WITH_WARNINGS', 'PENDING_APPROVAL'}, 'VALIDATION_BLOCKED')
    results = []
    for name in names:
        e = by_name[name]
        relative = e['path']
        # Only prepared outputs, not raw/interim/lineage or unrelated files.
        expected = ('data/storage/processed/.staging/finance_legal/' + name if task == 'base_rate_history' else
                    'data/storage/processed/.staging/public_rental_notices/runs/' + row['validation']['run_id'] + '/' + name)
        require(relative == expected, 'OUTPUT_PATH_MISMATCH')
        path = safe_path(workspace, relative)
        require(path.is_file(), 'OUTPUT_MISSING')
        require(file_entry(path, workspace) == {k: e[k] for k in ('path', 'sha256', 'bytes')}, 'OUTPUT_DIGEST_MISMATCH')
        table = pq.read_table(path)
        table.validate(full=True)
        require(table.num_rows == e['rows'] > 0, 'OUTPUT_ROW_COUNT_MISMATCH')
        if task == 'base_rate_history':
            require(set(table['source_version'].to_pylist()) == {row['source_ref']['sha256']}, 'OUTPUT_SOURCE_MISMATCH')
            require(set(table['handling_quality_status'].to_pylist()) == {'PASS'}, 'OUTPUT_QUALITY_BLOCKED')
            ids = table['handled_record_id'].to_pylist()
            require(all(ids) and len(ids) == len(set(ids)), 'OUTPUT_KEY_INVALID')
        results.append((path, e))
    return results


def document(task, row, approval, entries):
    domain, source, _, _ = bind.SPECS[task]
    prefix = f'processed/candidates/{domain}/{task}'
    files = [{'key': f"{prefix}/objects/{e['sha256']}/{path.name}", 'sha256': e['sha256'], 'bytes': e['bytes']} for path, e in entries]
    stamp = batch.raw_stamp(row['raw_manifest_key'], domain, source)
    doc = {'dataset_id': task, 'domain': domain, 'status': 'PROCESSED_CANDIDATE',
           'service_eligible': False, 'validation_scope': 'DIRECT_INCREMENTAL_PREPARED_CANDIDATE_ONLY',
           'validation': row['validation'], 'sources': [{'dataset_id': source, 'manifest_key': row['raw_manifest_key'], **row['source_ref']}],
           'storage_approval_refs': {source: approval}, 'files': files,
           'source_fingerprint': row['source_fingerprint'], 'raw_document_digest': row['raw_document_digest']}
    doc['run_id'] = stamp + '_' + planner.digest(doc)[:32]
    return f"{prefix}/runs/{doc['run_id']}/manifest.json", doc


def verify_report(plan, report):
    require(report.get('version') == 1 and report.get('scope') == 'LOCAL_PREPARATION_NOT_PUBLISHED_CHECKPOINT'
            and report.get('plan_sha256') == planner.digest(plan) and report.get('service_eligible') is False
            and report.get('s3_written') is False and report.get('rds_written') is False
            and report.get('glue_invocations') == 0 and isinstance(report.get('results'), dict)
            and set(report['results']) <= set(plan['ready_tasks']), 'EXECUTION_REPORT_MISMATCH')


def publish_one(task, planned, row, current, registry, raw, target, audit, workspace, *, check_files=prepared_files):
    require(row.get('status') == 'PREPARED_LOCAL_CANDIDATE' and row.get('service_eligible') is False, 'LOCAL_PREPARATION_REQUIRED')
    require(row['raw_manifest_key'] == planned['raw_manifest_key'] and row['source_fingerprint'] == planned['source_fingerprint'], 'PREPARED_INPUT_MISMATCH')
    manifest, ref = batch.verify_task(task, planned, current, registry, raw, target, audit)
    require(row['source_ref'] == ref and row['raw_document_digest'] == planner.digest(manifest), 'PREPARED_RAW_CHANGED')
    entries = check_files(task, row, workspace)
    source = bind.SPECS[task][1]
    key, doc = document(task, row, registry[source]['approval_ref'], entries)
    for (path, _), item in zip(entries, doc['files'], strict=True):
        target.put(item['key'], path, item['sha256'], item['bytes'])
    payload = json.dumps(doc, ensure_ascii=False, sort_keys=True, indent=2).encode('utf-8')
    with tempfile.TemporaryDirectory(prefix='escape-update-manifest-') as tmp:
        path = Path(tmp) / 'manifest.json'
        path.write_bytes(payload)
        target.put(key, path, hashlib.sha256(payload).hexdigest(), len(payload))
    require(audit.read_manifest(target, key) == doc, 'REMOTE_MANIFEST_MISMATCH')
    # Reuse the existing strict raw/candidate binding after remote verification.
    receipt = bind.bind_one(task, key, current, registry, raw, target, audit)
    require(receipt['source_fingerprint'] == planned['source_fingerprint'] and receipt['raw_manifest_key'] == planned['raw_manifest_key'], 'PUBLISHED_BINDING_MISMATCH')
    return {'status': 'PUBLISHED_CHECKPOINT_RECEIPT', 'candidate_manifest_key': key, 'checkpoint': receipt, 'service_eligible': False}


def publish(plan, report, current, registry, raw, target, audit, folder, *, save, publisher=publish_one):
    verify_report(plan, report)
    result = {'version': 1, 'scope': 'PARTIAL_DIRECT_CANDIDATE_PUBLICATION_NOT_GLOBAL_CHECKPOINT',
              'plan_sha256': planner.digest(plan), 'execution_report_sha256': planner.digest(report),
              'results': {}, 'pending_downstream': [t for t in plan['affected_tasks'] if t not in bind.SPECS],
              'service_eligible': False, 'global_checkpoint_advanced': False, 'rds_written': False, 'glue_invocations': 0,
              's3_publication_attempted': False}
    save(result)
    for task in plan['ready_tasks']:
        row = report['results'].get(task, {})
        if row.get('status') != 'PREPARED_LOCAL_CANDIDATE':
            outcome = {'status': 'PREPARATION_REQUIRED', 'service_eligible': False}
        else:
            result['s3_publication_attempted'] = True
            save(result)  # Crash-safe: a subsequent attempt reuses immutable keys.
            try:
                outcome = publisher(task, plan['tasks'][task], row, current, registry, raw, target, audit, folder / task)
            except Exception as exc:
                outcome = {'status': 'FAILED', 'reason': audit.safe_error(exc), 'service_eligible': False}
        result['results'][task] = outcome
        save(result)
    return result


def main(argv=None):
    from data.common.manifest import read_json, write_json_atomic, new_run_id, now_kst
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-root', type=Path, default=planner.DATA)
    for name in ('baseline', 'current', 'checkpoints', 'plan'):
        p.add_argument('--' + name, type=Path, required=True)
    p.add_argument('--store-candidates', action='store_true')
    a = p.parse_args(argv)
    root = a.data_root.resolve()
    config = read_json(root / 'configs/update_dependencies.json')
    baseline, current, checkpoints, saved_plan = map(read_json, (a.baseline, a.current, a.checkpoints, a.plan))
    plan = batch.build(config, baseline, current, checkpoints)
    require(saved_plan == plan, 'PLAN_CHANGED')
    print('READY TASKS:', len(plan['ready_tasks']))
    print('PENDING DOWNSTREAM:', [t for t in plan['affected_tasks'] if t not in bind.SPECS])
    print('GLOBAL CHECKPOINT ADVANCED: False\nGLUE INVOCATIONS: 0\nRDS WRITES: 0')
    if not plan['ready_tasks']:
        print('NO PUBLICATION: S3 WRITES: 0')
        return int(any(r['status'] == 'BLOCKED' for r in plan['tasks'].values()) or bool(plan['affected_tasks']))
    folder = a.plan.resolve().parent
    from data.pipelines.update_batch_lock import batch_lock
    with batch_lock(folder):
        return publication_main(a, root, folder, plan, current)


def publication_main(a, root, folder, plan, current):
    from data.common.manifest import read_json, write_json_atomic, new_run_id, now_kst
    report = read_json(folder / 'execution_report.json')
    verify_report(plan, report)
    if not a.store_candidates:
        for task in plan['ready_tasks']:
            row = report['results'].get(task, {})
            if row.get('status') == 'PREPARED_LOCAL_CANDIDATE':
                prepared_files(task, row, folder / task)
                print(task, '| LOCAL_ARTIFACTS_VERIFIED')
            else:
                print(task, '| PREPARATION_REQUIRED')
        print('DRY RUN: NO S3 WRITES')
        return 0
    from dotenv import load_dotenv
    from data.pipelines import run_local_backfill as local, run_processed_etl as etl, audit_raw_backfill as audit
    load_dotenv(root.parent / '.env', override=False)
    raw = local.storage_client()
    target = etl.processed_client(raw)
    out = folder / 'publication_attempts' / new_run_id() / 'publication_report.json'
    def save(result):
        write_json_atomic(out, {**result, 'updated_at': now_kst()})
    result = publish(plan, report, current, local.registry(), raw, target, audit, folder, save=save)
    for task, row in result['results'].items():
        print(task, '|', row['status'], '|', row.get('reason', row.get('candidate_manifest_key', '')))
    print('REPORT:', out)
    return int(any(r['status'] != 'PUBLISHED_CHECKPOINT_RECEIPT' for r in result['results'].values())
               or bool(result['pending_downstream'])
               or any(r['status'] == 'BLOCKED' for r in plan['tasks'].values()))


if __name__ == '__main__':
    raise SystemExit(main())
