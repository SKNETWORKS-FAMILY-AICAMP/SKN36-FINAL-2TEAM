"""Prepare RTMS in a fresh code workspace using approved immutable S3 references.

Read-only by default. Explicit, separately reviewed aggregate candidate storage
is supported after successful native compute. No collection, Glue submission,
regional assembly, service promotion or DB writes. Row-level audit evidence
remains local and requires a separate retention review.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import tempfile
from datetime import datetime, timezone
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



CANDIDATE_PREFIX = 'processed/candidates/price/admin_dong_rent_stats'
STATS_FILE = 'admin_dong_rent_stats.parquet'
COMPLETE = 'RTMS_CLOUD_REFERENCE_COMPUTE_COMPLETED_PENDING_REVIEW'
STORED = 'RTMS_AGGREGATE_CANDIDATE_STORED_PENDING_REVIEW'


def storage_attestation(reviewer, reference):
    require(isinstance(reviewer, str) and 0 < len(reviewer.strip()) <= 100
            and isinstance(reference, str) and 0 < len(reference.strip()) <= 500,
            'EXPLICIT_AGGREGATE_STORAGE_REVIEW_REQUIRED')
    return {'reviewed_by': reviewer.strip(), 'review_ref': reference.strip(),
            'scope': 'EXACT_RTMS_WINDOW_AND_DERIVED_AGGREGATE_PRIVATE_S3_ONLY',
            'independent_license_verification_performed': False}


def check_stats(path, months, expected_records):
    import pyarrow.parquet as pq
    from data.handling.price.run_seoul_admin_dong_rent_stats import STAT_SCHEMA
    from data.handling.price.aggregate_seoul_rent_benchmarks import HOUSING_TYPES, RENT_TYPES
    table = pq.read_table(path)
    table.validate(full=True)
    require(table.schema.equals(STAT_SCHEMA, check_metadata=False)
            and table.num_rows == expected_records == 427 * len(months) * 4 * 2,
            'RTMS_AGGREGATE_SCHEMA_OR_COUNT_MISMATCH')
    keys = ('admin_dong_id', 'period', 'housing_type', 'rent_type')
    rows = table.select(list(keys) + ['contract_scope']).to_pylist()
    observed = {tuple(r[k] for k in keys) for r in rows}
    admins = {r['admin_dong_id'] for r in rows}
    periods = {m[:4] + '-' + m[4:] for m in months}
    require(len(admins) == 427 and all(isinstance(a, str) and a for a in admins)
            and observed == {(a, p, h, t) for a in admins for p in periods
                             for h in HOUSING_TYPES for t in RENT_TYPES}
            and len(observed) == table.num_rows
            and all(r['contract_scope'] == 'NEW' for r in rows),
            'RTMS_AGGREGATE_COVERAGE_MISMATCH')
    return table.num_rows


def candidate_evidence(root, receipt, *, validate_stats=check_stats):
    """Select only the public-facing aggregate, never ledger, assignments or lineage."""
    require(receipt.get('version') == 1 and receipt.get('scope') == SCOPE
            and receipt.get('status') == COMPLETE and receipt.get('processors_executed') is True
            and receipt.get('service_eligible') is False and receipt.get('rds_written') is False
            and receipt.get('checkpoint_advanced') is False, 'RTMS_COMPUTE_NOT_COMPLETED')
    stages = receipt['stages']
    selection = stages['source_selection']
    require(selection.get('status') == 'SOURCE_WINDOW_VERIFIED' and selection.get('service_eligible') is False
            and len(selection['months']) == 12 and selection['months'] == replay.months(selection['months'][-1])
            and selection['partitions'] == len(selection['selected']) == 48,
            'RTMS_PUBLICATION_SOURCE_WINDOW_INVALID')
    rid = stages['replay']['run_id']
    require(refs.TOKEN.fullmatch(rid), 'RTMS_REPLAY_RUN_INVALID')
    replay_path = f'storage/.runs/rtms_source_replay/{rid}/report.json'
    replay_entry = refs.entry(root, replay_path)
    prior = refs.read(refs.path_for(root, replay_path))
    require(prior.get('status') == 'SOURCE_BOUND_PREPROCESS_PREVIEW'
            and prior.get('fresh_source_binding_verified') is True and prior.get('service_eligible') is False
            and prior['source_selection'] == selection and prior['records'] == stages['replay']['records'],
            'RTMS_REPLAY_PUBLICATION_MISMATCH')
    refs.checked(root, replay_entry)
    native_evidence = {}
    for task, name, dataset in zip(CHAIN, ('parcel', 'regional', 'admin'),
                                   ('rent_parcel_link', 'regional_rent', 'admin_dong_rent')):
        native = receipt['native_runs'][name]
        stage = stages[task]
        bound = stage['repeat'] if name == 'admin' else stage['first']
        run = native['native_run_id']
        require(native == bound and refs.TOKEN.fullmatch(run)
                and native.get('dataset_id') == dataset and native.get('service_eligible') is False,
                'RTMS_NATIVE_PUBLICATION_MISMATCH')
        folder = f'validation/{dataset}/handling/runs/{run}/'
        controls = {f: refs.entry(root, folder + f) for f in ('manifest.json', 'validation_report.json', 'schema.json')}
        m = refs.read(refs.path_for(root, folder + 'manifest.json'))
        r = refs.read(refs.path_for(root, folder + 'validation_report.json'))
        require(m.get('dataset_id') == r.get('dataset_id') == dataset
                and m.get('run_id') == r.get('run_id') == run and m.get('status') == 'PENDING_APPROVAL'
                and sorted(m['inputs'], key=lambda e:e['path']) == stage['binding']['inputs']
                and r.get('status') in ('PASS', 'WARNING')
                and all(r.get(k) == 'PASS' for k in ('file_integrity', 'lineage_integrity', 'pytest_status'))
                and r.get('reproducibility') == native.get('reproducibility')
                and r.get('results') and all(v.get('status') == 'PASS' for v in r['results'].values()),
                'RTMS_NATIVE_PUBLICATION_QUALITY_FAILED')
        for e in controls.values():
            refs.checked(root, e)
        for e in m['inputs'] + m['outputs']:
            require(set(e) == {'path','sha256','bytes'} and refs.SHA.fullmatch(e['sha256'])
                    and type(e['bytes']) is int and e['bytes'] >= 0, 'INVALID_RTMS_EVIDENCE_REFERENCE')
            refs.path_for(root, e['path'])
        native_evidence[name] = {'run_id':run, 'controls':controls,
            'input_refs':m['inputs'], 'output_refs':m['outputs'],
            'quality':r['status'], 'file_integrity':r['file_integrity'],
            'lineage_integrity':r['lineage_integrity'], 'pytest_status':r['pytest_status'],
            'reproducibility':r['reproducibility']}
        if name == 'admin':
            require(r['reproducibility'] == 'PASS', 'ADMIN_REPRODUCIBILITY_REQUIRED')
            expected = f'storage/processed/.staging/{dataset}/runs/{run}/{STATS_FILE}'
            entries = [e for e in m['outputs'] if e['path'] == expected]
            require(len(entries) == 1, 'RTMS_AGGREGATE_NOT_UNIQUE')
            output = entries[0]
            refs.checked(root, output)
            path = refs.path_for(root, expected)
            count = validate_stats(path, selection['months'], r['results'][STATS_FILE]['records'])
            refs.checked(root, output)
            created = datetime.fromisoformat(m['created_at'])
            require(created.utcoffset() is not None, 'RTMS_AGGREGATE_TIMESTAMP_REQUIRED')
    return path, output, count, created, native_evidence, replay_entry


def persist_candidate(root, receipt, target, audit, *, reviewer, review_ref, recheck,
                      evidence=candidate_evidence):
    """Immutable candidate commit, not an applied checkpoint. No new Glue invocation."""
    review = storage_attestation(reviewer, review_ref)
    path, output, count, created, native_evidence, replay_entry = evidence(root, receipt)
    selected = receipt['stages']['source_selection']
    require(recheck() == selected, 'RTMS_SOURCE_CHANGED_BEFORE_PUBLICATION')
    file = {'key': f"{CANDIDATE_PREFIX}/objects/{output['sha256']}/{STATS_FILE}",
            'sha256': output['sha256'], 'bytes': output['bytes']}
    # Only aggregate and bounded metadata are persisted; per-transaction
    # artifacts and full lineage remain in the isolated workspace.
    document = {'dataset_id':'admin_dong_rent_stats','domain':'price','status':'PROCESSED_CANDIDATE',
                'service_eligible':False,'validation_scope':'RTMS_NATIVE_AGGREGATE_PENDING_INDEPENDENT_REVIEW',
                'created_at':created.isoformat(),'files':[file],'rows':count,
                'key':['admin_dong_id','period','housing_type','rent_type'],
                'storage_review':review,'source_selection':selected,
                'reference_sha256':receipt['reference_sha256'],'plan_sha256':receipt['plan_sha256'],
                'compute_receipt_sha256':planner.digest(receipt),'native_evidence':native_evidence,
                'replay_receipt_ref':replay_entry,'prior_replay':{
                    'status':'SOURCE_BOUND_PREPROCESS_PREVIEW','fresh_source_binding_verified':True,
                    'service_eligible':False,'source_selection':selected},
                'full_lineage_retained_in_s3':False,'independent_service_approval':False,
                'regional_assembly_completed':False,'checkpoint_advanced':False}
    run = created.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '_' + planner.digest(document)[:32]
    document['run_id'] = run
    payload = refs.canonical(document)
    require(len(payload) <= 1024 * 1024, 'RTMS_CANDIDATE_MANIFEST_TOO_LARGE')
    key = f'{CANDIDATE_PREFIX}/runs/{run}/manifest.json'
    object_status = target.put(file['key'], path, file['sha256'], file['bytes'])
    with tempfile.TemporaryDirectory(prefix='rtms-candidate-manifest-') as temp:
        manifest_path = Path(temp)/'manifest.json'
        manifest_path.write_bytes(payload)
        manifest_status = target.put(key, manifest_path, hashlib.sha256(payload).hexdigest(), len(payload))
    require(audit.read_manifest(target, key) == document, 'RTMS_REMOTE_MANIFEST_MISMATCH')
    audit.check_ref(target, file, CANDIDATE_PREFIX, run)
    return {'status':'PROCESSED_CANDIDATE_STORED','processed_manifest_key':key,
            'manifest_sha256':planner.digest(document),'object_status':object_status,
            'manifest_status':manifest_status,'rows':count,'service_eligible':False,
            'checkpoint_advanced':False,'rds_written':False}



def load_prior_candidate(target, audit, key, expected_sha):
    """Reuse a pinned cloud candidate's exact prior selection, never latest pointers."""
    require(isinstance(key, str) and re.fullmatch(re.escape(CANDIDATE_PREFIX) +
            r'/runs/\d{8}T\d{6}Z_[0-9a-f]{32}/manifest\.json', key)
            and isinstance(expected_sha, str) and refs.SHA.fullmatch(expected_sha),
            'RTMS_PRIOR_CANDIDATE_PIN_REQUIRED')
    doc = audit.read_manifest(target, key)
    require(planner.digest(doc) == expected_sha and doc.get('dataset_id') == 'admin_dong_rent_stats'
            and doc.get('domain') == 'price' and doc.get('run_id') == key.split('/')[-2]
            and doc.get('status') == 'PROCESSED_CANDIDATE' and doc.get('service_eligible') is False
            and doc.get('validation_scope') == 'RTMS_NATIVE_AGGREGATE_PENDING_INDEPENDENT_REVIEW'
            and doc.get('checkpoint_advanced') is False, 'RTMS_PRIOR_CANDIDATE_MISMATCH')
    files = doc['files']
    require(len(files) == 1 and refs.SHA.fullmatch(files[0]['sha256'])
            and files[0]['key'] == f"{CANDIDATE_PREFIX}/objects/{files[0]['sha256']}/{STATS_FILE}",
            'RTMS_PRIOR_AGGREGATE_REFERENCE_INVALID')
    audit.check_ref(target, files[0], CANDIDATE_PREFIX, doc['run_id'])
    prior = doc['prior_replay']
    require(prior.get('source_selection') == doc['source_selection']
            and prior.get('status') == 'SOURCE_BOUND_PREPROCESS_PREVIEW'
            and prior.get('fresh_source_binding_verified') is True
            and prior.get('service_eligible') is False, 'RTMS_PRIOR_SELECTION_MISMATCH')
    return prior


