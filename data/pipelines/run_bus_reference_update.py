"""Changed national bus stops -> native bus reference candidates (#124).

No route activation, GTFS, admin-dong counts, S3 writes or service promotion.
The route edition is a separately reviewed, hash-pinned local preprocessing run.
"""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import tempfile

from data.pipelines import plan_update_batch as planner, run_file_source_update as files

require = planner.require
NAMES = ('bus_stop_master', 'bus_route_master', 'bus_route_node_master',
         'bus_route_stop', 'bus_stop_crosswalk_candidate')
FK = {'bus_route_stop': {'route_key':'bus_route_master', 'route_node_key':'bus_route_node_master'},
      'bus_stop_crosswalk_candidate': {'route_node_key':'bus_route_node_master', 'stop_key':'bus_stop_master'}}
NATURAL = {'bus_stop_master':('stop_id',), 'bus_route_master':('route_id',),
           'bus_route_node_master':('node_id',), 'bus_route_stop':('route_key','stop_sequence'),
           'bus_stop_crosswalk_candidate':('route_node_key','stop_key')}


def select(config, baseline, current, report):
    plan = files.plan(config, baseline, current)
    require(all(report.get(k)==plan[k] for k in ('baseline_sha256','current_sha256','sources')),
            'BUS_FILE_REPORT_SCOPE_MISMATCH')
    require(report.get('scope') == plan['scope'] and report.get('service_eligible') is False
            and report.get('s3_written') is False and report.get('checkpoint_advanced') is False,
            'BUS_FILE_REPORT_INVALID')
    selected = plan['sources']['bus_stops']
    if selected['status'] == 'UNCHANGED':
        return None
    require(selected['status'] in ('INITIAL_REVIEW_REQUIRED','CHANGED_REVIEW_REQUIRED'), 'BUS_SOURCE_BLOCKED')
    require(report.get('status') == 'FILE_PREPROCESSING_PENDING_HANDLING_REVIEW', 'BUS_FILE_PREPROCESSING_REQUIRED')
    completed = report.get('completed',{}).get('bus_stops')
    require(isinstance(completed,dict) and set(completed['outputs']) == {'bus_stops'}, 'BUS_FILE_PREPROCESSING_REQUIRED')
    evidence, output = completed['source'], completed['outputs']['bus_stops']
    require(evidence.get('source')=='bus_stops' and evidence.get('raw_manifest_key')==selected['key']
            and evidence.get('fingerprint')==selected['fingerprint'], 'BUS_SOURCE_BINDING_MISMATCH')
    # A changed route source must be processed independently, not replaced by a stale reference.
    changes=planner.plan(config,baseline,current)
    require(not set(changes['changed_sources']) & {'seoul_bus_routes','transit_reference_local'},
            'BUS_ROUTE_EDITION_CHANGED_REVIEW_REQUIRED')
    require(output.get('quality') in ('PASS','WARNING') and type(output.get('rows')) is int
            and output['rows']>0, 'BUS_PREPROCESS_OUTPUT_INVALID')
    return selected,completed


