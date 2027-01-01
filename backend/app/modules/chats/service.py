from datetime import UTC, datetime
from hmac import compare_digest, digest
from uuid import UUID, uuid4
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ..account.rate_limit import LoginRateLimiter
from ..designs.repository import find_owned_design
from ..designs.schemas import as_utc
from ..designs.service import _lock_active_owner
from . import pagination, repository, v08
from ...db.v08 import bind_actor, uses_v08
from .context import ContextEntry, context_data, patch_entries, suggest_entries
from .models import ChatSession, ChatTurn
from .privacy import mask_personal_text
from .schemas import Chat, ChatContext, ChatCreate, ChatType, ContextPatch, Message, MessageRequest, MessageResponse, Page
from pydantic import ValidationError
from ...integrations.recommendation_model import (
    RecommendationModelProvider,
)
from ...integrations.assistant_model import (
    AssistantModelProvider,
)

from .assistant_service import (
    request_assistant_response,
    validate_snapshot,
)
from .assistant_public import AssistantPublicMetadata
from .assistant_reply import resolve_public_reply
from .budget_evidence import load_verified_budget
from .dialogue_state import (
    is_confirmed,
    plan_next_step,
)
from .model_contract import SupervisorResponse
from .model_request import build_supervisor_request
from .context import (
    ITEM_KEYS,
    merge_model_suggestions,
)
from datetime import timedelta
from ..market_comparison.commute_provider import (
    CommuteProvider,
)

from .dialogue_state import DialoguePlan
from .market_evidence import (
    build_model_market_context,
    confirmed_market_scope,
    load_verified_market,
    verify_market_is_current,
)
from .model_contract import ModelMarketContext
from .session_policy import (
    CHAT_TITLES,
    validate_chat_creation,
    validate_recommendation_context,
)

def create_chat(
    db: Session,
    user_id: UUID,
    body: ChatCreate,
) -> Chat:
    """회원 소유의 챗봇 대화 세션을 생성한다."""

    _lock_active_owner(db, user_id)

    validate_chat_creation(
        chat_type=body.chat_type,
        design_id=body.design_id,
        contract_id=body.contract_id,
    )

    if body.design_id is not None:
        design = find_owned_design(
            db,
            user_id,
            body.design_id,
        )

        if design is None:
            raise ApiError(
                404,
                "RESOURCE_NOT_FOUND",
                "연결할 설계를 찾을 수 없습니다.",
            )

    chat = ChatSession(
        user_id=user_id,
        design_id=body.design_id,
        chat_type=body.chat_type,
        title=CHAT_TITLES[body.chat_type],
        updated_at=datetime.now(UTC),
    )

    db.add(chat)
    db.flush()

    result = _chat_data(chat)

    db.commit()

    return result

def list_chats(db: Session, user_id: UUID, chat_type: ChatType | None, limit: int, cursor: str | None,
               secret: str) -> Page[Chat]:
    before = pagination.chat_cursor_position(cursor, user_id, chat_type, secret) if cursor is not None else None
    rows = repository.owned_chats(db, user_id, chat_type, limit + 1, before)
    next_cursor = pagination.chat_cursor(rows[limit - 1], user_id, chat_type, secret) if len(rows) > limit else None
    return Page(items=[_chat_data(row) for row in rows[:limit]], next_cursor=next_cursor)


def get_context(
    db: Session,
    user_id: UUID,
    chat_id: UUID,
) -> ChatContext:
    """회원의 추천 대화 컨텍스트를 조회한다."""

    chat = _require_chat(db, user_id, chat_id)

    validate_recommendation_context(chat.chat_type)

    return context_data(
        chat.context_entries,
        chat.context_version,
    )


def update_context(
    db: Session,
    user_id: UUID,
    chat_id: UUID,
    body: ContextPatch,
) -> ChatContext:
    """추천 대화의 컨텍스트를 검증하고 수정한다."""

    chat = _lock_chat(db, user_id, chat_id)

    validate_recommendation_context(chat.chat_type)

    _check_version(chat, body.version)

    entries = patch_entries(
        chat.context_entries,
        body,
    )

    _set_context(chat, entries)

    result = context_data(
        chat.context_entries,
        chat.context_version,
    )

    db.commit()

    return result



