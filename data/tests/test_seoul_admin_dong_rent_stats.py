from collections import Counter
from datetime import date
from decimal import Decimal

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from data.handling.price.aggregate_seoul_rent_benchmarks import price_stats
from data.handling.price.run_seoul_admin_dong_rent_stats import enriched_ledger, validate
from data.integration import assign_rent_current_admin_dongs as current
from data.integration import enrich_detached_rent_roads as roads

import pytest

from data.handling.price.aggregate_seoul_rent_benchmarks import price_stats
from data.handling.price.run_seoul_admin_dong_rent_stats import validate
from data.integration import assign_rent_current_admin_dongs as current


REFERENCE = date(2026, 10, 30)
FIRST, SECOND = "1111051500", "1111053000"
LEGAL = "1111010100"
PARCEL = "1111010100000070000"
MONTH = "2026-01"


def test_current_jurisdiction_applies_to_historical_contract():
    trade = dict(sigungu_code="11110", legal_dong_name="청운동", contract_date=date(2026, 1, 1), jibun="7")
    names = {("11110", "청운동"): {LEGAL}}
    assert current.assign_trade(trade, names, {LEGAL: {FIRST}}, {}) == (
        LEGAL, PARCEL, FIRST, "UNIQUE_CURRENT_JURISDICTION")


def test_multiple_jurisdictions_require_a_unique_compatible_parcel():
    trade = dict(sigungu_code="11110", legal_dong_name="청운동", jibun="7")
    names = {("11110", "청운동"): {LEGAL}}
    jurisdictions = {LEGAL: {FIRST, SECOND}}
    assert current.assign_trade(trade, names, jurisdictions, {PARCEL: {SECOND}}) == (
        LEGAL, PARCEL, SECOND, "UNIQUE_CURRENT_NAVIGATION")
    for candidates in ({FIRST, SECOND}, {None, SECOND}, {"1111099999"}):
        assert current.assign_trade(trade, names, jurisdictions, {PARCEL: candidates})[2:] == (
            None, "PARCEL_EVIDENCE_CONFLICT")
    assert current.assign_trade(dict(trade, jibun=None), names, jurisdictions, {})[2:] == (
        None, "NO_VALID_PARCEL")
    assert current.assign_trade(dict(trade, legal_dong_code="1111010200"), names, jurisdictions, {})[2:] == (
        None, "LEGAL_DONG_CODE_CONFLICT")


def test_unverified_parcel_link_is_preserved_as_conflicting_evidence():
    buildings = [dict(building_mgmt_no="a", admin_dong_id=FIRST, admin_reference_status="MATCHED",
                      reference_period="2026-10")]
    parcels = [
        dict(building_mgmt_no="a", parcel_key=PARCEL, mapping_status="MATCHED", reference_period="2026-10"),
        dict(building_mgmt_no=None, parcel_key=PARCEL, mapping_status="CONFLICT", reference_period="2026-10"),
    ]
    assert current.navigation_index(buildings, parcels, {FIRST, SECOND}, "2026-10")[PARCEL] == {FIRST, None}


def test_detached_approval_year_uses_current_admin_and_buildings_approved_by_contract_day():
    names = {("11110", "청운동"): {LEGAL}}
    jurisdictions = {LEGAL: {FIRST, SECOND}}
    trade = dict(sigungu_code="11110", legal_dong_name="청운동", housing_type="DETACHED", jibun=None,
                 build_year=2026, build_year_status="VALID", contract_date=date(2026, 2, 1))
    first = dict(admin_dong_id=FIRST, admin_reference_status="MATCHED", approval_date=date(2026, 1, 15),
                 reference_period="2026-10")
    second = dict(first, admin_dong_id=SECOND, approval_date=date(2026, 3, 1))
    cohorts = {(LEGAL, 2026): [first, second]}
    assert current.assign_trade(trade, names, jurisdictions, {}, cohorts) == (
        LEGAL, None, FIRST, current.APPROVAL_YEAR_METHOD)
    assert current.assign_trade(dict(trade, contract_date=date(2026, 3, 1)), names, jurisdictions, {}, cohorts)[2:] == (
        None, "NO_VALID_PARCEL")

    for excluded in (dict(trade, housing_type="APARTMENT"), dict(trade, build_year_status="MISSING")):
        assert current.assign_trade(excluded, names, jurisdictions, {}, cohorts)[2:] == (None, "NO_VALID_PARCEL")
    for conflicting in (dict(first, admin_reference_status="UNVERIFIED"), dict(first, admin_dong_id="1111099999")):
        assert current.assign_trade(trade, names, jurisdictions, {}, {(LEGAL, 2026): [first, conflicting]})[2:] == (
            None, "NO_VALID_PARCEL")

    assert current.assign_trade(dict(trade, jibun="7"), names, jurisdictions, {PARCEL: {SECOND}}, cohorts)[2:] == (
        SECOND, "UNIQUE_CURRENT_NAVIGATION")


