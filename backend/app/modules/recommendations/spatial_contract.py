
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from ..designs.schemas import Coordinate, DesignInput
from ..designs.weights import FACILITY_CODES
from ..market_comparison.schemas import Version

from .data_contract import AdminDongCode


PositiveCount = Annotated[
    int,
    Field(strict=True, ge=1),
]

NonNegativeMetric = Annotated[
    float,
    Field(
        strict=True,
        ge=0,
        allow_inf_nan=False,
    ),
]

MeasurementStatus = Literal[
    "AVAILABLE",
    "ESTIMATED",
    "ROUTE_UNAVAILABLE",
    "MISSING_DATA",
    "NOT_VERIFIED",
    "NOT_APPLICABLE",
]

FacilityStatus = Literal[
    "AVAILABLE",
    "ESTIMATED",
    "NO_FACILITY",
    "ROUTE_UNAVAILABLE",
    "MISSING_DATA",
    "NOT_VERIFIED",
    "NOT_APPLICABLE",
]

RepresentativeStatus = Literal[
    "AVAILABLE",
    "ESTIMATED",
    "INSUFFICIENT_SAMPLE",
    "MISSING_DATA",
    "NOT_VERIFIED",
]


class WGS84Coordinate(Coordinate):
    """WGS84 좌표 범위를 검증한다."""

    longitude: Annotated[
        float,
        Field(
            strict=True,
            ge=-180,
            le=180,
            allow_inf_nan=False,
        ),
    ]

    latitude: Annotated[
        float,
        Field(
            strict=True,
            ge=-90,
            le=90,
            allow_inf_nan=False,
        ),
    ]


class EvidenceVersion(DesignInput):
    """원천 데이터 및 평가 방법의 판본."""

    data_version: Version
    method_version: Version


class SpatialEvaluationRequest(DesignInput):
    """대표점·통근·시설 평가의 내부 요청 계약."""

    data_version: Version

    candidate_dong_ids: Annotated[
        list[AdminDongCode],
        Field(min_length=1),
    ]

    destination: WGS84Coordinate

    max_commute_minutes: Annotated[
        int,
        Field(strict=True, ge=1, le=180),
    ]

    facility_codes: list[str]

    @model_validator(mode="after")
    def validate_request(self) -> Self:
        if (
            len(self.candidate_dong_ids)
            != len(set(self.candidate_dong_ids))
        ):
            raise ValueError(
                "Duplicate candidate dong"
            )

        if (
            len(self.facility_codes)
            != len(set(self.facility_codes))
        ):
            raise ValueError(
                "Duplicate facility code"
            )

        if set(self.facility_codes) - set(FACILITY_CODES):
            raise ValueError(
                "Unsupported facility code"
            )

        return self


class CommuteObservation(DesignInput):
    """대표점에서 사용자 목적지까지의 통근 평가."""

    data_status: MeasurementStatus

    minutes: NonNegativeMetric | None

    access_mode: Literal[
        "WALK",
        "BUS",
        "UNKNOWN",
    ]

    station_name: str | None = None

    @model_validator(mode="after")
    def validate_measurement(self) -> Self:
        measured = self.data_status in {
            "AVAILABLE",
            "ESTIMATED",
        }

        if measured != (self.minutes is not None):
            raise ValueError(
                "Commute status and duration mismatch"
            )

        return self


class FacilityObservation(DesignInput):
    """대표점별 특정 생활시설의 보행 접근성."""

    data_status: FacilityStatus

    walking_distance_m: NonNegativeMetric | None

    coverage_verified: Annotated[
        bool,
        Field(strict=True),
    ]

    # 시설 부재를 확인한 실제 탐색 범위.
    # 아직 운영 기준값을 임의로 지정하지 않는다.
    search_limit_m: Annotated[
        float,
        Field(
            strict=True,
            gt=0,
            allow_inf_nan=False,
        ),
    ] | None = None

    @model_validator(mode="after")
    def validate_measurement(self) -> Self:
        measured = self.data_status in {
            "AVAILABLE",
            "ESTIMATED",
        }

        if measured != (
            self.walking_distance_m is not None
        ):
            raise ValueError(
                "Facility status and distance mismatch"
            )

        if self.data_status == "AVAILABLE":
            if not self.coverage_verified:
                raise ValueError(
                    "Facility coverage is not verified"
                )

        if self.data_status == "NO_FACILITY":
            if (
                not self.coverage_verified
                or self.search_limit_m is None
            ):
                raise ValueError(
                    "Facility absence is not verified"
                )

        return self


class RepresentativePointEvidence(DesignInput):
    """대표점과 해당 지점의 공간 평가 결과."""

    point_no: PositiveCount

    coordinate: WGS84Coordinate

    trade_count: PositiveCount

    data_status: Literal[
        "AVAILABLE",
        "ESTIMATED",
    ]

    commute: CommuteObservation

    facilities: dict[
        str,
        FacilityObservation,
    ]

    @model_validator(mode="after")
    def validate_facilities(self) -> Self:
        if set(self.facilities) - set(FACILITY_CODES):
            raise ValueError(
                "Unsupported facility code"
            )

        return self


class RegionSpatialEvidence(DesignInput):
    """행정동 하나의 대표점 및 접근성 평가 결과."""

    admin_dong_id: AdminDongCode

    data_status: RepresentativeStatus

    representative_points: list[
        RepresentativePointEvidence
    ]

    @model_validator(mode="after")
    def validate_points(self) -> Self:
        measured = self.data_status in {
            "AVAILABLE",
            "ESTIMATED",
        }

        if measured != bool(
            self.representative_points
        ):
            raise ValueError(
                "Representative status and points mismatch"
            )

        point_numbers = [
            point.point_no
            for point in self.representative_points
        ]

        if len(point_numbers) != len(set(point_numbers)):
            raise ValueError(
                "Duplicate representative point"
            )

        return self


class SpatialEvaluationBatch(DesignInput):
    """하나의 추천 요청에 대한 공간 평가 결과."""

    # 실거래 추천 요청과 연결되는 판본.
    data_version: Version

    # 각 원천 데이터의 독립적인 판본 및 평가 방법.
    representative_source: EvidenceVersion | None
    commute_source: EvidenceVersion | None
    facility_source: EvidenceVersion | None

    regions: list[RegionSpatialEvidence]

    @model_validator(mode="after")
    def validate_batch(self) -> Self:
        codes = [
            region.admin_dong_id
            for region in self.regions
        ]

        if len(codes) != len(set(codes)):
            raise ValueError(
                "Duplicate spatial region"
            )

        points = [
            point
            for region in self.regions
            for point in region.representative_points
        ]

        if points and self.representative_source is None:
            raise ValueError(
                "Missing representative source version"
            )

        for point in points:
            if (
                point.commute.minutes is not None
                and self.commute_source is None
            ):
                raise ValueError(
                    "Missing commute source version"
                )

            for facility in point.facilities.values():
                requires_source = facility.data_status in {
                    "AVAILABLE",
                    "ESTIMATED",
                    "NO_FACILITY",
                }

                if (
                    requires_source
                    and self.facility_source is None
                ):
                    raise ValueError(
                        "Missing facility source version"
                    )

        return self
