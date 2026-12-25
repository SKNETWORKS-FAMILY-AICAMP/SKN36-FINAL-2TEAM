import pandas as pd
import pytest

from data.pipelines import run_regional_candidate_update as u


@pytest.fixture
def frames():
    ids=[f'11{i:08d}' for i in range(427)]
    base=pd.DataFrame({u.KEY:ids,'region_code_version':'2026-10-30','boundary_version':'v1',
                       **{c:pd.array([1]*427,dtype='Int64') for c in u.AMENITY_COLS},
                       'bus_stop_count':2,'subway_station_complex_count':1,'transit_facility_count':3,
                       'available_category_count':17,'missing_category_count':0,
                       **{f'other_{i}':i for i in range(14)}})
    assert base.shape==(427,39)
    a=base[[u.KEY,'region_code_version','boundary_version',*u.AMENITY_COLS]].copy()
    a.loc[0,'academy_count']=pd.NA
    a.loc[1,'academy_count']=4
    q=a.melt(id_vars=[u.KEY,'region_code_version','boundary_version'],value_vars=u.AMENITY_COLS,
             var_name='service_category_code',value_name='feature_count')
    q['service_category_code']=q.service_category_code.str.removesuffix('_count').str.upper()
    q['feature_count']=q.feature_count.astype('Int64')
    q['observed_count']=q.feature_count.fillna(0).astype('int64')
    q['unresolved_duplicate_count']=0
    q['source_coverage_verified']=False
    q['source_presence_status']=q.feature_count.isna().map({True:'MISSING',False:'ALL_EXPECTED_SOURCES_HAVE_ROWS'})
    t=base[[u.KEY,*u.TRANSIT_COLS,'transit_facility_count']].copy()
    return base,a,q,t


def test_replace_amenity_by_key(frames):
    b,a,q,t=frames
    result=u.update_wide(b,a.iloc[::-1],q.iloc[::-1],t.iloc[::-1])
    assert result.shape==(427,39) and result.columns.equals(b.columns)
    assert pd.isna(result.loc[0,'academy_count']) and result.loc[1,'academy_count']==4
    assert result.loc[0,'available_category_count']==16 and result.loc[0,'missing_category_count']==1
    pd.testing.assert_frame_equal(result.drop(columns=['academy_count','available_category_count','missing_category_count']),b.drop(columns=['academy_count','available_category_count','missing_category_count']))
    assert b.loc[0,'academy_count']==1


def test_unchanged_transit(frames):
    b,_,_,t=frames
    pd.testing.assert_frame_equal(u.update_wide(b,transit=t),b)


def test_no_overrides(frames):
    b,*_=frames
    pd.testing.assert_frame_equal(u.update_wide(b),b)


@pytest.mark.parametrize('which',['base','amenity','quality','transit'])
def test_duplicate_or_missing_keys(frames,which):
    b,a,q,t=frames
    if which=='base':b.loc[1,u.KEY]=b.loc[0,u.KEY]
    if which=='amenity':a.loc[1,u.KEY]=a.loc[0,u.KEY]
    if which=='quality':q=q.iloc[1:]
    if which=='transit':t.loc[1,u.KEY]=t.loc[0,u.KEY]
    with pytest.raises(ValueError):u.update_wide(b,a,q,t)


def test_amenity_unknown_not_zero(frames):
    b,a,q,t=frames
    a.loc[0,'academy_count']=0
    with pytest.raises(AssertionError):u.update_wide(b,a,q,t)


def test_wrong_quality_null_policy(frames):
    b,a,q,t=frames
    q.loc[q.feature_count.isna(),'source_presence_status']='ALL_EXPECTED_SOURCES_HAVE_ROWS'
    with pytest.raises(ValueError,match='NULL_POLICY'):u.update_wide(b,a,q,t)


def test_quality_negative_count(frames):
    b,a,q,t=frames
    q.loc[0,'observed_count']=-1
    with pytest.raises(ValueError,match='COUNT_INVALID'):u.update_wide(b,a,q,t)


def test_wrong_geography_version(frames):
    b,a,q,t=frames
    a['region_code_version']='other'
    with pytest.raises(ValueError,match='VERSION_MISMATCH'):u.update_wide(b,a,q,t)


def test_unapproved_transit_change(frames):
    b,a,q,t=frames
    t.loc[0,'bus_stop_count']=3
    with pytest.raises(AssertionError):u.update_wide(b,a,q,t)


def test_transit_bad_total(frames):
    b,_,_,t=frames
    t.loc[0,'transit_facility_count']=4
    with pytest.raises(ValueError,match='TOTAL_INVALID'):u.update_wide(b,transit=t)


def test_no_amenity_without_quality(frames):
    b,a,_,_=frames
    with pytest.raises(ValueError):u.update_wide(b,a)


def test_excluded_column(frames):
    b,*_=frames
    b.rename(columns={'other_0':'street_lights_count'},inplace=True)
    with pytest.raises(ValueError,match='EXCLUDED_COLUMN'):u.update_wide(b)


def entry(name,sha='a'):
    return {'path':name,'sha256':sha*64,'bytes':1}


def test_conflicting_refs():
    with pytest.raises(ValueError,match='EVIDENCE_CONFLICT'):u.merge_entries([entry('a')],[entry('a','b')])


@pytest.mark.parametrize('name',['security_lights','street_lights','gtfs','cctv','emergency_bells'])
def test_excluded_evidence(name):
    with pytest.raises(ValueError,match='EXCLUDED_EVIDENCE'):u.merge_entries([entry(name+'/raw.csv')])


def test_exact_geography():
    a=entry('r/1/admin_region_boundary.parquet')
    u.exact_geography([a],[a])
    with pytest.raises(ValueError,match='GEOGRAPHY_REBUILD'):u.exact_geography([entry('r/2/admin_region_boundary.parquet')],[a])
    with pytest.raises(ValueError,match='GEOGRAPHY_REBUILD'):u.exact_geography([a,entry('r/2/admin_region_boundary.parquet')],[a])
