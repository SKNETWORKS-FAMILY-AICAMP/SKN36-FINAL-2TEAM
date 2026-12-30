from uuid import uuid4

from ...api.errors import ApiError
from ..designs import calculations
from ..designs.budget_limit_provider import BudgetLimitProvider, request_budget_limits
from ..designs.budget_limit_schemas import BudgetLimitInput, BudgetLimitResult
from ..designs.budget_limits import build_budget_limit_input
from ..designs.expenses import prepare_expense_records
from ..designs.schemas import MAX_WON, Housing, HousingWithRent, Location
from ..designs.service import normalize_design_housing, normalize_design_location
from ..designs.weights import normalize_weights
from ..recommendations.data_contract import RecommendationDataRequest
from ..recommendations.data_executor import DevelopmentRecommendationExecutor
from ..recommendations.schemas import Warning
from ..regions.service import SEOUL_DISTRICT_NAMES
from .schemas import (
    GuestBudget, GuestBudgetInput, GuestCalculationResult, GuestHousingLimits,
    GuestRecommendation, GuestRecommendationResult, GuestRegion, GuestRegionList,
)


def calculate(draft: GuestBudgetInput, provider: BudgetLimitProvider | None) -> GuestCalculationResult:
    housing = draft.housing
    deposit = housing.max_deposit if housing is not None else None
    rent = housing.rent_limit_won if housing is not None else None
    if housing is not None and deposit is not None and housing.min_deposit is not None and housing.min_deposit > deposit:
        raise ApiError(422, "INVALID_INPUT", "보증금 범위를 확인해 주세요.")
    if (draft.target_deposit_won is None) != (draft.target_monthly_rent_won is None):
        raise ApiError(422, "INVALID_INPUT", "검토할 보증금과 월세를 함께 입력해 주세요.")
    if draft.target_deposit_won is not None:
        deposit = draft.target_deposit_won
        rent = draft.target_monthly_rent_won

    records, _ = prepare_expense_records(draft.expenses or [], draft.monthly_expenses_total_won)
    payload = build_budget_limit_input(
        monthly_income=draft.monthly_income,
        savings_goal_won=draft.savings_goal_won,
        assets=draft.assets,
        emergency_reserve_won=draft.emergency_reserve_won,
        initial_cost_won=draft.other_initial_cost_won,
        expenses={row["category"]: row["monthly_amount"] for row in records},
        breakdown_confirmed=draft.breakdown_confirmed,
    )

    initial_cost = _initial_funding_required(deposit, payload.initial_cost_won)

    if provider is None:
        raise ApiError(
            503,
            "BUDGET_PROVIDER_UNAVAILABLE",
            "예산 계산 서비스가 준비되지 않았습니다.",
        )
    limits = request_budget_limits(provider, payload)
    _validate_guest_limits(payload, limits)

    monthly_remaining = None
    if rent is not None and payload.monthly_expenses_won is not None:
        monthly_remaining = draft.monthly_income - payload.monthly_expenses_won - rent
    after_savings = None
    if rent is not None and limits.raw_monthly_surplus_won is not None:
        after_savings = limits.raw_monthly_surplus_won - rent

    warnings = []
    if limits.calculated_rent_limit_won is None:
        warnings.append("월 생활비와 매달 저축할 금액을 확인하면 낼 수 있는 월세를 계산할 수 있습니다.")
    elif rent is not None and rent > limits.calculated_rent_limit_won:
        warnings.append("희망 월세가 월 소득과 지출을 기준으로 계산한 상한보다 높습니다.")

    brokerage_fee = None
    if deposit is not None and rent is not None and housing is not None and housing.housing_types:
        brokerage_fee = calculations.brokerage_fee(deposit, rent, tuple(housing.housing_types))
        warnings.append("중개보수는 서울 요율표에 따른 추정치이며 초기 필요 자금과 별도로 표시합니다.")

    shortfall, months = _funding_shortfall_and_months(initial_cost, payload, draft.pre_move_monthly_savings_won)

    housing_limits = None
    if housing is not None:
        housing_limits = GuestHousingLimits(max_deposit=housing.max_deposit, rent_limit_won=housing.rent_limit_won)

    return GuestCalculationResult(
        calculation=GuestBudget(
            calculated_rent_limit_won=limits.calculated_rent_limit_won,
            calculated_deposit_limit_won=limits.calculated_deposit_limit_won,
            raw_monthly_surplus_won=limits.raw_monthly_surplus_won,
            effective_monthly_living_expenses_won=limits.effective_monthly_living_expenses_won,
            living_expense_source=limits.living_expense_source,
            monthly_shortfall_won=limits.monthly_shortfall_won,
            initial_cost=initial_cost,
            brokerage_fee=brokerage_fee,
            shortfall_won=shortfall,
            preparation_months=months,
            monthly_remaining=monthly_remaining,
            monthly_remaining_after_savings=after_savings,
            data_status="MISSING_DATA" if limits.calculated_rent_limit_won is None else "AVAILABLE",
            warnings=warnings,
        ),
        housing=housing_limits,
        formula_version=limits.formula_version,
        data_version="NO_EXTERNAL_DATA" if brokerage_fee is None else calculations.DATA_VERSION,
    )


