from uuid import UUID

from ...api.errors import ApiError
from .schemas import ChatType


CHAT_TITLES = {
    "RECOMMENDATION": "독립생활 추천",
    "ASSISTANT": "독립생활 도우미",
}


def validate_chat_creation(
    chat_type: ChatType,
    design_id: UUID | None,
    contract_id: UUID | None,
) -> None:
    """챗봇 유형별 연결 리소스의 허용 범위를 검증한다."""

    if chat_type not in CHAT_TITLES:
        raise ApiError(
            422,
            "INVALID_CHAT_CONTEXT",
            "지원하지 않는 대화 유형입니다.",
        )

    if contract_id is not None:
        raise ApiError(
            422,
            "INVALID_CHAT_CONTEXT",
            "현재 계약 연결은 지원하지 않습니다.",
        )

    if chat_type == "ASSISTANT" and design_id is not None:
        raise ApiError(
            422,
            "INVALID_CHAT_CONTEXT",
            "도우미 대화는 설계와 독립적으로 생성해 주세요.",
        )

def validate_recommendation_context(
    chat_type: str,
) -> None:
    """추천 전용 설계 컨텍스트에 대한 접근을 제한한다."""

    if chat_type != "RECOMMENDATION":
        raise ApiError(
            422,
            "INVALID_CHAT_CONTEXT",
            "추천 대화에서만 독립생활 설계 정보를 관리할 수 있습니다.",
        )