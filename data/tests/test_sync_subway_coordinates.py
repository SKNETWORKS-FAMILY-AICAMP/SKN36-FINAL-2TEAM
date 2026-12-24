import pandas as pd
import pytest
from data.integration.transit_quality.sync_subway_coordinates import (
    synchronize_master, audit_delta, write_spatial_copy, FIELDS, DATASET,
)


def sample_frames():
    ids = ["a", "b"] + [f"r{i}" for i in range(6)] + ["unchanged"]
    original = pd.DataFrame({"handled_record_id":ids, "lat":[37.5]*2+[float("nan")]*6+[37.5],
                             "lon":[127.0]*9})
    step1 = original.copy()
    step1["effective_lat"] = step1.lat
    step1["effective_lon"] = step1.lon
    step1["coordinate_policy"] = ["LINE6","SEVEN"]+["ORIGINAL_UNCHANGED"]*7
    step1.loc[:1,"effective_lon"] = 127.1
    spa = step1[["handled_record_id","lat","lon","effective_lat","effective_lon"]].copy()
    spa.loc[2:7,"effective_lat"] = 37.52
    spa["name"] = ids
    spa["admin_dong_id"] = "d"
    spa["assignment_status"] = "ASSIGNED"
    spa["included_in_observed_count"] = True
    spa["resolution_status"] = ["CORRECTED_POLICY_SEOUL_TAIMS"]*2+["CORRECTED_REVIEWED"]*6+["NOT_REQUIRED"]
    spa["resolution_evidence"] = "prior"
    return original, step1, spa


def test_prior_repairs_preserved_and_raw_unchanged():
    original, step1, spa = sample_frames()
    result, restored = synchronize_master(step1, spa, original, {"a"}, {"b"})
    assert len(restored) == 6
    pd.testing.assert_frame_equal(result[original.columns], original)
    assert result.loc[2:7,"effective_lat"].eq(37.52).all()
    assert result.loc[2:7,"coordinate_policy"].eq("PRIOR_DH039_COORDINATE_REPAIR").all()
    assert result.loc[8,"coordinate_policy"] == "ORIGINAL_UNCHANGED"


def test_unexpected_prior_repair_fails():
    original, step1, spa = sample_frames()
    spa.loc[2,"resolution_status"] = "NOT_REQUIRED"
    with pytest.raises(ValueError, match="Unexpected prior repairs"):
        synchronize_master(step1, spa, original, {"a"}, {"b"})


def test_audit_delta_tracks_distance_and_status():
    before = pd.DataFrame({"declaration_key":["x","y"], "source_station_key":["a","b"],
        "source_station_name":["A","B"], "source_line_name":["1","2"], "target_line_raw":["2","1"],
        "target_station_key":["b",None], "distance_m":[600.0,float("nan")],
        "review_status":["COORDINATE_DISTANCE_REVIEW","TARGET_NOT_FOUND"]})
    after = before.copy()
    after.loc[0,["distance_m","review_status"]] = [100.0,"RECIPROCAL_CANDIDATE"]
    assert audit_delta(before, after).declaration_key.tolist() == ["x"]


def test_spatial_copy_only_changes_selected_rail(tmp_path):
    original = pd.DataFrame({"dataset":[DATASET,"other",DATASET],
                            "handled_record_id":["a","a","b"]})
    for c in FIELDS:
        if c == "candidate_admin_dong_ids":
            original[c] = [["x"],["y"],["z"]]
        elif c.startswith("effective_"):
            original[c] = [1.,2.,3.]
        else:
            original[c] = ["x","y","z"]
    source, dest = tmp_path/"in.parquet", tmp_path/"out.parquet"
    original.to_parquet(source, index=False)
    updated = pd.read_parquet(source, filters=[("dataset","=",DATASET)])
    updated.loc[updated.handled_record_id.eq("a"),"effective_lon"] = 4.
    assert write_spatial_copy(source,dest,updated,{"a"},3) == 3
    actual = pd.read_parquet(dest)
    assert actual.effective_lon.tolist() == [4.,2.,3.]
