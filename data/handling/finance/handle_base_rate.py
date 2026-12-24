import os
import hashlib
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq


# ==================================================
# 경로 및 환경 설정
# ==================================================

STORAGE = Path(
    os.getenv("ESCAPEHOME_DATA_STORAGE")
    or Path(__file__).resolve().parents[2] / "storage"
).expanduser().resolve()

INTERIM_DIR = STORAGE / "interim" / "finance"
PROCESSED_DIR = STORAGE / "processed" / "finance"
STAGING_DIR = STORAGE / "processed" / ".staging" / "finance_legal"

DATASET_ID = "base_rate_history"
VERSION = "1.0.0"

INPUT = INTERIM_DIR / "bok_base_rate_cleaned.parquet"
OUTPUT = STAGING_DIR / f"{DATASET_ID}.parquet"

RATE_TYPE = pa.decimal128(18, 10)


REQUIRED_COLUMNS = {
    "record_id",
    "stat_code",
    "item_code",
    "base_date",
    "base_rate",
    "quality_status",
    "source_dataset_id",
    "source_version",
    "preprocessing_version",
}


def handle_base_rate(
    table: pa.Table,
) -> tuple[pa.Table, list[date]]:

    table.validate(full=True)

    missing = REQUIRED_COLUMNS - set(table.column_names)

    if missing:
        raise ValueError(f"Missing columns: {sorted(missing)}")

    if table.num_rows == 0:
        raise ValueError("Empty input")

    if table.schema.field("base_date").type != pa.date32():
        raise TypeError("Invalid base_date type")

    if table.schema.field("base_rate").type != RATE_TYPE:
        raise TypeError("Invalid base_rate type")

    table = table.sort_by([
        ("base_date", "ascending")
    ])

    records = table.to_pylist()
    record_ids = set()
    dates = set()
    handled_ids = []

    for row in records:
        record_id = row["record_id"]
        base_date = row["base_date"]
        rate = row["base_rate"]

        if not record_id or record_id in record_ids:
            raise ValueError(f"Invalid record ID: {record_id}")

        if type(base_date) is not date:
            raise ValueError(f"Invalid date: {base_date}")

        if base_date in dates:
            raise ValueError(f"Duplicate date: {base_date}")

        if (
            row["stat_code"],
            row["item_code"],
        ) != ("722Y001", "0101000"):
            raise ValueError("Invalid BOK series code")

        if (
            not isinstance(rate, Decimal)
            or not rate.is_finite()
            or not Decimal("0") <= rate <= Decimal("1")
        ):
            raise ValueError(f"Invalid rate: {rate}")

        if row["quality_status"] not in {"PASS", "WARNING"}:
            raise ValueError(
                f"Invalid source quality: {record_id}"
            )

        record_ids.add(record_id)
        dates.add(base_date)

        handled_ids.append(
            hashlib.sha256(
                f"base_rate_history|{record_id}".encode()
            ).hexdigest()
        )

    # 관측 기간 내 누락 날짜 검사
    first_date = min(dates)
    last_date = max(dates)
    expected_days = (last_date - first_date).days + 1

    missing_dates = [
        first_date + timedelta(days=i)
        for i in range(expected_days)
        if first_date + timedelta(days=i) not in dates
    ]

    size = table.num_rows

    # 기존 quality_status 및 원본 추적 컬럼 유지
    extra_columns = {
        "handled_record_id": pa.array(
            handled_ids, type=pa.string()
        ),
        "input_record_id": table["record_id"],
        "handling_version": pa.array(
            [VERSION] * size, type=pa.string()
        ),
        "rate_unit": pa.array(
            ["ratio"] * size, type=pa.string()
        ),
        "handling_quality_status": pa.array(
            ["PASS"] * size, type=pa.string()
        ),
    }

    for name, values in extra_columns.items():
        if name in table.column_names:
            raise ValueError(f"Column already exists: {name}")

        table = table.append_column(name, values)

    table.validate(full=True)

    return table, missing_dates


def get_base_rate(
    table: pa.Table,
    reference_date: date,
) -> Decimal | None:

    if type(reference_date) is not date:
        raise TypeError("reference_date must be date")

    matched = table.filter(
        pc.equal(
            table["base_date"],
            pa.scalar(reference_date, type=pa.date32()),
        )
    )

    if matched.num_rows == 0:
        return None

    if matched.num_rows != 1:
        raise ValueError("Multiple matching base rates")

    return matched["base_rate"][0].as_py()


def main() -> None:

    if not INPUT.is_file():
        raise FileNotFoundError(INPUT)

    source = pq.read_table(INPUT)

    result, missing_dates = handle_base_rate(source)

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)

    temp = OUTPUT.with_name(
        f".{OUTPUT.name}.{uuid4().hex}.tmp"
    )

    try:
        pq.write_table(
            result,
            temp,
            compression="zstd",
        )

        saved = pq.read_table(temp)
        saved.validate(full=True)

        if not saved.schema.equals(result.schema):
            raise ValueError("Output schema mismatch")

        if not saved.equals(result):
            raise ValueError("Output verification failed")

        temp.replace(OUTPUT)

    finally:
        temp.unlink(missing_ok=True)

    print("=== BASE RATE HANDLING COMPLETE ===")
    print(f"INPUT ROWS: {source.num_rows:,}")
    print(f"OUTPUT ROWS: {result.num_rows:,}")
    print(f"OUTPUT COLUMNS: {result.num_columns}")
    print(f"FIRST DATE: {result['base_date'][0].as_py()}")
    print(f"LAST DATE: {result['base_date'][-1].as_py()}")
    print(f"MISSING DATE COUNT: {len(missing_dates)}")
    print(f"MISSING DATES: {missing_dates}")
    print(
        "COVERAGE STATUS:",
        "WARNING" if missing_dates else "PASS"
    )
    print("SOURCE QUALITY: PRESERVED")
    print("SERVICE ELIGIBILITY: PENDING")
    print("OUTPUT SHA256:",
          hashlib.sha256(OUTPUT.read_bytes()).hexdigest())
    print(f"OUTPUT: {OUTPUT}")


if __name__ == "__main__":
    main()

