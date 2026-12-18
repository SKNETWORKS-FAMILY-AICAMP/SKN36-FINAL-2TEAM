import json
import re
from pathlib import Path
from uuid import uuid4
from datetime import datetime, timezone

STORAGE = Path(__file__).resolve().parents[1] / "storage"
OUTPUT = STORAGE / "rejected/finance_legal/rejected_records.jsonl"

REJECTION_CODES = {
    "MISSING_REQUIRED_FIELD",
    "INVALID_DATA_TYPE",
    "INVALID_VALUE",
    "PARSE_FAILED",
    "DUPLICATE_CONFLICT",
    "INVALID_DATE",
    "INVALID_UNIT",
    "SOURCE_TRACE_ERROR",
    "SENSITIVE_DATA_DETECTED",
    "SCHEMA_MISMATCH",
}


def initialize():
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)

    # 기존 격리 이력은 덮어쓰지 않음
    OUTPUT.touch(exist_ok=True)

    return OUTPUT


def append_rejection(
    *,
    source_dataset_id,
    source_file_name,
    source_version,
    source_locator,
    preprocessing_version,
    rejection_code,
    rejected_fields,
    source_record_id=None,
    source_row_number=None,
):
    if rejection_code not in REJECTION_CODES:
        raise ValueError("Invalid rejection code")

    if not all([
        source_dataset_id,
        source_file_name,
        source_locator,
        preprocessing_version,
    ]):
        raise ValueError("Missing trace information")

    if not re.fullmatch(r"[0-9a-f]{64}", source_version):
        raise ValueError("Invalid source SHA-256")

    if source_row_number is not None and (
        type(source_row_number) is not int
        or source_row_number < 1
    ):
        raise ValueError("Invalid source row number")

    if not isinstance(rejected_fields, list) or not all(
        isinstance(field, str) and field
        for field in rejected_fields
    ):
        raise ValueError("Invalid rejected fields")

    record = {
        "rejection_id": uuid4().hex,
        "source_dataset_id": source_dataset_id,
        "source_file_name": source_file_name,
        "source_version": source_version,
        "source_record_id": source_record_id,
        "source_row_number": source_row_number,
        "source_locator": source_locator,
        "preprocessing_version": preprocessing_version,
        "rejection_code": rejection_code,
        "rejected_fields": rejected_fields,
        "rejected_at": datetime.now(timezone.utc).isoformat(),
        "quality_status": "FAIL",
    }

    initialize()

    # 원본 개인정보 및 인증정보 값은 기록하지 않음
    with OUTPUT.open("a", encoding="utf-8") as file:
        file.write(
            json.dumps(record, ensure_ascii=False) + "\n"
        )

    return record["rejection_id"]


if __name__ == "__main__":
    path = initialize()

    with path.open(encoding="utf-8") as file:
        records = sum(1 for line in file if line.strip())

    print("=== REJECTION LOG INITIALIZATION ===")
    print(f"LOGGED EVENTS: {records}")
    print(f"REJECTION CODES: {len(REJECTION_CODES)}")
    print(f"OUTPUT: {path}")
    print("INITIALIZATION: PASS")
