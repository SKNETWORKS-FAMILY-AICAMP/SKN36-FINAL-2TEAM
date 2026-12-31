from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, Field, HttpUrl, StringConstraints, TypeAdapter, ValidationError

from ...api.errors import ApiError
from ...integrations.assistant_tools import call_assistant
from ...integrations.model_http import ModelHttpClient
from ...integrations.model_tool import ToolStatus
from ..chats.privacy import mask_personal_text
from ..designs.schemas import DesignInput


Status = Literal["ANSWERED", "CLARIFICATION_REQUIRED", "NO_EVIDENCE"]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]
EvidenceId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]


class GuestLegalRequest(DesignInput):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class LegalCitation(DesignInput):
    source_id: EvidenceId
    title: Text
    reference: Text
    url: HttpUrl
    effective_date: date
    data_status: Literal["AVAILABLE"] = "AVAILABLE"


class GuestLegalResponse(DesignInput):
    answer: Text
    answer_status: Status
    citations: list[LegalCitation]
    needs_clarification: bool
    followup_question: Text | None = None
    warnings: list[str]


class LegalToolInput(DesignInput):
    question: str
    safe_context: dict[str, str] = Field(default_factory=dict)
    as_of_date: date


class RetrievedEvidence(BaseModel):
    evidence_id: EvidenceId
    effective_date: date | None = None


class ClaimEvidence(BaseModel):
    evidence_ids: Annotated[list[EvidenceId], Field(min_length=1, max_length=20)]


class LegalToolOutput(DesignInput):
    legal_answer_status: Status
    answer: Text
    citations: Annotated[list[EvidenceId], Field(max_length=20)]
    evidence: Annotated[list[RetrievedEvidence], Field(max_length=100)]
    followup_question: Text | None
    index_version: EvidenceId | None
    claim_evidence: Annotated[list[ClaimEvidence], Field(max_length=50)]


def ask_guest_legal(
    body: GuestLegalRequest, client: ModelHttpClient | None, registry_json: str, *, request_id: str, as_of: date,
) -> GuestLegalResponse:
    try:
        registry = TypeAdapter(dict[EvidenceId, LegalCitation]).validate_json(registry_json)
    except ValidationError:
        raise ApiError(503, "LEGAL_DATA_UNAVAILABLE", "검증된 법률 출처가 준비되지 않았습니다.") from None
    if not registry or client is None:
        raise ApiError(503, "LEGAL_DATA_UNAVAILABLE", "법률 검색 서비스가 준비되지 않았습니다.")

    result = call_assistant(
        client, LegalToolInput(question=mask_personal_text(body.question), as_of_date=as_of),
        LegalToolOutput, request_id,
    )
    data = result.data
    if result.status == "NO_DATA" and data is None:
        return _no_evidence()
    if data is None:
        raise _invalid_evidence()
    if data.legal_answer_status != "ANSWERED":
        if data.citations or data.claim_evidence:
            raise _invalid_evidence()
        if data.legal_answer_status == "NO_EVIDENCE":
            if result.status not in {"OK", "PARTIAL", "NO_DATA"}:
                raise _invalid_evidence()
            return _no_evidence()
        if data.followup_question is None or result.status not in {"OK", "PARTIAL", "NEEDS_INPUT"}:
            raise _invalid_evidence()
        return GuestLegalResponse(
            answer="답변하려면 상황을 조금 더 확인해야 합니다.", answer_status="CLARIFICATION_REQUIRED",
            citations=[], needs_clarification=True, followup_question=mask_personal_text(data.followup_question), warnings=[],
        )
    sources = _verified_citations(data, result.status, registry, as_of)
    return GuestLegalResponse(
        answer=mask_personal_text(data.answer), answer_status="ANSWERED", citations=sources,
        needs_clarification=False, warnings=["계약 내용에 따라 적용 여부가 달라질 수 있습니다."],
    )


def _verified_citations(
    data: LegalToolOutput, status: ToolStatus, registry: dict[str, LegalCitation], as_of: date,
) -> list[LegalCitation]:
    retrieved = _validate_model_citations(data, status)
    sources = []
    for key in dict.fromkeys(data.citations):
        citation = registry.get(key)
        if (citation is None or citation.effective_date > as_of
                or (retrieved[key] is not None and retrieved[key] != citation.effective_date)
                or citation.url.scheme != "https"
                or citation.url.username or citation.url.password):
            raise _invalid_evidence()
        sources.append(citation)
    return sources


def _validate_model_citations(data: LegalToolOutput, status: ToolStatus) -> dict[str, date | None]:
    ids = set(data.citations)
    retrieved: dict[str, date | None] = {}
    for evidence in data.evidence:
        if evidence.evidence_id in retrieved and retrieved[evidence.evidence_id] != evidence.effective_date:
            raise _invalid_evidence()
        retrieved[evidence.evidence_id] = evidence.effective_date
    if (
        status not in {"OK", "PARTIAL"} or not ids or not data.claim_evidence or data.index_version is None
        or not ids <= retrieved.keys()
        or any(not set(claim.evidence_ids) <= ids for claim in data.claim_evidence)
    ):
        raise _invalid_evidence()
    return retrieved


def _invalid_evidence() -> ApiError:
    return ApiError(502, "INVALID_LEGAL_EVIDENCE", "법률 답변의 근거를 확인할 수 없습니다.")


def _no_evidence() -> GuestLegalResponse:
    return GuestLegalResponse(
        answer="현재 확인할 수 있는 근거가 부족합니다.", answer_status="NO_EVIDENCE", citations=[],
        needs_clarification=False, warnings=["근거 자료 확인이 필요합니다."],
    )
