
from typing import Literal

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