def send_message(
    db: Session,
    user_id: UUID,
    chat_id: UUID,
    body: MessageRequest,
    secret: str,
    limiter: LoginRateLimiter,
    *,
    provider: RecommendationModelProvider | None = None,
    assistant_provider: AssistantModelProvider | None = None,
    request_id: str | None = None,
    assistant_registry_json: str = "",
    assistant_policy_registry_json: str = "",
    require_model: bool = False,
    commute_provider: CommuteProvider | None = None,
    market_min_samples: int | None = None,
) -> MessageResponse:
    chat = _lock_chat(
        db,
        user_id,
        chat_id,
    )

    fingerprint = digest(
        secret.encode(),
        f"chat-message:{chat_id}:{body.content}".encode(),
        "sha256",
    ).hex()

    # 동일 요청의 재전송은 기존 결과를 반환한다.
    replay = _replay_message(
        db,
        chat,
        body.client_message_id,
        fingerprint,
    )

    if replay is not None:
        return replay

    if body.context_version is not None:
        _check_version(
            chat,
            body.context_version,
        )

    # 도우미는 추천 모델의 설정 및 조건 추출 로직을 사용하지 않는다.
    if chat.chat_type == "ASSISTANT":
        if assistant_provider is None:
            raise ApiError(
                503,
                "MODEL_PROVIDER_UNAVAILABLE",
                "도우미 모델 서버가 준비되지 않았습니다.",
            )

        if not limiter.allow(str(user_id)):
            raise ApiError(
                429,
                "RATE_LIMITED",
                "대화 요청이 많습니다. 잠시 후 다시 시도해 주세요.",
            )

        return _send_assistant_message(
            db,
            user_id,
            chat,
            body,
            fingerprint,
            assistant_provider,
            request_id=request_id or str(uuid4()),
            registry_json=assistant_registry_json,
            policy_registry_json=assistant_policy_registry_json,
        )

    # 지원하지 않는 기존 세션 유형의 추천 로직 진입을 차단한다.
    validate_recommendation_context(chat.chat_type)

    # MODEL 모드에서는 규칙 기반 챗봇으로 임의 전환하지 않는다.
    if require_model and provider is None:
        raise ApiError(
            503,
            "MODEL_PROVIDER_UNAVAILABLE",
            "추천 모델 서버가 준비되지 않았습니다.",
        )

    if not limiter.allow(str(user_id)):
        raise ApiError(
            429,
            "RATE_LIMITED",
            "대화 요청이 많습니다. 잠시 후 다시 시도해 주세요.",
        )

    # 실제 AI 모델 호출 경로
    if provider is not None:
        return _send_model_message(
            db,
            user_id,
            chat,
            body,
            fingerprint,
            provider,
            commute_provider=commute_provider,
            market_min_samples=market_min_samples,
        )
    # 모델 미설정 환경의 기존 규칙 기반 처리
    masked = mask_personal_text(body.content)

    entries, missing = suggest_entries(
        chat.context_entries,
        masked,
    )

    return _persist_message(
        db,
        chat,
        body,
        fingerprint,
        user_content=masked,
        assistant_content=_assistant_reply(missing),
        entries=entries,
        needs_clarification=bool(missing),
    )


def _send_assistant_message(
    db: Session,
    user_id: UUID,
    chat: ChatSession,
    body: MessageRequest,
    fingerprint: str,
    provider: AssistantModelProvider,
    *,
    request_id: str,
    registry_json: str,
    policy_registry_json: str = "",
) -> MessageResponse:
    """도우미 모델을 호출하고 검증된 대화를 저장한다."""

    result = request_assistant_response(
        db,
        chat,
        body,
        provider,
        request_id=request_id,
        trace_id=request_id,
    )

    # 모델 응답 이후 회원 및 대화 세션을 다시 검증한다.
    chat = _lock_chat(
        db,
        user_id,
        result.snapshot.chat_id,
    )

    # 모델 응답 대기 중 동일 요청이 처리됐는지 확인한다.
    replay = _replay_message(
        db,
        chat,
        body.client_message_id,
        fingerprint,
    )

    if replay is not None:
        return replay

    validate_snapshot(
        chat,
        result.snapshot,
    )

    reply = resolve_public_reply(
        result.response,
        registry_json,
        policy_registry_json=policy_registry_json,
        as_of=(
            datetime.now(UTC) + timedelta(hours=9)
        ).date(),
    )

    # 도우미 모델이 추출한 값을 추천 조건에 반영하지 않는다.
    return _persist_message(
        db,
        chat,
        body,
        fingerprint,
        user_content=result.user_content,
        assistant_content=reply.content,
        entries=chat.context_entries.copy(),
        needs_clarification=reply.needs_clarification,
        assistant_metadata=reply.metadata,
    )

