
from dataclasses import dataclass
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select, text
from ...db.v08 import uses_v08
from sqlalchemy.orm import Session

from ...api.errors import ApiError

from ..designs.budget_limit_schemas import (
    BudgetLimitInput,
    BudgetLimitResult,
)

from ..designs.budget_limits import (
    build_budget_limit_input,
)

from ..designs.expenses import (
    prepare_expense_records,
)

from ..designs.models import (
    Design,
    DesignCalculation,
)

from ..designs.repository import find_owned_design

from .context import ContextEntry, context_data

from .dialogue_state import is_confirmed

from .models import ChatSession


@dataclass(frozen=True)
class VerifiedBudget:
    """백엔드가 확인한 가용 예산 계산 근거."""

    design_id: UUID
    design_version: int
    calculation_id: UUID
    calculation_version: int
    result: BudgetLimitResult
    calculation_input: BudgetLimitInput | None = None

    @property
    def is_current_version(self) -> bool:
        """현재 설계 버전의 계산 결과인지 확인한다."""

        return (
            self.design_version
            == self.calculation_version
        )


def confirmed_budget_input(
    entries: dict[str, ContextEntry],
    *,
    initial_cost_won: int | None,
) -> BudgetLimitInput | None:
    """사용자가 확인한 경제 조건만 계산 입력으로 변환한다."""

    required_fields = (
        "monthly_income",
        "savings_goal_won",
    )

    if not all(
        is_confirmed(entries, key)
        for key in required_fields
    ):
        return None

    confirmed_entries = {
        key: entry
        for key, entry in entries.items()
        if is_confirmed(entries, key)
    }

    values = context_data(
        confirmed_entries,
        1,
    ).values

    if (
        values.monthly_expenses_won is None
        and not values.expenses
    ):
        return None

    records, _ = prepare_expense_records(
        values.expenses,
        values.monthly_expenses_won,
    )

    expenses = {
        record["category"]: record["monthly_amount"]
        for record in records
    }

    return build_budget_limit_input(
        monthly_income=values.monthly_income + (values.monthly_support_won or 0),
        savings_goal_won=values.savings_goal_won,
        assets=values.assets + (values.one_time_support_won or 0) if values.assets is not None else None,
        emergency_reserve_won=(
            values.emergency_reserve_won
        ),
        initial_cost_won=initial_cost_won,
        expenses=expenses,
        breakdown_confirmed=bool(values.expenses),
    )


def saved_budget_input(
    draft: Design,
    *,
    initial_cost_won: int | None,
    breakdown_confirmed: bool,
) -> BudgetLimitInput | None:
    """저장된 설계의 경제 조건을 계산 입력으로 변환한다."""

    if draft.monthly_income is None:
        return None

    records = draft.expenses or []

    expenses = {
        record["category"]: record["monthly_amount"]
        for record in records
    }

    if len(expenses) != len(records):
        raise ApiError(
            500,
            "INVALID_BUDGET_SNAPSHOT",
            "저장된 생활비 정보를 확인할 수 없습니다.",
        )

    return build_budget_limit_input(
        monthly_income=draft.monthly_income,
        savings_goal_won=draft.savings_goal_won,
        assets=draft.assets,
        emergency_reserve_won=(
            draft.emergency_reserve_won
        ),
        initial_cost_won=initial_cost_won,
        expenses=expenses,
        breakdown_confirmed=breakdown_confirmed,
    )