def test_road_export_parses_only_new_contracts_and_keeps_source_line(tmp_path):
    path = tmp_path / "roads.csv"
    path.write_text(
        '검색조건\n'
        'NO,시군구,도로명,계약구분,계약면적(㎡),계약년월,계약일,보증금(만원),월세금(만원),건축년도,계약기간\n'
        '1,서울특별시 종로구 청운동,자하문로,신규,34.00,202601,10,"1,000",60,1992,202601~202801\n'
        '2,서울특별시 종로구 청운동,자하문로,갱신,34.00,202601,10,"1,000",60,1992,202601~202801\n',
        'NO,시군구,도로명,계약구분,계약면적(㎡),계약년월,계약일,보증금(만원),월세금(만원),건축년도\n'
        '1,서울특별시 종로구 청운동,자하문로,신규,34.00,202601,10,"1,000",60,1992\n'
        '2,서울특별시 종로구 청운동,자하문로,갱신,34.00,202601,10,"1,000",60,1992\n',
        encoding="cp949",
    )
    key = roads.trade_key(dict(sigungu_code="11110", legal_dong_name="청운동", contract_date=date(2026, 1, 10),
                               gross_floor_area=Decimal("34"), deposit_won=10_000_000, monthly_rent_won=600_000,
                               build_year=1992))
    base, by_period = roads.read_road_export(path, {"종로구": "11110"})
    assert base == {key: [("자하문로", 3)]}
    assert by_period == {(key, roads.contract_period("26.01~28.01")): [("자하문로", 3)]}
    assert roads.read_road_export(path, {"종로구": "11110"}) == {key: [("자하문로", 3)]}


def test_road_match_rejects_ambiguity_and_retains_direct_assignment():
    key = ("11110",)
    source = {key: [("자하문로", 12)]}
    address = {("11110", "자하문로"): {SECOND}}
    admins = {FIRST, SECOND}
    assert roads.choose_road(key, {key: 1}, source, address, admins, None, "NO_VALID_PARCEL") == (
        "자하문로", 12, SECOND, "ROAD_ASSIGNED")
    assert roads.choose_road(key, {key: 1}, source, address, admins, FIRST, current.APPROVAL_YEAR_METHOD)[-1] == (
        "APPROVAL_YEAR_CONFLICT_ROAD_USED")
    assert roads.choose_road(key, {key: 1}, source, address, admins, FIRST, "UNIQUE_CURRENT_NAVIGATION")[-1] == (
        "EXISTING_ASSIGNMENT_CONFLICT")
    assert roads.choose_road(key, {key: 1}, source, address, admins, None, "LEGAL_DONG_CODE_CONFLICT")[-1] == (
        "EXISTING_EVIDENCE_CONFLICT")
    assert roads.choose_road(key, {key: 2}, source, address, admins, None, "")[-1] == "AMBIGUOUS_CONTRACT"
    assert roads.choose_road(key, {key: 1}, {key: [*source[key], *source[key]]}, address, admins, None, "")[-1] == (
        "AMBIGUOUS_CONTRACT")
    assert roads.choose_road(key, {key: 1}, source, {("11110", "자하문로"): admins}, admins, None, "")[-1] == (
        "MULTIPLE_ROAD_ADMINS")
    assert roads.choose_road(key, {key: 1}, source, address, {FIRST}, None, "")[-1] == "OUTSIDE_LEGAL_JURISDICTION"


def test_enriched_ledger_preserves_historical_admin_and_unmatched_detached_rows(tmp_path):
    path = tmp_path / "rent.parquet"
    source = pa.Table.from_pylist([
        dict(record_id="a", handled_record_id="83-a", housing_type="DETACHED", admin_dong_id=FIRST),
        dict(record_id="b", handled_record_id="83-b", housing_type="DETACHED", admin_dong_id=None),
        dict(record_id="c", handled_record_id="83-c", housing_type="APARTMENT", admin_dong_id=FIRST),
    ])
    pq.write_table(source, path)
    table, validation = enriched_ledger(path, REFERENCE, "v",
                                        {"a": dict(current_admin_dong_id=SECOND, road_match_status="ROAD_ASSIGNED")})
    assert validation["status"] == "PASS"
    assert table["record_id"].to_pylist() == ["a", "b"]
    assert table["admin_dong_id"].to_pylist() == [FIRST, None]
    assert table["current_admin_dong_id"].to_pylist() == [SECOND, None]
    assert table["road_match_status"].to_pylist() == ["ROAD_ASSIGNED", "NOT_IN_PRICE_SAMPLE"]


