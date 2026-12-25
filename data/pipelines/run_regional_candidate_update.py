"""Compose reviewed regional candidates, preserving unchanged artifacts (#124).

Local-only handoff to publish_regional_candidates. Base assembly already binds
region/housing/rent/safety snapshots. Replace only explicitly pinned outputs.
No fresh-source or service approval is inferred from this composition.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path
import tempfile

from data.pipelines import plan_update_batch as planner
from data.pipelines import publish_regional_candidates as publication

require = planner.require
KEY = 'admin_dong_id'
CODES = ('ACADEMY','BOOKSTORE','CAFE','CONVENIENCE','CULTURE','ENTERTAINMENT','FITNESS','FUEL',
         'GROCERY','HOSPITAL','LAUNDRY','PET_SUPPLIES','PHARMACY','RESTAURANT','SHOPPING','STUDY','VET')
AMENITY_COLS = tuple(c.lower()+'_count' for c in CODES)
TRANSIT_COLS = ('bus_stop_count','subway_station_complex_count')
STATUS = {'amenity': 'AMENITY_FEATURE_CANDIDATE_PENDING_REVIEW',
          'transit': 'OFFICIAL_FACILITY_REVALIDATED_PENDING_REVIEW',
          'crime': 'CRIME_DISTRICT_REFERENCE_PENDING_REVIEW'}
FOLDERS = {'amenity':'amenity_feature_update','transit':'transit_facility_update','crime':'crime_district_update'}
SCOPE = 'LOCAL_REGIONAL_INCREMENTAL_COMPOSITION_NOT_SERVICE_RELEASE'


def run_token(run):
    require(isinstance(run,str) and re.fullmatch(publication.RUN_PATTERN,run),'REGIONAL_RUN_ID_INVALID')
    return run


def merge_entries(*groups):
    result = {}
    for group in groups:
        for e in group:
            require(isinstance(e,dict) and set(e)=={'path','sha256','bytes'} and isinstance(e['path'],str)
                    and planner.SHA.fullmatch(e['sha256']) and type(e['bytes']) is int and e['bytes']>0,
                    'REGIONAL_EVIDENCE_INVALID')
            require(not any(term in e['path'].casefold() for term in planner.EXCLUDED),'REGIONAL_EXCLUDED_EVIDENCE')
            require(e['path'] not in result or result[e['path']]==e,'REGIONAL_EVIDENCE_CONFLICT')
            result[e['path']]=e
    return sorted(result.values(),key=lambda e:e['path'])


def ref(row):
    return {k:row[k] for k in ('path','sha256','bytes')}


def exact_geography(entries, expected):
    for e in expected:
        found = [r for r in entries if Path(r['path']).name==Path(e['path']).name]
        require(found==[e],'REGIONAL_GEOGRAPHY_REBUILD_REQUIRED')


def index(frame):
    require(frame.columns.is_unique and KEY in frame and len(frame)==427 and frame[KEY].notna().all()
            and frame[KEY].is_unique and all(isinstance(x,str) and re.fullmatch(r'11\d{8}',x) for x in frame[KEY]),
            'REGIONAL_DONG_DOMAIN_INVALID')
    require(not any(any(t in str(c).casefold() for t in ('security_lights','street_lights','gtfs')) for c in frame.columns),
            'REGIONAL_EXCLUDED_COLUMN')
    return frame.set_index(KEY)


def counts(series, *, nullable):
    import pandas as pd
    require(pd.api.types.is_integer_dtype(series.dtype) and (nullable or series.notna().all())
            and series.dropna().ge(0).all(),'REGIONAL_COUNT_INVALID')


def update_wide(base, amenity=None, quality=None, transit=None):
    """Exact keyed replacement, retain nulls, stable column order and unrelated fields."""
    import pandas as pd
    old=index(base); result=old.copy()
    require(base.shape==(427,39),'REGIONAL_WIDE_SCHEMA_CHANGED')
    if amenity is not None:
        a=index(amenity)
        require(set(a.index)==set(old.index) and set(AMENITY_COLS)<=set(a.columns)&set(old.columns),'REGIONAL_AMENITY_SCHEMA_CHANGED')
        for version in ('region_code_version','boundary_version'):
            require(version in a and a[version].notna().all() and a[version].nunique()==1,'REGIONAL_AMENITY_VERSION_INVALID')
            if version in old:
                require(old[version].notna().all() and old[version].eq(a[version].reindex(old.index)).all(),'REGIONAL_AMENITY_VERSION_MISMATCH')
        require(quality is not None and len(quality)==427*17 and not quality.duplicated([KEY,'service_category_code']).any()
                and quality[KEY].notna().all() and set(quality[KEY])==set(old.index)
                and set(quality.service_category_code)==set(CODES),'REGIONAL_AMENITY_QUALITY_GRID_INVALID')
        counts(quality.feature_count,nullable=True);counts(quality.observed_count,nullable=False)
        counts(quality.unresolved_duplicate_count,nullable=False)
        require(quality.unresolved_duplicate_count.le(quality.observed_count).all()
                and quality.feature_count.dropna().eq(quality.loc[quality.feature_count.notna(),'observed_count']).all(),
                'REGIONAL_AMENITY_QUALITY_COUNTS_INVALID')
        require(quality.source_coverage_verified.notna().all() and quality.source_coverage_verified.eq(False).all() and quality.source_presence_status.notna().all(),
                'REGIONAL_AMENITY_COVERAGE_POLICY_CHANGED')
        unknown=quality.observed_count.eq(0)&~quality.source_presence_status.eq('ALL_EXPECTED_SOURCES_HAVE_ROWS')
        require(quality.feature_count.isna().eq(unknown).all(),'REGIONAL_AMENITY_NULL_POLICY_CHANGED')
        for code,col in zip(CODES,AMENITY_COLS):
            s=a[col];counts(s,nullable=True)
            q=quality.loc[quality.service_category_code.eq(code)].set_index(KEY)
            for v in ('region_code_version','boundary_version'):
                require(q[v].notna().all() and q[v].eq(a[v].reindex(q.index)).all(),'REGIONAL_AMENITY_QUALITY_VERSION_MISMATCH')
            pd.testing.assert_series_equal(s.sort_index(),q.feature_count.sort_index(),check_dtype=False,check_names=False)
            result[col]=s.reindex(old.index).astype('Int64')
        for col,values in (('available_category_count',result[list(AMENITY_COLS)].notna().sum(axis=1)),
                           ('missing_category_count',result[list(AMENITY_COLS)].isna().sum(axis=1))):
            if col in old:
                result[col]=values.astype(old[col].dtype)
    else:
        require(quality is None,'REGIONAL_AMENITY_PAIR_REQUIRED')
    if transit is not None:
        t=index(transit)
        require(set(t.index)==set(old.index) and set(TRANSIT_COLS)<=set(t.columns)&set(old.columns),'REGIONAL_TRANSIT_SCHEMA_CHANGED')
        for col in TRANSIT_COLS:
            counts(t[col],nullable=False)
            # National-stop refresh does not authorize a change to the official inventory.
            pd.testing.assert_series_equal(old[col].sort_index(),t[col].sort_index(),check_names=False,check_dtype=False)
        counts(t.transit_facility_count,nullable=False)
        require(t.transit_facility_count.eq(t[TRANSIT_COLS[0]]+t[TRANSIT_COLS[1]]).all(),'REGIONAL_TRANSIT_TOTAL_INVALID')
        if 'transit_facility_count' in old:
            pd.testing.assert_series_equal(old.transit_facility_count.sort_index(),t.transit_facility_count.sort_index(),check_names=False,check_dtype=False)
    return result.reset_index()[base.columns]


def verify_review(root, spec):
    from data.common.manifest import file_entry,read_json
    from data.common.promotion import safe,verify
    require(isinstance(spec,dict) and set(spec)=={'base','updates','reviewer','review_ref'},'REGIONAL_REVIEW_REQUIRED')
    require(all(isinstance(spec[k],str) and 0<len(spec[k].strip())<=n for k,n in [('reviewer',100),('review_ref',500)]),'REGIONAL_REVIEW_REQUIRED')
    base=spec['base']; require(set(base)=={'run_id','sha256'} and planner.SHA.fullmatch(base['sha256']),'REGIONAL_BASE_PIN_INVALID')
    bp=safe(root,f"storage/.runs/handling_integration/{run_token(base['run_id'])}/manifest.json")
    be=file_entry(bp,root);require(be['sha256']==base['sha256'],'REGIONAL_BASE_PIN_MISMATCH')
    doc=read_json(bp)
    rows=publication.snapshot_plan(doc,base['run_id'],include_safety_aggregates=True)
    require(doc.get('scope')=='LOCAL_CANDIDATE_ASSEMBLY_NOT_SERVICE_RELEASE' and doc.get('housing_policy_status')=='DRAFT','REGIONAL_BASE_SCOPE_INVALID')
    evidence=merge_entries([be],doc['inputs'],doc['outputs']); verify(root,evidence)
    tables={r['dataset_id']:r for r in rows}
    geo=[ref(tables[k]) for k in ('admin_region_master','admin_region_boundary')]
    require(isinstance(spec['updates'],dict) and set(spec['updates'])<=set(STATUS),'REGIONAL_UPDATE_SCOPE_INVALID')
    reports={}; selected={}; extra=[]
    for kind,pin in spec['updates'].items():
        require(set(pin)=={'run_id','sha256'} and planner.SHA.fullmatch(pin['sha256']),'REGIONAL_UPDATE_PIN_INVALID')
        folder=safe(root,f"storage/.runs/{FOLDERS[kind]}/{run_token(pin['run_id'])}")
        control=file_entry(folder/'report.json',root)
        require(control['sha256']==pin['sha256'],'REGIONAL_UPDATE_PIN_MISMATCH')
        report=read_json(folder/'report.json')
        require(report.get('run_id')==pin['run_id'] and report.get('status')==STATUS[kind]
                and report.get('service_eligible') is False and report.get('s3_written') is False
                and report.get('rds_written') is False and report.get('glue_invocations')==0,'REGIONAL_UPDATE_REPORT_INVALID')
        if kind=='amenity':
            from data.pipelines import run_amenity_feature_update as native
            require(report.get('independent_aggregation_passed') is True and report.get('parquet_roundtrip_passed') is True,'REGIONAL_AMENITY_VALIDATION_REQUIRED')
            native.verify_review(root,report['review'])
            inputs=list(report['review']['files'].values())
            exact_geography(inputs,[geo[1]])
            for name in ('amenity_dong_features.parquet','amenity_dong_feature_quality.parquet'):
                e=file_entry(safe(root,(folder/name).relative_to(root).as_posix()),root)
                stated=report['outputs'][name]
                require(all(stated[k]==e[k] for k in ('sha256','bytes')),'REGIONAL_AMENITY_OUTPUT_CHANGED')
                selected[name]=e
        else:
            inputs=merge_entries(report['inputs'])
            exact_geography(inputs,geo if kind=='crime' else [geo[1]])
            verify(root,inputs)
            name='crime_district_reference.parquet' if kind=='crime' else 'transit_admin_dong_features.parquet'
            e=report['output']
            require(e['path']==(folder/name).relative_to(root).as_posix(),'REGIONAL_UPDATE_OUTPUT_SCOPE_INVALID')
            require(report.get('districts')==25 if kind=='crime' else report.get('national_candidates_counted')==0 and report.get('official_inventory_refreshed') is False and report.get('gtfs_read') is False,'REGIONAL_UPDATE_POLICY_CHANGED')
            selected[name]=e
        reports[kind]=control; extra.append(control)
    evidence=merge_entries(evidence,extra,list(selected.values()));verify(root,evidence)
    return doc,tables,reports,selected,evidence


def compose(root,spec,run,*,execute=False):
    from data.common.manifest import file_entry,now_kst,write_json_atomic
    from data.common.promotion import safe,verify
    import pandas as pd
    import pyarrow.parquet as pq
    root=Path(root).resolve();run_token(run)
    base,tables,reports,selected,evidence=verify_review(root,spec)
    def read(e):return pd.read_parquet(safe(root,e['path']))
    def table_ref(e,keys):
        p=safe(root,e['path']);m=pq.ParquetFile(p).metadata;k=pd.read_parquet(p,columns=keys)
        require(m.num_rows>0 and k.notna().all().all() and not k.duplicated(keys).any(),'REGIONAL_TABLE_KEY_INVALID')
        return {**e,'rows':m.num_rows,'columns':m.num_columns,'key':keys}
    for row in tables.values():
        actual=table_ref(ref(row),row['key'])
        require(all(actual[k]==row[k] for k in actual),'REGIONAL_BASE_TABLE_MISMATCH')
    wide=read(tables['admin_dong_features'])
    domain=set(index(wide).index)
    require(wide.shape==(427,39) and set((*AMENITY_COLS,*TRANSIT_COLS))<=set(wide.columns),
            'REGIONAL_BASE_WIDE_SCHEMA_REVIEW_REQUIRED')
    for name in ('admin_region_master','admin_region_boundary'):
        area=pd.read_parquet(safe(root,tables[name]['path']),columns=[KEY])
        require(set(index(area).index)==domain,'REGIONAL_BASE_GEOGRAPHY_MISMATCH')
    if not selected:
        verify(root,evidence)
        return {'status':'NO_REGIONAL_REPLACEMENTS','run_id':base['run_id'],'service_eligible':False,'glue_invocations':0}
    a=read(selected['amenity_dong_features.parquet']) if 'amenity' in reports else None
    q=read(selected['amenity_dong_feature_quality.parquet']) if 'amenity' in reports else None
    t=read(selected['transit_admin_dong_features.parquet']) if 'transit' in reports else None
    result=update_wide(wide,a,q,t)
    changed=[];refs={k:{kk:vv for kk,vv in row.items() if kk not in ('dataset_id','domain','storage_status')} for k,row in tables.items()}
    if q is not None:
        e=selected['amenity_dong_feature_quality.parquet'];old=tables['amenity_dong_feature_quality']
        require(pq.read_schema(safe(root,e['path'])).equals(pq.read_schema(safe(root,old['path'])),check_metadata=False),'REGIONAL_AMENITY_QUALITY_SCHEMA_CHANGED')
        refs['amenity_dong_feature_quality']=table_ref(e,[KEY,'service_category_code'])
    if 'crime' in reports:
        from data.pipelines.safety_snapshot_adapters import validate_table
        e=selected['crime_district_reference.parquet'];old=tables['crime_district_reference'];p=safe(root,e['path'])
        require(pq.read_schema(p).equals(pq.read_schema(safe(root,old['path'])),check_metadata=False),'REGIONAL_CRIME_SCHEMA_CHANGED')
        cols=pq.read_table(p,columns=['record_id','admin_dong_id','safety_score','service_eligible','crime_count']).to_pydict()
        validate_table('crime_district_reference',cols,set(wide[KEY]))
        rows=pd.read_parquet(p,columns=['sigungu_code_candidate','crime_major','crime_minor'])
        master=pd.read_parquet(safe(root,tables['admin_region_master']['path']),columns=['sigungu_code'])
        require(len(set(master.sigungu_code))==25 and set(rows.sigungu_code_candidate)==set(master.sigungu_code)
                and not rows.duplicated().any() and rows.groupby(['crime_major','crime_minor']).size().eq(25).all(),'REGIONAL_CRIME_DISTRICT_GRID_INVALID')
        refs['crime_district_reference']=table_ref(e,['record_id'])
    for key in refs:
        if refs[key]['sha256']!=tables[key]['sha256']:changed.append(key)
    try:
        pd.testing.assert_frame_equal(result,wide,check_dtype=False,check_exact=True)
        wide_changed=False
    except AssertionError:
        wide_changed=True
    if wide_changed:changed.append('admin_dong_features')
    summary={'status':'REGIONAL_REPLACEMENTS_REVIEWED' if changed else 'NO_REGIONAL_TABLE_CHANGES','changed_tables':sorted(changed),
             'unchanged_tables':sorted(set(tables)-set(changed)),'base_assembly':base['run_id'],
             'service_eligible':False,'fresh_source_binding_verified':False,'glue_invocations':0}
    if not execute or not changed:return summary
    # Use the existing publisher contract; keep exact prior evidence, not a new provenance claim.
    out=safe(root,f'storage/.runs/handling_integration/{run}');require(not out.exists(),'REGIONAL_OUTPUT_EXISTS')
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='regional-',dir=out.parent) as tmp:
        stage=Path(tmp)/'result';stage.mkdir()
        p=stage/'admin_dong_features_candidate.parquet'
        # Preserve original bytes for unchanged wide table, avoiding needless S3 upload.
        if wide_changed:
            result.to_parquet(p,index=False,compression='zstd')
            pd.testing.assert_frame_equal(result,pd.read_parquet(p))
            require(pq.read_schema(p).equals(pq.read_schema(safe(root,tables['admin_dong_features']['path'])),check_metadata=False),'REGIONAL_WIDE_TYPE_REVIEW_REQUIRED')
        else:
            import shutil
            shutil.copyfile(safe(root,tables['admin_dong_features']['path']),p)
        e=file_entry(p,root);e['path']=(out/p.name).relative_to(root).as_posix()
        refs['admin_dong_features']={**e,'rows':427,'columns':39,'key':[KEY]}
        latest={**base,'run_id':run,'created_at':now_kst(),'inputs':evidence,'outputs':[e],
                'candidate_tables':refs,'incremental_composition':{'scope':SCOPE,'base_assembly':base['run_id'],
                  'review':spec,'reports':reports,'changed_tables':sorted(changed),'fresh_source_binding_verified':False},
                'blockers':[*base.get('blockers',[]),'INCREMENTAL_CANDIDATE_REQUIRES_INDEPENDENT_REVIEW']}
        publication.snapshot_plan(latest,run,include_safety_aggregates=True)
        verify(root,evidence);verify_review(root,spec)
        write_json_atomic(stage/'manifest.json',latest);require(not out.exists(),'REGIONAL_OUTPUT_EXISTS');stage.rename(out)
    return {**summary,'status':'REGIONAL_CANDIDATE_ASSEMBLED','run_id':run}


def main(argv=None):
    from data.common.manifest import file_entry,read_json,new_run_id,write_json_atomic
    from data.common.promotion import safe
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--base-assembly');p.add_argument('--amenity-run');p.add_argument('--transit-run');p.add_argument('--crime-run')
    p.add_argument('--reviewed-by');p.add_argument('--review-ref');p.add_argument('--binding',type=Path);p.add_argument('--binding-sha256');p.add_argument('--execute-local',action='store_true')
    a=p.parse_args(argv);root=planner.DATA.resolve()
    if a.binding:
        require(not any((a.base_assembly,a.amenity_run,a.transit_run,a.crime_run,a.reviewed_by,a.review_ref)),'REGIONAL_AMBIGUOUS_ARGUMENTS')
        spec=read_json(a.binding);require(planner.digest(spec)==a.binding_sha256,'REGIONAL_BINDING_DIGEST_MISMATCH')
    else:
        require(not a.execute_local and a.base_assembly and not a.binding_sha256,'REGIONAL_BINDING_REQUIRED')
        run_token(a.base_assembly)
        def pin(folder,run,name):
            e=file_entry(safe(root,f'storage/.runs/{folder}/{run_token(run)}/{name}'),root)
            return {'run_id':run,'sha256':e['sha256']}
        spec={'base':pin('handling_integration',a.base_assembly,'manifest.json'),'updates':{},
              'reviewer':a.reviewed_by,'review_ref':a.review_ref}
        for kind in STATUS:
            run=getattr(a,kind+'_run')
            if run:spec['updates'][kind]=pin(FOLDERS[kind],run,'report.json')
    result=compose(root,spec,new_run_id(),execute=a.execute_local)
    print('REGIONAL UPDATE:',result['status']);print('CHANGED TABLES:',result.get('changed_tables',[]));print('ASSEMBLY RUN:',result.get('run_id',result.get('base_assembly')))
    if not a.binding and result['status']=='REGIONAL_REPLACEMENTS_REVIEWED':
        path=root/'storage/.runs/regional_candidate_update'/new_run_id()/'binding.json'
        print('BINDING:',write_json_atomic(path,spec));print('BINDING SHA256:',planner.digest(spec))
    print('GLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0\nSERVICE ELIGIBLE: False');return 0


if __name__=='__main__':raise SystemExit(main())
