from datetime import date
import json

import pyarrow as pa
import pytest
from shapely.geometry import box

from data.handling.region.run_sgis_admin_mapping import run_status, validate_outputs
from data.integration.map_sgis_admin_dongs import (
    PROVISIONAL_BOUNDARY_DATE, build_mapping, index_regions, official_pairs,
)
from data.preprocessing.prepare_seoul_admin_boundaries import dbf_update_observation


OLD = date(2025, 6, 30)
NEW = date(2026, 10, 30)
YONGSIN = "11060810"
SINSEOL = "1123051500"
YONGDU = "1123053300"


def sgis_shape(footprint, *, code=YONGSIN, as_of=OLD):
    return {code: {"reference_date": as_of, "region_code_version": as_of.isoformat(),
                   "region_code_system": "SGIS", "area_geometry": footprint, "boundary_wkb": footprint.wkb}}


def admins(as_of=NEW):
    return {code: {"reference_date": as_of, "region_code_version": as_of.isoformat(),
                   "region_code_system": "MOIS_ADMIN_DONG"} for code in (SINSEOL, YONGDU)}


def evidence(s, a, *, sgis_date=OLD, admin_date=NEW):
    return {"sgis_code": s, "admin_dong_id": a, "sgis_reference_date": sgis_date.isoformat(),
            "admin_reference_date": admin_date.isoformat(), "source_locator": "test:row=1"}


def test_old_yongsin_boundary_does_not_assign_successors():
    sgis = sgis_shape(box(0, 0, 10, 10))
    admin = admins()
    rows, boundaries, audit = build_mapping(sgis, admin, {}, {})
    assert rows[0]["mapping_status"] == "MULTIPLE_CANDIDATES"
    assert rows[0]["admin_dong_id"] is None and rows[0]["overlap_share"] is None
    assert not rows[0]["code_assignment_eligible"] and not boundaries
    assert audit["yongsin_split"]["verified_successor_boundaries"] == []
    assert validate_outputs(rows, boundaries, sgis, admin)["sgis_admin_mapping.parquet"]["status"] == "PASS"


def test_official_split_preserves_two_relations_and_uses_independent_current_shapes():
    sgis, admin = sgis_shape(box(0, 0, 10, 10)), admins()
    relation = official_pairs([evidence(YONGSIN, c) for c in admin], sgis, admin)
    rows, boundaries, audit = build_mapping(sgis, admin, relation, {})
    assert {r["admin_dong_id"] for r in rows} == {SINSEOL, YONGDU}
    assert all(r["mapping_status"] == "MATCHED" and r["overlap_share"] is None for r in rows)
    assert not boundaries and audit["matched_pairs_by_cardinality"]["1:N"] == 2

    shapes = {}
    for code, polygon in ((SINSEOL, box(0, 0, 4, 10)), (YONGDU, box(4, 0, 10, 10))):
        shapes[code] = dict(admin[code], area_geometry=polygon, boundary_wkb=polygon.wkb)
    rows, boundaries, _ = build_mapping(sgis, admin, relation, shapes)
    assert {r["admin_dong_id"]: r["overlap_share"] for r in rows} == {SINSEOL: 0.4, YONGDU: 0.6}
    assert all(not r["code_assignment_eligible"] for r in rows)
    assert {r["admin_dong_id"]: r["geometry"] for r in boundaries} == {
        code: shape["boundary_wkb"] for code, shape in shapes.items()
    }


def test_same_date_equal_geometry_without_name_matching():
    polygon = box(0, 0, 10, 10)
    sgis = sgis_shape(polygon, as_of=NEW)
    admin = {SINSEOL: admins()[SINSEOL]}
    shapes = {SINSEOL: dict(admin[SINSEOL], area_geometry=polygon, boundary_wkb=polygon.wkb)}
    rows, boundaries, audit = build_mapping(sgis, admin, {}, shapes)
    assert rows[0]["mapping_method"] == "SAME_DATE_EQUAL_GEOMETRY"
    assert rows[0]["code_assignment_eligible"] and rows[0]["overlap_share"] == 1
    assert len(boundaries) == 1 and audit["matched_pairs_by_cardinality"]["1:1"] == 1


def test_provisional_boundary_is_used_for_diagnostics_only():
    polygon = box(0, 0, 10, 10)
    sgis = sgis_shape(polygon, as_of=NEW)
    admin = {SINSEOL: admins()[SINSEOL]}
    shapes = {SINSEOL: dict(admin[SINSEOL], area_geometry=polygon, boundary_wkb=polygon.wkb)}
    rows, boundaries, _ = build_mapping(sgis, admin, {}, shapes, provisional_boundaries=True)
    assert rows[0]["mapping_status"] != "MATCHED" and not boundaries

    official = official_pairs([evidence(YONGSIN, SINSEOL, sgis_date=NEW)], sgis, admin)
    rows, boundaries, _ = build_mapping(sgis, admin, official, shapes, provisional_boundaries=True)
    assert rows[0]["mapping_status"] == "MATCHED"
    assert rows[0]["overlap_share"] == 1
    assert rows[0]["spatial_reason"] == PROVISIONAL_BOUNDARY_DATE
    assert not rows[0]["code_assignment_eligible"] and not boundaries


