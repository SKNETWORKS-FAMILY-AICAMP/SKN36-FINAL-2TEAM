"""Plan collection review windows for #124. Offline only; never starts collectors or Glue."""
from __future__ import annotations

import argparse
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
import re

from data.pipelines import plan_update_batch as planner, run_update_batch as batch

KST = timezone(timedelta(hours=9), 'KST')
PILOT = {'bok_base_rate': 'base_rate_history', 'public_rental_notices': 'public_rental_notices'}
SCOPE = 'PROPOSED_COLLECTION_REVIEW_SCHEDULE_NOT_PROVIDER_PUBLICATION_OR_DEPLOYMENT'
CADENCES = {'monthly'}


def require(ok, code):
    if not ok:
        raise ValueError(code)


def validate(graph_config, schedule):
    names, _ = planner.graph(graph_config)
    require(schedule.get('version') == 1 and schedule.get('scope') == SCOPE
            and schedule.get('timezone') == 'Asia/Seoul', 'INVALID_SCHEDULE_SCOPE')
    day = schedule.get('monthly_day')
    require(type(day) is int and 1 <= day <= 28, 'INVALID_MONTHLY_DAY')
    hour = schedule.get('monthly_time')
    require(isinstance(hour, str) and re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', hour), 'INVALID_SCHEDULE_TIME')
    rows = schedule.get('sources')
    require(isinstance(rows, dict) and set(rows) == set(names), 'SCHEDULE_GRAPH_SCOPE_MISMATCH')
    for name, row in rows.items():
        require(isinstance(row, dict) and set(row) == {'mode', 'review_cadence'}
                and row['review_cadence'] in CADENCES, 'INVALID_SOURCE_SCHEDULE')
        if name in PILOT:
            require(row['mode'] == 'pilot_plan_only' and row['review_cadence'] == 'monthly'
                    and graph_config['tasks'].get(PILOT[name]) == [f'raw:{name}'], 'PILOT_ADAPTER_SCOPE_CHANGED')
        else:
            require(row['mode'] == 'manual_review', 'UNSUPPORTED_AUTOMATIC_SOURCE')
    return day, time.fromisoformat(hour)


def build(graph_config, schedule, baseline, current, checkpoints, *, as_of):
    day, cutoff = validate(graph_config, schedule)
    require(isinstance(as_of, datetime) and as_of.utcoffset() is not None, 'TIMEZONE_REQUIRED')
    now = as_of.astimezone(KST)
    plan = batch.build(graph_config, baseline, current, checkpoints)
    monthly_window = datetime.combine(now.date().replace(day=day), cutoff, KST)
    next_month = (monthly_window.replace(day=28) + timedelta(days=4)).replace(day=day)
    next_window = monthly_window if now < monthly_window else next_month
    # Only the scheduled calendar day is eligible; no automatic catch-up.
    window_open = now.date() == monthly_window.date() and now >= monthly_window
    rows = {}
    for name, row in sorted(schedule['sources'].items()):
        obs = current['sources'][name]
        result = {**row, 'observation_status': obs['status'], 'source_id': name, 'status': 'MANUAL_REVIEW_ONLY'}
        if name in PILOT:
            task = PILOT[name]
            task_row = plan['tasks'][task]
            result.update(task=task, task_status=task_row['status'], next_window=next_window.isoformat())
            if task_row['status'] != 'UNCHANGED':
                result.update(status='BLOCKED_PENDING_INPUT_REVIEW', reason=task_row.get('reason', task_row['status']))
            elif not window_open:
                result.update(status='OUTSIDE_MONTHLY_WINDOW')
            else:
                # A window is not proof that a collection has not already occurred.
                # No run is authorized until live checks and a durable slot receipt exist.
                result.update(status='PILOT_WINDOW_OPEN_REVIEW_REQUIRED', slot=f'{name}:{monthly_window:%Y-%m}')
        rows[name] = result
    proposed = [name for name, row in rows.items() if row['status'] == 'PILOT_WINDOW_OPEN_REVIEW_REQUIRED']
    return {'version': 1, 'scope': 'OFFLINE_COLLECTION_SCHEDULE_PLAN_ONLY', 'as_of': now.isoformat(),
            'graph_sha256': planner.digest(graph_config), 'schedule_sha256': planner.digest(schedule),
            'baseline_sha256': planner.digest(baseline), 'current_sha256': planner.digest(current),
            'checkpoint_sha256': planner.digest(checkpoints), 'sources': rows,
            'proposed_sources': proposed, 'proposed_collection_batches': int(bool(proposed)),
            'next_monthly_window': next_window.isoformat(), 'execution_ready': False,
            'collection_slot_receipts_verified': False, 'scheduler_deployed': False,
            'collectors_executed': 0, 'glue_invocations': 0, 's3_written': False,
            'rds_written': False, 'service_eligible': False}


def main(argv=None):
    from data.common.manifest import read_json, write_json_atomic, new_run_id
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-root', type=Path, default=planner.DATA)
    for name in ('baseline', 'current', 'checkpoints'):
        p.add_argument('--' + name, type=Path, required=True)
    p.add_argument('--as-of', help='ISO 8601 with timezone; optional simulation only')
    args = p.parse_args(argv)
    root = args.data_root.resolve()
    try:
        now = datetime.fromisoformat(args.as_of) if args.as_of else datetime.now(KST)
        config = read_json(root / 'configs/update_dependencies.json')
        schedule = read_json(root / 'configs/update_schedule.json')
        result = build(config, schedule, read_json(args.baseline), read_json(args.current), read_json(args.checkpoints), as_of=now)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        p.exit(1, f'SCHEDULE PLAN FAILED: {type(exc).__name__}\n')
    folder = root / 'storage/.runs/collection_schedule' / new_run_id()
    folder.mkdir(parents=True, exist_ok=False)
    for name, row in result['sources'].items():
        print(f"{name} | {row['review_cadence']} | {row['status']}")
    print('PILOT SOURCES:', sum(name in PILOT for name in result['sources']))
    print('MANUAL REVIEW SOURCES:', sum(row['mode'] == 'manual_review' for row in result['sources'].values()))
    print('PROPOSED SOURCES:', result['proposed_sources'])
    print('PROPOSED COLLECTION BATCHES:', result['proposed_collection_batches'])
    print('NEXT MONTHLY WINDOW:', result['next_monthly_window'])
    print('EXECUTION READY: False\nCOLLECTORS EXECUTED: 0\nGLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0')
    print('REPORT:', write_json_atomic(folder / 'schedule_plan.json', result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
