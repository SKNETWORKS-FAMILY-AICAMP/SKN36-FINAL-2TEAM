"""도우미 모델의 답변 상태 및 응답 정합성을 검증한다."""

from ...api.errors import ApiError
from .assistant_contract import (
    AssistantResponse,
    LegalAnswerStatus,
)


def evidence_answer_status(
    result: AssistantResponse,
) -> LegalAnswerStatus | None:
    # 법률 상태와 일반 답변 상태를 구분한다.
    if result.legal_answer_status is not None:
        return result.legal_answer_status

    if result.intent in {
        "POLICY_QUESTION",
        "CONTRACT_QUESTION",
    }:
        if result.answer_status == "ANSWERED":
            return "ANSWERED"

        if result.answer_status == "NO_EVIDENCE":
            return "NO_EVIDENCE"

        if result.answer_status == "CLARIFICATION_REQUIRED":
            return "CLARIFICATION_REQUIRED"

    return None


def invalid_answer() -> ApiError:
    """잘못된 도우미 응답에 대한 공통 오류."""

    return ApiError(
        502,
        "INVALID_ASSISTANT_ANSWER",
        "도우미 답변 상태를 확인할 수 없습니다.",
    )


def validate_answer_state(
    result: AssistantResponse,
) -> None:
    """법률 답변 상태와 추가 질문 및 인용 근거를 검증한다."""

    status = evidence_answer_status(result)

    if status is None:
        # 법률 이외의 질문은 별도 응답 검증 정책에서 처리한다.
        return

    if status == "ANSWERED":
        if result.needs_clarification:
            raise invalid_answer()

        if not result.citations:
            raise invalid_answer()

    elif status == "CLARIFICATION_REQUIRED":
        if not result.needs_clarification:
            raise invalid_answer()

        if result.citations:
            raise invalid_answer()

    elif status == "NO_EVIDENCE":
        if result.needs_clarification:
            raise invalid_answer()

        if result.citations:
            raise invalid_answer()
