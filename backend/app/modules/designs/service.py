from datetime import UTC, datetime
from uuid import UUID, uuid4

import jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ..account.models import User, UserProfile
from ..account.schemas import ProfileFields
from ..account.service import public_age_bands, public_profile, update_stored_age_band
from .calculations import BROKERAGE_SOURCE, DATA_VERSION, FORMULA_VERSION, BudgetAmounts, BudgetInputs, calculate_budget
from .location import validate_location
from .models import Design, DesignCalculation, DesignRevision
from .repository import find_owned_design, find_revision_for_calculation, list_design_revisions, list_owned_designs
from .schemas import (
    MAX_WON, Budget, BudgetDraft, BudgetOptions, CalculateDesign, CalculationResponse, ConfirmDesignRevision, DesignCreate, DesignData,
    DesignDetail, DesignList, DesignListItem, DesignPatch, DesignRevisionData, DesignRevisionList, Expense,
    ExpenseCategory, ExpensesResponse, ExpensesUpdate, Housing, HousingResponse, HousingUpdate,
    Location, LocationResponse, LocationUpdate, MissingExpensesResponse,
)
from .expenses import (
    DIRECT_TOTAL_CATEGORY,
    get_direct_expense_total,
    prepare_expense_records,
    validated_expense_total,
)
from .budget_limits import build_budget_limit_input
from .budget_limit_provider import (
    BudgetLimitProvider,
    request_budget_limits,
)
from .budget_limit_schemas import (
    BudgetLimitCalculationResponse,
)
from .revision_validation import (
    validate_budget_overrun,
    validate_revision_conditions,
)

CURSOR_AUDIENCE = "escape-home-design-list"
REVISION_CURSOR_AUDIENCE = "escape-home-design-revision-list"
REQUIRED_EXPENSES: tuple[ExpenseCategory, ...] = (
    "FOOD", "TRANSPORT", "TELECOM",
)
EXPENSE_LABELS: dict[ExpenseCategory, str] = {
    "FOOD": "식비", "TRANSPORT": "교통비", "TELECOM": "통신비", "INSURANCE": "보험료",
    "UTILITIES": "공과금", "MANAGEMENT_FEE": "관리비", "HOUSEHOLD_GOODS": "생활용품",
    "LEISURE": "여가", "EDUCATION": "교육", "ETC": "기타",
}


def create_design(db: Session, owner_id: UUID, body: DesignCreate) -> DesignData:
    _validate_amounts(body.assets, body.monthly_income)
    _lock_active_owner(db, owner_id)
    if "profile" in body.model_fields_set:
        profile = _merge_profile(None, body.profile)
    else:
        profile = public_profile(db.get(UserProfile, owner_id)).model_dump(exclude_none=True) or None
    now = datetime.now(UTC)
    draft = Design(user_id=owner_id, profile=profile, created_at=now, updated_at=now,
                   **body.model_dump(exclude={"profile"}))
    db.add(draft)
    db.flush()
    result = DesignData.model_validate(draft)
    db.commit()
    return result



def get_design(
    db: Session,
    owner_id: UUID,
    design_id: UUID,
) -> DesignDetail:
    design = _owned_design(db, owner_id, design_id)

    conditions = {
        name: value
        for name, value in (
            ("location", design.location),
            ("housing", design.housing),
        )
        if value is not None
    }

    revision = (
        db.get(DesignRevision, design.active_revision_id)
        if design.active_revision_id
        else None
    )

    # 합계 입력과 세부 입력을 구분하여 응답
    direct_total = get_direct_expense_total(design.expenses)

    expense_records = design.expenses

    if direct_total is not None:
        expense_records = []
        conditions["monthly_expenses_won"] = direct_total

    return DesignDetail(
        design=DesignData.model_validate(design),
        expenses=expense_records,
        active_revision=(
            DesignRevisionData.model_validate(revision)
            if revision
            else None
        ),
        **conditions,
    )



def update_design(db: Session, owner_id: UUID, design_id: UUID, body: DesignPatch) -> DesignData:
    draft = _lock_draft(db, owner_id, design_id, body.version)
    _validate_amounts(body.assets, body.monthly_income, body.emergency_reserve_won, body.savings_goal_won)
    changes = body.model_dump(exclude_unset=True, exclude={"version", "profile"})
    if "profile" in body.model_fields_set:
        changes["profile"] = _merge_profile(draft.profile, body.profile)
    _apply_changes(draft, changes)
    result = DesignData.model_validate(draft)
    db.commit()
    return result




