from datetime import date
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ...db.v08 import uses_v08
from ..designs import calculations
from ..designs.schemas import Housing, HousingType
from ..market_comparison.trade_repository import load_active_release_id, market_period
from ..recommendations import repository
from ..recommendations.ranking import FIXTURE_WARNING
from ..recommendations.schemas import RecommendationItem, Warning
from ..regions.detail_fixtures import LOCAL_TRADES, PRICE_DATA_VERSION, PRICE_PERIOD
from ..regions.prices import PriceSample, filter_transactions, summarize_prices
from ..regions.schemas import PriceDistribution, PriceFilters
from .schemas import ComparisonRequest, ComparisonResponse, CostComparison


FORMULA_VERSION = "v21-api_design_v3-cost-comparison-v1"


def compare_regions(db: Session, user_id: UUID, body: ComparisonRequest) -> ComparisonResponse:
    if not 1 <= len(body.item_ids) <= 3 or len(set(body.item_ids)) != len(body.item_ids):
        raise _invalid_comparison("비교할 추천 결과를 중복 없이 1~3개 선택해 주세요.")
    if uses_v08(db):
        return _compare_v08(db, user_id, body)
    revision = repository.owned_revision(db, user_id, body.revision_id)
    if revision is None:
        raise _invalid_comparison("본인의 확정 설계를 선택해 주세요.")
    items = [_comparison_item(db, user_id, revision.revision_id, item_id) for item_id in body.item_ids]
    if len({item.admin_dong_id for item in items}) != len(items):
        raise _invalid_comparison("비교할 동네를 중복 없이 선택해 주세요.")
    if not calculations.HOUSING_LEASE_TIERS or not LOCAL_TRADES:
        raise ApiError(503, "FINANCE_DATA_UNAVAILABLE", "비용 비교 자료를 불러올 수 없습니다.")

    housing, monthly_expenses, initial_extras = _cost_inputs(revision.input)
    results = [
        _sample_costs(item.item_id, item.admin_dong_id, _sample_prices(item.admin_dong_id, housing),
                      tuple(housing.housing_types), monthly_expenses, initial_extras, [FIXTURE_WARNING])
        for item in items
    ]
    return ComparisonResponse(items=results, formula_version=FORMULA_VERSION, data_version=PRICE_DATA_VERSION)


def _cost_inputs(saved: dict):
    try:
        housing = Housing.model_validate(saved.get("housing"))
    except ValidationError:
        raise _invalid_comparison("확정 설계의 주거 조건을 확인해 주세요.") from None
    expenses = sum(row["monthly_amount"] for row in (saved.get("expenses") or [])
                   if row.get("monthly_amount") is not None)
    return housing, expenses, saved.get("other_initial_cost_won") or 0