def _send_model_message(
    db: Session,
    user_id: UUID,
    chat: ChatSession,
    body: MessageRequest,
    fingerprint: str,
    provider: RecommendationModelProvider,
    *,
    commute_provider: CommuteProvider | None = None,
    market_min_samples: int | None = None,
) -> MessageResponse:
    """추천 모델 호출 및 검증된 대화 결과를 저장한다."""

    chat_id = chat.chat_id

    snapshot = (
        chat.context_version,
        chat.last_turn,
        chat.design_id,
    )

    entries_before = chat.context_entries.copy()
    workflow_model = getattr(provider, "contract_version", None) == "3.0"

    verified_budget = load_verified_budget(
        db,
        user_id,
        chat,
    )

    plan = plan_next_step(
        entries_before,
        budget_limits_ready=(
            verified_budget is not None
        ),
        market_comparison_ready=False,
    )

    # 경제 조건은 같더라도 시장 비교에는 최신 설계 버전이 필요하다.
    if (
        plan.action == "COMPARE_MARKET"
        and verified_budget is not None
        and not verified_budget.is_current_version
    ):
        plan = DialoguePlan(
            phase="BUDGET_CALCULATION",
            action="CALCULATE_LIMITS",
        )

    scope = (
        confirmed_market_scope(entries_before)
        if plan.action == "COMPARE_MARKET" and not workflow_model
        else None
    )

    turns = repository.recent_message_turns(
        db,
        chat_id,
        last_turn=chat.last_turn,
    )

    available_actions = [plan.action]

    if plan.question_key is not None:
        available_actions.append(plan.question_key)

    payload = build_supervisor_request(
        chat,
        body,
        turns,
        current_question_key=plan.question_key,
        available_actions=available_actions,
        verified_budget=(
            verified_budget.result
            if verified_budget is not None
            else None
        ),
    )

    if workflow_model:
        from .workflow import supervisor_context, workflow_version

        payload.workflow_context = supervisor_context(db, chat, payload)
        missing_fields = payload.workflow_context["required_fields"]
        payload.current_question_key = next((key for key in missing_fields if key in ITEM_KEYS), None)

    # 시장 조회 및 모델 호출 전에 기존 챗봇 Row Lock을 해제한다.
    db.rollback()

    as_of_date = (
        datetime.now(UTC) + timedelta(hours=9)
    ).date()

    market = None

    if plan.action == "COMPARE_MARKET" and not workflow_model:
        try:
            if uses_v08(db):
                bind_actor(db, user_id)
            market = load_verified_market(
                db,
                user_id,
                verified_budget,
                scope,
                provider=commute_provider,
                min_sample_count=market_min_samples,
                as_of_date=as_of_date,
            )

        except ApiError as exc:
            # 데이터 미준비 및 외부 통근 서비스 장애만
            # 조회 불가 상태로 전달한다.
            if exc.status not in {503, 504}:
                raise

            market = None

        finally:
            db.rollback()

        if market is None:
            payload.structured_context.verified_market = (
                ModelMarketContext(
                    status="UNAVAILABLE",
                    data=None,
                )
            )

        else:
            payload.structured_context.verified_market = (
                build_model_market_context(market)
            )

    market_ready = (
        market is not None
        and market.is_ready
    )

    if market_ready:
        plan = plan_next_step(
            entries_before,
            budget_limits_ready=True,
            market_comparison_ready=True,
        )

        payload.current_question_key = plan.question_key

        payload.available_actions = [plan.action]

        if plan.question_key is not None:
            payload.available_actions.append(
                plan.question_key
            )

    try:
        result = SupervisorResponse.model_validate(
            provider.respond(payload)
        )

    except ValidationError:
        raise ApiError(
            502,
            "INVALID_MODEL_RESPONSE",
            "추천 모델 응답 형식을 확인할 수 없습니다.",
        ) from None

    # 모델 응답 이후 세션 잠금 및 동시성 재검증
    chat = _lock_chat(
        db,
        user_id,
        chat_id,
    )

    replay = _replay_message(
        db,
        chat,
        body.client_message_id,
        fingerprint,
    )

    if replay is not None:
        return replay

    current_snapshot = (
        chat.context_version,
        chat.last_turn,
        chat.design_id,
    )

    if current_snapshot != snapshot:
        raise ApiError(
            409,
            "CONTEXT_CONFLICT",
            "대화 내용이 변경되었습니다. 다시 시도해 주세요.",
        )

    if workflow_model and workflow_version(db, chat_id) != payload.workflow_context["workflow_version"]:
        raise ApiError(409, "CONTEXT_CONFLICT", "추천 단계가 변경되었습니다. 다시 시도해 주세요.")

    latest_budget = load_verified_budget(
        db,
        user_id,
        chat,
    )

    if latest_budget != verified_budget:
        raise ApiError(
            409,
            "CONTEXT_CONFLICT",
            "예산 계산 정보가 변경되었습니다.",
        )

    # 모델 응답 대기 중 데이터 릴리스 및 설계 변경 확인
    if market is not None:
        verify_market_is_current(
            db,
            user_id,
            market,
            as_of_date=(
                datetime.now(UTC) + timedelta(hours=9)
            ).date(),
        )

    entries = _validate_model_suggestions(
        chat,
        result,
    )

    # 시장 비교가 준비되지 않았는데 희망 월세 확정 단계로
    # 진행하도록 모델이 요청하면 차단한다.
    if (
        not market_ready and not workflow_model
        and result.next_question_key
        == "housing.rent_limit_won"
    ):
        raise ApiError(
            502,
            "INVALID_MODEL_RESPONSE",
            "시장 비교 이전에는 희망 월세 확인 단계로 진행할 수 없습니다.",
        )

    return _persist_message(
        db,
        chat,
        body,
        fingerprint,
        user_content=payload.message.text,
        assistant_content=mask_personal_text(
            result.assistant_message
        ),
        entries=entries,
        needs_clarification=(
            result.next_question_key is not None
        ),
    )


