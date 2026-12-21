import os
import sys
import subprocess

import pyarrow as pa
import pyarrow.parquet as pq

from data.common.manifest import (
    file_entry, now_kst, read_json, verify_files,
    write_json_atomic, write_manifest,
)
from pathlib import Path

from data.common.metadata import get_schema, save_xlsx
from data.common.validation import check_files
from data.common.approval import create_pending, matches
from data.handling.legal.common import (
    STAGING_DIR, VERSION, read_jsonl, make_id,
)
from data.handling.legal.run_contract_handling import ROOT, OUTPUT_NAMES, hashes

DATA = STAGING_DIR.parents[3]
ROOT_CODE = Path(__file__).parent

VALIDATION = DATA / "validation/contract_risk/handling"

WARNINGS = [
    "피해예방 사례 미확보",
    "위험 규칙 16개 및 법령 연결 후보 240건 미검증",
    "체크리스트 25건 원문 대조 필요",
    "위험 규칙 7개 체크리스트 미연결",
    "계약서 레이아웃 및 입력 항목 검토 필요",
]


def index(datasets):
    result = {}

    for name, rows in datasets.items():
        for row in rows:
            rid = next(row[k] for k in (
                "handled_record_id", "relation_id", "link_id", "review_id"
            ) if row.get(k))

            if rid in result:
                raise ValueError(f"Duplicate ID: {rid}")

            result[rid] = (name, row)

    return result


def build_lineage(datasets, legal, run_id, legal_id):
    current, upstream = index(datasets), index(legal)
    raw = {r["record_id"]: r["handled_record_id"]
           for r in legal["document_records"]}
    edges = []

    for rid, (name, row) in current.items():
        def add(target, relation, external=False):
            source_name, source = (upstream if external else current)[target]
            edges.append({
                "lineage_id": row.get("lineage_id") or make_id(rid),
                "handled_record_id": rid,
                "output_file": name + ".jsonl",
                "input_dataset_id": "legal_rag" if external else "contract_risk",
                "input_run_id": legal_id if external else run_id,
                "input_file": source_name + ".jsonl",
                "input_record_id": target,
                "relation_type": relation,
                "source_locator": source.get("source_locator"),
            })

        ids = set(row.get("input_record_ids") or [])
        if row.get("metadata_input_record_id"):
            ids.add(row["metadata_input_record_id"])

        for target in sorted(ids):
            add(raw[target], "DOCUMENT_SOURCE", True)

        for key in ("source_record_ids", "contract_source_candidate_ids",
                    "guidance_candidate_ids", "law_link_ids",
                    "source_record_id", "target_record_id",
                    "candidate_record_ids", "law_candidate_ids"):
            values = row.get(key) or []
            for target in ([values] if isinstance(values, str) else values):
                add(target, key.upper(),
                    key in {"candidate_record_ids", "law_candidate_ids"})

        if row.get("definition_source") in {"PROJECT_DRAFT", "PROJECT_TAXONOMY"}:
            module = ("handle_contract_risk_rules.py"
                      if name == "contract_risk_rules"
                      else "handle_contract_relations.py")

            edges.append({
                "lineage_id": make_id(rid),
                "handled_record_id": rid,
                "output_file": name + ".jsonl",
                "input_dataset_id": "PROJECT_CONFIG",
                "input_run_id": None,
                "input_file": f"handling/legal/{module}",
                "input_record_id": row.get("rule_id") or row["risk_type_id"],
                "relation_type": "PROJECT_DEFINITION",
                "source_locator": None,
            })

    if {r["handled_record_id"] for r in edges} != current.keys():
        raise ValueError("Missing lineage")

    return pa.Table.from_pylist(edges).sort_by([
        ("handled_record_id", "ascending"),
        ("relation_type", "ascending"),
        ("input_record_id", "ascending"),
    ])


