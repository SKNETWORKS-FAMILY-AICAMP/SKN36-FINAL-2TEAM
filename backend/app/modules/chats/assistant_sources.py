"""회원 도우미의 등록된 출처 조회 및 인용 검증."""

from datetime import date

from pydantic import TypeAdapter, ValidationError

from ...api.errors import ApiError
from ..legal.guest import LegalCitation

from .assistant_contract import AssistantResponse, EvidenceId
from .assistant_answer import evidence_answer_status
from .assistant_evidence import (
    invalid_evidence,
    validate_evidence_links,
)


_registry_adapter = TypeAdapter(
    dict[EvidenceId, LegalCitation]
)


def load_source_registry(
    registry_json: str,
) -> dict[str, LegalCitation]:
    """운영자가 관리하는 출처 레지스트리를 검증한다."""

    try:
        registry = _registry_adapter.validate_json(
            registry_json
        )

    except ValidationError:
        raise ApiError(
            503,
            "ASSISTANT_SOURCE_UNAVAILABLE",
            "검증된 출처 정보가 준비되지 않았습니다.",
        ) from None

    if not registry:
        raise ApiError(
            503,
            "ASSISTANT_SOURCE_UNAVAILABLE",
            "검증된 출처 정보가 준비되지 않았습니다.",
        )

    return registry


def resolve_registered_citations(
    result: AssistantResponse,
    registry_json: str,
    *,
    as_of: date,
) -> list[LegalCitation]:
    """모델의 인용 ID를 등록된 공개 출처 객체로 변환한다."""

    validate_evidence_links(
        result,
        as_of=as_of,
    )

    # 답변이 확정되지 않은 경우 출처를 반환하지 않는다.
    if evidence_answer_status(result) != "ANSWERED":
        if result.citations or result.claim_evidence:
            raise invalid_evidence()

        return []

    registry = load_source_registry(
        registry_json
    )

    retrieved = {
        item.evidence_id: item
        for item in result.evidence
    }

    citations: list[LegalCitation] = []

    for evidence_id in result.citations:
        source = registry.get(evidence_id)

        # 모델이 주장하는 정보만으로 출처를 생성하지 않는다.
        if source is None:
            raise invalid_evidence()

        if source.effective_date > as_of:
            raise invalid_evidence()

        if (
            source.url.scheme != "https"
            or source.url.username
            or source.url.password
        ):
            raise invalid_evidence()

        reported_date = retrieved[evidence_id].effective_date

        # 모델 검색 근거와 등록된 출처의 시행일을 대조한다.
        if (
            reported_date is not None
            and reported_date != source.effective_date
        ):
            raise invalid_evidence()

        citations.append(
            source.model_copy(deep=True)
        )

    return citations
