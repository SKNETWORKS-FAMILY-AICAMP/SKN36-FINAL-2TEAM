from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, Text, UniqueConstraint, Uuid, func, true
from sqlalchemy.orm import Mapped, mapped_column

from ...db.base import Base


class User(Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("email", name="uq_account_users_email"), {"schema": "account"})

    user_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    email: Mapped[str | None] = mapped_column(String(254))
    nickname: Mapped[str] = mapped_column(String(100), server_default="사용자")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UserProfile(Base):
    __tablename__ = "user_profiles"
    __table_args__ = (
        CheckConstraint("age_band IN ('UNDER_20', '20-24', '25-29', '30-34', '35-39', '40_PLUS', '35_PLUS')",
                        name="ck_account_user_profiles_age_band"),
        CheckConstraint("employment_type IN ('EMPLOYED', 'SELF_EMPLOYED', 'FREELANCER', 'JOB_SEEKER', 'STUDENT', 'OTHER')",
                        name="ck_account_user_profiles_employment_type"),
        CheckConstraint("household_size >= 1", name="ck_account_user_profiles_household_size"),
        {"schema": "account"},
    )

    user_id: Mapped[UUID] = mapped_column(ForeignKey("account.users.user_id", ondelete="CASCADE"), primary_key=True)
    age_band: Mapped[str | None] = mapped_column(String(8))
    employment_type: Mapped[str | None] = mapped_column(String(20))
    household_size: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class UserConsent(Base):
    __tablename__ = "user_consents"
    __table_args__ = (
        UniqueConstraint("user_id", "consent_type", "policy_version", "agreed_at", name="uq_account_consents_event"),
        CheckConstraint("consent_type IN ('TERMS', 'PRIVACY', 'CONTRACT_DOC', 'NOTIFICATION')", name="ck_account_consent_type"),
        {"schema": "account"},
    )

    consent_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("account.users.user_id", ondelete="CASCADE"))
    consent_type: Mapped[str] = mapped_column(String(30))
    policy_version: Mapped[str] = mapped_column(String(7))
    agreed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    __table_args__ = (
        UniqueConstraint("refresh_hash", name="uq_account_auth_sessions_refresh_hash"),
        {"schema": "account"},
    )

    session_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("account.users.user_id", ondelete="CASCADE"), index=True)
    family_id: Mapped[UUID] = mapped_column(ForeignKey("account.auth_sessions.session_id", ondelete="CASCADE"), index=True)
    refresh_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PushDevice(Base):
    __tablename__ = "push_devices"
    __table_args__ = (
        UniqueConstraint("push_token", name="uq_account_push_devices_token"),
        CheckConstraint("platform IN ('ANDROID', 'IOS', 'WEB')", name="ck_account_push_devices_platform"),
        {"schema": "account"},
    )

    device_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("account.users.user_id", ondelete="CASCADE"), index=True)
    platform: Mapped[str] = mapped_column(String(7))
    push_token: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(server_default=true())
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DeletionAuthorization(Base):
    __tablename__ = "deletion_authorizations"
    __table_args__ = {"schema": "account"}

    user_id: Mapped[UUID] = mapped_column(ForeignKey("account.users.user_id", ondelete="CASCADE"), primary_key=True)
    session_id: Mapped[UUID] = mapped_column(Uuid)
    token_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AccountDeletion(Base):
    __tablename__ = "account_deletions"
    __table_args__ = {"schema": "account"}

    user_id: Mapped[UUID] = mapped_column(ForeignKey("account.users.user_id", ondelete="CASCADE"), primary_key=True)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    attempts: Mapped[int] = mapped_column(default=0)
    kakao_unlinked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class KakaoAccount(Base):
    __tablename__ = "kakao_accounts"
    __table_args__ = (UniqueConstraint("kakao_id", name="uq_account_kakao_accounts_kakao_id"), {"schema": "account"})

    user_id: Mapped[UUID] = mapped_column(ForeignKey("account.users.user_id", ondelete="CASCADE"), primary_key=True)
    kakao_id: Mapped[str] = mapped_column(String(20))


class KakaoFlow(Base):
    __tablename__ = "kakao_flows"
    __table_args__ = {"schema": "account"}

    state_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    proof_hash: Mapped[str] = mapped_column(String(64))
    nonce: Mapped[str] = mapped_column(String(64))
    redirect_uri: Mapped[str] = mapped_column(String(2048))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    user_id: Mapped[UUID | None] = mapped_column(ForeignKey("account.users.user_id", ondelete="CASCADE"))
    session_id: Mapped[UUID | None] = mapped_column(Uuid)


class KakaoSignup(Base):
    __tablename__ = "kakao_signups"
    __table_args__ = {"schema": "account"}

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    proof_hash: Mapped[str] = mapped_column(String(64))
    kakao_id: Mapped[str] = mapped_column(String(20), index=True)
    nickname: Mapped[str] = mapped_column(String(100))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
