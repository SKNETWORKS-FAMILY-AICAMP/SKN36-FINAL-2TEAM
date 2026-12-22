import json
from pathlib import Path
import pytest

from data.integration.admin_spatial_join.assign import apply_policy, reconcile


@pytest.mark.parametrize("status,candidates", [
    ("NO_COVER", []), ("INVALID_COORDINATE", []),
    ("BOUNDARY_ONLY", ["A"]), ("MULTIPLE_INTERIOR", ["A", "B"]),
    ("MULTIPLE_COVER_BOUNDARY", ["A", "B"]),
])
def test_unassigned(status, candidates):
    code, decision, include, reason = apply_policy("amenity_facility_master", "stores", status, candidates)
    assert code is None and decision == "UNASSIGNED" and not include and reason


def test_unique_and_dock():
    assert apply_policy("amenity_facility_master", "stores", "UNIQUE_INTERIOR", ["A"]) == (
        "A", "ASSIGNED", True, None)
    assert apply_policy("seoul_bus_stop_master", "한강선착장", "UNIQUE_INTERIOR", ["A"]) == (
        "A", "ASSIGNED", False, "NON_BUS_RIVER_DOCK")
    with pytest.raises(ValueError):
        apply_policy("x", "y", "UNIQUE_INTERIOR", ["A", "B"])


def test_diagnostic_reconciliation():
    baseline = {"diagnostic_only": True, "input_sha256": {"boundary": "abc"},
                "boundary_release": {"status": "RELEASE_READY"}, "datasets": {"test": {"total": {"NO_COVER": 1}}}}
    reconcile(baseline, baseline["input_sha256"], baseline["boundary_release"], baseline["datasets"])
    with pytest.raises(ValueError):
        reconcile(baseline, {"boundary": "different"}, baseline["boundary_release"], baseline["datasets"])
    with pytest.raises(ValueError):
        reconcile(baseline, baseline["input_sha256"], baseline["boundary_release"], {})


def test_written_outputs(tmp_path, monkeypatch):
    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    shapely = pytest.importorskip("shapely")
    from data.integration.admin_spatial_join import diagnose
    from data.integration.admin_spatial_join.assign import run
    codes = ["A", "B"]
    shapes = [shapely.box(0, 0, 2, 2), shapely.box(1, 0, 3, 2)]
    release = {"status": "RELEASE_READY", "official_boundary_effective_date": None}
    monkeypatch.setattr(diagnose, "read_boundaries",
                        lambda path: (codes, shapes, shapely.STRtree(shapes), release))
    boundary = tmp_path / "boundary"
    boundary.write_bytes(b"test")
    def source(filename, group_col, name_col, rows):
        path = tmp_path / filename
        pq.write_table(pa.Table.from_pylist([
            {"handled_record_id": str(i), group_col: g, name_col: str(i), "lon": x, "lat": y}
            for i, (g, x, y) in enumerate(rows)
        ]), path)
        return path
    bus = source("bus.parquet", "stop_type", "stop_name",
                 [("일반차로", .5, 1.), ("한강선착장", .6, 1.), ("일반차로", 1.5, 1.)])
    subway = source("subway.parquet", "scope_status", "station_name",
                    [("SOURCE_SEOUL", .5, 1.), ("SCOPE_REVIEW", 5., 1.)])
    amenity = source("amenity.parquet", "source_dataset_id", "facility_name",
                     [("stores", 0., 1.), ("stores", 2.5, 1.), ("stores", None, 1.)])
    datasets = {
        "seoul_bus_stop_master": {"total":{"UNIQUE_INTERIOR":2,"MULTIPLE_INTERIOR":1},
                                 "groups":{"일반차로":{"UNIQUE_INTERIOR":1,"MULTIPLE_INTERIOR":1},
                                           "한강선착장":{"UNIQUE_INTERIOR":1}}},
        "subway_station_master": {"total":{"UNIQUE_INTERIOR":1,"NO_COVER":1},
                                 "groups":{"SOURCE_SEOUL":{"UNIQUE_INTERIOR":1},"SCOPE_REVIEW":{"NO_COVER":1}}},
        "amenity_facility_master": {"total":{"BOUNDARY_ONLY":1,"UNIQUE_INTERIOR":1,"INVALID_COORDINATE":1},
                                   "groups":{"stores":{"BOUNDARY_ONLY":1,"UNIQUE_INTERIOR":1,"INVALID_COORDINATE":1}}},
    }
    baseline = tmp_path / "diagnostic.json"
    baseline.write_text(json.dumps({"diagnostic_only":True,"boundary_release":release,
                                    "input_sha256":{"boundary":diagnose.sha(boundary),
                                                    **{k:diagnose.sha(p) for k,p in zip(diagnose.SPEC,(bus,subway,amenity))}},
                                    "datasets":datasets}), encoding="utf-8")
    out = tmp_path / "run"
    report = run(boundary,bus,subway,amenity,baseline,out)
    assert report["total_records"] == 8
    assert report["assigned_records"] == 4
    assert report["unassigned_records"] == 4
    assert report["observed_count_records"] == 3
    assert report["service_eligibility"] == "PENDING"
    assert pq.read_table(out / "facility_admin_dong_assignment.parquet").num_rows == 8
    assert pq.read_table(out / "admin_dong_observed_record_counts.parquet").num_rows == 10
    with pytest.raises(FileExistsError):
        run(boundary,bus,subway,amenity,baseline,out)
