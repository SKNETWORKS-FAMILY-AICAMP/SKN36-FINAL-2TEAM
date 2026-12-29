
from ...api.errors import ApiError
from .budget_limit_schemas import (
    BudgetLimitInput,
    LivingExpenseSource,
)
from .expenses import DIRECT_TOTAL_CATEGORY


def resolve_monthly_expenses(
    expenses: dict[str, int],
    *,
    breakdown_confirmed: bool = False,
) -> tuple[int | None, LivingExpenseSource | None]:
    """생활비 입력 방식에 따라 확정 합계와 출처를 반환한다."""

    if DIRECT_TOTAL_CATEGORY in expenses:
        if len(expenses) != 1:
            raise ApiError(
                422,
                "INVALID_INPUT",
                "생활비 합계와 세부 지출이 중복되었습니다.",
            )

        return expenses[DIRECT_TOTAL_CATEGORY], "DIRECT"

    # 빈 입력을 실제 0원으로 처리하지 않는다.
    if not expenses:
        return None, None

    # 세부 항목의 합계가 전체 생활비임을 확인한 경우만 사용한다.
    if not breakdown_confirmed:
        return None, None

    return sum(expenses.values()), "BREAKDOWN_CONFIRMED"


def build_budget_limit_input(
    *,
    monthly_income: int | None,
    savings_goal_won: int | None,
    assets: int | None,
    emergency_reserve_won: int | None,
    initial_cost_won: int | None,
    expenses: dict[str, int],
    breakdown_confirmed: bool = False,
) -> BudgetLimitInput:
    """백엔드 설계 데이터를 모델 계산 Tool 입력으로 변환한다."""

    if monthly_income is None:
        raise ApiError(
            422,
            "INCOMPLETE_DESIGN",
            "월 실수령액을 입력해 주세요.",
        )

    monthly_expenses, expense_source = (
        resolve_monthly_expenses(
            expenses,
            breakdown_confirmed=breakdown_confirmed,
        )
    )

    expense_breakdown = {
        f"{category.lower()}_won": amount
        for category, amount in expenses.items()
        if category != DIRECT_TOTAL_CATEGORY
    }

    return BudgetLimitInput(
        monthly_income_won=monthly_income,
        monthly_expenses_won=monthly_expenses,
        monthly_savings_won=savings_goal_won,
        expense_breakdown=expense_breakdown,
        living_expense_source=expense_source,
        assets_won=assets,
        initial_cost_won=initial_cost_won,
        emergency_reserve_won=emergency_reserve_won,
    )
