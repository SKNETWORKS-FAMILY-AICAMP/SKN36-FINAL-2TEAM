import json
from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256

from .fixtures import SUPPORTED_VERSIONS
from .local_housing_provider import LocalParquetHousingProvider
from .scoring import RankingPolicy

JOB_CONTRACT_VERSION = "recommendation-development-v1"


def mapping_fingerprint(mapping: Mapping[str, frozenset[str]]) -> str:
    """법정동·행정동 매핑의 결정적 해시를 생성한다."""
    canonical = {code: sorted(dongs) for code, dongs in sorted(mapping.items())}
    payload = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class DevelopmentJobProfile:
    """API와 Worker가 공유하는 개발용 추천 실행 조건."""

    housing_provider: LocalParquetHousingProvider
    ranking_policy: RankingPolicy
    legal_to_admin: Mapping[str, frozenset[str]]

    def __post_init__(self) -> None:
        provider = self.housing_provider

        if self.ranking_policy.limit > 3:
            raise ValueError("Current API supports at most three items")

        if provider.policy.min_sample_count != self.ranking_policy.min_sample_count:
            raise ValueError("Housing sample policy mismatch")

        if (provider.binding.data_version, self.ranking_policy.formula_version) in SUPPORTED_VERSIONS:
            raise ValueError("Fixture version cannot be used")

    def snapshot_fields(self) -> dict:
        provider = self.housing_provider
        binding = provider.binding

        return {
            "job_contract_version": JOB_CONTRACT_VERSION,
            "execution_mode": "MOCK",
            "data_version": binding.data_version,
            "formula_version": self.ranking_policy.formula_version,
            "period_start": provider.period_start.isoformat(),
            "period_end": provider.period_end.isoformat(),
            "housing_sample_policy": provider.policy.model_dump(mode="json"),
            "ranking_policy": self.ranking_policy.model_dump(mode="json"),
            "source_binding": {
                "ledger_sha256": binding.ledger.sha256,
                "assignments_sha256": binding.assignments.sha256,
                "price_samples_sha256": binding.price_samples.sha256,
                "admin_master_sha256": provider.master.sha256,
                "geography_reference_date": provider.geography_reference_date.isoformat(),
                "expected_region_count": provider.expected_region_count,
                "legal_mapping_sha256": mapping_fingerprint(self.legal_to_admin),
            },
        }

    def validate_snapshot(self, snapshot: dict) -> None:
        """저장된 실행 조건과 현재 Provider 설정을 비교한다."""
        for field, expected in self.snapshot_fields().items():
            if snapshot.get(field) != expected:
                raise ValueError(f"Snapshot binding mismatch: {field}")