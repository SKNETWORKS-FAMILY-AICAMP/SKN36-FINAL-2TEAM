from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ...db.v08 import bind_actor, uses_v08
from ...integrations.model_http import ModelHttpClient
from ...integrations.model_tool import RecommendationToolResult
from ..designs.lifestyle_evidence import load_lifestyle_messages
from ..designs.schemas import MAX_WON
from ..market_comparison.trade_repository import load_active_release_id
from . import v08
from .budget_evidence import load_verified_budget
from .dialogue_state import FINANCIAL_FIELDS, HOUSING_FIELDS, is_confirmed, resolve_expense_field
from .market_evidence import confirmed_market_scope, load_verified_market, verify_market_is_current
from .model_contract import ModelMessage
from .privacy import mask_personal_text
from .session_policy import validate_recommendation_context
from .workflow_schemas import (
    Classification, ClassificationInput, PreparationPlan, WorkflowAction, WorkflowResponse, WorkflowState,
)
from .workflow_weights import confirm_weights


BUDGET_CHOICES = (
    "SEARCH_LOW_COST", "PRIORITIZE_HOUSING", "RELAX_CONDITIONS",
    "ADD_SUPPORT", "PLAN_INDEPENDENCE", "KEEP_CONDITIONS",
)


def _load(db, owner, chat_id, *, lock=False):
    if not uses_v08(db):
        raise ApiError(503, "WORKFLOW_UNAVAILABLE", "개정 추천 흐름은 V08 데이터베이스가 필요합니다.")
    chat = v08.session_for_send(db, owner, chat_id, lock=lock)
    validate_recommendation_context(chat.chat_type)
    if chat.design_id is None:
        raise ApiError(422, "DESIGN_REQUIRED", "추천 대화에 설계를 연결해 주세요.")
    saved = db.execute(text("""
        SELECT version,state FROM chat.api_recommendation_workflows WHERE session_id=:chat
    """), {"chat": chat_id}).one_or_none()
    return chat, saved.version if saved else 0, WorkflowState.model_validate(saved.state) if saved else WorkflowState()


def _save(db, chat_id, version, state):
    db.execute(text("""
        INSERT INTO chat.api_recommendation_workflows(session_id,version,state)
        VALUES (:chat,:version,CAST(:state AS jsonb))
        ON CONFLICT(session_id) DO UPDATE SET version=excluded.version,state=excluded.state
    """), {"chat": chat_id, "version": version, "state": state.model_dump_json()})
    db.commit()


def _as_of():
    return datetime.now(ZoneInfo("Asia/Seoul")).date()


def _market_is_current(db, state, budget, scope):
    try:
        release_id = load_active_release_id(db, required_period=(state.market.period_start, state.market.period_end))
    except ApiError as exc:
        if exc.status != 503:
            raise
        release_id = None
    return (budget is not None and budget.is_current_version and scope is not None
            and state.budget_calculation_id == budget.calculation_id and state.market_scope == scope.model_dump(mode="json")
            and state.release_id == release_id)


def _sync(db, chat, state):
    budget = load_verified_budget(db, chat.user_id, chat)
    scope = confirmed_market_scope(chat.context_entries)
    invalidated = []
    if state.market is not None and not _market_is_current(db, state, budget, scope):
        invalidated.append("market")
        state.market = state.market_scope = state.release_id = state.budget_calculation_id = None
        state.housing_confirmed = False
        state.budget_choice = state.preparation_plan = None
    rent_entry = chat.context_entries.get("housing.rent_limit_won", {})
    if state.housing_confirmed and (
        rent_entry.get("status") != "CONFIRMED" or rent_entry.get("value") != state.confirmed_rent_won
    ):
        state.housing_confirmed = False
    if state.confirmed_context_version is not None and (
        invalidated or state.confirmed_context_version != chat.context_version
        or state.confirmed_evidence_seq != chat.last_turn
    ):
        invalidated.extend(("confirmed_input", "classification", "weights"))
        state.confirmed_context_version = state.confirmed_evidence_seq = None
        state.classification_status = state.classification = state.final_lifestyle_type = None
        state.override_description = state.weights = None
    return budget, scope, invalidated


