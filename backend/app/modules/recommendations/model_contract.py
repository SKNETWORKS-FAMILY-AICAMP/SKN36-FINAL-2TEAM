from typing import Literal, Self
from uuid import UUID

from pydantic import model_validator

from ..designs.lifestyle_schemas import Weights
from ..designs.schemas import DesignInput
from ..designs.weights import normalize_weights
from ..market_comparison.schemas import Version
from .data_contract import RecommendationDataRequest
from .scoring import ComponentScoreBatch
from .spatial_contract import SpatialEvaluationRequest, SpatialEvaluationBatch

EvaluationMode = Literal["MOCK", "LIVE"]


class RecommendationEvaluationRequest(DesignInput):
    """M-007 추천 연산 요청 계약 초안."""

    evaluation_id: UUID
    mode: EvaluationMode
    formula_version: Version
    housing: RecommendationDataRequest
    spatial: SpatialEvaluationRequest
    weights: Weights

    @model_validator(mode="after")
    def validate_request(self) -> Self:
        if self.housing.data_version != self.spatial.data_version:
            raise ValueError("Evaluation data version mismatch")

        if normalize_weights(self.weights) != self.weights:
            raise ValueError("Confirmed weights must be normalized")

        active_facilities = {
            code for code, weight in (self.weights.facility_weights or {}).items()
            if weight > 0
        }

        if active_facilities != set(self.spatial.facility_codes):
            raise ValueError("Active facility codes mismatch")

        return self


class RecommendationEvaluationData(DesignInput):
    """추천 연산 결과 및 공간 평가 근거."""

    evaluation_id: UUID
    mode: EvaluationMode
    spatial: SpatialEvaluationBatch
    components: ComponentScoreBatch

    @model_validator(mode="after")
    def validate_result(self) -> Self:
        if self.spatial.data_version != self.components.data_version:
            raise ValueError("Evaluation result version mismatch")

        spatial_codes = {row.admin_dong_id for row in self.spatial.regions}
        component_codes = {row.admin_dong_id for row in self.components.regions}

        if spatial_codes != component_codes:
            raise ValueError("Evaluation region coverage mismatch")

        return self