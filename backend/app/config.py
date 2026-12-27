from dataclasses import dataclass, field
from os import environ
from pathlib import Path
from re import fullmatch

from dotenv import load_dotenv


DEFAULT_LIFESTYLE_AI_MODEL = "gpt-6-luna"


@dataclass(frozen=True)
class Settings:
    database_url: str = field(repr=False)
    jwt_secret: str = field(repr=False)
    terms_version: str
    privacy_version: str
    allowed_origins: tuple[str, ...] = ()
    access_ttl_seconds: int = 1800
    refresh_ttl_seconds: int = 30 * 24 * 60 * 60
    login_limit_per_minute: int = 10
    kakao_rest_api_key: str = field(default="", repr=False)
    kakao_client_secret: str = field(default="", repr=False)
    kakao_admin_key: str = field(default="", repr=False)
    kakao_redirect_uris: tuple[str, ...] = ()
    openai_api_key: str = field(default="", repr=False)
    lifestyle_ai_model: str = DEFAULT_LIFESTYLE_AI_MODEL
    kakao_local_api_key: str = field(default="", repr=False)

    @property
    def consent_version(self) -> str:
        return f"{self.terms_version}+{self.privacy_version}"

    def __post_init__(self) -> None:
        if not self.database_url or len(self.jwt_secret.encode()) < 32:
            raise ValueError("DATABASE_URL and an AUTH_JWT_SECRET of at least 32 bytes are required")
        for version in (self.terms_version, self.privacy_version):
            if not fullmatch(r"\d{4}-(0[1-9]|1[0-2])", version):
                raise ValueError("Consent versions must use YYYY-MM")
        if min(self.access_ttl_seconds, self.refresh_ttl_seconds, self.login_limit_per_minute) < 1:
            raise ValueError("Auth lifetimes and limits must be positive")

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv(Path(__file__).resolve().parents[2] / ".env")
        return cls(
            database_url=environ.get("DATABASE_URL", ""),
            jwt_secret=environ.get("AUTH_JWT_SECRET", ""),
            terms_version=environ.get("AUTH_TERMS_VERSION", ""),
            privacy_version=environ.get("AUTH_PRIVACY_VERSION", ""),
            kakao_rest_api_key=environ.get("KAKAO_REST_API_KEY", ""),
            kakao_local_api_key=environ.get("KAKAO_LOCAL_API_KEY", "").strip(),
            kakao_client_secret=environ.get("KAKAO_CLIENT_SECRET", ""),
            kakao_admin_key=environ.get("KAKAO_ADMIN_KEY", ""),
            openai_api_key=environ.get("OPENAI_API_KEY", ""),
            lifestyle_ai_model=environ.get("LIFESTYLE_AI_MODEL", "").strip() or DEFAULT_LIFESTYLE_AI_MODEL,
            kakao_redirect_uris=tuple(
                uri.strip() for uri in environ.get("KAKAO_REDIRECT_URIS", "").split(",") if uri.strip()
            ),
            allowed_origins=tuple(
                origin.strip().rstrip("/")
                for origin in environ.get("AUTH_ALLOWED_ORIGINS", "").split(",")
                if origin.strip()
            ),
        )