def _validate_model_suggestions(
    chat: ChatSession,
    result: SupervisorResponse,
) -> dict[str, ContextEntry]:
    """모델 응답이 기존 사용자 확정값을 침해하지 않도록 검증한다."""

    try:
        entries = merge_model_suggestions(
            chat.context_entries,
            result.extracted_values,
        )

    except ApiError as exc:
        if exc.status != 422:
            raise

        raise ApiError(
            502,
            "INVALID_MODEL_RESPONSE",
            "모델에서 추출한 조건을 확인할 수 없습니다.",
        ) from None

    for key in (
        result.next_question_key,
        result.target_question_key,
    ):
        if key is not None and key not in ITEM_KEYS:
            raise ApiError(
                502,
                "INVALID_MODEL_RESPONSE",
                "모델의 질문 항목이 올바르지 않습니다.",
            )

    next_key = result.next_question_key

    # 이미 확정한 조건을 모델이 반복 질문하지 못하게 한다.
    if (
        next_key is not None
        and is_confirmed(entries, next_key)
    ):
        raise ApiError(
            502,
            "INVALID_MODEL_RESPONSE",
            "모델이 이미 확인된 조건을 다시 요청했습니다.",
        )

    return entries

def _persist_message(
    db: Session,
    chat: ChatSession,
    body: MessageRequest,
    fingerprint: str,
    *,
    user_content: str,
    assistant_content: str,
    entries: dict[str, ContextEntry],
    needs_clarification: bool,
    assistant_metadata: AssistantPublicMetadata | None = None,
) -> MessageResponse:
    """검증된 대화와 컨텍스트를 동일 트랜잭션에 저장한다."""

    _set_context(
        chat,
        entries,
    )

    chat.last_turn += 1
    chat.updated_at = datetime.now(UTC)

    turn = ChatTurn(
        chat_id=chat.chat_id,
        turn_no=chat.last_turn,

        client_message_id=body.client_message_id,

        input_digest=fingerprint,

        user_content=user_content,
        assistant_content=assistant_content,

        needs_clarification=needs_clarification,

        assistant_metadata=(
            assistant_metadata.model_dump(mode="json")
            if assistant_metadata is not None
            else None
        ),

        created_at=chat.updated_at,
    )

    if uses_v08(db):
        v08.save_turn(db, chat, turn)
    else:
        db.add(turn)
        db.flush()

    result = _message_response(
        turn,
        context_data(
            chat.context_entries,
            chat.context_version,
        ),
    )

    db.commit()

    return result

def _replay_message(db: Session, chat: ChatSession, client_message_id: UUID, fingerprint: str) -> MessageResponse | None:
    previous = repository.turn_for_client_message(db, chat.chat_id, client_message_id)
    if previous is None:
        return None
    if not compare_digest(previous.input_digest, fingerprint):
        raise ApiError(409, "CONTEXT_CONFLICT", "같은 메시지 ID에는 같은 내용을 보내 주세요.")
    return _message_response(previous, context_data(chat.context_entries, chat.context_version))


