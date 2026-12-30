"""회원 도우미 출처 레지스트리 검증 테스트."""

import json
from datetime import date

import pytest

from backend.app.api.errors import ApiError
from backend.app.modules.chats.assistant_contract import (
    AssistantResponse,
)
from backend.app.modules.chats.assistant_sources import (
    load_source_registry,
    resolve_registered_citations,
)


AS_OF = date(2026, 12, 30)

SOURCE = {
    "source_id": "registered-law-1",
    "title": "테스트 법령",
    "reference": "제1조",
    "url": "https://law.example.test/article/1",
    "effective_date": "2025-01-01",
    "data_status": "AVAILABLE",
}


def make_registry(**changes):
    return json.dumps({
        "chunk-1": {
            **SOURCE,
            **changes,
        },
    })


def make_response(**changes):
    data = {
        "assistant_message": "테스트 답변",
        "intent": "LEGAL_QUESTION",
        "answer_status": "ANSWERED",
        "legal_answer_status": "ANSWERED",
        "needs_clarification": False,
        "citations": ["chunk-1"],
        "evidence": [
            {
                "evidence_id": "chunk-1",
                "effective_date": "2025-01-01",
            },
        ],
        "claim_evidence": [
            {
                "evidence_ids": ["chunk-1"],
            },
        ],
        "index_version": "test-index-v1",
    }

    data.update(changes)

    return AssistantResponse.model_validate(data)


def test_resolve_registered_source():
    citations = resolve_registered_citations(
        make_response(),
        make_registry(),
        as_of=AS_OF,
    )

    assert len(citations) == 1

    assert citations[0].model_dump(
        mode="json"
    ) == SOURCE

    # 내부 검색 ID와 공개 출처 ID는 구분한다.
    assert citations[0].source_id == "registered-law-1"


@pytest.mark.parametrize(
    "registry_json",
    [
        "",
        "{}",
        "{",
        '{"chunk-1": "invalid"}',
    ],
)
def test_invalid_registry(registry_json):
    with pytest.raises(ApiError) as error:
        load_source_registry(registry_json)

    assert error.value.status == 503
    assert error.value.code == (
        "ASSISTANT_SOURCE_UNAVAILABLE"
    )


def test_unknown_source_is_rejected():
    registry = json.dumps({
        "other-chunk": SOURCE,
    })

    with pytest.raises(ApiError) as error:
        resolve_registered_citations(
            make_response(),
            registry,
            as_of=AS_OF,
        )

    assert error.value.status == 502
    assert error.value.code == (
        "INVALID_ASSISTANT_EVIDENCE"
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"effective_date": "2027-01-01"},
        {"effective_date": "2024-01-01"},
        {"url": "http://law.example.test/article/1"},
        {
            "url": (
                "https://user:password@law.example.test/article/1"
            ),
        },
    ],
)
def test_invalid_registered_source(changes):
    with pytest.raises(ApiError) as error:
        resolve_registered_citations(
            make_response(),
            make_registry(**changes),
            as_of=AS_OF,
        )

    assert error.value.status == 502


@pytest.mark.parametrize(
    "status",
    [
        "NO_EVIDENCE",
        "CLARIFICATION_REQUIRED",
    ],
)
def test_non_answered_without_registry(status):
    result = make_response(
        answer_status=status,
        legal_answer_status=status,
        needs_clarification=(
            status == "CLARIFICATION_REQUIRED"
        ),
        citations=[],
        claim_evidence=[],
    )

    citations = resolve_registered_citations(
        result,
        "",
        as_of=AS_OF,
    )

    assert citations == []


def test_registered_date_used_when_model_date_missing():
    result = make_response(
        evidence=[
            {"evidence_id": "chunk-1"},
        ],
    )

    citations = resolve_registered_citations(
        result,
        make_registry(),
        as_of=AS_OF,
    )

    assert citations[0].effective_date == date(
        2025, 1, 1
    )


def test_invalid_evidence_rejected_before_registry():
    result = make_response(evidence=[])

    with pytest.raises(ApiError) as error:
        resolve_registered_citations(
            result,
            make_registry(),
            as_of=AS_OF,
        )

    assert error.value.status == 502


def test_citations_without_legal_status_are_rejected():
    result = make_response(
        legal_answer_status=None,
    )

    with pytest.raises(ApiError) as error:
        resolve_registered_citations(
            result,
            make_registry(),
            as_of=AS_OF,
        )

    assert error.value.status == 502
