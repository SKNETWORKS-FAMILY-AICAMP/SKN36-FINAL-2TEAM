from datetime import date
from pathlib import Path
from typing import Annotated

import httpx
from pydantic import Field, ValidationError

from ...config import Settings
from ...integrations.recommendation_evaluation import RecommendationEvaluationClient
from ..designs.schemas import DesignInput
from ..market_comparison.schemas import Version
from .data_contract import AdminDongCode
from .data_executor import DevelopmentRecommendationExecutor
from .housing_aggregation import HousingSamplePolicy
from .job_snapshot import DevelopmentJobProfile
from .local_housing_provider import LocalParquetHousingProvider
from .parquet_provider import MappedParquetBinding, PinnedParquet
from .scoring import RankingPolicy

Sha256 = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class ParquetSourceConfig(DesignInput):
    path: Path
    sha256: Sha256

    def bind(self, base_dir: Path) -> PinnedParquet:
        return PinnedParquet(
            path=(base_dir / self.path).resolve(),
            sha256=self.sha256,
        )


class DevelopmentRuntimeConfig(DesignInput):
    data_version: Version
    period_start: date
    period_end: date
    geography_reference_date: date
    expected_region_count: Annotated[int, Field(strict=True, ge=1)]

    ledger: ParquetSourceConfig
    assignments: ParquetSourceConfig
    price_samples: ParquetSourceConfig
    admin_master: ParquetSourceConfig

    housing_sample_policy: HousingSamplePolicy
    ranking_policy: RankingPolicy
    legal_to_admin: dict[AdminDongCode, list[AdminDongCode]]


def validate_mock_endpoint(endpoint: str) -> None:
    """개발용 모델 호출은 로컬 서버로 제한한다."""
    try:
        url = httpx.URL(endpoint)
    except (httpx.InvalidURL, ValueError):
        raise ValueError("Invalid mock evaluation endpoint") from None

    if (
        url.scheme not in {"http", "https"}
        or url.host not in {"localhost", "127.0.0.1", "::1"}
        or url.username
        or url.password
        or url.query
        or url.fragment
        or url.path != "/internal/v1/recommendations/evaluate"
    ):
        raise ValueError("Invalid mock evaluation endpoint")


def load_development_profile(settings: Settings) -> DevelopmentJobProfile | None:
    """API와 Worker가 공유하는 실행 프로필을 생성한다."""
    if settings.recommendation_job_mode == "FIXTURE":
        return None

    if settings.recommendation_job_mode != "DEVELOPMENT":
        raise ValueError("Unsupported recommendation mode")

    validate_mock_endpoint(settings.recommendation_evaluation_endpoint)

    config_path = Path(settings.recommendation_development_config).resolve()
    try:
        config = DevelopmentRuntimeConfig.model_validate_json(
            config_path.read_text(encoding="utf-8-sig")
        )
    except (OSError, ValidationError):
        raise ValueError("Invalid development recommendation configuration") from None

    base_dir = config_path.parent
    binding = MappedParquetBinding(
        ledger=config.ledger.bind(base_dir),
        assignments=config.assignments.bind(base_dir),
        price_samples=config.price_samples.bind(base_dir),
        data_version=config.data_version,
    )
    master = config.admin_master.bind(base_dir)

    legal_mapping = {}
    for legal_code, admin_codes in config.legal_to_admin.items():
        if not admin_codes or len(admin_codes) != len(set(admin_codes)):
            raise ValueError("Invalid legal dong mapping")
        if any(code[:5] != legal_code[:5] for code in admin_codes):
            raise ValueError("Legal dong district mismatch")
        legal_mapping[legal_code] = frozenset(admin_codes)

    provider = LocalParquetHousingProvider(
        binding=binding,
        master=master,
        policy=config.housing_sample_policy,
        period_start=config.period_start,
        period_end=config.period_end,
        geography_reference_date=config.geography_reference_date,
        expected_region_count=config.expected_region_count,
    )
    profile = DevelopmentJobProfile(
        housing_provider=provider,
        ranking_policy=config.ranking_policy,
        legal_to_admin=legal_mapping,
    )

    # 실행 전 원천 파일의 무결성을 검증한다.
    binding.verify()
    master.verify()
    return profile


def build_development_executor(
    settings: Settings,
    client: httpx.Client,
    profile: DevelopmentJobProfile | None,
) -> DevelopmentRecommendationExecutor | None:
    if settings.recommendation_job_mode == "FIXTURE":
        if profile is not None:
            raise ValueError("Unexpected development profile")
        return None

    if settings.recommendation_job_mode != "DEVELOPMENT" or profile is None:
        raise ValueError("Development profile is required")

    validate_mock_endpoint(settings.recommendation_evaluation_endpoint)

    return DevelopmentRecommendationExecutor(
        housing_provider=profile.housing_provider,
        ranking_policy=profile.ranking_policy,
        legal_to_admin=profile.legal_to_admin,
        model_provider=RecommendationEvaluationClient(
            client,
            settings.recommendation_evaluation_endpoint,
            settings.model_service_token,
            mode="MOCK",
            timeout_seconds=settings.model_timeout_seconds,
        ),
    )