def test_additional_assignment_preserves_consensus_and_estimate_quality():
    key = ("11110",)
    approved = date(1992, 1, 1)
    trade = dict(contract_period_raw="26.01~28.01", build_year=1992, build_year_status="VALID",
                 contract_date=date(2026, 1, 10))
    pk = (key, roads.contract_period(trade["contract_period_raw"]))
    context = roads.RoadEvidence(
        Counter({key: 2}), Counter({pk: 1}),
        {key: [("자하문로", 4), ("자하문로", 8)]}, {pk: [("자하문로", 4)]},
        {}, {("11110", "자하문로", LEGAL): {SECOND}}, set(),
        {("11110", LEGAL, "기타로", 1992): [(approved, FIRST)] * 19 + [(approved, SECOND)]}, {},
    )
    allowed = {FIRST, SECOND}
    assert context.additional_admin(trade, key, LEGAL, allowed, "자하문로", 4, "MULTIPLE_ROAD_ADMINS")["method"] == (
        roads.ROAD_LEGAL)
    assert context.additional_admin(trade, key, LEGAL, allowed, None, None, "AMBIGUOUS_CONTRACT")["method"] == (
        roads.CONTRACT_TERM)
    context.trade_period_counts.clear()
    result = context.additional_admin(trade, key, LEGAL, allowed, None, None, "AMBIGUOUS_CONTRACT")
    assert (result["method"], result["admin"], result["lines"]) == (roads.CONSENSUS, SECOND, [4, 8])
    assert roads.admin_quality(result["admin"], result["method"]) is None
    result = context.additional_admin(trade, key, LEGAL, allowed, "기타로", 4, "MULTIPLE_ROAD_ADMINS")
    assert result["method"] == roads.BUILDING_SHARE and result["admin_building_n"] == 19
    assert roads.admin_quality(result["admin"], result["method"]) == "Estimated"
    context.road_buildings["11110", LEGAL, "기타로", 1992].append((approved, SECOND))
    assert context.additional_admin(trade, key, LEGAL, allowed, "기타로", 4, "MULTIPLE_ROAD_ADMINS") is None
    assert roads.admin_quality(None, "MULTIPLE_ROAD_ADMINS") == "Unverified"
    assert roads.admin_quality(FIRST, current.APPROVAL_YEAR_METHOD) == "Estimated"


def prices(number, admin=FIRST, rent_type="MONTHLY_RENT", **values):
    return dict(dict(
        record_id=f"r{number}", handled_record_id=f"a{number}", sample_id=f"s{number}", sigungu_code="11110",
        admin_dong_id=admin, period=MONTH, housing_type="APARTMENT", rent_type=rent_type,
        deposit_won=number * 100, monthly_rent_won=number * 10 if rent_type == "MONTHLY_RENT" else None,
        cancellation_status="NOT_CANCELLED", assignment_method="fixture",
        admin_quality=roads.admin_quality(admin, "fixture"),
    ), **values)


def test_statistics_match_shared_math_and_keep_unassigned_and_empty_distinct():
    assignments = [prices(1), prices(2), prices(3, admin=None), prices(4, rent_type="JEONSE")]
    admins = {FIRST: "region-a", SECOND: "region-b"}
    results = [row for row, _ in current.aggregate(assignments, admins, {MONTH}, "v", REFERENCE, 3, 100, 10)]
    for row in results:
        row["estimated_n"] = 0
    by_key = {(r["admin_dong_id"], r["rent_type"]): r for r in results if r["housing_type"] == "APARTMENT"}
    month = by_key[FIRST, "MONTHLY_RENT"]
    assert month["n"] == 2 and month["sample_status"] == "INSUFFICIENT"
    assert month["mean_rent_won"] == price_stats([10, 20])["mean"]
    assert month["median_rent_won"] == price_stats([10, 20])["median"]
    assert month["rent_histogram"] == [
        dict(lower_won=10, upper_exclusive_won=20, n=1), dict(lower_won=20, upper_exclusive_won=30, n=1)]
    assert by_key[FIRST, "JEONSE"]["rent_histogram"] == []
    assert by_key[SECOND, "MONTHLY_RENT"]["n"] == 0
    assert by_key[SECOND, "MONTHLY_RENT"]["median_deposit_won"] is None
    benchmarks = [
        dict(region_level="SIGUNGU", region_code="11110", period=MONTH, housing_type="APARTMENT", rent_type=rent, n=n)
        for rent, n in (("MONTHLY_RENT", 3), ("JEONSE", 1))
    ]
    assert all(r["status"] == "PASS" for r in validate(assignments, results, benchmarks, admins, {MONTH}, 4).values())
    with pytest.raises(ValueError, match="Invalid output"):
        validate([*assignments, assignments[0]], results, benchmarks, admins, {MONTH}, 5)
