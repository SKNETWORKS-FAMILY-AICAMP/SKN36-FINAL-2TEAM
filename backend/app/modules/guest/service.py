from ...api.errors import ApiError
from ..designs import calculations
from ..designs.schemas import Housing, HousingWithRent, Location
from ..designs.expenses import prepare_expense_records

from ..designs.service import (
    calculate_budget_preview,
    normalize_design_housing,
    normalize_design_location,
    validated_expense_total,
)
from ..designs.weights import normalize_weights
from ..recommendations.ranking import FIXTURE_WARNING, CandidateEvaluation, evaluate_candidates, selected_candidates
from ..recommendations.schemas import Scope
from ..regions.fixtures import DISTRICTS
from .schemas import GuestCalculationResult, GuestDraft, GuestRecommendation, GuestRecommendationResult, GuestRegion, GuestRegionList


DISTRICT_NAMES = {code: name for code, name, _ in DISTRICTS}



def calculate(draft: GuestDraft) -> GuestCalculationResult:

    if not calculations.HOUSING_LEASE_TIERS:
        raise ApiError(
            503,
            "FINANCE_DATA_UNAVAILABLE",
            "예산 계산 자료를 불러올 수 없습니다.",
        )

    try:
        records, _ = prepare_expense_records(
            expenses=draft.expenses,
            monthly_expenses_won=draft.monthly_expenses_won,
        )

        if (
            draft.housing is not None
            and draft.housing.rent_limit_won is not None
        ):
            draft = draft.model_copy(
                update={
                    "housing": _normalized_housing(draft.housing)
                }
            )

    except ApiError as error:
        raise ApiError(
            422,
            "INVALID_INPUT",
            error.message,
        ) from None

    expenses = {
        row["category"]: row["monthly_amount"]
        for row in records
    }

    _, budget = calculate_budget_preview(
        draft,
        draft,
        expenses,
    )

    return GuestCalculationResult(
        calculation=budget,
        formula_version=calculations.FORMULA_VERSION,
        data_version=calculations.DATA_VERSION,
    )


def recommend(body: GuestRecommendation) -> GuestRecommendationResult:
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
    evaluation = evaluate_candidates(housing, weights, location.max_commute_minutes)
    return _public_results(evaluation, location)


def _normalized_housing(housing: Housing) -> HousingWithRent:
    return normalize_design_housing(HousingWithRent.model_validate(housing.model_dump()))


def _public_results(evaluation: CandidateEvaluation, location: Location) -> GuestRecommendationResult:
    ranked = list(enumerate(evaluation.ranked, start=1))
    chosen = selected_candidates(location.model_dump(mode="json"))
    preferred = [(rank, row) for rank, row in ranked if row.candidate.code in chosen]
    scope: Scope = "SELECTED" if preferred else "SEOUL"
    items = [
        GuestRegion(admin_dong_id=row.candidate.code, dong_name=row.candidate.name,
                    district_name=DISTRICT_NAMES[row.candidate.code[:5]], total_rank=rank, score=round(row.score, 2))
        for rank, row in (preferred or ranked)[:3]
    ]
    return GuestRecommendationResult(lists=[GuestRegionList(region_scope=scope, items=items)], warnings=[FIXTURE_WARNING])
