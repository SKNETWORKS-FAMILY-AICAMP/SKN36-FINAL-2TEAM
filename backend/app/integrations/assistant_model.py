"""도우미 Supervisor 모델 서버 연동."""

from typing import Protocol

import httpx

from ..modules.chats.assistant_contract import (
    AssistantRequest,
    AssistantResponse,
)

from .model_http import ModelHttpClient


class AssistantModelProvider(Protocol):
    """도우미 모델 제공자가 구현해야 하는 인터페이스."""

    def respond(
        self,
        payload: AssistantRequest,
    ) -> AssistantResponse:
        ...


class AssistantModelClient:
    """도우미 Supervisor의 내부 REST 호출을 담당한다."""

    def __init__(
        self,
        client: httpx.Client,
        endpoint: str,
        service_token: str,
        *,
        timeout_seconds: float = 15.0,
    ) -> None:

        self._http = ModelHttpClient(
            client,
            endpoint,
            service_token,
            timeout_seconds=timeout_seconds,
        )

    def respond(
        self,
        payload: AssistantRequest,
    ) -> AssistantResponse:
        """모델 서버에 요청하고 검증된 응답을 반환한다."""

        return self._http.post(
            payload,
            AssistantResponse,
        )