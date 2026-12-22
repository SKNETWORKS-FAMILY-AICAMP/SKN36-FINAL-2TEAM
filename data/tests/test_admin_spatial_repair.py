import pytest
from shapely import box, STRtree
from data.integration.admin_spatial_join.repair import decide, address_scope, load_reviews

SHAPES=[box(126.8,37.4,127.2,37.7)]
GEO=(["1111111111"],SHAPES,STRtree(SHAPES),{})
def row(x,y,status,dataset="amenity_facility_master"):
    return dict(dataset=dataset,handled_record_id="1",source_group="stores",name="test",
                lon=x,lat=y,spatial_status=status,candidate_admin_dong_ids=[])
def test_far_scope_opt_in_only():
    r=row(128.,36.,"NO_COVER"); s={"scope_status":"SCOPE_REVIEW"}
    assert decide(r,s,[],GEO)["resolution_status"]=="SCOPE_UNVERIFIED"
    assert decide(r,s,[],GEO,accept_coordinate_scope=True)["resolution_status"]=="OUTSIDE_COORDINATE_SCOPE"
    assert decide(r,{"scope_status":"SOURCE_SEOUL"},[],GEO,accept_coordinate_scope=True)["resolution_status"]=="BOUNDARY_MISMATCH"
def test_near_scope_not_excluded():
    assert decide(row(127.201,37.5,"NO_COVER"),{"scope_status":"SCOPE_REVIEW"},[],GEO,
                  accept_coordinate_scope=True)["resolution_status"]=="UNRESOLVED"
def test_address():
    assert address_scope({"address":"서울특별시 강남구"})=="SEOUL"
    assert address_scope({"address":"경기도 구리시","road_address":"서울시 강남구"})=="CONFLICT"
    assert decide(row(128.,36.,"NO_COVER"),{"address":"경기도 구리시"},[],GEO)["resolution_status"]=="OUT_OF_SCOPE_ADDRESS"
def test_shifted_source_field():
    r=row(None,37.53,"INVALID_COORDINATE","subway_station_master")
    s={"parcel_address":"126.84694","road_address":"서울특별시 강서구 화곡동 662-5"}
    donor={"lon":126.8467,"lat":37.531,"parcel_address":"서울시 강서구 화곡동 662-5 까치산역","road_address":"서울시 강서구 강서로 54","handled_record_id":"2"}
    d=decide(r,s,[donor],GEO)
    assert d["resolution_status"]=="CORRECTED_SOURCE_FIELD_SHIFT"
    assert d["effective_lon"]==126.84694 and d["admin_dong_id"]=="1111111111"
    assert r["lon"] is None
    assert decide(r,s,[],GEO)["resolution_status"]=="INVALID_COORDINATE"
def test_manual_review():
    r=row(None,37.53,"INVALID_COORDINATE","subway_station_master")
    a=dict(decision="CORRECT_COORDINATE",corrected_lon="126.9",corrected_lat="37.53",reviewer="R",evidence="official ID")
    assert decide(r,{},[],GEO,a)["resolution_status"]=="CORRECTED_REVIEWED"
    a["corrected_lon"]="128"
    with pytest.raises(ValueError): decide(r,{},[],GEO,a)
def test_review_evidence(tmp_path):
    p=tmp_path/"r.csv"
    p.write_text("dataset,handled_record_id,decision,evidence,reviewer\na,1,CONFIRM_OUT_OF_SCOPE,,R\n")
    with pytest.raises(ValueError): load_reviews(p)
