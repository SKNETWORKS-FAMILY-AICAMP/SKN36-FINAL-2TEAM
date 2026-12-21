"""청년정책과 대출 상품을 전처리부터 승인 대기까지 실행한다.

실행: python -m data.handling.policy.run_policy_handling youth_policy --actor <이름> --run-tests
"""

import argparse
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
from data.handling.policy import handle_loan_products, handle_youth_policy
from data.preprocessing import preprocess_youth_policies as preprocessing
from data.preprocessing.preprocess_youth_policies import write_jsonl

HANDLERS = {"youth_policy": handle_youth_policy, "loan_products": handle_loan_products}
CONFIRMATIONS = Path("configs/policy_review_confirmations.json")
TESTS = "tests/test_policy_handling.py"


def load_reviews(path, policies):
    """사람이 확인했거나 보여 줄 위치를 정한 정책. 기록한 원본과 지금 원본이 다르면 멈춘다."""
    document = read_json(path)
    confirmed, placed = document["confirmed"], document.get("placements", [])
    if not confirmed and not placed:
        return {}
    require(document["source_version"] == policies[0]["source_version"],
            "확인 기록의 source_version이 지금 원본과 다릅니다. 바뀐 원본을 다시 확인해야 합니다.")
    for entries, names in ((confirmed, ("policy_id", "confirmed_by", "confirmed_at")),
                           (placed, ("policy_id", "placement", "decided_by", "decided_at"))):
        require(all(str(entry.get(name) or "").strip() for entry in entries for name in names),
                "확인 기록에 빈칸이 있습니다.")
    keys = [entry["policy_id"] for entry in confirmed + placed]
    flagged = {p["policy_id"]: p for p in policies if p["human_check_status"] == "UNVERIFIED"}
    require(len(set(keys)) == len(keys) and set(keys) <= set(flagged),
            "확인 기록에 중복되거나 확인 대상이 아닌 정책이 있습니다.")
    for entry in placed:
        require(entry["placement"] in handle_youth_policy.PLACEMENTS, f"모르는 위치입니다: {entry['placement']}")
        require(entry["placement"] != "UNDER_PARENT" or flagged[entry["policy_id"]]["rule_struct"].get("inherits_from"),
                f"함께 안내할 정책이 원본에 없습니다: {entry['policy_id']}")
    return {
        **{entry["policy_id"]: {"human_check_status": "CONFIRMED"} for entry in confirmed},
        # 위치만 정한 것이다. 내용을 공식 원문과 비교했다는 뜻이 아니므로 CONFIRMED로 적지 않는다.
        **{entry["policy_id"]: {"human_check_status": "PLACEMENT_DECIDED", "display_placement": entry["placement"]}
           for entry in placed},
    }


def classify(dataset, policies, reviewed):
    """정책마다 (처리 결과, 사유)를 하나씩 정한다."""
    in_scope = {p["policy_id"]: p for p in policies if p["processing_status"] == "ACCEPTED"}
    waiting = {key for key, p in in_scope.items() if p["human_check_status"] == "UNVERIFIED"} - set(reviewed)
    result = {}
    for policy in policies:
        key, parent = policy["policy_id"], policy["rule_struct"].get("inherits_from")
        if key not in in_scope:
            result[key] = ("OUT_OF_SCOPE", "서울 서비스 범위 밖")
        elif dataset == "loan_products" and (
                policy["rule_struct"]["benefit"]["type"] not in handle_loan_products.LOAN_TYPES):
            result[key] = ("NOT_APPLICABLE", "대출·이자지원 상품이 아님")
        elif key in waiting:
            result[key] = ("PENDING_REVIEW", "사람 확인 필요")
        elif parent is not None and (parent in waiting or parent not in in_scope):
            result[key] = ("PENDING_REVIEW", f"자격을 따라가는 {parent}이(가) 확인 대기")
        else:
            result[key] = ("INCLUDED", None)
    return result


def write_output(path, rows, schema):
    if schema is None:
        write_jsonl(path, rows)
        return
    table = pa.Table.from_pylist(rows, schema=schema)
    table.validate(full=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path, compression="zstd")
    require(pq.ParquetFile(path).read().equals(table), f"저장 확인 실패: {path.name}")


