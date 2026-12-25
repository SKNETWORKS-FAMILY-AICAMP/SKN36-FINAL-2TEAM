"""Bind existing processed candidates to exact verified raw snapshots (read only).

A candidate checkpoint is not a service release or an observation watermark.
Only the two existing direct, single-file adapters are supported here.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re

from data.pipelines.plan_update_batch import (
    DATA, digest, fingerprint, graph, require, validate_observation,
)

SPECS = {
    'base_rate_history': ('finance', 'bok_base_rate', 'bok_base_rate.csv',
                          ('base_rate_history.parquet',)),
    'public_rental_notices': ('policy', 'public_rental_notices', 'public_rental_notices.json',
                              ('public_rental_notices.parquet', 'public_rental_supplies.parquet')),
}
RUN = r'\d{8}T\d{6}Z_[0-9a-f]{32}'


def bind_one(task, key, observation, registry, raw, target, audit):
    domain, source, filename, outputs = SPECS[task]
    prefix = f'processed/candidates/{domain}/{task}'
    require(re.fullmatch(re.escape(prefix) + f'/runs/{RUN}/manifest.json', key),
            'CANDIDATE_KEY_INVALID')
    run = key.split('/')[-2]
    m = audit.read_manifest(target, key)
    require(m.get('dataset_id') == task and m.get('domain') == domain
            and m.get('run_id') == run and m.get('status') == 'PROCESSED_CANDIDATE'
            and m.get('service_eligible') is False, 'CANDIDATE_ID_OR_STATUS_INVALID')
    require(m.get('validation', {}).get('status') in {'PASS', 'PASS_WITH_WARNINGS', 'PENDING_APPROVAL'},
            'CANDIDATE_VALIDATION_BLOCKED')
    files = m['files']
    require(len(files) == len(outputs) and {Path(f['key']).name for f in files} == set(outputs),
            'CANDIDATE_OUTPUT_SET_MISMATCH')
    for ref in files:
        audit.check_ref(target, ref, prefix, run)

    row = registry.get(source, {})
    approval = row.get('approval_ref')
    require(row.get('domain') == domain and row.get('storage_policy') == 'allowed'
            and isinstance(approval, str) and bool(approval.strip()), 'SOURCE_STORAGE_REVIEW_REQUIRED')
    require(m.get('storage_approval_refs', {}).get(source) == approval,
            'CANDIDATE_SOURCE_APPROVAL_CHANGED')
    sources = m.get('sources')
    require(isinstance(sources, list) and len(sources) == 1 and sources[0].get('dataset_id') == source,
            'EXACT_SOURCE_BINDING_MISSING')
    src = sources[0]
    raw_key = src['manifest_key']
    raw_prefix = f'raw/{domain}/{source}'
    require(re.fullmatch(re.escape(raw_prefix) + f'/runs/{RUN}/manifest.json', raw_key),
            'RAW_MANIFEST_KEY_INVALID')
    audited = audit.audit_run(raw, raw_prefix, source, raw_key, set())
    require(audited.get('status') == 'VERIFIED', 'RAW_AUDIT_FAILED')
    rm = audit.read_manifest(raw, raw_key)
    require(rm.get('dataset_id') == source and rm.get('run_id') == raw_key.split('/')[-2]
            and rm.get('status') == 'RAW_STORED' and rm.get('service_eligible') is False,
            'RAW_MANIFEST_MISMATCH')
    require((rm.get('storage_approval_ref') or rm.get('storage_approval_refs', {}).get(source)) == approval,
            'RAW_STORAGE_APPROVAL_CHANGED')
    refs = rm['files']
    expected = {k: src[k] for k in ('key', 'sha256', 'bytes')}
    # Local backfill adds source_path; compare immutable object identity only.
    require(isinstance(refs, list) and len(refs) == 1
            and isinstance(refs[0], dict)
            and {k: refs[0].get(k) for k in ('key', 'sha256', 'bytes')} == expected
            and Path(expected['key']).name == filename, 'RAW_FILE_SET_MISMATCH')
    audit.check_ref(raw, expected, raw_prefix, rm['run_id'])
    fp = fingerprint(refs)
    observed = observation['sources'][source]
    require(observed['status'] == 'OBSERVED' and raw_key in observed['snapshots'].get(fp, []),
            'SOURCE_NOT_IN_OBSERVATION')
    return {'status': 'CANDIDATE_CHECKPOINT_BOUND', 'task': task,
            'candidate_manifest_key': key, 'candidate_document_digest': digest(m),
            'candidate_files': files, 'source_id': source, 'raw_manifest_key': raw_key,
            'raw_document_digest': digest(rm), 'source_fingerprint': fp,
            'scope': 'EXACT_EXISTING_CANDIDATE_NOT_SERVICE_RELEASE',
            'service_eligible': False}


def build(config, observation, keys, registry, raw, target, audit):
    validate_observation(config, observation)
    _, order = graph(config)
    rows = {}
    for task in order:
        if task not in SPECS:
            rows[task] = {'status': 'ADAPTER_OR_DEPENDENCY_BINDING_REQUIRED'}
            continue
        domain, source, _, _ = SPECS[task]
        require(config['tasks'][task] == [f'raw:{source}'], 'DIRECT_ADAPTER_GRAPH_CHANGED')
        matching = [k for k in keys if k.startswith(f'processed/candidates/{domain}/{task}/runs/')]
        if len(matching) != 1:
            rows[task] = {'status': 'CANDIDATE_NOT_UNIQUE'}
            continue
        try:
            rows[task] = bind_one(task, matching[0], observation, registry, raw, target, audit)
        except Exception as exc:
            rows[task] = {'status': 'CHECKPOINT_BLOCKED', 'reason': audit.safe_error(exc)}
    return {'version': 1, 'scope': 'CANDIDATE_CHECKPOINTS_NOT_APPLIED_SERVICE_STATE',
            'graph_sha256': digest(config), 'observation_sha256': digest(observation),
            'tasks': rows, 'bound_tasks': [t for t in order if rows[t]['status'] == 'CANDIDATE_CHECKPOINT_BOUND'],
            'glue_invocations': 0, 'rds_written': False, 's3_written': False, 'service_eligible': False}


def main(argv=None):
    from dotenv import load_dotenv
    from data.common.manifest import read_json, write_json_atomic, new_run_id, now_kst
    from data.pipelines import run_local_backfill as local, run_processed_etl as etl, audit_raw_backfill as audit
    from data.pipelines.run_handling_integration import candidate_keys
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-root', type=Path, default=DATA)
    p.add_argument('--observation', type=Path, required=True)
    a = p.parse_args(argv)
    root = a.data_root.resolve()
    config = read_json(root / 'configs/update_dependencies.json')
    obs = read_json(a.observation)
    validate_observation(config, obs)
    keys = candidate_keys(root)
    load_dotenv(root.parent / '.env', override=False)
    raw = local.storage_client()
    target = etl.processed_client(raw)
    result = build(config, obs, keys, local.registry(), raw, target, audit)
    result['created_at'] = now_kst()
    out = root / 'storage/.runs/update_checkpoints' / new_run_id()
    out.mkdir(parents=True, exist_ok=False)
    for task, row in result['tasks'].items():
        print(f"{task} | {row['status']} | {row.get('reason', '')}")
    print('BOUND TASKS:', len(result['bound_tasks']))
    print('REPORT:', write_json_atomic(out / 'candidate_checkpoints.json', result))
    print('GLUE INVOCATIONS: 0\nRDS WRITES: 0\nS3 WRITES: 0')
    return int(len(result['bound_tasks']) != len(SPECS))


if __name__ == '__main__':
    raise SystemExit(main())
