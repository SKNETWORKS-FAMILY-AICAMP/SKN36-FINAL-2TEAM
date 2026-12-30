from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ...config import Settings
from ...security import issue_access_token, new_refresh_token, refresh_token_hash
from .models import AuthSession, User, UserProfile
from .repository import claim_refresh_rotation, lock_profile_for_update, lock_token_session, revoke_family, unlink_device
from .schemas import AgeBand, AgeBandDetail, ProfileFields, ProfileUpdate, Tokens, UserData


STORED_AGE_BANDS: dict[AgeBand, str] = {
    "20_24": "20-24",
    "25_29": "25-29",
    "30_34": "30-34",
    "35_PLUS": "35_PLUS",
}
PUBLIC_AGE_BANDS: dict[str, AgeBand] = {
    **{stored: public for public, stored in STORED_AGE_BANDS.items()},
    "35-39": "35_PLUS",
    "40_PLUS": "35_PLUS",
}
STORED_AGE_DETAILS: dict[AgeBandDetail, str] = {
    "UNDER_20": "UNDER_20", "35_39": "35-39", "40_PLUS": "40_PLUS",
}
PUBLIC_AGE_DETAILS = {stored: detail for detail, stored in STORED_AGE_DETAILS.items()}


def _issue_session(
    db: Session, settings: Settings, user_id: UUID,
    expires_at: datetime, family_id: UUID | None = None,
) -> Tokens:
    token = new_refresh_token()
    session_id = uuid4()
    family_id = family_id or session_id
    db.add(AuthSession(session_id=session_id, user_id=user_id, family_id=family_id,
                       refresh_hash=refresh_token_hash(token), expires_at=expires_at))
    return Tokens(access_token=issue_access_token(user_id, family_id, settings), refresh_token=token,
                  expires_in=settings.access_ttl_seconds, refresh_expires_at=expires_at)


def issue_login_session(db: Session, settings: Settings, user_id: UUID) -> Tokens:
    expires_at = datetime.now(UTC) + timedelta(seconds=settings.refresh_ttl_seconds)
    return _issue_session(db, settings, user_id, expires_at)


def _rotate_refresh(db: Session, token: str, settings: Settings) -> Tokens | None:
    with db.begin():
        current = lock_token_session(db, refresh_token_hash(token))
        if current is None or current.revoked_at is not None:
            return None
        now = datetime.now(UTC)
        # PostgreSQL returns an aware timestamp. SQLite test fixtures return naive UTC.
        expires_at = current.expires_at.replace(tzinfo=UTC) if current.expires_at.tzinfo is None else current.expires_at
        if expires_at <= now:
            return None
        user = db.get(User, current.user_id)
        if (current.rotated_at is not None or user is None or user.disabled_at is not None
                or not claim_refresh_rotation(db, current.session_id, now)):
            revoke_family(db, current.family_id, now)
            return None
        return _issue_session(db, settings, current.user_id, expires_at, current.family_id)


def refresh(db: Session, token: str, settings: Settings) -> Tokens:
    tokens = _rotate_refresh(db, token, settings) if len(token) == 43 else None
    if tokens is None:
        raise ApiError(401, "INVALID_REFRESH_TOKEN", "로그인 세션을 다시 확인해 주세요.")
    return tokens


def logout(db: Session, user_id: UUID, session_id: UUID, token: str, device_id: UUID | None) -> None:
    with db.begin():
        current = lock_token_session(db, refresh_token_hash(token)) if len(token) == 43 else None
        if current is None or current.user_id != user_id or current.family_id != session_id:
            raise ApiError(401, "INVALID_TOKEN", "로그인 세션을 다시 확인해 주세요.")
        _revoke_session(db, current, device_id)


def logout_with_cookie(db: Session, token: str | None) -> None:
    if token and len(token) == 43:
        with db.begin():
            current = lock_token_session(db, refresh_token_hash(token))
            if current is not None:
                _revoke_session(db, current, None)


def _revoke_session(db: Session, current: AuthSession, device_id: UUID | None) -> None:
    if current.revoked_at is None:
        revoke_family(db, current.family_id, datetime.now(UTC))
        if device_id is not None:
            unlink_device(db, current.user_id, device_id)


def _user_data(user: User, profile: UserProfile | None = None) -> UserData:
    created_at = user.created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=UTC)
    return UserData(user_id=user.user_id, email=user.email, nickname=user.nickname, created_at=created_at,
                    **public_profile(profile).model_dump())


def public_profile(profile: UserProfile | None) -> ProfileFields:
    if profile is None:
        return ProfileFields()
    band, detail = public_age_bands(profile.age_band)
    return ProfileFields(age_band=band, age_band_detail=detail,
                         employment_type=profile.employment_type, household_size=profile.household_size)


def public_age_bands(stored_band: str | None) -> tuple[AgeBand | None, AgeBandDetail | None]:
    if stored_band is None:
        return None, None
    return PUBLIC_AGE_BANDS.get(stored_band), PUBLIC_AGE_DETAILS.get(stored_band)


def get_profile(db: Session, user: User) -> UserData:
    return _user_data(user, db.get(UserProfile, user.user_id))


def update_stored_age_band(stored_band: str | None, update: ProfileFields) -> str | None:
    if update.age_band_detail is not None:
        band = STORED_AGE_DETAILS[update.age_band_detail]
        if "age_band" in update.model_fields_set and update.age_band != PUBLIC_AGE_BANDS.get(band):
            raise ApiError(422, "INVALID_INPUT", "연령대와 세부 연령대가 일치하지 않습니다.")
        return band
    current_band, current_detail = public_age_bands(stored_band)
    if "age_band" in update.model_fields_set:
        if ("age_band_detail" not in update.model_fields_set and update.age_band is not None
                and update.age_band == current_band):
            return stored_band
        return STORED_AGE_BANDS.get(update.age_band) if update.age_band else None
    if "age_band_detail" in update.model_fields_set and current_detail is not None:
        return STORED_AGE_BANDS.get(current_band) if current_band else None
    return stored_band


def update_profile(db: Session, user: User, update: ProfileUpdate) -> UserData:
    if not update.model_fields_set:
        return get_profile(db, user)

    profile = lock_profile_for_update(db, user)
    if user.disabled_at is not None:
        raise ApiError(401, "UNAUTHENTICATED", "로그인 세션을 다시 확인해 주세요.")
    if update.nickname is not None:
        user.nickname = update.nickname
    changes = update.model_dump(include={"employment_type", "household_size"}, exclude_unset=True)
    if {"age_band", "age_band_detail"} & update.model_fields_set:
        changes["age_band"] = update_stored_age_band(profile.age_band if profile else None, update)

    if profile is None and any(value is not None for value in changes.values()):
        profile = UserProfile(user_id=user.user_id)
        db.add(profile)
    if profile is not None:
        for field, value in changes.items():
            setattr(profile, field, value)
    result = _user_data(user, profile)
    db.commit()
    return result
