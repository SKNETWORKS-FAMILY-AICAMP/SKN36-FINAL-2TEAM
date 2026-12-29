
from pydantic import ValidationError

from ...api.errors import ApiError
from .location import validate_location
from .models import Design, DesignCalculation
from .schemas import Budget, Housing, Location


def validate_revision_conditions(
    draft: Design,
    snapshot: DesignCalculation,
    *,
    missing_expenses: list[str],
) -> None:
    """설계 확정에 필요한 입력값과 계산 조건을 검증한다."""

    try:
        housing = (
            Housing.model_validate(draft.housing)
            if draft.housing is not None
            else None
        )

        location = Location.model_validate(
            draft.location or {}
        )

    except ValidationError as exc:
        raise ApiError(
            422,
            "INCOMPLETE_DESIGN",
            "저장된 주거 및 통근 조건을 확인해 주세요.",
        ) from exc

    missing = [
        name
        for name in (
            "monthly_income",
            "savings_goal_won",
        )
        if getattr(draft, name) is None
    ]

    missing.extend(
        f"expenses.{category}"
        for category in missing_expenses
    )

    if housing is None:
        missing.append("housing")
    elif housing.rent_limit_won is None:
        missing.append("housing.rent_limit_won")

    if location.destination is None:
        missing.append("location.destination")

    if location.max_commute_minutes is None:
        missing.append("location.max_commute_minutes")

    if missing:
        raise ApiError(
            422,
            "INCOMPLETE_DESIGN",
            f"확정에 필요한 입력을 확인해 주세요. "
            f"({', '.join(missing)})",
        )

    # 기존 통근 및 좌표 검증 규칙 재사용
    validate_location(location)

    # 개별 매물 검토 결과를 추천 설계 확정에 사용하지 않는다.
    if (
        snapshot.input.get("target_deposit_won")
        != housing.max_deposit
        or snapshot.input.get("target_monthly_rent_won")
        != housing.rent_limit_won
    ):
        raise ApiError(
            422,
            "FINAL_CONDITIONS_MISMATCH",
            "저장된 희망 주거 조건으로 다시 계산해 주세요.",
        )


def validate_budget_overrun(
    snapshot: DesignCalculation,
    *,
    confirmed: bool,
) -> None:
    """가용 예산 초과 시 사용자 확인 여부를 검증한다."""

    budget = Budget.model_validate(
        snapshot.calculation
    )

    target_rent = snapshot.input["target_monthly_rent_won"]
    target_deposit = snapshot.input["target_deposit_won"]

    exceeded = []

    if target_rent > budget.available_monthly_rent:
        difference = (
            target_rent - budget.available_monthly_rent
        )
        exceeded.append(
            f"월세 {difference:,}원 초과"
        )

    if (
        budget.max_deposit is not None
        and target_deposit > budget.max_deposit
    ):
        difference = (
            target_deposit - budget.max_deposit
        )
        exceeded.append(
            f"보증금 {difference:,}원 초과"
        )

    # 미확인 보증금 상한은 0원으로 간주하지 않는다.
    if exceeded and not confirmed:
        raise ApiError(
            422,
            "BUDGET_CONFIRMATION_REQUIRED",
            f"가용 예산 초과 조건을 확인해 주세요. "
            f"({', '.join(exceeded)})",
        )
