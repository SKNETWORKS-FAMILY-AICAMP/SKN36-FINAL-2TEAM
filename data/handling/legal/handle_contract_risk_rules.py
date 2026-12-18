import sys
from collections import defaultdict, Counter
from uuid import uuid4

from data.handling.legal.common import (
    VERSION, read_jsonl, write_jsonl, make_id, validate_ids,
)
from data.handling.legal.handle_contract_clauses import CONTRACT_STAGING

# 입력값 / 검토 조건 / 예외 및 문맥 / 확인 증빙 / 안내
RULES = {
    1: (
        ["deposit_amount", "refund_conditions", "refund_date"],
        "보증금 반환 조건 또는 반환 시점이 불명확함",
        "미납금, 정산 항목, 계약 종료 사유",
        ["임대차계약서", "보증금 지급 내역"],
        "보증금 반환 조건과 정산 범위 확인",
    ),
    2: (
        ["monthly_rent", "increase_terms", "payment_date"],
        "임대료 증액 기준 또는 지급 조건이 불명확함",
        "계약 유형, 갱신 여부, 적용 법령",
        ["기존 계약서", "변경 계약서"],
        "임대료 변경 근거 및 적용 조건 확인",
    ),
    3: (
        ["start_date", "end_date", "renewal_terms"],
        "계약 기간 또는 갱신 조건이 불명확함",
        "최초 계약, 갱신계약, 종료 사유",
        ["임대차계약서", "갱신 관련 통지"],
        "계약 기간 및 갱신 관련 권리 확인",
    ),
    4: (
        ["termination_terms", "penalty", "termination_reason"],
        "계약 해제·해지 제한 또는 위약금 조건 검토 필요",
        "해제와 해지 구분, 당사자 귀책, 별도 합의",
        ["임대차계약서", "특약사항"],
        "계약 종료 조건과 위약금 산정 근거 확인",
    ),
    5: (
        ["repair_target", "damage_cause", "repair_payer"],
        "수리 비용 부담 주체 또는 범위가 불명확함",
        "파손 원인, 시설 노후, 별도 약정",
        ["시설 상태 사진", "수리 약정"],
        "수선 대상과 비용 부담 주체 확인",
    ),
    6: (
        ["original_condition", "damage_cause", "restoration_terms"],
        "원상복구 범위 또는 배상 기준이 불명확함",
        "입주 당시 상태, 통상 사용에 따른 변화",
        ["입주 당시 사진", "시설 확인서"],
        "원상복구 범위와 파손 원인 확인",
    ),
    7: (
        ["management_fee", "fee_items", "calculation_method"],
        "관리비 항목 또는 산정 기준이 불명확함",
        "정액·비정액 구분, 계약 판본 및 적용 기준",
        ["관리비 명세", "임대차계약서"],
        "관리비 세부 항목과 산정 방식 확인",
    ),
    8: (
        ["ownership", "senior_claims", "mortgage", "tax_arrears"],
        "소유권 또는 선순위 권리관계 확인이 부족함",
        "담보권 설정일, 채권 순위, 주택 유형",
        ["권리관계 확인 서류", "납세증명서"],
        "보증금 회수에 영향을 주는 권리관계 확인",
    ),
    9: (
        ["guarantee_product", "eligibility", "subscription_status"],
        "보증보험 가입 가능 여부가 확인되지 않음",
        "보증기관, 상품별 조건, 신청 시점",
        ["보증기관 가입 조건", "가입 확인 자료"],
        "보증기관을 통한 가입 가능 여부 확인",
    ),
    10: (
        ["special_terms", "obligations", "exceptions"],
        "특약에 따른 권리 제한 또는 의무 범위 검토 필요",
        "강행규정 적용 여부, 계약 문맥, 당사자 합의",
        ["특약 원문", "관련 법령"],
        "특약의 적용 조건과 법적 효력 검토",
    ),
    11: (
        ["landlord", "owner", "agent_authority"],
        "계약 당사자 또는 대리 권한이 확인되지 않음",
        "공동소유, 대리계약, 법인계약",
        ["소유권 확인 자료", "위임 관련 서류"],
        "계약 당사자 및 대리 권한 확인",
    ),
    12: (
        ["deposit", "down_payment", "balance", "payee"],
        "계약금·잔금 지급 조건 또는 수령인이 불명확함",
        "지급 일정, 대리 수령 권한, 별도 합의",
        ["계약서", "지급 증빙"],
        "지급 금액과 지급 대상 확인",
    ),
    13: (
        ["transaction_amount", "brokerage_fee", "housing_type"],
        "중개보수 산정 근거가 확인되지 않음",
        "지역, 거래 유형, 적용 시점, 부가가치세",
        ["중개보수 약정", "적용 요율 자료"],
        "중개보수 산정 방식과 적용 기준 확인",
    ),
    14: (
        ["building_status", "defects", "repair_terms"],
        "주택 상태 또는 하자 처리 조건이 확인되지 않음",
        "건축물 용도, 기존 하자, 수리 약정",
        ["건축물대장", "시설 상태 사진"],
        "주택 현황과 계약서 기재 내용 비교",
    ),
    15: (
        ["contract_fields", "missing_fields"],
        "계약에 필요한 정보가 누락되었거나 불명확함",
        "계약 유형별 적용 항목, 해당 없음 여부",
        ["임대차계약서", "첨부 서류"],
        "누락 항목의 필요 여부 및 보완 사항 확인",
    ),
    16: (
        ["dispute_terms", "damage_terms", "remedy_conditions"],
        "분쟁 해결 또는 손해배상 조건 검토 필요",
        "귀책사유, 실제 손해, 별도 합의",
        ["임대차계약서", "손해 관련 증빙"],
        "분쟁 해결 절차와 배상 조건 확인",
    ),
}


