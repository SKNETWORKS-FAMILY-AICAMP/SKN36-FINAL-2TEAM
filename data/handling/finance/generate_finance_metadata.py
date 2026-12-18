import json
import shutil
import platform
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from data.common.manifest import (
    file_entry, new_run_id, now_kst,
    write_json_atomic, write_manifest,
)
from data.handling.finance import (
    handle_base_rate as base,
    handle_rent_conversion as rent,
    handle_brokerage_fee as broker,
)

STORAGE = Path(__file__).resolve().parents[2] / "storage"
DATA = STORAGE.parent
DATASET_ID = "finance_legal"

STAGING_DIR = base.OUTPUT.parent
VALIDATION_DIR = DATA / "validation" / DATASET_ID / "handling"

INPUTS = [base.INPUT, rent.INPUT, broker.LAW_INPUT, broker.TABLE_INPUT]
OUTPUTS = [base.OUTPUT, rent.OUTPUT, broker.OUTPUT]


def read_records(path):
    if path.suffix == ".parquet":
        return pq.read_table(path).to_pylist()

    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8-sig").splitlines()
        if line.strip()
    ]


def get_schema(path):
    if path.suffix == ".parquet":
        return [
            {
                "column": field.name,
                "type": str(field.type),
                "nullable": field.nullable,
            }
            for field in pq.read_schema(path)
        ]

    records = read_records(path)
    columns = sorted({key for row in records for key in row})

    return [
        {
            "column": key,
            "type": " | ".join(sorted({
                type(row.get(key)).__name__ for row in records
            })),
            "nullable": any(row.get(key) is None for row in records),
        }
        for key in columns
    ]


def build_lineage():
    rows = []
    source_ids = {
        path: {row["record_id"] for row in read_records(path)}
        for path in INPUTS
    }

    def add(row, path, record_id, relation):
        if record_id not in source_ids[path]:
            raise ValueError(f"Unknown input record: {record_id}")

        rows.append({
            "lineage_id": row["lineage_id"],
            "handled_record_id": row["handled_record_id"],
            "input_file": path.relative_to(DATA).as_posix(),
            "input_record_id": record_id,
            "relation_type": relation,
        })

    rule = json.loads(rent.OUTPUT.read_text(encoding="utf-8"))

    for source in rule["source_records"]:
        add(rule, rent.INPUT, source["record_id"], "SOURCE")

    for row in read_records(broker.OUTPUT):
        add(row, broker.TABLE_INPUT, row["input_record_id"], "SOURCE")

        for record_id in row["legal_reference_candidate_ids"]:
            add(row, broker.LAW_INPUT, record_id, "REFERENCE_CANDIDATE")

    return pa.Table.from_pylist(rows).sort_by([
        ("handled_record_id", "ascending"),
        ("input_file", "ascending"),
        ("input_record_id", "ascending"),
    ])


def main():
    run_id = new_run_id()
    run_dir = VALIDATION_DIR / "runs" / run_id
    snapshot = STAGING_DIR / "runs" / run_id
    snapshot.mkdir(parents=True, exist_ok=False)

    # 실행별 산출물 보존
    outputs = [
        Path(shutil.copy2(path, snapshot))
        for path in OUTPUTS
    ]

    lineage = build_lineage()
    lineage_path = snapshot / "lineage.parquet"
    pq.write_table(lineage, lineage_path, compression="zstd")
    outputs.append(lineage_path)

    schemas = {
        path.name: get_schema(path)
        for path in outputs
    }

    def describe(path):
        return {
            **file_entry(path, DATA),
            "records": len(read_records(path)),
        }

    write_json_atomic(run_dir / "schema.json", {
        "schema_kind": "observed_output_schema",
        "files": schemas,
    })

    write_manifest(run_dir / "manifest.json", {
        "dataset_id": DATASET_ID,
        "run_id": run_id,
        "created_at": now_kst(),
        "python_version": platform.python_version(),
        "pyarrow_version": pa.__version__,
        "status": "PENDING_VALIDATION",
        "inputs": [describe(path) for path in INPUTS],
        "outputs": [describe(path) for path in outputs],
    })

    print("MANIFEST: CREATED")
    print("SCHEMA: CREATED")
    print(f"LINEAGE ROWS: {lineage.num_rows}")
    print(f"RUN ID: {run_id}")
    print(f"OUTPUT: {run_dir}")


if __name__ == "__main__":
    main()