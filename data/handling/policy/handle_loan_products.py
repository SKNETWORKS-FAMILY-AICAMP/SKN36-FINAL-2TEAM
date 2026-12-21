"""정제한 청년정책에서 대출·이자지원 상품을 만든다. 조건에 따라 달라지는 값은 하나로 줄이지 않는다(DH-033)."""

import json
from decimal import Decimal

import pyarrow as pa

from data.common.promotion import require
from data.handling.policy.handle_youth_policy import (
    POLICY_TYPES, RECRUITMENT_TYPES, TEXT, TRACE_FIELDS, needs_attention, recruitment, trace, url_of,
)

VERSION = "1.0.0"
CALCULATION_VERSION = "1.0.0"  # %를 비율로, 년을 개월로 바꾸고 금리표에서 최저·최고를 고르는 방법
LOANS = "loan_products.parquet"
LOAN_TYPES = {name for name, kind in POLICY_TYPES.items() if kind == "LOAN"}

MONEY, RATIO, MONTHS = pa.int64(), pa.decimal128(18, 10), pa.int32()


def required(name, kind=TEXT):
    return pa.field(name, kind, nullable=False)


SCHEMA = pa.schema([
    required("product_id"), required("policy_id"), required("revision", pa.int32()), required("name"),
    required("provider_name"), required("region_scope"), required("loan_purpose"), required("support_type"),
    required("eligibility_text"), required("benefit_text"), required("source_corrections"),
    required("source_conditions"), required("benefit_conditions"),
    ("deposit_limit_won", MONEY), ("loan_limit_won", MONEY), required("loan_limit_type"),
    ("monthly_limit_won", MONEY), ("loan_ratio_max", RATIO),
    required("rate_type"), ("rate_min", RATIO), ("rate_max", RATIO), ("rate_floor", RATIO),
    ("rate_formula", TEXT), ("subsidy_rate_min", RATIO), ("subsidy_rate_max", RATIO),
    ("base_term_months", MONTHS), ("max_term_months", MONTHS),
    ("effective_date", pa.date32()), ("end_date", pa.date32()), required("effective_period_status"),
    required("recruitment_type"), ("application_method_text", TEXT),
    required("application_url"), required("official_url"),
    required("human_check_status"), required("follow_up_notes"), required("source_data_version"), *TRACE_FIELDS,
])


def as_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def ratio(percent):
    """3.5(%) → 0.035"""
    return None if percent is None else Decimal(str(percent)) / 100


def percents(table):
    """금리표에서 % 숫자만 모은다. 1.3, {'general': 1.8}, [{'rate': 2.2, ...}] 모양을 받는다."""
    if isinstance(table, dict):
        return list(table.values())
    if isinstance(table, list):
        return [entry["rate"] for entry in table]
    return [table]


def rate_columns(table):
    """금리가 하나면 FIXED, 조건마다 다르면 CONDITIONAL. 어느 조건인지는 benefit_conditions에 있다."""
    values = [ratio(value) for value in percents(table)]
    require(values and all(value is not None for value in values), "금리표가 비어 있습니다.")
    return {"rate_type": "FIXED" if len(set(values)) == 1 else "CONDITIONAL",
            "rate_min": min(values), "rate_max": max(values)}


def products(benefit):
    """혜택 정보를 상품별 금액·금리 칸으로 나눈다. 보증금과 월세를 함께 빌려주는 정책은 상품이 둘이다."""
    if benefit["type"] == "loan_interest_subsidy":
        subsidy, extra = ratio(benefit["subsidy_pct"]), ratio(benefit["max_subsidy_pct"])
        yield "", {
            "loan_purpose": "DEPOSIT", "support_type": "INTEREST_SUBSIDY", "loan_limit_won": benefit["loan_max_krw"],
            "loan_ratio_max": ratio(benefit["loan_max_ratio_pct"]),
            # 은행 변동금리라 숫자 금리가 없다. 산식만 남긴다.
            "rate_type": "VARIABLE", "rate_formula": benefit["loan_rate"],
            "rate_floor": ratio(benefit["min_borrower_rate_pct"]),
            "subsidy_rate_min": subsidy, "subsidy_rate_max": extra,
        }
    elif "deposit_loan_max_krw" in benefit:
        yield "-DEPOSIT", {
            "loan_purpose": "DEPOSIT", "loan_limit_won": benefit["deposit_loan_max_krw"],
            "loan_ratio_max": ratio(benefit["deposit_loan_max_ratio_pct"]),
            **rate_columns(benefit["deposit_loan_rate_pct"]),
        }
        yield "-RENT", {
            "loan_purpose": "MONTHLY_RENT", "loan_limit_won": benefit["rent_loan_max_krw"],
            "monthly_limit_won": benefit["rent_loan_monthly_max_krw"], **rate_columns(benefit["rent_loan_rate_pct"]),
        }
    elif "monthly_max_krw" in benefit:
        yield "", {
            "loan_purpose": "MONTHLY_RENT", "loan_limit_won": benefit["total_max_krw"],
            "monthly_limit_won": benefit["monthly_max_krw"], **rate_columns(benefit["rate_pct"]),
        }
    else:
        yield "", {
            "loan_purpose": "DEPOSIT", "loan_limit_won": benefit["max_krw"],
            # 만 25세 미만 단독세대주처럼 사람에 따라 한도가 다른 상품
            "loan_limit_type": "CONDITIONAL" if "max_krw_under25_single" in benefit else "SINGLE",
            "loan_ratio_max": ratio(benefit["max_ltv_pct"]),
            # 표의 금리는 우대 전 값이고, 우대를 다 받아도 rate_floor 아래로는 내려가지 않는다.
            **rate_columns(benefit["rate_pct_by_annual_income"]), "rate_floor": ratio(benefit["min_rate_pct"]),
        }