def test_pipeline_distinguishes_completed_diagnostics_from_missing_inputs():
    warning = {"status": "WARNING"}
    holds = ["ADMIN_BOUNDARY_COVERAGE", "ADMIN_BOUNDARY_EFFECTIVE_DATE_UNVERIFIED"]
    assert run_status(warning, holds, complete_diagnostics=True) == "DIAGNOSTICS_COMPLETE"
    assert run_status(warning, holds, complete_diagnostics=False) == "PENDING_INPUT_VALIDATION"
    assert run_status(warning, [], complete_diagnostics=False) == "PENDING_INTEGRATION"
    assert run_status({"status": "FAIL"}, holds, complete_diagnostics=True) == "FAILED"


def test_dbf_update_year_uses_archive_evidence():
    for year_byte in (26, 126):
        observation = dbf_update_observation(bytes((3, year_byte, 11, 1)), 2026)
        assert observation["dbf_last_update_date"] == "2026-11-01"
        assert observation["dbf_last_update_date_raw"] == [year_byte, 11, 1]
    assert dbf_update_observation(bytes((3, 25, 11, 1)), 2026)["dbf_last_update_date"] is None
    assert dbf_update_observation(bytes((3, 26, 2, 30)), 2026)["dbf_last_update_date"] is None


def test_overlapping_candidates_keep_unverified_admin_codes_null():
    sgis = sgis_shape(box(0, 0, 10, 10), as_of=NEW)
    admin = admins()
    shapes = {a: dict(row, area_geometry=box(i * 5, 0, (i + 1) * 5, 10))
              for i, (a, row) in enumerate(admin.items())}
    rows, boundaries, _ = build_mapping(sgis, admin, {}, shapes)
    assert all(r["mapping_status"] == "MULTIPLE_CANDIDATES" and r["admin_dong_id"] is None for r in rows)
    assert {r["candidate_admin_dong_id"] for r in rows} == set(admin)
    assert not boundaries


def test_official_m_to_n_and_zero_are_distinguished_from_missing_overlap():
    old_shape, other = box(0, 0, 10, 10), "11060820"
    sgis = sgis_shape(old_shape) | sgis_shape(box(10, 0, 20, 10), code=other)
    admin = admins()
    official = official_pairs([evidence(s, a) for s in sgis for a in admin], sgis, admin)
    far = box(100, 0, 110, 10)
    shapes = {SINSEOL: dict(admin[SINSEOL], area_geometry=far, boundary_wkb=far.wkb)}
    rows, boundaries, audit = build_mapping(sgis, admin, official, shapes)
    assert audit["matched_pairs_by_cardinality"]["N:M"] == 4
    assert {r["overlap_share"] for r in rows if r["admin_dong_id"] == SINSEOL} == {0.0}
    assert {r["overlap_share"] for r in rows if r["admin_dong_id"] == YONGDU} == {None}
    assert not boundaries


def test_official_reference_dates_and_codes_are_required():
    sgis, admin = sgis_shape(box(0, 0, 10, 10)), admins()
    with pytest.raises(ValueError, match="reference date mismatch"):
        official_pairs([evidence(YONGSIN, SINSEOL, sgis_date=NEW)], sgis, admin)
    with pytest.raises(ValueError, match="reference not found"):
        official_pairs([evidence(YONGSIN, "1123053900")], sgis, admin)


def test_geo_input_requires_an_explicit_crs():
    table = pa.Table.from_pylist([{
        "sgis_code": YONGSIN, "record_id": "sgis1", "reference_date": OLD,
        "region_code_version": OLD.isoformat(), "region_code_system": "SGIS",
        "geometry": box(127.00, 37.50, 127.01, 37.51).wkb,
    }])
    with pytest.raises(ValueError, match="CRS/WKB"):
        index_regions(table, "sgis_code", "SGIS", polygons=True)
    geo = {"primary_column": "geometry", "columns": {"geometry": {"encoding": "WKB", "crs": "EPSG:4326"}}}
    records, _ = index_regions(table.replace_schema_metadata({b"geo": json.dumps(geo).encode()}),
                               "sgis_code", "SGIS", polygons=True)
    assert records[YONGSIN]["area_geometry"].area > 100_000
