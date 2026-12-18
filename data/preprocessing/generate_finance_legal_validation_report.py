import json
import hashlib
from pathlib import Path
from datetime import datetime, timezone
from collections import Counter

import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
QA = ROOT / "storage/interim/_qa/finance_legal"

MANIFEST = QA / "manifest.json"
SCHEMA = QA / "schema.json"
OUTPUT = QA / "validation_report.json"


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_rows(path):
    if path.suffix == ".parquet":
        table = pq.read_table(path)
        table.validate(full=True)
        return table.to_pylist()

    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def main():
    manifest = read_json(MANIFEST)
    schema = read_json(SCHEMA)

    schemas = {
        s["file_name"]: s
        for s in schema["schemas"]
    }

    required = {
        "record_id",
        "source_dataset_id",
        "source_file_name",
        "source_record_id",
        "source_row_number",
        "source_locator",
        "source_version",
        "preprocessing_version",
        "quality_status",
    }

    errors = []
    ids = set()
    sources = set()
    quality = Counter()
    dataset_reports = []
    total_records = 0
    total_files = 0
    total_columns = 0

    for dataset in manifest["datasets"]:
        name = dataset["source_dataset_id"]
        counts = Counter()
        warnings = Counter()
        records = 0

        # 원본 및 전처리 코드 무결성 확인
        for item in [
            *dataset["source_files"],
            dataset["processing_script"],
        ]:
            path = ROOT / item["path"]

            if not path.is_file() or sha256(path) != item["sha256"]:
                errors.append(f"Hash mismatch: {item['path']}")

        for item in dataset["source_files"]:
            sources.add(item["path"])

        for output in dataset["output_files"]:
            path = ROOT / output["path"]
            total_files += 1

            if sha256(path) != output["sha256"]:
                errors.append(f"Output hash mismatch: {path.name}")

            rows = read_rows(path)
            definition = schemas[path.name]

            columns = {
                key for row in rows for key in row
            }

            total_columns += len(columns)

            if len(rows) != output["record_count"]:
                errors.append(f"Count mismatch: {path.name}")

            if len(rows) != definition["record_count"]:
                errors.append(f"Schema count mismatch: {path.name}")

            if columns != {
                c["column_name"] for c in definition["columns"]
            }:
                errors.append(f"Column mismatch: {path.name}")

            for row in rows:
                records += 1

                if not required <= row.keys():
                    errors.append(f"Missing trace fields: {path.name}")
                    continue

                record_id = row["record_id"]
                status = row["quality_status"]

                if not isinstance(record_id, str) or not record_id:
                    errors.append(f"Invalid ID: {path.name}")
                elif record_id in ids:
                    errors.append(f"Duplicate ID: {path.name}")
                else:
                    ids.add(record_id)

                if row["source_dataset_id"] != name:
                    errors.append(f"Dataset mismatch: {path.name}")

                if status not in {"PASS", "WARNING", "FAIL"}:
                    errors.append(f"Invalid status: {path.name}")

                counts[status] += 1

                if status == "WARNING":
                    for key, value in row.items():
                        if (
                            key.endswith("_status")
                            and key != "quality_status"
                            and value not in (
                                None, "VALID", "NOT_APPLICABLE",
                                "PASS", "REVIEWED", "EXTRACTED"
                            )
                        ):
                            warnings[f"{key}={value}"] += 1

                    warnings.update(row.get("quality_warnings") or [])

        quality.update(counts)
        total_records += records

        dataset_reports.append({
            "source_dataset_id": name,
            "record_count": records,
            "quality_summary": {
                s: counts[s]
                for s in ("PASS", "WARNING", "FAIL")
            },
            "warning_reasons": dict(warnings),
            "preprocessing_versions": dataset["preprocessing_versions"],
        })

        print(f"CHECKED | {name} | ROWS={records:,}")

    for item in manifest["support_files"]:
        path = ROOT / item["path"]

        if not path.is_file() or sha256(path) != item["sha256"]:
            errors.append(f"Support file mismatch: {item['path']}")

    if (
        len(dataset_reports) != 8
        or len(sources) != 13
        or total_files != 22
        or total_records != 17676
        or total_columns != 627
        or len(ids) != total_records
        or quality["FAIL"] != 0
    ):
        errors.append("Integrated validation mismatch")

    actual_quality = {
        s: quality[s]
        for s in ("PASS", "WARNING", "FAIL")
    }

    if actual_quality != manifest["summary"]["quality_summary"]:
        errors.append("Manifest quality mismatch")

    report = {
        "report_version": "1.0.0",
        "project": "escape_home",
        "scope": "finance_legal",
        "generated_at": datetime.now(timezone.utc).isoformat(),

        "reference_files": {
            "manifest_sha256": sha256(MANIFEST),
            "schema_sha256": sha256(SCHEMA),
        },

        "summary": {
            "datasets": len(dataset_reports),
            "source_files": len(sources),
            "output_files": total_files,
            "total_records": total_records,
            "total_columns": total_columns,
            "unique_record_ids": len(ids),
            "quality_summary": actual_quality,
            "error_count": len(errors),
        },

        # 이전 단계에서 사용자가 실행하여 확인한 결과
        "previous_validation_evidence": {
            "evidence_type": "operator_execution_logs",
            "source_traceability": {
                "status": "PASS",
                "records": 17676,
                "errors": 0,
            },
            "numeric_validation": {
                "status": "PASS",
                "records": 10104,
                "errors": 0,
            },
            "legal_validation": {
                "status": "PASS",
                "records": 3579,
                "errors": 0,
            },
            "pdf_validation": {
                "status": "PASS",
                "records": 3993,
                "errors": 0,
            },
            "visual_review": {
                "reviewed_pages": 10,
                "supplemented_pages": 2,
                "supplemented_items": 25,
                "transcription_review": "UNVERIFIED",
            },
            "sensitive_data_validation": {
                "status": "PASS",
                "detections": 430,
                "false_positives": 430,
                "unresolved": 0,
            },
            "reproducibility": {
                "status": "PASS",
                "scripts": 8,
                "matched_files": 22,
                "errors": 0,
            },
        },

        "unresolved_items": [
            "BOK_OPTIONAL_FIELD_SEMANTICS_UNVERIFIED",
            "LAW_EFFECTIVE_END_DATE_UNVERIFIED",
            "CURRENT_LAW_EDITIONS_REQUIRED",
            "BROKERAGE_EFFECTIVE_DATE_UNVERIFIED",
            "PDF_IMAGE_CONTENT_PARTIALLY_UNVERIFIED",
            "CONTRACT_STATIC_LAYOUT_REVIEW_REQUIRED",
            "MANUAL_TRANSCRIPTION_REVIEW_REQUIRED",
            "QR_DESTINATION_UNVERIFIED",
            "POLICY_IMPLEMENTATION_UNVERIFIED",
            "REJECTED_RECORD_ACCOUNTING_NOT_IMPLEMENTED",
        ],

        "datasets": dataset_reports,
        "errors": errors,
        "structural_validation": "FAIL" if errors else "PASS",
        "service_readiness": "CONDITIONAL",
    }

    temp = OUTPUT.with_suffix(".tmp")

    try:
        temp.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temp.replace(OUTPUT)
    finally:
        temp.unlink(missing_ok=True)

    print("\n=== VALIDATION REPORT GENERATION ===")
    print(f"DATASETS: {len(dataset_reports)}")
    print(f"SOURCE FILES: {len(sources)}")
    print(f"OUTPUT FILES: {total_files}")
    print(f"TOTAL RECORDS: {total_records:,}")
    print(f"TOTAL COLUMNS: {total_columns:,}")
    print(f"QUALITY: {actual_quality}")
    print(f"ERRORS: {len(errors)}")
    print(f"OUTPUT: {OUTPUT}")
    print(f"VALIDATION: {report['structural_validation']}")

    for error in errors[:20]:
        print(f"ERROR: {error}")

    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