def handle(ctx, confirmations, actor, previous):
    root, dataset, run = ctx["root"], ctx["dataset_id"], ctx["run_id"]
    handler = HANDLERS[dataset]
    policies = read_records(root / preprocessing.CLEANED)
    reviews = load_reviews(root / confirmations, policies)
    decisions = classify(dataset, policies, reviews)

    groups = {"INCLUDED": [], "PENDING_REVIEW": []}
    excluded = []
    for policy in policies:
        status, reason = decisions[policy["policy_id"]]
        policy = policy | reviews.get(policy["policy_id"], {})
        if status in groups:
            groups[status].append(policy)
        if status != "INCLUDED":
            excluded.append({
                "policy_id": policy["policy_id"], "title": policy["policy_name"], "disposition": status,
                "reason": reason, "check_items": policy["human_check_flags"] if status == "PENDING_REVIEW" else [],
                "input_record_id": policy["record_id"], "source_locator": policy["source_locator"],
            })
    require(groups["INCLUDED"], "승인 대기로 보낼 정책이 없습니다. 확인 기록을 먼저 채워야 합니다.")

    inputs = [p.as_posix() for p in (preprocessing.RAW, preprocessing.CLEANED, confirmations)]
    if previous:
        manifest = read_json(root / "validation" / dataset / "handling" / "runs" / token(previous) / "manifest.json")
        require(manifest["inputs"] == [file_entry(safe(root, p), root) for p in inputs],
                "비교할 실행과 입력이 다릅니다.")

    outputs, base = handler.build(groups["INCLUDED"]), staging(dataset, run)
    for name, rows in outputs.items():
        write_output(root / base / name, rows, handler.SCHEMAS[name])

    # 확인 대기 자료는 승인할 결과와 섞이지 않게 따로 둔다. 품질 문제로 버린 것이 아니다.
    aside = root / "storage" / "rejected" / dataset / "handling" / run
    for name, rows in handler.build(groups["PENDING_REVIEW"]).items():
        if rows:
            write_output(aside / f"pending_{name}", rows, handler.SCHEMAS[name])
    write_jsonl(aside / "excluded_records.jsonl", excluded)
    write_jsonl(aside / "rejected_records.jsonl", [])

    counts = Counter(status for status, _ in decisions.values())
    require(check_counts(len(policies), **counts), "입력 건수와 처리 건수의 합이 다릅니다.")
    ctx["counts"] = {"input": len(policies), **dict(sorted(counts.items())), "REJECTED": 0,
                     "output_rows": {name: len(rows) for name, rows in outputs.items()}}
    ctx["outputs"], ctx["excluded"] = outputs, excluded
    ctx["attention"] = {}
    for policy in groups["INCLUDED"]:
        if handle_youth_policy.needs_attention(policy):
            group, label = handle_youth_policy.attention_group(policy)
            ctx["attention"].setdefault(group, []).append(label)

    return {"status": "PASS", "metadata": {
        "inputs": inputs, "outputs": list(outputs), "actor": actor, "previous_run": previous,
        "id_columns": {preprocessing.CLEANED.as_posix(): "record_id",
                       **{(base / name).as_posix(): "handled_record_id" for name in outputs}},
        "relations": [dict(
            output_file=(base / name).as_posix(), handled_record_id=row["handled_record_id"],
            input_file=preprocessing.CLEANED.as_posix(), input_record_id=row["input_record_id"],
            relation_type="SOURCE_RECORD", lineage_id=row["lineage_id"],
        ) for name, rows in outputs.items() for row in rows],
        "features": handler.FEATURES, "definitions": handler.DEFINITIONS,
    }}


def validate(ctx, run_tests):
    handler, root = HANDLERS[ctx["dataset_id"]], ctx["root"]
    saved = {name: read_records(root / staging(ctx["dataset_id"], ctx["run_id"]) / name) for name in ctx["outputs"]}
    results = {name: validate_rows(saved[name], **rule) for name, rule in handler.rules(ctx["outputs"]).items()}
    require(all(result["status"] == "PASS" for result in results.values()),
            f"품질 검사 실패: { {name: result['errors'] for name, result in results.items()} }")

    waiting = [row["policy_id"] for row in ctx["excluded"] if row["disposition"] == "PENDING_REVIEW"]
    # 신청 기간은 따로 담았다. 제도 자체의 시행 기간만 원본에 없다(지침 10장: 둘을 구분).
    field = "effective_period_status" if ctx["dataset_id"] == "loan_products" else "program_period_status"
    warnings = [f"제도 시행 기간이 원본에 없어 비워 둠({field}=NOT_PROVIDED). 신청 기간은 따로 담음"]
    for group, title in handle_youth_policy.ATTENTION_GROUPS.items():
        if ctx["attention"].get(group):
            warnings.append(f"{title}: " + ", ".join(ctx["attention"][group]))
    if waiting:
        warnings.append("사람 확인 대기로 결과에서 뺀 정책: " + ", ".join(waiting))

    status = "NOT_RUN"
    if run_tests:
        code = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(root / TESTS)],
                              cwd=root.parent, check=False).returncode
        status = "PASS" if code == 0 else "FAIL"
    return {"status": "WARNING", "results": results, "pytest_status": status, "warnings": warnings}


def execute(dataset, actor, *, root=DATA, previous=None, run_tests=False, run=None, confirmations=CONFIRMATIONS):
    root, context = Path(root).resolve(), {}

    def collect(ctx):
        require((root / preprocessing.RAW).is_file(), f"원본이 없습니다: data/{preprocessing.RAW.as_posix()}")
        return {"status": "PASS"}

    def preprocess(ctx):
        preprocessing.run(root)
        return {"status": "PASS"}

    def handle_step(ctx):
        result = handle(ctx, confirmations, actor, previous)
        context.update(ctx)
        return result

    report = run_pipeline(dataset, {
        "collect": collect, "preprocess": preprocess, "handle": handle_step,
        "validate": lambda ctx: validate(ctx, run_tests),
    }, run=run, root=root)
    folder = root / "validation" / dataset / "handling" / "runs" / report["run_id"]
    write_json_atomic(folder / "handling_counts.json", context["counts"])
    return report, context["counts"]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("dataset", choices=HANDLERS)
    parser.add_argument("--actor", required=True, help="승인 대기 기록을 만드는 실행자")
    parser.add_argument("--previous-run", help="결과가 같은지 비교할 지난 실행 ID")
    parser.add_argument("--run-tests", action="store_true", help="정책 pytest를 함께 실행")
    args = parser.parse_args()
    report, counts = execute(args.dataset, args.actor, previous=args.previous_run, run_tests=args.run_tests)
    print(f"{args.dataset} {report['run_id']}: {report['status']} {counts}")


if __name__ == "__main__":
    main()
