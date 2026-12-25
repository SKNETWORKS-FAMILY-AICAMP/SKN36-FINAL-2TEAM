"""One shared monthly pilot collection slot. No Glue, DB, or candidate publication.

Default is offline dry-run. Explicit execution uses live AWS preflight and an
immutable S3 conditional claim in the existing processed bucket.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from data.pipelines import bind_update_checkpoints as bind
from data.pipelines import plan_collection_schedule as schedule
from data.pipelines import plan_update_batch as planner
from data.pipelines import run_update_batch as batch

PILOT = {
    'bok_base_rate': 'data.pipelines.run_raw_pipeline',
    'public_rental_notices': 'data.pipelines.run_snapshot_collectors',
}
require = planner.require


def eligible(config, policy, baseline, current, checkpoints, now):
    plan = schedule.build(config, policy, baseline, current, checkpoints, as_of=now)
    # Fail closed for a partially ready pilot: do not consume the whole monthly
    # slot while one source still needs reconciliation.
    ready = set(plan['proposed_sources']) == set(PILOT)
    return plan, ready


def slot_prefix(now):
    require(now.utcoffset() is not None, 'TIMEZONE_REQUIRED')
    return f'control/update_batches/monthly/{now.astimezone(schedule.KST):%Y-%m}'


def put_once(storage, key, document):
    """A 412 or ambiguous network error must NEVER authorize collection."""
    require(re.fullmatch(r'control/update_batches/monthly/\d{4}-(0[1-9]|1[0-2])/(collection_claim|collection_result|review_collection_claim|review_collection_result|glue_claim|glue_result|worker_claim|worker_result)\.json', key),
            'INVALID_CONTROL_KEY')
    payload = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    require(0 < len(payload) <= 8 * 1024 * 1024, 'CONTROL_DOCUMENT_TOO_LARGE')
    checksum = base64.b64encode(hashlib.sha256(payload).digest()).decode('ascii')
    try:
        storage.client.put_object(**storage.common, Key=key, Body=payload,
                                  ContentLength=len(payload), ChecksumSHA256=checksum,
                                  ContentType='application/json', IfNoneMatch='*')
    except Exception as exc:
        code = getattr(exc, 'response', {}).get('Error', {}).get('Code')
        if code in {'412', 'PreconditionFailed', '409', 'ConditionalRequestConflict'}:
            raise ValueError('MONTHLY_SLOT_ALREADY_CLAIMED_OR_CONFLICT') from None
        raise ValueError('CONTROL_WRITE_UNCONFIRMED_REVIEW_REQUIRED') from None
    head = storage._head(key)
    require(head is not None and head.get('ContentLength') == len(payload)
            and head.get('ChecksumSHA256') == checksum, 'CONTROL_WRITE_UNCONFIRMED_REVIEW_REQUIRED')


def collect(source, repo):
    require(source in PILOT, 'UNSUPPORTED_COLLECTOR')
    # Existing entrypoints perform their own source approval/validation and S3 writes.
    result = subprocess.run([sys.executable, '-m', PILOT[source], 'collect', '--dataset', source],
                            cwd=repo, check=False, shell=False, timeout=1800,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    require(result.returncode == 0, 'COLLECTOR_EXIT_FAILED')


def live_preflight(config, policy, baseline, current, checkpoints, registry, raw, target, audit, *, now):
    plan, ready = eligible(config, policy, baseline, current, checkpoints, now)
    require(ready, 'MONTHLY_PILOT_NOT_READY')
    for source, task in schedule.PILOT.items():
        cp = checkpoints['tasks'][task]
        require(bind.bind_one(task, cp['candidate_manifest_key'], current, registry, raw, target, audit) == cp,
                'LIVE_CHECKPOINT_BINDING_CHANGED')
    return plan


def execute(config, policy, baseline, current, checkpoints, registry, raw, target, audit, *, repo,
            now, worker=collect, observer=planner.observe, preflight=live_preflight, clock=None):
    # Only live, freshly verified raw state may authorize collection. The CLI
    # obtains this snapshot directly before calling execute.
    preflight(config, policy, baseline, current, checkpoints, registry, raw, target, audit, now=now)
    actual = clock() if clock is not None else now
    _, ready = eligible(config, policy, baseline, current, checkpoints, actual)
    require(ready and slot_prefix(actual) == slot_prefix(now), 'MONTHLY_WINDOW_CHANGED')
    prefix = slot_prefix(actual)
    claim_key = f'{prefix}/collection_claim.json'
    result_key = f'{prefix}/collection_result.json'
    claim = {'version': 1, 'scope': 'MONTHLY_PILOT_COLLECTION_CLAIM', 'claim_id': uuid4().hex,
             'month': actual.astimezone(schedule.KST).strftime('%Y-%m'),
             'created_at': actual.isoformat(), 'schedule_sha256': planner.digest(policy),
             'baseline_sha256': planner.digest(baseline), 'observation_sha256': planner.digest(current),
             'checkpoint_sha256': planner.digest(checkpoints), 'sources': sorted(PILOT),
             'service_eligible': False}
    # Never delete the claim automatically; crash or failure consumes this slot.
    put_once(target, claim_key, claim)
    rows = {}
    for source in sorted(PILOT):
        try:
            worker(source, repo)
            rows[source] = {'status': 'COLLECTOR_EXIT_SUCCESS_NOT_YET_VERIFIED'}
        except Exception as exc:
            rows[source] = {'status': 'FAILED', 'reason': audit.safe_error(exc)}
    latest = None
    verification_error = None
    try:
        latest = observer(config, registry, raw, audit, now=(clock() if clock else actual).isoformat())
        planner.validate_observation(config, latest)
        for source in sorted(PILOT):
            before, after = current['sources'][source], latest['sources'][source]
            if rows[source]['status'] == 'FAILED':
                continue
            new_keys = {k for keys in after['snapshots'].values() for k in keys} - {k for keys in before['snapshots'].values() for k in keys}
            require(after['status'] == 'OBSERVED' and set(before['snapshots']) <= set(after['snapshots'])
                    and len(new_keys) == 1, 'NEW_RAW_MANIFEST_NOT_VERIFIED')
            # Collection success is not synonymous with changed content.
            fp, key = batch.select_latest(after, registry[source]['domain'], source)
            require(key in new_keys, 'NEW_RAW_NOT_LATEST')
            manifest = audit.read_manifest(raw, key)
            require(manifest.get('mode') == 'collect' and manifest.get('dataset_id') == source
                    and manifest.get('status') == 'RAW_STORED'
                    and planner.fingerprint(manifest['files']) == fp, 'COLLECTED_RAW_IDENTITY_MISMATCH')
            old_fp, _ = batch.select_latest(before, registry[source]['domain'], source)
            rows[source] = {'status': 'RAW_VERIFIED_CHANGED' if fp != old_fp else 'RAW_VERIFIED_UNCHANGED',
                            'raw_manifest_key': key, 'fingerprint': fp}
    except Exception as exc:
        verification_error = audit.safe_error(exc)
    success = verification_error is None and all(r['status'].startswith('RAW_VERIFIED_') for r in rows.values())
    result = {'version': 1, 'scope': 'MONTHLY_PILOT_COLLECTION_RESULT', 'claim_key': claim_key,
              'claim_sha256': planner.digest(claim), 'results': rows,
              'status': 'COLLECTION_VERIFIED' if success else 'REVIEW_REQUIRED',
              'verification_error': verification_error, 'observation_sha256': planner.digest(latest) if latest else None,
              'glue_invocations': 0, 'rds_written': False, 'service_eligible': False}
    put_once(target, result_key, result)
    return result, latest


# The reviewed-source batch is separate from the existing two-source pilot.
# No provider collection or ETL is implied by the inventory alone.
REVIEWED_COLLECTORS = {
    **{n: ('data.pipelines.run_raw_pipeline', 'collect') for n in
       ('brokerage_laws', 'legal_conversion_articles')},
    **{n: ('data.pipelines.run_snapshot_collectors', 'collect') for n in
       ('rental_laws', 'culture_artgallery', 'culture_hall', 'culture_library',
        'culture_museum', 'culture_performingplace', 'rtms_Apt', 'rtms_RH',
        'rtms_SH', 'rtms_Offi')},
    **{n: ('data.pipelines.run_file_downloads', 'file_download') for n in
       ('crime_stats', 'bus_stops', 'stores_package', 'medical_package', 'legal_dong_codes')},
}


SCHEDULED_COLLECTORS = {**REVIEWED_COLLECTORS, **{n: (module, 'collect') for n, module in PILOT.items()}}


def reviewed_plan(config, policy, current, registry, now, *, selected=None, allow_large=False, include_direct=False):
    day, cutoff = schedule.validate(config, policy)
    planner.validate_observation(config, current)
    require(now.utcoffset() is not None, 'TIMEZONE_REQUIRED')
    when = now.astimezone(schedule.KST)
    window = when.day == day and when.time() >= cutoff
    adapters = SCHEDULED_COLLECTORS if include_direct else REVIEWED_COLLECTORS
    names = sorted(adapters if selected is None else selected)
    require(bool(names) and len(names) == len(set(names)) and set(names) <= set(adapters)
            and set(names) <= set(policy['sources']), 'UNSUPPORTED_REVIEWED_SOURCE')
    rows = {}
    for name in names:
        src = registry.get(name, {})
        obs = current['sources'][name]
        status = 'READY_FOR_REVIEWED_COLLECTION'
        if src.get('storage_policy') != 'allowed' or not isinstance(src.get('approval_ref'), str) or not src['approval_ref'].strip():
            status = 'SOURCE_STORAGE_REVIEW_REQUIRED'
        elif obs['status'] not in {'OBSERVED', 'RAW_MISSING'}:
            status = 'RAW_OBSERVATION_REVIEW_REQUIRED'
        elif src.get('large') and not allow_large:
            status = 'LARGE_DOWNLOAD_REVIEW_REQUIRED'
        elif obs['status'] == 'OBSERVED':
            try:
                stamps = [datetime.strptime(batch.raw_stamp(k, src['domain'], name), '%Y%m%dT%H%M%SZ')
                          .replace(tzinfo=timezone.utc).astimezone(schedule.KST)
                          for keys in obs['snapshots'].values() for k in keys]
                if any(t > when for t in stamps):
                    status = 'RAW_OBSERVATION_REVIEW_REQUIRED'
                elif any(t.strftime('%Y-%m') == when.strftime('%Y-%m') for t in stamps):
                    status = 'MONTHLY_SNAPSHOT_ALREADY_OBSERVED'
            except (ValueError, KeyError, TypeError):
                status = 'RAW_OBSERVATION_REVIEW_REQUIRED'
        if status == 'READY_FOR_REVIEWED_COLLECTION' and not window:
            status = 'OUTSIDE_MONTHLY_WINDOW'
        rows[name] = {'status': status, 'observation_status': obs['status'],
                      'collector': adapters[name][0], 'large': bool(src.get('large'))}
    return {'scope': 'REVIEWED_SOURCE_COLLECTION_NOT_ETL_OR_SERVICE_RELEASE',
            'month': when.strftime('%Y-%m'), 'sources': rows,
            'ready_sources': [n for n,r in rows.items() if r['status'] == 'READY_FOR_REVIEWED_COLLECTION'],
            'manual_only_sources': sorted(set(policy['sources']) - set(REVIEWED_COLLECTORS) - set(PILOT)),
            'glue_invocations': 0, 'rds_written': False, 's3_written': False, 'service_eligible': False}


def collect_reviewed_source(source, repo, *, allow_large=False):
    require(source in SCHEDULED_COLLECTORS, 'UNSUPPORTED_REVIEWED_SOURCE')
    module, mode = SCHEDULED_COLLECTORS[source]
    with tempfile.TemporaryDirectory(prefix='eh-reviewed-collect-') as folder:
        command = [sys.executable, '-m', module, 'collect', '--dataset', source]
        if mode == 'file_download':
            command += ['--report', str(Path(folder) / 'report.json')]
            if allow_large:
                command.append('--allow-large')
        # A timed-out subprocess may have written raw data; do not retry automatically.
        outcome = subprocess.run(command, cwd=repo, check=False, shell=False, timeout=3700,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        require(outcome.returncode == 0, 'COLLECTOR_EXIT_FAILED')


def execute_reviewed(config, policy, registry, raw, target, audit, *, repo, clock,
                     reviewer, review_ref, selected=None, allow_large=False,
                     observer=planner.observe, collector=collect_reviewed_source, include_direct=False):
    require(isinstance(reviewer, str) and 0 < len(reviewer.strip()) <= 100 and
            isinstance(review_ref, str) and 0 < len(review_ref.strip()) <= 500,
            'EXPLICIT_MONTHLY_SOURCE_REVIEW_REQUIRED')
    now = clock()
    day, cutoff = schedule.validate(config, policy)
    require(now.utcoffset() is not None, 'TIMEZONE_REQUIRED')
    when = now.astimezone(schedule.KST)
    require(when.day == day and when.time() >= cutoff, 'OUTSIDE_MONTHLY_WINDOW')
    before = observer(config, registry, raw, audit, now=now.isoformat())
    actual = clock()
    require(slot_prefix(actual) == slot_prefix(now), 'MONTHLY_WINDOW_CHANGED')
    plan = reviewed_plan(config, policy, before, registry, actual, selected=selected, allow_large=allow_large, include_direct=include_direct)
    ready = plan['ready_sources']
    if not ready:
        return dict(plan, status='NO_REVIEWED_SOURCES_READY'), before
    prefix = slot_prefix(actual)
    claim_key = prefix + '/review_collection_claim.json'
    claim = {'version': 1, 'scope': 'MONTHLY_REVIEWED_SOURCE_CLAIM', 'month': plan['month'],
             'created_at': actual.isoformat(), 'schedule_sha256': planner.digest(policy),
             'observation_sha256': planner.digest(before), 'sources': ready,
             'reviewer': reviewer.strip(), 'review_ref': review_ref.strip(),
             'allow_large': allow_large, 'service_eligible': False}
    if include_direct and set(ready) & set(PILOT):
        # Reserve the legacy pilot slot too: the old CLI cannot race the new direct collection.
        require(target._head(claim_key) is None, 'MONTHLY_SLOT_ALREADY_CLAIMED_OR_CONFLICT')
        put_once(target, prefix + '/collection_claim.json', {
            'version': 1, 'scope': 'DIRECT_COLLECTION_RESERVED_BY_REVIEWED_BATCH',
            'month': plan['month'], 'review_claim_sha256': planner.digest(claim),
            'service_eligible': False})
    put_once(target, claim_key, claim)
    outcomes = {}
    for name in ready:
        try:
            require(slot_prefix(clock()) == prefix, 'MONTHLY_WINDOW_CHANGED')
            collector(name, repo, allow_large=allow_large)
            outcomes[name] = {'status': 'COLLECTOR_EXIT_SUCCESS_NOT_YET_VERIFIED'}
        except Exception as exc:
            outcomes[name] = {'status': 'FAILED_REVIEW_REQUIRED', 'reason': audit.safe_error(exc)}
    after = None
    error = None
    try:
        after = observer(config, registry, raw, audit, now=clock().isoformat())
        planner.validate_observation(config, after)
        for name in ready:
            if outcomes[name]['status'] != 'COLLECTOR_EXIT_SUCCESS_NOT_YET_VERIFIED':
                continue
            try:
                old, new = before['sources'][name]['snapshots'], after['sources'][name]['snapshots']
                require(after['sources'][name]['status'] == 'OBSERVED' and
                        all(set(keys) <= set(new.get(fp, [])) for fp, keys in old.items()),
                        'RAW_HISTORY_CHANGED')
                old_keys = {k for keys in old.values() for k in keys}
                new_keys = {k for keys in new.values() for k in keys} - old_keys
                require(len(new_keys) == 1, 'NEW_RAW_MANIFEST_NOT_VERIFIED')
                fp, key = batch.select_latest(after['sources'][name], registry[name]['domain'], name)
                require(key in new_keys, 'NEW_RAW_NOT_LATEST')
                stamp = datetime.strptime(batch.raw_stamp(key, registry[name]['domain'], name), '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
                require(slot_prefix(stamp) == prefix and actual.replace(microsecond=0) <= stamp <= clock(), 'NEW_RAW_OUTSIDE_COLLECTION_SLOT')
                manifest = audit.read_manifest(raw, key)
                require(manifest.get('dataset_id') == name and manifest.get('run_id') == key.split('/')[-2]
                        and manifest.get('status') == 'RAW_STORED' and manifest.get('service_eligible') is False
                        and manifest.get('mode') == SCHEDULED_COLLECTORS[name][1]
                        and manifest.get('storage_approval_ref') == registry[name]['approval_ref']
                        and planner.fingerprint(manifest['files']) == fp, 'COLLECTED_RAW_IDENTITY_MISMATCH')
                previous_fp = batch.select_latest(before['sources'][name], registry[name]['domain'], name)[0] if old else None
                status = ('RAW_INITIAL_SNAPSHOT_VERIFIED_REVIEW_REQUIRED' if previous_fp is None else
                          'RAW_VERIFIED_UNCHANGED' if previous_fp == fp else 'RAW_VERIFIED_CHANGED')
                outcomes[name] = {'status': status, 'raw_manifest_key': key, 'fingerprint': fp}
            except Exception as exc:
                outcomes[name] = {'status': 'FAILED_REVIEW_REQUIRED', 'reason': audit.safe_error(exc)}
    except Exception as exc:
        error = audit.safe_error(exc)
    success = error is None and all(r['status'].startswith(('RAW_INITIAL_', 'RAW_VERIFIED_')) for r in outcomes.values())
    result = dict(plan, status='REVIEWED_COLLECTION_VERIFIED_PENDING_ETL' if success else 'REVIEWED_COLLECTION_REVIEW_REQUIRED',
                  claim_key=claim_key, claim_sha256=planner.digest(claim), results=outcomes,
                  observation_sha256=planner.digest(after) if after else None, verification_error=error,
                  s3_written=True)
    put_once(target, prefix + '/review_collection_result.json', result)
    return result, after


def main(argv=None):
    from data.common.manifest import read_json, write_json_atomic, new_run_id, now_kst
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-root', type=Path, default=planner.DATA)
    for name in ('baseline', 'current', 'checkpoints'):
        p.add_argument('--' + name, type=Path, required=True)
    p.add_argument('--execute-collection', action='store_true')
    args = p.parse_args(argv)
    root = args.data_root.resolve()
    config = read_json(root / 'configs/update_dependencies.json')
    policy = read_json(root / 'configs/update_schedule.json')
    baseline, current, checkpoints = map(read_json, (args.baseline, args.current, args.checkpoints))
    clock = lambda: datetime.now(schedule.KST)
    plan, ready = eligible(config, policy, baseline, current, checkpoints, clock())
    print('MONTHLY PILOT READY:', ready)
    print('NEXT MONTHLY WINDOW:', plan['next_monthly_window'])
    if not args.execute_collection or not ready:
        print('COLLECTORS EXECUTED: 0\nS3 WRITES: 0\nGLUE INVOCATIONS: 0\nRDS WRITES: 0')
        return 0 if not args.execute_collection else 1
    from dotenv import load_dotenv
    from data.pipelines import run_local_backfill as local, run_processed_etl as etl, audit_raw_backfill as audit
    load_dotenv(root.parent / '.env', override=False)
    try:
        raw = local.storage_client()
        target = etl.processed_client(raw)
        registry = local.registry()
        live = planner.observe(config, registry, raw, audit, now=now_kst())
        folder = root / 'storage/.runs/monthly_collection' / new_run_id()
        folder.mkdir(parents=True, exist_ok=False)
        write_json_atomic(folder / 'pre_collection_observation.json', live)
        result, latest = execute(config, policy, baseline, live, checkpoints, registry, raw, target, audit,
                                 repo=root.parent, now=clock(), clock=clock)
        if latest is not None:
            write_json_atomic(folder / 'post_collection_observation.json', latest)
        print('REPORT:', write_json_atomic(folder / 'collection_result.json', result))
        print('STATUS:', result['status'])
        print('GLUE INVOCATIONS: 0\nRDS WRITES: 0')
        return int(result['status'] != 'COLLECTION_VERIFIED')
    except Exception as exc:
        print('COLLECTION BLOCKED OR FAILED:', audit.safe_error(exc))
        print('CHECK SHARED MONTHLY CLAIM BEFORE MANUAL RECOVERY')
        print('GLUE INVOCATIONS: 0\nRDS WRITES: 0')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