def main(run_id):
    output = CONTRACT_STAGING / "runs" / run_id

    def load(name):
        return read_jsonl(output / f"{name}.jsonl")

    risks = load("contract_risk_types")
    relations = load("contract_clause_relations")
    fields = load("contract_field_master")

    linked = defaultdict(set)

    for row in relations:
        if row["relation_type"] in {
            "CLAUSE_RISK", "SPECIAL_TERM_RISK"
        }:
            linked[row["target_record_id"]].add(
                row["source_record_id"]
            )

    results = []

    for risk in risks:
        risk_id = risk["risk_type_id"]
        number = int(risk_id.split("-")[1])

        inputs, condition, context, evidence, action = RULES[number]
        sources = set(linked[risk["handled_record_id"]])

        # 계약 당사자 항목의 원천 근거 후보 추가
        if number == 11:
            sources.update(
                r["handled_record_id"]
                for r in fields
                if r.get("field_group") == "party"
            )

        results.append({
            "handled_record_id": make_id("contract_rule", risk_id),
            "rule_id": f"{risk_id}-R001",
            "risk_type_id": risk_id,
            "risk_type_name": risk["risk_type_name"],
            "required_inputs": inputs,
            "review_condition": condition,
            "exception_context": context,
            "required_evidence": evidence,
            "review_action": action,
            "source_record_ids": sorted(sources),
            "definition_source": "PROJECT_DRAFT",
            "source_evidence_status": (
                "CANDIDATE" if sources else "MISSING"
            ),
            "law_evidence_status": "PENDING",
            "rule_status": "UNVERIFIED",
            "evaluation_mode": "MANUAL_REVIEW_ONLY",
            "missing_input_result": "INSUFFICIENT_INFORMATION",
            "assessment_result": "REVIEW_REQUIRED",
            "automatic_decision_allowed": False,
            "handling_version": VERSION,
            "handling_quality_status": "WARNING",
            "service_eligible": False,
        })

    validate_ids(results, "handled_record_id")
    validate_ids(results, "rule_id")

    if {r["risk_type_id"] for r in results} != {
        f"CR-{n:03d}" for n in RULES
    }:
        raise ValueError("Risk rule coverage mismatch")

    results.sort(key=lambda r: r["rule_id"])

    path = output / "contract_risk_rules.jsonl"
    temp = path.with_name(f".{uuid4().hex}.tmp")

    try:
        write_jsonl(temp, results)

        if read_jsonl(temp) != results:
            raise ValueError("Output verification failed")

        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)

    print("RISK RULES:", len(results))
    print("SOURCE EVIDENCE:", dict(Counter(
        r["source_evidence_status"] for r in results
    )))
    print("RULE STATUS:", dict(Counter(
        r["rule_status"] for r in results
    )))
    print("RISK COVERAGE CHECK: PASS")
    print("OUTPUT VERIFICATION: PASS")
    print("SERVICE ELIGIBILITY: PENDING")
    print("OUTPUT:", path)


if __name__ == "__main__":
    main(sys.argv[1])