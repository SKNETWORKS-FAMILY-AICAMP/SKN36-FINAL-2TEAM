import hashlib
import json
import re
import unicodedata
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

STORAGE = Path(__file__).resolve().parents[1] / "storage"

RAW = STORAGE / "raw/legal/brokerage_tables.json"
OUTPUT = STORAGE / "interim/legal/brokerage_tables_cleaned.parquet"

DATASET_ID = "brokerage_tables"
VERSION = "1.0.0"

EXPECTED_COLUMNS = {
    "housing": ["거래내용", "거래금액", "상한요율", "한도액"],
    "officetel": ["적용대상", "거래내용", "상한요율"],
    "other": ["거래내용", "상한요율"],
}


def normalize(text):
    return unicodedata.normalize("NFC", text).strip()


def expand_rows(rows, width):
    """rowspan, colspan 복원 및 원본 셀 위치 보존."""
    grid = {}

    for r, row in enumerate(rows):
        c = 0

        for i, cell in enumerate(row):
            while (r, c) in grid:
                c += 1

            rowspan = int(cell["rowspan"])
            colspan = int(cell["colspan"])

            if rowspan < 1 or colspan < 1:
                raise ValueError("Invalid cell span")

            for dr in range(rowspan):
                for dc in range(colspan):
                    pos = (r + dr, c + dc)

                    if (
                        pos in grid
                        or pos[0] >= len(rows)
                        or pos[1] >= width
                    ):
                        raise ValueError(f"Invalid span: {pos}")

                    grid[pos] = {
                        "text": normalize(cell["text"]),
                        "source_row": r,
                        "source_cell": i,
                    }

            c += colspan

    if len(grid) != len(rows) * width:
        raise ValueError("Incomplete table grid")

    return [
        [grid[r, c] for c in range(width)]
        for r in range(len(rows))
    ]


def parse_money(text):
    text = re.sub(r"[\s,]", "", text)

    match = re.fullmatch(
        r"(\d+)(억원|천만원|백만원|만원|천원|원)",
        text,
    )

    if not match:
        raise ValueError(f"Invalid money: {text}")

    units = {
        "억원": 100_000_000,
        "천만원": 10_000_000,
        "백만원": 1_000_000,
        "만원": 10_000,
        "천원": 1_000,
        "원": 1,
    }

    return int(match[1]) * units[match[2]]


def parse_range(text):
    lower = upper = None
    lower_inclusive = upper_inclusive = None

    if text is not None:
        for part in text.split("~"):
            match = re.fullmatch(
                r"\s*(.+?)\s*(이상|초과|이하|미만)\s*",
                part,
            )

            if not match:
                raise ValueError(f"Invalid range: {text}")

            amount = parse_money(match[1])
            condition = match[2]

            if condition in ("이상", "초과"):
                if lower is not None:
                    raise ValueError(f"Duplicate lower bound: {text}")

                lower = amount
                lower_inclusive = condition == "이상"

            else:
                if upper is not None:
                    raise ValueError(f"Duplicate upper bound: {text}")

                upper = amount
                upper_inclusive = condition == "이하"

        if lower is not None and upper is not None:
            if lower >= upper:
                raise ValueError(f"Invalid interval: {text}")

    return {
        "transaction_amount_min": lower,
        "transaction_amount_max": upper,
        "min_inclusive": lower_inclusive,
        "max_inclusive": upper_inclusive,
        "transaction_amount_min_status": (
            "VALID" if lower is not None
            else "NOT_APPLICABLE"
        ),
        "transaction_amount_max_status": (
            "VALID" if upper is not None
            else "NOT_APPLICABLE"
        ),
    }


def parse_rate(text):
    match = re.fullmatch(
        r"(?:거래금액의\s*)?1천분의\s*(\d+(?:\.\d+)?)",
        text,
    )

    if not match:
        raise ValueError(f"Invalid rate: {text}")

    rate = Decimal(match[1]) / Decimal("1000")

    if not Decimal("0") < rate <= Decimal("1"):
        raise ValueError(f"Invalid rate value: {rate}")

    return rate.quantize(Decimal("0.0000000001"))


def parse_limit(text):
    if text is None:
        return None, "NOT_PROVIDED"

    if text == "없음":
        return None, "NOT_APPLICABLE"

    return parse_money(text), "VALID"


def parse_transaction(text):
    value = re.sub(r"\s+", "", text)

    mapping = {
        "매매·교환": "sale_exchange",
        "임대차등": "lease",
        "임대차등(매매·교환이외)": "lease",
        "매매·교환·임대차등": "all",
    }

    if value not in mapping:
        raise ValueError(f"Unknown transaction: {text}")

    return mapping[value]


def validate_ranges(records):
    """주택 요율 구간의 누락 및 중복 검증."""
    for transaction in ("sale_exchange", "lease"):
        rows = [
            r for r in records
            if r["property_type"] == "housing"
            and r["transaction_type"] == transaction
        ]

        if not rows:
            raise ValueError(f"Missing transaction: {transaction}")

        rows.sort(
            key=lambda r: (
                -1 if r["transaction_amount_min"] is None
                else r["transaction_amount_min"]
            )
        )

        if (
            rows[0]["transaction_amount_min"] is not None
            or rows[-1]["transaction_amount_max"] is not None
        ):
            raise ValueError(f"Incomplete ranges: {transaction}")

        for left, right in zip(rows, rows[1:]):
            if (
                left["transaction_amount_max"] is None
                or right["transaction_amount_min"] is None
                or left["transaction_amount_max"]
                != right["transaction_amount_min"]
            ):
                raise ValueError(f"Range gap or overlap: {transaction}")

            # 경계 금액은 정확히 한 구간에만 포함
            if left["max_inclusive"] == right["min_inclusive"]:
                raise ValueError(f"Invalid boundary: {transaction}")


