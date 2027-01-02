"""Tool 업무 결과의 타입 정의 (ToolResult.data). 계산 엔진은 별도 구현."""
from math import isclose
from typing import Self
from pydantic import StrictBool, TypeAdapter, model_validator
from app.core.enums import AmenityGroup, MarketComparisonStatus
from app.core.types import AdminDongId, Count, Minutes, Score, SignedWon, Weight, Won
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
    region_id: AdminDongId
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
    # Price median provenance: null means not verified for price-only ranking.
    price_sample_rent_filtered: StrictBool | None = None

    @model_validator(mode="after")
    def validate_counts(self) -> Self:
        if self.matching_count > self.sample_count or self.dong_matching_count > self.dong_sample_count:
            raise ValueError("Matching count cannot exceed corresponding sample count")
        prices = (self.monthly_rent_q1_won, self.monthly_rent_q2_won, self.monthly_rent_q3_won)
        known = [price for price in prices if price is not None]
        if known != sorted(known):
            raise ValueError("Rent quartiles must be ordered")
        if self.sample_count == 0 and any(value is not None for value in (
            self.housing_score, *prices, self.deposit_q2_won, self.within_budget,
        )):
            raise ValueError("No price samples require null scores, prices and budget judgement")
        if self.data_status == DataStatus.UNKNOWN and (
            self.housing_score is not None or self.within_budget is not None
        ):
            raise ValueError("Unknown price data cannot yield score or budget judgement")
        if self.sample_count > 0 and self.sample_scope is None:
            raise ValueError("Price samples require a recorded sample scope")
        return self


class CommuteScoreResult(BaseSchema):
    commute_score: Score | None
    average_commute_minutes: Minutes | None
    average_transport_cost_won: NonnegativeNumber | None
    commute_coverage_ratio: Weight
    commute_condition_status: CommuteConditionStatus
    penalty_details: JsonObject

    @model_validator(mode="after")
    def validate_score_status(self) -> Self:
        if self.commute_condition_status == CommuteConditionStatus.UNKNOWN:
            if self.commute_score is not None:
                raise ValueError("Unknown commute cannot yield a score")
        elif self.average_commute_minutes is None or self.commute_coverage_ratio == 0:
            raise ValueError("Evaluated commute requires time and positive coverage")
        if self.commute_condition_status == CommuteConditionStatus.WITHIN and self.commute_score is None:
            raise ValueError("Within-limit commute requires an evaluable score")
        if self.commute_coverage_ratio == 0 and any(value is not None for value in (
            self.average_commute_minutes, self.average_transport_cost_won
        )):
            raise ValueError("Zero coverage requires null commute metrics")
        return self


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
        if set(self.facility_scores) != set(self.coverage_by_facility):
            raise ValueError("Facility scores and coverage must use the same codes")
        if (len(set(self.unavailable_facilities)) != len(self.unavailable_facilities)
                or set(self.unavailable_facilities) != {code for code, score in self.facility_scores.items() if score is None}):
            raise ValueError("Unavailable facilities must match null facility scores")
        if self.data_status == DataStatus.OK and (
            self.unavailable_facilities or self.facility_score is None
            or any(score is None for score in self.infra_group_scores.values())
        ):
            raise ValueError("OK facility result requires complete scores")
        if self.data_status == DataStatus.UNKNOWN and self.facility_score is not None:
            raise ValueError("Unknown facility data cannot yield a composite score")
        return self


class DimensionScores(BaseSchema):
    housing: Score | None
    commute: Score | None
    life: Score | None


