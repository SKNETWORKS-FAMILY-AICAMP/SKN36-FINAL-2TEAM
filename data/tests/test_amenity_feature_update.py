import hashlib
import json
from copy import deepcopy

import pandas as pd
import pytest

from data.pipelines import run_amenity_feature_update as u


def pin(p, root):
    return {'path':p.relative_to(root).as_posix(),'bytes':p.stat().st_size,'sha256':u.sha(p)}


def make_review(root):
    files={}
    for k,name in u.NAMES.items():
        p=root/k/(name or 'sgis.zip')
        p.parent.mkdir(parents=True)
        p.write_text(k,encoding='utf-8')
        files[k]=pin(p,root)
    return {'reviewer':'reviewer','review_ref':'reviewed exact artifacts','files':files}


def test_review_and_hash(tmp_path):
    doc=make_review(tmp_path)
    paths=u.verify_review(tmp_path,doc)
    assert set(paths)==set(u.NAMES)
    paths['mapping'].write_text('corrupted',encoding='utf-8')
    with pytest.raises(ValueError,match='AMENITY_INPUT_HASH_MISMATCH'):
        u.verify_review(tmp_path,doc)


@pytest.mark.parametrize('role,path', [('sgis','../sgis.zip'),('master','security_lights/amenity_facility_master.parquet')])
def test_unsafe_input(tmp_path,role,path):
    doc=make_review(tmp_path)
    doc['files'][role]['path']=path
    with pytest.raises(ValueError,match='AMENITY_UNSAFE_PATH|AMENITY_EXCLUDED_INPUT'):
        u.verify_review(tmp_path,doc)


def test_prior_requires_complete_set(tmp_path):
    doc=make_review(tmp_path)
    doc['files']['prior_master']=doc['files']['master']
    with pytest.raises(ValueError,match='AMENITY_INPUT_SET_INVALID'):
        u.verify_review(tmp_path,doc)


def test_native_binding(tmp_path):
    run='run1';root=tmp_path;paths={}
    for role in ('master','candidates'):
        p=root/'storage/processed/.staging/amenity_reference/runs'/run/u.NAMES[role]
        p.parent.mkdir(parents=True,exist_ok=True);p.write_text(role)
        paths[role]=p
    meta=root/'validation/amenity_reference/handling/runs'/run;meta.mkdir(parents=True)
    paths['amenity_manifest']=meta/'manifest.json';paths['amenity_validation']=meta/'validation_report.json'
    m={'dataset_id':'amenity_reference','run_id':run,'outputs':[pin(paths[k],root) for k in ('master','candidates')]}
    v={'dataset_id':'amenity_reference','run_id':run,'status':'WARNING',
       'file_integrity':'PASS','lineage_integrity':'PASS','pytest_status':'PASS','reproducibility':'NOT_RUN'}
    paths['amenity_manifest'].write_text(json.dumps(m));paths['amenity_validation'].write_text(json.dumps(v))
    assert u.validate_native(root,paths,'amenity',('master','candidates'))==run
    v['pytest_status']='FAIL';paths['amenity_validation'].write_text(json.dumps(v))
    with pytest.raises(ValueError,match='AMENITY_NATIVE_QUALITY_REQUIRED'):
        u.validate_native(root,paths,'amenity',('master','candidates'))


def rows():
    base={k:None for k in u.MATCH_COLS}
    base.update(source_dataset_id='stores',source_version='sha256:a',source_record_id='1',lat=37.5,lon=127.,source_crs='EPSG:4326')
    old=pd.DataFrame([{**base,u.KEY:'a'},{**base,u.KEY:'b','source_record_id':'2'}])
    sp=pd.DataFrame([{u.KEY:k,'lat':37.5,'lon':127.,'effective_lat':37.5001,'effective_lon':127.,
        'admin_dong_id':'1100000000','assignment_status':'ASSIGNED','included_in_observed_count':True,
        'spatial_status':'UNIQUE_INTERIOR','assignment_method':'PRIMARY_STRICT_INTERIOR','review_reason':None} for k in ('a','b')])
    return old,sp


def test_reuse_exact_unchanged_rows_preserves_correction():
    old,sp=rows();new=old.copy();new.loc[new[u.KEY].eq('b'),'lat']=37.6
    result=u.reusable_spatial(new,old,sp,{'1100000000'})
    assert result[u.KEY].tolist()==['a']
    assert result.effective_lat.tolist()==[37.5001]


def test_changed_source_version_not_reused():
    old,sp=rows();new=old.copy();new['source_version']='sha256:b'
    assert u.reusable_spatial(new,old,sp,{'1100000000'}).empty


def test_reuse_rejects_bad_original_coordinates():
    old,sp=rows();sp.loc[0,'lon']=128.
    with pytest.raises(ValueError,match='AMENITY_PRIOR_ORIGINAL_COORDINATES_MISMATCH'):
        u.reusable_spatial(old,old,sp,{'1100000000'})


def test_reuse_rejects_outside_dong():
    old,sp=rows();sp.loc[0,'admin_dong_id']='2200000000'
    with pytest.raises(ValueError,match='AMENITY_PRIOR_ADMIN_CODE_INVALID'):
        u.reusable_spatial(old,old,sp,{'1100000000'})


