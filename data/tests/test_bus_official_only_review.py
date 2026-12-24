import pytest
from data.integration.transit_quality.review_official_only_stops import route_evidence,route_category,bin_key

def stop(**kwargs):
    return dict(ars_id="01234",stop_name="서울역",lon=127.,lat=37.5)|kwargs
def route(**kwargs):
    return dict(route_node_key="k",node_id="other",ars_id="01234",stop_name="서울.역",lon=127.,lat=37.5)|kwargs

def test_strong_alternate_review_not_link():
    assert route_category([route_evidence(stop(),route())])=="STRONG_ALTERNATE_REVIEW"
def test_same_name_different_ars():
    assert route_category([route_evidence(stop(),route(ars_id="99999"))])=="PARTIAL_NEARBY_ROUTE_REVIEW"
def test_same_ars_different_name():
    assert route_category([route_evidence(stop(),route(stop_name="다른 곳"))])=="PARTIAL_NEARBY_ROUTE_REVIEW"
def test_nearby_unrelated():
    assert route_category([route_evidence(stop(),route(ars_id="99999",stop_name="다른 곳"))])=="NEARBY_DIFFERENT_ROUTE_NODE"
def test_far_ars():
    assert route_category([route_evidence(stop(),route(lon=127.01))])=="ARS_CONFLICT_REVIEW"
def test_no_candidates():
    assert route_category([])=="NO_NEARBY_ROUTE_NODE"
def test_blank_ars_not_match():
    assert not route_evidence(stop(ars_id=""),route(ars_id=""))["ars_agrees"]
def test_invalid_coordinate_not_strong():
    assert not route_evidence(stop(lon=None),route())["strong_alternate"]
def test_grid_near_boundary():
    a,b=bin_key((127.00099,37.5)),bin_key((127.00101,37.5))
    assert abs(a[0]-b[0])<=1
