from collections import Counter
from datetime import date
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from data.handling.housing import run_navigation_building_link as run
from data.integration import link_navigation_buildings as link
from data.common.manifest import read_json


FIRST = "1111010100" + "0" * 14 + "1"
SECOND = "1111010100" + "0" * 14 + "2"
ABSENT = "4111010100" + "0" * 14 + "1"
PARCEL = "1111010100" + "0" + "0001" + "0000"
ROAD = "111103100012:0:0094:0000"
OTHER_ROAD = "111103100012:0:95:0"


def building(number, road):
    values = dict.fromkeys(run.NAV_FIELDS)
    values.update(
        record_id=f"nav-{number}", building_mgmt_no=number, sigungu_code="11110",
        admin_dong_id="1111051500", admin_dong_id_status="VALID", region_code_system="MOIS_ADMIN_DONG",
        region_code_version=run.PERIOD, road_address_key=road, road_address_key_status="VALID",
        coordinate_source_crs="EPSG:5179", coordinate_target_crs="EPSG:4326",
        building_center_lon=126.98, building_center_lat=37.57, building_center_status="VALID",
        entrance_lon=None, entrance_lat=None, entrance_status="NOT_PROVIDED",
    )
    return values


def parcel(rid, number, road=ROAD):
    return dict(record_id=rid, building_mgmt_no=number, parcel_key=PARCEL, sigungu_code="11110",
                road_address_key=road, road_address_key_status="VALID")


def basic(pk="a", **overrides):
    values = dict.fromkeys(run.REGISTRY_FIELDS)
    values.update(
        record_id=f"basic-{pk}", registry_pk=pk, registry_kind_code="2", sigungu_code="11110",
        parcel_key=PARCEL, parcel_key_status="VALID", road_address_key=ROAD, road_address_key_status="VALID",
        building_mgmt_no_status="UNVERIFIED", legal_dong_code_status="UNVERIFIED", admin_dong_id=None,
        admin_dong_id_status="UNVERIFIED", admin_dong_code_system=None, admin_dong_code_version=None,
        region_code_system="KR_LEGAL_DONG", region_code_version=None,
    )
    values.update(overrides)
    return values


def choose(row, buildings, parcels, title=None):
    nav = link.index_unique(buildings, "building_mgmt_no")
    roads, by_parcel, _ = link.navigation_evidence(nav, parcels)
    counts = Counter([link.road_key(row)])
    return link.registry_decision(row, title, nav, roads, by_parcel, counts)


def test_verified_number_and_address_conflict():
    buildings = [building(FIRST, ROAD), building(SECOND, OTHER_ROAD)]
    parcels = [parcel("p1", FIRST, ROAD), parcel("p2", SECOND, OTHER_ROAD)]
    row = basic(building_mgmt_no=FIRST, building_mgmt_no_status="VALID")
    assert choose(row, buildings, parcels)[::2] == (FIRST, "MATCHED")
    assert choose(dict(row, road_address_key=OTHER_ROAD), buildings, parcels)[2:] == (
        "CONFLICT", "NUMBER_ADDRESS_CONFLICT")
    title = dict(building_mgmt_no=SECOND, building_mgmt_no_status="VALID")
    assert choose(row, buildings, parcels, title)[2] == "CONFLICT"


def test_road_parcel_combination_and_parcel_only():
    buildings = [building(FIRST, ROAD), building(SECOND, OTHER_ROAD)]
    parcels = [parcel("p1", FIRST, ROAD), parcel("p2", SECOND, OTHER_ROAD)]
    assert choose(basic(), buildings, parcels)[0] == FIRST
    result = choose(basic(road_address_key=None), buildings, parcels)
    assert result[:3] == (None, [FIRST, SECOND], "MULTIPLE_CANDIDATES")
    assert choose(basic(road_address_key=None), buildings, parcels[:1])[2] == "UNVERIFIED"


def test_road_parcel_disagreement_and_missing_keys():
    buildings = [building(FIRST, ROAD), building(SECOND, OTHER_ROAD)]
    assert choose(basic(), buildings, [parcel("p2", SECOND, OTHER_ROAD)])[2] == "CONFLICT"
    assert choose(basic(road_address_key=None, parcel_key=None), buildings, [])[2] == "UNMATCHED"
    nav = {FIRST: building(FIRST, None)}
    roads, parcels, groups = link.navigation_evidence(nav, [parcel("p1", FIRST, None)])
    assert not roads and not parcels
    assert next(iter(groups))[2:] == ("UNVERIFIED", "ROAD_KEY_UNVERIFIED")


def test_parcel_lineage_and_orphan_records():
    nav = {FIRST: building(FIRST, ROAD)}
    _, by_parcel, groups = link.navigation_evidence(nav, [
        parcel("p1", FIRST, "111103100012:0:94:0"), parcel("p2", FIRST), parcel("p3", ABSENT),
    ])
    assert by_parcel[PARCEL] == {FIRST}
    assert groups[FIRST, PARCEL, "MATCHED", "BUILDING_NUMBER_ROAD_AND_DISTRICT"] == ["p1", "p2"]
    assert groups[ABSENT, PARCEL, "UNMATCHED", "BUILDING_NUMBER_NOT_FOUND"] == ["p3"]
    _, by_parcel, groups = link.navigation_evidence(nav, [parcel("p1", FIRST), parcel("p2", FIRST, OTHER_ROAD)])
    assert not by_parcel
    assert groups[FIRST, PARCEL, "CONFLICT", "MIXED_PARCEL_RELATION_EVIDENCE"] == ["p1"]


