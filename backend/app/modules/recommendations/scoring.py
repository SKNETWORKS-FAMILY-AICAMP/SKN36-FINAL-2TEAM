
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from ..designs.lifestyle_schemas import Weights
from ..designs.schemas import DesignInput
from ..designs.weights import normalize_weights
from ..market_comparison.schemas import Version

from .data_contract import (
    AdminDongCode,
    HousingCandidate,
    HousingCandidateBatch,
)


Score = Annotated[
    float,
    Field(
        strict=True,
        ge=0,
        le=100,
        allow_inf_nan=False,
    ),
]

PositiveInt = Annotated[
    int,
    Field(strict=True, ge=1),
]

CommuteStatus = Literal[
    "WITHIN",
    "EXCEEDS",
    "UNKNOWN",
]


class RankingPolicy(DesignInput):
    """명시적으로 지정하는 추천 산식 정책."""

    formula_version: Version

    min_sample_count: PositiveInt
    min_dong_matches: PositiveInt
    limit: PositiveInt


class RegionComponentScores(DesignInput):
    """모델 또는 공간 평가 모듈의 지역별 평가 결과."""

    admin_dong_id: AdminDongCode

    commute_status: CommuteStatus

    average_commute_minutes: Annotated[
        float,
        Field(
            strict=True,
            ge=0,
            allow_inf_nan=False,
        ),
    ] | None

    commute_score: Score | None

    facility_score: Score | None

    @model_validator(mode="after")
    def validate_commute(self) -> Self:
        if self.commute_status == "UNKNOWN":
            if (
                self.average_commute_minutes is not None
                or self.commute_score is not None
            ):
                raise ValueError(
                    "Unknown commute must not have score"
                )

        elif self.average_commute_minutes is None:
            raise ValueError(
                "Commute duration is required"
            )

        if self.commute_status == "WITHIN":
            if self.commute_score is None:
                raise ValueError(
                    "Commute score is required"
                )

        elif self.commute_score is not None:
            raise ValueError(
                "Excluded commute must not have score"
            )

        return self


class ComponentScoreBatch(DesignInput):
    """동일 추천 판본의 지역별 평가 결과."""

    data_version: Version
    formula_version: Version

    regions: list[RegionComponentScores]

    @model_validator(mode="after")
    def validate_regions(self) -> Self:
        codes = [
            item.admin_dong_id
            for item in self.regions
        ]

        if len(codes) != len(set(codes)):
            raise ValueError(
                "Duplicate component region"
            )

        return self


@dataclass(frozen=True)
class ScoredRegion:
    candidate: HousingCandidate

    components: RegionComponentScores

    housing_score: Decimal | None
    total_score: Decimal | None

    within_limits: bool

    exclusion_reason: Literal[
        "COMMUTE_EXCEEDS",
        "COMMUTE_UNKNOWN",
        "MISSING_COMPONENT",
    ] | None


@dataclass(frozen=True)
class RankingResult:
    data_version: str
    formula_version: str

    default_list: tuple[ScoredRegion, ...]
    within_limits_list: tuple[ScoredRegion, ...]

    unscored: tuple[ScoredRegion, ...]

    scored_count: int
    within_limits_count: int
    commute_unknown_count: int


def calculate_housing_score(
    candidate: HousingCandidate,
    *,
    min_sample_count: int,
) -> Decimal | None:
    """유효 거래 중 예산 조건 충족 비율을 계산한다."""

    if (
        type(min_sample_count) is not int
        or min_sample_count < 1
    ):
        raise ValueError(
            "Invalid minimum sample count"
        )

    sample = candidate.housing_sample

    if (
        candidate.data_status != "AVAILABLE"
        or sample is None
        or sample.sample_count < min_sample_count
    ):
        return None

    # 순위 산정 전까지 소수점 반올림하지 않는다.
    return (
        Decimal(100)
        * Decimal(sample.matching_count)
        / Decimal(sample.sample_count)
    )


def calculate_weighted_score(
    scores: tuple[
        Decimal | None,
        Decimal | None,
        Decimal | None,
    ],
    weights: Weights,
) -> Decimal | None:
    """확정된 상위 가중치로 종합 점수를 계산한다."""

    factors = (
        Decimal(str(weights.housing_cost_weight)),
        Decimal(str(weights.commute_weight)),
        Decimal(str(weights.facility_weight)),
    )

    if (
        any(not 0 <= weight <= 1 for weight in factors)
        or sum(factors) != Decimal(1)
    ):
        raise ValueError(
            "Weights must be normalized"
        )

    total = Decimal(0)

    for score, weight in zip(
        scores,
        factors,
        strict=True,
    ):
        if score is not None:
            if not score.is_finite() or not 0 <= score <= 100:
                raise ValueError(
                    "Invalid component score"
                )

        # 가중치가 0이면 점수 누락이 총점에 영향을 주지 않는다.
        if weight == 0:
            continue

        # 양의 가중치 항목이 누락되면 총점을 계산하지 않는다.
        if score is None:
            return None

        total += weight * score

    return total


