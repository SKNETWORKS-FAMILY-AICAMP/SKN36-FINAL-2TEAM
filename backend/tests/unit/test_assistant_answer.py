"""도우미 답변 상태 정합성 검증 테스트."""

import pytest

from backend.app.api.errors import ApiError
from backend.app.modules.chats.assistant_answer import (
    validate_answer_state,
)
from backend.app.modules.chats.assistant_contract import (
    AssistantResponse,
)


def make_response(
    status,
    needs_clarification,
    citations,
):
    return AssistantResponse(
        assistant_message="테스트 답변",
        intent="LEGAL_QUESTION",
        answer_status=status,
        legal_answer_status=status,
        needs_clarification=needs_clarification,
        citations=citations,
    )


@pytest.mark.parametrize(
    "status, needs_clarification, citations",
    [
        ("ANSWERED", False, ["source-1"]),
        ("CLARIFICATION_REQUIRED", True, []),
        ("NO_EVIDENCE", False, []),
    ],
)
def test_valid_answer_state(
    status,
    needs_clarification,
    citations,
):
    """정상적인 답변 상태를 허용한다."""

    result = make_response(
        status,
        needs_clarification,
        citations,
    )

    validate_answer_state(result)


@pytest.mark.parametrize(
    "status, needs_clarification, citations",
    [
        ("ANSWERED", False, []),
        ("ANSWERED", True, ["source-1"]),
        ("CLARIFICATION_REQUIRED", False, []),
        ("CLARIFICATION_REQUIRED", True, ["source-1"]),
        ("NO_EVIDENCE", True, []),
        ("NO_EVIDENCE", False, ["source-1"]),
    ],
)
def test_invalid_answer_state(
    status,
    needs_clarification,
    citations,
):
    """답변 상태와 근거가 일치하지 않으면 거부한다."""

    result = make_response(
        status,
        needs_clarification,
        citations,
    )

    with pytest.raises(ApiError) as error:
        validate_answer_state(result)

    assert error.value.status == 502
    assert error.value.code == "INVALID_ASSISTANT_ANSWER"