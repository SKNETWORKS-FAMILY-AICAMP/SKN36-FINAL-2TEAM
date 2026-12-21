"""정제한 청년정책을 정책 마스터와 적용 지역으로 만든다. 자격은 판단하지 않는다(DH-032)."""

import re

import pyarrow as pa

from data.common.promotion import digest, require

VERSION = "1.1.0"
MASTER = "policy_master.jsonl"
REGION = "policy_region_mapping.parquet"

SOURCE_COLUMNS = (
    "source_dataset_id", "source_file_name", "source_record_id", "source_row_number", "source_locator",
    "source_version", "preprocessing_version", "record_id", "quality_status",
)
POLICY_TYPES = {
    "loan": "LOAN", "loan_interest_subsidy": "LOAN",
    "public_rental": "PUBLIC_RENTAL", "public_private_rental": "PUBLIC_RENTAL", "jeonse_lease_support": "PUBLIC_RENTAL",
    **dict.fromkeys(("cash_monthly", "guarantee", "matched_savings", "refund", "reimbursement", "savings",
                     "service", "tax_credit", "transit_refund"), "SUPPORT"),
}
RECRUITMENT_TYPES = {"rolling": "ALWAYS_OPEN", "fixed_window": "FIXED_PERIOD", "per_notice": "PER_NOTICE",
                     "linked": "LINKED", "annual_tax": "ANNUAL_TAX"}
PLACEMENTS = {"UNDER_PARENT", "HELP_CARD"}  # 다른 정책 안내 안에 표시, 정책 목록과 따로 도움 카드로 표시
PERIOD_STATUSES = {"VALID", "NOT_APPLICABLE", "NOT_PROVIDED"}
URL = re.compile(r"https?://[^\s()]+")

TEXT = pa.string()
TRACE_FIELDS = [
    *(pa.field(name, pa.int64() if name == "source_row_number" else TEXT, nullable=name == "source_row_number")
      for name in SOURCE_COLUMNS),
    *(pa.field(name, TEXT, nullable=name == "calculation_version") for name in (
        "handled_record_id", "handling_version", "calculation_version", "input_record_id", "lineage_id",
        "handling_quality_status")),
]
REGION_SCHEMA = pa.schema([
    pa.field("policy_id", TEXT, nullable=False), pa.field("region_level", TEXT, nullable=False),
    ("sido_code", TEXT), ("sigungu_code", TEXT), ("admin_dong_id", TEXT),
    ("region_code_system", TEXT), ("region_code_version", TEXT), pa.field("region_code_raw", TEXT, nullable=False),
    ("mapping_method", TEXT), pa.field("mapping_status", TEXT, nullable=False), *TRACE_FIELDS,
])


def trace(policy, output, key, version, warning, calculation_version=None):
    """원본 추적 칸을 그대로 잇는다. 실행할 때마다 바뀌는 값은 넣지 않는다."""
    handled = digest([output, key, policy["source_data_version"]])
    return {
        **{name: policy[name] for name in SOURCE_COLUMNS},
        "handled_record_id": handled, "handling_version": version, "calculation_version": calculation_version,
        "input_record_id": policy["record_id"], "lineage_id": digest([output, handled]),
        "handling_quality_status": "WARNING" if warning else "PASS",
    }


def url_of(policy, *names):
    """주소 뒤에 설명이 붙은 값도 있어 주소 부분만 꺼낸다."""
    for name in names:
        if match := URL.match(policy.get(name) or ""):
            return match[0]
    raise ValueError(f"{policy['policy_id']}: 공식 주소가 없습니다.")


