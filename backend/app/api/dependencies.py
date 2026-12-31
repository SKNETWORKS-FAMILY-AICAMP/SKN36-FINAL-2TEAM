from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..modules.account.models import AuthSession, User
from ..modules.account.schemas import UserData
from ..db.v08 import bind_actor, ensure_service_role, uses_v08
from .errors import ApiError


def get_db_session(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as session:
        if uses_v08(session):
            ensure_service_role(session, "eh_r3_api")
        yield session


DatabaseSession = Annotated[Session, Depends(get_db_session)]


def get_identity_session(request: Request) -> Iterator[Session]:
    factory = request.app.state.identity_sessions or request.app.state.session_factory
    with factory() as session:
        if uses_v08(session):
            ensure_service_role(session, "eh_v08_identity")
            session.rollback()
        yield session


IdentitySession = Annotated[Session, Depends(get_identity_session)]

bearer = HTTPBearer(auto_error=False)
BearerCredentials = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]


@dataclass(frozen=True)
class AccessIdentity:
    user_id: UUID
    session_id: UUID


def get_access_identity(
    request: Request,
    credentials: BearerCredentials,
) -> AccessIdentity:
    if credentials is not None:
        try:
            claims = jwt.decode(
                credentials.credentials,
                request.app.state.settings.jwt_secret,
                algorithms=["HS256"],
                audience="escape-home-api",
                issuer="escape-home",
                options={"require": ["exp", "iat", "sub", "sid"]},
            )
            return AccessIdentity(UUID(claims["sub"]), UUID(str(claims["sid"])))
        except (jwt.InvalidTokenError, ValueError):
            raise ApiError(401, "UNAUTHENTICATED", "로그인 세션을 다시 확인해 주세요.") from None

    raise ApiError(401, "UNAUTHENTICATED", "로그인 세션을 다시 확인해 주세요.")


BearerIdentity = Annotated[AccessIdentity, Depends(get_access_identity)]


def get_current_user(db: DatabaseSession, identity: BearerIdentity) -> User | UserData:
    if uses_v08(db):
        from ..modules.account.v08 import active_session

        with db.info["identity_sessions"]() as session:
            ensure_service_role(session, "eh_v08_identity")
            user = active_session(session, identity.user_id, identity.session_id)
        if user is None:
            raise ApiError(401, "UNAUTHENTICATED", "로그인 세션을 다시 확인해 주세요.")
        bind_actor(db, user.user_id)
        return user
    user = db.scalar(
        select(User)
        .join(AuthSession, AuthSession.user_id == User.user_id)
        .where(
            User.user_id == identity.user_id,
            User.disabled_at.is_(None),
            AuthSession.session_id == identity.session_id,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > datetime.now(UTC),
        )
    )
    if user is None:
        raise ApiError(401, "UNAUTHENTICATED", "로그인 세션을 다시 확인해 주세요.")
    return user


CurrentUser = Annotated[User | UserData, Depends(get_current_user)]
