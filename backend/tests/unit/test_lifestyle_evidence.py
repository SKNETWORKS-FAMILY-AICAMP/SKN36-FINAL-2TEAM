
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from pydantic import ValidationError

from backend.app.api.errors import ApiError

from backend.app.modules.designs import lifestyle_evidence

from backend.app.modules.designs.lifestyle_contract import (
    ALLOWED_LIFESTYLE_TYPES,
    LifestyleMessage,
)

from backend.app.modules.designs.lifestyle_evidence import (
    build_classification_input,
    load_lifestyle_messages,
    validate_classification_result,
)


@pytest.fixture
def payload():

    messages = [
        LifestyleMessage(
            id="m1",
            role="user",
            text="퇴근 후 운동을 자주 합니다.",
        ),
        LifestyleMessage(
            id="m2",
            role="user",
            text="집에서 고양이를 키웁니다.",
        ),
    ]

    return build_classification_input(
        messages,
        "commute",
    )


@pytest.fixture
def model_result():
    return {
        "candidates": [
            {
                "type": "health",
                "evidence_message_ids": ["m1"],
                "rationale": "운동 선호",
            },
            {
                "type": "pet",
                "evidence_message_ids": ["m2"],
                "rationale": "반려동물 시설 선호",
            },
        ],
        "missing_categories": ["food"],
        "followup_question": "외식을 자주 하시나요?",
    }


def test_supported_lifestyle_types():

    assert len(ALLOWED_LIFESTYLE_TYPES) == 10

    assert len(set(ALLOWED_LIFESTYLE_TYPES)) == 10


def test_classification_input_preserves_priority(
    payload,
):
    assert payload.explicit_priority == "commute"

    assert len(payload.messages) == 2

    assert len(payload.allowed_types) == 10


def test_empty_messages_require_input():

    with pytest.raises(ApiError) as error:

        build_classification_input(
            [],
            None,
        )

    assert error.value.status == 422

    assert error.value.code == (
        "LIFESTYLE_INPUT_REQUIRED"
    )


def test_assistant_messages_are_rejected():

    with pytest.raises(ValidationError):

        LifestyleMessage(
            id="m1",
            role="assistant",
            text="건강관리형을 추천합니다.",
        )


def test_valid_classification(
    payload,
    model_result,
):
    result = validate_classification_result(
        payload,
        model_result,
    )

    assert [
        item.type for item in result.candidates
    ] == [
        "health",
        "pet",
    ]

    assert result.missing_categories == ["food"]


def test_fabricated_message_id_is_rejected(
    payload,
    model_result,
):
    model_result["candidates"][0][
        "evidence_message_ids"
    ] = ["fabricated-message"]

    with pytest.raises(ApiError) as error:

        validate_classification_result(
            payload,
            model_result,
        )

    assert error.value.status == 502

    assert error.value.code == (
        "INVALID_LIFESTYLE_EVIDENCE"
    )


def test_unknown_lifestyle_type_is_rejected(
    payload,
    model_result,
):
    model_result["candidates"][0]["type"] = (
        "unknown"
    )

    with pytest.raises(ApiError) as error:

        validate_classification_result(
            payload,
            model_result,
        )

    assert error.value.code == (
        "INVALID_LIFESTYLE_RESPONSE"
    )


def test_duplicate_candidates_are_rejected(
    payload,
    model_result,
):
    model_result["candidates"].append(
        model_result["candidates"][0].copy()
    )

    with pytest.raises(ApiError) as error:

        validate_classification_result(
            payload,
            model_result,
        )

    assert error.value.code == (
        "INVALID_LIFESTYLE_RESPONSE"
    )


def test_maximum_three_candidates(
    payload,
    model_result,
):
    model_result["candidates"].extend([
        {
            "type": "home",
            "evidence_message_ids": ["m1"],
            "rationale": "집 중심 생활",
        },
        {
            "type": "rest",
            "evidence_message_ids": ["m2"],
            "rationale": "휴식 선호",
        },
    ])

    with pytest.raises(ApiError) as error:

        validate_classification_result(
            payload,
            model_result,
        )

    assert error.value.code == (
        "INVALID_LIFESTYLE_RESPONSE"
    )


