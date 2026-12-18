import hashlib
import json
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pyarrow as pa
import pyarrow.parquet as pq

from data.preprocessing.preprocess_brokerage_tables import validate_ranges

# 경로 및 환경 설정
STORAGE = Path(__file__).resolve().parents[2] / "storage"
INTERIM_DIR = STORAGE / "interim" / "legal"
STAGING_DIR = STORAGE / "processed" / ".staging" / "finance_legal"

DATASET_ID = "brokerage_fee_rules"
VERSION = "1.0.0"

LAW_INPUT = INTERIM_DIR / "brokerage_laws_cleaned.jsonl"
TABLE_INPUT = INTERIM_DIR / "brokerage_tables_cleaned.parquet"
OUTPUT = STAGING_DIR / f"{DATASET_ID}.parquet"


def make_id(*values):
    return hashlib.sha256("|".join(values).encode()).hexdigest()


def calculate_transaction_amount(deposit_won, monthly_rent_won):
    if any(type(v) is not int or v < 0
           for v in (deposit_won, monthly_rent_won)):
        raise ValueError("Invalid amount")

    amount = deposit_won + monthly_rent_won * 100
    return amount if amount >= 50_000_000 else (
        deposit_won + monthly_rent_won * 70
    )


def matches_amount(row, amount):
    for bound, inclusive, operator in (
        ("transaction_amount_min", "min_inclusive", "min"),
        ("transaction_amount_max", "max_inclusive", "max"),
    ):
        value = row[bound]
        if value is None:
            continue
        if amount == value and not row[inclusive]:
            return False
        if operator == "min" and amount < value:
            return False
        if operator == "max" and amount > value:
            return False
    return True


def preview_housing_lease_fee(records, deposit_won, monthly_rent_won):
    amount = calculate_transaction_amount(deposit_won, monthly_rent_won)

    matches = [
        row for row in records
        if row["property_type"] == "housing"
        and row["transaction_type"] == "lease"
        and matches_amount(row, amount)
    ]

    if len(matches) != 1:
        raise ValueError("Invalid matching rule")

    rule = matches[0]

    if rule["commission_limit_status"] not in {"VALID", "NOT_APPLICABLE"}:
        raise ValueError("Unverified commission limit")

    fee = Decimal(amount) * rule["max_commission_rate"]
    limit = rule["commission_limit"]

    return int(min(fee, limit) if limit is not None else fee)


def main():
    table = pq.read_table(TABLE_INPUT).sort_by("record_id")
    records = table.to_pylist()
    laws = [
        json.loads(line)
        for line in LAW_INPUT.read_text(encoding="utf-8-sig").splitlines()
        if line.strip()
    ]

    for rows in (records, laws):
        ids = [row["record_id"] for row in rows]
        if not ids or not all(ids) or len(ids) != len(set(ids)):
            raise ValueError("Invalid record IDs")
        if any(r["quality_status"] not in {"PASS", "WARNING"} for r in rows):
            raise ValueError("Invalid source quality")

    validate_ranges(records)

    references = []

    for row in records:
        rate = row["max_commission_rate"]

        if not isinstance(rate, Decimal) or not rate.is_finite() or not 0 < rate <= 1:
            raise ValueError("Invalid commission rate")

        names = {"공인중개사법", "공인중개사법 시행규칙"}

        if row["property_type"] == "housing":
            names.add("서울특별시 주택 중개보수 등에 관한 조례")

        refs = sorted(
            law["record_id"] for law in laws
            if law["law_name"] in names
        )

        if not refs:
            raise ValueError("Missing legal references")

        references.append(refs)

    ids = table["record_id"].to_pylist()

    columns = {
        "handled_record_id": [make_id(DATASET_ID, i) for i in ids],
        "input_record_id": ids,
        "lineage_id": [make_id(i, *r) for i, r in zip(ids, references)],
        "legal_reference_candidate_ids": references,
        "legal_reference_status": ["UNVERIFIED"] * len(ids),
        "handling_version": [VERSION] * len(ids),
        "calculation_version": [VERSION] * len(ids),
        "handling_quality_status": ["WARNING"] * len(ids),
    }

    for name, values in columns.items():
        table = table.append_column(name, pa.array(values))

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    temp = OUTPUT.with_name(f".{uuid4().hex}.tmp")

    try:
        pq.write_table(table, temp, compression="zstd")

        if not pq.read_table(temp).equals(table):
            raise ValueError("Output verification failed")

        temp.replace(OUTPUT)
    finally:
        temp.unlink(missing_ok=True)

    print(f"INPUT LAWS: {len(laws)}")
    print(f"OUTPUT RULES: {table.num_rows}")
    print("RANGE VALIDATION: PASS")
    print("LEGAL REFERENCE: UNVERIFIED")
    print("SERVICE ELIGIBILITY: PENDING")
    print(f"OUTPUT: {OUTPUT}")


if __name__ == "__main__":
    main()