def _available(chat, state, budget, scope):
    entries = chat.context_entries
    financial = (FINANCIAL_FIELDS[0], resolve_expense_field(entries), FINANCIAL_FIELDS[2])
    missing = [key for key in financial if not is_confirmed(entries, key)]
    if state.required_edit_context_version == chat.context_version:
        return (1, [], ["finance"]) if state.budget_choice == "ADD_SUPPORT" else (2, [], ["housing_or_commute"])
    if missing or budget is None:
        return 1, [], missing or ["budget_calculation"]
    if scope is None or state.market is None or state.market.comparison_status is None:
        return 2, ["COMPARE_MARKET"] if scope else [], [
            key for key in HOUSING_FIELDS if not is_confirmed(entries, key)
        ]
    if state.market.comparison_status == "SHORT" and state.budget_choice is None:
        return 2, ["CHOOSE_BUDGET_RESPONSE"], []
    if not state.housing_confirmed:
        ready = is_confirmed(entries, "housing.rent_limit_won")
        return 2, ["CONFIRM_HOUSING"] if ready else [], [] if ready else ["housing.rent_limit_won"]
    if state.priority_order is None:
        return 3, ["SET_PRIORITY"], []
    if not state.lifestyle_keywords or state.classification_status in {"NEEDS_INPUT", "NO_DATA"}:
        return 4, ["CONFIRM_SIGNALS"], []
    if state.confirmed_context_version is None:
        return 5, ["CONFIRM_INPUTS"], []
    if state.classification is None:
        return 6, ["CLASSIFY"], []
    if state.weights is None:
        return 6, ["CONFIRM_LIFESTYLE"], []
    return 7, [], []


def _response(chat, version, state, budget, scope, invalidated):
    step, actions, missing = _available(chat, state, budget, scope)
    return WorkflowResponse(
        **state.model_dump(exclude={"market_scope"}), current_step=step, context_version=chat.context_version,
        workflow_version=version, available_actions=actions, missing_fields=missing,
        budget_choices=list(BUDGET_CHOICES) if "CHOOSE_BUDGET_RESPONSE" in actions else [],
        invalidated_results=invalidated, recommendation_ready=step == 7,
        low_cost_search_requested=state.budget_choice == "SEARCH_LOW_COST",
        economy_first_requested=state.budget_choice == "PRIORITIZE_HOUSING",
        step_status=("READY" if step == 7 else "COLLECTING" if missing else "CONFIRMING" if step in {5, 6}
                     else "WAITING_USER"), completed_steps=list(range(1, step)),
        personal_budget=budget.result if budget else None,
    )


def get_workflow(db: Session, owner: UUID, chat_id: UUID):
    chat, version, state = _load(db, owner, chat_id)
    return _response(chat, version, state, *_sync(db, chat, state))


def workflow_version(db: Session, chat_id: UUID) -> int:
    return db.scalar(text("SELECT version FROM chat.api_recommendation_workflows WHERE session_id=:chat"),
                     {"chat": chat_id}) or 0


def supervisor_context(db: Session, chat, payload) -> dict:
    progress = get_workflow(db, chat.user_id, chat.chat_id)
    context, latest = _supervisor_projection(progress, payload.structured_context)
    return {"current_step": progress.current_step, "context_version": chat.context_version,
            "workflow_version": progress.workflow_version, "user_context": {"context_version": chat.context_version, **context},
            "required_fields": progress.missing_fields, "latest_tool_result": latest}


def _supervisor_projection(progress, structured_context):
    """Project only the fields needed by the current recommendation step."""
    values = structured_context.values
    step = progress.current_step
    context = {}
    latest = None
    if step == 1:
        budget = structured_context.verified_budget
        context["finance"] = {
            "monthly_income_won": values.monthly_income,
            "monthly_support_won": values.monthly_support_won,
            "monthly_living_cost_won": values.monthly_expenses_won,
            "monthly_target_savings_won": values.savings_goal_won,
            "available_assets_won": values.assets,
            "one_time_support_won": values.one_time_support_won,
            "emergency_reserve_won": values.emergency_reserve_won,
        }
        if budget:
            latest = {"status": "OK", "data": budget.model_dump(mode="json"), "warnings": [], "error": None}
    elif step == 2:
        if values.housing:
            h = values.housing
            context["housing"] = {"housing_types": h.housing_types, "desired_rent_won": h.rent_limit_won,
                                  "max_deposit_won": h.max_deposit, "min_area_sqm": h.min_area_m2,
                                  "max_area_sqm": h.max_area_m2, "housing_confirmed": progress.housing_confirmed}
        if values.location:
            location = values.location
            context["commute"] = {"destination_name": location.destination_name,
                                  "destination_latitude": location.destination.latitude if location.destination else None,
                                  "destination_longitude": location.destination.longitude if location.destination else None,
                                  "max_commute_minutes": location.max_commute_minutes}
        if progress.market:
            latest = {"status": progress.market.status, "data": progress.market.model_dump(mode="json"),
                      "warnings": [], "error": None}
    elif step == 3:
        context["priority"] = {"priority_order": list(progress.priority_order) if progress.priority_order else None,
                               "priority_confirmed": progress.priority_order is not None}
    elif step in {4, 5, 6}:
        context["lifestyle"] = {"lifestyle_keywords": progress.lifestyle_keywords,
                                "evidence_message_ids": [str(item) for item in progress.evidence_message_ids]}
    return context, latest


