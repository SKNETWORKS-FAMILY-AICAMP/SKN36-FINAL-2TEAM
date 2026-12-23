from datetime import date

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


def prices(number, admin=FIRST, rent_type="MONTHLY_RENT", **values):
    return dict(dict(
        record_id=f"r{number}", handled_record_id=f"a{number}", sample_id=f"s{number}", sigungu_code="11110",
        admin_dong_id=admin, period=MONTH, housing_type="APARTMENT", rent_type=rent_type,
        deposit_won=number * 100, monthly_rent_won=number * 10 if rent_type == "MONTHLY_RENT" else None,
        cancellation_status="NOT_CANCELLED", assignment_method="fixture",
    ), **values)


def test_statistics_match_shared_math_and_keep_unassigned_and_empty_distinct():
    assignments = [prices(1), prices(2), prices(3, admin=None), prices(4, rent_type="JEONSE")]
    admins = {FIRST: "region-a", SECOND: "region-b"}
    results = [row for row, _ in current.aggregate(assignments, admins, {MONTH}, "v", REFERENCE, 3, 100, 10)]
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
