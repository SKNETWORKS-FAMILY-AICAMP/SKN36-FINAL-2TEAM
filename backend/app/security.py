from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID, uuid4

import jwt

from .config import Settings


def new_refresh_token() -> str:
    return token_urlsafe(32)


def refresh_token_hash(token: str) -> str:
    return sha256(token.encode()).hexdigest()


def issue_access_token(user_id: UUID, family_id: UUID, settings: Settings) -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": str(user_id), "sid": str(family_id), "jti": str(uuid4()),
            "iat": now, "exp": now + timedelta(seconds=settings.access_ttl_seconds),
            "iss": "escape-home", "aud": "escape-home-api",
        },
        settings.jwt_secret,
        algorithm="HS256",
    )