def replace_expenses(
    db: Session,
    owner_id: UUID,
    design_id: UUID,
    body: ExpensesUpdate,
) -> ExpensesResponse:
    draft = _lock_draft(
        db, owner_id, design_id, body.version
    )

    # 입력 방식 검증 및 저장 데이터 생성
    records, total_won = prepare_expense_records(
        expenses=body.expenses,
        monthly_expenses_won=body.monthly_expenses_won,
    )

    _apply_changes(
        draft,
        {"expenses": records},
    )

    result = ExpensesResponse(
        expenses=body.expenses or [],
        total_won=total_won,
        version=draft.version,
        monthly_expenses_won=body.monthly_expenses_won,
    )

    db.commit()

    return result



def set_location(db: Session, owner_id: UUID, design_id: UUID, body: LocationUpdate) -> LocationResponse:
    draft = _lock_draft(db, owner_id, design_id, body.version)
    location = normalize_design_location(body.location)
    _apply_changes(draft, {"location": location.model_dump(exclude_none=True)})
    result = LocationResponse(location=location, version=draft.version)
    db.commit()
    return result


def set_housing(db: Session, owner_id: UUID, design_id: UUID, body: HousingUpdate) -> HousingResponse:
    draft = _lock_draft(db, owner_id, design_id, body.version)
    housing = normalize_design_housing(body.housing)
    _apply_changes(draft, {"housing": housing.model_dump(exclude_none=True)})
    result = HousingResponse(housing=housing, version=draft.version)
    db.commit()
    return result


def check_missing_expenses(db: Session, owner_id: UUID, design_id: UUID) -> MissingExpensesResponse:
    design = _owned_design(db, owner_id, design_id)
    missing = _missing_expenses(_recorded_expenses(design))
    return MissingExpensesResponse(missing_categories=missing, is_complete=not missing)



def calculate_design(
    db: Session,
    owner_id: UUID,
    design_id: UUID,
    body: CalculateDesign,
    *,
    provider: BudgetLimitProvider | None = None,
) -> CalculationResponse | BudgetLimitCalculationResponse:
    draft = _lock_draft(
        db, owner_id, design_id, body.version
    )

    # 시장 시세 비교 전 가용 예산 계산
    if body.mode == "LIMITS":
        return calculate_design_limits(
            db, draft, body, provider
        )

    # 기존 최종 주거 비용 계산
    expenses = _recorded_expenses(draft)

    inputs, budget = calculate_budget_preview(
        draft, body, expenses
    )

    calculation_id = _save_calculation(
        db, draft, inputs, body, budget
    )

    db.commit()

    return CalculationResponse(
        calculation_id=calculation_id,
        calculation=budget,
        data_version=DATA_VERSION,
        formula_version=FORMULA_VERSION,
    )


def calculate_design_limits(
    db: Session,
    draft: Design,
    body: CalculateDesign,
    provider: BudgetLimitProvider | None,
) -> BudgetLimitCalculationResponse:
    """희망 월세 확정 전 가용 예산을 계산한다."""

    payload, result = calculate_limits_preview(draft, body, provider)
    data_version = "NO_EXTERNAL_DATA"
    snapshot_input = {"mode": "LIMITS", "budget_input": payload.model_dump(mode="json")}
    calculation_id = _store_calculation(
        db=db, draft=draft, snapshot_input=snapshot_input,
        calculation=result.model_dump(mode="json"), data_version=data_version, formula_version=result.formula_version,
    )
    draft.calculation_stale = True
    db.commit()
    return BudgetLimitCalculationResponse(calculation_id=calculation_id, calculation=result,
                                          data_version=data_version, formula_version=result.formula_version)


