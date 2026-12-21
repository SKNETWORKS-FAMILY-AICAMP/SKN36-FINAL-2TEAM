"""공공임대 모집공고를 전처리부터 승인 대기까지 실행한다(수집은 따로 실행).

실행(레포 루트에서):
  1) python -m data.collection.collect_public_rental_notices
  2) python -m data.handling.policy.run_public_rental_handling --actor <이름> --run-tests
  3) 같은 명령에 --previous-run <1회차 실행 ID>를 붙여 한 번 더(재현성 확인)
"""

import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from data.common.manifest import file_entry, read_json, write_json_atomic
from data.common.pipeline import run_pipeline
from data.common.promotion import DATA, require, safe, staging, token
from data.common.validation import check_counts, read_records, validate_rows
from data.handling.policy import handle_public_rental_notices as handler
from data.preprocessing import preprocess_public_rental_notices as preprocessing

DATASET = handler.DATASET
TESTS = "tests/test_public_rental_notices.py"


def write_output(path, rows, schema):
    table = pa.Table.from_pylist(rows, schema=schema)
    table.validate(full=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path, compression="zstd")
    require(pq.ParquetFile(path).read().equals(table), f"저장 확인 실패: {path.name}")


def write_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows),
                    encoding="utf-8")


def handle(ctx, actor, previous):
    root, run = ctx["root"], ctx["run_id"]
    raw = ctx["preprocess"]["raw"]
    records = read_records(root / preprocessing.CLEANED)
    outputs, excluded = handler.build(records)
    require(outputs[handler.NOTICES], "서울 공고가 한 건도 없습니다.")

    inputs = [raw, preprocessing.CLEANED.as_posix()]
    if previous:
        manifest = read_json(root / "validation" / DATASET / "handling" / "runs" / token(previous) / "manifest.json")
        require(manifest["inputs"] == [file_entry(safe(root, p), root) for p in inputs],
                "비교할 실행과 입력이 다릅니다. 그사이 다시 수집했다면 --previous-run 없이 두 번 실행해 주세요.")

    base = staging(DATASET, run)
    for name, rows in outputs.items():
        write_output(root / base / name, rows, handler.SCHEMAS[name])
    # 확인이 필요한 공고는 승인할 결과와 섞이지 않게 따로 둔다.
    write_jsonl(root / "storage" / "rejected" / DATASET / "handling" / run / "excluded_records.jsonl", excluded)

    counts = Counter(row["disposition"] for row in excluded)
    included = len(outputs[handler.SUPPLIES])
    require(check_counts(len(records), INCLUDED=included, **counts), "입력 건수와 처리 건수의 합이 다릅니다.")
    ctx["counts"] = {"input_rows": len(records), "INCLUDED": included, **dict(sorted(counts.items())),
                     "output_rows": {name: len(rows) for name, rows in outputs.items()}}
    ctx["outputs"], ctx["excluded"] = outputs, excluded

    cleaned = preprocessing.CLEANED.as_posix()
    return {"status": "PASS", "metadata": {
        "inputs": inputs, "outputs": list(outputs), "actor": actor, "previous_run": previous,
        "id_columns": {cleaned: "record_id", **{(base / name).as_posix(): "handled_record_id" for name in outputs}},
        "relations": handler.relations(outputs, base, cleaned),
        "features": handler.FEATURES, "definitions": handler.DEFINITIONS,
    }}


def warnings_of(ctx):
    outputs, excluded = ctx["outputs"], ctx["excluded"]
    warnings = [
        "신청 자격(eligibility_text): API가 주지 않아 비워 둠. 공고문 링크로 안내",
        "모집 상태: 저장하지 않음. 조회할 때 신청 기간(start_date·end_date)으로 계산",
    ]
    supplies = outputs[handler.SUPPLIES]
    area = sum(row["supply_level"] == "AREA" for row in supplies)
    if area:
        warnings.append(f"단지 없이 시군구별로 묶인 공급 {area}건: 보증금·월세는 원천이 주지 않아 비움(amount_basis=NOT_PROVIDED)")
    listed = sum(row["amount_basis"] == "SOURCE_LISTED" for row in supplies)
    if listed:
        warnings.append(f"단지별 보증금·월세 {listed}건: 원천 값 그대로(원). 평형이 여럿이면 어떤 평형 값인지 공고문 확인 필요")
    flagged = sum(row["handling_quality_status"] == "WARNING" for row in outputs[handler.NOTICES])
    if flagged:
        warnings.append(f"값 확인 표시가 있는 공고 {flagged}건(전처리 quality_flags 참고)")
    pending = Counter(row["reason"] for row in excluded if row["disposition"] == "PENDING_REVIEW")
    if pending:
        warnings.append("확인 대기로 결과에서 뺀 행: " + ", ".join(f"{k} {v}건" for k, v in sorted(pending.items())))
    return warnings


def validate(ctx, run_tests):
    root, run = ctx["root"], ctx["run_id"]
    saved = {name: read_records(root / staging(DATASET, run) / name) for name in ctx["outputs"]}
    results = {name: validate_rows(saved[name], **rule) for name, rule in handler.rules(ctx["outputs"]).items()}
    require(all(result["status"] == "PASS" for result in results.values()),
            f"품질 검사 실패: { {name: result['errors'] for name, result in results.items()} }")

    status = "NOT_RUN"
    if run_tests:
        code = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(root / TESTS)],
                              cwd=root.parent, check=False).returncode
        status = "PASS" if code == 0 else "FAIL"
    return {"status": "WARNING", "results": results, "pytest_status": status, "warnings": warnings_of(ctx)}


def execute(actor, *, root=DATA, previous=None, run_tests=False, run=None):
    root, context = Path(root).resolve(), {}

    def collect(ctx):
        preprocessing.latest_snapshot(root)  # 정상 수집분이 있는지만 확인한다. API는 부르지 않는다.
        return {"status": "PASS"}

    def preprocess(ctx):
        report = preprocessing.run(root)
        return {"status": "PASS", "raw": report["input"]["path"], "counts": report["counts"]}

    def handle_step(ctx):
        result = handle(ctx, actor, previous)
        context.update(ctx)
        return result

    report = run_pipeline(DATASET, {
        "collect": collect, "preprocess": preprocess, "handle": handle_step,
        "validate": lambda ctx: validate(ctx, run_tests),
    }, run=run, root=root)
    folder = root / "validation" / DATASET / "handling" / "runs" / report["run_id"]
    write_json_atomic(folder / "handling_counts.json", context["counts"])
    return report, context["counts"]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--actor", required=True, help="승인 대기 기록을 만드는 실행자")
    parser.add_argument("--previous-run", help="결과가 같은지 비교할 지난 실행 ID")
    parser.add_argument("--run-tests", action="store_true", help="공공임대 pytest를 함께 실행")
    args = parser.parse_args()
    report, counts = execute(args.actor, previous=args.previous_run, run_tests=args.run_tests)
    print(f"{DATASET} {report['run_id']}: {report['status']} {counts}")


if __name__ == "__main__":
    main()
