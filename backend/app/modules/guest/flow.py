from datetime import date
from typing import Literal
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ...integrations.lifestyle_model import LifestyleModelProvider
from ...integrations.model_http import ModelHttpClient
from ..chats.context import context_data, merge_model_suggestions, patch_entries
from ..chats.model_contract import ModelMessage, ModelStructuredContext, SupervisorRequest, SupervisorResponse
from ..chats.privacy import mask_personal_text
from ..chats.schemas import ContextPatch
from ..designs.lifestyle_chat import request_classification
from ..designs.lifestyle_contract import LifestyleCode, LifestyleMessage, LifestyleType, Weight
from ..designs.lifestyle_evidence import build_classification_input
from ..designs.lifestyle_schemas import Weights
from ..designs.schemas import DesignInput
from ..designs.weights import normalize_weights
from ..market_comparison.commute_provider import CommuteEvaluation, CommuteProvider
from ..market_comparison.schemas import MarketCoordinate, MarketScope
from ..market_comparison.service import (
    build_market_warnings, collect_market_comparison, validate_market_configuration, verify_market_release,
)
from .schemas import (
    GuestChatRequest, GuestChatResponse, GuestLifestyleCandidate, GuestLifestyleRequest, GuestLifestyleResponse, GuestPriority,
    GuestMarketRequest, GuestMarketResponse,
)


class GuestSupervisorRequest(SupervisorRequest):
    chat_type: Literal["RECOMMEND", "ASSIST"]


def chat(body: GuestChatRequest, provider: ModelHttpClient | None) -> GuestChatResponse:
    entries = patch_entries({}, ContextPatch(
        version=1, values=body.structured_context, item_statuses=body.field_states,
    ))
    if provider is None:
        raise ApiError(503, "MODEL_PROVIDER_UNAVAILABLE", "비회원 챗봇 모델이 준비되지 않았습니다.")
    context = context_data(entries, 1)
    result = provider.post(GuestSupervisorRequest(
        message=ModelMessage(id=str(uuid4()), role="user", text=mask_personal_text(body.content)),
        chat_type="RECOMMEND" if body.chatbot_type == "RECOMMENDATION" else "ASSIST",
        current_question_key=body.current_question_key,
        structured_context=ModelStructuredContext(values=context.values, field_states=context.item_statuses),
        available_actions=["COLLECT", "CONFIRM"],
    ), SupervisorResponse, exclude_unset=True)
    try:
        updated = merge_model_suggestions(entries, result.extracted_values)
    except ApiError:
        raise ApiError(502, "INVALID_MODEL_RESPONSE", "챗봇이 반환한 추천 조건을 확인할 수 없습니다.") from None
    changes = context_data({key: value for key, value in updated.items() if entries.get(key) != value}, 1)
    handoffs = {"RECOMMEND": "RECOMMENDATION", "ASSIST": "ASSISTANT"}
    answer, answer_status, legal_status = _guest_chat_answer(body.chatbot_type, result)
    return GuestChatResponse(
        chatbot_type=body.chatbot_type,
        assistant_message=answer,
        intent=result.intent, answer_status=answer_status,
        extracted_values=changes.values,
        field_states=context.item_statuses | changes.item_statuses,
        next_question_key=result.next_question_key, target_question_key=result.target_question_key,
        handoff_target=handoffs.get(result.handoff_target), legal_answer_status=legal_status,
    )


def _guest_chat_answer(chatbot_type: str, result: SupervisorResponse) -> tuple[str, str, str | None]:
    legal_status = result.legal_answer_status
    if chatbot_type == "ASSISTANT" and (result.intent == "LEGAL_QUESTION" or legal_status is not None):
        if legal_status == "CLARIFICATION_REQUIRED":
            return "법률 답변에 필요한 상황을 조금 더 알려 주세요.", legal_status, legal_status
        # The guest chat envelope carries no verified citations. API-103 does.
        return "검증된 출처와 함께 확인하려면 법률 질문 기능을 이용해 주세요.", "NO_EVIDENCE", "NO_EVIDENCE"
    return mask_personal_text(result.assistant_message), result.answer_status, legal_status


class CommuteLookupRequest(DesignInput):
    destination: MarketCoordinate
    dong_codes: list[str]
    data_version: str


class GuestMarketCommuteClient:
    def __init__(self, http: ModelHttpClient):
        self.http = http

    def evaluate(self, destination: MarketCoordinate, dong_codes: tuple[str, ...], *, data_version: str) -> CommuteEvaluation:
        return self.http.post(
            CommuteLookupRequest(destination=destination, dong_codes=list(dong_codes), data_version=data_version),
            CommuteEvaluation,
        )


