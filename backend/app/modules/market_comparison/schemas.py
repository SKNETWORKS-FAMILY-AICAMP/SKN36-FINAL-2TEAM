
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from ..designs.schemas import (
    DesignInput,
    HousingType,
    VersionedInput,
    Won,
)


NonNegativeCount = Annotated[int, Field(strict=True, ge=0)]
Area = Annotated[
    float,
    Field(strict=True, gt=0, allow_inf_nan=False),
]
Version = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1),
]


class MarketCompareRequest(VersionedInput):
    """외부 API 요청. 예산과 비교 조건은 서버 저장값을 사용한다."""

    calculation_id: UUID


class MarketCoordinate(DesignInput):
    lat: Annotated[
        float,
        Field(strict=True, ge=-90, le=90, allow_inf_nan=False),
    ]
    lon: Annotated[
        float,
        Field(strict=True, ge=-180, le=180, allow_inf_nan=False),
    ]


class MarketScope(DesignInput):
    """서울 신규 월세 거래 조회 조건."""

    housing_types: Annotated[
        list[HousingType],
        Field(min_length=1),
    ]

    max_deposit_won: Won
    min_area_m2: Area | None
    max_area_m2: Area | None

    destination: MarketCoordinate

    max_commute_minutes: Annotated[
        int,
        Field(strict=True, ge=1, le=180),
    ]

    @model_validator(mode="after")
    def validate_area_range(self):
        if (
            self.min_area_m2 is not None
            and self.max_area_m2 is not None
            and self.min_area_m2 > self.max_area_m2
        ):
            raise ValueError(
                "min_area_m2 must not exceed max_area_m2"
            )

        return self


class MarketCompareInput(DesignInput):
    """R1-T02 내부 모델 입력."""

    calculated_rent_limit_won: Won | None
    market_scope: MarketScope
    as_of_date: date
    data_version: Version


class MarketCoverage(DesignInput):
    """통근 평가 범위 및 데이터 커버리지."""

    evaluated_regions: NonNegativeCount
    within_regions: NonNegativeCount
    unknown_regions: NonNegativeCount
    method_version: Version

    @model_validator(mode="after")
    def validate_counts(self):
        if self.within_regions > self.evaluated_regions:
            raise ValueError(
                "within_regions must not exceed evaluated_regions"
            )

        return self


class MarketCompareResult(DesignInput):
    """R1-T02 시장 비교 결과."""

    comparison_status: Literal["SHORT", "SUFFICIENT"] | None

    monthly_rent_q2_won: Won | None
    comparison_rent_won: Won | None

    sample_count: NonNegativeCount

    period_start: date
    period_end: date

    coverage: MarketCoverage

    scope_status: Literal[
        "COMPLETE",
        "PARTIAL",
        "UNKNOWN",
    ]

    data_version: Version

    @model_validator(mode="after")
    def validate_period(self):
        if self.period_start > self.period_end:
            raise ValueError(
                "period_start must not exceed period_end"
            )

        return self

class MarketWarning(DesignInput):
    """시장 비교 과정에서 발생한 데이터 품질 경고."""

    code: str
    message: str


class MarketCompareResponse(MarketCompareResult):
    """회원 시장 월세 비교 API의 외부 응답."""

    design_id: UUID
    version: Annotated[int, Field(strict=True, ge=1)]
    calculation_id: UUID
    monthly_rent_q1_won: Won | None = Field(default=None, exclude_if=lambda value: value is None)
    monthly_rent_q3_won: Won | None = Field(default=None, exclude_if=lambda value: value is None)

    status: Literal[
        "OK",
        "PARTIAL",
        "NO_DATA",
    ]

    warnings: list[MarketWarning] = Field(
        default_factory=list
    )
