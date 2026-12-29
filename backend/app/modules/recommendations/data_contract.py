
from datetime import date
from typing import Annotated, Literal, Self

from pydantic import StringConstraints, model_validator

from ..designs.schemas import (
    DesignInput,
    HousingType,
    HousingWithRent,
)
from ..market_comparison.schemas import (
    NonNegativeCount,
    Version,
)


AdminDongCode = Annotated[
    str,
    StringConstraints(pattern=r"^11[0-9]{8}$"),
]

DongName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
    ),
]

SampleScope = Literal[
    "DONG",
    "R500",
    "R1000",
    "GU",
]

HousingDataStatus = Literal[
    "AVAILABLE",
    "INSUFFICIENT_SAMPLE",
    "MISSING_DATA",
    "NOT_VERIFIED",
]


class RecommendationDataRequest(DesignInput):
    """추천용 실거래 데이터 조회 조건."""

    housing: HousingWithRent

    data_version: Version

    period_start: date
    period_end: date

    @model_validator(mode="after")
    def validate_conditions(self) -> Self:
        housing = self.housing

        if self.period_start > self.period_end:
            raise ValueError(
                "Invalid transaction period"
            )

        if (
            housing.min_deposit < 0
            or housing.max_deposit < 0
            or housing.min_deposit > housing.max_deposit
        ):
            raise ValueError(
                "Invalid deposit range"
            )

        for area in (
            housing.min_area_m2,
            housing.max_area_m2,
        ):
            if area is not None and area <= 0:
                raise ValueError(
                    "Area must be positive"
                )

        if (
            housing.min_area_m2 is not None
            and housing.max_area_m2 is not None
            and housing.min_area_m2 > housing.max_area_m2
        ):
            raise ValueError(
                "Invalid area range"
            )

        return self


class HousingSample(DesignInput):
    """행정동별 주거비 계산용 거래 집계."""

    sample_scope: SampleScope

    # 공간 확장 이후 전체 유효 거래 표본
    sample_count: NonNegativeCount
    matching_count: NonNegativeCount

    # 공간 확장 이전 행정동 내부 거래 표본
    dong_sample_count: NonNegativeCount
    dong_matching_count: NonNegativeCount

    # 전체 유효 표본의 주택 유형별 거래 수
    housing_type_counts: dict[
        HousingType,
        NonNegativeCount,
    ]

    @model_validator(mode="after")
    def validate_counts(self) -> Self:
        if self.matching_count > self.sample_count:
            raise ValueError(
                "Matching count exceeds sample count"
            )

        if self.dong_sample_count > self.sample_count:
            raise ValueError(
                "Dong count exceeds sample count"
            )

        if (
            self.dong_matching_count
            > self.dong_sample_count
        ):
            raise ValueError(
                "Dong matching count exceeds dong count"
            )

        if (
            self.dong_matching_count
            > self.matching_count
        ):
            raise ValueError(
                "Dong matching count exceeds matching count"
            )

        # 공간 확장 표본의 미충족 거래 수도
        # 행정동 내부 미충족 거래 수 이상이어야 한다.
        if (
            self.dong_sample_count
            - self.dong_matching_count
            > self.sample_count
            - self.matching_count
        ):
            raise ValueError(
                "Invalid expanded sample counts"
            )

        if (
            sum(self.housing_type_counts.values())
            != self.sample_count
        ):
            raise ValueError(
                "Housing type counts mismatch"
            )

        if self.sample_scope == "DONG":
            if (
                self.sample_count
                != self.dong_sample_count
                or self.matching_count
                != self.dong_matching_count
            ):
                raise ValueError(
                    "Dong sample scope mismatch"
                )

        return self


class HousingCandidate(DesignInput):
    """행정동별 주거비 분석 데이터."""

    admin_dong_id: AdminDongCode
    dong_name: DongName

    data_status: HousingDataStatus

    housing_sample: HousingSample | None

    @model_validator(mode="after")
    def validate_data_status(self) -> Self:
        if self.data_status in {
            "AVAILABLE",
            "INSUFFICIENT_SAMPLE",
        }:
            if self.housing_sample is None:
                raise ValueError(
                    "Housing sample is required"
                )

        elif self.housing_sample is not None:
            raise ValueError(
                "Unverified data must not contain "
                "ranking samples"
            )

        return self


class HousingCandidateBatch(DesignInput):
    """동일 판본 및 거래 기간의 행정동 조회 결과."""

    data_version: Version

    period_start: date
    period_end: date

    candidates: list[HousingCandidate]

    @model_validator(mode="after")
    def validate_batch(self) -> Self:
        if self.period_start > self.period_end:
            raise ValueError(
                "Invalid transaction period"
            )

        codes = [
            item.admin_dong_id
            for item in self.candidates
        ]

        if len(codes) != len(set(codes)):
            raise ValueError(
                "Duplicate administrative dong"
            )

        return self