def calculate_limits_preview(draft: Design, body: CalculateDesign, provider: BudgetLimitProvider | None):

    # 최종 매물 검토용 옵션은 상한 계산에서 사용하지 않는다.
    if any(
        value is not None
        for value in (
            body.target_deposit_won,
            body.target_monthly_rent_won,
            body.pre_move_monthly_savings_won,
        )
    ):
        raise ApiError(
            422,
            "INVALID_INPUT",
            "상한 계산에는 최종 매물 조건을 입력할 수 없습니다.",
        )

    payload = build_budget_limit_input(
        monthly_income=draft.monthly_income,
        savings_goal_won=draft.savings_goal_won,
        assets=draft.assets,
        emergency_reserve_won=draft.emergency_reserve_won,
        initial_cost_won=body.other_initial_cost_won,
        expenses=_recorded_expenses(draft),
        breakdown_confirmed=body.breakdown_confirmed,
    )

    if provider is None:
        raise ApiError(
            503,
            "BUDGET_PROVIDER_UNAVAILABLE",
            "예산 계산 서비스가 준비되지 않았습니다.",
        )

    return payload, request_budget_limits(provider, payload)



def calculate_budget_preview(
    draft: Design | BudgetDraft,
    body: BudgetOptions,
    expenses: dict[str, int],
) -> tuple[BudgetInputs, Budget]:

    # 지출 미입력 상태를 실제 지출 0원으로 간주하지 않는다.
    if not expenses:
        raise ApiError(
            422,
            "INCOMPLETE_DESIGN",
            "월 생활비를 입력해 주세요.",
        )

    inputs = _budget_inputs(
        draft,
        body,
        monthly_expenses=sum(expenses.values()),
    )

    budget = _build_budget(
        inputs,
        body,
        draft.income_type,
        expense_warnings=_expense_warnings(expenses),
    )

    return inputs, budget




def confirm_design_revision(
    db: Session,
    owner_id: UUID,
    design_id: UUID,
    body: ConfirmDesignRevision,
) -> DesignRevisionData:

    _lock_active_owner(db, owner_id)

    draft = _owned_design(
        db,
        owner_id,
        design_id,
        for_update=True,
    )

    # 동일한 확정 요청은 기존 revision을 반환한다.
    existing = find_revision_for_calculation(
        db,
        design_id,
        body.calculation_id,
    )

    if (
        existing is not None
        and existing.draft_version == body.version
    ):
        return DesignRevisionData.model_validate(existing)

    _check_draft_version(draft, body.version)

    snapshot = _calculation_for_confirmation(
        db,
        draft,
        body,
    )

    latest = list_design_revisions(
        db,
        design_id,
        1,
    )

    # 원본 계산 스냅샷은 수정하지 않고 확정 정보를 추가한다.
    confirmed_input = {
        **snapshot.input,
        "budget_overrun_confirmed": (
            body.budget_overrun_confirmed
        ),
    }

    revision = DesignRevision(
        design_id=design_id,
        revision_no=(
            latest[0].revision_no + 1
            if latest
            else 1
        ),
        calculation_id=body.calculation_id,
        draft_version=body.version,
        input=confirmed_input,
        calculation=snapshot.calculation,
        data_version=snapshot.data_version,
        formula_version=snapshot.formula_version,
    )

    db.add(revision)
    db.flush()

    draft.active_revision_id = revision.revision_id
    draft.status = "CONFIRMED"

    result = DesignRevisionData.model_validate(
        revision
    )

    db.commit()

    return result




def _calculation_for_confirmation(
    db: Session,
    draft: Design,
    body: ConfirmDesignRevision,
) -> DesignCalculation:

    snapshot = db.get(
        DesignCalculation,
        (draft.design_id, draft.version),
    )

    if (
        snapshot is not None
        and snapshot.calculation_id
        not in (None, body.calculation_id)
    ):
        raise ApiError(
            409,
            "VERSION_CONFLICT",
            "계산 결과가 변경되었습니다. "
            "최신 결과를 확인해 주세요.",
        )

    if snapshot is None or snapshot.calculation_id is None:
        raise ApiError(
            422,
            "INCOMPLETE_DESIGN",
            "현재 설계 버전으로 다시 계산해 주세요.",
        )

    if (
        snapshot.input.get("mode") == "LIMITS"
        or draft.calculation_stale
    ):
        raise ApiError(
            422,
            "INCOMPLETE_DESIGN",
            "최종 주거 조건으로 다시 계산해 주세요.",
        )

    expenses = _recorded_expenses(draft)

    # 전체 생활비라고 확인된 세부 항목은 허용한다.
    if (
        expenses
        and snapshot.input.get("breakdown_confirmed") is True
    ):
        missing_expenses = []
    else:
        missing_expenses = _missing_expenses(expenses)

    validate_revision_conditions(
        draft,
        snapshot,
        missing_expenses=missing_expenses,
    )

    validate_budget_overrun(
        snapshot,
        confirmed=body.budget_overrun_confirmed,
    )

    return snapshot



