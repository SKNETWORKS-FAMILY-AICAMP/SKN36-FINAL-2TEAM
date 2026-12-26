from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import Cookie, Header, Response

from .schemas import BrowserTokens, Tokens


REFRESH_COOKIE = "refresh_cookie"
COOKIE_PATH = "/api/v1/auth"
RefreshCookie = Annotated[str | None, Cookie(alias=REFRESH_COOKIE)]
RefreshTransport = Annotated[Literal["cookie"] | None, Header(alias="X-Refresh-Transport")]


def set_refresh_cookie(response: Response, tokens: Tokens) -> BrowserTokens:
    max_age = max(0, int((tokens.refresh_expires_at - datetime.now(UTC)).total_seconds()))
    response.set_cookie(
        REFRESH_COOKIE, tokens.refresh_token.get_secret_value(), max_age=max_age, path=COOKIE_PATH,
        secure=True, httponly=True, samesite="strict",
    )
    return BrowserTokens(access_token=tokens.access_token, expires_in=tokens.expires_in)


def clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(REFRESH_COOKIE, path=COOKIE_PATH, secure=True, httponly=True, samesite="strict")
