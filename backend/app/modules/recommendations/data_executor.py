from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from ...integrations.recommendation_evaluation import (
    RecommendationEvaluationProvider, validate_evaluation_response,
)
from ..designs.lifestyle_schemas import Weights
from ..designs.schemas import Location
from .data_contract import RecommendationDataRequest
from .fixtures import SUPPORTED_VERSIONS
from .housing_aggregation import HousingSamplePolicy
from .local_housing_provider import LocalParquetHousingProvider
from .model_contract import EvaluationMode, RecommendationEvaluationRequest
from .result_builder import build_recommendation_result
from .scoring import RankingPolicy, rank_regions
from .spatial_contract import SpatialEvaluationRequest
from .job_snapshot import DevelopmentJobProfile

def resolve_selected_dongs(
    location: Location,
    available_dongs: set[str],
    legal_to_admin: Mapping[str, frozenset[str]],
) -> set[str]:
    """행정동·자치구·법정동 선택을 행정동 코드로 변환한다."""

    selected = set(location.selected_dong_ids or [])

    for region in location.region_selections or []:
        code = region.region_code
        level = region.region_level

        if level == "ADMIN_DONG":
            selected.add(code)

        elif level == "SIGUNGU":
            matches = {dong for dong in available_dongs if dong[:5] == code}
            if not matches:
                raise ValueError("Selected district not found")
            selected.update(matches)

        elif level == "LEGAL_DONG":
            matches = legal_to_admin.get(code)
            if not matches:
                raise ValueError("Verified legal dong mapping required")
            selected.update(matches)

    if selected - available_dongs:
        raise ValueError("Selected dong not found")

    return selected


@dataclass(frozen=True)
class DevelopmentRecommendationExecutor:
    """실제 로컬 거래와 MOCK 모델을 결합하는 개발용 Executor."""

    housing_provider: LocalParquetHousingProvider
    model_provider: RecommendationEvaluationProvider
    ranking_policy: RankingPolicy
    legal_to_admin: Mapping[str, frozenset[str]]

    def __post_init__(self):
        if self.ranking_policy.limit > 3:
            raise ValueError("Current API supports at most three items")

        if (
            self.ranking_policy.min_sample_count
            != self.housing_provider.policy.min_sample_count
        ):
            raise ValueError("Housing sample policy mismatch")

        if (
            self.housing_provider.binding.data_version,
            self.ranking_policy.formula_version,
        ) in SUPPORTED_VERSIONS:
            raise ValueError("Fixture version cannot be used")
   
    @property
    def job_profile(self) -> DevelopmentJobProfile:
        return DevelopmentJobProfile(
            housing_provider=self.housing_provider,
            ranking_policy=self.ranking_policy,
            legal_to_admin=self.legal_to_admin,
        )
    
    def supports(self, data_version: str, formula_version: str) -> bool:
        return (
            data_version == self.housing_provider.binding.data_version
            and formula_version == self.ranking_policy.formula_version
            and (data_version, formula_version) not in SUPPORTED_VERSIONS
        )

    def execute(self, job_id: UUID, snapshot: dict) -> dict:
        if snapshot.get("execution_mode") != "MOCK":
            raise ValueError("Development executor requires MOCK mode")

        if not self.supports(
            snapshot.get("data_version"),
            snapshot.get("formula_version"),
        ):
            raise ValueError("Unsupported recommendation version")

        saved_sample_policy = HousingSamplePolicy.model_validate(
            snapshot["housing_sample_policy"]
        )
        saved_ranking_policy = RankingPolicy.model_validate(
            snapshot["ranking_policy"]
        )

        if saved_sample_policy != self.housing_provider.policy:
            raise ValueError("Snapshot housing policy mismatch")

        if saved_ranking_policy != self.ranking_policy:
            raise ValueError("Snapshot ranking policy mismatch")

        self.job_profile.validate_snapshot(snapshot)

        request = RecommendationDataRequest.model_validate({
            "housing": snapshot["housing"],
            "data_version": snapshot["data_version"],
            "period_start": snapshot["period_start"],
            "period_end": snapshot["period_end"],
        })

        location = Location.model_validate(snapshot["location"])
        weights = Weights.model_validate(snapshot["weights"])
        ranking, evaluation, analysis, selected = self.rank_request(job_id, request, location, weights, mode="MOCK")
        result = build_recommendation_result(
            job_id, ranking, evaluation, analysis.aggregation,
            selected_dongs=selected,
            has_selection=bool(location.selected_dong_ids or location.region_selections),
            limit=self.ranking_policy.limit,
        )
        result["metadata"]["expansion_required"] = list(analysis.expansion_required)
        result["metadata"]["housing_sample_policy"] = saved_sample_policy.model_dump(mode="json")
        result["metadata"]["ranking_policy"] = saved_ranking_policy.model_dump(mode="json")
        return result

    def rank_request(
        self, evaluation_id: UUID, request: RecommendationDataRequest,
        location: Location, weights: Weights, *, mode: EvaluationMode,
    ):
        if location.destination is None or location.max_commute_minutes is None:
            raise ValueError("Confirmed commute conditions required")

        analysis = self.housing_provider.load_housing_analysis(request)
        batch = analysis.aggregation.batch

        available_dongs = {
            candidate.admin_dong_id for candidate in batch.candidates
        }
        if not available_dongs:
            raise ValueError("No candidate regions")

        selected = resolve_selected_dongs(
            location, available_dongs, self.legal_to_admin,
        )

        facility_codes = sorted(
            code for code, weight in (weights.facility_weights or {}).items()
            if weight > 0
        )

        payload = RecommendationEvaluationRequest(
            evaluation_id=evaluation_id,
            mode=mode,
            formula_version=self.ranking_policy.formula_version,
            housing=request,
            spatial=SpatialEvaluationRequest(
                data_version=request.data_version,
                candidate_dong_ids=sorted(available_dongs),
                destination=location.destination.model_dump(),
                max_commute_minutes=location.max_commute_minutes,
                facility_codes=facility_codes,
            ),
            weights=weights,
        )

        response = validate_evaluation_response(
            payload, self.model_provider.evaluate(payload),
        )
        evaluation = response.data

        # 전체 순위를 먼저 계산해야 희망 지역별 Top 3가 잘리지 않는다.
        full_policy = self.ranking_policy.model_copy(
            update={"limit": len(available_dongs)}
        )

        ranking = rank_regions(
            batch, evaluation.components, weights,
            max_commute_minutes=location.max_commute_minutes,
            policy=full_policy,
        )

        return ranking, evaluation, analysis, selected
