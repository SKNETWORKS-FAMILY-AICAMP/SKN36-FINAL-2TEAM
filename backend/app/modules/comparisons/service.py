from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ..designs import calculations
from ..designs.schemas import Housing, HousingType
from ..recommendations import repository
from ..recommendations.ranking import FIXTURE_WARNING
from ..recommendations.schemas import RecommendationItem, Warning
from ..regions.detail_fixtures import LOCAL_TRADES, PRICE_DATA_VERSION, PRICE_PERIOD
from ..regions.prices import filter_transactions, summarize_prices
from ..regions.schemas import PriceDistribution, PriceFilters
from .schemas import ComparisonRequest, ComparisonResponse, CostComparison


FORMULA_VERSION = "v21-api_design_v3-cost-comparison-v1"


def compare_regions(db: Session, user_id: UUID, body: ComparisonRequest) -> ComparisonResponse:
    if not 1 <= len(body.item_ids) <= 3 or len(set(body.item_ids)) != len(body.item_ids):
        raise _invalid_comparison("비교할 추천 결과를 중복 없이 1~3개 선택해 주세요.")
    revision = repository.owned_revision(db, user_id, body.revision_id)
    if revision is None:
        raise _invalid_comparison("본인의 확정 설계를 선택해 주세요.")
    items = [_comparison_item(db, user_id, revision.revision_id, item_id) for item_id in body.item_ids]
    if len({item.admin_dong_id for item in items}) != len(items):
        raise _invalid_comparison("비교할 동네를 중복 없이 선택해 주세요.")
    if not calculations.HOUSING_LEASE_TIERS or not LOCAL_TRADES:
        raise ApiError(503, "FINANCE_DATA_UNAVAILABLE", "비용 비교 자료를 불러올 수 없습니다.")

    try:
        housing = Housing.model_validate(revision.input.get("housing"))
    except ValidationError:
        raise _invalid_comparison("확정 설계의 주거 조건을 확인해 주세요.") from None
    monthly_expenses = sum(row["monthly_amount"] for row in (revision.input.get("expenses") or [])
                           if row.get("monthly_amount") is not None)
    initial_extras = revision.input.get("other_initial_cost_won") or 0
    results = [
        _sample_costs(item, _sample_prices(item.admin_dong_id, housing), tuple(housing.housing_types),
                      monthly_expenses, initial_extras)
        for item in items
    ]
    return ComparisonResponse(items=results, formula_version=FORMULA_VERSION, data_version=PRICE_DATA_VERSION)


def _comparison_item(db: Session, user_id: UUID, revision_id: UUID, item_id: UUID) -> RecommendationItem:
    job = repository.owned_completed_job_for_item(db, user_id, item_id)
    if job is None:
        raise ApiError(404, "ITEM_NOT_FOUND", "추천 결과를 찾을 수 없습니다.")
    if job.revision_id != revision_id:
        raise _invalid_comparison("같은 확정 설계의 추천 결과를 선택해 주세요.")
    return RecommendationItem.model_validate(job.result["details"][str(item_id)]["item"])


def _sample_prices(dong_id: str, housing: Housing) -> PriceDistribution:
    filters = PriceFilters(housing_types=housing.housing_types, min_area_m2=housing.min_area_m2,
                           max_area_m2=housing.max_area_m2)
    trades, excluded = filter_transactions(LOCAL_TRADES.get(dong_id, ()), filters)
    return summarize_prices(
        trades, PRICE_PERIOD, area_excluded_count=excluded,
        source_available=dong_id in LOCAL_TRADES, sample_scope="ADMIN_DONG",
    )


def _sample_costs(item: RecommendationItem, prices: PriceDistribution, housing_types: tuple[HousingType, ...],
                  monthly_expenses: int, initial_extras: int) -> CostComparison:
    deposit, rent = prices.deposit_median, prices.rent_median
    warnings = [FIXTURE_WARNING]
    if deposit is None or rent is None:
        warnings.append(Warning(code="PRICE_DATA_UNAVAILABLE", message="충분한 시세 표본이 없어 비용을 확인할 수 없습니다.",
                                data_status=prices.data_status))
        return CostComparison(item_id=item.item_id, admin_dong_id=item.admin_dong_id,
                              data_status=prices.data_status, warnings=warnings)
    brokerage = calculations.brokerage_fee(deposit, rent, housing_types)
    monthly = rent + monthly_expenses
    warnings.append(Warning(code="COST_ESTIMATE", message="시세 중앙값과 저장된 지출 기준이며 정책 지원은 반영하지 않았습니다."))
    return CostComparison(item_id=item.item_id, admin_dong_id=item.admin_dong_id, monthly_cost=monthly,
                          annual_cost=monthly * 12, brokerage_fee=brokerage, initial_cost=deposit + brokerage + initial_extras,
                          data_status="ESTIMATED", warnings=warnings)


def _invalid_comparison(message: str) -> ApiError:
    return ApiError(422, "INVALID_COMPARISON", message)
