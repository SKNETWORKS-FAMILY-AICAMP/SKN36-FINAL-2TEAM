import pytest
from data.integration.admin_spatial_join.crosscheck import evaluate,RESOLVED_FALLBACK,EXCLUDED

M={"A":{"admin_dong_id":"1","overlap_share":.99}}
S={"road_address":"서울특별시 서초구 매헌로 36","scope_status":"SOURCE_SEOUL"}
def test_fallback_and_distance():
    r=evaluate(S,"NO_COVER","UNIQUE_INTERIOR",["A"],M,{"1":.85,"2":400})
    assert r["crosscheck_status"]==RESOLVED_FALLBACK
    assert r["proposed_admin_dong_id"]=="1"
@pytest.mark.parametrize("distances",[{"1":25.5,"2":.5},{"1":11.,"2":400}])
def test_conflict_not_forced(distances):
    r=evaluate(S,"NO_COVER","UNIQUE_INTERIOR",["A"],M,distances)
    assert r["crosscheck_status"]=="PENDING_BOUNDARY_CONFLICT"
def test_dual_outside_requires_opt_in():
    assert evaluate({},"NO_COVER","NO_COVER",[],M,{"1":1})["crosscheck_status"]=="PENDING_DUAL_OUTSIDE"
    assert evaluate({},"NO_COVER","NO_COVER",[],M,{"1":1},True)["crosscheck_status"]==EXCLUDED
    assert evaluate(S,"NO_COVER","NO_COVER",[],M,{"1":1},True)["crosscheck_status"]=="PENDING_SEOUL_ADDRESS"
def test_invalid_not_excluded():
    assert evaluate({},"INVALID_COORDINATE","INVALID_COORDINATE",[],M,{},True)["crosscheck_status"]=="PENDING_INVALID_COORDINATE"
def test_address_mapping_and_interior_required():
    assert evaluate({},"NO_COVER","UNIQUE_INTERIOR",["A"],M,{"1":1})["crosscheck_status"]=="PENDING_SOURCE_ADDRESS"
    assert evaluate(S,"NO_COVER","UNIQUE_INTERIOR",["A"],{},{"1":1})["crosscheck_status"]=="PENDING_CROSSWALK"
    assert evaluate(S,"NO_COVER","MULTIPLE_INTERIOR",["A","B"],M,{"1":1})["crosscheck_status"]=="PENDING_SGIS_AMBIGUOUS"
def test_original_code_corroboration():
    r=evaluate({**S,"source_admin_dong_code_raw":"11710647"},"NO_COVER","UNIQUE_INTERIOR",["A"],
               {"A":{"admin_dong_id":"1171064700","overlap_share":.97}},{"1171064700":25.47,"2":.5})
    assert r["crosscheck_status"]==RESOLVED_FALLBACK
    r=evaluate({**S,"source_admin_dong_code_raw":"11710647"},"NO_COVER","UNIQUE_INTERIOR",["A"],
               {"A":{"admin_dong_id":"1171064700","overlap_share":.97}},{"1171064700":31.,"2":.5})
    assert r["crosscheck_status"]=="PENDING_BOUNDARY_CONFLICT"
