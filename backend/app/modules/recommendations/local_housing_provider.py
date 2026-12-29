from dataclasses import dataclass
from datetime import date

from .data_contract import HousingCandidateBatch, RecommendationDataRequest
from .housing_aggregation import (
    HousingSamplePolicy, LocalHousingAggregation, aggregate_local_housing,
)
from .parquet_provider import (
    MappedParquetBinding, PinnedParquet,
    iter_mapped_parquet_trades, read_parquet_rows,
)


@dataclass(frozen=True)
class LocalHousingAnalysis:
    aggregation: LocalHousingAggregation
    expansion_required: tuple[str, ...]
    geography_reference_date: date


@dataclass(frozen=True)
class LocalParquetHousingProvider:
    """로컬 개발 전용 추천 데이터 Provider."""

    binding: MappedParquetBinding
    master: PinnedParquet
    policy: HousingSamplePolicy
    period_start: date
    period_end: date
    geography_reference_date: date
    expected_region_count: int

    def __post_init__(self):
        if self.period_start > self.period_end:
            raise ValueError("Invalid provider period")
        if type(self.expected_region_count) is not int or self.expected_region_count < 1:
            raise ValueError("Invalid expected region count")

    def _validate_request(self, request: RecommendationDataRequest) -> None:
        if request.data_version != self.binding.data_version:
            raise ValueError("Provider data version mismatch")
        if (
            request.period_start != self.period_start
            or request.period_end != self.period_end
        ):
            raise ValueError("Provider period mismatch")

    def load_regions(self) -> dict[str, str]:
        self.master.verify()
        regions = {}
        columns = ("admin_dong_id", "eup_myeon_dong_name", "reference_date")

        for row in read_parquet_rows(self.master, columns):
            code = row["admin_dong_id"]
            name = row["eup_myeon_dong_name"]
            if code in regions:
                raise ValueError("Duplicate administrative dong")
            if row["reference_date"] != self.geography_reference_date:
                raise ValueError("Master geography edition mismatch")
            if not isinstance(code, str) or not code.strip():
                raise ValueError("Invalid administrative dong code")
            if not isinstance(name, str) or not name.strip():
                raise ValueError("Invalid administrative dong name")
            regions[code] = name

        if len(regions) != self.expected_region_count:
            raise ValueError("Administrative master coverage mismatch")

        self.master.verify()
        return regions

    def _verify_assignment_edition(self) -> None:
        self.binding.assignments.verify()
        editions = {
            row["geography_reference_date"]
            for row in read_parquet_rows(
                self.binding.assignments, ("geography_reference_date",)
            )
        }
        if editions != {self.geography_reference_date}:
            raise ValueError("Assignment geography edition mismatch")

        self.binding.assignments.verify()

    def load_housing_analysis(
        self, request: RecommendationDataRequest
    ) -> LocalHousingAnalysis:
        self._validate_request(request)
        regions = self.load_regions()
        self._verify_assignment_edition()

        # 반복자 전체 소비 및 무결성 검증 후에만 결과를 반환한다.
        aggregation = aggregate_local_housing(
            iter_mapped_parquet_trades(self.binding),
            regions,
            request,
            policy=self.policy,
        )

        self.master.verify()

        # 실제 공간 조회가 준비되지 않았으므로 임의 확장하지 않는다.
        expansion_required = tuple(
            candidate.admin_dong_id
            for candidate in aggregation.batch.candidates
            if candidate.data_status == "INSUFFICIENT_SAMPLE"
        )

        return LocalHousingAnalysis(
            aggregation=aggregation,
            expansion_required=expansion_required,
            geography_reference_date=self.geography_reference_date,
        )

    def load_housing_candidates(
        self, request: RecommendationDataRequest
    ) -> HousingCandidateBatch:
        return self.load_housing_analysis(request).aggregation.batch