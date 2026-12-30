from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlencode

import httpx
import jwt

from ..config import Settings


ISSUER = "https://kauth.kakao.com"
UNLINK_URL = "https://kapi.kakao.com/v1/user/unlink"


class KakaoRejected(Exception):
    pass


class KakaoUnavailable(Exception):
    pass


@dataclass(frozen=True)
class KakaoIdentity:
    kakao_id: str
    nickname: str


class KakaoClient:
    def __init__(self, settings: Settings, client: httpx.Client):
        self.settings = settings
        self.client = client

    def authorization_url(self, redirect_uri: str, state: str, nonce: str, *, reauthenticate: bool) -> str:
        if not (self.settings.kakao_rest_api_key.strip() and self.settings.kakao_client_secret.strip()):
            raise KakaoUnavailable
        if reauthenticate and not self.settings.kakao_admin_key.strip():
            raise KakaoUnavailable
        params = {
            "client_id": self.settings.kakao_rest_api_key,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid",
            "state": state,
            "nonce": nonce,
        }
        if reauthenticate:
            params["prompt"] = "login"
        return f"{ISSUER}/oauth/authorize?{urlencode(params)}"

    def exchange(self, code: str, redirect_uri: str, nonce: str, *, reauth_started_at: int | None) -> KakaoIdentity:
        if not self.settings.kakao_rest_api_key or not self.settings.kakao_client_secret:
            raise KakaoUnavailable
        try:
            token = self._exchange_id_token(code, redirect_uri)
            keys = self._fetch_signing_keys()
        except (httpx.HTTPError, ValueError):
            raise KakaoUnavailable from None

        claims = self._validate_id_token(token, keys, nonce, reauth_started_at)
        nickname = claims.get("nickname")
        nickname = nickname.strip()[:100] if isinstance(nickname, str) else ""
        return KakaoIdentity(claims["sub"], nickname or "사용자")

    def _exchange_id_token(self, code: str, redirect_uri: str) -> str:
        response = self.client.post(f"{ISSUER}/oauth/token", data={
            "grant_type": "authorization_code",
            "client_id": self.settings.kakao_rest_api_key,
            "client_secret": self.settings.kakao_client_secret,
            "redirect_uri": redirect_uri,
            "code": code,
        })
        payload = _payload(response)
        if response.status_code == 400 and payload.get("error") == "invalid_grant":
            raise KakaoRejected
        response.raise_for_status()
        token = payload.get("id_token")
        if not isinstance(token, str):
            raise KakaoUnavailable
        return token

    def _fetch_signing_keys(self) -> list:
        response = self.client.get(f"{ISSUER}/.well-known/jwks.json")
        response.raise_for_status()
        keys = _payload(response).get("keys")
        if not isinstance(keys, list):
            raise KakaoUnavailable
        return keys

    def _validate_id_token(self, token: str, keys: list, nonce: str, reauth_started_at: int | None) -> dict:
        try:
            kid = jwt.get_unverified_header(token).get("kid")
            key = next((item for item in keys if isinstance(item, dict) and item.get("kid") == kid), None)
            if not kid or key is None:
                raise KakaoRejected
            claims = jwt.decode(
                token, jwt.PyJWK.from_dict(key, algorithm="RS256"), algorithms=["RS256"],
                issuer=ISSUER, audience=self.settings.kakao_rest_api_key,
                options={"require": ["iss", "aud", "exp", "iat", "sub", "nonce"]},
            )
        except (jwt.PyJWTError, ValueError, TypeError):
            raise KakaoRejected from None

        subject = claims["sub"]
        if claims["nonce"] != nonce or not (subject.isascii() and subject.isdecimal() and 1 <= len(subject) <= 20):
            raise KakaoRejected
        if reauth_started_at is not None:
            auth_time = claims.get("auth_time")
            if type(auth_time) is not int or not reauth_started_at <= auth_time <= int(datetime.now(UTC).timestamp()):
                raise KakaoRejected
        return claims

    def unlink(self, kakao_id: str) -> None:
        if not self.settings.kakao_admin_key:
            raise KakaoUnavailable
        try:
            response = self.client.post(UNLINK_URL, headers={"Authorization": f"KakaoAK {self.settings.kakao_admin_key}"},
                                        data={"target_id_type": "user_id", "target_id": kakao_id})
            payload = _payload(response)
            if response.status_code == 400 and payload.get("code") == -101:
                return  # A previous attempt or the member already unlinked this account.
            response.raise_for_status()
            if str(payload.get("id")) != kakao_id:
                raise KakaoUnavailable
        except (httpx.HTTPError, ValueError):
            raise KakaoUnavailable from None


def _payload(response: httpx.Response) -> dict:
    payload = response.json()
    if not isinstance(payload, dict):
        raise KakaoUnavailable
    return payload
