import json
from datetime import date
from decimal import Decimal

import pytest
import pyarrow.parquet as pq

from data.handling.finance import (
    handle_base_rate as base,
    handle_rent_conversion as rent,
    handle_brokerage_fee as broker,
)


def test_base_rate():
    table = pq.read_table(base.OUTPUT)
    ids = table["handled_record_id"].to_pylist()

    assert len(ids) == len(set(ids))
    assert all(ids)
    assert base.get_base_rate(table, date(2026, 12, 18)) == Decimal("0.0325")
    assert base.get_base_rate(table, date(2015, 10, 31)) is None


@pytest.mark.parametrize("rate, expected", [
    ("0.0325", "0.0525"),
    ("0.09", "0.10"),
    ("0", "0.02"),
])
def test_legal_rate(rate, expected):
    assert rent.calculate_legal_rate(Decimal(rate)) == Decimal(expected)


def test_rent_conversion():
    assert rent.calculate_monthly_limit(
        100_000_000, Decimal("0.0325")
    ) == 437_500

    assert rent.calculate_equivalent_monthly_rent(
        10_000_000, 500_000, Decimal("0.06")
    ) == Decimal("550000")


@pytest.mark.parametrize("deposit, monthly, expected", [
    (10_000_000, 300_000, 31_000_000),
    (10_000_000, 500_000, 60_000_000),
    (10_000_000, 400_000, 50_000_000),
])
def test_transaction_amount(deposit, monthly, expected):
    assert broker.calculate_transaction_amount(
        deposit, monthly
    ) == expected


@pytest.mark.parametrize("deposit, expected", [
    (49_000_000, 200_000),
    (50_000_000, 200_000),
    (100_000_000, 300_000),
    (600_000_000, 2_400_000),
])
def test_brokerage_fee(deposit, expected):
    records = pq.read_table(broker.OUTPUT).to_pylist()
    assert broker.preview_housing_lease_fee(
        records, deposit, 0
    ) == expected


def test_invalid_inputs():
    with pytest.raises(ValueError):
        rent.calculate_legal_rate(Decimal("-0.01"))

    with pytest.raises(ValueError):
        broker.calculate_transaction_amount(-1000, 0)


def test_output_integrity():
    for module in (base, broker):
        table = pq.read_table(module.OUTPUT)
        source = pq.read_table(
            base.INPUT if module is base else broker.TABLE_INPUT
        )

        assert table.num_rows == source.num_rows
        assert set(table["input_record_id"].to_pylist()) == set(
            source["record_id"].to_pylist()
        )

    rule = json.loads(rent.OUTPUT.read_text(encoding="utf-8"))
    assert len(rule["source_records"]) == 2
    assert rule["handling_quality_status"] == "WARNING"