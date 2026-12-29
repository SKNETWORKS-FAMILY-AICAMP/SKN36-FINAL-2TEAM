
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from sqlalchemy import (
    BLANK_SCHEMA,
    MetaData,
    create_engine,
    event,
)
from sqlalchemy.orm import Session
from backend.app.modules.account.models import User

from backend.app.modules.designs.models import (
    Design,
    DesignRevision,
)
from backend.app.modules.chats.model_request import (
    MAX_HISTORY_MESSAGE_LENGTH,
    build_recent_messages,
    build_structured_context,
    build_supervisor_request,
)

from backend.app.modules.chats.models import (
    ChatSession,
    ChatTurn,
)

from backend.app.modules.chats.repository import (
    recent_message_turns,
)

from backend.app.modules.chats.schemas import (
    MessageRequest,
)


@pytest.fixture
def chat():
    return ChatSession(
        chat_id=uuid4(),
        user_id=uuid4(),
        chat_type="RECOMMENDATION",
        title="독립생활 추천 테스트",
        updated_at=datetime.now(UTC),
        context_version=3,
        last_turn=7,
        context_entries={
            "monthly_income": {
                "status": "CONFIRMED",
                "value": 3_000_000,
            },
            "savings_goal_won": {
                "status": "SUGGESTED",
                "value": 0,
            },
            "assets": {
                "status": "DELETED",
                "value": None,
            },
        },
    )


def make_turn(
    chat_id,
    turn_no,
    *,
    user_text=None,
    assistant_text=None,
):
    return ChatTurn(
        chat_id=chat_id,
        turn_no=turn_no,
        client_message_id=uuid4(),
        input_digest="a" * 64,
        user_message_id=uuid4(),
        assistant_message_id=uuid4(),
        user_content=(
            user_text
            if user_text is not None
            else f"사용자 발화 {turn_no}"
        ),
        assistant_content=(
            assistant_text
            if assistant_text is not None
            else f"챗봇 응답 {turn_no}"
        ),
        needs_clarification=True,
        created_at=datetime.now(UTC),
    )


def test_recent_messages_are_chronological(chat):
    turns = [
        make_turn(chat.chat_id, 3),
        make_turn(chat.chat_id, 1),
        make_turn(chat.chat_id, 2),
    ]

    result = build_recent_messages(turns)

    assert [message.text for message in result] == [
        "사용자 발화 1",
        "챗봇 응답 1",
        "사용자 발화 2",
        "챗봇 응답 2",
        "사용자 발화 3",
        "챗봇 응답 3",
    ]


def test_only_five_recent_turns_are_used(chat):
    turns = [
        make_turn(chat.chat_id, number)
        for number in range(1, 8)
    ]

    result = build_recent_messages(turns)

    assert len(result) == 10
    assert result[0].text == "사용자 발화 3"
    assert result[-1].text == "챗봇 응답 7"


def test_history_masks_personal_information(chat):
    turn = make_turn(
        chat.chat_id,
        1,
        user_text="연락처는 010-1234-5678입니다.",
        assistant_text="이메일은 sample@example.com입니다.",
    )

    result = build_recent_messages([turn])

    assert "010-1234-5678" not in result[0].text
    assert "sample@example.com" not in result[1].text

    assert "[가림]" in result[0].text
    assert "[가림]" in result[1].text


def test_history_message_length_is_limited(chat):
    turn = make_turn(
        chat.chat_id,
        1,
        user_text="가" * 20_000,
        assistant_text="나" * 20_000,
    )

    result = build_recent_messages([turn])

    assert all(
        len(message.text)
        <= MAX_HISTORY_MESSAGE_LENGTH
        for message in result
    )


def test_structured_context_preserves_field_states(chat):
    result = build_structured_context(chat)

    values = result.values.model_dump(
        exclude_unset=True
    )

    assert values["monthly_income"] == 3_000_000
    assert values["savings_goal_won"] == 0
    assert "assets" not in values

    assert result.field_states == {
        "monthly_income": "CONFIRMED",
        "savings_goal_won": "SUGGESTED",
        "assets": "DELETED",
    }


def test_context_masks_destination_name(chat):
    chat.context_entries = {
        **chat.context_entries,
        "location.destination_name": {
            "status": "CONFIRMED",
            "value": "직장 연락처 010-1234-5678",
        },
    }

    result = build_structured_context(chat)

    assert result.values.location is not None

    name = result.values.location.destination_name

    assert name is not None
    assert "010-1234-5678" not in name
    assert "[가림]" in name