def list_messages(db: Session, user_id: UUID, chat_id: UUID, limit: int, cursor: str | None,
                  secret: str) -> Page[Message]:
    _require_chat(db, user_id, chat_id)
    after = pagination.message_cursor_position(cursor, user_id, chat_id, secret) if cursor is not None else 0
    turns = repository.message_turns(db, chat_id, after // 2 + 1, (limit + 3) // 2)
    positions = [(2 * turn.turn_no - 1 + offset, message)
                 for turn in turns for offset, message in enumerate(_messages(turn))]
    rows = [(position, message) for position, message in positions if position > after]
    next_cursor = pagination.message_cursor(rows[limit - 1][0], user_id, chat_id, secret) if len(rows) > limit else None
    return Page(items=[message for _, message in rows[:limit]], next_cursor=next_cursor)


def delete_chat(db: Session, user_id: UUID, chat_id: UUID) -> None:
    db.delete(_lock_chat(db, user_id, chat_id))
    db.commit()


def _assistant_reply(missing: list[str]) -> str:
    if missing:
        return f"{missing[0]}을(를) 알려 주세요. 추출한 조건은 확인한 뒤 설계에 반영할 수 있어요."
    return "핵심 정보를 확인해 주세요. 확인한 조건은 독립생활 설계에 반영할 수 있어요."


def _set_context(chat: ChatSession, entries: dict[str, ContextEntry]) -> None:
    if entries != chat.context_entries:
        chat.context_entries = entries
        chat.context_version += 1
        chat.updated_at = datetime.now(UTC)


def _check_version(chat: ChatSession, version: int) -> None:
    if chat.context_version != version:
        raise ApiError(409, "CONTEXT_CONFLICT", "핵심 정보가 변경되었습니다. 최신 값을 조회해 주세요.")


def _require_chat(db: Session, user_id: UUID, chat_id: UUID, *, for_update: bool = False) -> ChatSession:
    chat = repository.owned_chat(db, user_id, chat_id, for_update=for_update)
    if chat is None:
        raise ApiError(404, "CHAT_NOT_FOUND", "대화를 찾을 수 없습니다.")
    return chat


def _lock_chat(db: Session, user_id: UUID, chat_id: UUID) -> ChatSession:
    if uses_v08(db):
        # Model calls release the previous DB transaction. Rebind the authenticated actor for the new one.
        bind_actor(db, user_id)
        return v08.session_for_send(db, user_id, chat_id, lock=True)
    _lock_active_owner(db, user_id)
    return _require_chat(db, user_id, chat_id, for_update=True)


def _chat_data(chat: ChatSession) -> Chat:
    return Chat(chat_id=chat.chat_id, chat_type=chat.chat_type, title=chat.title,
                design_id=chat.design_id, updated_at=as_utc(chat.updated_at))


def _messages(turn: ChatTurn) -> tuple[Message, Message]:
    created_at = as_utc(turn.created_at)

    metadata = {}

    if turn.assistant_metadata is not None:
        try:
            metadata = AssistantPublicMetadata.model_validate(
                turn.assistant_metadata
            ).model_dump()

        except ValidationError:
            raise ApiError(
                500,
                "INVALID_STORED_ASSISTANT_METADATA",
                "저장된 도우미 답변 정보를 확인할 수 없습니다.",
            ) from None

    return (
        Message(
            message_id=turn.user_message_id,
            role="USER",
            content=turn.user_content,
            created_at=created_at,
        ),
        Message(
            message_id=turn.assistant_message_id,
            role="ASSISTANT",
            content=turn.assistant_content,
            created_at=created_at,
            **metadata,
        ),
    )


def _message_response(
    turn: ChatTurn,
    context: ChatContext,
) -> MessageResponse:

    user_message, assistant_message = _messages(turn)

    return MessageResponse(
        user_message=user_message,
        assistant_message=assistant_message,
        context=context,
        needs_clarification=turn.needs_clarification,
        chatbot_type=(
            "ASSISTANT"
            if turn.assistant_metadata is not None
            else None
        ),
        answer_status=assistant_message.answer_status,
        legal_answer_status=assistant_message.legal_answer_status,
        followup_question=assistant_message.followup_question,
    )