def run(root, config, baseline, current, checkpoints, prior, end_month, registry, raw, target, audit,
        *, reference_sha, execute=False, reviewer='', review_ref='', save,
        new_id=None, restore=None, replay_run=None, enrich_run=None, native_run=None,
        store_candidate=False, storage_review_ref='', publisher=persist_candidate):
    """Verify selection first; restore and process only different complete partitions."""
    if store_candidate:
        require(execute, 'STORE_REQUIRES_EXPLICIT_COMPUTE')
        storage_attestation(reviewer, storage_review_ref)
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
                receipt.update(status=COMPLETE, native_runs=dict(parcel=parcel, regional=regional, admin=admin))
                save(receipt)
                if store_candidate:
                    # Retain a durable local pre-publication receipt. A lost
                    # response may mean the immutable object was stored.
                    publication = publisher(root, receipt, target, audit, reviewer=reviewer,
                                            review_ref=storage_review_ref, recheck=recheck)
                    receipt.update(status=STORED, s3_written=any(publication[k] == 'UPLOADED' for k in ('object_status','manifest_status')),
                                   publication=publication)
        receipt['blockers'] = ['REGIONAL_ASSEMBLY_AND_PUBLICATION_REVIEW_REQUIRED',
                               'UPSTREAM_REPRODUCIBILITY_AND_TEMPORAL_COVERAGE_REVIEW',
                               'INDEPENDENT_SERVICE_APPROVAL', 'MONTHLY_GLUE_DISPATCH_NOT_CONNECTED']
    except Exception as exc:
        if store_candidate and receipt.get('status') == COMPLETE:
            receipt.update(status='PUBLICATION_UNCONFIRMED_REVIEW_REQUIRED', s3_written=None, error_type=type(exc).__name__)
        else:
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
    for key in ('baseline', 'current', 'checkpoints'):
        p.add_argument('--'+key, type=Path, required=True)
    prior_mode = p.add_mutually_exclusive_group(required=True)
    prior_mode.add_argument('--prior-replay', type=Path)
    prior_mode.add_argument('--prior-candidate-key')
    p.add_argument('--prior-candidate-sha256')
    p.add_argument('--end-month', required=True)
    p.add_argument('--reference-sha256', required=True)
    p.add_argument('--execute', action='store_true')
    p.add_argument('--store-candidate', action='store_true', help='Persist only a new verified aggregate to private S3')
    p.add_argument('--storage-review-ref', default='')
    p.add_argument('--reviewed-by', default=''); p.add_argument('--review-ref', default='')
    a = p.parse_args(argv)
    if a.store_candidate and (not a.execute or not a.storage_review_ref.strip()):
        p.error('--store-candidate requires --execute and actual --storage-review-ref')
    if bool(a.prior_candidate_key) != bool(a.prior_candidate_sha256):
        p.error('--prior-candidate-key and --prior-candidate-sha256 must be supplied together')
    root = planner.DATA
    config = read_json(root/'configs/update_dependencies.json')
    baseline, current, checkpoints = map(read_json, (a.baseline, a.current, a.checkpoints))
    load_dotenv(root.parent/'.env', override=False)
    raw = local.storage_client(); target = etl.processed_client(raw)
    prior = (read_json(a.prior_replay) if a.prior_replay else
             load_prior_candidate(target, audit, a.prior_candidate_key, a.prior_candidate_sha256))
    folder = root/'storage/.runs/rtms_cloud_compute'/new_run_id()
    folder.mkdir(parents=True, exist_ok=False)
    path = folder/'report.json'
    try:
        result = run(root, config, baseline, current, checkpoints, prior, a.end_month,
            local.registry(), raw, target, audit, reference_sha=a.reference_sha256,
            execute=a.execute, reviewer=a.reviewed_by, review_ref=a.review_ref,
            save=lambda doc: write_json_atomic(path, doc),
            store_candidate=a.store_candidate, storage_review_ref=a.storage_review_ref)
        print('RTMS CLOUD COMPUTE:', result['status'])
        if result.get('publication'):
            print('CANDIDATE MANIFEST:', result['publication']['processed_manifest_key'])
        return 0
    finally:
        print('REPORT:', path)
        result = read_json(path) if path.exists() else {}
        print('S3 WRITES:', result.get('s3_written', False))
        print('GLUE INVOCATIONS: 0\nRDS WRITES: 0\nSERVICE ELIGIBLE: False')


if __name__ == '__main__':
    raise SystemExit(main())