def read_preprocessed(root, name, run, pin):
    """Read exact selected native output; do not require unrelated subway/fare datasets."""
    import pyarrow.parquet as pq
    from data.common.manifest import file_entry, read_json
    from data.common.promotion import safe, token, verify
    from data.handling.transport.input_contract import REQUIRED, KEYS
    require(name in ('bus_stops','bus_routes'), 'BUS_INPUT_DATASET_INVALID')
    folder=safe(root,f'storage/interim/transport/d06_d07_d08/runs/{token(run)}/{name}')
    mp=folder/'manifest.json'; entry=file_entry(mp,root)
    require(entry['sha256']==pin, 'BUS_INPUT_MANIFEST_HASH_MISMATCH')
    m,s,v=[read_json(folder/n) for n in ('manifest.json','schema.json','validation_report.json')]
    require(all(d.get('dataset_id')==name for d in (m,s,v)) and m.get('run_id')==run
            and m.get('limit') is None and v.get('limited_test') is None
            and m.get('status') in ('success','partial') and v.get('result') in ('PASS','WARNING')
            and v.get('reconciliation_difference')==0, 'BUS_INPUT_QUALITY_INVALID')
    manifest_files=m['files']; indexed={e['path']:e for e in manifest_files}
    require(len(indexed)==len(manifest_files), 'BUS_DUPLICATE_INPUT_FILE')
    names=(name+'_cleaned.parquet','schema.json','validation_report.json')
    require(all(n in indexed for n in names), 'BUS_INPUT_FILE_MISSING')
    verify(folder,[indexed[n] for n in names])
    table=pq.read_table(folder/names[0]); table.validate(full=True)
    require(set(table.column_names)==set(s['output_columns']) and
            set(REQUIRED[name].split()+['record_id','source_version','quality_status','source_dataset_id']) <= set(table.column_names),
            'BUS_INPUT_SCHEMA_INVALID')
    require(table.num_rows==v['accepted']==v['output_records']>0 and v['input_records']==sum(v[k] for k in ('accepted','rejected','duplicate','out_of_scope')),
            'BUS_INPUT_COUNT_MISMATCH')
    rows=table.to_pylist(); validate_input_rows(rows,name,KEYS[name],m['source_version'])
    entries=[entry,*[file_entry(folder/n,root) for n in names]]
    verify(root,entries); verify(folder,[indexed[n] for n in names])
    return rows,entries,m


def validate_input_rows(rows,name,keys,version):
    require(isinstance(version,str) and version.startswith('sha256:') and planner.SHA.fullmatch(version[7:]), 'BUS_SOURCE_VERSION_INVALID')
    require(bool(rows),'BUS_INPUT_EMPTY')
    ids=set(); natural=set()
    for row in rows:
        rid=row['record_id']; key=tuple(row[k] for k in keys)
        require(isinstance(rid,str) and bool(rid) and rid not in ids and all(x is not None and x!='' for x in key)
                and key not in natural and row['source_version']==version and row['source_dataset_id']==name
                and row['quality_status'] in ('PASS','WARNING'), 'BUS_INPUT_LINEAGE_OR_KEY_INVALID')
        if name=='bus_routes':
            require(type(row['stop_sequence']) is int and row['stop_sequence']>0 and bool(row['stop_id']), 'BUS_ROUTE_SEQUENCE_INVALID')
        ids.add(rid); natural.add(key)


def build(stops,routes,builder):
    """Reuse native ID/crosswalk logic. Independently reconcile all output FKs and lineage."""
    inputs={'bus_stops':{r['record_id'] for r in stops},'bus_routes':{r['record_id'] for r in routes}}
    tables={n:[] for n in NAMES}; ids={n:set() for n in NAMES}; edges=[]
    def emit(name,key,row,refs):
        require(name in tables and isinstance(key,str) and bool(key) and key not in ids[name] and refs,
                'BUS_OUTPUT_KEY_INVALID')
        ids[name].add(key); tables[name].append(dict(row,handled_record_id=key))
        for source,record in refs:
            edges.append((name,key,source,record))
    builder(stops,routes,emit)
    expected={'bus_stop_master':len(stops),'bus_route_stop':len(routes),
              'bus_route_master':len({r['route_id'] for r in routes}),
              'bus_route_node_master':len({r['stop_id'] for r in routes})}
    require(all(len(tables[n])==v for n,v in expected.items()),'BUS_OUTPUT_COUNT_MISMATCH')
    for name,rows in tables.items():
        keyset=set()
        for row in rows:
            key=tuple(row[k] for k in NATURAL[name]); require(key not in keyset,'BUS_OUTPUT_NATURAL_KEY_DUPLICATE'); keyset.add(key)
            for col,parent in FK.get(name,{}).items():
                val=row.get(col)
                nullable=name=='bus_stop_crosswalk_candidate' and col=='stop_key' and row['mapping_status']=='UNMATCHED'
                require((val is None and nullable) or val in ids[parent], 'BUS_OUTPUT_FK_INVALID')
            if name=='bus_stop_crosswalk_candidate':
                require(row['mapping_status'] in ('UNMATCHED','CORROBORATED_CANDIDATE','MULTIPLE_CORROBORATED_CANDIDATES','WEAK_CANDIDATE'), 'BUS_CROSSWALK_POLICY_INVALID')
                require((row.get('stop_key') is None)==(row['mapping_status']=='UNMATCHED'), 'BUS_CROSSWALK_TARGET_INVALID')
        rows.sort(key=lambda r:r['handled_record_id'])
    groups={}
    for row in tables['bus_stop_crosswalk_candidate']:
        groups.setdefault(row['route_node_key'],[]).append(row)
    require(set(groups)==ids['bus_route_node_master'], 'BUS_CROSSWALK_COVERAGE_MISMATCH')
    for rows in groups.values():
        n=0 if rows[0]['mapping_status']=='UNMATCHED' else len(rows)
        require((n>0 or len(rows)==1) and all(r['candidate_count']==n for r in rows), 'BUS_CROSSWALK_COUNT_MISMATCH')
    domain=inputs|ids
    require(len(edges)==len(set(edges)) and all(r in domain.get(src,set()) for _,_,src,r in edges), 'BUS_LINEAGE_INVALID')
    # Every output has lineage, and all input records are represented.
    require({(n,k) for n,k,_,_ in edges}=={(n,k) for n,keys in ids.items() for k in keys},'BUS_OUTPUT_LINEAGE_INCOMPLETE')
    require(all({r for _,_,src,r in edges if src==n}==keys for n,keys in inputs.items()), 'BUS_INPUT_LINEAGE_INCOMPLETE')
    return tables,sorted(edges)


