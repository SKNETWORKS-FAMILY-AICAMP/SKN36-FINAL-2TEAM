"""One local RTMS replay/handling/assembly chain. No collection or cloud writes.

Default mode audits an already completed chain without running processors.
Execution is explicit; unchanged regional inputs must be reviewed and pinned.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path
from types import SimpleNamespace

from data.pipelines import (
    native_update_adapters as native, plan_update_batch as planner,
    prepare_rtms_enriched_interim as enriched, regional_assembly_adapters as assembly,
    run_rtms_source_replay as replay, run_update_batch as batch,
)

TASKS = (*native.CHAIN, 'regional_recommendation_candidates')
IDS = ('enrichment_run', 'parcel_run', 'regional_run', 'admin_run', 'assembly_run')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def parameters(ref, interim, parcel, regional, sources):
    return {
        'rent_parcel_link': dict(ref['parcel_parameters'], rent=interim),
        'regional_rent': {'rent_run': parcel, 'region_run': ref['parcel_parameters']['region_run']},
        'admin_dong_rent_stats': dict(ref['admin_parameters'], rent_run=parcel, price_run=regional),
        'assembly': dict(sources, rent_run=ref['admin_run']),
    }


def validate_reference(ref):
    require(set(ref) == {*IDS, 'parcel_parameters', 'admin_parameters'}, 'REFERENCE_KEYS_INVALID')
    require(all(isinstance(ref[k], str) and re.fullmatch(r'[A-Za-z0-9_-]{1,100}', ref[k]) for k in IDS), 'REFERENCE_RUN_INVALID')
    p, a = ref['parcel_parameters'], ref['admin_parameters']
    require(set(p) == native.PARAMS['rent_parcel_link'] - {'rent'} and
            set(a) == native.PARAMS['admin_dong_rent_stats'] - {'rent_run', 'price_run'}, 'REFERENCE_PARAMETER_KEYS_INVALID')
    require(p['region_run'] == a['region_run'] and p['building_run'] == a['building_run'], 'REFERENCE_GEOGRAPHY_MISMATCH')
    return ref


def check_selection(selection, current, end_month):
    require(selection['status'] == 'SOURCE_WINDOW_VERIFIED' and selection['months'] == replay.months(end_month)
            and selection['partitions'] == len(selection['selected']) == 48, 'SOURCE_WINDOW_INVALID')
    require({(p['month'],p['source']) for p in selection['selected']} ==
            {(m,s) for m in selection['months'] for s in replay.SOURCES}, 'SOURCE_PARTITION_SET_INVALID')
    for part in selection['selected']:
        row = current['sources'][part['source']]
        require(row['status'] == 'OBSERVED' and part['manifest_key'] in row['snapshots'].get(part['fingerprint'], []), 'SOURCE_NOT_IN_CURRENT_OBSERVATION')


def same_content(a, b):
    def identities(selection):
        return {(p["month"], p["source"]): (p["ref"]["sha256"], p["ref"]["bytes"], p["counts"])
                for p in selection["selected"]}
    return a["months"] == b["months"] and identities(a) == identities(b)


def check_scope(config, baseline, current, plan):
    choice = replay.select(config, baseline, current)
    require(choice['status'] != 'BLOCKED', 'RTMS_RAW_BLOCKED')
    if choice['status'] == 'NO_OBSERVED_CHANGE':
        return False
    # An unrelated finance/policy change must not block the rental chain.
    # But every non-RTMS ancestor of the assembly is pinned to the reviewed
    # reference; a changed ancestor must be handled before assembling rent.
    graph = config['tasks']
    chain = set(TASKS)
    affected = set(plan['affected_tasks'])
    require(chain <= affected, 'RTMS_AFFECTED_CHAIN_INCOMPLETE')
    ancestors = set()
    pending = list(chain)
    while pending:
        task = pending.pop()
        for dep in graph[task]:
            if not dep.startswith('raw:') and dep not in ancestors:
                ancestors.add(dep)
                pending.append(dep)
    require(not ((ancestors - chain) & affected),
            'OTHER_CHANGED_DEPENDENCIES_REQUIRE_SEPARATE_REVIEW')
    # The road export is a pinned direct input of admin_dong_rent_stats,
    # not a separate task. Reject its change even if the affected task set
    # is otherwise identical to the RTMS chain.
    impact = planner.plan(config, baseline, current)
    other_raw = {dep[4:] for task in chain | ancestors for dep in graph[task]
                 if dep.startswith('raw:')} - set(replay.SOURCES)
    require(not (other_raw & set(impact['changed_sources'])),
            'OTHER_CHANGED_DEPENDENCIES_REQUIRE_SEPARATE_REVIEW')
    return True


def inspect_enrichment(root, run):
    from data.common.manifest import read_json
    from data.common.promotion import safe, verify
    folder = root / 'storage/.runs/rtms_enriched' / run
    doc = read_json(safe(root, (folder/'report.json').relative_to(root).as_posix()))
    require(doc['status'] == 'NATIVE_ENRICHED_INTERIM_REVIEW_REQUIRED' and doc['service_eligible'] is False, 'ENRICHMENT_RECEIPT_INVALID')
    source, _, inputs = enriched.inspect(root, doc['replay_id'])
    entries = [dict(path=p.relative_to(root).as_posix(), **e) for p,e in inputs.items()]
    require(sorted(doc['inputs'], key=lambda e:e['path']) == sorted(entries, key=lambda e:e['path']), 'ENRICHMENT_INPUTS_CHANGED')
    target = safe(root, doc['interim'])
    require(target.parent == root/'storage/interim/price', 'ENRICHMENT_INTERIM_INVALID')
    expected = {enriched.PARQUET, 'manifest.json', 'schema.json', 'validation_report.json', 'rejected/rejected_records.jsonl'}
    require(len(doc['outputs']) == len(expected) and {e['path'] for e in doc['outputs']} == expected, 'ENRICHMENT_OUTPUT_SET_INVALID')
    verify(root, [dict(e, path=(target.relative_to(root)/e['path']).as_posix()) for e in doc['outputs']])
    require(len(doc['overlays']) == 12 and {e['path'] for e in doc['overlays']} ==
            {f'서울특별시_전월세_실거래가_{m}_보강.csv' for m in source['source_selection']['months']}, 'ENRICHMENT_OVERLAY_SET_INVALID')
    verify(root, [dict(e, path=(folder.relative_to(root)/'overlays'/e['path']).as_posix()) for e in doc['overlays']])
    require(doc['records'] == source['records'], 'ENRICHMENT_RECORD_COUNT_MISMATCH')
    return doc, source


def inspect_reference(root, ref):
    """Check all required historical evidence before new expensive processing."""
    doc, source = inspect_enrichment(root, ref['enrichment_run'])
    checked = assembly.inspect(root, ref['assembly_run'])
    sources = checked['source_runs']
    require(sources['rent_run'] == ref['admin_run'], 'ASSEMBLY_RENT_RUN_MISMATCH')
    params = parameters(ref, doc['interim'], ref['parcel_run'], ref['regional_run'], sources)
    results = {}
    for task, run in zip(native.CHAIN, (ref['parcel_run'], ref['regional_run'], ref['admin_run'])):
        entries = native.native_inputs(root, task, SimpleNamespace(**native.normalize(root, task, params[task])))
        results[task] = native.validate_output(root, task, run, entries)
    require(results['admin_dong_rent_stats']['reproducibility'] == 'PASS', 'ADMIN_REPRODUCIBILITY_REQUIRED')
    return doc, source, checked, results


def execute_native(root, plan, task, params, reviewer, review_ref, *, repeat=False, save):
    from data.common.manifest import new_run_id
    binding = native.build_binding(root, plan, task, params, reviewer=reviewer, reference=review_ref)
    save(task, {'binding': binding, 'status': 'RUNNING'})
    first = native.execute_binding(root, plan, binding, new_run_id())
    save(task, {'binding': binding, 'first': first})
    if not repeat:
        return first
    second = native.execute_binding(root, plan, binding, new_run_id(), previous_run=first['native_run_id'])
    require(second['reproducibility'] == 'PASS', 'ADMIN_REPRODUCIBILITY_FAILED')
    save(task, {'binding': binding, 'first': first, 'repeat': second})
    return second


def run_chain(root, ref, config, baseline, current, checkpoints, end_month, *, execute=False, reviewer='', review_ref=''):
    from data.common.manifest import new_run_id, write_json_atomic
    from data.pipelines.update_batch_lock import batch_lock
    validate_reference(ref)
    plan = batch.build(config, baseline, current, checkpoints)
    if execute and not check_scope(config, baseline, current, plan):
        return {'status':'NO_RTMS_OBSERVED_CHANGE', 'processors_executed':False}, None
    if execute:
        require(root == planner.DATA and reviewer.strip() and review_ref.strip(), 'EXPLICIT_LOCAL_REVIEW_REQUIRED')
    base = root/'storage/.runs/rtms_local_chain'
    require(base.resolve() == base, 'UNSAFE_CHAIN_DIRECTORY')
    base.mkdir(parents=True, exist_ok=True)
    with batch_lock(base):
        out = base/new_run_id(); out.mkdir(exist_ok=False)
        receipt = {'status':'RUNNING', 'scope':'LOCAL_RTMS_CHAIN_NOT_SERVICE_APPROVAL',
                   'plan_sha256':planner.digest(plan), 'reference':ref, 'stages':{},
                   'service_eligible':False, 'checkpoint_advanced':False, 's3_written':False,
                   'rds_written':False, 'glue_invocations':0, 'live_source_rechecked':False}
        path = out/'report.json'
        def save(stage, result):
            receipt['stages'][stage] = result
            write_json_atomic(path, receipt)
            print('STAGE:', stage, flush=True)
        try:
            doc, source, checked, old = inspect_reference(root, ref)
            save('reference_preflight', {'records':doc['records'], 'assembly':checked, 'native':old})
            if not execute:
                check_selection(source['source_selection'], current, end_month)
                receipt.update(status='EXISTING_LOCAL_CHAIN_VERIFIED_PENDING_REVIEW', processors_executed=False)
            else:
                from dotenv import load_dotenv
                from data.pipelines import run_local_backfill as local, audit_raw_backfill as audit
                load_dotenv(root.parent/'.env', override=False)
                registry, raw = local.registry(), local.storage_client()
                choice = replay.select(config, baseline, current)
                def recheck(): return replay.verify_selection(choice, baseline, current, registry, raw, audit, replay.months(end_month))
                selected = recheck(); receipt['live_source_rechecked'] = True
                save('source_selection', selected)
                if selected['status'] == 'NO_SELECTED_PARTITION_CHANGE' or (selected['status'] == 'SOURCE_WINDOW_VERIFIED'
                        and same_content(selected, source['source_selection'])):
                    receipt.update(status='NO_NEW_SELECTED_PARTITION_CONTENT', processors_executed=False)
                else:
                    check_selection(selected, current, end_month)
                    rid = new_run_id()
                    replay.execute(root, root/'storage/.runs/rtms_source_replay'/rid, selected, raw, recheck=recheck)
                    save('replay', {'run_id':rid})
                    new_doc, enrich_path = enriched.execute(root, rid, reviewer, review_ref)
                    save('enrichment', {'report':enrich_path.relative_to(root).as_posix(), 'records':new_doc['records']})
                    params = parameters(ref, new_doc['interim'], ref['parcel_run'], ref['regional_run'], checked['source_runs'])
                    p = execute_native(root, plan, 'rent_parcel_link', params['rent_parcel_link'], reviewer, review_ref, save=save)
                    params['regional_rent']['rent_run'] = p['native_run_id']
                    r = execute_native(root, plan, 'regional_rent', params['regional_rent'], reviewer, review_ref, save=save)
                    params['admin_dong_rent_stats'].update(rent_run=p['native_run_id'], price_run=r['native_run_id'])
                    a = execute_native(root, plan, 'admin_dong_rent_stats', params['admin_dong_rent_stats'], reviewer, review_ref, repeat=True, save=save)
                    params['assembly']['rent_run'] = a['native_run_id']
                    result = assembly.assemble(root, params['assembly'], reviewed_by=reviewer, review_ref=review_ref)
                    save('assembly', result)
                    receipt.update(status='LOCAL_RTMS_CHAIN_COMPLETED_PENDING_REVIEW', processors_executed=True,
                                   next_reference=dict(ref, enrichment_run=enrich_path.parent.name, parcel_run=p['native_run_id'],
                                                       regional_run=r['native_run_id'], admin_run=a['native_run_id'], assembly_run=result['assembly_run_id']))
            receipt['blockers'] = ['INDEPENDENT_SERVICE_APPROVAL', 'UPSTREAM_REPRODUCIBILITY_REVIEW', 'CLOUD_REFERENCE_STORAGE_REVIEW', 'MONTHLY_GLUE_INTEGRATION_NOT_IMPLEMENTED']
        except Exception as exc:
            receipt.update(status='BLOCKED_REVIEW_REQUIRED', error_type=type(exc).__name__)
            write_json_atomic(path, receipt)
            print('REPORT:', path)
            raise
        write_json_atomic(path, receipt)
        return receipt, path


def main(argv=None):
    from data.common.manifest import read_json
    p = argparse.ArgumentParser(description=__doc__)
    for key in ('baseline','current','checkpoints','reference'):
        p.add_argument('--'+key,type=Path,required=True)
    p.add_argument('--end-month',required=True)
    p.add_argument('--execute-local',action='store_true')
    p.add_argument('--reviewed-by',default=''); p.add_argument('--review-ref',default='')
    a=p.parse_args(argv)
    try:
        result,path=run_chain(planner.DATA,read_json(a.reference),read_json(planner.DATA/'configs/update_dependencies.json'),
            *map(read_json,(a.baseline,a.current,a.checkpoints)),a.end_month,execute=a.execute_local,reviewer=a.reviewed_by,review_ref=a.review_ref)
        print('RTMS LOCAL CHAIN:',result['status']); print('REPORT:',path)
        return 0
    finally:
        print('GLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0')


if __name__=='__main__': raise SystemExit(main())
