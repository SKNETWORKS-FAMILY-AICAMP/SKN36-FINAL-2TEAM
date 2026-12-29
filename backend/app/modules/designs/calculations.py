from dataclasses import dataclass

from .schemas import HousingType


FORMULA_VERSION = "v21-budget-3"
DATA_VERSION = "seoul-brokerage-2021-12-30"
BROKERAGE_SOURCE = "https://land.seoul.go.kr/land/broker/brokerageCommission.do"

# Exclusive upper bounds, rates per thousand, and maximum fees in won.
HOUSING_LEASE_TIERS = (
    (50_000_000, 5, 200_000),
    (100_000_000, 4, 300_000),
    (600_000_000, 3, None),
    (1_200_000_000, 4, None),
    (1_500_000_000, 5, None),
    (None, 6, None),
)


@dataclass(frozen=True)
class BudgetInputs:
    assets: int | None
    monthly_income: int
    monthly_expenses: int
    savings_goal: int
    reserve: int | None
    deposit: int
    rent: int
    housing_types: tuple[HousingType, ...]
    other_initial_cost: int
    pre_move_monthly_savings: int | None


@dataclass(frozen=True)
class BudgetAmounts:
    monthly_balance: int
    max_deposit: int | None
    brokerage_fee: int
    initial_cost: int
    shortfall: int | None
    preparation_months: int | None



def calculate_budget(inputs: BudgetInputs) -> BudgetAmounts:
    monthly_balance = (
        inputs.monthly_income
        - inputs.monthly_expenses
        - inputs.savings_goal
    )

    fee = brokerage_fee(
        inputs.deposit,
        inputs.rent,
        inputs.housing_types,
    )

    initial_cost = (
        inputs.deposit
        + fee
        + inputs.other_initial_cost
    )

    # 자산 또는 비상금이 없으면 자금 관련 결과는 미확인 처리한다.
    max_deposit = None
    shortfall = None
    months = None

    if inputs.assets is not None and inputs.reserve is not None:
        available_cash = (
            inputs.assets
            - inputs.reserve
            - inputs.other_initial_cost
        )

        max_deposit = max_affordable_deposit(
            available_cash,
            inputs.rent,
            inputs.housing_types,
        )

        shortfall = max(
            0,
            initial_cost + inputs.reserve - inputs.assets,
        )

        months = preparation_months(
            shortfall,
            inputs.pre_move_monthly_savings,
        )

    return BudgetAmounts(
        monthly_balance=monthly_balance,
        max_deposit=max_deposit,
        brokerage_fee=fee,
        initial_cost=initial_cost,
        shortfall=shortfall,
        preparation_months=months,
    )


def preparation_months(shortfall: int, monthly_savings: int | None) -> int | None:
    if monthly_savings is None:
        return None
    if shortfall == 0:
        return 0
    if not monthly_savings:
        return None
    return (shortfall + monthly_savings - 1) // monthly_savings


def brokerage_fee(deposit: int, rent: int, housing_types: tuple[HousingType, ...]) -> int:
    amount = deposit + rent * 100
    if amount < 50_000_000:
        amount = deposit + rent * 70

    # For an unverified officetel, use the higher rate until the qualifying facilities are known.
    if "OFFICETEL" in housing_types:
        return amount * 9 // 1000
    for upper, rate, cap in HOUSING_LEASE_TIERS:
        if upper is None or amount < upper:
            fee = amount * rate // 1000
            return min(fee, cap) if cap is not None else fee
    raise RuntimeError("Housing lease tiers must have an open final band")


def max_affordable_deposit(cash: int, rent: int, housing_types: tuple[HousingType, ...]) -> int:
    if cash <= 0:
        return 0

    # A lower rate at a tier boundary can lower the total. Search each monotonic interval separately.
    points = _deposit_search_boundaries(cash, rent)
    for start, end in reversed(list(zip(points, points[1:]))):
        low, high = start, end - 1
        if low + brokerage_fee(low, rent, housing_types) > cash:
            continue
        while low < high:
            mid = (low + high + 1) // 2
            if mid + brokerage_fee(mid, rent, housing_types) <= cash:
                low = mid
            else:
                high = mid - 1
        return low
    return 0


def _deposit_search_boundaries(cash: int, rent: int) -> list[int]:
    boundaries = {0, cash + 1, 50_000_000 - rent * 100}
    for upper, _, _ in HOUSING_LEASE_TIERS:
        if upper is not None:
            boundaries.update((upper - rent * 70, upper - rent * 100))
    return sorted(point for point in boundaries if 0 <= point <= cash + 1)