def _compare_v08(db: Session, user_id: UUID, body: ComparisonRequest) -> ComparisonResponse:
    revision = db.execute(text("""
        SELECT c.api_snapshot FROM design.design_revisions r JOIN design.designs d USING(design_id)
        JOIN design.design_results c USING(calculation_id)
        WHERE d.user_id=:owner AND r.revision_id=:revision
    """), {"owner": user_id, "revision": body.revision_id}).one_or_none()
    if revision is None:
        raise _invalid_comparison("본인의 확정 설계를 선택해 주세요.")
    found = db.execute(text("""
        SELECT DISTINCT p.item_id,p.dong,r.release_id,r.revision_id
        FROM reco.published p JOIN reco.runs r USING(run_id)
        WHERE p.user_id=:owner AND p.item_id=ANY(CAST(:items AS uuid[]))
    """), {"owner": user_id, "items": body.item_ids}).all()
    by_id = {row.item_id: row for row in found}
    if any(item not in by_id for item in body.item_ids):
        raise ApiError(404, "ITEM_NOT_FOUND", "추천 결과를 찾을 수 없습니다.")
    if any(row.revision_id != body.revision_id for row in found):
        raise _invalid_comparison("같은 확정 설계의 추천 결과를 선택해 주세요.")
    if len({row.dong for row in found}) != len(found):
        raise _invalid_comparison("비교할 동네를 중복 없이 선택해 주세요.")
    if revision.api_snapshot is None or not calculations.HOUSING_LEASE_TIERS:
        raise ApiError(503, "FINANCE_DATA_UNAVAILABLE", "비용 비교 자료를 불러올 수 없습니다.")
    release = load_active_release_id(db)
    if any(row.release_id != release for row in found):
        raise ApiError(503, "FINANCE_DATA_UNAVAILABLE", "추천에 사용한 시세 판본을 불러올 수 없습니다.")
    as_of = db.scalar(text("SELECT rent_reference_date FROM ops.data_releases WHERE release_id=:release"),
                      {"release": release})
    if as_of is None:
        raise ApiError(503, "FINANCE_DATA_UNAVAILABLE", "거래 판본 기준일을 확인할 수 없습니다.")
    period = market_period(as_of)
    if load_active_release_id(db, required_period=period) != release:
        raise ApiError(503, "FINANCE_DATA_UNAVAILABLE", "추천에 사용한 시세 판본을 불러올 수 없습니다.")
    housing, expenses, initial_extras = _cost_inputs(revision.api_snapshot["input"])
    results = [_sample_costs(item, by_id[item].dong, _approved_prices(db, release, by_id[item].dong, housing, period),
                            tuple(housing.housing_types), expenses, initial_extras, []) for item in body.item_ids]
    return ComparisonResponse(items=results, formula_version=FORMULA_VERSION, data_version=f"release:{release}")


def _approved_prices(db: Session, release: int, dong: str, housing: Housing,
                     period: tuple[date, date]) -> PriceDistribution:
    rows = db.execute(text("""
        SELECT housing_code,deposit_won,rent_won,area_m2,rent_type,quality,count(*) AS sample_count
        FROM core.active_trades WHERE release_id=:release AND dong=:dong AND contract_date BETWEEN :start AND :end
        GROUP BY housing_code,deposit_won,rent_won,area_m2,rent_type,quality
    """), {"release": release, "dong": dong, "start": period[0], "end": period[1]}).all()
    samples = tuple(PriceSample(row.housing_code, row.deposit_won, row.rent_won,
                                float(row.area_m2) if row.area_m2 is not None else None,
                                row.sample_count, row.rent_type, row.quality == "ESTIMATED") for row in rows)
    filters = PriceFilters(housing_types=housing.housing_types, min_area_m2=housing.min_area_m2,
                           max_area_m2=housing.max_area_m2)
    trades, excluded = filter_transactions(samples, filters)
    return summarize_prices(trades, period, area_excluded_count=excluded,
                            source_available=bool(samples), sample_scope="ADMIN_DONG")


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


def _sample_costs(item_id: UUID, dong_id: str, prices: PriceDistribution, housing_types: tuple[HousingType, ...],
                  monthly_expenses: int, initial_extras: int, warnings: list[Warning]) -> CostComparison:
    deposit, rent = prices.deposit_median, prices.rent_median
    if deposit is None or rent is None:
        warnings.append(Warning(code="PRICE_DATA_UNAVAILABLE", message="충분한 시세 표본이 없어 비용을 확인할 수 없습니다.",
                                data_status=prices.data_status))
        return CostComparison(item_id=item_id, admin_dong_id=dong_id,
                              data_status=prices.data_status, warnings=warnings)
    brokerage = calculations.brokerage_fee(deposit, rent, housing_types)
    monthly = rent + monthly_expenses
    warnings.append(Warning(code="COST_ESTIMATE", message="시세 중앙값과 저장된 지출 기준이며 정책 지원은 반영하지 않았습니다."))
    return CostComparison(item_id=item_id, admin_dong_id=dong_id, monthly_cost=monthly,
                          annual_cost=monthly * 12, brokerage_fee=brokerage, initial_cost=deposit + brokerage + initial_extras,
                          data_status="ESTIMATED", warnings=warnings)


def _invalid_comparison(message: str) -> ApiError:
    return ApiError(422, "INVALID_COMPARISON", message)