class RegionScore(BaseSchema):
    region_id: AdminDongId
    region_name: Text
    total_score: Score | None
    scores: DimensionScores
    upper_weights: Upper | None = None
    within_budget: StrictBool | None
    commute_condition_status: CommuteConditionStatus
    # V3.1: 가격 중심 목록 생성 시 필요한 조건부 필드.
    monthly_rent_q2_won: NonnegativeNumber | None = None
    sample_count: Count | None = None
    sample_scope: Text | None = None
    price_sample_rent_filtered: StrictBool | None = None

    @model_validator(mode="after")
    def validate_score(self) -> Self:
        if self.total_score is not None:
            if self.commute_condition_status != CommuteConditionStatus.WITHIN or any(
                value is None for value in (self.scores.housing, self.scores.commute, self.scores.life)
            ):
                raise ValueError("Composite score requires all scores and within-limit commute")
        if self.sample_count == 0 and self.monthly_rent_q2_won is not None:
            raise ValueError("No samples cannot yield a median rent")
        return self

    @classmethod
    def from_component_results(
        cls, *, region_name: Text, housing: HousingScoreResult, commute: CommuteScoreResult,
        facility: FacilityScoreResult, upper_weights: Upper | None = None, total_score: Score | None = None,
    ) -> Self:
        """Project already-computed H/C/F; caller owns same-region Tool dispatch."""
        return cls(region_id=housing.region_id, region_name=region_name, total_score=total_score,
                   scores=DimensionScores(housing=housing.housing_score, commute=commute.commute_score,
                                          life=facility.facility_score),
                   upper_weights=upper_weights, within_budget=housing.within_budget,
                   commute_condition_status=commute.commute_condition_status,
                   monthly_rent_q2_won=housing.monthly_rent_q2_won, sample_count=housing.sample_count,
                   sample_scope=housing.sample_scope, price_sample_rent_filtered=housing.price_sample_rent_filtered)

    def check_weighted_total(self, weights: Upper, *, tolerance: NonnegativeNumber = 1e-6) -> None:
        """Check supplied score against the documented formula, never generate a rank."""
        if self.upper_weights is not None and self.upper_weights != weights:
            raise ValueError("Region weights must match ranking weights")
        if self.total_score is not None:
            expected = sum(getattr(weights, key) * getattr(self.scores, key)
                           for key in ("housing", "commute", "life"))
            if not isclose(self.total_score, expected, rel_tol=0, abs_tol=tolerance):
                raise ValueError("Composite score must match weighted dimension scores")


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


class LowCostRegion(BaseSchema):
    """Separate price-ordered entry; rank in the composite list is not a price rank."""
    region_id: AdminDongId
    region_name: Text
    monthly_rent_q2_won: NonnegativeNumber
    sample_count: PositiveInt
    sample_scope: Text
    within_budget: StrictBool | None
    total_score: Score


class RecommendationResult(BaseSchema):
    default_list: list[RankedRegion]
    within_budget_list: list[RankedRegion]
    low_cost_list: list[LowCostRegion] | None
    ranked_all: list[RankedRegion]
    unscored_regions: list[JsonObject]
    excluded_regions: list[JsonObject]

    @model_validator(mode="after")
    def validate_lists(self) -> Self:
        def unique_ids(items):
            ids = [item.region_id for item in items]
            if len(set(ids)) != len(ids):
                raise ValueError("Recommendation list region ids must be unique")
            return ids

        ranked_ids = unique_ids(self.ranked_all)
        ranked = dict(zip(ranked_ids, self.ranked_all))
        if [item.rank for item in self.ranked_all] != list(range(1, len(ranked_ids) + 1)):
            raise ValueError("Overall ranks must be consecutive and ordered from 1")
        if any(a.total_score < b.total_score for a, b in zip(self.ranked_all, self.ranked_all[1:])):
            raise ValueError("Overall ranking must be descending by total score")
        for items in (self.default_list, self.within_budget_list):
            unique_ids(items)
            if any(ranked.get(item.region_id) != item for item in items):
                raise ValueError("Recommendation subsets must match overall ranked records")
            if [item.rank for item in items] != sorted(item.rank for item in items):
                raise ValueError("Composite subsets must preserve overall rank order")
        if any(item.within_budget is not True for item in self.within_budget_list):
            raise ValueError("Within-budget list requires confirmed budget fit")
        if self.low_cost_list is not None:
            unique_ids(self.low_cost_list)
            if any(a.monthly_rent_q2_won > b.monthly_rent_q2_won
                   for a, b in zip(self.low_cost_list, self.low_cost_list[1:])):
                raise ValueError("Low-cost list must be ascending by median rent")
            for item in self.low_cost_list:
                source = ranked.get(item.region_id)
                if source is None or source.price_sample_rent_filtered is not False:
                    raise ValueError("Low-cost entries require ranked source with verified unfiltered rent sample")
                if any(getattr(item, key) != getattr(source, key) for key in (
                    "region_name", "monthly_rent_q2_won", "sample_count", "sample_scope",
                    "within_budget", "total_score"
                )):
                    raise ValueError("Low-cost entry must match its overall ranked price evidence")

        # Preserve flexible reason metadata, but require unambiguous ID and reason.
        id_adapter = TypeAdapter(AdminDongId)
        disposition = []
        for records in (self.unscored_regions, self.excluded_regions):
            ids = []
            for record in records:
                region_id = id_adapter.validate_python(record.get("region_id"))
                reason = record.get("reason")
                if not isinstance(reason, str) or not reason.strip():
                    raise ValueError("Excluded/unscored region requires a nonblank reason")
                ids.append(region_id)
            if len(set(ids)) != len(ids):
                raise ValueError("Disposition region ids must be unique")
            disposition.append(set(ids))
        if set(ranked_ids) & (disposition[0] | disposition[1]) or disposition[0] & disposition[1]:
            raise ValueError("Ranked, unscored and excluded regions must be disjoint")
        return self
