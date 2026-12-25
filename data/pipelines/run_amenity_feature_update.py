"""Incremental amenity spatial assignment -> existing duplicate and feature policies.

Local review candidate only. No service promotion, raw collection, S3 or Glue writes.
The input review pins exact native artifacts; historical snapshot wrappers stay intact.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import tempfile

KEY = 'handled_record_id'
DATASET = 'amenity_facility_master'
SOURCES = frozenset(('stores', 'hospitals', 'pharmacies', 'culture_artgallery',
                     'culture_hall', 'culture_library', 'culture_museum', 'culture_performingplace'))
NAMES = {'master': 'amenity_facility_master.parquet', 'candidates': 'amenity_duplicate_candidate.parquet',
         'amenity_manifest': 'manifest.json', 'amenity_validation': 'validation_report.json',
         'boundary': 'admin_region_boundary.parquet', 'mapping': 'sgis_admin_mapping.parquet',
         'region_manifest': 'manifest.json', 'region_validation': 'validation_report.json',
         'sgis': None}
PRIOR = {'prior_master': NAMES['master'], 'prior_spatial': 'facility_admin_dong_assignment.parquet',
         'prior_report': 'subway_coordinate_sync_validation_report.json',
         'prior_crosscheck_report': None}
SPATIAL_COLS = [KEY, 'admin_dong_id', 'assignment_status', 'included_in_observed_count',
                'effective_lat', 'effective_lon', 'spatial_status', 'assignment_method',
                'review_reason']
MATCH_COLS = [KEY, 'source_dataset_id', 'source_version', 'source_record_id', 'lat', 'lon',
              'address', 'road_address', 'parcel_address', 'scope_status', 'source_admin_dong_code_raw',
              'coordinate_status', 'source_crs']


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def checked_path(root, name):
    require(isinstance(name, str) and '\\' not in name and ':' not in name,
            'AMENITY_UNSAFE_PATH')
    rel = Path(name)
    p = root / rel
    require(not rel.is_absolute() and '..' not in rel.parts and p.resolve() == p
            and p.is_file() and not p.is_symlink(), 'AMENITY_UNSAFE_PATH')
    require(not any(x in name.casefold() for x in ('security_lights', 'street_lights', 'gtfs', 'cctv', 'emergency_bells')),
            'AMENITY_EXCLUDED_INPUT')
    return p


def verify_review(root, doc):
    root = Path(root).resolve()
    require(isinstance(doc, dict) and set(doc) == {'reviewer', 'review_ref', 'files'}, 'AMENITY_REVIEW_REQUIRED')
    for field, limit in (('reviewer', 100), ('review_ref', 500)):
        require(isinstance(doc[field], str) and 0 < len(doc[field].strip()) <= limit, 'AMENITY_REVIEW_REQUIRED')
    files = doc['files']
    require(isinstance(files, dict) and set(files) in (set(NAMES), set(NAMES) | set(PRIOR)),
            'AMENITY_INPUT_SET_INVALID')
    paths = {}
    for role, entry in files.items():
        require(isinstance(entry, dict) and set(entry) == {'path','sha256','bytes'}
                and isinstance(entry['sha256'], str) and re.fullmatch(r'[0-9a-f]{64}', entry['sha256'])
                and type(entry['bytes']) is int and entry['bytes'] > 0, 'AMENITY_INPUT_PIN_INVALID')
        p = checked_path(root, entry['path'])
        expected = (NAMES | PRIOR)[role]
        require((p.name == expected if expected else p.suffix.lower() == ('.json' if role == 'prior_crosscheck_report' else '.zip'))
                and p.stat().st_size == entry['bytes'] and sha(p) == entry['sha256'], 'AMENITY_INPUT_HASH_MISMATCH')
        paths[role] = p
    require(len(set(paths.values())) == len(paths), 'AMENITY_DUPLICATE_INPUT_PATH')
    return paths


def validate_native(root, paths, kind, outputs):
    m = read(paths[kind+'_manifest']); v = read(paths[kind+'_validation'])
    ds = 'amenity_reference' if kind == 'amenity' else 'region_master'
    rid = m.get('run_id')
    require(isinstance(rid, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,150}',rid)
            and m.get('dataset_id') == v.get('dataset_id') == ds and v.get('run_id') == rid,
            'AMENITY_NATIVE_RUN_MISMATCH')
    require(paths[kind+'_manifest'].parent == paths[kind+'_validation'].parent ==
            root/'validation'/ds/'handling/runs'/rid, 'AMENITY_NATIVE_CONTROL_SCOPE_INVALID')
    require(v.get('status') in ('PASS','WARNING') and
            all(v.get(k) == 'PASS' for k in ('file_integrity','lineage_integrity','pytest_status')),
            'AMENITY_NATIVE_QUALITY_REQUIRED')
    if kind == 'region':
        require(v.get('reproducibility') == 'PASS', 'AMENITY_BOUNDARY_REPRODUCIBILITY_REQUIRED')
    entries = m.get('outputs', [])
    require(isinstance(entries,list) and len(entries) == len({e['path'] for e in entries}),
            'AMENITY_NATIVE_OUTPUT_SET_INVALID')
    for role in outputs:
        p = paths[role]
        require(p.parent == root/'storage/processed/.staging'/ds/'runs'/rid,
                'AMENITY_NATIVE_OUTPUT_SCOPE_INVALID')
        rel = p.relative_to(root).as_posix()
        require(any(e == {'path':rel,'sha256':sha(p),'bytes':p.stat().st_size} for e in entries),
                'AMENITY_NATIVE_OUTPUT_NOT_BOUND')
    return rid


def reusable_spatial(master, old_master, prior, codes):
    """Reuse only rows with exact spatial-relevant source equality and pinned prior coverage."""
    import pandas as pd
    for frame in (master,old_master,prior):
        require(frame[KEY].notna().all() and frame[KEY].is_unique, 'AMENITY_SPATIAL_KEY_INVALID')
    require(set(old_master[KEY]) == set(prior[KEY]), 'AMENITY_PRIOR_SPATIAL_COVERAGE_MISMATCH')
    a,b = master.set_index(KEY), old_master.set_index(KEY)
    ids = a.index.intersection(b.index)
    x,y = a.loc[ids,MATCH_COLS[1:]], b.loc[ids,MATCH_COLS[1:]]
    equal = (x.eq(y) | (x.isna() & y.isna())).fillna(False).all(axis=1)
    sp = prior.set_index(KEY)
    # The original coordinates are retained separately from reviewed corrections.
    for col in ('lat','lon'):
        left,right = b[col],sp[col].reindex(b.index)
        require((left.eq(right) | (left.isna() & right.isna())).fillna(False).all(),
                'AMENITY_PRIOR_ORIGINAL_COORDINATES_MISMATCH')
    inc = sp.included_in_observed_count
    require(inc.notna().all() and pd.api.types.is_bool_dtype(inc), 'AMENITY_PRIOR_COUNT_FLAG_INVALID')
    require(sp.loc[inc,'admin_dong_id'].notna().all() and
            set(sp.admin_dong_id.dropna()).issubset(codes), 'AMENITY_PRIOR_ADMIN_CODE_INVALID')
    require(sp.assignment_status.eq('ASSIGNED').eq(sp.admin_dong_id.notna()).all()
            and not (inc & ~sp.assignment_status.eq('ASSIGNED')).any(), 'AMENITY_PRIOR_ASSIGNMENT_INVALID')
    require(sp.loc[inc,['effective_lat','effective_lon']].notna().all().all(), 'AMENITY_PRIOR_EFFECTIVE_COORDINATE_INVALID')
    return sp.loc[ids[equal],SPATIAL_COLS[1:]].reset_index()


def assign_one(row, geo, sgis_geo, mapping, projected, transform, *, classify, apply_policy, evaluate):
    """Reuse the existing strict-interior and conservative SGIS fallback decisions."""
    import shapely
    x,y = row['lon'],row['lat']
    codes, shapes, tree, _ = geo
    status, candidates = classify(x,y,codes,shapes,tree)
    code, assignment, included, reason = apply_policy(DATASET,row['source_dataset_id'],status,candidates)
    method = 'PRIMARY_STRICT_INTERIOR' if code else 'NONE'
    if status == 'NO_COVER':
        sc,sg,st = sgis_geo
        ss, hits = classify(x,y,sc,sg,st)
        distances = {}
        # Nationwide records far from Seoul do not need all 427 distance calculations.
        if ss == 'UNIQUE_INTERIOR':
            pt = shapely.Point(*transform(x,y))
            distances = {c:g.distance(pt) for c,g in projected.items()}
        d = evaluate(row,status,ss,hits,mapping,distances,accept_dual_coordinate_scope=False)
        if d['crosscheck_status'] == 'ASSIGNED_SGIS_FALLBACK':
            code,assignment,included,reason = d['proposed_admin_dong_id'],'ASSIGNED',True,None
            require(code in codes,'AMENITY_FALLBACK_CODE_INVALID')
            method = 'SGIS_FALLBACK'
        else:
            reason = d['crosscheck_status']
    return {KEY:row[KEY],'admin_dong_id':code,'assignment_status':assignment,
            'included_in_observed_count':included,'effective_lat':y,'effective_lon':x,
            'spatial_status':status,'assignment_method':method,'review_reason':reason}


def spatial_update(master, paths, *, read_parquet):
    import pandas as pd
    from shapely.ops import transform as geom_transform
    from pyproj import Transformer
    from data.integration.admin_spatial_join import diagnose, assign, crosscheck
    geo = diagnose.read_boundaries(paths['boundary'])
    codes, shapes, _, release = geo
    sgis_geo = crosscheck.read_sgis(paths['sgis'])
    mapping = crosscheck.load_crosswalk(paths['mapping'],set(codes),set(sgis_geo[0]),release)
    tx = Transformer.from_crs(4326,5179,always_xy=True).transform
    projected = {c:geom_transform(tx,g) for c,g in zip(codes,shapes)}
    reused = pd.DataFrame(columns=SPATIAL_COLS)
    if 'prior_master' in paths:
        prior_report = read(paths['prior_report'])
        require(prior_report.get('status') == 'STEP2_VALIDATED' and
                prior_report.get('input_sha256',{}).get('boundary') == sha(paths['boundary']) and
                prior_report.get('output_sha256',{}).get(paths['prior_spatial'].name) == sha(paths['prior_spatial']),
                'AMENITY_PRIOR_SNAPSHOT_NOT_BOUND')
        cross_report = read(paths['prior_crosscheck_report'])
        require(cross_report.get('status') == 'STAGING_VALIDATED' and
                cross_report.get('primary_boundary_release') == release and
                all(cross_report.get('input_sha256',{}).get(paths[k].name) == sha(paths[k])
                    for k in ('boundary','mapping','sgis')), 'AMENITY_PRIOR_GEOGRAPHY_CHANGED')
        old = read_parquet(paths['prior_master'],columns=MATCH_COLS)
        prior = read_parquet(paths['prior_spatial'],filters=[('dataset','=',DATASET)],
                             columns=SPATIAL_COLS+['lat','lon'])
        reused = reusable_spatial(master,old,prior,set(codes))
    pending = master.loc[~master[KEY].isin(reused[KEY]),MATCH_COLS]
    fresh = []
    for row in pending.to_dict('records'):
        # Arrow/pandas may represent missing floats as NaN. Existing policies expect nulls.
        row = {k:None if pd.isna(v) else v for k,v in row.items()}
        fresh.append(assign_one(row,geo,sgis_geo,mapping,projected,tx,
                     classify=diagnose.classify,apply_policy=assign.apply_policy,evaluate=crosscheck.evaluate))
    frames = [f for f in (reused,pd.DataFrame(fresh,columns=SPATIAL_COLS)) if len(f)]
    require(bool(frames),'AMENITY_EMPTY_SPATIAL_RESULT')
    spatial = pd.concat(frames,ignore_index=True).sort_values(KEY).reset_index(drop=True)
    require(spatial[KEY].is_unique and set(spatial[KEY])==set(master[KEY]),'AMENITY_SPATIAL_RECONCILIATION_FAILED')
    return spatial, len(reused), len(fresh)


def feature_chain(master,candidates,spatial,areas):
    """Call existing reviewed policy algorithms, not old snapshot-specific CLI wrappers."""
    import pandas as pd
    from data.integration.amenity_quality import (review_amenity_duplicates as cross,
        review_amenity_same_source as same,review_amenity_remaining as remaining,
        classify_amenity_service as taxonomy,build_amenity_dong_features as aggregate,
        finalize_amenity_handling as final)
    require(len(candidates)>0,'AMENITY_EMPTY_PAIR_SET_REVIEW_REQUIRED')
    require(candidates[['branch_conflict','floor_conflict']].notna().all().all(), 'AMENITY_PAIR_FLAG_INVALID')
    decisions,service,_ = cross.review(master,candidates,spatial)
    pairs,groups,mapping = same.scan_groups(master,service,decisions)
    step2b,_ = same.apply(service,pairs,mapping)
    pd.testing.assert_frame_equal(step2b[service.columns],service)
    pairs2,groups2,mapping2 = remaining.review_groups(master,step2b,pairs)
    step2c,_ = remaining.apply(step2b,pairs2,mapping2)
    pd.testing.assert_frame_equal(step2c[step2b.columns],step2b)
    classes,_ = taxonomy.classify(master)
    classified = taxonomy.attach(step2c,classes)
    long,wide = aggregate.aggregate(classified,areas)
    features,quality = final.build_tables(wide,long)
    # Independent aggregation from individual retained rows, not just wide/long equality.
    selected = classified.loc[classified.included_in_service_count]
    q = quality.set_index(['admin_dong_id','service_category_code'])
    actual = selected.groupby(['admin_dong_id','service_category_code']).agg(
        observed_count=(KEY,'size'), unresolved_duplicate_count=('service_count_unresolved_duplicate','sum'))
    require(set(actual.index).issubset(set(q.index)), 'AMENITY_UNKNOWN_AGGREGATE_KEY')
    for col in actual.columns:
        final.compare(actual[col].reindex(q.index,fill_value=0),q[col],'AMENITY_INDEPENDENT_AGGREGATE_MISMATCH')
    require(len(selected)==int(quality.observed_count.sum()),'AMENITY_COUNT_RECONCILIATION_FAILED')
    return {'amenity_spatial_assignment.parquet':spatial,
            'amenity_duplicate_review.parquet':decisions,
            'amenity_duplicate_review_step2b.parquet':pairs,
            'amenity_duplicate_review_step2c.parquet':pairs2,
            'amenity_service_classified_master.parquet':classified,
            'amenity_dong_features.parquet':features,
            'amenity_dong_feature_quality.parquet':quality}, {
            'counted_facilities':len(selected),'rows':len(master),'unresolved_count':int(quality.unresolved_duplicate_count.sum()),
            'null_count_cells':int(quality.feature_count.isna().sum())}


def run(root,doc,run_id,*,execute=False):
    root = Path(root).resolve()
    require(isinstance(run_id,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,100}',run_id),'AMENITY_RUN_INVALID')
    paths = verify_review(root,doc)
    amenity_run = validate_native(root,paths,'amenity',('master','candidates'))
    region_run = validate_native(root,paths,'region',('boundary','mapping'))
    result = {'scope':'AMENITY_FEATURE_CANDIDATE_NOT_SERVICE_RELEASE','status':'REVIEWED_INPUTS_VERIFIED',
              'run_id':run_id,'amenity_run':amenity_run,'region_run':region_run,'review':doc,
              'service_eligible':False,'checkpoint_advanced':False,'s3_written':False,'rds_written':False,
              'glue_invocations':0,'reproducibility':'NOT_RUN'}
    if not execute:
        return result
    out = root/'storage/.runs/amenity_feature_update'/run_id
    require(out.resolve()==out and not out.exists(),'AMENITY_OUTPUT_SCOPE_INVALID')
    import pandas as pd
    from data.integration.amenity_quality.build_amenity_dong_features import read_areas
    master,candidates = (pd.read_parquet(paths[k]) for k in ('master','candidates'))
    require(master[KEY].notna().all() and master[KEY].is_unique and
            set(master.source_dataset_id)==SOURCES,'AMENITY_MASTER_SCOPE_INVALID')
    spatial,reused,fresh = spatial_update(master,paths,read_parquet=pd.read_parquet)
    areas = read_areas(paths['boundary'],paths['mapping'])
    frames,counts = feature_chain(master,candidates,spatial,areas)
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.amenity-',dir=out.parent) as folder:
        stage = Path(folder)/'result';stage.mkdir()
        refs = {}
        for name,frame in frames.items():
            p=stage/name
            frame.to_parquet(p,index=False)
            pd.testing.assert_frame_equal(pd.read_parquet(p),frame.reset_index(drop=True),check_dtype=False)
            refs[name]={'sha256':sha(p),'bytes':p.stat().st_size,'rows':len(frame)}
        verify_review(root,doc)
        result.update(status='AMENITY_FEATURE_CANDIDATE_PENDING_REVIEW',counts=counts,
                      spatial_reused=reused,spatial_recomputed=fresh,
                      spatial_status_counts=dict(Counter(spatial.spatial_status)),outputs=refs,
                      independent_aggregation_passed=True,parquet_roundtrip_passed=True,
                      limitations=['No new manual coordinate correction; unresolved assignments remain uncounted.',
                                   'Prior spatial reuse is based on operator-pinned historical master and spatial report.',
                                   'No service approval; compare coverage and source editions before publication.'])
        (stage/'report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        require(not out.exists(),'AMENITY_OUTPUT_EXISTS')
        stage.rename(out)
    return result


def main(argv=None):
    from data.common.manifest import new_run_id
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--review',type=Path,required=True)
    p.add_argument('--execute-local',action='store_true')
    a=p.parse_args(argv)
    root=Path(__file__).resolve().parents[1]
    try:
        r=run(root,read(a.review),new_run_id(),execute=a.execute_local)
        print('AMENITY FEATURE UPDATE:',r['status'])
        if a.execute_local:
            print('REPORT:',root/'storage/.runs/amenity_feature_update'/r['run_id']/'report.json')
            print('SPATIAL REUSED:',r['spatial_reused'],'RECOMPUTED:',r['spatial_recomputed'])
        return 0
    except Exception as exc:
        msg=str(exc)
        print('AMENITY FEATURE UPDATE BLOCKED:',msg if re.fullmatch(r'[A-Z_]{3,100}',msg) else type(exc).__name__)
        return 1
    finally:
        print('GLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0\nSERVICE ELIGIBLE: False')


if __name__=='__main__':
    raise SystemExit(main())
