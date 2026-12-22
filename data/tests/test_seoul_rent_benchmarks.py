from datetime import date
from decimal import Decimal

import pyarrow as pa
import pytest

from data.handling.price import aggregate_seoul_rent_benchmarks as stats
from data.handling.price.run_seoul_rent_benchmarks import BENCHMARK_SCHEMA, SAMPLE_SCHEMA, validate_aggregation


DISTRICTS = {"11110", "11140"}


def trade(number, **values):
    source = dict(record_id=f"rent-{number}", handled_record_id=f"source-{number}", contract_date=date(2026, 10, 1),
                  contract_month="2026-10", sido_code="11", sigungu_code="11110", legal_dong_code="1111010100",
                  admin_dong_id=None, admin_match_status="TIME_MISMATCH", price_region_scope="LEGAL_DONG",
                  parcel_key=None, building_mgmt_no=None, housing_type="APARTMENT", rent_type="MONTHLY_RENT",
                  contract_type="NEW", deposit_won=10, monthly_rent_won=10, cancellation_status=None,
                  quality_status="PASS")
    return dict(source, **values)


def find(rows, code, rent="MONTHLY_RENT", housing="APARTMENT"):
    return next(r for r in rows if (r["region_code"], r["rent_type"], r["housing_type"]) == (code, rent, housing))


def test_city_stats_are_weighted_by_transactions_and_use_unrounded_inputs():
    inputs = [trade(1, deposit_won=100, monthly_rent_won=10),
              trade(2, deposit_won=200, monthly_rent_won=20),
              trade(3, deposit_won=900, monthly_rent_won=30, sigungu_code="11140")]
    samples, rows, members, _ = stats.aggregate(inputs, DISTRICTS, "v", 30)
    city = find(rows, "11")
    assert city["n"] == 3 and city["mean_deposit_won"] == Decimal("400")
    assert city["median_deposit_won"] == Decimal("200") and city["median_rent_won"] == Decimal("20")
    assert city["p25_deposit_won"] == Decimal("150") and city["p75_deposit_won"] == Decimal("550")
    assert city["admin_unmatched_count"] == 3 and city["sample_status"] == "INSUFFICIENT"
    assert find(rows, "11110")["n"] == 2 and find(rows, "11140")["n"] == 1
    assert all(result["status"] == "PASS" for result in validate_aggregation(samples, rows, members, 3).values())
    assert len(pa.Table.from_pylist(samples, schema=SAMPLE_SCHEMA)) == 3
    assert len(pa.Table.from_pylist(rows, schema=BENCHMARK_SCHEMA)) == 24


def test_jeonse_uses_deposit_only_and_exclusions_are_counted():
    inputs = [trade(1, rent_type="JEONSE", deposit_won=500, monthly_rent_won=0),
              trade(2, contract_type="RENEWAL"), trade(3, contract_type="UNKNOWN"),
              trade(4, cancellation_status="CANCELLED"), trade(5, monthly_rent_won=0),
              trade(6, sigungu_code=None)]
    samples, rows, _, audit = stats.aggregate(inputs, DISTRICTS, "v", 30)
    jeonse = find(rows, "11", "JEONSE")
    monthly = find(rows, "11")
    assert jeonse["n"] == 1 and jeonse["median_deposit_won"] == Decimal("500")
    assert jeonse["median_rent_won"] is None and samples[0]["monthly_rent_won"] is None
    assert jeonse["cancellation_unconfirmed_count"] == 1
    assert monthly["source_count"] == monthly["excluded_count"] == 4
    assert monthly["renewal_excluded_count"] == monthly["unknown_excluded_count"] == 1
    assert monthly["n"] == 0 and monthly["median_deposit_won"] is None and monthly["coverage"] == 0
    assert audit["UNVERIFIED_UPPER_REGION"] == 1
    empty = find(rows, "11140")
    assert empty["source_count"] == empty["n"] == 0
    assert empty["coverage"] is None and empty["sample_status"] == "EMPTY"


def test_identical_observations_are_retained_but_duplicate_id_is_rejected():
    inputs = [trade(1), trade(2)]
    samples, rows, _, _ = stats.aggregate(inputs, DISTRICTS, "v", 2)
    assert len(samples) == 2 and find(rows, "11")["sample_status"] == "SUFFICIENT"
    with pytest.raises(ValueError, match="Duplicate or missing transaction"):
        stats.aggregate([trade(1), trade(1)], DISTRICTS, "v", 30)


def test_wrong_month_is_rejected():
    with pytest.raises(ValueError, match="Contract date and month"):
        stats.aggregate([trade(1, contract_month="2026-09")], DISTRICTS, "v", 30)