def _confirmed_signals(db, chat, state, body):
    words, ids = body.lifestyle_keywords, body.evidence_message_ids
    if not words or not ids or len(set(ids)) != len(ids):
        raise ApiError(422, "INVALID_SIGNALS", "생활 키워드와 실제 발화 근거를 확인해 주세요.")
    messages = load_lifestyle_messages(db, chat.user_id, chat.design_id, chat.chat_id)
    if not {str(item) for item in ids} <= {message.id for message in messages}:
        raise ApiError(422, "INVALID_SIGNALS", "현재 추천 대화의 사용자 발화를 선택해 주세요.")
    if not db.scalar(text("SELECT design.safe_signals(:words,:ids)"), {"words": words, "ids": ids}):
        raise ApiError(422, "INVALID_SIGNALS", "개인정보를 제외한 생활 키워드를 입력해 주세요.")
    state.lifestyle_keywords, state.evidence_message_ids = words, ids
    state.classification_status = None
    state.confirmed_context_version = state.confirmed_evidence_seq = None


def _classify(classifier: ModelHttpClient | None, payload: ClassificationInput):
    if classifier is None:
        raise ApiError(503, "MODEL_PROVIDER_UNAVAILABLE", "생활유형 모델이 준비되지 않았습니다.")
    result = classifier.post(payload, RecommendationToolResult[Classification], contract_headers={"X-Contract-Version": "3.0"})
    if result.status in {"NEEDS_INPUT", "NO_DATA"} and result.data is None and result.error is None:
        return result
    data = result.data
    if (result.status != "OK" or result.error is not None or data is None
            or not set(data.evidence_message_ids) <= set(payload.evidence_message_ids)):
        raise ApiError(502, "INVALID_LIFESTYLE_RESPONSE", "생활유형 분류의 발화 근거를 확인할 수 없습니다.")
    data.description = mask_personal_text(data.description)
    data.rationale = mask_personal_text(data.rationale)
    return result


def _choose_budget(state, body, budget, scope):
    choice = body.budget_choice
    if choice is None:
        raise ApiError(422, "BUDGET_CHOICE_REQUIRED", "예산 대응 방향을 선택해 주세요.")
    state.budget_choice = choice
    if choice == "PLAN_INDEPENDENCE":
        state.preparation_plan = _preparation_plan(budget, scope.max_deposit_won, body.monthly_preparation_savings_won)
    elif choice in {"RELAX_CONDITIONS", "ADD_SUPPORT"}:
        state.market = None
        state.housing_confirmed = False


def _preparation_plan(budget, deposit, savings):
    source = budget.calculation_input
    if source is None or None in (source.initial_cost_won, source.assets_won, source.emergency_reserve_won):
        raise ApiError(422, "PLAN_INPUT_REQUIRED", "초기비용, 가용자산과 비상금을 확인해 주세요.")
    required = deposit + source.initial_cost_won
    with_reserve = required + source.emergency_reserve_won
    if with_reserve > MAX_WON:
        raise ApiError(422, "INVALID_INPUT", "독립 준비 자금 범위를 확인해 주세요.")
    shortfall = max(0, with_reserve - source.assets_won)
    surplus = budget.result.raw_monthly_surplus_won
    feasible = surplus > 0 if surplus is not None else None
    months = 0 if not shortfall else (shortfall + savings - 1) // savings if savings else None
    return PreparationPlan(required_initial_funding_won=required, total_funding_with_reserve_won=with_reserve,
                           initial_funding_shortfall_won=shortfall, preparation_months=months,
                           is_initial_funding_sufficient=shortfall == 0, is_monthly_budget_feasible=feasible,
                           plan_status=("NOT_FEASIBLE" if feasible is False else "NEEDS_INPUT"
                                        if feasible is None or months is None else "AVAILABLE"))


def _apply_confirmation(db, chat, version, state, body, budget, scope):
    match body.action:
        case "CHOOSE_BUDGET_RESPONSE":
            _choose_budget(state, body, budget, scope)
            if body.budget_choice in {"RELAX_CONDITIONS", "ADD_SUPPORT"}:
                state.required_edit_context_version = chat.context_version
        case "CONFIRM_HOUSING":
            state.housing_confirmed = True
            state.confirmed_rent_won = chat.context_entries["housing.rent_limit_won"]["value"]
        case "SET_PRIORITY":
            if body.priority_order is None:
                raise ApiError(422, "PRIORITY_REQUIRED", "서로 다른 우선순위 세 개를 확인해 주세요.")
            state.priority_order = body.priority_order
        case "CONFIRM_SIGNALS":
            _confirmed_signals(db, chat, state, body)
        case "CONFIRM_INPUTS":
            state.confirmed_context_version = chat.context_version
            state.confirmed_evidence_seq = chat.last_turn
        case "CONFIRM_LIFESTYLE":
            _confirm_lifestyle(db, chat, version, state, body)


