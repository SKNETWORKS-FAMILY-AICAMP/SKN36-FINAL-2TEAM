"""Tool 업무 결과의 타입 정의 (ToolResult.data). 계산 엔진은 별도 구현."""
from typing import Self
from pydantic import StrictBool, model_validator
from app.core.enums import AmenityGroup, MarketComparisonStatus
from app.core.types import Count, Minutes, Score, SignedWon, Weight, Won
from app.schemas.common import BaseSchema
from app.schemas.weights import Upper
from .shared import (
    CommuteConditionStatus, DataStatus, IsoDate, JsonObject, NonnegativeNumber,
    PositiveInt, RegionId, ScopeStatus, SignedNumber, Text,
)


class BudgetResult(BaseSchema):
    raw_monthly_surplus_won: SignedWon | None
    calculated_rent_limit_won: Won | None
    calculated_deposit_limit_won: Won | None
    rent_shortfall_won: Won | None
    deposit_shortfall_won: Won | None
    remaining_cashflow_won: SignedWon | None
    has_available_rent_budget: StrictBool | None
    is_monthly_budget_feasible: StrictBool | None
    is_initial_budget_feasible: StrictBool | None
    missing_fields: list[Text]

    @model_validator(mode="after")
    def validate_budget_consistency(self) -> Self:
        # These are consistency checks on supplied results, not budget computation.
        if len(set(self.missing_fields)) != len(self.missing_fields):
            raise ValueError("Missing fields must be unique")
        if self.raw_monthly_surplus_won is not None:
            if (self.calculated_rent_limit_won is not None
                    and self.calculated_rent_limit_won != max(0, self.raw_monthly_surplus_won)):
                raise ValueError("Rent limit must agree with the signed monthly surplus")
            if (self.has_available_rent_budget is not None
                    and self.has_available_rent_budget != (self.raw_monthly_surplus_won > 0)):
                raise ValueError("Available rent budget must agree with monthly surplus")
        if (self.calculated_rent_limit_won is not None
                and self.has_available_rent_budget is not None
                and self.has_available_rent_budget != (self.calculated_rent_limit_won > 0)):
            raise ValueError("Available rent budget must agree with the rent limit")
        if (self.remaining_cashflow_won is not None
                and self.is_monthly_budget_feasible is not None
                and self.is_monthly_budget_feasible != (self.remaining_cashflow_won >= 0)):
            raise ValueError("Monthly feasibility must agree with remaining cash flow")
        if self.rent_shortfall_won and self.is_monthly_budget_feasible is True:
            raise ValueError("Positive rent shortfall cannot be feasible")
        if self.deposit_shortfall_won and self.is_initial_budget_feasible is True:
            raise ValueError("Positive deposit shortfall cannot be feasible")
        return self


class MarketResult(BaseSchema):
    monthly_rent_q1_won: NonnegativeNumber | None
    monthly_rent_q2_won: NonnegativeNumber | None
    monthly_rent_q3_won: NonnegativeNumber | None
    market_budget_gap_won: SignedNumber | None
    budget_status: MarketComparisonStatus | None
    sample_count: Count
    eligible_region_count: Count
    period_start: IsoDate
    period_end: IsoDate
    coverage: JsonObject
    market_scope_status: ScopeStatus

    @model_validator(mode="after")
    def validate_result(self) -> Self:
        if self.period_start > self.period_end:
            raise ValueError("Market period start must not exceed end")
        values = [x for x in (self.monthly_rent_q1_won, self.monthly_rent_q2_won,
                             self.monthly_rent_q3_won) if x is not None]
        if values != sorted(values):
            raise ValueError("Market quartiles must be increasing")
        if self.sample_count == 0 and any(x is not None for x in (
            self.monthly_rent_q1_won, self.monthly_rent_q2_won, self.monthly_rent_q3_won,
            self.market_budget_gap_won, self.budget_status,
        )):
            raise ValueError("No market samples require null price statistics and verdict")
        if self.eligible_region_count == 0 and self.sample_count > 0:
            raise ValueError("Market samples require at least one eligible region")
        if self.market_scope_status == ScopeStatus.UNKNOWN and self.budget_status is not None:
            raise ValueError("Unknown market scope cannot yield a budget verdict")
        if self.market_budget_gap_won is not None and self.monthly_rent_q2_won is None:
            raise ValueError("Market gap requires a median")
        if self.budget_status is not None:
            if self.monthly_rent_q2_won is None or self.market_budget_gap_won is None:
                raise ValueError("Market judgement requires median and comparison gap")
            expected = (MarketComparisonStatus.SHORT if self.market_budget_gap_won < 0
                        else MarketComparisonStatus.SUFFICIENT)
            if self.budget_status != expected:
                raise ValueError("Market status does not match signed gap")
        return self