def compare_market(
    db: Session, body: GuestMarketRequest, provider: CommuteProvider | None,
    min_samples: int | None, as_of: date,
) -> GuestMarketResponse:
    scope = _guest_market_scope(body)
    threshold = validate_market_configuration(min_samples)
    batch, selection, statistics = collect_market_comparison(
        db, scope, as_of, provider=provider,
        rent_limit_won=body.calculated_rent_limit_won, min_sample_count=threshold,
    )
    verify_market_release(db, batch)
    return GuestMarketResponse(
        comparison_status=statistics.comparison_status,
        evaluation_status="UNKNOWN" if statistics.comparison_status is None else "AVAILABLE",
        monthly_rent_q2_won=statistics.monthly_rent_q2_won, comparison_rent_won=body.calculated_rent_limit_won,
        sample_count=statistics.sample_count, period_start=batch.period_start, period_end=batch.period_end,
        coverage=selection.coverage, scope_status=selection.scope_status, data_version=batch.data_version,
        within_dong_ids=list(selection.within_dongs), unknown_dong_ids=list(selection.unknown_dongs),
        warnings=build_market_warnings(batch, selection, statistics, threshold, body.calculated_rent_limit_won),
    )


def _guest_market_scope(body: GuestMarketRequest) -> MarketScope:
    try:
        destination = body.location.destination
        return MarketScope(
            housing_types=list(dict.fromkeys(body.housing.housing_types)), max_deposit_won=body.housing.max_deposit,
            min_area_m2=body.housing.min_area_m2, max_area_m2=body.housing.max_area_m2,
            destination=MarketCoordinate(lat=destination.latitude, lon=destination.longitude) if destination else None,
            max_commute_minutes=body.location.max_commute_minutes,
        )
    except ValidationError:
        raise ApiError(422, "INVALID_INPUT", "목적지, 통근시간 또는 면적 범위를 확인해 주세요.") from None


class GuestLifestylePresets(DesignInput):
    version: LifestyleCode
    facility_weights: dict[LifestyleType, dict[str, Weight]]


def analyze_lifestyle(
    body: GuestLifestyleRequest, provider: LifestyleModelProvider | None, preset_json: str,
) -> GuestLifestyleResponse:
    ids = {answer.question_id for answer in body.answers}
    order = body.priority_order
    if len(ids) != len(body.answers) or (order is not None and len(set(order)) != 3):
        raise ApiError(422, "INVALID_INPUT", "생활유형 답변 또는 우선순위에 중복이 있습니다.")
    if provider is None:
        raise ApiError(503, "MODEL_PROVIDER_UNAVAILABLE", "생활 유형 분석 모델이 준비되지 않았습니다.")
    try:
        messages = [
            LifestyleMessage(id=answer.question_id, role="user", text=mask_personal_text(answer.answer))
            for answer in body.answers
        ]
    except ValidationError:
        raise ApiError(422, "INVALID_INPUT", "생활유형 답변을 확인해 주세요.") from None
    classification = request_classification(provider, build_classification_input(messages, order[0] if order else None))
    text_by_id = {message.id: message.text for message in messages}
    data = classification.data
    result = GuestLifestyleResponse(
        classification_status=classification.status,
        candidates=[
            GuestLifestyleCandidate(
                lifestyle_type=item.type, rationale=mask_personal_text(item.rationale),
                evidence_quotes=[text_by_id[key] for key in item.evidence_message_ids],
            )
            for item in (data.candidates if data else [])
        ],
        missing_categories=data.missing_categories if data else [],
    )
    if body.confirmed_lifestyle_type is None or order is None:
        return result
    weights, rule_version = _suggest_lifestyle_weights(body.confirmed_lifestyle_type, order, preset_json)
    result.weight_status = "SUGGESTED"
    result.suggested_weights = weights
    result.weight_rule_version = rule_version
    return result


def _suggest_lifestyle_weights(
    lifestyle_type: LifestyleType, order: tuple[GuestPriority, GuestPriority, GuestPriority], preset_json: str,
) -> tuple[Weights, LifestyleCode]:
    try:
        presets = GuestLifestylePresets.model_validate_json(preset_json)
        upper = dict(zip(order, (0.45, 0.35, 0.20), strict=True))
        weights = normalize_weights(Weights(
            housing_cost_weight=upper["housing"], commute_weight=upper["commute"],
            facility_weight=upper["life"], facility_weights=presets.facility_weights[lifestyle_type],
        ))
    except (ValidationError, KeyError, ApiError):
        raise ApiError(503, "LIFESTYLE_PRESET_UNAVAILABLE", "확정한 생활유형의 시설 비중이 준비되지 않았습니다.") from None
    return weights, presets.version
