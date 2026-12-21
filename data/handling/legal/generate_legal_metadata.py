import os
import sys
import subprocess
from collections import Counter

import pyarrow as pa
import pyarrow.parquet as pq

from data.common.manifest import (
    file_entry, now_kst, read_json, verify_files,
    write_json_atomic, write_manifest,
)
from data.common.metadata import get_schema, save_xlsx
from data.common.validation import check_files, check_reproducibility
from data.common.approval import create_pending, matches
from data.common.promotion import verify, safe
from data.handling.legal.common import (
    INTERIM_DIR, STAGING_DIR, VERSION, read_jsonl,
)

DATA = INTERIM_DIR.parents[2]
DATASET_ID = "legal_rag"
VALIDATION_DIR = DATA / "validation" / DATASET_ID / "handling"

OUTPUT_NAMES = (
    "law_records", "law_article_nodes", "law_supplemental_review",
    "law_hierarchy_links", "law_reference_links", "document_records",
    "document_quality_review", "legal_rag_corpus",
)


def build_lineage(corpus, inputs):
    sources = {}

    for path in inputs:
        for row in read_jsonl(path):
            key = (row["source_dataset_id"], row["record_id"])

            if key in sources:
                raise ValueError(f"Duplicate source: {key}")

            sources[key] = (path, row)

    indexed = {r["handled_record_id"]: r for r in corpus}
    results = []

    for row in corpus:
        article = indexed.get(row.get("article_id"), {})
        dataset = row.get("source_dataset_id") or article["source_dataset_id"]

        ids = set(row.get("input_record_ids") or [])
        ids.add(row["input_record_id"])

        if row.get("metadata_input_record_id"):
            ids.add(row["metadata_input_record_id"])

        for record_id in sorted(ids):
            path, source = sources[dataset, record_id]

            results.append({
                "lineage_id": row["lineage_id"],
                "handled_record_id": row["handled_record_id"],
                "source_dataset_id": dataset,
                "input_record_id": record_id,
                "input_file": path.relative_to(DATA).as_posix(),
                "source_locator": source["source_locator"],
                "source_version": source["source_version"],
            })

    return pa.Table.from_pylist(results)


