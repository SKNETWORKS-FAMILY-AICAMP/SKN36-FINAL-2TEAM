
from dataclasses import dataclass
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ...db.v08 import uses_v08
from ..designs.budget_limit_schemas import BudgetLimitResult
from ..designs.models import DesignCalculation
from ..designs.repository import find_owned_design
from .schemas import MarketCompareRequest, MarketScope
from .scope import build_market_scope


@dataclass(frozen=True)
class MarketComparisonContext:
    design_id: UUID
    version: int
    calculation_id: UUID

    calculated_rent_limit_won: int | None
    budget_formula_version: str

    market_scope: MarketScope


def load_comparison_context(
    db: Session,
    owner_id: UUID,
    design_id: UUID,
    body: MarketCompareRequest,
) -> MarketComparisonContext:
    """회원의 최신 LIMITS 계산 결과와 설계 조건을 조회한다."""

    # 설계 소유권 검증
    if uses_v08(db):
        from ..designs.v08 import _load
        from ..designs.v08_revisions import _draft, _latest

        draft = _draft(_load(db, owner_id, design_id))
        current = _latest(db, design_id, body.version) if draft.version == body.version else None
        v08_snapshot = (DesignCalculation(calculation_id=current.calculation_id,
                         input=current.api_snapshot["input"], calculation=current.api_snapshot["calculation"])
                        if current is not None and current.api_snapshot is not None else None)
    else:
        draft = find_owned_design(
            db,
            owner_id,
            design_id,
        )

    if draft is None:
        raise ApiError(
            404,
            "DESIGN_NOT_FOUND",
            "설계를 찾을 수 없습니다.",
        )

    # 최신 설계 버전 검증
    if draft.version != body.version:
        raise ApiError(
            409,
            "VERSION_CONFLICT",
            "최신 설계 버전을 확인해 주세요.",
        )

    snapshot = v08_snapshot if uses_v08(db) else db.get(DesignCalculation, (design_id, body.version))

    # 예산 계산 결과 존재 여부 검증
    if snapshot is None or snapshot.calculation_id is None:
        raise ApiError(
            422,
            "INCOMPLETE_DESIGN",
            "가용 예산 상한을 먼저 계산해 주세요.",
        )

    # 최신 계산 ID 검증
    if snapshot.calculation_id != body.calculation_id:
        raise ApiError(
            409,
            "VERSION_CONFLICT",
            "최신 계산 결과를 확인해 주세요.",
        )

    # FINAL 계산이 아닌 LIMITS 계산만 허용
    if snapshot.input.get("mode") != "LIMITS":
        raise ApiError(
            422,
            "INCOMPLETE_DESIGN",
            "LIMITS 모드로 예산 상한을 계산해 주세요.",
        )

    # LIMITS 계산은 calculation_stale=True로 저장된다.
    # 시장 비교는 설계 확정 이전 단계이므로 허용한다.
    try:
        budget = BudgetLimitResult.model_validate(
            snapshot.calculation
        )

    except ValidationError as exc:
        raise ApiError(
            500,
            "INVALID_BUDGET_SNAPSHOT",
            "저장된 예산 결과를 확인할 수 없습니다.",
        ) from exc

    return MarketComparisonContext(
        design_id=design_id,
        version=body.version,
        calculation_id=body.calculation_id,
        calculated_rent_limit_won=(
            budget.calculated_rent_limit_won
        ),
        budget_formula_version=budget.formula_version,
        market_scope=build_market_scope(draft),
    )