def to_decimal(
    value: float | None,
) -> Decimal | None:
    if value is None:
        return None

    return Decimal(str(value))


def validate_commute_limit(
    component: RegionComponentScores,
    max_commute_minutes: int,
) -> None:
    """모델의 통근 판정과 사용자 상한이 일치하는지 확인한다."""

    minutes = component.average_commute_minutes

    if minutes is None:
        return

    expected = (
        "WITHIN"
        if minutes <= max_commute_minutes
        else "EXCEEDS"
    )

    if component.commute_status != expected:
        raise ValueError(
            "Commute limit classification mismatch"
        )


def rank_regions(
    housing_batch: HousingCandidateBatch,
    component_batch: ComponentScoreBatch,
    weights: Weights,
    *,
    max_commute_minutes: int,
    policy: RankingPolicy,
) -> RankingResult:
    """주거비·통근·생활시설 평가를 결합하고 순위를 결정한다."""

    if (
        type(max_commute_minutes) is not int
        or not 1 <= max_commute_minutes <= 180
    ):
        raise ValueError(
            "Invalid maximum commute time"
        )

    if housing_batch.data_version != component_batch.data_version:
        raise ValueError(
            "Ranking data version mismatch"
        )

    if component_batch.formula_version != policy.formula_version:
        raise ValueError(
            "Ranking formula version mismatch"
        )

    # 이미 사용자가 확정한 가중치를 임의로 보정하지 않는다.
    if normalize_weights(weights) != weights:
        raise ValueError(
            "Confirmed weights must be normalized"
        )

    components = {
        item.admin_dong_id: item
        for item in component_batch.regions
    }

    housing_codes = {
        candidate.admin_dong_id
        for candidate in housing_batch.candidates
    }

    if housing_codes != set(components):
        raise ValueError(
            "Ranking candidate coverage mismatch"
        )

    ranked = []
    unscored = []

    for candidate in housing_batch.candidates:
        component = components[
            candidate.admin_dong_id
        ]

        validate_commute_limit(
            component,
            max_commute_minutes,
        )

        housing_score = calculate_housing_score(
            candidate,
            min_sample_count=policy.min_sample_count,
        )

        sample = candidate.housing_sample

        within_limits = (
            sample is not None
            and sample.dong_matching_count
            >= policy.min_dong_matches
        )

        reason = None
        total_score = None

        # 통근 제한은 가중치와 관계없는 필수 조건이다.
        if component.commute_status == "EXCEEDS":
            reason = "COMMUTE_EXCEEDS"

        elif component.commute_status == "UNKNOWN":
            reason = "COMMUTE_UNKNOWN"

        else:
            total_score = calculate_weighted_score(
                (
                    housing_score,
                    to_decimal(component.commute_score),
                    to_decimal(component.facility_score),
                ),
                weights,
            )

            if total_score is None:
                reason = "MISSING_COMPONENT"

        result = ScoredRegion(
            candidate=candidate,
            components=component,
            housing_score=housing_score,
            total_score=total_score,
            within_limits=within_limits,
            exclusion_reason=reason,
        )

        if total_score is None:
            unscored.append(result)

        else:
            ranked.append(result)

    # 실제 정밀 점수 기준 정렬 후 행정동 코드로 동점 처리.
    ranked.sort(
        key=lambda item: (
            -item.total_score,
            item.candidate.admin_dong_id,
        )
    )

    unscored.sort(
        key=lambda item: item.candidate.admin_dong_id
    )

    within = [
        item
        for item in ranked
        if item.within_limits
    ]

    return RankingResult(
        data_version=housing_batch.data_version,
        formula_version=policy.formula_version,
        default_list=tuple(
            ranked[:policy.limit]
        ),
        within_limits_list=tuple(
            within[:policy.limit]
        ),
        unscored=tuple(unscored),
        scored_count=len(ranked),
        within_limits_count=len(within),
        commute_unknown_count=sum(
            item.exclusion_reason == "COMMUTE_UNKNOWN"
            for item in unscored
        ),
    )
