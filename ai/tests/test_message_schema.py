import pytest
from pydantic import ValidationError

from app.schemas.message import Message


@pytest.mark.parametrize("role", ["user", "assistant"])
def test_valid_message(role):
    result = Message(
        id="msg-001",
        role=role,
        text="평소 헬스장에 자주 가요.",
    )

    assert result.role == role


def test_invalid_message_role():
    with pytest.raises(ValidationError):
        Message(
            id="msg-001",
            role="invalid",
            text="잘못된 발화 유형",
        )


def test_empty_message_text():
    with pytest.raises(ValidationError):
        Message(
            id="msg-001",
            role="user",
            text="",
        )


def test_empty_message_id():
    with pytest.raises(ValidationError):
        Message(
            id="",
            role="user",
            text="헬스장에 자주 가요.",
        )


def test_missing_message_text():
    with pytest.raises(ValidationError):
        Message(
            id="msg-001",
            role="user",
        )