def test_region_edition_and_coordinate_status():
    row = building(FIRST, ROAD)
    assert link.coordinate_status(row, "building_center") == "VALID"
    assert link.coordinate_status(row, "entrance") == "MISSING"
    assert link.coordinate_status(dict(row, building_center_lat=float("nan")), "building_center") == "INVALID"
    code, system = row["admin_dong_id"], row["region_code_system"]
    master = (system, "2026-10", {code: "11110"})
    assert link.region_reference(code, system, "2026-10", "VALID", None, "11110") == (code, "PENDING_MASTER")
    assert link.region_reference(code, system, "2026-09", "VALID", master, "11110") == (None, "PENDING_MASTER")
    assert link.region_reference(code, system, "2026-10", "VALID", master, "11110") == (code, "MATCHED")
    assert link.region_reference(code, system, "2026-10", "VALID", master, "11140") == (None, "CONFLICT")


@pytest.fixture
def small_inputs():
    title = dict.fromkeys(run.TITLE_FIELDS)
    title.update(registry_pk="a", registry_kind_code="2", record_id="title-a", parent_registry_pk="missing",
                 building_mgmt_no=None, building_mgmt_no_status="UNVERIFIED", approval_date=date(2000, 1, 1))
    return {
        "basic": pa.Table.from_pylist([basic(), basic("b", registry_kind_code="1", parent_registry_pk="b")]),
        "title": pa.Table.from_pylist([title]),
        "building": pa.Table.from_pylist([building(FIRST, ROAD)]),
        "parcel": pa.Table.from_pylist([parcel("p1", FIRST), parcel("p2", ABSENT)]),
    }


def test_staging_tables_and_lineage(tmp_path, small_inputs):
    inputs = small_inputs
    output, results, audit = run.process_tables(inputs, {})
    assert all(result["status"] == "PASS" for result in results.values())
    assert len(output["registry"]) == len(output["link"]) == 2
    assert output["registry"][0]["title_parent_link_status"] == "UNMATCHED"
    assert output["registry"][1]["parent_link_status"] == "CONFLICT"
    assert output["link"][0]["building_mgmt_no"] == FIRST
    assert output["link"][1]["mapping_status"] == "NOT_APPLICABLE"
    assert audit["parcel_source_rows_by_reason"]["BUILDING_NUMBER_NOT_FOUND"] == 1
    run.write_outputs(tmp_path, output, inputs)
    assert "building_center_lon" not in pq.read_schema(tmp_path / run.NAMES["building"]).names
    assert pq.read_table(tmp_path / run.NAMES["parcel"])["parcel_key"][0].as_py() == PARCEL
    sources = dict.fromkeys(inputs, "source.parquet")
    edges = list(run.lineage(tmp_path, run.staging(run.DATASET, "test_run"), sources, {}))
    assert {edge["input_record_id"] for edge in edges if edge["relation_type"] != "PARCEL_RELATION_EVIDENCE"} == {
        "basic-a", "basic-b", "title-a", f"nav-{FIRST}", "p1", "p2",
    }
    assert [edge["input_record_id"] for edge in edges if edge["relation_type"] == "PARCEL_RELATION_EVIDENCE"] == [
        output["parcel"][0]["handled_record_id"],
    ]
    assert {edge["handled_record_id"] for edge in edges} == {
        row["handled_record_id"] for rows in output.values() for row in rows
    }
    with pytest.raises(ValueError, match="duplicate registry_pk"):
        link.index_unique([basic(), basic()], "registry_pk")


def test_replay(tmp_path, small_inputs, monkeypatch):
    # Keep temporary paths short enough for Windows' default path limit.
    monkeypatch.setattr(run, "DATASET", "nav")
    paths = {}
    for kind, table in small_inputs.items():
        path = tmp_path / f"{kind}.parquet"
        pq.write_table(table, path)
        paths[kind] = path.name
    evidence = {tmp_path / path for path in paths.values()}
    monkeypatch.setattr(run, "input_tables", lambda root, folders: (small_inputs, paths, evidence))
    args = SimpleNamespace(actor="Tester", region_master_run=None, previous_run=None, run_tests=False)
    first = run.build_run(args, tmp_path, "a")
    args.previous_run = "a"
    repeat = run.build_run(args, tmp_path, "b")
    assert first["status"] == repeat["status"] == "PENDING_VALIDATION"
    management = tmp_path / "validation" / run.DATASET / "handling"
    result = read_json(management / "runs" / "b" / "validation_report.json")
    assert result["reproducibility"] == result["lineage_integrity"] == "PASS"
    assert result["pytest_status"] == "NOT_RUN"
    assert (management / "service_eligibility.json").is_file()
