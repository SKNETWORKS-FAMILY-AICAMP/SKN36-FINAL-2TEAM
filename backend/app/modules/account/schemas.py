from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, field_serializer, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema


class AuthInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


Nickname = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
AgeBand = Literal["20_24", "25_29", "30_34", "35_PLUS"]
AgeBandDetail = Literal["UNDER_20", "35_39", "40_PLUS"]
EmploymentType = Literal["EMPLOYED", "SELF_EMPLOYED", "FREELANCER", "JOB_SEEKER", "STUDENT", "OTHER"]
HouseholdSize = Annotated[int, Field(strict=True, ge=1, le=2_147_483_647)]


class Consent(AuthInput):
    accepted: Annotated[bool, Field(strict=True)]
    version: Annotated[str, Field(min_length=1, max_length=100)]


ConsentType = Literal["TERMS", "PRIVACY"]


class ConsentVersion(AuthInput):
    consent_type: ConsentType
    version: Annotated[str, Field(min_length=1, max_length=100)]


class SignupConsent(ConsentVersion):
    accepted: Annotated[bool, Field(strict=True)]


class KakaoStart(AuthInput):
    redirect_uri: Annotated[str, Field(min_length=1, max_length=2048)]


class KakaoStartResponse(BaseModel):
    authorization_url: str
    flow_token: str = Field(repr=False)


FlowToken = Annotated[SecretStr, Field(min_length=1, max_length=128)]


class KakaoCode(KakaoStart):
    authorization_code: Annotated[SecretStr, Field(min_length=1, max_length=2048)]
    state: FlowToken
    flow_token: FlowToken


class KakaoLogin(KakaoCode):
    consent: Consent | None = None


class KakaoSignupProof(AuthInput):
    signup_token: FlowToken
    flow_token: FlowToken


class KakaoSignupRequest(KakaoSignupProof):
    consents: Annotated[list[SignupConsent], Field(min_length=2, max_length=2)]
    transfer_guest_conditions: Annotated[bool, Field(strict=True)] = False


class LegacyKakaoSignupRequest(KakaoSignupProof):
    consent: Consent


class KakaoConsentData(BaseModel):
    signup_token: str = Field(repr=False)
    consent_version: str
    required_consents: list[ConsentVersion]


class RefreshRequest(AuthInput):
    refresh_token: Annotated[SecretStr, Field(min_length=1, max_length=128)]


class LogoutRequest(AuthInput):
    refresh_token: FlowToken
    device_id: UUID | None = None


class ProfileFields(AuthInput):
    age_band: AgeBand | None = None
    age_band_detail: AgeBandDetail | None = None
    employment_type: EmploymentType | None = None
    household_size: HouseholdSize | None = None


class ProfileUpdate(ProfileFields):
    nickname: Nickname | SkipJsonSchema[None] = None

    @model_validator(mode="before")
    @classmethod
    def accept_v08_age_labels(cls, value):
        if not isinstance(value, dict):
            return value
        aliases = {
            "19-24": ("20_24", None),
            "25-29": ("25_29", None),
            "30-34": ("30_34", None),
            "35-39": ("35_PLUS", "35_39"),
            "40+": ("35_PLUS", "40_PLUS"),
        }
        age_band = value.get("age_band")
        if not isinstance(age_band, str) or age_band not in aliases:
            return value
        band, detail = aliases[age_band]
        updated = value | {"age_band": band}
        if "age_band_detail" in value and value["age_band_detail"] != detail:
            raise ValueError("age_band and age_band_detail are inconsistent")
        if detail is not None:
            updated["age_band_detail"] = detail
        return updated

    @field_validator("nickname")
    @classmethod
    def require_nickname_value(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("nickname cannot be null")
        return value


class UserData(ProfileFields):
    user_id: UUID
    email: str | None = None
    nickname: str
    created_at: datetime


class UserResponse(BaseModel):
    user: UserData


class Tokens(BaseModel):
    access_token: SecretStr
    refresh_token: SecretStr
    token_type: Literal["Bearer"] = "Bearer"
    expires_in: int
    refresh_expires_at: datetime = Field(exclude=True, repr=False)

    @field_serializer("access_token", "refresh_token", when_used="json")
    def serialize_token(self, token: SecretStr) -> str:
        return token.get_secret_value()


class TokenResponse(BaseModel):
    tokens: Tokens


class LoginResponse(UserResponse, TokenResponse):
    is_new_user: bool


class BrowserTokens(BaseModel):
    access_token: SecretStr
    token_type: Literal["Bearer"] = "Bearer"
    expires_in: int

    @field_serializer("access_token", when_used="json")
    def serialize_token(self, token: SecretStr) -> str:
        return token.get_secret_value()


class BrowserTokenResponse(BaseModel):
    tokens: BrowserTokens


class BrowserLoginResponse(UserResponse, BrowserTokenResponse):
    is_new_user: bool


class LogoutResponse(BaseModel):
    logged_out: Literal[True] = True


class DeletionReauthResponse(BaseModel):
    reauth_token: str = Field(repr=False)
    expires_in: int


class DeletionRequest(AuthInput):
    reauth_token: Annotated[SecretStr, Field(min_length=1, max_length=128)]
    confirmation: Annotated[bool, Field(strict=True)]


class DeletionAccepted(BaseModel):
    status: Literal["ACCEPTED"] = "ACCEPTED"
    message: str = "회원 탈퇴 요청이 접수되었습니다. 회원 데이터는 순차적으로 삭제됩니다."
