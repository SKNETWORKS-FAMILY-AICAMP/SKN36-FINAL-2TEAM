
from typing import Protocol

import httpx

from ..modules.chats.model_contract import (
    SupervisorRequest,
    SupervisorResponse,
)

from .model_http import ModelHttpClient


class RecommendationModelProvider(Protocol):
    """추천 모델 연동 인터페이스."""

    def respond(
        self,
        payload: SupervisorRequest,
    ) -> SupervisorResponse:
        ...


class RecommendationModelClient:
    """추천 Supervisor 호출을 담당한다."""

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
        payload: SupervisorRequest,
    ) -> SupervisorResponse:

        return self._http.post(
            payload,
            SupervisorResponse,
            exclude_unset=True,
        )
