
from dataclasses import dataclass
from typing import Literal

from .context import ContextEntry


DialoguePhase = Literal[
    "FINANCIAL_INPUT",
    "BUDGET_CALCULATION",
    "HOUSING_INPUT",
    "MARKET_COMPARISON",
    "DESIRED_RENT",
    "DESIGN_CONFIRMATION",
]

DialogueAction = Literal[
    "COLLECT",
    "CONFIRM",
    "CALCULATE_LIMITS",
    "COMPARE_MARKET",
    "FINALIZE_DESIGN",
]


@dataclass(frozen=True)
class DialoguePlan:
    """현재 추천 대화에서 필요한 다음 작업."""

    phase: DialoguePhase
    action: DialogueAction
    question_key: str | None = None


FINANCIAL_FIELDS = (
    "monthly_income",
    "monthly_expenses_won",
    "savings_goal_won",
)

HOUSING_FIELDS = (
    "housing.max_deposit",
    "housing.housing_types",
    "location.destination",
    "location.max_commute_minutes",
)

OPTIONAL_FIELDS = (
    "assets",
    "emergency_reserve_won",
    "income_type",
    "age_band",
    "housing.min_deposit",
    "housing.min_area_m2",
    "housing.max_area_m2",
    "location.region_selections",
)


def has_value(
    entries: dict[str, ContextEntry],
    key: str,
) -> bool:
    """실제 입력된 값이 존재하는지 확인한다."""

    entry = entries.get(key)

    if entry is None:
        return False

    if entry["status"] == "DELETED":
        return False

    value = entry["value"]

    # 0원은 유효한 값이며 미입력과 구분한다.
    return (
        value is not None
        and value != []
        and value != {}
        and value != ""
    )


def is_confirmed(
    entries: dict[str, ContextEntry],
    key: str,
) -> bool:
    """사용자가 명시적으로 확인한 값인지 검사한다."""

    return (
        has_value(entries, key)
        and entries[key]["status"] == "CONFIRMED"
    )


def resolve_expense_field(
    entries: dict[str, ContextEntry],
) -> str:
    """생활비 합계와 세부 입력 중 현재 사용 중인 방식을 선택한다."""

    if has_value(entries, "monthly_expenses_won"):
        return "monthly_expenses_won"

    if has_value(entries, "expenses"):
        return "expenses"

    return "monthly_expenses_won"


def plan_field(
    entries: dict[str, ContextEntry],
    key: str,
    phase: DialoguePhase,
) -> DialoguePlan | None:
    """입력 또는 확인이 필요한 개별 조건을 판단한다."""

    if is_confirmed(entries, key):
        return None

    if has_value(entries, key):
        return DialoguePlan(
            phase=phase,
            action="CONFIRM",
            question_key=key,
        )

    return DialoguePlan(
        phase=phase,
        action="COLLECT",
        question_key=key,
    )


def plan_next_step(
    entries: dict[str, ContextEntry],
    *,
    budget_limits_ready: bool = False,
    market_comparison_ready: bool = False,
) -> DialoguePlan:
    """서버가 검증한 상태에 따라 추천 대화의 다음 단계를 결정한다."""

    # 1. 경제 조건 확인
    financial_fields = (
        "monthly_income",
        resolve_expense_field(entries),
        "savings_goal_won",
    )

    for key in financial_fields:
        plan = plan_field(
            entries,
            key,
            "FINANCIAL_INPUT",
        )

        if plan is not None:
            return plan

    # 2. 실제 예산 상한 계산 완료 여부
    if not budget_limits_ready:
        return DialoguePlan(
            phase="BUDGET_CALCULATION",
            action="CALCULATE_LIMITS",
        )

    # 3. 주거 및 통근 필수 조건 확인
    for key in HOUSING_FIELDS:
        plan = plan_field(
            entries,
            key,
            "HOUSING_INPUT",
        )

        if plan is not None:
            return plan

    # 4. 희망 월세 확정 전에 실제 시장 비교 실행
    if not market_comparison_ready:
        return DialoguePlan(
            phase="MARKET_COMPARISON",
            action="COMPARE_MARKET",
        )

    # 5. 사용자 희망 월세 확인
    rent_plan = plan_field(
        entries,
        "housing.rent_limit_won",
        "DESIRED_RENT",
    )

    if rent_plan is not None:
        return rent_plan

    # 6. 최종 계산 및 설계 확정 단계로 연결
    return DialoguePlan(
        phase="DESIGN_CONFIRMATION",
        action="FINALIZE_DESIGN",
    )
