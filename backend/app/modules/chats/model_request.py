
from .context import context_data

from .model_contract import (
    ModelMessage,
    ModelStructuredContext,
    SupervisorRequest,
)

from .models import ChatSession, ChatTurn
from .privacy import mask_personal_text
from .schemas import DraftInput, MessageRequest
from ..designs.budget_limit_schemas import (
    BudgetLimitResult,
)

MAX_HISTORY_TURNS = 5
MAX_HISTORY_MESSAGE_LENGTH = 1_200


def build_recent_messages(
    turns: list[ChatTurn],
) -> list[ModelMessage]:
    """저장된 대화 이력을 모델 전달 형식으로 변환한다."""

    messages: list[ModelMessage] = []

    ordered = sorted(
        turns,
        key=lambda turn: turn.turn_no,
    )

    for turn in ordered[-MAX_HISTORY_TURNS:]:
        user_text = mask_personal_text(
            turn.user_content
        ).strip()

        assistant_text = mask_personal_text(
            turn.assistant_content
        ).strip()

        if not user_text or not assistant_text:
            continue

        messages.extend(
            [
                ModelMessage(
                    id=str(turn.user_message_id),
                    role="user",
                    text=user_text[
                        :MAX_HISTORY_MESSAGE_LENGTH
                    ],
                ),
                ModelMessage(
                    id=str(turn.assistant_message_id),
                    role="assistant",
                    text=assistant_text[
                        :MAX_HISTORY_MESSAGE_LENGTH
                    ],
                ),
            ]
        )

    return messages


def build_structured_context(
    chat: ChatSession,
    *,
    verified_budget: BudgetLimitResult | None = None,
) -> ModelStructuredContext:
    """저장된 조건, 확인 상태 및 계산 근거를 구성한다."""

    context = context_data(
        chat.context_entries,
        chat.context_version,
    )

    values = context.values.model_dump(
        mode="json",
        exclude_unset=True,
    )

    location = values.get("location")

    if isinstance(location, dict):
        name = location.get("destination_name")

        if isinstance(name, str):
            location["destination_name"] = (
                mask_personal_text(name)
            )

    return ModelStructuredContext(
        values=DraftInput.model_validate(values),
        field_states=context.item_statuses.copy(),
        verified_budget=verified_budget,
    )

def build_supervisor_request(
    chat: ChatSession,
    body: MessageRequest,
    turns: list[ChatTurn],
    *,
    current_question_key: str | None,
    available_actions: list[str],
    verified_budget: BudgetLimitResult | None = None,
) -> SupervisorRequest:
    """추천 Supervisor에 전달할 최종 요청을 구성한다."""

    if any(
        turn.chat_id != chat.chat_id
        or turn.turn_no > chat.last_turn
        for turn in turns
    ):
        raise ValueError(
            "History does not match chat snapshot"
        )

    return SupervisorRequest(
        message=ModelMessage(
            id=str(body.client_message_id),
            role="user",
            text=mask_personal_text(body.content),
        ),

        chat_type="RECOMMEND",

        current_question_key=current_question_key,

        structured_context=build_structured_context(
            chat,
            verified_budget=verified_budget,
        ),

        available_actions=list(
            dict.fromkeys(available_actions)
        ),

        recent_messages=build_recent_messages(
            turns
        ),
    )