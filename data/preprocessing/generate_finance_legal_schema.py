import json
from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal

import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
QA = ROOT / "storage/interim/_qa/finance_legal"

MANIFEST = QA / "manifest.json"
OUTPUT = QA / "schema.json"


def type_name(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "float"
    if isinstance(value, Decimal):
        return "decimal"
    if isinstance(value, str):
        return "string"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    return type(value).__name__


def new_node():
    return {
        "types": Counter(),
        "fields": defaultdict(new_node),
        "items": None,
    }


def observe(node, value):
    node["types"][type_name(value)] += 1

    if isinstance(value, dict):
        for key, child in value.items():
            observe(node["fields"][key], child)

    elif isinstance(value, list):
        if node["items"] is None:
            node["items"] = new_node()

        for item in value:
            observe(node["items"], item)


def serialize(node):
    result = {
        "data_types": sorted(node["types"]),
        "type_counts": dict(node["types"]),
    }

    if node["fields"]:
        result["properties"] = {
            name: serialize(child)
            for name, child in sorted(node["fields"].items())
        }

    if node["items"] is not None:
        result["items"] = serialize(node["items"])

    return result


def analyze(path):
    arrow_schema = None

    if path.suffix == ".parquet":
        table = pq.read_table(path)
        table.validate(full=True)
        arrow_schema = table.schema
        rows = table.to_pylist()

    elif path.suffix == ".jsonl":
        with path.open(encoding="utf-8") as f:
            rows = [
                json.loads(line)
                for line in f
                if line.strip()
            ]

    else:
        raise ValueError(f"Unsupported format: {path}")

    if not rows:
        raise ValueError(f"Empty output: {path}")

    if not all(isinstance(row, dict) for row in rows):
        raise ValueError(f"Invalid record structure: {path}")

    fields = defaultdict(new_node)

    for row in rows:
        for name, value in row.items():
            observe(fields[name], value)

    columns = []
    total = len(rows)

    for name, node in fields.items():
        present = sum(node["types"].values())
        null_count = node["types"]["null"]
        missing_count = total - present

        column = {
            "column_name": name,
            "data_types": sorted(
                t for t in node["types"] if t != "null"
            ),
            "observed_nullable": null_count > 0,
            "null_count": null_count,
            "missing_count": missing_count,
            "null_rate": round(null_count / total, 6),
            "missing_rate": round(missing_count / total, 6),
            "observed_required": missing_count == 0,
            "primary_key": name == "record_id",
            "nested_schema": (
                serialize(node)
                if node["fields"] or node["items"] is not None
                else None
            ),
        }

        if arrow_schema is not None:
            field = arrow_schema.field(name)

            column["arrow_type"] = str(field.type)
            column["schema_nullable"] = field.nullable

        columns.append(column)

    return rows, columns


def main():
    manifest = json.loads(
        MANIFEST.read_text(encoding="utf-8")
    )

    schemas = []
    total_records = 0
    total_columns = 0
    global_ids = set()

    for dataset in manifest["datasets"]:
        for output in dataset["output_files"]:
            path = ROOT / output["path"]

            rows, columns = analyze(path)

            if len(rows) != output["record_count"]:
                raise ValueError(f"Count mismatch: {path.name}")

            if any(
                r.get("source_dataset_id")
                != dataset["source_dataset_id"]
                for r in rows
            ):
                raise ValueError(f"Dataset mismatch: {path.name}")

            for row in rows:
                record_id = row.get("record_id")

                if not isinstance(record_id, str) or not record_id:
                    raise ValueError(f"Missing record_id: {path.name}")

                if record_id in global_ids:
                    raise ValueError(f"Duplicate record_id: {path.name}")

                global_ids.add(record_id)

            schemas.append({
                "source_dataset_id": dataset["source_dataset_id"],
                "file_name": path.name,
                "format": path.suffix.lstrip("."),
                "record_count": len(rows),
                "column_count": len(columns),
                "primary_key": ["record_id"],
                "columns": columns,
            })

            total_records += len(rows)
            total_columns += len(columns)

            print(
                f"PASS | {path.name} | "
                f"ROWS={len(rows):,} | COLUMNS={len(columns)}"
            )

    if len(schemas) != 22 or total_records != 17676:
        raise ValueError("Integrated schema count mismatch")

    result = {
        "schema_version": "1.0.0",
        "project": "escape_home",
        "scope": "finance_legal",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "schema_kind": "observed_data_profile",
        "summary": {
            "datasets": 8,
            "files": len(schemas),
            "records": total_records,
            "total_columns": total_columns,
            "duplicate_record_ids": 0,
        },
        "schemas": schemas,
    }

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)

    temp = OUTPUT.with_suffix(".tmp")

    try:
        temp.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temp.replace(OUTPUT)
    finally:
        temp.unlink(missing_ok=True)

    print("\n=== SCHEMA GENERATION ===")
    print("DATASETS: 8")
    print(f"FILES: {len(schemas)}")
    print(f"TOTAL RECORDS: {total_records:,}")
    print(f"TOTAL COLUMNS: {total_columns:,}")
    print("DUPLICATE RECORD IDS: 0")
    print(f"OUTPUT: {OUTPUT}")
    print("VALIDATION: PASS")


if __name__ == "__main__":
    main()
