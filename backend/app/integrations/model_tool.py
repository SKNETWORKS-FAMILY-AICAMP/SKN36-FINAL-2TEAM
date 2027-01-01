
from typing import Literal

from pydantic import JsonValue

from ..modules.designs.schemas import DesignInput


ToolStatus = Literal[
    "OK",
    "PARTIAL",
    "NO_DATA",
    "NEEDS_INPUT",
    "REJECTED",
    "ERROR",
]


class ToolWarning(DesignInput):
    code: str
    message: str


class ToolError(DesignInput):
    code: str
    message: str
    retryable: bool


class ToolResult[T: DesignInput](DesignInput):
    """내부 모델 Tool의 공통 응답 계약."""

    status: ToolStatus
    data: T | None
    warnings: list[ToolWarning]
    error: ToolError | None


class RecommendationToolResult[T: DesignInput](DesignInput):
    """추천 V3 Tool 계약은 기존 모의 응답과 판본 메타데이터를 함께 지원한다."""

    status: ToolStatus
    data: T | None
    warnings: list[str | ToolWarning]
    error: dict[str, JsonValue] | None
    meta: dict[str, JsonValue] | None = None
