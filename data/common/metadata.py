import platform
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from openpyxl import Workbook

from data.common.manifest import (
    file_entry, now_kst, write_manifest, write_json_atomic,
)
from data.common.validation import (
    read_records, check_files, check_reproducibility, write_report,
)
from data.common.approval import create_pending
from data.common.promotion import (
    DATA, PROCESSED, safe, token, staging, require, lock, digest,
)


def get_schema(path):
    path = Path(path)

    if path.suffix == ".parquet":
        return [
            dict(column=f.name, type=str(f.type), nullable=f.nullable)
            for f in pq.read_schema(path)
        ]

    rows = read_records(path)
    columns = sorted({k for row in rows for k in row})

    return [
        {
            "column": c,
            "type": " | ".join(sorted({
                type(row.get(c)).__name__ for row in rows
            })),
            "nullable": any(row.get(c) is None for row in rows),
        }
        for c in columns
    ]


def save_xlsx(path, headers, rows):
    wb = Workbook()
    ws = wb.active
    ws.append(headers)

    for row in rows:
        ws.append(row)

    for row in ws.iter_rows():
        for cell in row:
            if isinstance(cell.value, str):
                cell.data_type = "s"  # Excel 수식 삽입 방지

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = min(
            65, max(len(str(c.value or "")) for c in col) + 4
        )

    wb.save(path)


def build_lineage(root, inputs, outputs, id_columns, relations):
    require(set(outputs) <= id_columns.keys(), "Missing output ID columns")
    require(id_columns.keys() <= set(inputs + outputs), "Unknown ID file")

    index = {}

    for name, column in id_columns.items():
        ids = [r[column] for r in read_records(safe(root, name))]
        require(all(isinstance(v, str) and v for v in ids),
                "Invalid record ID")
        require(len(ids) == len(set(ids)), f"Duplicate ID: {name}")
        index[name] = set(ids)

    edges, covered = {}, set()

    for row in relations:
        out, rid = row["output_file"], row["handled_record_id"]
        src, sid = row["input_file"], row["input_record_id"]
        kind = row["relation_type"]

        require(out in outputs and rid in index[out], "Unknown output record")
        require(src in inputs + outputs, "Unknown source file")
        require(
            sid in index.get(src, set()) or (
                src in inputs and src not in index
                and sid is None and kind == "PROJECT_DEFINITION"
            ), "Unknown source record"
        )
        require((out, rid) != (src, sid), "Self reference")

        key = (out, rid, src, sid, kind)
        require(key not in edges, "Duplicate lineage edge")

        edges[key] = {
            **row,
            "lineage_id": row.get("lineage_id") or digest([out, rid]),
        }
        covered.add((out, rid))

    expected = {(name, rid) for name in outputs for rid in index[name]}
    require(expected == covered and edges, "Incomplete lineage")

    return pa.Table.from_pylist(
        [edges[k] for k in sorted(edges, key=str)],
        schema=pa.schema([
            ("lineage_id", pa.string()),
            ("handled_record_id", pa.string()),
            ("output_file", pa.string()),
            ("input_file", pa.string()),
            ("input_record_id", pa.string()),
            ("relation_type", pa.string()),
        ]),
    )


def generate_metadata(
    dataset, run, inputs, outputs, *,
    id_columns, relations, results, features, actor,
    previous_run=None, pytest_status="NOT_RUN",
    definitions=(), warnings=(), root=DATA,
):
    root = Path(root).resolve()
    token(dataset)
    token(run)

    base = staging(dataset, run)
    folder = root / "validation" / dataset / "handling" / "runs" / run
    lineage_path = safe(root, (base / "lineage.parquet").as_posix())

    inputs = list(inputs)
    names = list(outputs)
    outputs = [(base / name).as_posix() for name in names]

    require(names and len(names) == len(set(names)), "Invalid outputs")
    require(not set(inputs) & set(outputs), "Input/output overlap")
    require(set(results) == set(names), "Missing validation results")
    require(all(
        safe(root, p).is_relative_to(root / base)
        and safe(root, p) != lineage_path for p in outputs
    ), "Invalid output path")

    with lock(root / PROCESSED / "_releases" / dataset):
        require(not folder.exists() and not lineage_path.exists(),
                "Existing metadata or lineage")

        entries = lambda paths: [
            file_entry(safe(root, p), root) for p in paths
        ]

        source_entries = entries(inputs)
        output_entries = entries(outputs)

        lineage = build_lineage(
            root, inputs, outputs, id_columns, relations
        )

        reproducibility = "NOT_RUN"

        if previous_run:
            require(token(previous_run) != run, "Same run comparison")
            previous = staging(dataset, previous_run)

            reproducibility = "PASS" if check_reproducibility(
                {n: safe(root, (previous / n).as_posix()) for n in names},
                {n: safe(root, (base / n).as_posix()) for n in names},
            ) else "FAIL"

        folder.mkdir(parents=True, exist_ok=False)

        pq.write_table(lineage, lineage_path, compression="zstd")
        require(pq.read_table(lineage_path).equals(lineage),
                "Lineage verification failed")

        output_entries.append(file_entry(lineage_path, root))

        schemas = {
            n: get_schema(safe(root, (base / n).as_posix()))
            for n in [*names, "lineage.parquet"]
        }

        write_manifest(folder / "manifest.json", {
            "dataset_id": dataset,
            "run_id": run,
            "created_at": now_kst(),
            "python_version": platform.python_version(),
            "inputs": source_entries,
            "outputs": output_entries,
            "status": "PENDING_APPROVAL",
        })

        write_json_atomic(folder / "schema.json", {
            "schema_kind": "observed_output_schema",
            "files": schemas,
        })

        report = write_report(
            folder / "validation_report.json", dataset, run, results,
            checks={
                "file_integrity": "PASS" if check_files(
                    root, source_entries + output_entries
                ) else "FAIL",
                "lineage_integrity": "PASS",
                "reproducibility": reproducibility,
                "pytest_status": pytest_status,
            },
            warnings=warnings,
        )

        save_xlsx(
            folder / "data_dictionary.xlsx",
            ["파일명", "컬럼명", "타입", "NULL 허용"],
            [[n, f["column"], f["type"], f["nullable"]]
             for n, fields in schemas.items() for f in fields],
        )

        save_xlsx(
            folder / "feature_definition.xlsx",
            ["파생 항목", "생성 기준", "활용 목적"],
            definitions,
        )

        (folder / "handling_report.md").write_text("\n".join([
            "# 데이터 핸들링 결과서",
            f"- 데이터셋: {dataset}",
            f"- 실행 ID: {run}",
            f"- 품질 상태: {report['status']}",
            f"- Lineage: {lineage.num_rows:,}건",
            "- 서비스 활용 승인: PENDING",
            *[f"- {n}: {r['records']:,}건" for n, r in results.items()],
            "\n## 미해결 사항",
            *[f"- {w}" for w in report["unresolved_warnings"]],
        ]), encoding="utf-8")

    create_pending(dataset, run, features, actor=actor, root=root)

    return report