def list_revisions(
    db: Session, owner_id: UUID, design_id: UUID, limit: int, cursor: str | None, secret: str,
) -> DesignRevisionList:
    _owned_design(db, owner_id, design_id)
    before = _decode_revision_cursor(cursor, owner_id, design_id, secret) if cursor is not None else None
    rows = list_design_revisions(db, design_id, limit + 1, before=before)
    items = [DesignRevisionData.model_validate(row) for row in rows[:limit]]
    next_cursor = None
    if len(rows) > limit:
        next_cursor = jwt.encode(
            {"aud": REVISION_CURSOR_AUDIENCE, "sub": str(owner_id), "design_id": str(design_id),
             "revision_no": items[-1].revision_no}, secret, algorithm="HS256",
        )
    return DesignRevisionList(items=items, next_cursor=next_cursor)


def _decode_revision_cursor(cursor: str, owner_id: UUID, design_id: UUID, secret: str) -> int:
    try:
        claims = jwt.decode(cursor, secret, algorithms=["HS256"], audience=REVISION_CURSOR_AUDIENCE,
                            subject=str(owner_id), options={"require": ["sub", "design_id", "revision_no"]})
        revision_no = claims["revision_no"]
        if claims["design_id"] == str(design_id) and type(revision_no) is int and revision_no > 0:
            return revision_no
    except jwt.InvalidTokenError:
        pass
    raise ApiError(400, "INVALID_CURSOR", "올바른 설계 이력 커서를 사용해 주세요.")


def _recorded_expenses(
    design: Design,
) -> dict[str, int]:
    direct_total = get_direct_expense_total(design.expenses)

    if direct_total is not None:
        return {
            DIRECT_TOTAL_CATEGORY: direct_total,
        }

    return {
        item["category"]: item["monthly_amount"]
        for item in design.expenses
        if item.get("monthly_amount") is not None
    }


def _missing_expenses(
    expenses: dict[str, int],
) -> list[ExpenseCategory]:
    # 생활비 합계가 입력되면 개별 필수 지출은 요구하지 않는다.
    if DIRECT_TOTAL_CATEGORY in expenses:
        return []

    return [
        category
        for category in REQUIRED_EXPENSES
        if category not in expenses
    ]

def _expense_warnings(expenses: dict[str, int]) -> list[str]:
    if DIRECT_TOTAL_CATEGORY in expenses:
        return ["사용자가 직접 입력한 월 생활비 합계를 적용했습니다."]
    missing = [label for category, label in EXPENSE_LABELS.items() if category not in expenses]
    warnings = []
    if missing:
        warnings.append(f"미입력 지출은 가용 월세 계산에 반영하지 않았습니다. ({', '.join(missing)})")
    if "LOAN_REPAYMENT" not in expenses:
        warnings.append("대출 월 납부액을 입력하지 않아 이번 계산에서 0원으로 가정했습니다.")
    return warnings