def recruitment(policy):
    """모집 방식과 신청 기간. 지금 모집 중인지는 날짜가 지나면 바뀌므로 저장하지 않는다."""
    period = policy["application_period"]
    kind = RECRUITMENT_TYPES[period["type"]]
    if kind == "ALWAYS_OPEN" and policy["application_end_date"]:
        kind = "FIXED_PERIOD"  # 상시 접수지만 끝나는 날이 정해진 사업
    return {
        "recruitment_type": kind,
        "application_start_date": policy["application_start_date"],
        "application_start_time": policy["application_start_time"],
        "application_start_date_status": policy["application_start_date_status"],
        "application_end_date": policy["application_end_date"],
        "application_end_time": policy["application_end_time"],
        "application_end_date_status": policy["application_end_date_status"],
        "application_period_note": period.get("note"),
        "application_period_checked_at": period.get("checked_at"),
    }


def needs_attention(policy):
    """원본이 조건을 일부만 정리했거나 풀지 못한 조건을 남긴 정책."""
    rule = policy["rule_struct"]
    return rule["coverage"] != "full" or bool(rule["unresolved"])


ATTENTION_GROUPS = {
    "INHERITS": "다른 정책의 판정을 그대로 따르는 정책(원본 설계대로)",
    "NO_CONDITION": "자격 조건이 없는 안내용 정책",
    "UNRESOLVED": "원본에 풀지 못한 조건이 남은 정책",
    "PER_NOTICE": "공고·연도별 기준값이 필요해 '확인 필요'로 안내할 정책",
}


def attention_group(policy):
    """검토자가 경고를 읽고 판단할 수 있게, 경고가 붙은 까닭을 하나로 고른다."""
    rule = policy["rule_struct"]
    if rule.get("inherits_from"):
        return "INHERITS", f"{policy['policy_id']}(←{rule['inherits_from']})"
    if rule["unresolved"]:
        return "UNRESOLVED", f"{policy['policy_id']}({'; '.join(rule['unresolved'])})"
    keys = ("income", "asset", "housing", "household")
    if all(not track.get(k) for track in rule.get("tracks", []) for k in keys) \
            and rule["age"].get("min") is None and rule["age"].get("max") is None:
        return "NO_CONDITION", policy["policy_id"]
    return "PER_NOTICE", policy["policy_id"]


def master_row(policy):
    rule = policy["rule_struct"]
    require(rule["benefit"]["type"] in POLICY_TYPES, f"처음 보는 혜택 유형입니다: {rule['benefit']['type']}")
    return {
        "policy_id": policy["policy_id"], "revision": 1, "title": policy["policy_name"],
        "provider_name": policy["provider_name"], "policy_type": POLICY_TYPES[rule["benefit"]["type"]],
        "domain_type": policy["domain_type"], "target_groups": policy["target_groups"],
        "region_scope": policy["region_scope"],
        "eligibility_text": policy["raw_eligibility_text"], "benefit_text": policy["raw_benefit_text"],
        # 원문이 옛 기준이거나 틀린 곳. 원문을 화면에 그대로 보여 주기 전에 함께 봐야 한다.
        "source_corrections": policy["discrepancies_caught"],
        "min_age": rule["age"].get("min"), "max_age": rule["age"].get("max"),
        "age_basis": rule["age"].get("basis"), "age_note": rule["age"].get("note"),
        # 원본 파일이 정리해 둔 조건을 그대로 옮긴다. 판정 규칙은 DH-043에서 따로 만든다.
        "source_conditions": {k: v for k, v in rule.items() if k not in ("benefit", "schema")},
        "source_conditions_coverage": rule["coverage"], "inherits_from": rule.get("inherits_from"),
        "benefit_conditions": rule["benefit"],
        **recruitment(policy),
        "application_period_text": policy["raw_application_period"],
        "latest_notice": policy["application_period"].get("latest_notice"),
        "program_start_date": None, "program_end_date": None, "program_period_status": "NOT_PROVIDED",
        "application_method_text": policy["raw_application_method"],
        "application_url": url_of(policy, "apply_url_verified", "official_apply_url_3cha", "source_url"),
        "source_url": url_of(policy, "source_url"),
        "human_check_status": policy["human_check_status"], "follow_up_notes": policy["human_check_flags"],
        "display_placement": policy.get("display_placement"),
        "mvp_tier": policy["mvp_tier"], "source_data_version": policy["source_data_version"],
        **trace(policy, MASTER, policy["policy_id"], VERSION, needs_attention(policy)),
    }


