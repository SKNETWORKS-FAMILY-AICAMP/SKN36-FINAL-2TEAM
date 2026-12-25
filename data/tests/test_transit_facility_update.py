from copy import deepcopy

import pandas as pd
import pytest

from data.pipelines import run_transit_facility_update as transit
from data.pipelines import plan_update_batch as planner


def observations():
    config={'version':1,'tasks':{transit.TASK:sorted(transit.DEPS),'admin_region_boundary':['raw:sgis_boundaries']}}
    names,_=planner.graph(config)
    def snapshot(name, stamp, sha):
        key=f'raw/transport/{name}/runs/{stamp}T000000Z_'+ 'a'*32+'/manifest.json'
        fp=planner.fingerprint([{'key':f'raw/transport/{name}/objects/{sha}/f.csv','sha256':sha,'bytes':12}])
        return fp,key
    base={'version':1,'scope':'RAW_OBSERVATION_NOT_APPLIED_CHECKPOINT','graph_sha256':planner.digest(config),'sources':{}}
    for n in names:
        fp,key=snapshot(n,'20261223','a'*64)
        base['sources'][n]={'status':'OBSERVED','snapshots':{fp:[key]}}
    cur=deepcopy(base)
    def change(n):
        fp,key=snapshot(n,'20261224','b'*64);cur['sources'][n]['snapshots'][fp]=[key]
    return config,base,cur,change


def test_no_change():
    c,b,n,_=observations();assert transit.plan(c,b,n)['status']=='NO_OBSERVED_TRANSIT_CHANGE'


def test_bus_delta():
    c,b,n,change=observations();change('bus_stops')
    result=transit.plan(c,b,n)
    assert result['status']=='NATIONAL_BUS_DELTA_REVIEW_REQUIRED' and result['service_eligible'] is False


@pytest.mark.parametrize('source',['sgis_boundaries','seoul_bus_routes','seoul_subway_coordinates','subway_stations','transit_reference_local'])
def test_unsupported_inventory_changes(source):
    c,b,n,change=observations();change('bus_stops');change(source)
    assert transit.plan(c,b,n)['status']=='NEW_OFFICIAL_INVENTORY_REVIEW_REQUIRED'


def test_blocked_source():
    c,b,n,_=observations();n['sources']['bus_stops']={'status':'RAW_MISSING','snapshots':{}}
    assert transit.plan(c,b,n)['status']=='BUS_SOURCE_REVIEW_REQUIRED'


def test_unknown_route_reference_stays_visible():
    c,b,n,change=observations();change('bus_stops');n['sources']['transit_reference_local']={'status':'SOURCE_NOT_REGISTERED','snapshots':{}}
    assert transit.plan(c,b,n)['unobserved_dependencies']=={'transit_reference_local':'SOURCE_NOT_REGISTERED'}


def test_route_comparison_order_and_extra_fields():
    a=pd.DataFrame({'handled_record_id':['a','b'],'node_id':['1','2'],'stop_sequence':[1,2]})
    b=a.iloc[::-1].assign(mapping_status='old')
    transit.compare_routes(a,b,('handled_record_id','node_id','stop_sequence'))


@pytest.mark.parametrize('mutation,reason',[
    (lambda f:f.assign(stop_sequence=[1,3]),'TRANSIT_ROUTE_EDITION_CHANGED'),
    (lambda f:f.assign(handled_record_id=['a','a']),'TRANSIT_ROUTE_KEYS_INVALID'),
    (lambda f:f.drop(columns='stop_sequence'),'TRANSIT_ROUTE_SCHEMA_CHANGED'),
    (lambda f:f.iloc[:1],'TRANSIT_ROUTE_EDITION_CHANGED')])
def test_route_change_blocks(mutation,reason):
    a=pd.DataFrame({'handled_record_id':['a','b'],'node_id':['1','2'],'stop_sequence':[1,2]})
    with pytest.raises(ValueError,match=reason):transit.compare_routes(a,mutation(a),tuple(a.columns))


def inventory():
    codes=[f'11{i:08d}' for i in range(427)]
    boundary=pd.DataFrame({'admin_dong_id':codes})
    bm=pd.DataFrame({'included_in_service_count':[True,False],'prior_spatial_observed':[True,True],
                     'route_link_confirmed':[True,False]})
    physical=pd.DataFrame({'included_in_seoul_physical_count':[True]})
    previous=boundary.assign(bus_stop_count=[1]+[0]*426)
    def builder(*args):
        facilities=pd.DataFrame({'facility_id':['BUS:a','BUS:b','SUBWAY:a'],'mode':['BUS','BUS','SUBWAY'],
                                  'included_in_service_count':[True,False,True], 'admin_dong_id':[codes[0],codes[1],codes[1]]})
        dong=previous.assign(subway_station_complex_count=[0,1]+[0]*425,transit_facility_count=[1,1]+[0]*425)
        return facilities,dong
    return bm,physical,boundary,previous,builder


def test_counts():
    result=transit.facility_frames(*inventory());assert len(result)==427 and result.transit_facility_count.sum()==2


def test_unlinked_stop_blocked():
    bm,*rest=inventory();bm['included_in_service_count']=[True,True]
    with pytest.raises(ValueError,match='TRANSIT_OFFICIAL_COUNT_POLICY_CHANGED'):transit.facility_frames(bm,*rest)


def test_count_delta_blocks():
    bm,physical,boundary,previous,builder=inventory();bad=previous.assign(bus_stop_count=0)
    with pytest.raises(ValueError,match='TRANSIT_OFFICIAL_COUNT_CHANGED'):transit.facility_frames(bm,physical,boundary,bad,builder)


def test_aggregate_mismatch_blocks():
    bm,physical,boundary,previous,builder=inventory()
    def bad(*args):
        f,d=builder(*args);return f,d.assign(subway_station_complex_count=0)
    with pytest.raises(ValueError,match='TRANSIT_COUNT_RECONCILIATION_FAILED'):transit.facility_frames(bm,physical,boundary,previous,bad)


def test_native_roundtrip_when_available():
    pytest.importorskip('pyarrow')
    from data.integration.transit_quality.gtfs import build_transit_service_bundle as native
    bm,physical,boundary,previous,_=inventory()
    bm=bm.assign(handled_record_id=['a','b'],stop_name=['A','B'],final_admin_dong_id=boundary.admin_dong_id.iloc[:2].tolist(),
                 final_effective_lat=37.5,final_effective_lon=127.0,count_disposition=['COUNT_ROUTE_LINKED_SEOUL','NO_ROUTE_LINK_IN_SNAPSHOT'])
    physical=physical.assign(physical_station_id='x',physical_station_name='X',admin_dong_id=boundary.admin_dong_id.iloc[1],
                             representative_lat=37.5,representative_lon=127.0,physical_group_decision='REVIEWED',line_record_count=1)
    out=transit.facility_frames(bm,physical,boundary,previous,native.build_facility)
    assert out.transit_facility_count.sum()==2