def execute(root, config, baseline, current, report, *, route_run, route_pin, reviewed_by, review_ref, run, registry, raw, audit):
    from data.common.manifest import file_entry, write_json_atomic
    from data.common.promotion import safe, token, verify
    selected=select(config,baseline,current,report)
    if selected is None:
        return {'status':'BUS_SOURCE_UNCHANGED','s3_written':False,'glue_invocations':0,'rds_written':False,'service_eligible':False}
    selection,completed=selected
    require(all(isinstance(v,str) and 0<len(v.strip())<=lim for v,lim in ((reviewed_by,100),(review_ref,500))) and planner.SHA.fullmatch(route_pin or ''), 'BUS_ROUTE_REVIEW_REQUIRED')
    evidence=files.verify_source('bus_stops',selection,current,registry,raw,audit)
    require(evidence==completed['source'], 'BUS_LIVE_SOURCE_CHANGED')
    review=files.validate_review(completed['review'],'bus_stops',evidence,initial=selection['status']=='INITIAL_REVIEW_REQUIRED')
    output=completed['outputs']['bus_stops']
    stops,stop_entries,stop_m=read_preprocessed(root,'bus_stops',output['run_id'],output['manifest']['sha256'])
    require(output['manifest']==stop_entries[0] and len(stops)==output['rows'] and
            stop_m['source_sha256']==evidence['raw_file']['sha256'], 'BUS_FILE_PREPROCESS_BINDING_MISMATCH')
    routes,route_entries,route_m=read_preprocessed(root,'bus_routes',route_run,route_pin)
    # No implicit union with non-Seoul inputs or replacement of official NODE_ID inventory.
    require(all(r['city_name'] and str(r['city_name']).startswith('서울') for r in stops),'BUS_SEOUL_SCOPE_REQUIRED')
    from data.handling.transport.handle_bus_network import build_bus
    from data.handling.transport.contracts import SCHEMAS
    import pyarrow as pa
    import pyarrow.parquet as pq
    tables,edges=build(stops,routes,build_bus)
    entries=stop_entries+route_entries
    verify(root,entries)
    out=safe(root,f'storage/.runs/bus_reference_update/{token(run)}')
    require(not out.exists(),'BUS_OUTPUT_EXISTS'); out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='bus-',dir=out.parent) as temp:
        stage=Path(temp)/'result'; stage.mkdir(); outputs=[]
        def save_table(name,table):
            p=stage/name; pq.write_table(table,p,compression='zstd')
            require(pq.read_table(p).equals(table),'BUS_PARQUET_ROUNDTRIP_FAILED')
            ref=file_entry(p,root); ref['path']=(out/name).relative_to(root).as_posix(); outputs.append(ref)
        for name,rows in tables.items():
            save_table(name+'.parquet',pa.Table.from_pylist(rows,schema=SCHEMAS[name]))
        lineage_schema=pa.schema([(n,pa.string()) for n in ('output_file','handled_record_id','input_file','input_record_id','relation_type')])
        paths={'bus_stops':stop_entries[1]['path'],'bus_routes':route_entries[1]['path']}
        def rel(name):return (out/(name+'.parquet')).relative_to(root).as_posix()
        lineage=[dict(output_file=rel(n),handled_record_id=k,input_file=paths[src] if src in paths else rel(src),input_record_id=r,relation_type='SOURCE_RECORD') for n,k,src,r in edges]
        save_table('lineage.parquet',pa.Table.from_pylist(lineage,schema=lineage_schema))
        result={'status':'BUS_REFERENCE_CANDIDATES_PENDING_REVIEW','run_id':run,'source':evidence,'source_review':review,
                'route_review':{'run_id':route_run,'manifest_sha256':route_pin,'reviewed_by':reviewed_by,'review_ref':review_ref,
                                'source_version':route_m['source_version'],'reference_period':route_m.get('source_reference_period')},
                'inputs':entries,'outputs':outputs,'rows':{n:len(v) for n,v in tables.items()},'lineage_rows':len(edges),
                'crosswalk_statuses':dict(Counter(r['mapping_status'] for r in tables['bus_stop_crosswalk_candidate'])),
                'gtfs_read':False,'routing_eligible':False,'official_inventory_updated':False,'admin_dong_features_updated':False,
                'reproducibility':'NOT_RUN','checkpoint_advanced':False,'s3_written':False,'glue_invocations':0,'rds_written':False,'service_eligible':False}
        verify(root,entries)
        require(files.verify_source('bus_stops',selection,current,registry,raw,audit)==evidence,'BUS_SOURCE_CHANGED_DURING_HANDLING')
        write_json_atomic(stage/'report.json',result); stage.rename(out)
    return result