def main(legal_id, run_id, previous_id):
    output = ROOT / run_id
    folder = VALIDATION / "runs" / run_id
    approval = VALIDATION / "service_eligibility.json"

    if folder.exists() or (output / "lineage.parquet").exists():
        raise FileExistsError("Existing run metadata")

    if approval.exists() and any(
        matches(a, "contract_risk", run_id)
        for a in read_json(approval)["approvals"]
    ):
        raise ValueError("Approval already exists")

    if run_id == previous_id or hashes(run_id) != hashes(previous_id):
        raise ValueError("Reproducibility failed")

    legal_root = STAGING_DIR / "runs" / legal_id
    upstream_path = (
        DATA / "validation/legal_rag/handling/runs"
        / legal_id / "manifest.json"
    )
    upstream = read_json(upstream_path)

    if (
        upstream["run_id"] != legal_id
        or upstream["dataset_id"] != "legal_rag"
        or not check_files(DATA, upstream["outputs"])
    ):
        raise ValueError("Upstream validation failed")

    subprocess.run(
        [sys.executable, "-m", "pytest",
         "data/tests/test_contract_handling.py", "-q"],
        cwd=DATA.parent, check=True,
        env={**os.environ, "LEGAL_RUN_ID": legal_id,
             "CONTRACT_RUN_ID": run_id},
    )

    paths = [output / f"{n}.jsonl" for n in OUTPUT_NAMES]
    datasets = {p.stem: read_jsonl(p) for p in paths}

    inputs = [legal_root / f"{n}.jsonl"
              for n in ("document_records", "law_records")]
    legal = {p.stem: read_jsonl(p) for p in inputs}

    lineage = build_lineage(datasets, legal, run_id, legal_id)
    path = output / "lineage.parquet"
    pq.write_table(lineage, path, compression="zstd")

    if not pq.read_table(path).equals(lineage):
        raise ValueError("Lineage verification failed")

    paths.append(path)
    schemas = {p.name: get_schema(p) for p in paths}
    entries = [file_entry(p, DATA) for p in paths]
    inputs = [file_entry(p, DATA) for p in inputs + [upstream_path]]
    counts = {n: len(rows) for n, rows in datasets.items()}

    warnings = [
        WARNINGS[0],
        WARNINGS[1]
        .replace("16", str(counts["contract_risk_rules"]))
        .replace("240", str(counts["contract_law_links"])),
        WARNINGS[2]
        .replace("25", str(counts["contract_checklist"])),
        WARNINGS[3]
        .replace("7", str(sum(
            r["guidance_evidence_status"] == "MISSING"
            for r in datasets["contract_rule_evidence_review"]
        ))),
        WARNINGS[4],
    ]


    if not check_files(DATA, inputs + entries):
        raise ValueError("File integrity failed")

    folder.mkdir(parents=True, exist_ok=True)

    common = {
        "dataset_id": "contract_risk",
        "run_id": run_id,
        "upstream_run_id": legal_id,
    }

    write_manifest(folder / "manifest.json", {
        **common, "created_at": now_kst(),
        "handling_version": VERSION,
        "reproducibility_run_id": previous_id,
        "inputs": inputs, "outputs": entries,
        "code_files": [file_entry(p, DATA)
                       for p in sorted(ROOT_CODE.glob("*contract*.py"))],
        "status": "PENDING_APPROVAL",
    })

    write_json_atomic(folder / "schema.json", {
        "schema_kind": "observed_output_schema", "files": schemas,
    })

    write_json_atomic(folder / "validation_report.json", {
        **common, "status": "WARNING",
        "output_records": counts,
        "total_records": sum(counts.values()),
        "lineage_records": lineage.num_rows,
        **dict.fromkeys(("file_integrity", "lineage_integrity",
                         "pytest_status", "reproducibility"), "PASS"),
        "case_integration_status": "BLOCKED",
        "service_eligibility": "PENDING",
        "unresolved_warnings": warnings,
    })

    save_xlsx(folder / "data_dictionary.xlsx",
              ["파일명", "컬럼명", "타입", "NULL 허용"],
              [[n, f["column"], f["type"], f["nullable"]]
               for n, fields in schemas.items() for f in fields])

    save_xlsx(folder / "feature_definition.xlsx",
              ["파생 항목", "생성 기준"],
              [
                  ["risk_type_id", "프로젝트 위험 분류"],
                  ["rule_id", "위험 유형별 검토 규칙"],
                  ["stage_code", "계약 단계 매핑"],
                  ["relation_type", "의미 기반 관계"],
                  ["law_candidate_ids", "법령 검색 후보"],
                  ["service_eligible", "독립 검토 및 승인"],
              ])

    (folder / "handling_report.md").write_text("\n".join([
        "# 계약 위험 데이터 핸들링 결과서",
        f"- 실행 ID: {run_id}",
        "- 테스트 및 재현성: PASS",
        "- 활용 승인: PENDING",
        *[f"- {n}: {v}건" for n, v in counts.items()],
        "\n## 미해결 사항",
        *[f"- {w}" for w in warnings],
    ]), encoding="utf-8")

    create_pending(
        "contract_risk",
        run_id,
        {"contract_risk_analysis": [p.name for p in paths]},
        actor="안효원",
    )

    print("TOTAL RECORDS:", sum(counts.values()))
    print("LINEAGE ROWS:", lineage.num_rows)
    print("METADATA GENERATION: PASS")
    print("CASE INTEGRATION: BLOCKED")
    print("SERVICE ELIGIBILITY: PENDING")
    print("OUTPUT:", folder)


if __name__ == "__main__":
    main(*sys.argv[1:])