def _budget_inputs(
    draft: Design | BudgetDraft,
    body: BudgetOptions,
    *,
    monthly_expenses: int,
) -> BudgetInputs:

    housing = (
        Housing.model_validate(draft.housing)
        if draft.housing is not None
        else None
    )

    missing = [
        name
        for name in (
            "monthly_income",
            "savings_goal_won",
        )
        if getattr(draft, name) is None
    ]

    if housing is None:
        missing.append("housing")
    elif housing.rent_limit_won is None:
        missing.append("housing.rent_limit_won")

    if missing:
        raise ApiError(
            422,
            "INCOMPLETE_DESIGN",
            f"계산에 필요한 입력을 확인해 주세요. "
            f"({', '.join(missing)})",
        )

    # 개별 매물 검토 시 보증금과 월세를 함께 받는다.
    if (
        body.target_deposit_won is None
    ) != (
        body.target_monthly_rent_won is None
    ):
        raise ApiError(
            422,
            "INVALID_INPUT",
            "검토할 보증금과 월세를 함께 입력해 주세요.",
        )

    deposit = (
        housing.max_deposit
        if body.target_deposit_won is None
        else body.target_deposit_won
    )

    rent = (
        housing.rent_limit_won
        if body.target_monthly_rent_won is None
        else body.target_monthly_rent_won
    )

    return BudgetInputs(
        assets=draft.assets,
        monthly_income=draft.monthly_income,
        monthly_expenses=monthly_expenses,
        savings_goal=draft.savings_goal_won,
        reserve=draft.emergency_reserve_won,
        deposit=deposit,
        rent=rent,
        housing_types=tuple(housing.housing_types),
        other_initial_cost=body.other_initial_cost_won or 0,
        pre_move_monthly_savings=body.pre_move_monthly_savings_won,
    )




def _build_budget(
    inputs: BudgetInputs,
    body: BudgetOptions,
    income_type: str | None,
    *,
    expense_warnings: list[str],
) -> Budget:

    amounts = calculate_budget(inputs)

    # null 결과를 제외하고 지원 가능한 금액 범위를 검사한다.
    calculated_amounts = (
        amounts.initial_cost,
        amounts.shortfall,
        amounts.max_deposit,
        amounts.brokerage_fee,
    )

    if any(
        amount is not None and amount > MAX_WON
        for amount in calculated_amounts
    ):
        raise ApiError(
            422,
            "INVALID_INPUT",
            "계산 결과가 지원 가능한 금액 범위를 초과했습니다.",
        )

    return Budget(
        available_monthly_rent=max(
            0, amounts.monthly_balance
        ),
        max_deposit=amounts.max_deposit,
        initial_cost=amounts.initial_cost,
        preparation_months=amounts.preparation_months,
        shortfall_won=amounts.shortfall,
        brokerage_fee=amounts.brokerage_fee,
        target_deposit_won=inputs.deposit,
        target_monthly_rent_won=inputs.rent,
        monthly_balance_before_rent_won=amounts.monthly_balance,
        monthly_balance_after_rent_won=(
            amounts.monthly_balance - inputs.rent
        ),
        warnings=_budget_warnings(
            inputs,
            amounts,
            body,
            income_type,
            expense_warnings,
        ),
    )




def _budget_warnings(
    inputs: BudgetInputs,
    amounts: BudgetAmounts,
    body: BudgetOptions,
    income_type: str | None,
    expense_warnings: list[str],
) -> list[str]:

    basis = (
        "희망 상한"
        if body.target_deposit_won is None
        else "입력한 매물 조건"
    )

    warnings = [
        f"{basis} 기준 보증금 {inputs.deposit:,}원, "
        f"월세 {inputs.rent:,}원.",
        "중개보수는 서울 요율표의 상한 기준 추정치입니다. "
        f"부가세 별도. {BROKERAGE_SOURCE}",
    ]

    warnings.extend(expense_warnings)

    if "OFFICETEL" in inputs.housing_types:
        warnings.append(
            "오피스텔의 우대 요율 적용 조건을 확인하기 "
            "전이므로 일반 상한 요율로 추정했습니다."
        )

    if body.other_initial_cost_won is None:
        warnings.append(
            "입력되지 않은 이사비·가구비 등 초기부대비는 "
            "추정액에 포함하지 않았습니다."
        )

    if income_type == "EXPECTED":
        warnings.append(
            "예상 세후 월소득을 기준으로 계산했습니다."
        )

    if amounts.monthly_balance < 0:
        warnings.append(
            f"월소득보다 지출과 저축 목표가 "
            f"{-amounts.monthly_balance:,}원 많습니다."
        )

    rent_limit = max(0, amounts.monthly_balance)

    if inputs.rent > rent_limit:
        warnings.append(
            f"기준 월세가 가용 월세보다 "
            f"{inputs.rent - rent_limit:,}원 높습니다."
        )

    # 자산 관련 결측값은 계산 불가 사유를 명시한다.
    if inputs.assets is None or inputs.reserve is None:
        warnings.append(
            "보유 자산 또는 비상금이 입력되지 않아 "
            "가용 보증금과 초기자금 부족액을 계산할 수 없습니다."
        )

    elif amounts.max_deposit is not None:
        if inputs.deposit > amounts.max_deposit:
            warnings.append(
                f"기준 보증금이 가용 보증금보다 "
                f"{inputs.deposit - amounts.max_deposit:,}원 높습니다."
            )

    if amounts.preparation_months is None:
        if amounts.shortfall is None:
            warnings.append(
                "초기자금 부족액을 확인할 수 없어 "
                "준비기간을 계산하지 않았습니다."
            )
        else:
            warnings.append(
                "입주 전 월 저축 가능액이 미입력 또는 "
                "0원이어서 준비기간을 표시하지 않습니다."
            )

    return warnings