def test_reuse_rejects_duplicate_ids():
    old,sp=rows();sp=pd.concat([sp,sp.iloc[:1]])
    with pytest.raises(ValueError,match='AMENITY_SPATIAL_KEY_INVALID'):
        u.reusable_spatial(old,old,sp,{'1100000000'})


def test_strict_and_ambiguous_do_not_force_assignment():
    row={u.KEY:'x','source_dataset_id':'stores','lon':127.,'lat':37.5}
    geo=(['1100000000'],None,None,None)
    calls=[]
    def policy(ds,group,status,candidates):
        return (candidates[0],'ASSIGNED',True,None) if status=='UNIQUE_INTERIOR' else (None,'UNASSIGNED',False,'REVIEW')
    def forbidden(*a,**k):raise AssertionError('fallback not permitted')
    a=u.assign_one(row,geo,None,None,None,None,classify=lambda *a:('UNIQUE_INTERIOR',['1100000000']),apply_policy=policy,evaluate=forbidden)
    assert a['included_in_observed_count'] and a['admin_dong_id']=='1100000000'
    b=u.assign_one(row,geo,None,None,None,None,classify=lambda *a:('MULTIPLE_INTERIOR',['1100000000']),apply_policy=policy,evaluate=forbidden)
    assert not b['included_in_observed_count'] and b['admin_dong_id'] is None


def test_sgis_fallback_delegates_policy_and_preserves_coordinate():
    from shapely.geometry import box
    row={u.KEY:'x','source_dataset_id':'stores','lon':127.,'lat':37.5}
    geo=(['1100000000'],None,None,None); sgis=(['sgis'],None,None)
    def classify(x,y,codes,*rest):return ('NO_COVER',[]) if codes==geo[0] else ('UNIQUE_INTERIOR',['sgis'])
    def evaluate(row,ps,ss,hits,mapping,distances,**kw):
        assert distances['1100000000']==0 and not kw['accept_dual_coordinate_scope']
        return {'crosscheck_status':'ASSIGNED_SGIS_FALLBACK','proposed_admin_dong_id':'1100000000'}
    r=u.assign_one(row,geo,sgis,{}, {'1100000000':box(126,37,128,38)},lambda x,y:(x,y),
        classify=classify,apply_policy=lambda *a:(None,'UNASSIGNED',False,'REVIEW'),evaluate=evaluate)
    assert r['assignment_method']=='SGIS_FALLBACK' and r['effective_lat']==37.5
    assert r['admin_dong_id']=='1100000000'


def test_native_duplicate_classification_aggregation_chain():
    # This test deliberately imports real project policies. It is skipped only in
    # the patch-only build environment; the full repository must run it before release.
    taxonomy=pytest.importorskip('data.integration.amenity_quality.classify_amenity_service')
    rows=[]
    for i,(major,middle,label,category,code) in enumerate(taxonomy.STORE_RULES):
        rows.append(dict(handled_record_id=f's{i:03d}',source_dataset_id='stores',
            source_major_code=major,source_middle_code=middle,source_type_name=label,source_type_code=code,
            category_code=code,category_group='OTHER',category_label=category,
            count_policy='SECONDARY_HEALTH_REVIEW' if category in ('병원','약국') else 'SOURCE_PREFERRED_REVIEW'))
    for i,(source,(label,allowed)) in enumerate(taxonomy.OFFICIAL.items()):
        rows.append(dict(handled_record_id=f'o{i:03d}',source_dataset_id=source,
            source_major_code=None,source_middle_code=None,source_type_name=None,source_type_code=None,
            category_code=sorted(allowed)[0],category_group='OTHER',category_label=label,
            count_policy='SOURCE_PREFERRED_REVIEW'))
    for r in rows:
        r.update(source_version='sha256:test',source_facility_id=r[u.KEY],facility_name=r[u.KEY],
                 address='서울 종로구 예시로 1',road_address='서울 종로구 예시로 1',parcel_address='서울 종로구 예시동 1',
                 branch_name=None,floor_raw='1')
    master=pd.DataFrame(rows)
    candidates=pd.DataFrame([dict(handled_record_id='pair1',left_facility_key='s000',right_facility_key='s001',
                                  left_source='stores',right_source='stores',distance_m=1.,branch_conflict=False,floor_conflict=False)])
    codes=[f'11{i:08d}' for i in range(427)]
    spatial=pd.DataFrame([{u.KEY:r[u.KEY],'admin_dong_id':codes[0],'assignment_status':'ASSIGNED',
        'included_in_observed_count':True,'effective_lat':37.5,'effective_lon':127.0,
        'spatial_status':'UNIQUE_INTERIOR','assignment_method':'PRIMARY_STRICT_INTERIOR','review_reason':None} for r in rows])
    areas=pd.DataFrame({'admin_dong_id':codes,'region_code_version':'test','boundary_version':'test',
                        'spatial_reason':None,'boundary_area_km2':1.,'area_quality_status':'NO_MAPPED_TOPOLOGY_CONFLICT_FLAG'})
    frames,counts=u.feature_chain(master,candidates,spatial,areas)
    f,q=frames['amenity_dong_features.parquet'],frames['amenity_dong_feature_quality.parquet']
    assert len(f)==427 and len(q)==7259 and counts['counted_facilities']==int(q.observed_count.sum())
    assert q.feature_count.isna().any() and not q.source_coverage_verified.any()
