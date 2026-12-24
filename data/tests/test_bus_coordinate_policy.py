import pytest
from data.integration.transit_quality.apply_bus_coordinate_policy import update_assignment,strict_dong
from data.integration.transit_quality.review_bus_coordinate_conflicts import decide
from collections import Counter
from data.integration.transit_quality.apply_bus_coordinate_policy import tally,tally_observed

def row():
    return dict(dataset="seoul_bus_stop_master",handled_record_id="key",assignment_status="ASSIGNED",
                resolution_status="NOT_REQUIRED",included_in_observed_count=True,lon=127.,lat=37.5,
                effective_lon=127.,effective_lat=37.5,admin_dong_id="A",source_group="마을버스")
def correction():
    return dict(official_stop_key="key",master_lon=127.,master_lat=37.5,old_admin_dong_id="A",
                effective_lon=127.1,effective_lat=37.6,new_admin_dong_id="B")

def test_preserve_orig_coordinates():
    x=update_assignment(row(),correction())
    assert (x["lon"],x["lat"])==(127.,37.5)
    assert (x["effective_lon"],x["effective_lat"],x["admin_dong_id"])==(127.1,37.6,"B")

def test_count_conservation():
    a=row();b=update_assignment(a,correction());before=Counter();after=Counter()
    tally(before,a);tally(after,b)
    assert sum(before.values())==sum(after.values())==1
    assert before[("A","seoul_bus_stop_master","마을버스")]==1
    assert after[("B","seoul_bus_stop_master","마을버스")]==1

def test_observed_conservation():
    c=Counter();tally_observed(c,update_assignment(row(),correction()))
    assert sum(c.values())==1

@pytest.mark.parametrize("changes",[{"assignment_status":"PENDING"},{"resolution_status":"CORRECTED"},{"included_in_observed_count":False},{"effective_lon":126.9},{"admin_dong_id":"C"},{"dataset":"subway_station_master"}])
def test_fail_closed(changes):
    r=row();r.update(changes)
    with pytest.raises(ValueError):update_assignment(r,correction())

def test_strict_boundary():
    import shapely
    shapes=[shapely.box(126,37,128,38)]
    tree=shapely.STRtree(shapes)
    assert strict_dong(tree,["A"],shapes,127,37.5)=="A"
    with pytest.raises(ValueError):strict_dong(tree,["A"],shapes,126,37.5)

def test_overlap_rejected():
    import shapely
    shapes=[shapely.box(126,37,128,38),shapely.box(126.5,37,128,38)]
    with pytest.raises(ValueError):strict_dong(shapely.STRtree(shapes),["A","B"],shapes,127,37.5)
