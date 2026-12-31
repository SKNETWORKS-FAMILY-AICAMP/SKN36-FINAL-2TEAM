from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse

from ...api.dependencies import BearerCredentials, DatabaseSession, IdentitySession, get_access_identity
from ...db.v08 import uses_v08
from ...api.errors import ApiError, ErrorResponse, SuccessResponse, response_meta
from . import kakao_auth, service, v08
from .refresh_cookie import RefreshCookie, RefreshTransport, clear_refresh_cookie, set_refresh_cookie
from .schemas import (
    BrowserLoginResponse, BrowserTokenResponse, KakaoConsentData, KakaoLogin, KakaoSignupRequest, KakaoStart, KakaoStartResponse,
    LegacyKakaoSignupRequest, LoginResponse, LogoutRequest, LogoutResponse, RefreshRequest, TokenResponse,
)


def check_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin is not None and origin not in (
        str(request.base_url).rstrip("/"), *request.app.state.settings.allowed_origins,
    ):
        raise ApiError(403, "FORBIDDEN", "허용되지 않은 요청 출처입니다.")


def require_browser_origin(request: Request) -> None:
    # Requests with an Origin are checked against the allowlist by the router dependency.
    if not request.headers.get("origin"):
        raise ApiError(403, "FORBIDDEN", "허용되지 않은 요청 출처입니다.")


def use_refresh_cookie(request: Request, body: RefreshRequest | LogoutRequest | None,
                       transport: str | None, cookie: str | None) -> bool:
    if transport == "cookie" or (body is None and cookie is not None):
        require_browser_origin(request)
        if body is not None:
            raise ApiError(422, "INVALID_INPUT", "쿠키로 인증할 때는 요청 본문을 생략해 주세요.")
        return True
    if body is None:
        raise ApiError(422, "INVALID_INPUT", "리프레시 토큰을 보내 주세요.")
    return False


router = APIRouter(
    prefix="/auth", tags=["account"], dependencies=[Depends(check_origin)],
    responses={code: {"model": ErrorResponse} for code in (403, 422, 503)},
)


class ConsentRequiredResponse(ErrorResponse):
    data: KakaoConsentData


def check_kakao_rate_limit(request: Request) -> None:
    client_host = request.client.host if request.client else "unknown"
    if not request.app.state.login_limiter.allow(f"{request.url.path}:{client_host}"):
        raise ApiError(429, "RATE_LIMITED", "로그인 요청이 많습니다. 잠시 후 다시 시도해 주세요.")


@router.post("/kakao/start", operation_id="startKakaoLogin", dependencies=[Depends(check_kakao_rate_limit)],
             summary="카카오 인증 시작",
             description="등록된 콜백 주소로 카카오 인증 URL을 발급합니다. "
                         "콜백의 code·state와 같은 요청에서 받은 flow_token을 API-115로 전달합니다.",
             responses={429: {"model": ErrorResponse}})
def start_kakao_login(body: KakaoStart, request: Request, response: Response,
                      db: IdentitySession) -> SuccessResponse[KakaoStartResponse]:
    adapter = v08 if uses_v08(db) else kakao_auth
    data = adapter.begin_flow(db, request.app.state.kakao, body.redirect_uri)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@router.post("/kakao", operation_id="loginWithKakao", dependencies=[Depends(check_kakao_rate_limit)],
             response_model=SuccessResponse[LoginResponse | BrowserLoginResponse], responses={
    401: {"model": ErrorResponse}, 409: {"model": ConsentRequiredResponse | ErrorResponse},
    429: {"model": ErrorResponse}, 502: {"model": ErrorResponse},
})
def login_with_kakao(body: KakaoLogin | KakaoSignupRequest | LegacyKakaoSignupRequest,
                     request: Request, response: Response, db: IdentitySession,
                     transport: Annotated[Literal["body", "cookie"] | None, Query()] = None,
                     transport_header: RefreshTransport = None,
                     ) -> SuccessResponse[LoginResponse | BrowserLoginResponse] | JSONResponse:
    if transport == "body" and transport_header == "cookie":
        raise ApiError(422, "INVALID_INPUT", "갱신 토큰 전달 방식을 하나로 지정해 주세요.")
    use_cookie = (transport or transport_header) == "cookie"
    if use_cookie:
        require_browser_origin(request)
    adapter = v08 if uses_v08(db) else kakao_auth
    if isinstance(body, (KakaoSignupRequest, LegacyKakaoSignupRequest)):
        data = adapter.finish_signup(db, request.app.state.settings, body)
    else:
        data = adapter.login_with_code(db, request.app.state.kakao, body)
    if isinstance(data, KakaoConsentData):
        result = ConsentRequiredResponse(data=data, meta={"request_id": request.state.request_id}, error={
            "code": "CONSENT_REQUIRED", "message": "회원가입에 필요한 약관에 동의해 주세요.", "details": [],
        })
        return JSONResponse(result.model_dump(mode="json"), status_code=409, headers={"Cache-Control": "no-store"})
    response.headers["Cache-Control"] = "no-store"
    if use_cookie:
        data = BrowserLoginResponse(user=data.user, is_new_user=data.is_new_user,
                                    tokens=set_refresh_cookie(response, data.tokens))
    return SuccessResponse(data=data, meta=response_meta(request))


@router.post("/refresh", operation_id="refreshAccessToken", responses={401: {"model": ErrorResponse}})
def refresh_access_token(
    request: Request, response: Response, db: IdentitySession,
    body: RefreshRequest | None = None, transport: RefreshTransport = None, cookie: RefreshCookie = None,
) -> SuccessResponse[TokenResponse | BrowserTokenResponse]:
    settings = request.app.state.settings
    adapter = v08 if uses_v08(db) else service
    response.headers["Cache-Control"] = "no-store"
    if use_refresh_cookie(request, body, transport, cookie):
        tokens = adapter.refresh(db, cookie or "", settings)
        return SuccessResponse(data=BrowserTokenResponse(tokens=set_refresh_cookie(response, tokens)),
                               meta=response_meta(request))
    assert body is not None
    tokens = adapter.refresh(db, body.refresh_token.get_secret_value(), settings)
    return SuccessResponse(data=TokenResponse(tokens=tokens), meta=response_meta(request))


@router.post("/logout", operation_id="logoutUser", responses={401: {"model": ErrorResponse}},
             openapi_extra={"security": [{}]})
def logout_user(
    request: Request, response: Response, db: IdentitySession, credentials: BearerCredentials,
    member_db: DatabaseSession,
    body: LogoutRequest | None = None, transport: RefreshTransport = None, cookie: RefreshCookie = None,
) -> SuccessResponse[LogoutResponse]:
    adapter = v08 if uses_v08(db) else service
    if use_refresh_cookie(request, body, transport, cookie):
        adapter.logout_with_cookie(db, cookie)
        clear_refresh_cookie(response)
    else:
        assert body is not None
        identity = get_access_identity(request, credentials)
        if uses_v08(db):
            v08.logout(db, identity.user_id, identity.session_id, body.refresh_token.get_secret_value(),
                       body.device_id, member_db=member_db)
        else:
            service.logout(db, identity.user_id, identity.session_id, body.refresh_token.get_secret_value(),
                           body.device_id)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=LogoutResponse(), meta=response_meta(request))
