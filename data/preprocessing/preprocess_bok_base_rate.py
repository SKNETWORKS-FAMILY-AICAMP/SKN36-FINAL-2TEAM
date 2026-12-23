import os
import csv
import hashlib
import unicodedata
from pathlib import Path
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pyarrow as pa
import pyarrow.parquet as pq

# ==================================================
# 경로 및 환경 설정
# ==================================================

STORAGE = Path(
    os.getenv("ESCAPEHOME_DATA_STORAGE")
    or Path(__file__).resolve().parents[1] / "storage"
).expanduser().resolve()

RAW_DIR = STORAGE / "raw" / "finance"
INTERIM_DIR = STORAGE / "interim" / "finance"
REJECTED_DIR = STORAGE / "rejected" / "finance"

DATASET_ID = "bok_base_rate"
VERSION = "1.0.0"

INPUT = RAW_DIR / f"{DATASET_ID}.csv"
OUTPUT = OUTPUT = INTERIM_DIR

COLUMN_MAP = {
    "STAT_CODE": "stat_code",
    "STAT_NAME": "stat_name",
    "ITEM_CODE1": "item_code",
    "ITEM_NAME1": "item_name",
    "UNIT_NAME": "unit_name",
    "TIME": "base_date",
    "DATA_VALUE": "base_rate",
}

source_version = hashlib.sha256(INPUT.read_bytes()).hexdigest()
records = []
keys = set()

with INPUT.open(encoding="utf-8-sig", newline="") as file:
    for i, row in enumerate(csv.DictReader(file, strict=True), 1):

        if None in row or any(v is None for v in row.values()):
            raise ValueError(f"Invalid CSV structure: row {i}")

        # 컬럼명 및 문자열 정제, 빈 문자열 NULL 처리
        record = {
            COLUMN_MAP.get(k, k.lower()):
            unicodedata.normalize("NFC", v).strip() or None
            for k, v in row.items()
        }

        if any(record.get(k) is None for k in COLUMN_MAP.values()):
            raise ValueError(f"Missing required value: row {i}")

        if (record["stat_code"], record["item_code"],
            record["unit_name"]) != ("722Y001", "0101000", "연%"):
            raise ValueError(f"Invalid code or unit: row {i}")

        for column in list(record):
            record[f"{column}_status"] = (
                "NOT_PROVIDED" if record[column] is None else "VALID"
            )

        # 날짜 및 금리 단위 변환
        record["base_date"] = datetime.strptime(
            record["base_date"], "%Y%m%d"
        ).date()

        rate = Decimal(record["base_rate"])

        if not rate.is_finite() or not 0 <= rate <= 100:
            raise ValueError(f"Invalid rate: row {i}")

        record["base_rate"] = rate / Decimal("100")

        key = f'{record["stat_code"]}|{record["item_code"]}|{record["base_date"]}'

        if key in keys:
            raise ValueError(f"Duplicate key: row {i}")

        keys.add(key)

        # 원본 추적 정보
        record.update({
            "source_dataset_id": "bok_base_rate",
            "source_file_name": INPUT.name,
            "source_record_id": None,
            "source_record_id_status": "NOT_PROVIDED",
            "source_row_number": i,
            "source_locator": f"csv:record:{i}",
            "source_version": source_version,
            "preprocessing_version": VERSION,
            "quality_status": "WARNING",
            "record_id": hashlib.sha256(key.encode()).hexdigest(),
        })

        records.append(record)

if not records:
    raise ValueError("Empty source data")

# 명시적 Parquet 스키마 적용
types = {
    "base_rate": pa.decimal128(18, 10),
    "base_date": pa.date32(),
    "source_row_number": pa.int64(),
}

schema = pa.schema([
    (col, types.get(col, pa.string()))
    for col in records[0]
])

table = pa.Table.from_pylist(records, schema=schema)
table.validate(full=True)

# 실행별 결과 저장
OUTPUT.mkdir(parents=True, exist_ok=True)

output_file = OUTPUT / "bok_base_rate_cleaned.parquet"

if output_file.exists():
    raise FileExistsError(output_file)

pq.write_table(table, output_file, compression="zstd")

print("=== PREPROCESSING COMPLETE ===")
print(f"ROWS: {table.num_rows:,}")
print(f"COLUMNS: {table.num_columns}")
print(f"OUTPUT: {output_file}")