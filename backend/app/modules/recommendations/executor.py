
from typing import Protocol
from uuid import UUID

from .fixtures import CANDIDATES, SUPPORTED_VERSIONS
from .ranking import build_result


class RecommendationExecutor(Protocol):
    """추천 실행 구현체의 공통 인터페이스."""

    def supports(
        self,
        data_version: str,
        formula_version: str,
    ) -> bool:
        ...

    def execute(
        self,
        job_id: UUID,
        snapshot: dict,
    ) -> dict:
        ...


class FixtureRecommendationExecutor:
    """기존 테스트 및 데모 전용 추천 실행 구현체."""

    def supports(
        self,
        data_version: str,
        formula_version: str,
    ) -> bool:
        return (
            bool(CANDIDATES)
            and (data_version, formula_version)
            in SUPPORTED_VERSIONS
        )

    def execute(
        self,
        job_id: UUID,
        snapshot: dict,
    ) -> dict:
        return build_result(job_id, snapshot)