def _confirm_lifestyle(db, chat, version, state, body):
    final_type = body.final_lifestyle_type
    overridden = final_type != state.classification.inferred_lifestyle_type
    if final_type is None or (overridden and not body.override_description):
        raise ApiError(422, "LIFESTYLE_CONFIRMATION_REQUIRED", "최종 유형과 변경 설명을 확인해 주세요.")
    state.final_lifestyle_type = final_type
    if overridden:
        state.override_description = mask_personal_text(body.override_description)
        if state.override_description == state.classification.description:
            raise ApiError(422, "LIFESTYLE_CONFIRMATION_REQUIRED", "변경한 유형의 설명을 입력해 주세요.")
    state.weights = confirm_weights(db, chat, state, version)


def apply_action(db: Session, owner: UUID, chat_id: UUID, body: WorkflowAction, *,
                 classifier=None, commute_provider=None, min_samples=None):
    chat, version, state = _load(db, owner, chat_id, lock=True)
    if (body.context_version, body.workflow_version) != (chat.context_version, version):
        raise ApiError(409, "CONTEXT_CONFLICT", "추천 대화 상태가 변경되었습니다. 새로 조회해 주세요.")
    budget, scope, invalidated = _sync(db, chat, state)
    _, actions, _ = _available(chat, state, budget, scope)
    if body.action not in actions:
        raise ApiError(409, "WORKFLOW_ACTION_NOT_ALLOWED", "현재 단계에서 사용할 수 있는 작업을 확인해 주세요.")
    if body.action in {"COMPARE_MARKET", "CLASSIFY"}:
        _evaluate(db, chat, version, state, body, budget, scope, classifier, commute_provider, min_samples)
    else:
        _apply_confirmation(db, chat, version + 1, state, body, budget, scope)
    _save(db, chat_id, version + 1, state)
    return _response(chat, version + 1, state, budget, scope, invalidated)


def _classification_input(db, chat, state):
    messages = load_lifestyle_messages(db, chat.user_id, chat.design_id, chat.chat_id)
    ids = {str(item) for item in state.evidence_message_ids}
    selected = [ModelMessage.model_validate(row.model_dump()) for row in messages if row.id in ids]
    if len(selected) != len(ids):
        raise ApiError(409, "CONTEXT_CONFLICT", "생활유형 근거 발화를 다시 확인해 주세요.")
    return ClassificationInput(messages=selected, lifestyle_keywords=state.lifestyle_keywords,
                               evidence_message_ids=state.evidence_message_ids)


def _compare_market(db, owner, state, budget, scope, commute_provider, min_samples):
    db.rollback()
    bind_actor(db, owner)
    evidence = load_verified_market(db, owner, budget, scope, provider=commute_provider,
                                    min_sample_count=min_samples, as_of_date=_as_of(), include_quartiles=True)
    if evidence is None:
        raise ApiError(503, "MARKET_DATA_UNAVAILABLE", "검증할 수 있는 시장 비교 자료가 없습니다.")
    state.market = evidence.result
    state.market_scope = scope.model_dump(mode="json")
    state.budget_calculation_id = budget.calculation_id
    state.release_id = load_active_release_id(db, required_period=(evidence.result.period_start, evidence.result.period_end))
    state.budget_choice = None
    state.required_edit_context_version = None
    return evidence


def _relock_evaluation_context(db, chat, version, budget):
    bind_actor(db, chat.user_id)
    current, current_version, _ = _load(db, chat.user_id, chat.chat_id, lock=True)
    if ((current.context_version, current.last_turn, current_version) != (chat.context_version, chat.last_turn, version)
            or load_verified_budget(db, chat.user_id, current) != budget):
        raise ApiError(409, "CONTEXT_CONFLICT", "분석 중 추천 조건이 변경되었습니다. 다시 시도해 주세요.")


def _evaluate(db, chat, version, state, body, budget, scope, classifier, commute_provider, min_samples):
    if body.action == "CLASSIFY":
        payload = _classification_input(db, chat, state)
        db.rollback()
        result = _classify(classifier, payload)
        state.classification_status, state.classification = result.status, result.data
        _relock_evaluation_context(db, chat, version, budget)
        return

    evidence = _compare_market(db, chat.user_id, state, budget, scope, commute_provider, min_samples)
    _relock_evaluation_context(db, chat, version, budget)
    verify_market_is_current(db, chat.user_id, evidence, as_of_date=_as_of())
