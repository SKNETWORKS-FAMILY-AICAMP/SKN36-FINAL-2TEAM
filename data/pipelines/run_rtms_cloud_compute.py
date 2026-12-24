"""Prepare RTMS in a fresh code workspace using approved immutable S3 references.

Read-only AWS access. No collection, Glue submission, candidate publication,
regional assembly, checkpoint promotion or DB writes. The caller retains the
workspace and receipt for independent review; do not run in a disposable job.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

from data.pipelines import plan_update_batch as planner
from data.pipelines import run_update_batch as batch
from data.pipelines import run_rtms_source_replay as replay
from data.pipelines import rtms_cloud_references as refs

CHAIN = ('rent_parcel_link', 'regional_rent', 'admin_dong_rent_stats')
SCOPE = 'RTMS_CLOUD_REFERENCE_COMPUTE_NOT_SERVICE_RELEASE'
require = planner.require


def prior_selection(receipt, current):
    """Require the previously reviewed source-selection receipt, not a raw watermark."""
    require(receipt.get('status') == 'SOURCE_BOUND_PREPROCESS_PREVIEW'
            and receipt.get('service_eligible') is False
            and receipt.get('fresh_source_binding_verified') is True,
            'PRIOR_REPLAY_RECEIPT_REQUIRED')
    selected = receipt['source_selection']
    identities(selected, current)
    require(selected['status'] == 'SOURCE_WINDOW_VERIFIED', 'PRIOR_SELECTION_NOT_VERIFIED')
    return selected


def identities(selection, current):
    months = selection['months']
    require(isinstance(months, list) and len(months) == 12 and months == replay.months(months[-1])
            and selection['partitions'] == len(selection['selected']) == 48,
            'INVALID_RTMS_SELECTION_WINDOW')
    result = {}
    for row in selection['selected']:
        key = (row['month'], row['source'])
        require(key[0] in months and key[1] in replay.SOURCES and key not in result,
                'INVALID_RTMS_SELECTION_PARTITION')
        observation = current['sources'][key[1]]
        require(observation['status'] == 'OBSERVED' and row['manifest_key'] in
                observation['snapshots'].get(row['fingerprint'], []), 'PRIOR_OR_CURRENT_SOURCE_NOT_OBSERVED')
        ref = row['ref']
        require(re.fullmatch(r'[0-9a-f]{64}', ref['sha256']) and type(ref['bytes']) is int
                and ref['bytes'] > 0 and set(row['counts']) == replay.DISTRICTS
                and all(type(v) is int and v >= 0 for v in row['counts'].values()), 'INVALID_RTMS_PARTITION_CONTENT')
        result[key] = (ref['sha256'], ref['bytes'], row['counts'])
    require(set(result) == {(m, s) for m in months for s in replay.SOURCES}, 'INCOMPLETE_RTMS_SELECTION')
    return result


def compute_scope(config, baseline, current, plan):
    """Do not use a stale pinned reference if a non-RTMS compute dependency changed."""
    graph = config['tasks']
    nodes, pending = set(CHAIN), list(CHAIN)
    while pending:
        for dep in graph[pending.pop()]:
            if not dep.startswith('raw:') and dep not in nodes:
                nodes.add(dep)
                pending.append(dep)
    impact = planner.plan(config, baseline, current)
    other = {d[4:] for t in nodes for d in graph[t] if d.startswith('raw:')} - set(replay.SOURCES)
    require(not (other & set(impact['changed_sources']))
            and not ((nodes - set(CHAIN)) & set(plan['affected_tasks'])),
            'OTHER_COMPUTE_DEPENDENCY_CHANGED_REVIEW_REQUIRED')
    require(all(plan['tasks'][t]['status'] == 'ADAPTER_REQUIRED' for t in CHAIN),
            'RTMS_NATIVE_CHAIN_NOT_SELECTED')


def load_reference(target, audit, sha):
    require(isinstance(sha, str) and refs.SHA.fullmatch(sha), 'REFERENCE_SHA_REQUIRED')
    key = f'{refs.PREFIX}/manifests/{sha}.json'
    doc = audit.read_manifest(target, key)
    require(refs.digest(doc) == sha and doc.get('version') == 1
            and doc.get('scope') == refs.SCOPE and doc.get('service_eligible') is False,
            'REFERENCE_MANIFEST_MISMATCH')
    inventory = refs.validate(doc['inventory'])
    require(doc['inventory_sha256'] == refs.digest(inventory), 'REFERENCE_INVENTORY_MISMATCH')
    review = doc['storage_review']
    require(all(isinstance(review.get(k), str) and review[k].strip() for k in ('reviewed_by', 'review_ref')),
            'REFERENCE_REVIEW_MISSING')
    return doc


def ensure_fresh(root):
    require(root == planner.DATA and root.resolve() == root, 'FRESH_CODE_ROOT_REQUIRED')
    for name in ('storage/raw', 'storage/interim', 'storage/processed/.staging',
                 'storage/.runs/rtms_source_replay', 'storage/.runs/rtms_enriched',
                 *(f'validation/{d}/handling/runs' for d in ('rent_parcel_link', 'regional_rent', 'admin_dong_rent'))):
        path = root / name
        require(not path.exists() and not path.is_symlink(), 'FRESH_WORKSPACE_REQUIRED')


def run(root, config, baseline, current, checkpoints, prior, end_month, registry, raw, target, audit,
        *, reference_sha, execute=False, reviewer='', review_ref='', save,
        new_id=None, restore=None, replay_run=None, enrich_run=None, native_run=None):
    """Verify selection first; restore and process only different complete partitions."""
    plan = batch.build(config, baseline, current, checkpoints)
    old = prior_selection(prior, current)
    choice = replay.select(config, baseline, current)
    require(choice['status'] != 'BLOCKED', 'RTMS_RAW_BLOCKED')
    receipt = {'version': 1, 'scope': SCOPE, 'status': 'RUNNING', 'stages': {},
               'plan_sha256': planner.digest(plan), 'prior_receipt_sha256': planner.digest(prior),
               'reference_sha256': reference_sha, 'service_eligible': False,
               's3_written': False, 'rds_written': False, 'glue_invocations': 0,
               'checkpoint_advanced': False, 'regional_assembly_completed': False,
               'processors_executed': False}
    def stage(name, result):
        receipt['stages'][name] = result
        save(receipt)
        print('STAGE:', name, flush=True)
    try:
        doc = load_reference(target, audit, reference_sha)
        stage('reference_manifest', {'inventory_sha256': doc['inventory_sha256'],
                                     'files': len(doc['inventory']['files'])})
        def recheck():
            return replay.verify_selection(choice, baseline, current, registry, raw, audit, replay.months(end_month))
        selection = recheck()
        stage('source_selection', selection)
        require(selection['status'] in ('SOURCE_WINDOW_VERIFIED', 'NO_SELECTED_PARTITION_CHANGE'),
                'RTMS_SOURCE_WINDOW_BLOCKED')
        changed = identities(selection, current) != identities(old, current)
        if not changed:
            receipt['status'] = 'NO_NEW_SELECTED_PARTITION_CONTENT'
        else:
            require(selection['status'] == 'SOURCE_WINDOW_VERIFIED', 'UNAPPLIED_WINDOW_REVIEW_REQUIRED')
            compute_scope(config, baseline, current, plan)
            receipt['status'] = 'RTMS_CLOUD_COMPUTE_REVIEW_REQUIRED'
            if execute:
                require(isinstance(reviewer, str) and 0 < len(reviewer.strip()) <= 100
                        and isinstance(review_ref, str) and 0 < len(review_ref.strip()) <= 500,
                        'COMPUTE_INPUT_REVIEW_REQUIRED')
                ensure_fresh(root)
                if new_id is None:
                    from data.common.manifest import new_run_id as new_id
                if restore is None:
                    restore = refs.restore
                if replay_run is None:
                    replay_run = replay.execute
                if enrich_run is None:
                    from data.pipelines.prepare_rtms_enriched_interim import execute as enrich_run
                if native_run is None:
                    from data.pipelines.run_rtms_local_chain import execute_native as native_run
                p = restore(target, doc, root, expected_sha=reference_sha)
                require(p == doc['inventory']['parameters'], 'RESTORED_PARAMETERS_MISMATCH')
                stage('reference_restore', {'status': 'PASS', 'parameters': p})
                receipt['processors_executed'] = True
                rid = new_id()
                preview = replay_run(root, root/'storage/.runs/rtms_source_replay'/rid, selection, raw, recheck=recheck)
                require(preview['status'] == 'SOURCE_BOUND_PREPROCESS_PREVIEW' and preview['source_selection'] == selection,
                        'REPLAY_RESULT_MISMATCH')
                stage('replay', {'run_id': rid, 'records': preview['records']})
                enriched, path = enrich_run(root, rid, reviewer, review_ref)
                require(enriched['status'] == 'NATIVE_ENRICHED_INTERIM_REVIEW_REQUIRED'
                        and enriched['records'] == preview['records'], 'ENRICHMENT_RESULT_MISMATCH')
                stage('enrichment', {'report': path.relative_to(root).as_posix(), 'records': enriched['records']})
                parcel = native_run(root, plan, CHAIN[0], dict(rent=enriched['interim'], annex_run=p['annex_run'],
                    building_run=p['building_run'], region_run=p['region_run'], sgis_run=None, spatial_run=None),
                    reviewer, review_ref, save=stage)
                regional = native_run(root, plan, CHAIN[1], dict(rent_run=parcel['native_run_id'], region_run=p['region_run']),
                    reviewer, review_ref, save=stage)
                admin = native_run(root, plan, CHAIN[2], dict(price_run=regional['native_run_id'], rent_run=parcel['native_run_id'],
                    region_run=p['region_run'], sgis_run=p['sgis_run'], building_run=p['building_run'], road_csv=p['road_csv']),
                    reviewer, review_ref, repeat=True, save=stage)
                require(admin['reproducibility'] == 'PASS' and admin['service_eligible'] is False,
                        'ADMIN_REPRODUCIBILITY_REQUIRED')
                require(recheck() == selection, 'SOURCE_CHANGED_DURING_COMPUTE')
                receipt.update(status='RTMS_CLOUD_REFERENCE_COMPUTE_COMPLETED_PENDING_REVIEW',
                               native_runs=dict(parcel=parcel, regional=regional, admin=admin))
        receipt['blockers'] = ['REGIONAL_ASSEMBLY_AND_PUBLICATION_REVIEW_REQUIRED',
                               'UPSTREAM_REPRODUCIBILITY_AND_TEMPORAL_COVERAGE_REVIEW',
                               'INDEPENDENT_SERVICE_APPROVAL', 'MONTHLY_GLUE_DISPATCH_NOT_CONNECTED']
    except Exception as exc:
        receipt.update(status='BLOCKED_REVIEW_REQUIRED', error_type=type(exc).__name__)
        save(receipt)
        raise
    save(receipt)
    return receipt


def main(argv=None):
    from data.common.manifest import read_json, write_json_atomic, new_run_id
    from dotenv import load_dotenv
    from data.pipelines import run_local_backfill as local, run_processed_etl as etl, audit_raw_backfill as audit
    p = argparse.ArgumentParser(description=__doc__)
    for key in ('baseline', 'current', 'checkpoints', 'prior-replay'):
        p.add_argument('--'+key, type=Path, required=True)
    p.add_argument('--end-month', required=True)
    p.add_argument('--reference-sha256', required=True)
    p.add_argument('--execute', action='store_true')
    p.add_argument('--reviewed-by', default=''); p.add_argument('--review-ref', default='')
    a = p.parse_args(argv)
    root = planner.DATA
    config = read_json(root/'configs/update_dependencies.json')
    baseline, current, checkpoints, prior = map(read_json, (a.baseline, a.current, a.checkpoints, a.prior_replay))
    load_dotenv(root.parent/'.env', override=False)
    raw = local.storage_client(); target = etl.processed_client(raw)
    folder = root/'storage/.runs/rtms_cloud_compute'/new_run_id()
    folder.mkdir(parents=True, exist_ok=False)
    path = folder/'report.json'
    try:
        result = run(root, config, baseline, current, checkpoints, prior, a.end_month,
            local.registry(), raw, target, audit, reference_sha=a.reference_sha256,
            execute=a.execute, reviewer=a.reviewed_by, review_ref=a.review_ref,
            save=lambda doc: write_json_atomic(path, doc))
        print('RTMS CLOUD COMPUTE:', result['status'])
        return 0
    finally:
        print('REPORT:', path)
        print('S3 WRITES: 0\nGLUE INVOCATIONS: 0\nRDS WRITES: 0\nSERVICE ELIGIBLE: False')


if __name__ == '__main__':
    raise SystemExit(main())