def main(argv=None):
    from data.common.manifest import read_json,new_run_id
    p=argparse.ArgumentParser(description=__doc__)
    for n in ('baseline','current','file-report'):p.add_argument('--'+n,type=Path,required=True)
    p.add_argument('--route-run');p.add_argument('--route-manifest-sha256');p.add_argument('--reviewed-by');p.add_argument('--review-ref');p.add_argument('--execute-local',action='store_true')
    a=p.parse_args(argv);root=planner.DATA.resolve()
    cfg=read_json(root/'configs/update_dependencies.json');base,cur,report=map(read_json,(a.baseline,a.current,a.file_report))
    choice=select(cfg,base,cur,report)
    if choice is None: print('BUS REFERENCE: UNCHANGED | PROCESSORS: 0')
    elif not a.execute_local: print('BUS REFERENCE: REVIEWED_ROUTE_REFERENCE_REQUIRED | PROCESSORS: 0')
    else:
        if not all((a.route_run,a.route_manifest_sha256,a.reviewed_by,a.review_ref)):p.error('Explicit route edition and review required')
        from dotenv import load_dotenv
        from data.pipelines import run_local_backfill as local,audit_raw_backfill as audit
        load_dotenv(root.parent/'.env',override=False);run=new_run_id()
        result=execute(root,cfg,base,cur,report,route_run=a.route_run,route_pin=a.route_manifest_sha256,
                       reviewed_by=a.reviewed_by,review_ref=a.review_ref,run=run,registry=local.registry(),raw=local.storage_client(),audit=audit)
        print('BUS REFERENCE:',result['status']);print('REPORT:',root/'storage/.runs/bus_reference_update'/run/'report.json')
    print('GLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0\nSERVICE ELIGIBLE: False')
    return 0


if __name__=='__main__':raise SystemExit(main())
