"""회원 도우미 모델의 검색 근거 정합성을 검증한다."""

from datetime import date

from ...api.errors import ApiError
from .assistant_contract import AssistantResponse
from .assistant_answer import evidence_answer_status


def invalid_evidence() -> ApiError:
    """검증할 수 없는 답변 근거에 대한 공통 오류."""

    return ApiError(
        502,
        "INVALID_ASSISTANT_EVIDENCE",
        "도우미 답변의 근거를 확인할 수 없습니다.",
    )


def validate_evidence_links(
    result: AssistantResponse,
    *,
    as_of: date,
) -> None:
    """인용 ID와 검색 결과 및 주장별 근거를 대조한다."""

    status = evidence_answer_status(result)

    if status in {
        "NO_EVIDENCE",
        "CLARIFICATION_REQUIRED",
    }:
        if result.citations or result.claim_evidence:
            raise invalid_evidence()

        return

    if status != "ANSWERED":
        return

    citation_ids = set(result.citations)

    # 답변 근거 및 검색 인덱스 버전은 필수이다.
    if (
        not citation_ids
        or not result.evidence
        or not result.claim_evidence
        or result.index_version is None
    ):
        raise invalid_evidence()

    if len(citation_ids) != len(result.citations):
        raise invalid_evidence()

    retrieved = {}

    for evidence in result.evidence:
        if evidence.evidence_id in retrieved:
            raise invalid_evidence()

        retrieved[evidence.evidence_id] = (
            evidence.effective_date
        )

    # 모든 인용 ID가 검색 근거에 존재해야 한다.
    if not citation_ids <= retrieved.keys():
        raise invalid_evidence()

    # 기준일 이후 효력이 발생하는 근거는 사용할 수 없다.
    for citation_id in citation_ids:
        effective_date = retrieved[citation_id]

        if (
            effective_date is not None
            and effective_date > as_of
        ):
            raise invalid_evidence()

    covered_ids = set()

    for claim in result.claim_evidence:
        claim_ids = set(claim.evidence_ids)

        if not claim_ids <= citation_ids:
            raise invalid_evidence()

        covered_ids.update(claim_ids)

    # 모든 인용 근거가 주장별 매핑에 포함되어야 한다.
    if covered_ids != citation_ids:
        raise invalid_evidence()
