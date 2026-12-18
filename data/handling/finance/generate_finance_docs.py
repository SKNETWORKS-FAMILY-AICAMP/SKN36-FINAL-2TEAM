import sys

from data.common.metadata import save_xlsx
from data.common.manifest import read_json
from data.common.approval import create_pending, matches
from data.handling.finance.generate_finance_metadata import (
    VALIDATION_DIR,
)

DATASET_ID = "finance_legal"



def main(run_id):
    run_dir = VALIDATION_DIR / "runs" / run_id

    manifest = read_json(run_dir / "manifest.json")
    schema = read_json(run_dir / "schema.json")
    report = read_json(run_dir / "validation_report.json")

    for key in ("file_integrity", "lineage_integrity", "pytest_status"):
        if report[key] != "PASS":
            raise ValueError(f"Validation failed: {key}")



    # 기능별 활용 승인 대기 기록
    features = {
        "기준금리 조회": ["base_rate_history.parquet"],
        "법정 전월세전환율": [
            "base_rate_history.parquet", "legal_conversion_rules.jsonl"
        ],
        "중개보수 계산": ["brokerage_fee_rules.parquet"],
        "시장 비교용 전월세 환산": ["legal_conversion_rules.jsonl"],
    }

 

    approval_path = VALIDATION_DIR / "service_eligibility.json"

    if approval_path.exists() and any(
        matches(a, DATASET_ID, run_id)
        for a in read_json(approval_path)["approvals"]
    ):
        raise ValueError("Approval already exists")

    # 파생변수 정의서
    save_xlsx(
        run_dir / "feature_definition.xlsx",
        ["변수명", "설명", "계산식", "단위", "담당자", "상태"],
        [
            ["legal_conversion_rate", "법정 전환율 상한",
             "min(0.10, base_rate + 0.02)", "ratio", "안효원", "검토 대기"],
            ["monthly_rent_limit", "전환 월차임 상한",
             "floor(converted_deposit_won * rate / 12)", "KRW", "안효원", "검토 대기"],
            ["equivalent_monthly_rent", "시장 비교용 환산 월세",
             "monthly_rent_won + deposit_won * market_rate / 12",
             "KRW", "안효원", "시장 금리 미확보"],
            ["transaction_amount", "중개보수 산정 거래금액",
             "deposit + monthly_rent * (70 또는 100)",
             "KRW", "안효원", "검토 대기"],
            ["brokerage_fee_limit", "중개보수 상한액",
             "floor(min(amount * rate, limit)) 또는 floor(amount * rate)",
             "KRW", "안효원", "검토 대기"],
        ],
    )

    # 실제 출력 스키마 기반 컬럼 정의서 초안
    save_xlsx(
        run_dir / "data_dictionary.xlsx",
        ["파일명", "컬럼명", "데이터 타입", "NULL 허용"],
        [
            [name, field["column"], field["type"], field["nullable"]]
            for name, fields in schema["files"].items()
            for field in fields
        ],
    )

    # 실행 결과 보고서
    lines = [
        "# 금융 데이터 핸들링 결과 보고서",
        f"- 실행 ID: {run_id}",
        "- 담당자: 안효원",
        "- 관련 이슈: #53",
        f"- Python: {manifest['python_version']}",
        f"- PyArrow: {manifest['pyarrow_version']}",
        "- 품질 검증: WARNING",
        "- 서비스 활용 승인: PENDING",
        "",
        "## 산출물",
    ]

    for name, result in report["outputs"].items():
        lines.append(f"- {name}: {result['records']:,}건")

    lines += ["", "## 미해결 사항"]
    lines += [f"- {warning}" for warning in report["unresolved_warnings"]]

    (run_dir / "handling_report.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )

    create_pending(
        DATASET_ID,
        run_id,
        features,
        actor="안효원",
    )

    print("FEATURE DEFINITION: CREATED")
    print("DATA DICTIONARY: CREATED")
    print("HANDLING REPORT: CREATED")
    print("SERVICE ELIGIBILITY: PENDING")


if __name__ == "__main__":
    main(sys.argv[1])