def test_no_candidates_does_not_fabricate_type(
    payload,
    model_result,
):
    model_result["candidates"] = []

    result = validate_classification_result(
        payload,
        model_result,
    )

    assert result.candidates == []

    assert result.followup_question is not None


def test_empty_evidence_is_rejected(
    payload,
    model_result,
):
    model_result["candidates"][0][
        "evidence_message_ids"
    ] = []

    with pytest.raises(ApiError) as error:

        validate_classification_result(
            payload,
            model_result,
        )

    assert error.value.status == 502


def test_unknown_facility_category_is_rejected(
    payload,
    model_result,
):
    model_result["missing_categories"] = [
        "unknown_category",
    ]

    with pytest.raises(ApiError) as error:

        validate_classification_result(
            payload,
            model_result,
        )

    assert error.value.status == 502


def test_duplicate_message_ids_are_rejected(
    payload,
):
    messages = [
        payload.messages[0],
        payload.messages[0],
    ]

    with pytest.raises(ValidationError):

        build_classification_input(
            messages,
            None,
        )


def test_only_user_messages_are_loaded(
    monkeypatch,
):
    db = Mock()

    owner_id = uuid4()
    design_id = uuid4()
    chat_id = uuid4()
    message_id = uuid4()

    chat = SimpleNamespace(
        design_id=design_id,
        chat_type="RECOMMENDATION",
        last_turn=1,
    )

    find_chat = Mock(return_value=chat)

    monkeypatch.setattr(
        lifestyle_evidence,
        "owned_chat",
        find_chat,
    )

    turns = Mock(
        return_value=[
            SimpleNamespace(
                user_message_id=message_id,
                user_content=(
                    "운동을 좋아합니다. "
                    "sample@example.com"
                ),
                assistant_content=(
                    "차량 이용을 선호합니다."
                ),
            ),
        ],
    )

    monkeypatch.setattr(
        lifestyle_evidence,
        "recent_message_turns",
        turns,
    )

    messages = load_lifestyle_messages(
        db,
        owner_id,
        design_id,
        chat_id,
    )

    assert len(messages) == 1
    assert messages[0].id == str(message_id)
    assert messages[0].role == "user"

    assert "[가림]" in messages[0].text

    assert "sample@example.com" not in (
        messages[0].text
    )

    assert "차량 이용" not in messages[0].text

    find_chat.assert_called_once_with(
        db,
        owner_id,
        chat_id,
    )

    turns.assert_called_once_with(
        db,
        chat_id,
        last_turn=1,
        limit=5,
    )


@pytest.mark.parametrize(
    "invalid_chat",
    [
        "not_owned",
        "other_design",
        "contract_chat",
    ],
)
def test_invalid_chat_cannot_be_analyzed(
    monkeypatch,
    invalid_chat,
):
    design_id = uuid4()

    chat = SimpleNamespace(
        design_id=design_id,
        chat_type="RECOMMENDATION",
        last_turn=1,
    )

    if invalid_chat == "not_owned":
        chat = None

    elif invalid_chat == "other_design":
        chat.design_id = uuid4()

    else:
        chat.chat_type = "CONTRACT"

    monkeypatch.setattr(
        lifestyle_evidence,
        "owned_chat",
        Mock(return_value=chat),
    )

    turns = Mock()

    monkeypatch.setattr(
        lifestyle_evidence,
        "recent_message_turns",
        turns,
    )

    with pytest.raises(ApiError) as error:

        load_lifestyle_messages(
            Mock(),
            uuid4(),
            design_id,
            uuid4(),
        )

    assert error.value.status == 404
    assert error.value.code == "CHAT_NOT_FOUND"
    turns.assert_not_called()