def _save_calculation(
    db: Session,
    draft: Design,
    inputs: BudgetInputs,
    body: CalculateDesign,
    budget: Budget,
) -> UUID:
    """최종 주거 비용 계산 결과를 저장한다."""

    snapshot_input = _calculation_snapshot_input(
        draft,
        inputs,
        body.other_initial_cost_won,
    )
    snapshot_input["breakdown_confirmed"] = (body.breakdown_confirmed)

    calculation_id = _store_calculation(
        db=db,
        draft=draft,
        snapshot_input=snapshot_input,
        calculation=budget.model_dump(mode="json"),
        data_version=DATA_VERSION,
        formula_version=FORMULA_VERSION,
    )

    draft.calculation_stale = False

    return calculation_id


def _store_calculation(
    db: Session,
    draft: Design,
    snapshot_input: dict,
    calculation: dict,
    data_version: str,
    formula_version: str,
) -> UUID:
    """현재 설계 버전의 계산 결과를 공통 저장한다."""

    snapshot = db.get(
        DesignCalculation,
        (draft.design_id, draft.version),
    )

    if snapshot is None:
        snapshot = DesignCalculation(
            design_id=draft.design_id,
            draft_version=draft.version,
        )

        db.add(snapshot)

    # 기존 계산과 동일하면 calculation_id 유지
    has_changed = (
        snapshot.calculation_id is None
        or snapshot.input != snapshot_input
        or snapshot.calculation != calculation
        or snapshot.data_version != data_version
        or snapshot.formula_version != formula_version
    )

    if has_changed:
        snapshot.calculation_id = uuid4()
        snapshot.input = snapshot_input
        snapshot.calculation = calculation
        snapshot.data_version = data_version
        snapshot.formula_version = formula_version
        snapshot.calculated_at = datetime.now(UTC)

    return snapshot.calculation_id


def _calculation_snapshot_input(draft: Design, inputs: BudgetInputs, other_initial_cost_won: int | None) -> dict:
    return {
        **DesignData.model_validate(draft).model_dump(mode="json", exclude={"calculation_stale", "status", "updated_at"}),
        "expenses": draft.expenses, "location": draft.location, "housing": draft.housing,
        "target_deposit_won": inputs.deposit, "target_monthly_rent_won": inputs.rent,
        "pre_move_monthly_savings_won": inputs.pre_move_monthly_savings,
        "other_initial_cost_won": other_initial_cost_won,
    }


def _lock_active_owner(db: Session, owner_id: UUID) -> None:
    active_owner = db.scalar(select(User.user_id).where(User.user_id == owner_id, User.disabled_at.is_(None))
                             .with_for_update(key_share=True))
    if active_owner is None:
        raise ApiError(401, "UNAUTHENTICATED", "로그인 세션을 다시 확인해 주세요.")


def _lock_draft(db: Session, owner_id: UUID, design_id: UUID, version: int) -> Design:
    _lock_active_owner(db, owner_id)
    draft = _owned_design(db, owner_id, design_id, for_update=True)
    _check_draft_version(draft, version)
    return draft


def _check_draft_version(draft: Design, version: int) -> None:
    if draft.version != version:
        raise ApiError(409, "VERSION_CONFLICT", "설계가 변경되었습니다. 다시 조회한 뒤 수정해 주세요.")


