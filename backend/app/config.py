from dataclasses import dataclass, field
from os import environ
from pathlib import Path
from re import fullmatch

from dotenv import load_dotenv
from math import isfinite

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

    # 내부 AI 모델 서버 설정
    recommendation_chat_mode: str = "LEGACY"
    recommendation_model_contract_version: str = "legacy"

    recommendation_model_endpoint: str = field(
        default="",
        repr=False,
    )

    assistant_model_endpoint: str = field(
        default="",
        repr=False,
    )

    assistant_source_registry: str = field(
        default="",
        repr=False,
    )

    assistant_policy_source_registry: str = field(
        default="",
        repr=False,
    )

    budget_model_endpoint: str = field(
        default="",
        repr=False,
    )

    lifestyle_classification_endpoint: str = field(
        default="",
        repr=False,
    )

    lifestyle_weight_endpoint: str = field(
        default="",
        repr=False,
    )

    model_service_token: str = field(
        default="",
        repr=False,
    )

    model_timeout_seconds: float = 15.0
    app_env: str = ""
    recommendation_job_mode: str = "FIXTURE"
    recommendation_development_config: str = field(default="", repr=False)
    recommendation_evaluation_endpoint: str = field(default="", repr=False)
    guest_assist_model_endpoint: str = field(default="", repr=False)
    guest_market_commute_endpoint: str = field(default="", repr=False)
    guest_market_min_samples: int | None = None
    market_comparison_min_samples: int | None = None
    guest_recommendation_endpoint: str = field(default="", repr=False)
    guest_lifestyle_presets: str = field(default="", repr=False)
    expense_guide_catalog: str = field(default="", repr=False)
    public_policy_model_endpoint: str = field(default="", repr=False)
    guest_legal_model_endpoint: str = field(default="", repr=False)
    guest_legal_source_registry: str = field(default="", repr=False)
    contract_quarantine_dir: str = field(default="", repr=False)
    contract_processor_url: str = field(default="", repr=False)
    contract_standard_catalog: str = field(default="", repr=False)
    notification_sources_file: str = field(default="", repr=False)
    notification_push_gateway_url: str = field(default="", repr=False)
    notification_push_gateway_token: str = field(default="", repr=False)
    database_schema_version: str = "legacy"
    database_identity_url: str = field(default="", repr=False)
    database_document_url: str = field(default="", repr=False)
    database_eraser_url: str = field(default="", repr=False)
    database_report_url: str = field(default="", repr=False)
    database_recommendation_url: str = field(default="", repr=False)
    v08_recommendation_endpoint: str = field(default="", repr=False)
    spatial_candidates_endpoint: str = field(default="", repr=False)
    spatial_points_endpoint: str = field(default="", repr=False)
    spatial_commute_endpoint: str = field(default="", repr=False)
    spatial_departure_local: str = ""
    spatial_routing_mode: str = ""
    spatial_network_version: str = ""
    spatial_representative_method_version: str = ""
    model_health_live_endpoint: str = field(default="", repr=False)
    model_health_ready_endpoint: str = field(default="", repr=False)
    v08_required_workers: tuple[str, ...] = ()
    database_auth_state_key: str = field(default="", repr=False)
    database_push_token_key: str = field(default="", repr=False)
    database_contract_fields_key: str = field(default="", repr=False)
    @property
    def consent_version(self) -> str:
        return f"{self.terms_version}+{self.privacy_version}"

    def __post_init__(self) -> None:
        if set(self.v08_required_workers) - {
            "recommendation", "document", "analysis", "identity_unlink", "eraser", "report", "notifier"
        }:
            raise ValueError("V08_REQUIRED_WORKERS contains an unknown worker")
        if self.database_schema_version not in {"legacy", "v08"}:
            raise ValueError("DATABASE_SCHEMA_VERSION must be legacy or v08")
        if self.database_schema_version == "v08":
            from cryptography.fernet import Fernet

            if not self.database_identity_url:
                raise ValueError("DATABASE_IDENTITY_URL is required for V08")
            Fernet(self.database_auth_state_key.encode())
            if self.database_push_token_key:
                Fernet(self.database_push_token_key.encode())
                if self.database_push_token_key == self.database_auth_state_key:
                    raise ValueError("Use separate keys for V08 auth state and push tokens")
            if self.database_contract_fields_key:
                Fernet(self.database_contract_fields_key.encode())
                if self.database_contract_fields_key in {self.database_auth_state_key, self.database_push_token_key}:
                    raise ValueError("Use a dedicated V08 contract fields key")
        if not self.database_url or len(self.jwt_secret.encode()) < 32:
            raise ValueError("DATABASE_URL and an AUTH_JWT_SECRET of at least 32 bytes are required")
        for version in (self.terms_version, self.privacy_version):
            if not fullmatch(r"\d{4}-(0[1-9]|1[0-2])", version):
                raise ValueError("Consent versions must use YYYY-MM")
        if min(self.access_ttl_seconds, self.refresh_ttl_seconds, self.login_limit_per_minute) < 1:
            raise ValueError("Auth lifetimes and limits must be positive")
        if self.recommendation_chat_mode not in {
            "LEGACY",
            "MODEL",
        }:
            raise ValueError(
                "RECOMMENDATION_CHAT_MODE must be LEGACY or MODEL"
            )
        if self.recommendation_model_contract_version not in {"legacy", "3.0"}:
            raise ValueError("RECOMMENDATION_MODEL_CONTRACT_VERSION must be legacy or 3.0")

        if (
            isinstance(self.model_timeout_seconds, bool)
            or not isfinite(self.model_timeout_seconds)
            or self.model_timeout_seconds <= 0
        ):
            raise ValueError(
                "MODEL_TIMEOUT_SECONDS must be positive"
            )
        if self.recommendation_job_mode not in {"FIXTURE", "DEVELOPMENT"}:
            raise ValueError("Invalid RECOMMENDATION_JOB_MODE")

        if self.recommendation_job_mode == "DEVELOPMENT":
            if self.app_env != "development":
                raise ValueError("Development recommendation requires APP_ENV=development")
            if not all((
                self.recommendation_development_config.strip(),
                self.recommendation_evaluation_endpoint.strip(),
                self.model_service_token.strip(),
            )):
                raise ValueError("Development recommendation configuration is incomplete")

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv(Path(__file__).resolve().parents[2] / ".env")
        guest_market_min_samples = environ.get("GUEST_MARKET_MIN_SAMPLES", "").strip()
        market_comparison_min_samples = environ.get("MARKET_COMPARISON_MIN_SAMPLES", "").strip()
        return cls(
            guest_assist_model_endpoint=environ.get("GUEST_ASSIST_MODEL_ENDPOINT", "").strip(),
            guest_market_commute_endpoint=environ.get("GUEST_MARKET_COMMUTE_ENDPOINT", "").strip(),
            guest_market_min_samples=int(guest_market_min_samples) if guest_market_min_samples else None,
            market_comparison_min_samples=int(market_comparison_min_samples) if market_comparison_min_samples else None,
            guest_recommendation_endpoint=environ.get("GUEST_RECOMMENDATION_ENDPOINT", "").strip(),
            guest_lifestyle_presets=environ.get("GUEST_LIFESTYLE_PRESETS", "").strip(),
            public_policy_model_endpoint=environ.get("PUBLIC_POLICY_MODEL_ENDPOINT", "").strip(),
            guest_legal_model_endpoint=environ.get("GUEST_LEGAL_MODEL_ENDPOINT", "").strip(),
            expense_guide_catalog=environ.get("EXPENSE_GUIDE_CATALOG", "").strip(),
            guest_legal_source_registry=environ.get("GUEST_LEGAL_SOURCE_REGISTRY", "").strip(),
            contract_quarantine_dir=environ.get("CONTRACT_QUARANTINE_DIR", "").strip(),
            contract_processor_url=environ.get("CONTRACT_PROCESSOR_URL", "").strip(),
            contract_standard_catalog=environ.get("CONTRACT_STANDARD_CATALOG", "").strip(),
            database_schema_version=environ.get("DATABASE_SCHEMA_VERSION", "legacy").strip(),
            database_identity_url=environ.get("DATABASE_IDENTITY_URL", "").strip(),
            database_document_url=environ.get("DATABASE_DOCUMENT_URL", "").strip(),
            database_eraser_url=environ.get("DATABASE_ERASER_URL", "").strip(),
            database_report_url=environ.get("DATABASE_REPORT_URL", "").strip(),
            database_recommendation_url=environ.get("DATABASE_RECOMMENDATION_URL", "").strip(),
            v08_recommendation_endpoint=environ.get("V08_RECOMMENDATION_ENDPOINT", "").strip(),
            spatial_candidates_endpoint=environ.get("SPATIAL_CANDIDATES_ENDPOINT", "").strip(),
            spatial_points_endpoint=environ.get("SPATIAL_POINTS_ENDPOINT", "").strip(),
            spatial_commute_endpoint=environ.get("SPATIAL_COMMUTE_ENDPOINT", "").strip(),
            spatial_departure_local=environ.get("SPATIAL_DEPARTURE_LOCAL", "").strip(),
            spatial_routing_mode=environ.get("SPATIAL_ROUTING_MODE", "").strip(),
            spatial_network_version=environ.get("SPATIAL_NETWORK_VERSION", "").strip(),
            spatial_representative_method_version=environ.get("SPATIAL_REPRESENTATIVE_METHOD_VERSION", "").strip(),
            model_health_live_endpoint=environ.get("MODEL_HEALTH_LIVE_ENDPOINT", "").strip(),
            model_health_ready_endpoint=environ.get("MODEL_HEALTH_READY_ENDPOINT", "").strip(),
            v08_required_workers=tuple(
                name.strip() for name in environ.get("V08_REQUIRED_WORKERS", "").split(",") if name.strip()
            ),
            database_auth_state_key=environ.get("DATABASE_AUTH_STATE_KEY", "").strip(),
            database_push_token_key=environ.get("DATABASE_PUSH_TOKEN_KEY", "").strip(),
            database_contract_fields_key=environ.get("DATABASE_CONTRACT_FIELDS_KEY", "").strip(),
            notification_sources_file=environ.get("NOTIFICATION_SOURCES_FILE", "").strip(),
            notification_push_gateway_url=environ.get("NOTIFICATION_PUSH_GATEWAY_URL", "").strip(),
            notification_push_gateway_token=environ.get("NOTIFICATION_PUSH_GATEWAY_TOKEN", "").strip(),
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
            recommendation_chat_mode=environ.get(
                "RECOMMENDATION_CHAT_MODE",
                "LEGACY",
            ).strip().upper(),
            recommendation_model_contract_version=environ.get(
                "RECOMMENDATION_MODEL_CONTRACT_VERSION", "legacy",
            ).strip().lower(),

            recommendation_model_endpoint=environ.get(
                "RECOMMENDATION_MODEL_ENDPOINT",
                "",
            ).strip(),

            assistant_model_endpoint=environ.get(
                "ASSISTANT_MODEL_ENDPOINT",
                "",
            ).strip(),

            assistant_source_registry=environ.get(
                "GUEST_LEGAL_SOURCE_REGISTRY",
                "",
            ).strip(),

            assistant_policy_source_registry=environ.get(
                "ASSISTANT_POLICY_SOURCE_REGISTRY",
                "",
            ).strip(),

            budget_model_endpoint=environ.get(
                "BUDGET_MODEL_ENDPOINT",
                "",
            ).strip(),

            model_service_token=environ.get(
                "MODEL_SERVICE_TOKEN",
                "",
            ).strip(),

            model_timeout_seconds=float(
                environ.get(
                    "MODEL_TIMEOUT_SECONDS",
                    "15",
                ).strip() or "15"
            ),
            lifestyle_classification_endpoint=environ.get(
                "LIFESTYLE_CLASSIFICATION_ENDPOINT",
                "",
            ).strip(),

            lifestyle_weight_endpoint=environ.get(
                "LIFESTYLE_WEIGHT_ENDPOINT",
                "",
            ).strip(),
            app_env=environ.get("APP_ENV", "").strip().lower(),
            recommendation_job_mode=environ.get(
                "RECOMMENDATION_JOB_MODE", "FIXTURE"
            ).strip().upper(),
            recommendation_development_config=environ.get(
                "RECOMMENDATION_DEVELOPMENT_CONFIG", ""
            ).strip(),
            recommendation_evaluation_endpoint=environ.get(
                "RECOMMENDATION_EVALUATION_ENDPOINT", ""
            ).strip(),
        )
