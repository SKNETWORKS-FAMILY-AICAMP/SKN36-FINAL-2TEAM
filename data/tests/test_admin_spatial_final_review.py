import pytest
from shapely import box, STRtree
from data.integration.admin_spatial_join.repair import decide
SHAPES=[box(126.8,37.4,127.2,37.7)]
GEO=(["1111111111"],SHAPES,STRtree(SHAPES),{})
def test_corrected_outside_preserves_original():
    r=dict(dataset="subway_station_master",handled_record_id="1",source_group="SCOPE_REVIEW",
           name="test",lon=37.71,lat=None,spatial_status="INVALID_COORDINATE",candidate_admin_dong_ids=[])
    review=dict(decision="CORRECT_OUT_OF_SCOPE_COORDINATE",corrected_lon="126.7",corrected_lat="37.71",reviewer="source review",evidence="matched row")
    d=decide(r,{"scope_status":"SCOPE_REVIEW"},[],GEO,review)
    assert d["resolution_status"]=="OUT_OF_SCOPE_CORRECTED"
    assert (d["effective_lon"],d["effective_lat"])==(126.7,37.71)
    assert d["spatial_status"]=="NO_COVER" and d["admin_dong_id"] is None
    assert r["lon"]==37.71 and r["lat"] is None
    with pytest.raises(ValueError): decide(r,{"scope_status":"SOURCE_SEOUL"},[],GEO,review)
    review["corrected_lon"],review["corrected_lat"]="126.9","37.6"
    with pytest.raises(ValueError): decide(r,{},[],GEO,review)