def test_build_supervisor_request(chat):
    body = MessageRequest(
        content="생활비는 월 100만 원입니다.",
        client_message_id=uuid4(),
        context_version=3,
    )

    turns = [
        make_turn(chat.chat_id, 1),
        make_turn(chat.chat_id, 2),
    ]

    result = build_supervisor_request(
        chat,
        body,
        turns,
        current_question_key="monthly_expenses_won",
        available_actions=[
            "monthly_expenses_won",
            "savings_goal_won",
            "monthly_expenses_won",
        ],
    )

    assert result.chat_type == "RECOMMEND"

    assert result.message.id == str(
        body.client_message_id
    )

    assert result.message.role == "user"
    assert result.message.text == body.content

    assert result.current_question_key == (
        "monthly_expenses_won"
    )

    assert result.available_actions == [
        "monthly_expenses_won",
        "savings_goal_won",
    ]

    assert len(result.recent_messages) == 4

    assert (
        result.structured_context.values.monthly_income
        == 3_000_000
    )


def test_current_message_is_masked(chat):
    body = MessageRequest(
        content="제 이메일은 sample@example.com입니다.",
        client_message_id=uuid4(),
    )

    result = build_supervisor_request(
        chat,
        body,
        [],
        current_question_key=None,
        available_actions=[],
    )

    assert "sample@example.com" not in result.message.text
    assert "[가림]" in result.message.text


@pytest.mark.parametrize(
    "invalid_history",
    ["different_chat", "future_turn"],
)
def test_rejects_history_outside_chat_snapshot(
    chat,
    invalid_history,
):
    body = MessageRequest(
        content="생활비는 100만 원이에요.",
        client_message_id=uuid4(),
    )

    if invalid_history == "different_chat":
        turns = [
            make_turn(uuid4(), 1)
        ]

    else:
        turns = [
            make_turn(
                chat.chat_id,
                chat.last_turn + 1,
            )
        ]

    with pytest.raises(
        ValueError,
        match="History does not match chat snapshot",
    ):
        build_supervisor_request(
            chat,
            body,
            turns,
            current_question_key=None,
            available_actions=[],
        )


@pytest.fixture
def history_db():
    """외래 키 의존성을 포함한 SQLite 테스트 DB를 구성한다."""

    engine = create_engine(
        "sqlite:///:memory:",
        execution_options={
            "schema_translate_map": {
                "account": None,
                "design": None,
                "contract": None,
            }
        },
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, record):
        connection.execute("PRAGMA foreign_keys=ON")

    metadata = MetaData()

    # 대화 테이블이 참조하는 ORM 테이블을 함께 등록한다.
    models = (
        User,
        Design,
        DesignRevision,
        ChatSession,
        ChatTurn,
    )

    for model in models:
        model.__table__.to_metadata(
            metadata,
            schema=None,
            referred_schema_fn=lambda *_: BLANK_SCHEMA,
        )

    try:
        metadata.create_all(engine)

        with Session(engine) as db:
            yield db

    finally:
        engine.dispose()

def test_repository_returns_recent_snapshot_turns(
    history_db,
    chat,
):
    other_user_id = uuid4()
    other_chat_id = uuid4()

    # 외래 키가 참조할 테스트용 회원을 먼저 생성한다.
    history_db.add_all(
        [
            User(user_id=chat.user_id),
            User(user_id=other_user_id),
        ]
    )

    history_db.flush()

    history_db.add(chat)

    history_db.add(
        ChatSession(
            chat_id=other_chat_id,
            user_id=other_user_id,
            chat_type="RECOMMENDATION",
            title="다른 회원의 대화",
            updated_at=datetime.now(UTC),
            context_version=1,
            last_turn=1,
            context_entries={},
        )
    )

    history_db.flush()

    # 현재 스냅샷 이후의 메시지도 포함하여 테스트한다.
    history_db.add_all(
        [
            make_turn(chat.chat_id, number)
            for number in range(1, 9)
        ]
    )

    # 다른 회원의 대화는 조회 결과에 포함되면 안 된다.
    history_db.add(
        make_turn(other_chat_id, 1)
    )

    history_db.flush()

    result = recent_message_turns(
        history_db,
        chat.chat_id,
        last_turn=7,
        limit=5,
    )

    assert [
        turn.turn_no
        for turn in result
    ] == [3, 4, 5, 6, 7]

    assert all(
        turn.chat_id == chat.chat_id
        for turn in result
    )

@pytest.mark.parametrize(
    "limit",
    [0, -1, 6, True],
)
def test_repository_rejects_invalid_history_limit(
    history_db,
    chat,
    limit,
):
    with pytest.raises(ValueError):
        recent_message_turns(
            history_db,
            chat.chat_id,
            last_turn=7,
            limit=limit,
        )

def test_repository_returns_empty_history(
    history_db,
    chat,
):
    assert recent_message_turns(
        history_db,
        chat.chat_id,
        last_turn=0,
    ) == []