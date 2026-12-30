"""회원 도우미 검색 근거 정합성 검증 테스트."""

from datetime import date

import pytest

from backend.app.api.errors import ApiError
from backend.app.modules.chats.assistant_contract import (
    AssistantResponse,
)
from backend.app.modules.chats.assistant_evidence import (
    validate_evidence_links,
)


AS_OF = date(2026, 12, 30)


def make_response(**overrides):
    data = {
        "assistant_message": "테스트 답변",
        "intent": "LEGAL_QUESTION",
        "answer_status": "ANSWERED",
        "legal_answer_status": "ANSWERED",
        "needs_clarification": False,

        "citations": ["source-1"],

        "evidence": [
            {
                "evidence_id": "source-1",
                "effective_date": "2025-01-01",
            },
        ],

        "claim_evidence": [
            {
                "evidence_ids": ["source-1"],
            },
        ],

        "index_version": "test-v1",
    }

    data.update(overrides)

    return AssistantResponse.model_validate(data)


def test_valid_evidence_links():
    result = make_response()

    validate_evidence_links(
        result,
        as_of=AS_OF,
    )


@pytest.mark.parametrize(
    "changes",
    [
        # 검색 근거 누락
        {"evidence": []},

        # 주장별 근거 누락
        {"claim_evidence": []},

        # 인덱스 버전 누락
        {"index_version": None},

        # 존재하지 않는 인용 ID
        {"citations": ["unknown-source"]},

        # 중복 인용 ID
        {"citations": ["source-1", "source-1"]},

        # 미래 시행 근거
        {
            "evidence": [
                {
                    "evidence_id": "source-1",
                    "effective_date": "2027-01-01",
                },
            ],
        },

        # 주장에 연결된 근거 불일치
        {
            "claim_evidence": [
                {
                    "evidence_ids": ["unknown-source"],
                },
            ],
        },

        # 중복 검색 근거 ID
        {
            "evidence": [
                {"evidence_id": "source-1"},
                {"evidence_id": "source-1"},
            ],
        },

        # 주장에 연결되지 않은 인용 ID
        {
            "citations": ["source-1", "source-2"],
            "evidence": [
                {"evidence_id": "source-1"},
                {"evidence_id": "source-2"},
            ],
        },
    ],
)
def test_invalid_evidence_links(changes):
    result = make_response(**changes)

    with pytest.raises(ApiError) as error:
        validate_evidence_links(
            result,
            as_of=AS_OF,
        )

    assert error.value.status == 502
    assert error.value.code == (
        "INVALID_ASSISTANT_EVIDENCE"
    )


@pytest.mark.parametrize(
    "status",
    [
        "NO_EVIDENCE",
        "CLARIFICATION_REQUIRED",
    ],
)
def test_non_answered_status_without_citations(status):
    result = make_response(
        answer_status=status,
        legal_answer_status=status,
        needs_clarification=(
            status == "CLARIFICATION_REQUIRED"
        ),
        citations=[],
        claim_evidence=[],
    )

    validate_evidence_links(
        result,
        as_of=AS_OF,
    )


@pytest.mark.parametrize(
    "status",
    [
        "NO_EVIDENCE",
        "CLARIFICATION_REQUIRED",
    ],
)
def test_non_answered_status_rejects_citations(status):
    result = make_response(
        answer_status=status,
        legal_answer_status=status,
        needs_clarification=(
            status == "CLARIFICATION_REQUIRED"
        ),
    )

    with pytest.raises(ApiError) as error:
        validate_evidence_links(
            result,
            as_of=AS_OF,
        )

    assert error.value.status == 502