from shapely import box, STRtree
from data.integration.admin_spatial_join.diagnose import classify

def test_strict_interior_and_exceptions():
    codes = ["A","B","C"]
    shapes = [box(0,0,2,2),box(1,0,3,2),box(3,0,4,2)]
    tree = STRtree(shapes)
    assert classify(.5,1,codes,shapes,tree)==("UNIQUE_INTERIOR",["A"])
    assert classify(1.5,1,codes,shapes,tree)==("MULTIPLE_INTERIOR",["A","B"])
    assert classify(1,1,codes,shapes,tree)==("MULTIPLE_COVER_BOUNDARY",["A","B"])
    assert classify(0,1,codes,shapes,tree)==("BOUNDARY_ONLY",["A"])
    assert classify(3,1,codes,shapes,tree)==("MULTIPLE_COVER_BOUNDARY",["B","C"])
    assert classify(5,1,codes,shapes,tree)==("NO_COVER",[])
    assert classify(None,1,codes,shapes,tree)==("INVALID_COORDINATE",[])
