
from math import isfinite

import httpx

from pydantic import BaseModel, ValidationError

from ..api.errors import ApiError


class ModelHttpClient:
    """내부 모델 서버와의 공통 HTTP 통신을 담당한다."""

    def __init__(
        self,
        client: httpx.Client,
        endpoint: str,
        service_token: str,
        *,
        timeout_seconds: float = 15.0,
    ) -> None:

        if (
            isinstance(timeout_seconds, bool)
            or not isfinite(timeout_seconds)
            or timeout_seconds <= 0
        ):
            raise ValueError(
                "Model timeout must be positive"
            )

        self._client = client
        self._endpoint = endpoint.strip()
        self._service_token = service_token
        self._timeout_seconds = timeout_seconds

    def _validate_configuration(self) -> httpx.URL:
        """모델 서버 주소와 인증 설정을 검증한다."""

        if (
            not self._endpoint
            or not self._service_token.strip()
        ):
            raise ApiError(
                503,
                "MODEL_PROVIDER_UNAVAILABLE",
                "모델 서버가 설정되지 않았습니다.",
            )

        try:
            url = httpx.URL(self._endpoint)

        except (httpx.InvalidURL, ValueError):
            raise ApiError(
                503,
                "MODEL_CONFIG_INVALID",
                "모델 서버 설정을 확인할 수 없습니다.",
            ) from None

        is_local = url.host in {
            "localhost",
            "127.0.0.1",
            "::1",
        }

        allowed_scheme = (
            url.scheme == "https"
            or (
                url.scheme == "http"
                and is_local
            )
        )

        if (
            not allowed_scheme
            or not url.host
            or url.username
            or url.password
            or url.query
            or url.fragment
        ):
            raise ApiError(
                503,
                "MODEL_CONFIG_INVALID",
                "모델 서버 설정을 확인할 수 없습니다.",
            )

        return url

    def post[T: BaseModel](
        self,
        payload: BaseModel,
        response_model: type[T],
        *,
        exclude_unset: bool = False,
        contract_headers: dict[str, str] | None = None,
    ) -> T:
        """모델 서버를 호출하고 응답 스키마를 검증한다."""

        response = self._request("POST", contract_headers, payload.model_dump(mode="json", exclude_unset=exclude_unset))
        try:
            return response_model.model_validate_json(response.content)
        except (ValidationError, ValueError):
            raise ApiError(502, "INVALID_MODEL_RESPONSE", "모델 응답 형식을 확인할 수 없습니다.") from None

    def probe(self) -> None:
        """Check the configured internal GET endpoint using its HTTP status."""
        self._request("GET", None)

    def _request(self, method: str, contract_headers: dict[str, str] | None, body: dict | None = None) -> httpx.Response:
        url = self._validate_configuration()
        try:
            response = self._client.request(
                method, url,
                headers={
                    "Authorization": (
                        f"Bearer {self._service_token}"
                    ),
                    "Accept": "application/json",
                    **(contract_headers or {}),
                },
                **({"json": body} if body is not None else {}),
                timeout=self._timeout_seconds,
                follow_redirects=False,
            )

            response.raise_for_status()

        except httpx.TimeoutException:
            raise ApiError(
                504,
                "MODEL_TIMEOUT",
                "모델 응답 시간이 초과되었습니다.",
            ) from None

        except httpx.HTTPStatusError as exc:

            if exc.response.status_code in {
                429,
                503,
            }:
                raise ApiError(
                    503,
                    "MODEL_PROVIDER_UNAVAILABLE",
                    "모델 서버를 사용할 수 없습니다.",
                ) from None

            raise ApiError(
                502,
                "MODEL_UPSTREAM_ERROR",
                "모델 서버에서 오류가 발생했습니다.",
            ) from None

        except httpx.RequestError:
            raise ApiError(
                503,
                "MODEL_PROVIDER_UNAVAILABLE",
                "모델 서버에 연결할 수 없습니다.",
            ) from None

        return response
