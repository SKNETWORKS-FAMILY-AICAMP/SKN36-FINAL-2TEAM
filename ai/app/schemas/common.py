from typing import Generic, Self, TypeVar

from pydantic import BaseModel, ConfigDict, model_validator

from app.core.enums import ToolStatus

T = TypeVar("T")

# 모든 스키마가 공통으로 사용할 검증 규칙
class BaseSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

# Backend에서 전달하는 요청 및 실행 관리 정보
class RuntimeContext(BaseSchema):
    request_id: str
    trace_id: str
    context_version: str
    actor_type: str
    authenticated_subject: str | None
    revision_id: str
    contract_version: str
    model_version: str
    execution_mode: str
    data_version: str

# Tool 실행 실패 원인
class ToolError(BaseSchema):
    code: str
    message: str
    retryable: bool = False

# 요청 식별자 및 모델/데이터/산식 버전 관리
class ToolMeta(BaseSchema):
    request_id: str
    trace_id: str
    contract_version: str
    model_version: str
    data_version: str

    formula_version: str | None = None

# 모든 Tool이 공통으로 사용하는 반환 형식
class ToolResult(BaseSchema, Generic[T]):
    status: ToolStatus
    data: T | None
    warnings: list[str]
    error: ToolError | None
    meta: ToolMeta

    @model_validator(mode="after")
    def validate_success_result(self) -> Self:
        """성공 응답에는 결과가 존재하며 오류가 없어야 한다."""
        if self.status == ToolStatus.OK:
            if self.data is None:
                raise ValueError("OK result must contain data")
            if self.error is not None:
                raise ValueError("OK result must not contain an error")
        return self
