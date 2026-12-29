
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.orm import Session

from ...api.errors import ApiError

from ...integrations.lifestyle_model import (
    ClassificationToolResponse,
    LifestyleModelProvider,
    WeightToolResponse,
    validate_tool_response,
    validate_weight_suggestion,
)

from ..chats.repository import owned_chat

from .lifestyle_contract import LifestyleWeightInput

from .lifestyle_evidence import (
    build_classification_input,
    load_lifestyle_messages,
    validate_classification_result,
)

from .lifestyle_schemas import (
    ChatLifestyleAnalyzeRequest,
    ChatLifestyleAnalyzeResponse,
    Weights,
)

from .service import (
    _check_draft_version,
    _lock_active_owner,
    _owned_design,
)

from .weights import FACILITY_CODES, normalize_weights


# 현재 백엔드가 지원하는 기존 14개 시설 코드 기준.
# 운영 데이터 카탈로그 버전과는 별도로 관리한다.
FACILITY_CATALOG_VERSION = "backend-facilities-v1"


def analyze_chat_lifestyle(
    db: Session,
    owner_id: UUID,
    design_id: UUID,
    body: ChatLifestyleAnalyzeRequest,
    provider: LifestyleModelProvider | None,
) -> ChatLifestyleAnalyzeResponse:
    """실제 사용자 발화 기반 생활 유형 및 가중치를 제안한다."""

    design = _owned_design(
        db,
        owner_id,
        design_id,
    )

    _check_draft_version(
        design,
        body.version,
    )

    messages = load_lifestyle_messages(
        db,
        owner_id,
        design_id,
        body.chat_id,
    )

    classification_input = build_classification_input(
        messages,
        body.priority,
    )

    if provider is None:
        raise ApiError(
            503,
            "MODEL_PROVIDER_UNAVAILABLE",
            "생활 유형 분석 모델이 준비되지 않았습니다.",
        )

    # 외부 모델 호출 중 DB 트랜잭션을 유지하지 않는다.
    db.rollback()

    classification = request_classification(
        provider,
        classification_input,
    )

    weight_response = None
    suggested_weights = None

    # 분석이 완료된 경우에만 가중치를 제안한다.
    if (
        classification.status == "OK"
        and classification.data is not None
        and (
            classification.data.candidates
            or body.confirmed_lifestyle_type is not None
        )
    ):
        weight_input = LifestyleWeightInput(
            messages=messages,

            lifestyle_type=body.confirmed_lifestyle_type,

            priority=body.priority,

            facility_catalog_version=(
                FACILITY_CATALOG_VERSION
            ),

            active_facility_codes=list(
                FACILITY_CODES
            ),
        )

        weight_response = request_weights(
            provider,
            weight_input,
        )

        if (
            weight_response.status == "OK"
            and weight_response.data is not None
        ):
            suggested_weights = normalize_suggestion(
                weight_response.data
            )

    # 모델 호출 중 사용자의 설계 및 대화 변경 여부 확인
    _lock_active_owner(db, owner_id)

    design = _owned_design(
        db,
        owner_id,
        design_id,
        for_update=True,
    )

    _check_draft_version(
        design,
        body.version,
    )

    chat = owned_chat(
        db,
        owner_id,
        body.chat_id,
        for_update=True,
    )

    if (
        chat is None
        or chat.design_id != design_id
        or chat.chat_type != "RECOMMENDATION"
    ):
        raise ApiError(
            404,
            "CHAT_NOT_FOUND",
            "현재 설계의 추천 대화를 찾을 수 없습니다.",
        )

    current_messages = load_lifestyle_messages(
        db,
        owner_id,
        design_id,
        body.chat_id,
    )

    if current_messages != messages:
        raise ApiError(
            409,
            "CONTEXT_CONFLICT",
            "대화 내용이 변경되었습니다. 다시 분석해 주세요.",
        )

    result = ChatLifestyleAnalyzeResponse(
        version=design.version,

        classification_status=classification.status,

        classification=classification.data,

        weight_status=(
            weight_response.status
            if weight_response is not None
            else None
        ),

        weight_suggestion=(
            weight_response.data
            if weight_response is not None
            and weight_response.status == "OK"
            else None
        ),

        suggested_weights=suggested_weights,
    )

    # 분석 결과만 반환하며 확정 가중치는 저장하지 않는다.
    db.rollback()

    return result


def request_classification(
    provider,
    payload,
) -> ClassificationToolResponse:
    """생활 유형 모델 응답을 검증한다."""

    try:
        response = (
            ClassificationToolResponse.model_validate(
                provider.classify(payload)
            )
        )

    except ValidationError:
        raise ApiError(
            502,
            "INVALID_LIFESTYLE_RESPONSE",
            "생활 유형 분석 결과를 확인할 수 없습니다.",
        ) from None

    validate_tool_response(response)

    if response.data is not None:
        response.data = (
            validate_classification_result(
                payload,
                response.data,
            )
        )

    return response


def request_weights(
    provider,
    payload: LifestyleWeightInput,
) -> WeightToolResponse:
    """시설별 연속 가중치 제안을 검증한다."""

    try:
        response = WeightToolResponse.model_validate(
            provider.suggest_weights(payload)
        )

    except ValidationError:
        raise ApiError(
            502,
            "INVALID_WEIGHT_SUGGESTION",
            "추천 가중치 제안을 확인할 수 없습니다.",
        ) from None

    validate_tool_response(response)

    if response.data is not None:
        validate_weight_suggestion(
            payload,
            response.data,
        )

    return response


def normalize_suggestion(suggestion) -> Weights:
    """모델 가중치를 기존 추천 엔진 입력 구조로 변환한다."""

    try:
        return normalize_weights(
            Weights(
                housing_cost_weight=(
                    suggestion.upper.housing_cost
                ),

                commute_weight=(
                    suggestion.upper.commute
                ),

                facility_weight=(
                    suggestion.upper.facility
                ),

                facility_weights=(
                    suggestion.facility_weights
                ),
            )
        )

    except (ApiError, ValidationError):
        raise ApiError(
            502,
            "INVALID_WEIGHT_SUGGESTION",
            "추천 가중치를 정규화할 수 없습니다.",
        ) from None