def _owned_design(db: Session, owner_id: UUID, design_id: UUID, *, for_update: bool = False) -> Design:
    design = find_owned_design(db, owner_id, design_id, for_update=for_update)
    if design is None:
        raise ApiError(404, "DESIGN_NOT_FOUND", "설계를 찾을 수 없습니다.")
    return design


def _validate_amounts(*amounts: int | None) -> None:
    if any(amount is not None and amount < 0 for amount in amounts):
        raise ApiError(422, "INVALID_AMOUNT", "자산, 월 소득, 비상금과 저축 목표는 0원 이상이어야 합니다.")


def _merge_profile(saved: dict | None, update: ProfileFields | None) -> dict | None:
    if update is None:
        return None
    current = ProfileFields.model_validate(saved or {})
    stored_band = update_stored_age_band(None, current)
    band, detail = public_age_bands(update_stored_age_band(stored_band, update))
    changes = update.model_dump(exclude_unset=True)
    merged = current.model_copy(update={**changes, "age_band": band, "age_band_detail": detail})
    return merged.model_dump(exclude_none=True) or None





def normalize_design_location(location: Location) -> Location:
    validate_location(location)
    changes: dict[str, object] = {"selected_dong_ids": list(dict.fromkeys(location.selected_dong_ids or ()))}
    if location.region_selections is not None:
        unique = {(item.region_level, item.region_code): item for item in location.region_selections}
        changes["region_selections"] = list(unique.values())
    return location.model_copy(update=changes)


def normalize_design_housing[HousingModel: Housing](
    housing: HousingModel,
) -> HousingModel:
    min_area = housing.min_area_m2
    max_area = housing.max_area_m2

    # 보증금 범위 검증
    if not 0 <= housing.min_deposit <= housing.max_deposit:
        raise ApiError(
            422,
            "INVALID_HOUSING_RANGE",
            "보증금 범위를 확인해 주세요.",
        )

    # 전용면적 유효성 검증
    if any(
        area is not None and area <= 0
        for area in (min_area, max_area)
    ):
        raise ApiError(
            422,
            "INVALID_HOUSING_RANGE",
            "전용면적은 0보다 커야 합니다.",
        )

    if (
        min_area is not None
        and max_area is not None
        and min_area > max_area
    ):
        raise ApiError(
            422,
            "INVALID_HOUSING_RANGE",
            "전용면적 범위를 확인해 주세요.",
        )

    # 입력 순서를 유지하며 중복 주택 유형 제거
    housing_types = list(dict.fromkeys(housing.housing_types))

    return housing.model_copy(
        update={"housing_types": housing_types}
    )

def _apply_changes(draft: Design, values: dict) -> None:
    changes = {key: value for key, value in values.items() if getattr(draft, key) != value}
    if changes:
        for key, value in changes.items():
            setattr(draft, key, value)
        draft.version += 1
        draft.calculation_stale = True
        draft.updated_at = datetime.now(UTC)


def list_designs(db: Session, owner_id: UUID, limit: int, cursor: str | None, secret: str) -> DesignList:
    before = _decode_cursor(cursor, owner_id, secret) if cursor is not None else None
    rows = list_owned_designs(db, owner_id, limit + 1, before)
    items = [DesignListItem.model_validate(row) for row in rows[:limit]]
    next_cursor = _encode_cursor(items[-1], owner_id, secret) if len(rows) > limit else None
    return DesignList(items=items, next_cursor=next_cursor)


def _encode_cursor(design: DesignData, owner_id: UUID, secret: str) -> str:
    return jwt.encode({"aud": CURSOR_AUDIENCE, "sub": str(owner_id), "id": str(design.design_id),
                       "updated_at": design.updated_at.isoformat()}, secret, algorithm="HS256")


def _decode_cursor(cursor: str, owner_id: UUID, secret: str) -> tuple[datetime, UUID]:
    try:
        claims = jwt.decode(cursor, secret, algorithms=["HS256"], audience=CURSOR_AUDIENCE,
                            subject=str(owner_id), options={"require": ["sub", "id", "updated_at"]})
        updated_at = datetime.fromisoformat(claims["updated_at"])
        if updated_at.tzinfo is None:
            raise ValueError
        return updated_at, UUID(claims["id"])
    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise ApiError(400, "INVALID_CURSOR", "올바른 설계 목록 커서를 사용해 주세요.") from None
