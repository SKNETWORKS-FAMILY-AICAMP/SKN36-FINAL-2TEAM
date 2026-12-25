"""National bus-stop delta -> revalidated official-only facility counts.

Other transit/geography changes require a new reviewed official inventory.
No GTFS reads, routing, S3 publication, DB writes or approval.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import tempfile
from types import SimpleNamespace

from data.pipelines import plan_update_batch as planner
from data.pipelines import run_bus_reference_update as bus

TASK = 'transit_facility_features'
require = planner.require
DEPS = {'admin_region_boundary', 'raw:bus_stops', 'raw:seoul_bus_routes',
        'raw:seoul_subway_coordinates', 'raw:subway_stations', 'raw:transit_reference_local'}
ROUTE_FIELDS = ('handled_record_id', 'route_key', 'route_node_key', 'stop_sequence', 'route_id',
                'node_id', 'ars_id', 'stop_name', 'lat', 'lon', 'coordinate_status',
                'source_record_id', 'reference_period', 'source_version')
MASTER_FIELDS = ('handled_record_id', 'route_id', 'route_name', 'source_version', 'reference_period',
                 'stop_count', 'sequence_gap_count', 'name_status')


def plan(config, baseline, current):
    require(set(config['tasks'][TASK]) == DEPS, 'TRANSIT_GRAPH_CHANGED')
    impact = planner.plan(config, baseline, current)
    if TASK not in impact['affected_tasks']:
        status = ('BUS_SOURCE_REVIEW_REQUIRED' if 'bus_stops' in impact['blocked_sources']
                  else 'NO_OBSERVED_TRANSIT_CHANGE')
    elif ('admin_region_boundary' in impact['affected_tasks'] or
          set(impact['changed_sources']) & {d[4:] for d in DEPS if d.startswith('raw:') and d != 'raw:bus_stops'}):
        status = 'NEW_OFFICIAL_INVENTORY_REVIEW_REQUIRED'
    elif 'bus_stops' in impact['blocked_sources'] or 'bus_stops' not in impact['changed_sources']:
        status = 'BUS_SOURCE_REVIEW_REQUIRED'
    else:
        status = 'NATIONAL_BUS_DELTA_REVIEW_REQUIRED'
    return {'version': 1, 'scope': 'OFFICIAL_FACILITY_COUNTS_NOT_SERVICE_RELEASE', 'status': status,
            'baseline_sha256': planner.digest(baseline), 'current_sha256': planner.digest(current),
            'unobserved_dependencies': {n:v for n,v in impact['blocked_sources'].items()
                                       if 'raw:'+n in DEPS},
            'gtfs_read': False, 'routing_eligible': False, 'service_eligible': False,
            's3_written': False, 'rds_written': False, 'glue_invocations': 0,
            'checkpoint_advanced': False}


def compare_routes(candidate, official, fields):
    import pandas as pd
    require(set(fields) <= set(candidate.columns) and set(fields) <= set(official.columns), 'TRANSIT_ROUTE_SCHEMA_CHANGED')
    for frame in (candidate, official):
        require(len(frame)>0 and frame.handled_record_id.notna().all() and frame.handled_record_id.is_unique,
                'TRANSIT_ROUTE_KEYS_INVALID')
    left = candidate[list(fields)].sort_values('handled_record_id').reset_index(drop=True)
    right = official[list(fields)].sort_values('handled_record_id').reset_index(drop=True)
    try:
        pd.testing.assert_frame_equal(left, right, check_dtype=False, check_exact=True)
    except AssertionError as exc:
        raise ValueError('TRANSIT_ROUTE_EDITION_CHANGED') from exc


def bind_report(root, run, pin, selected, completed):
    from data.common.manifest import file_entry, read_json
    from data.common.promotion import safe, token, verify
    folder = safe(root, f'storage/.runs/bus_reference_update/{token(run)}')
    entry = file_entry(folder/'report.json', root)
    require(entry['sha256'] == pin, 'TRANSIT_BUS_REPORT_HASH_MISMATCH')
    report = read_json(folder/'report.json')
    require(report.get('run_id') == run and report.get('status') == 'BUS_REFERENCE_CANDIDATES_PENDING_REVIEW'
            and report.get('source') == completed['source'] and report.get('source_review') == completed['review']
            and report['source']['fingerprint'] == selected['fingerprint'], 'TRANSIT_BUS_REPORT_BINDING_MISMATCH')
    require(all(report.get(k) is False for k in ('gtfs_read','routing_eligible','official_inventory_updated',
                    'admin_dong_features_updated','service_eligible','checkpoint_advanced','s3_written','rds_written')),
            'TRANSIT_BUS_REPORT_SCOPE_INVALID')
    outputs = report['outputs']
    require(len(outputs) == len(bus.NAMES)+1 and {e['path'] for e in outputs} ==
            {(folder/(n+'.parquet')).relative_to(root).as_posix() for n in (*bus.NAMES,'lineage')},
            'TRANSIT_BUS_OUTPUT_SET_INVALID')
    require(completed['outputs']['bus_stops']['manifest'] in report['inputs'], 'TRANSIT_BUS_PREPROCESS_BINDING_MISMATCH')
    verify(root, [entry,*report['inputs'],*outputs])
    return folder, report, [entry,*report['inputs'],*outputs]


def facility_frames(bm, physical, boundary, previous_counts, build_facility):
    """Preserve the reviewed official policy; national candidates never enter this function."""
    import pandas as pd
    require(len(boundary)==427 and boundary.admin_dong_id.is_unique and boundary.admin_dong_id.notna().all()
            and all(isinstance(c,str) and len(c)==10 and c.isdigit() for c in boundary.admin_dong_id),
            'TRANSIT_DONG_DOMAIN_MISMATCH')
    for frame, flag in ((bm,'included_in_service_count'),(physical,'included_in_seoul_physical_count')):
        require(frame[flag].notna().all() and frame[flag].isin([True,False]).all(), 'TRANSIT_COUNT_FLAG_INVALID')
    require(bm.included_in_service_count.eq(bm.prior_spatial_observed & bm.route_link_confirmed).all(),
            'TRANSIT_OFFICIAL_COUNT_POLICY_CHANGED')
    facilities, dong = build_facility(bm, physical, boundary)
    require(len(dong)==427 and dong.admin_dong_id.is_unique and set(dong.admin_dong_id)==set(boundary.admin_dong_id),
            'TRANSIT_DONG_DOMAIN_MISMATCH')
    require(facilities.facility_id.is_unique and set(facilities['mode']) <= {'BUS','SUBWAY'}, 'TRANSIT_FACILITY_KEYS_INVALID')
    for mode,col,expected in (('BUS','bus_stop_count',int(bm.included_in_service_count.sum())),
                              ('SUBWAY','subway_station_complex_count',int(physical.included_in_seoul_physical_count.sum()))):
        counted=facilities.loc[facilities.included_in_service_count & facilities['mode'].eq(mode)]
        require(set(counted.admin_dong_id)<=set(boundary.admin_dong_id), 'TRANSIT_COUNT_OUTSIDE_DOMAIN')
        actual=dong.admin_dong_id.map(counted.groupby('admin_dong_id').size()).fillna(0).astype('int64')
        require(pd.api.types.is_integer_dtype(dong[col]) and actual.eq(dong[col]).all() and int(actual.sum())==expected,
                'TRANSIT_COUNT_RECONCILIATION_FAILED')
    require(dong.transit_facility_count.eq(dong.bus_stop_count+dong.subway_station_complex_count).all(),
            'TRANSIT_TOTAL_RECONCILIATION_FAILED')
    require(previous_counts.admin_dong_id.is_unique and set(previous_counts.admin_dong_id)==set(dong.admin_dong_id)
            and dong.bus_stop_count.eq(dong.admin_dong_id.map(previous_counts.set_index('admin_dong_id').bus_stop_count)).all(),
            'TRANSIT_OFFICIAL_COUNT_CHANGED')
    return dong


def execute(root, config, baseline, current, file_report, *, bus_run, bus_pin, reference, run, registry, raw, audit):
    import pandas as pd
    from data.common.manifest import file_entry, write_json_atomic
    from data.common.promotion import safe, verify, token
    from data.pipelines import native_update_adapters as native
    from data.integration.transit_quality.gtfs import build_transit_service_bundle as handler
    root=Path(root).resolve()
    decision=plan(config,baseline,current)
    require(decision['status']=='NATIONAL_BUS_DELTA_REVIEW_REQUIRED','TRANSIT_EXECUTION_SCOPE_BLOCKED')
    require(set(reference)=={'bus_run','subway_run','boundary','reviewed_by','review_ref'} and
            all(isinstance(reference[k],str) and 0<len(reference[k].strip())<=500 for k in reference), 'TRANSIT_REFERENCE_REVIEW_REQUIRED')
    selected,completed=bus.select(config,baseline,current,file_report)
    evidence=bus.files.verify_source('bus_stops',selected,current,registry,raw,audit)
    require(evidence==completed['source'],'TRANSIT_LIVE_SOURCE_CHANGED')
    bus.files.validate_review(completed['review'],'bus_stops',evidence,initial=selected['status']=='INITIAL_REVIEW_REQUIRED')
    folder, report, refs=bind_report(root,bus_run,bus_pin,selected,completed)
    # Verify the native route and stop input manifests, not just an output report.
    stop=completed['outputs']['bus_stops']
    _, stop_refs, stop_manifest=bus.read_preprocessed(root,'bus_stops',stop['run_id'],stop['manifest']['sha256'])
    route=report['route_review']
    _, route_refs, _=bus.read_preprocessed(root,'bus_routes',route['run_id'],route['manifest_sha256'])
    require(stop_manifest['source_sha256']==evidence['raw_file']['sha256'] and report['inputs']==stop_refs+route_refs,
            'TRANSIT_INPUT_SOURCE_MISMATCH')
    args=native.normalize(root,TASK,{k:reference[k] for k in ('bus_run','subway_run','boundary')})
    entries, reports=native.transit_evidence(root,SimpleNamespace(**args))
    def read(name):
        p=safe(root,entries[name]['path'])
        return pd.read_csv(p,dtype={'admin_dong_id':str},encoding='utf-8-sig') if name.endswith('.csv') else pd.read_parquet(p)
    bm,rm,rr,nodes,supplemental,old=[read(n) for n in native.TRANSIT_FILES['bus']]
    sm,physical,aliases=[read(n) for n in native.TRANSIT_FILES['subway']]
    boundary=pd.read_parquet(safe(root,entries['boundary']['path']),columns=['admin_dong_id'])
    handler.validate_inventory(bm,rm,rr,nodes,supplemental,sm,physical,aliases,boundary,old,reports['bus'],reports['subway'])
    # An exact unchanged official route edition is essential; no inferred national -> official relation.
    compare_routes(pd.read_parquet(folder/'bus_route_stop.parquet'),rr,ROUTE_FIELDS)
    compare_routes(pd.read_parquet(folder/'bus_route_master.parquet'),rm,MASTER_FIELDS)
    dong=facility_frames(bm,physical,boundary,old,handler.build_facility)
    all_refs=sorted({e['path']:e for e in [*refs,*entries.values()]}.values(),key=lambda e:e['path'])
    verify(root,all_refs)
    require(bus.files.verify_source('bus_stops',selected,current,registry,raw,audit)==evidence,'TRANSIT_LIVE_SOURCE_CHANGED')
    out=safe(root,f'storage/.runs/transit_facility_update/{token(run)}')
    require(not out.exists(),'TRANSIT_OUTPUT_EXISTS');out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='transit-',dir=out.parent) as tmp:
        stage=Path(tmp)/'result';stage.mkdir();p=stage/'transit_admin_dong_features.parquet'
        dong.to_parquet(p,index=False);pd.testing.assert_frame_equal(dong,pd.read_parquet(p))
        ref=file_entry(p,root);ref['path']=(out/p.name).relative_to(root).as_posix()
        result={**decision,'status':'OFFICIAL_FACILITY_REVALIDATED_PENDING_REVIEW','run_id':run,'source':evidence,
                'inputs':all_refs,'output':ref,'reference_review':reference,'bus_reference_run':bus_run,
                'national_candidates_counted':0,'official_inventory_refreshed':False,'national_crosswalk_review_pending':True,
                'rows':len(dong),'bus_stop_count':int(dong.bus_stop_count.sum()),
                'subway_station_complex_count':int(dong.subway_station_complex_count.sum()),'reproducibility':'NOT_RUN'}
        verify(root,all_refs);write_json_atomic(stage/'report.json',result);stage.rename(out)
    return result


def main(argv=None):
    from data.common.manifest import read_json,new_run_id
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--baseline',type=Path,required=True);p.add_argument('--current',type=Path,required=True)
    p.add_argument('--file-report',type=Path);p.add_argument('--bus-run');p.add_argument('--bus-report-sha256');p.add_argument('--reference',type=Path)
    p.add_argument('--execute-local',action='store_true')
    a=p.parse_args(argv);root=planner.DATA.resolve();cfg=read_json(root/'configs/update_dependencies.json')
    base,cur=map(read_json,(a.baseline,a.current));decision=plan(cfg,base,cur)
    if a.execute_local:
        require(all((a.file_report,a.bus_run,a.bus_report_sha256,a.reference)) and planner.SHA.fullmatch(a.bus_report_sha256),'TRANSIT_EXECUTION_REFERENCE_REQUIRED')
        from dotenv import load_dotenv
        from data.pipelines import run_local_backfill as local,audit_raw_backfill as audit
        load_dotenv(root.parent/'.env',override=False);run=new_run_id()
        decision=execute(root,cfg,base,cur,read_json(a.file_report),bus_run=a.bus_run,bus_pin=a.bus_report_sha256,
                         reference=read_json(a.reference),run=run,registry=local.registry(),raw=local.storage_client(),audit=audit)
        print('REPORT:',root/'storage/.runs/transit_facility_update'/run/'report.json')
    print('TRANSIT FACILITY:',decision['status'])
    print('GTFS READ: False\nGLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0\nSERVICE ELIGIBLE: False')
    return 0


if __name__=='__main__':raise SystemExit(main())