def main(run_id, previous_id):
    output = STAGING_DIR / "runs" / run_id
    previous = STAGING_DIR / "runs" / previous_id
    run_dir = VALIDATION_DIR / "runs" / run_id
    approval_path = VALIDATION_DIR / "service_eligibility.json"

    if run_dir.exists() or (output / "lineage.parquet").exists():
        raise FileExistsError("Existing run metadata")

    if approval_path.exists() and any(
        matches(a, DATASET_ID, run_id)
        for a in read_json(approval_path)["approvals"]
    ):
        raise ValueError("Approval already exists")

    outputs = [output / f"{name}.jsonl" for name in OUTPUT_NAMES]
    inputs = sorted(INTERIM_DIR.glob("*_cleaned.jsonl"))
    evidence = []
    snapshot_path = output / "handling_inputs.json"

    if run_id == previous_id:
        raise ValueError("Independent baseline required")

    if snapshot_path.exists():
        snapshot = read_json(snapshot_path)
        baseline = read_json(previous / "handling_inputs.json")

        if snapshot != baseline:
            raise ValueError("Reproducibility input mismatch")

        evidence = [
            file_entry(snapshot_path, DATA),
            snapshot["preprocess_manifest"],
        ]

        verify(DATA, snapshot["files"] + evidence)
        inputs = [safe(DATA, e["path"]) for e in snapshot["files"]]
        input_entries = snapshot["files"]

    elif (output / "law_input.json").exists():
        raise ValueError("Missing full input snapshot")

    else:
        input_entries = [file_entry(p, DATA) for p in inputs]

    # 전체 재현성 재검증
    for path in outputs:
        if file_entry(path, output)["sha256"] != file_entry(
            previous / path.name, previous
        )["sha256"]:
            raise ValueError(f"Reproducibility failed: {path.name}")

    subprocess.run([
        sys.executable, "-m", "pytest",
        "data/tests/test_legal_handling.py", "-q",
    ], cwd=DATA.parent, check=True,
        env={**os.environ, "LEGAL_RUN_ID": run_id})

    corpus = read_jsonl(output / "legal_rag_corpus.jsonl")

    lineage = build_lineage(corpus, inputs)
    lineage_path = output / "lineage.parquet"
    pq.write_table(lineage, lineage_path, compression="zstd")

    if not pq.read_table(lineage_path).equals(lineage):
        raise ValueError("Lineage verification failed")

    outputs.append(lineage_path)

    schemas = {path.name: get_schema(path) for path in outputs}
    entries = [file_entry(path, DATA) for path in outputs]
    statuses = dict(Counter(r["search_status"] for r in corpus))

    run_dir.mkdir(parents=True, exist_ok=True)

    write_json_atomic(run_dir / "schema.json", {
        "schema_kind": "observed_output_schema",
        "files": schemas,
    })

    manifest = {
        "dataset_id": DATASET_ID,
        "run_id": run_id,
        "created_at": now_kst(),
        "handling_version": VERSION,
        "inputs": input_entries + evidence,
        "reproducibility_baseline_run_id": previous_id,
        "outputs": entries,
        "status": "PENDING_APPROVAL",
    }

    write_manifest(run_dir / "manifest.json", manifest)

    if not check_files(DATA, manifest["inputs"] + entries):
        raise ValueError("File integrity failed")
    
    warnings = [
        "현행 법령 판본 및 적용 기간 미검증",
        "시행 예정 법령의 현행 판본 확보 필요",
        "참조 조문 후보의 법적 관계 미검증",
        "PDF 표·이미지·계약서 레이아웃 검토 필요",
        "정책 발표 자료의 시행 여부 미검증",
    ]

    report = {
        "dataset_id": DATASET_ID,
        "run_id": run_id,
        "status": "WARNING",
        "corpus_records": len(corpus),
        "lineage_records": lineage.num_rows,
        "search_status": statuses,
        "file_integrity": "PASS",
        "pytest_status": "PASS",
        "reproducibility": "PASS",
        "unresolved_warnings": warnings,
        "service_eligibility": "PENDING",
        "lineage_integrity": "PASS",
    }

    write_json_atomic(run_dir / "validation_report.json", report)

    save_xlsx(
        run_dir / "data_dictionary.xlsx",
        ["파일명", "컬럼명", "데이터 타입", "NULL 허용"],
        [
            [name, f["column"], f["type"], f["nullable"]]
            for name, fields in schemas.items()
            for f in fields
        ],
    )

    save_xlsx(
        run_dir / "feature_definition.xlsx",
        ["파생 필드", "생성 기준", "활용 목적"],
        [
            ["handled_record_id", "SHA-256", "통합 문서 식별"],
            ["law_edition_id", "법령 ID + MST + 시행일", "법령 판본 구분"],
            ["effective_status", "기준일과 시행일 비교", "시행 상태 관리"],
            ["search_status", "품질 및 판본 검토", "검색 대상 제한"],
            ["reference_candidate_ids", "참조 표현 추출", "근거 확장 후보"],
            ["corpus_content_hash", "본문 해시", "내용 변경 감지"],
        ],
    )

    lines = [
        "# 법령 및 RAG 데이터 핸들링 결과서",
        f"- 실행 ID: {run_id}",
        f"- 통합 레코드: {len(corpus):,}건",
        f"- Lineage: {lineage.num_rows:,}건",
        "- 관련 이슈: #54",
        "- 테스트 및 재현성 검증: PASS",
        "- 활용 승인: PENDING",
        "", "## 미해결 사항",
        *[f"- {warning}" for warning in warnings],
    ]

    (run_dir / "handling_report.md").write_text(
        "\n".join(lines), encoding="utf-8"
    )

    create_pending(
        DATASET_ID,
        run_id,
        {"legal_rag_chatbot": [p.name for p in outputs]},
        actor="안효원",
    )

    print("MANIFEST: CREATED")
    print("SCHEMA: CREATED")
    print(f"LINEAGE ROWS: {lineage.num_rows}")
    print("VALIDATION REPORT: CREATED")
    print("DATA DICTIONARY: CREATED")
    print("FEATURE DEFINITION: CREATED")
    print("HANDLING REPORT: CREATED")
    print("SERVICE ELIGIBILITY: PENDING")
    print("OUTPUT:", run_dir)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])