def verify_budget_snapshot(
    draft: Design,
    snapshot: DesignCalculation,
    entries: dict[str, ContextEntry],
) -> VerifiedBudget | None:
    """계산 결과가 현재 확인 조건과 일치하는지 검증한다."""

    # 다른 설계 또는 미래 버전의 계산 결과 사용 금지
    if (
        snapshot.design_id != draft.design_id
        or snapshot.draft_version > draft.version
        or snapshot.calculation_id is None
    ):
        return None

    # 최종 비용 계산과 가용 예산 상한 계산을 구분한다.
    if snapshot.input.get("mode") != "LIMITS":
        return None

    try:
        stored_input = BudgetLimitInput.model_validate(
            snapshot.input.get("budget_input")
        )

        result = BudgetLimitResult.model_validate(
            snapshot.calculation
        )

    except ValidationError:
        raise ApiError(
            500,
            "INVALID_BUDGET_SNAPSHOT",
            "저장된 예산 계산 결과를 확인할 수 없습니다.",
        ) from None

    expected_input = confirmed_budget_input(
        entries,
        initial_cost_won=(
            stored_input.initial_cost_won
        ),
    )

    if expected_input is None:
        return None

    draft_input = saved_budget_input(
        draft,
        initial_cost_won=(
            stored_input.initial_cost_won
        ),
        breakdown_confirmed=(
            expected_input.living_expense_source
            == "BREAKDOWN_CONFIRMED"
        ),
    )

    # 챗봇 확인값, 설계 저장값, 계산 당시 입력값 비교
    if (
        expected_input != stored_input
        or draft_input != stored_input
    ):
        return None

    if (
        not result.formula_version.strip()
        or result.formula_version
        != snapshot.formula_version
    ):
        raise ApiError(
            500,
            "INVALID_BUDGET_SNAPSHOT",
            "예산 계산 산식 버전이 일치하지 않습니다.",
        )

    # 0원은 유효한 계산 결과다.
    # null은 가용 월세 상한 미확정 상태다.
    if result.calculated_rent_limit_won is None:
        return None

    return VerifiedBudget(
        design_id=draft.design_id,
        design_version=draft.version,
        calculation_id=snapshot.calculation_id,
        calculation_version=snapshot.draft_version,
        result=result,
        calculation_input=stored_input,
    )


def load_verified_budget(
    db: Session,
    owner_id: UUID,
    chat: ChatSession,
) -> VerifiedBudget | None:
    """회원 소유의 최신 예산 계산 근거를 조회한다."""

    if chat.user_id != owner_id:
        raise ApiError(
            404,
            "CHAT_NOT_FOUND",
            "대화를 찾을 수 없습니다.",
        )

    if chat.design_id is None:
        return None

    if uses_v08(db):
        from ..designs.v08 import _load
        from ..designs.v08_revisions import _draft

        draft = _draft(_load(db, owner_id, chat.design_id))
        row = db.execute(text("""
            SELECT calculation_id,draft_version,formula_version,api_snapshot
              FROM design.design_results WHERE design_id=:id AND draft_version<=:version
                AND api_snapshot->'input'->>'mode'='LIMITS'
             ORDER BY draft_version DESC,created_at DESC,calculation_id DESC LIMIT 1
        """), {"id": draft.design_id, "version": draft.version}).one_or_none()
        if row is None or row.api_snapshot is None:
            return None
        snapshot = DesignCalculation(design_id=draft.design_id, calculation_id=row.calculation_id,
                                     draft_version=row.draft_version, formula_version=row.formula_version,
                                     input=row.api_snapshot["input"], calculation=row.api_snapshot["calculation"])
        return verify_budget_snapshot(draft, snapshot, chat.context_entries)

    draft = find_owned_design(
        db,
        owner_id,
        chat.design_id,
    )

    if draft is None:
        raise ApiError(
            404,
            "DESIGN_NOT_FOUND",
            "연결된 설계를 찾을 수 없습니다.",
        )

    query = (
        select(DesignCalculation)
        .where(
            DesignCalculation.design_id
            == draft.design_id,

            DesignCalculation.draft_version
            <= draft.version,
            DesignCalculation.input["mode"].as_string() == "LIMITS",
        )
        .order_by(
            DesignCalculation.draft_version.desc()
        )
        .limit(1)
    )

    snapshot = db.scalar(query)

    if snapshot is None:
        return None

    return verify_budget_snapshot(
        draft,
        snapshot,
        chat.context_entries,
    )