def _initial_funding_required(deposit: int | None, additional_cost: int | None) -> int | None:
    if deposit is None or additional_cost is None:
        return None
    total = deposit + additional_cost
    if total > MAX_WON:
        raise ApiError(422, "INVALID_INPUT", "초기 필요 자금이 지원 가능한 금액 범위를 초과했습니다.")
    return total


def _funding_shortfall_and_months(
    initial_cost: int | None, payload: BudgetLimitInput, pre_move_savings: int | None,
) -> tuple[int | None, int | None]:
    if initial_cost is None or payload.emergency_reserve_won is None or payload.assets_won is None:
        return None, None
    shortfall = max(0, initial_cost + payload.emergency_reserve_won - payload.assets_won)
    if shortfall > MAX_WON:
        raise ApiError(422, "INVALID_INPUT", "초기 자금 부족액이 지원 가능한 금액 범위를 초과했습니다.")
    savings = payload.monthly_savings_won if pre_move_savings is None else pre_move_savings
    months = 0 if shortfall == 0 else calculations.preparation_months(shortfall, savings)
    return shortfall, months


def _validate_guest_limits(payload: BudgetLimitInput, result: BudgetLimitResult) -> None:
    surplus = None
    if payload.monthly_expenses_won is not None and payload.monthly_savings_won is not None:
        surplus = payload.monthly_income_won - payload.monthly_expenses_won - payload.monthly_savings_won

    deposit_limit = None
    if payload.assets_won is not None and payload.initial_cost_won is not None and payload.emergency_reserve_won is not None:
        deposit_limit = max(0, payload.assets_won - payload.initial_cost_won - payload.emergency_reserve_won)

    if (
        result.raw_monthly_surplus_won != surplus
        or result.calculated_rent_limit_won != (None if surplus is None else max(0, surplus))
        or result.monthly_shortfall_won != (None if surplus is None else max(0, -surplus))
        or result.calculated_deposit_limit_won != deposit_limit
        or result.effective_monthly_living_expenses_won != payload.monthly_expenses_won
        or result.living_expense_source != payload.living_expense_source
        or not result.formula_version.strip()
    ):
        raise ApiError(502, "INVALID_BUDGET_RESPONSE", "예산 계산 결과를 확인할 수 없습니다.")


def recommend(
    body: GuestRecommendation, executor: DevelopmentRecommendationExecutor | None,
) -> GuestRecommendationResult:
    housing, location = body.input.housing, body.input.location
    if housing is None or housing.rent_limit_won is None:
        raise ApiError(422, "INVALID_INPUT", "추천에 필요한 주거 조건과 월세 상한을 입력해 주세요.")
    if location is None or location.destination is None or location.max_commute_minutes is None:
        raise ApiError(422, "INVALID_INPUT", "통근 목적지 좌표와 통근시간 상한을 입력해 주세요.")
    try:
        housing = _normalized_housing(housing)
        location = normalize_design_location(location)
        weights = normalize_weights(body.weights)
    except ApiError as error:
        raise ApiError(422, "INVALID_INPUT", error.message) from None
    if executor is None:
        raise ApiError(503, "RECOMMENDATION_DATA_UNAVAILABLE", "실제 추천에 필요한 데이터와 평가 서비스가 준비되지 않았습니다.")
    provider = executor.housing_provider
    request = RecommendationDataRequest(
        housing=housing, data_version=provider.binding.data_version,
        period_start=provider.period_start, period_end=provider.period_end,
    )
    try:
        ranking, _, _, selected = executor.rank_request(uuid4(), request, location, weights, mode="LIVE")
    except (ValueError, OSError):
        raise ApiError(503, "RECOMMENDATION_DATA_UNAVAILABLE", "추천 데이터나 공간 평가 결과를 확인할 수 없습니다.") from None

    ranked = list(enumerate(ranking.default_list, 1))
    preferred = [(rank, row) for rank, row in ranked if row.candidate.admin_dong_id in selected]
    items = [
        GuestRegion(admin_dong_id=row.candidate.admin_dong_id, dong_name=row.candidate.dong_name,
                    district_name=SEOUL_DISTRICT_NAMES[row.candidate.admin_dong_id[:5]],
                    total_rank=rank, score=round(float(row.total_score), 2))
        for rank, row in (preferred or ranked)[:3]
    ]
    warnings = []
    if ranking.commute_unknown_count:
        warnings.append(Warning(code="COMMUTE_UNKNOWN", message="통근시간을 확인하지 못한 후보가 있습니다.",
                                data_status="ROUTE_UNAVAILABLE"))
    if any(row.exclusion_reason == "MISSING_COMPONENT" for row in ranking.unscored):
        warnings.append(Warning(code="SCORE_UNKNOWN", message="필수 점수를 확인하지 못한 후보가 있습니다.",
                                data_status="MISSING_DATA"))
    status = "OK" if items else ("COMMUTE_UNKNOWN" if ranking.commute_unknown_count else "NO_RESULTS")
    return GuestRecommendationResult(
        lists=[GuestRegionList(region_scope="SELECTED" if preferred else "SEOUL", items=items)],
        warnings=warnings, result_status=status,
    )


def _normalized_housing(housing: Housing) -> HousingWithRent:
    return normalize_design_housing(HousingWithRent.model_validate(housing.model_dump()))
