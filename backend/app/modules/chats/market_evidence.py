
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from sqlalchemy.orm import Session

from ...api.errors import ApiError

from ..market_comparison.commute_provider import (
    CommuteProvider,
)

from ..market_comparison.repository import (
    MarketComparisonContext,
    load_comparison_context,
)

from ..market_comparison.schemas import (
    MarketCompareRequest,
    MarketCompareResponse,
    MarketCoordinate,
    MarketScope,
)

from ..market_comparison.service import (
    compare_member_budget,
)

from ..market_comparison.trade_repository import (
    load_active_release_id,
    market_period,
)

from .budget_evidence import VerifiedBudget
from .context import ContextEntry, context_data
from .dialogue_state import HOUSING_FIELDS, is_confirmed
from ..market_comparison.schemas import MarketCompareResult

from .model_contract import ModelMarketContext

@dataclass(frozen=True)
class VerifiedMarket:
    """백엔드가 직접 조회한 시장 비교 근거."""

    context: MarketComparisonContext
    result: MarketCompareResponse

    @property
    def is_ready(self) -> bool:
        return (
            self.result.status == "OK"
            and self.result.scope_status == "COMPLETE"
            and self.result.comparison_status is not None
            and self.result.monthly_rent_q2_won is not None
            and self.result.sample_count > 0
        )


def confirmed_market_scope(
    entries: dict[str, ContextEntry],
) -> MarketScope | None:
    """사용자가 확인한 시장 비교 조건만 추출한다."""

    if not all(
        is_confirmed(entries, key)
        for key in HOUSING_FIELDS
    ):
        return None

    confirmed = {
        key: entry
        for key, entry in entries.items()
        if is_confirmed(entries, key)
    }

    values = context_data(
        confirmed,
        1,
    ).values

    housing = values.housing
    location = values.location

    if (
        housing is None
        or location is None
        or housing.max_deposit is None
        or not housing.housing_types
        or location.destination is None
        or location.max_commute_minutes is None
    ):
        return None

    return MarketScope(
        housing_types=sorted(
            set(housing.housing_types)
        ),

        max_deposit_won=housing.max_deposit,

        min_area_m2=housing.min_area_m2,
        max_area_m2=housing.max_area_m2,

        destination=MarketCoordinate(
            lat=location.destination.latitude,
            lon=location.destination.longitude,
        ),

        max_commute_minutes=(
            location.max_commute_minutes
        ),
    )


def scopes_match(
    first: MarketScope,
    second: MarketScope,
) -> bool:
    """주택 유형의 입력 순서와 관계없이 조건을 비교한다."""

    return (
        set(first.housing_types)
        == set(second.housing_types)

        and first.model_dump(
            exclude={"housing_types"}
        )
        == second.model_dump(
            exclude={"housing_types"}
        )
    )


def load_verified_market(
    db: Session,
    owner_id: UUID,
    budget: VerifiedBudget | None,
    scope: MarketScope | None,
    *,
    provider: CommuteProvider | None,
    min_sample_count: int | None,
    as_of_date: date,
    include_quartiles: bool = False,
) -> VerifiedMarket | None:
    """현재 확인 조건에 일치하는 시장 비교를 수행한다."""

    if (
        budget is None
        or not budget.is_current_version
        or scope is None
    ):
        return None

    # 아직 설정되지 않은 실제 데이터 정책은 적용하지 않는다.
    if (
        provider is None
        or type(min_sample_count) is not int
        or min_sample_count < 1
    ):
        return None

    body = MarketCompareRequest(
        version=budget.design_version,
        calculation_id=budget.calculation_id,
    )

    try:
        context = load_comparison_context(
            db,
            owner_id,
            budget.design_id,
            body,
        )

    except ApiError as exc:
        if exc.status == 422:
            return None

        raise

    if not scopes_match(
        context.market_scope,
        scope,
    ):
        return None

    if (
        context.calculated_rent_limit_won
        != budget.result.calculated_rent_limit_won
    ):
        return None

    if (
        context.budget_formula_version
        != budget.result.formula_version
    ):
        return None

    # 기존 #161의 거래 조회 및 통근·Q2 계산을 재사용한다.
    result = compare_member_budget(
        db,
        owner_id,
        budget.design_id,
        body,
        provider=provider,
        min_sample_count=min_sample_count,
        as_of_date=as_of_date,
        **({"include_quartiles": True} if include_quartiles else {}),
    )

    if (
        result.design_id != budget.design_id
        or result.version != budget.design_version
        or result.calculation_id != budget.calculation_id
        or result.comparison_rent_won
        != context.calculated_rent_limit_won
        or (result.period_start, result.period_end)
        != market_period(as_of_date)
    ):
        raise ApiError(
            502,
            "INVALID_MARKET_RESPONSE",
            "시장 비교 결과의 정합성을 확인할 수 없습니다.",
        )

    return VerifiedMarket(
        context=context,
        result=result,
    )


def verify_market_is_current(
    db: Session,
    owner_id: UUID,
    evidence: VerifiedMarket,
    *,
    as_of_date: date,
) -> None:
    """모델 응답 대기 중 시장 비교 근거가 변경됐는지 확인한다."""

    result = evidence.result

    body = MarketCompareRequest(
        version=result.version,
        calculation_id=result.calculation_id,
    )

    latest = load_comparison_context(
        db,
        owner_id,
        result.design_id,
        body,
    )

    if latest != evidence.context:
        raise ApiError(
            409,
            "CONTEXT_CONFLICT",
            "시장 비교 조건이 변경되었습니다.",
        )

    period = market_period(as_of_date)

    release_id = load_active_release_id(
        db,
        required_period=period,
    )

    if (
        result.data_version != f"release:{release_id}"
        or (result.period_start, result.period_end)
        != period
    ):
        raise ApiError(
            409,
            "MARKET_RELEASE_CHANGED",
            "시장 데이터가 갱신되었습니다. 다시 조회해 주세요.",
        )

def build_model_market_context(
    evidence: VerifiedMarket,
) -> ModelMarketContext:
    """검증된 시장 비교 결과를 모델 전달 형식으로 변환한다."""

    result = evidence.result

    data = MarketCompareResult.model_validate(
        result.model_dump(
            exclude={
                "design_id",
                "version",
                "calculation_id",
                "status",
                "warnings",
            }
        )
    )

    return ModelMarketContext(
        status=result.status,
        data=data,
        warning_codes=[
            warning.code
            for warning in result.warnings
        ],
    )
