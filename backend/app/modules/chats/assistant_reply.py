"""검증된 도우미 모델 응답의 공개 변환."""

from dataclasses import dataclass
from datetime import date

from ...api.errors import ApiError

from .assistant_answer import (
    evidence_answer_status,
    invalid_answer,
    validate_answer_state,
)
from .assistant_contract import AssistantResponse
from .assistant_evidence import invalid_evidence
from .assistant_public import AssistantPublicMetadata
from .assistant_sources import resolve_registered_citations
from .privacy import mask_personal_text


@dataclass(frozen=True)
class PublicAssistantReply:
    content: str
    needs_clarification: bool
    metadata: AssistantPublicMetadata


def resolve_public_reply(
    result: AssistantResponse,
    registry_json: str,
    *,
    as_of: date,
    policy_registry_json: str = "",
) -> PublicAssistantReply:
    """답변 유형별 검증 및 공개 응답 변환."""

    validate_answer_state(result)

    status = evidence_answer_status(result)
    legal_status = result.legal_answer_status

    if status is not None and result.answer_status != status:
        raise invalid_answer()

    if status is None and (
        result.citations or result.claim_evidence
    ):
        raise invalid_evidence()

    if status == "NO_EVIDENCE":
        resolve_registered_citations(
            result,
            registry_json,
            as_of=as_of,
        )

        return PublicAssistantReply(
            content="확인 가능한 근거가 부족하여 답변하기 어렵습니다.",
            needs_clarification=False,
            metadata=AssistantPublicMetadata(
                answer_status="NO_EVIDENCE",
                legal_answer_status=legal_status,
                warnings=["추가 근거 자료 확인이 필요합니다."],
            ),
        )

    if (
        status == "CLARIFICATION_REQUIRED"
        or result.needs_clarification
    ):
        resolve_registered_citations(
            result,
            registry_json,
            as_of=as_of,
        )

        question = (
            "정확한 답변을 위해 질문 상황을 "
            "조금 더 자세히 알려 주세요."
        )

        return PublicAssistantReply(
            content=question,
            needs_clarification=True,
            metadata=AssistantPublicMetadata(
                answer_status="CLARIFICATION_REQUIRED",
                legal_answer_status=legal_status,
                followup_question=question,
            ),
        )

    if status != "ANSWERED":
        raise ApiError(
            503,
            "ASSISTANT_VALIDATION_UNAVAILABLE",
            "해당 유형의 답변 검증 기능이 준비되지 않았습니다.",
        )

    intent = result.intent

    if intent == "POLICY_QUESTION":
        # 정책과 법률 출처 레지스트리를 분리한다.
        if not policy_registry_json.strip():
            raise ApiError(
                503,
                "ASSISTANT_VALIDATION_UNAVAILABLE",
                "검증된 정책 출처 정보가 준비되지 않았습니다.",
            )

        citations = resolve_registered_citations(
            result,
            policy_registry_json,
            as_of=as_of,
        )

        # 미확인 조건을 임의로 충족했다고 판단하지 않는다.
        content = (
            "등록된 정책 출처를 확인해 주세요. "
            "현재 정보만으로 신청 자격이나 모집 여부를 "
            "확정할 수 없습니다."
        )

        warnings = [
            "신청 자격: 미확인(UNKNOWN)",
            "모집 기간과 자격 요건은 공식 공고를 확인해 주세요.",
        ]

    elif intent == "CONTRACT_QUESTION":
        citations = resolve_registered_citations(
            result,
            registry_json,
            as_of=as_of,
        )

        # V08: 위험 등급이나 계약 안전 여부를 확정하지 않는다.
        content = (
            "등록된 관련 법률 근거를 참고해 주세요. "
            "실제 계약 조항, 특약 및 계약 조건은 "
            "별도로 확인해야 합니다."
        )

        warnings = [
            "개별 계약의 효력이나 안전 여부는 확정하지 않습니다.",
            "계약 조건에 따라 법률 적용 여부가 달라질 수 있습니다.",
        ]

    elif intent == "LEGAL_QUESTION":
        citations = resolve_registered_citations(
            result,
            registry_json,
            as_of=as_of,
        )

        content = mask_personal_text(
            result.assistant_message
        )

        warnings = [
            "실제 계약 내용에 따라 적용 여부가 달라질 수 있습니다.",
            "출처의 원문 및 최신 시행 정보를 확인해 주세요.",
        ]

    else:
        raise ApiError(
            503,
            "ASSISTANT_VALIDATION_UNAVAILABLE",
            "해당 유형의 답변 검증 기능이 준비되지 않았습니다.",
        )

    return PublicAssistantReply(
        content=content,
        needs_clarification=False,
        metadata=AssistantPublicMetadata(
            answer_status="ANSWERED",
            legal_answer_status=legal_status,
            citations=citations,
            warnings=warnings,
        ),
    )
