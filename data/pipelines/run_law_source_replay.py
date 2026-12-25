"""Verified changed S3 rental-law snapshot -> isolated local review artifacts.

No collector calls, cloud writes, service approval, checkpoint advancement or Glue.
The legacy backfill lacks the native collection manifest and must not be synthesized.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import tempfile
from datetime import date
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

from data.pipelines import plan_update_batch as planner, run_update_batch as batch
from data.pipelines import finance_legal_local_adapters as fl

TASK = 'rental_law_snapshot'
SOURCE = 'rental_laws'
DOMAIN = 'legal'
PREFIX = f'raw/{DOMAIN}/{SOURCE}'
NAME = 'rental_laws.json'


def require(ok, code):
    if not ok:
        raise ValueError(code)


def select(config, baseline, current):
    require(config['tasks'].get(TASK) == [f'raw:{SOURCE}'], 'LAW_GRAPH_CHANGED')
    impact = planner.plan(config, baseline, current)
    if SOURCE in impact['blocked_sources']:
        return {'status': 'BLOCKED', 'reason': impact['blocked_sources'][SOURCE]}
    changed = impact['changed_sources'].get(SOURCE, {})
    if not changed:
        return {'status': 'NO_OBSERVED_CHANGE'}
    old_fp, old_key = batch.select_latest(baseline['sources'][SOURCE], DOMAIN, SOURCE)
    fp, key = batch.select_latest(current['sources'][SOURCE], DOMAIN, SOURCE)
    require(fp != old_fp and fp in changed and key in changed[fp]
            and batch.raw_stamp(key, DOMAIN, SOURCE) > batch.raw_stamp(old_key, DOMAIN, SOURCE),
            'LAW_LATEST_CHANGE_NOT_VERIFIED')
    return {'status': 'READY_FOR_REMOTE_SOURCE_VERIFICATION', 'raw_manifest_key': key,
            'source_fingerprint': fp, 'baseline_sha256': planner.digest(baseline),
            'current_sha256': planner.digest(current)}


def source_ref(ref):
    return {k: ref[k] for k in ('key', 'sha256', 'bytes')}


def verify_source(selection, current, registry, raw, audit):
    require(selection['status'] == 'READY_FOR_REMOTE_SOURCE_VERIFICATION'
            and selection.get('current_sha256') == planner.digest(current), 'LAW_SOURCE_NOT_SELECTED')
    row = registry.get(SOURCE, {})
    approval = row.get('approval_ref')
    require(row.get('domain') == DOMAIN and row.get('storage_policy') == 'allowed'
            and isinstance(approval, str) and approval.strip(), 'LAW_SOURCE_STORAGE_REVIEW_REQUIRED')
    # Reobserve only this source before any download; reject stale local observations.
    live = planner.capture_source(SOURCE, registry, raw, audit, set())
    require(live == current['sources'][SOURCE], 'LAW_LIVE_OBSERVATION_CHANGED')
    key, fp = selection['raw_manifest_key'], selection['source_fingerprint']
    require(batch.select_latest(live, DOMAIN, SOURCE) == (fp, key), 'LAW_SELECTED_SOURCE_NOT_LATEST')
    require(audit.audit_run(raw, PREFIX, SOURCE, key, set())['status'] == 'VERIFIED', 'LAW_RAW_AUDIT_FAILED')
    doc = audit.read_manifest(raw, key)
    run = key.split('/')[-2]
    require(doc.get('dataset_id') == SOURCE and doc.get('run_id') == run
            and doc.get('status') == 'RAW_STORED' and doc.get('service_eligible') is False,
            'LAW_RAW_MANIFEST_INVALID')
    require(doc.get('mode') == 'collect', 'LAW_NATIVE_COLLECTION_REQUIRED')
    require((doc.get('storage_approval_ref') or doc.get('storage_approval_refs', {}).get(SOURCE)) == approval,
            'LAW_STORAGE_APPROVAL_CHANGED')
    files = doc['files']
    require(len(files) == 1 and PurePosixPath(files[0]['key']).name == NAME
            and planner.fingerprint(files) == fp, 'LAW_RAW_FILE_SET_MISMATCH')
    ref = source_ref(files[0])
    audit.check_ref(raw, ref, PREFIX, run)
    native_ref = doc.get('source_manifest')
    require(isinstance(native_ref, dict), 'LAW_NATIVE_MANIFEST_REQUIRED')
    native_ref = source_ref(native_ref)
    require(native_ref['key'] == f'{PREFIX}/runs/{run}/source_manifest.json', 'LAW_NATIVE_MANIFEST_KEY_INVALID')
    audit.check_ref(raw, native_ref, PREFIX, run, sidecar=True)
    native = audit.read_manifest(raw, native_ref['key'], native_ref)
    native_id = native.get('run_id')
    require(isinstance(native_id, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,80}', native_id)
            and native.get('dataset_id') == SOURCE and native.get('status') == 'success',
            'LAW_NATIVE_MANIFEST_INVALID')
    rel = f'storage/raw/legal/rental_laws/runs/{native_id}/{NAME}'
    require(native.get('files') == [{'path': rel, 'sha256': ref['sha256'], 'bytes': ref['bytes']}],
            'LAW_NATIVE_FILES_MISMATCH')
    require(type(native.get('expected_count')) is int and native['expected_count'] == 16
            and native.get('collected_count') == 16 and native.get('failed_count') == 0,
            'LAW_NATIVE_COUNT_MISMATCH')
    reference = native.get('reference_date')
    require(isinstance(reference, str) and date.fromisoformat(reference).isoformat() == reference,
            'LAW_NATIVE_REFERENCE_DATE_INVALID')
    return {'raw_manifest_key': key, 'raw_document_sha256': planner.digest(doc),
            'source_fingerprint': fp, 'raw_file': ref, 'native_manifest': native_ref,
            'native_run_id': native_id, 'reference_date': reference,
            'native_document_sha256': planner.digest(native), 'storage_approval_ref': approval}


def execute(root, out, run, selection, current, registry, raw, audit, *, download=None, replay=fl.run):
    from data.common.manifest import file_entry, read_json, write_json_atomic
    from data.common.promotion import safe, verify, token
    token(run)
    require(not out.exists() and out.parent == root / 'storage/.runs/law_source_replay', 'LAW_OUTPUT_SCOPE_INVALID')
    safe(root, out.relative_to(root).as_posix())
    evidence = verify_source(selection, current, registry, raw, audit)
    if download is None:
        from data.pipelines.run_raw_etl_pilot import download
    code = [file_entry(safe(root, name), root) for name in fl.TASKS[TASK]]
    # The workspace is outside the original data tree. It is never used as a shared cache.
    with tempfile.TemporaryDirectory(prefix='law-src-') as temp:
        work = Path(temp).resolve() / 'data'
        work.mkdir()
        for entry in code:
            dest = work / entry['path']
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / entry['path'], dest)
        verify(work, code)
        source = work / 'storage/raw/legal/rental_laws/runs' / evidence['native_run_id']
        for name, ref in ((NAME, evidence['raw_file']), ('manifest.json', evidence['native_manifest'])):
            dest = source / name
            download(raw, ref, dest)
            entry = file_entry(dest, work)
            require(all(entry[k] == ref[k] for k in ('sha256', 'bytes')), 'LAW_DOWNLOAD_HASH_MISMATCH')
        require(planner.digest(read_json(source / 'manifest.json')) == evidence['native_document_sha256'], 'LAW_NATIVE_DOCUMENT_CHANGED')
        payload = json.loads((source / NAME).read_text(encoding='utf-8-sig'))
        require(isinstance(payload, list) and len(payload) == 16
                and all(isinstance(x, dict) and x for x in payload), 'LAW_RAW_COVERAGE_MISMATCH')
        args = SimpleNamespace(source_folder=source)
        local_inputs = fl.inputs(work, TASK, args)
        output = work / 'storage/.runs/native_update_artifacts' / TASK / run
        require(replay(work, TASK, args, run, output)['status'] == fl.STATUS, 'LAW_REPLAY_FAILED')
        fl.validate(work, TASK, run, output, local_inputs)
        native_report = read_json(output / 'report.json')
        require(verify_source(selection, current, registry, raw, audit) == evidence, 'LAW_SOURCE_CHANGED_DURING_REPLAY')
        verify(root, code)
        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='law-', dir=out.parent) as dest:
            stage = Path(dest) / 'result'
            stage.mkdir()
            refs = []
            for name in sorted(fl.OUTPUTS[TASK]):
                shutil.copyfile(output / name, stage / name)
                entry = file_entry(stage / name, root)
                match = next(e for e in native_report['outputs'] if Path(e['path']).name == name)
                require(all(entry[k] == match[k] for k in ('sha256', 'bytes')), 'LAW_OUTPUT_COPY_MISMATCH')
                entry['path'] = (out / name).relative_to(root).as_posix()
                refs.append(entry)
            report = {'version': 1, 'scope': 'S3_SOURCE_BOUND_LOCAL_LAW_REPLAY_NOT_PUBLISHED',
                      'status': 'SOURCE_BOUND_LOCAL_REPLAY_PENDING_REVIEW', 'task': TASK, 'run_id': run,
                      'selection': selection, 'source': evidence, 'implementation': code,
                      'outputs': refs, 'rows': native_report['rows'], 'source_binding_verified': True,
                      'reproducibility': 'NOT_RUN', 'service_eligible': False, 'checkpoint_advanced': False,
                      'glue_invocations': 0, 's3_written': False, 'rds_written': False}
            write_json_atomic(stage / 'report.json', report)
            require(not out.exists(), 'LAW_OUTPUT_ALREADY_EXISTS')
            stage.rename(out)
        return report


def main(argv=None):
    from data.common.manifest import read_json, new_run_id
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-root', type=Path, default=planner.DATA)
    p.add_argument('--baseline', type=Path, required=True)
    p.add_argument('--current', type=Path, required=True)
    p.add_argument('--verify-source', action='store_true', help='Read only: verify the selected live S3 source')
    p.add_argument('--execute-local', action='store_true', help='Explicit changed-source replay; local output only')
    a = p.parse_args(argv)
    if a.verify_source and a.execute_local:
        p.error('Choose only one execution mode')
    root = a.data_root.resolve()
    try:
        config = read_json(root / 'configs/update_dependencies.json')
        baseline, current = map(read_json, (a.baseline, a.current))
        selected = select(config, baseline, current)
        print('LAW SOURCE PLAN:', selected['status'], selected.get('reason', ''))
        if selected['status'] == 'READY_FOR_REMOTE_SOURCE_VERIFICATION' and (a.verify_source or a.execute_local):
            from dotenv import load_dotenv
            from data.pipelines import run_local_backfill as local, audit_raw_backfill as audit
            load_dotenv(root.parent / '.env', override=False)
            registry, raw = local.registry(), local.storage_client()
            if a.execute_local:
                run = new_run_id()
                out = root / 'storage/.runs/law_source_replay' / run
                result = execute(root, out, run, selected, current, registry, raw, audit)
                print('LAW REPLAY:', result['status'], result['rows'])
                print('REPORT:', out / 'report.json')
            else:
                result = verify_source(selected, current, registry, raw, audit)
                print('LAW SOURCE BINDING: PASS | REFERENCE DATE:', result['reference_date'])
                print('NO PROCESSORS EXECUTED')
        else:
            print('NO PROCESSORS EXECUTED')
        return int(selected['status'] == 'BLOCKED')
    except Exception as exc:
        msg = str(exc)
        print('LAW SOURCE REPLAY BLOCKED:', msg if re.fullmatch(r'[A-Z_]{3,100}', msg) else type(exc).__name__)
        return 1
    finally:
        print('GLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0')


if __name__ == '__main__':
    raise SystemExit(main())
