"""회원 추천 R0 내부 통신 3.0. 모델 출력은 확정 전 제안이다."""
from typing import Annotated

from pydantic import Field, JsonValue, StringConstraints

from app.schemas.common import BaseSchema
from app.schemas.message import Message

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20_000)]
Step = Annotated[int, Field(ge=1, le=7)]


class WorkflowSupervisorRequest(BaseSchema):
    user_message: Text
    messages: list[Message]
    current_step: Step
    user_context: dict[str, JsonValue]
    required_fields: list[str]
    latest_tool_result: dict[str, JsonValue] | None
    context_version: int


class WorkflowSupervisorResponse(BaseSchema):
    message: Text
    extracted_values: dict[str, JsonValue]
    missing_fields: list[str] = Field(max_length=32)
    updated_fields: list[str] = Field(max_length=32)
    actions: list[dict[str, JsonValue]] = Field(max_length=20)
    requested_tool_calls: list[dict[str, JsonValue]] = Field(max_length=20)
    next_step_proposal: Step | None
    requires_confirmation: bool = Field(strict=True)
