from typing import Literal

from pydantic import JsonValue

from ..api.errors import ApiError
from ..modules.designs.schemas import DesignInput
from .model_http import ModelHttpClient
from .model_tool import ToolResult


CONTRACT_VERSION = "1.0-draft"


class AssistantContext(DesignInput):
    request_id: str
    trace_id: str
    actor_type: Literal["GUEST", "MEMBER"]
    chat_type: Literal["ASSIST"] = "ASSIST"
    revision_id: str | None = None
    data_version: str | None = None
    context_version: int | None = None
    execution_mode: Literal["LIVE"] = "LIVE"


class AssistantRequest[T: DesignInput](DesignInput):
    context: AssistantContext
    payload: T


class AssistantMeta(DesignInput):
    request_id: str
    trace_id: str
    contract_version: str
    execution_mode: Literal["MOCK", "LIVE"]
    model_versions: JsonValue
    duration_ms: float


class AssistantResult[T: DesignInput](ToolResult[T]):
    meta: AssistantMeta


def call_assistant[T: DesignInput](
    client: ModelHttpClient, payload: DesignInput, response_type: type[T],
    request_id: str, *, actor_type: Literal["GUEST", "MEMBER"] = "GUEST",
) -> AssistantResult[T]:
    result = client.post(
        AssistantRequest(context=AssistantContext(request_id=request_id, trace_id=request_id, actor_type=actor_type),
                         payload=payload),
        AssistantResult[response_type],
        contract_headers={"X-Request-ID": request_id, "X-Contract-Version": CONTRACT_VERSION},
    )
    meta = result.meta
    if (
        meta.request_id != request_id or meta.trace_id != request_id
        or meta.contract_version != CONTRACT_VERSION or meta.execution_mode != "LIVE"
        or result.error is not None or result.status in {"ERROR", "REJECTED"}
    ):
        raise ApiError(502, "INVALID_MODEL_RESPONSE", "도우미 모델 응답을 확인할 수 없습니다.")
    return result