def months(benefit, year_key, month_key=None):
    if month_key in benefit:
        return benefit[month_key]
    return benefit[year_key] * 12 if year_key in benefit else None


def loan_rows(policy):
    rule = policy["rule_struct"]
    benefit = rule["benefit"]
    deposits = {condition["max_krw"] for track in rule["tracks"]
                for condition in track.get("housing", []) if condition.get("kind") == "deposit"}
    for suffix, columns in products(benefit):
        product_id = policy["policy_id"] + suffix
        row = {
            **dict.fromkeys(SCHEMA.names),
            "product_id": product_id, "policy_id": policy["policy_id"], "revision": 1,
            "name": policy["policy_name"], "provider_name": policy["provider_name"],
            "region_scope": policy["region_scope"], "support_type": "LOAN", "loan_limit_type": "SINGLE",
            "eligibility_text": policy["raw_eligibility_text"], "benefit_text": policy["raw_benefit_text"],
            "source_corrections": as_json(policy["discrepancies_caught"]),
            "source_conditions": as_json({k: v for k, v in rule.items() if k not in ("benefit", "schema")}),
            "benefit_conditions": as_json(benefit),
            # 유형마다 보증금 상한이 다르면 하나로 줄이지 않고 비운다.
            "deposit_limit_won": min(deposits) if len(deposits) == 1 else None,
            "base_term_months": months(benefit, "term_years", "term_months"),
            "max_term_months": months(benefit, "max_term_years" if "max_term_years" in benefit else "max_total_years"),
            "effective_period_status": "NOT_PROVIDED",
            "recruitment_type": recruitment(policy)["recruitment_type"],
            "application_method_text": policy["raw_application_method"],
            "application_url": url_of(policy, "apply_url_verified", "official_apply_url_3cha", "source_url"),
            "official_url": url_of(policy, "source_url"),
            "human_check_status": policy["human_check_status"],
            "follow_up_notes": as_json(policy["human_check_flags"]),
            "source_data_version": policy["source_data_version"],
            **columns,
            **trace(policy, LOANS, product_id, VERSION, needs_attention(policy), CALCULATION_VERSION),
        }
        require(set(row) == set(SCHEMA.names), f"스키마에 없는 칸이 있습니다: {set(row) - set(SCHEMA.names)}")
        yield row


def build(policies):
    rows = [row for policy in policies for row in loan_rows(policy)]
    return {LOANS: sorted(rows, key=lambda row: row["product_id"])}


def rules(outputs):
    share = (Decimal(0), Decimal(1))
    return {LOANS: dict(
        required=SCHEMA.names, not_null=[field.name for field in SCHEMA if not field.nullable],
        primary_key=("product_id",),
        types={"deposit_limit_won": int, "loan_limit_won": int, "monthly_limit_won": int,
               "rate_min": Decimal, "rate_max": Decimal, "rate_floor": Decimal},
        ranges={**dict.fromkeys(("rate_min", "rate_max", "rate_floor", "subsidy_rate_min", "subsidy_rate_max"),
                                (Decimal(0), Decimal("0.2"))), "loan_ratio_max": share,
                "loan_limit_won": (1, 10**9), "deposit_limit_won": (1, 10**10), "monthly_limit_won": (1, 10**7)},
        allowed={"rate_type": {"FIXED", "CONDITIONAL", "VARIABLE"}, "loan_limit_type": {"SINGLE", "CONDITIONAL"},
                 "loan_purpose": {"DEPOSIT", "MONTHLY_RENT"}, "support_type": {"LOAN", "INTEREST_SUBSIDY"},
                 "recruitment_type": set(RECRUITMENT_TYPES.values()),
                 "human_check_status": {"NOT_FLAGGED", "CONFIRMED", "PLACEMENT_DECIDED"}},
        expected_count=len(outputs[LOANS]))}


SCHEMAS = {LOANS: SCHEMA}
FEATURES = {"DH-033": [LOANS]}
DEFINITIONS = [
    ("rate_min / rate_max", "원본 금리표의 최저·최고 % ÷ 100 (우대 전). 변동금리는 NULL", "대출 금리 범위 안내"),
    ("rate_floor", "우대·지원을 다 받은 뒤의 최저 금리 % ÷ 100", "최저 금리 안내"),
    ("loan_ratio_max", "보증금 대비 대출 한도 % ÷ 100", "대출 가능액 계산의 상한"),
    ("base_term_months / max_term_months", "년 × 12. 원본이 개월이면 그대로", "대출 기간 안내"),
]
