import sys
from collections import Counter

from data.handling.legal.common import (
    STAGING_DIR, read_jsonl, write_jsonl, validate_ids,
)
from data.handling.legal.handle_contract_clauses import CONTRACT_STAGING
from data.handling.legal.handle_contract_fields import base

STAGES = {
    "지역 전세 물건 찾기": "BEFORE_CONTRACT",
    "계약 전": "BEFORE_CONTRACT",
    "계약 시": "AT_CONTRACT",
    "계약 체결 후": "AFTER_CONTRACT",
    "잔금 지급 전": "BEFORE_BALANCE",
    "잔금 지급 시": "AT_BALANCE",
    "잔금 지급 후": "AFTER_BALANCE",
}

RISK_MAP = {
    "전세 시세 조사": [1, 8],
    "(등기사항증명서 상) 권리관계": [8],
    "(등기부에 없는) 선순위채권 유무": [8],
    "건축물대장 및 건축물 현황도 확인": [14],
    "전세보증보험 가입 가능 여부 확인": [9],
    "공인중개사 정상 영업 여부": [11],
    "주택임대차표준계약서 사용(권장)": [15],
    "소유자(임대인)와 계약자 일치 여부": [11],
    "주택임대차계약 신고": [15],
    "확정일자 받기": [8],
    "주택의 인도": [14],
    "전입신고": [8],
    "전세보증보험 가입": [9],
    "최우선변제 가능 금액": [1, 8],
    "(대리인과 계약 시) 대리인 권한 확인": [11],
    "특약사항 설정(권장)": [8, 10],
    "권리관계 재확인": [8],
    "특약 이행 여부 확인(도배, 장판, 집 수리 등)": [5, 10],
    "임차주택 입주 가능 여부": [14],
    "잔금 이체 내역": [12],
    "소유자(임대인)와 예금주 일치 여부": [11, 12],
    "잔금 정확히 이체": [12],
    "대항력 확보": [8],
    "우선변제권 확보": [1, 8],
    "특약 이행 여부 확인(담보권 설정 등)": [8, 10],
}


def main(legal_run_id, run_id):
    records = read_jsonl(
        STAGING_DIR / "runs" / legal_run_id
        / "document_records.jsonl"
    )

    output = CONTRACT_STAGING / "runs" / run_id
    rules = read_jsonl(output / "contract_risk_rules.jsonl")

    rule_index = {
        r["risk_type_id"]: r["rule_id"] for r in rules
    }

    masters = {
        r["handled_record_id"]: r
        for r in records
        if r["record_type"] == "metadata"
    }

    results = []

    for page in records:
        if page["record_type"] != "pages":
            continue

        items = page.get("supplement_rows") or []

        if not items:
            continue

        master = masters[page["document_root_id"]]

        for i, item in enumerate(items):
            name = item["check_item"]

            if name not in RISK_MAP:
                raise ValueError(f"Unmapped checklist: {name}")

            risk_ids = [
                f"CR-{n:03d}" for n in RISK_MAP[name]
            ]

            results.append({
                **base(
                    master, [page], "contract_checklist",
                    f"{page['page_number']}:{i}"
                ),
                "checklist_type": page["supplement_title"],
                "item_order": item["item_order"],
                "contract_stage": item["contract_stage"],
                "stage_code": STAGES[item["contract_stage"]],
                "check_item": name,
                "check_method": item["check_method"],
                "reference_page": item.get("reference_page"),
                "original_item": item,
                "page_number": page["page_number"],
                "source_locator": page["supplement_source_locator"],
                "supplement_row_index": i,
                "legal_record_id": page["handled_record_id"],
                "risk_type_ids": risk_ids,
                "rule_ids": [rule_index[r] for r in risk_ids],
                "extraction_method": page["supplement_method"],
                "source_review_status": page[
                    "supplement_review_status"
                ],
                "legal_basis_verified": False,
                "relation_verified": False,
                "checklist_status": "REVIEW_REQUIRED",
                "user_check_status": None,
            })

    validate_ids(results, "handled_record_id")

    if len(results) != 25:
        raise ValueError("Unexpected checklist count")

    results.sort(key=lambda r: (
        r["document_version"],
        r["page_number"],
        r["item_order"],
    ))

    path = output / "contract_checklist.jsonl"
    write_jsonl(path, results)

    if read_jsonl(path) != results:
        raise ValueError("Output verification failed")

    print("CHECKLIST RECORDS:", len(results))
    print("CHECKLIST TYPES:", dict(Counter(
        r["checklist_type"] for r in results
    )))
    print("CONTRACT STAGES:", dict(Counter(
        r["stage_code"] for r in results
    )))
    print("SOURCE REVIEW:", dict(Counter(
        r["source_review_status"] for r in results
    )))
    print("RISK TYPES COVERED:", len({
        risk for r in results for risk in r["risk_type_ids"]
    }))
    print("DUPLICATE ID CHECK: PASS")
    print("OUTPUT VERIFICATION: PASS")
    print("SERVICE ELIGIBILITY: PENDING")
    print("OUTPUT:", path)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])