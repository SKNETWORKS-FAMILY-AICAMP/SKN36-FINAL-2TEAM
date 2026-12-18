import hashlib
import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pyarrow.parquet as pq

from data.handling.finance.handle_base_rate import (
    OUTPUT as BASE_RATE_PATH,
    get_base_rate,
)

# 경로 및 환경 설정
STORAGE = Path(__file__).resolve().parents[2] / "storage"
INTERIM_DIR = STORAGE / "interim" / "legal"
STAGING_DIR = STORAGE / "processed" / ".staging" / "finance_legal"

DATASET_ID = "legal_conversion_rules"
VERSION = "1.0.0"

INPUT = INTERIM_DIR / "legal_conversion_articles_cleaned.jsonl"
OUTPUT = STAGING_DIR / f"{DATASET_ID}.jsonl"

REFERENCE_DATE = date(2026, 12, 18)
ANNUAL_CAP = Decimal("0.10")
RATE_SPREAD = Decimal("0.02")

TARGETS = {
    ("001248", "000702"): date(2026, 1, 2),
    ("004950", "000900"): date(2026, 7, 1),
}

SOURCE_FIELDS = """
record_id law_id law_mst law_name article_code article_key
effective_from article_effective_from effective_to effective_to_status
source_dataset_id source_file_name source_record_id source_row_number
source_locator source_version source_url preprocessing_version quality_status
""".split()


def make_id(*values):
    return hashlib.sha256("|".join(map(str, values)).encode()).hexdigest()


def validate_rate(rate):
    if not isinstance(rate, Decimal) or not rate.is_finite() or not 0 <= rate <= 1:
        raise ValueError("Invalid rate")


def validate_amount(amount):
    if type(amount) is not int or amount < 0:
        raise ValueError("Invalid amount")


def calculate_legal_rate(base_rate):
    validate_rate(base_rate)
    return min(ANNUAL_CAP, base_rate + RATE_SPREAD)


def calculate_monthly_limit(converted_deposit_won, base_rate):
    validate_amount(converted_deposit_won)
    return int(Decimal(converted_deposit_won) * calculate_legal_rate(base_rate) / 12)


def calculate_equivalent_monthly_rent(deposit_won, monthly_rent_won, annual_market_rate):
    validate_amount(deposit_won)
    validate_amount(monthly_rent_won)
    validate_rate(annual_market_rate)
    return Decimal(monthly_rent_won) + Decimal(deposit_won) * annual_market_rate / 12


def build_rule(records):
    indexed = {(r["law_id"], r["article_code"]): r for r in records}
    ids = [r["record_id"] for r in records]

    if len(records) != len(TARGETS) or set(indexed) != set(TARGETS):
        raise ValueError("Invalid legal articles")

    if not all(ids) or len(ids) != len(set(ids)):
        raise ValueError("Invalid record IDs")

    for key, row in indexed.items():
        if row["quality_status"] not in {"PASS", "WARNING"}:
            raise ValueError("Invalid source quality")

        if date.fromisoformat(row["effective_from"]) != TARGETS[key]:
            raise ValueError(f"Law edition mismatch: {key}")

        article_date = row.get("article_effective_from")
        if article_date and date.fromisoformat(article_date) > REFERENCE_DATE:
            raise ValueError("Future article edition")

    # 법령 원문과 계산 공식 대조
    for key, terms in (
        (("001248", "000702"), ["낮은비율", "한국은행", "기준금리"]),
        (("004950", "000900"), ["연1할", "연2퍼센트"]),
    ):
        text = re.sub(r"\s+", "", json.dumps(
            indexed[key]["article_structure"], ensure_ascii=False
        ))

        if not all(term in text for term in terms):
            raise ValueError(f"Formula evidence mismatch: {key}")

    lineage_id = make_id(*sorted(ids))

    return {
        "handled_record_id": make_id(
            "legal_conversion", lineage_id, VERSION, REFERENCE_DATE
        ),
        "lineage_id": lineage_id,
        "rule_type": "LEGAL_CONVERSION_CAP",
        "rule_name": "법정 월차임 전환 상한",
        "annual_cap": str(ANNUAL_CAP),
        "rate_spread": str(RATE_SPREAD),
        "rate_unit": "ratio",
        "formula": "min(annual_cap, base_rate + rate_spread)",
        "monthly_formula": "converted_deposit_won * rate / 12",
        "rounding_rule": "ROUND_FLOOR",
        "reference_date": REFERENCE_DATE.isoformat(),
        "effective_to": None,
        "effective_to_status": "UNVERIFIED",
        "applicable_scope": "주택 임대차 보증금의 전부 또는 일부를 월차임으로 전환하는 경우",
        "historical_application_verified": False,
        "market_conversion_rate": None,
        "market_conversion_rate_status": "UNVERIFIED",
        "source_records": [
            {field: row.get(field) for field in SOURCE_FIELDS}
            for _, row in sorted(indexed.items())
        ],
        "handling_version": VERSION,
        "calculation_version": VERSION,
        "handling_quality_status": "WARNING",
    }


def main():
    records = [
        json.loads(line)
        for line in INPUT.read_text(encoding="utf-8-sig").splitlines()
        if line.strip()
    ]

    rule = build_rule(records)
    base_rate = get_base_rate(pq.read_table(BASE_RATE_PATH), REFERENCE_DATE)

    if base_rate is None:
        raise ValueError("Reference-date base rate missing")

    legal_rate = calculate_legal_rate(base_rate)

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    temp = OUTPUT.with_name(f".{uuid4().hex}.tmp")

    try:
        temp.write_text(
            json.dumps(rule, ensure_ascii=False, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        if json.loads(temp.read_text(encoding="utf-8")) != rule:
            raise ValueError("Output verification failed")

        temp.replace(OUTPUT)
    finally:
        temp.unlink(missing_ok=True)

    print(f"INPUT LAWS: {len(records)}")
    print("OUTPUT RULES: 1")
    print(f"BASE RATE: {base_rate * 100}%")
    print(f"LEGAL CONVERSION RATE: {legal_rate * 100}%")
    print("FORMULA EVIDENCE CHECK: PASS")
    print("SERVICE ELIGIBILITY: PENDING")
    print(f"OUTPUT: {OUTPUT}")


if __name__ == "__main__":
    main()