class IndependencePlan(BaseSchema):
    required_initial_funding_won: Won | None
    total_funding_with_reserve_won: Won | None
    initial_funding_shortfall_won: Won | None
    preparation_months: Count | None
    is_initial_funding_sufficient: StrictBool | None
    is_monthly_budget_feasible: StrictBool | None
    assumption_notes: list[Text]

    @model_validator(mode="after")
    def validate_funding(self) -> Self:
        if (self.required_initial_funding_won is not None
                and self.total_funding_with_reserve_won is not None
                and self.total_funding_with_reserve_won < self.required_initial_funding_won):
            raise ValueError("Funding with reserve cannot be less than initial funding")
        if self.initial_funding_shortfall_won is None:
            if self.preparation_months is not None or self.is_initial_funding_sufficient is not None:
                raise ValueError("Unknown shortfall requires unknown timing and sufficiency")
        else:
            if (self.is_initial_funding_sufficient is not None
                    and self.is_initial_funding_sufficient != (self.initial_funding_shortfall_won == 0)):
                raise ValueError("Funding sufficiency must match shortfall")
            if self.initial_funding_shortfall_won == 0 and self.preparation_months != 0:
                raise ValueError("No funding shortfall requires zero preparation months")
            if self.initial_funding_shortfall_won > 0 and self.preparation_months == 0:
                raise ValueError("Positive shortfall requires positive or unknown preparation months")
        return self


class HousingScoreResult(BaseSchema):
    region_id: RegionId
    housing_score: Score | None
    sample_count: Count
    matching_count: Count
    dong_sample_count: Count
    dong_matching_count: Count
    monthly_rent_q1_won: NonnegativeNumber | None
    monthly_rent_q2_won: NonnegativeNumber | None
    monthly_rent_q3_won: NonnegativeNumber | None
    deposit_q2_won: NonnegativeNumber | None
    sample_scope: Text | None
    within_budget: StrictBool | None
    data_status: DataStatus

    @model_validator(mode="after")
    def validate_counts(self) -> Self:
        if self.matching_count > self.sample_count or self.dong_matching_count > self.dong_sample_count:
            raise ValueError("Matching count cannot exceed corresponding sample count")
        return self


class CommuteScoreResult(BaseSchema):
    commute_score: Score | None
    average_commute_minutes: Minutes | None
    average_transport_cost_won: NonnegativeNumber | None
    within_desired_ratio: Weight | None
    commute_coverage_ratio: Weight
    commute_condition_status: CommuteConditionStatus
    penalty_details: JsonObject


class FacilityScoreResult(BaseSchema):
    facility_score: Score | None
    infra_group_scores: dict[AmenityGroup, Score | None]
    facility_scores: dict[Text, Score | None]
    facility_details: list[JsonObject]
    coverage_by_facility: dict[Text, Weight | None]
    weighted_contributions: JsonObject
    unavailable_facilities: list[Text]
    data_status: DataStatus

    @model_validator(mode="after")
    def validate_group_keys(self) -> Self:
        if set(self.infra_group_scores) != set(AmenityGroup):
            raise ValueError("Facility result must contain all seven groups, with null for missing scores")
        return self


class DimensionScores(BaseSchema):
    housing: Score | None
    commute: Score | None
    life: Score | None


class RegionScore(BaseSchema):
    region_id: RegionId
    region_name: Text
    total_score: Score | None
    scores: DimensionScores
    upper_weights: Upper | None = None
    within_budget: StrictBool | None
    commute_condition_status: CommuteConditionStatus
    # V3.1: 가격 중심 목록 생성 시 필요한 조건부 필드.
    monthly_rent_q2_won: NonnegativeNumber | None = None
    sample_count: Count | None = None


class RankedRegion(RegionScore):
    rank: PositiveInt

    @model_validator(mode="after")
    def validate_ranked(self) -> Self:
        if self.commute_condition_status != CommuteConditionStatus.WITHIN:
            raise ValueError("Ranked regions require evaluable, within-limit commute")
        if self.total_score is None or any(
            score is None for score in (self.scores.housing, self.scores.commute, self.scores.life)
        ):
            raise ValueError("Ranked regions require all dimension scores")
        if self.upper_weights is None:
            raise ValueError("Ranked regions require applied upper weights")
        return self


class RecommendationResult(BaseSchema):
    default_list: list[RankedRegion]
    within_budget_list: list[RankedRegion]
    low_cost_list: list[JsonObject] | None
    ranked_all: list[RankedRegion]
    unscored_regions: list[JsonObject]
    excluded_regions: list[JsonObject]