def region_row(policy):
    nation = policy["region_scope"] == "전국"
    require(nation or policy["region_scope"] == "서울특별시", f"서울 서비스 범위 밖입니다: {policy['policy_id']}")
    return {
        "policy_id": policy["policy_id"], "region_level": "NATION" if nation else "SIDO",
        "sido_code": None if nation else "11", "sigungu_code": None, "admin_dong_id": None,
        "region_code_system": None if nation else "SIDO", "region_code_version": None,
        "region_code_raw": policy["region_scope"],
        "mapping_method": None if nation else "SOURCE_SIDO_NAME",
        "mapping_status": "NOT_APPLICABLE" if nation else "MATCHED",
        **trace(policy, REGION, policy["policy_id"], VERSION, False),
    }


def build(policies):
    policies = sorted(policies, key=lambda policy: policy["policy_id"])
    return {MASTER: [master_row(policy) for policy in policies], REGION: [region_row(policy) for policy in policies]}


def rules(outputs):
    """공통 validate_rows에 넘길 검사 기준."""
    ids = {(row["policy_id"],) for row in outputs[MASTER]}
    optional = {"min_age", "max_age", "age_basis", "age_note", "inherits_from", "application_start_date",
                "application_start_time", "application_end_date", "application_end_time", "application_period_note",
                "application_period_checked_at", "application_period_text", "latest_notice", "program_start_date",
                "program_end_date", "application_method_text", "display_placement", "mvp_tier", "source_row_number",
                "calculation_version"}
    columns = set().union(*(row.keys() for row in outputs[MASTER]))
    return {
        MASTER: dict(
            required=columns, not_null=columns - optional, primary_key=("policy_id",),
            types={"revision": int, "min_age": int, "max_age": int, "source_conditions": dict,
                   "benefit_conditions": dict, "source_corrections": list, "title": str, "eligibility_text": str},
            references={("inherits_from",): ids}, ranges={"min_age": (0, 120), "max_age": (0, 120)},
            allowed={"policy_type": set(POLICY_TYPES.values()), "recruitment_type": set(RECRUITMENT_TYPES.values()),
                     "application_start_date_status": PERIOD_STATUSES, "application_end_date_status": PERIOD_STATUSES,
                     "human_check_status": {"NOT_FLAGGED", "CONFIRMED", "PLACEMENT_DECIDED"},
                     "display_placement": PLACEMENTS},
            dates=("application_start_date", "application_end_date", "application_period_checked_at"),
            periods=(("application_start_date", "application_end_date"),), expected_count=len(ids)),
        REGION: dict(
            required=REGION_SCHEMA.names, not_null=[f.name for f in REGION_SCHEMA if not f.nullable],
            primary_key=("policy_id",), references={("policy_id",): ids},
            allowed={"region_level": {"NATION", "SIDO"}, "sido_code": {"11"},
                     "mapping_status": {"MATCHED", "NOT_APPLICABLE"}}, expected_count=len(ids)),
    }


SCHEMAS = {MASTER: None, REGION: REGION_SCHEMA}
FEATURES = {"DH-032": [MASTER, REGION]}
DEFINITIONS = [
    ("policy_type", "원본 혜택 유형을 SUPPORT·LOAN·PUBLIC_RENTAL로 묶음", "정책 종류 선택"),
    ("recruitment_type", "원본 신청 기간 유형을 옮김. PER_NOTICE는 공고별 확인", "모집 상태 계산의 바탕"),
    ("handling_quality_status", "원본 조건 정리가 일부이거나 풀지 못한 조건이 있으면 WARNING", "품질 확인"),
]