def main():
    source_bytes = RAW.read_bytes()
    data = json.loads(source_bytes.decode("utf-8-sig"))
    source_version = hashlib.sha256(source_bytes).hexdigest()

    if set(data["tables"]) != set(EXPECTED_COLUMNS):
        raise ValueError("Unexpected table categories")

    records = []
    keys = set()

    for category, table in data["tables"].items():
        columns = table["columns"]

        if columns != EXPECTED_COLUMNS[category]:
            raise ValueError(f"Unexpected columns: {category}")

        rows = expand_rows(table["rows"], len(columns))

        for index, row in enumerate(rows):
            cells = dict(zip(columns, row))
            values = {
                name: cell["text"]
                for name, cell in cells.items()
            }

            transaction_raw = values["거래내용"]
            transaction = parse_transaction(transaction_raw)

            amount_raw = values.get("거래금액")
            condition = values.get("적용대상")
            rate_raw = values["상한요율"]
            limit_raw = values.get("한도액")

            commission_limit, limit_status = parse_limit(limit_raw)

            identity = json.dumps(
                [
                    data["region"],
                    category,
                    transaction,
                    condition,
                    amount_raw,
                    source_version,
                ],
                ensure_ascii=False,
            )

            record_id = hashlib.sha256(
                identity.encode("utf-8")
            ).hexdigest()

            if record_id in keys:
                raise ValueError(f"Duplicate record: {identity}")

            keys.add(record_id)

            area_match = re.search(
                r"전용면적\s*(\d+)\s*㎡\s*이하",
                condition or "",
            )

            records.append({
                "record_id": record_id,

                "region_name": data["region"],
                "property_type": category,
                "transaction_type": transaction,
                "transaction_type_raw": transaction_raw,

                "applicable_condition": condition,
                "applicable_condition_status": (
                    "VALID" if condition
                    else "NOT_APPLICABLE"
                ),
                "exclusive_area_max_m2": (
                    int(area_match[1]) if area_match
                    else None
                ),

                "transaction_amount_raw": amount_raw,
                **parse_range(amount_raw),

                "max_commission_rate": parse_rate(rate_raw),
                "max_commission_rate_raw": rate_raw,

                "commission_limit": commission_limit,
                "commission_limit_raw": limit_raw,
                "commission_limit_status": limit_status,

                "currency": "KRW",
                "rate_unit": "ratio",

                "effective_from": None,
                "effective_from_status": "UNVERIFIED",
                "effective_to": None,
                "effective_to_status": "UNVERIFIED",

                "source_dataset_id": DATASET_ID,
                "source_file_name": RAW.name,
                "source_record_id": None,
                "source_record_id_status": "NOT_PROVIDED",
                "source_row_number": None,
                "source_row_number_status": "NOT_APPLICABLE",
                "source_locator": (
                    f"$.tables.{category}.rows[{index}]"
                ),

                # 병합 셀의 실제 원본 위치 추적
                "source_cell_locations": json.dumps(
                    {
                        name: (
                            f"$.tables.{category}.rows"
                            f"[{cell['source_row']}]"
                            f"[{cell['source_cell']}]"
                        )
                        for name, cell in cells.items()
                    },
                    ensure_ascii=False,
                ),

                "source_version": source_version,
                "source_provider": data["source"],
                "source_url": data["source_url"],
                "source_collected_at": data["collected_at"],
                "preprocessing_version": VERSION,

                "quality_status": "WARNING",
            })

    validate_ranges(records)

    source_count = sum(
        len(t["rows"])
        for t in data["tables"].values()
    )

    if source_count != len(records):
        raise ValueError("Record count mismatch")

    # 금액, 요율, 날짜 및 Boolean 타입 명시
    typed_columns = {
        "exclusive_area_max_m2": pa.int64(),
        "transaction_amount_min": pa.int64(),
        "transaction_amount_max": pa.int64(),
        "min_inclusive": pa.bool_(),
        "max_inclusive": pa.bool_(),
        "max_commission_rate": pa.decimal128(18, 10),
        "commission_limit": pa.int64(),
        "effective_from": pa.date32(),
        "effective_to": pa.date32(),
        "source_row_number": pa.int64(),
    }

    schema = pa.schema([
        pa.field(name, typed_columns.get(name, pa.string()))
        for name in records[0]
    ])

    arrow_table = pa.Table.from_pylist(
        records,
        schema=schema,
    )

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    temp = OUTPUT.with_suffix(".tmp")

    try:
        pq.write_table(
            arrow_table,
            temp,
            compression="zstd",
        )

        # 실제 저장된 Parquet 재검증
        saved = pq.read_table(temp)

        if saved.num_rows != len(records):
            raise ValueError("Parquet row count mismatch")

        if saved.schema != schema:
            raise ValueError("Parquet schema mismatch")

        temp.replace(OUTPUT)

    finally:
        temp.unlink(missing_ok=True)

    counts = Counter(
        r["property_type"]
        for r in records
    )

    print("=== PREPROCESSING COMPLETE ===")

    for category, count in counts.items():
        print(f"{category.upper()}: {count}")

    print(f"TOTAL RECORDS: {len(records)}")
    print(f"COLUMNS: {len(schema)}")
    print(f"DUPLICATE KEYS: {len(records) - len(keys)}")
    print("RANGE VALIDATION: PASS")
    print("PARQUET VALIDATION: PASS")
    print("COMPRESSION: ZSTD")
    print(f"QUALITY STATUS: {dict(Counter(r['quality_status'] for r in records))}")
    print(f"OUTPUT: {OUTPUT}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError) as exc:
        raise SystemExit(f"PREPROCESSING FAIL: {exc}") from None