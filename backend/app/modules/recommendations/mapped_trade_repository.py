
from collections.abc import Iterable, Mapping
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, model_validator

from ..designs.schemas import (
    DesignInput,
    HousingType,
    Won,
)
from ..market_comparison.schemas import Version

from .data_contract import AdminDongCode


AssignmentQuality = Literal[
    "CONFIRMED",
    "ESTIMATED",
    "UNVERIFIED",
]

SourceRow = Mapping[str, object]


class MappedRentTrade(DesignInput):
    """행정동 매핑과 원장이 결합된 신규 월세 거래."""

    record_id: Version

    sigungu_code: Annotated[
        str,
        Field(pattern=r"^11[0-9]{3}$"),
    ]

    admin_dong_id: AdminDongCode | None

    assignment_quality: AssignmentQuality

    housing_type: HousingType

    contract_date: date

    deposit_won: Won

    monthly_rent_won: Annotated[
        int,
        Field(strict=True, gt=0),
    ]

    exclusive_area: Annotated[
        Decimal,
        Field(gt=0, allow_inf_nan=False),
    ] | None

    cancellation_status: str | None

    parcel_key: str | None

    data_version: Version

    @model_validator(mode="after")
    def validate_assignment(self):
        if self.assignment_quality == "UNVERIFIED":
            if self.admin_dong_id is not None:
                raise ValueError(
                    "Unverified assignment has dong code"
                )

        elif self.admin_dong_id is None:
            raise ValueError(
                "Assigned trade has no dong code"
            )

        if (
            self.admin_dong_id is not None
            and self.admin_dong_id[:5]
            != self.sigungu_code
        ):
            raise ValueError(
                "District and dong mismatch"
            )

        return self


def normalize_assignment_quality(
    admin_dong_id: str | None,
    source_quality: str | None,
) -> AssignmentQuality:
    """기존 데이터 핸들링의 배정 품질 계약을 변환한다."""

    if admin_dong_id is None:
        if source_quality == "Unverified":
            return "UNVERIFIED"

    else:
        if source_quality is None:
            return "CONFIRMED"

        if source_quality == "Estimated":
            return "ESTIMATED"

    raise ValueError(
        "Invalid source assignment quality"
    )


def validate_source_pair(
    ledger: SourceRow,
    assignment: SourceRow,
) -> None:
    """동일 거래의 원장과 매핑 결과인지 확인한다."""

    shared_fields = (
        "record_id",
        "sigungu_code",
        "housing_type",
        "rent_type",
        "deposit_won",
        "monthly_rent_won",
        "cancellation_status",
    )

    for field in shared_fields:
        if ledger[field] != assignment[field]:
            raise ValueError(
                f"Transaction field mismatch: {field}"
            )

    contract_date = ledger["contract_date"]

    if type(contract_date) is not date:
        raise ValueError(
            "Invalid source contract date"
        )

    if (
        contract_date.isoformat()[:7]
        != assignment["period"]
    ):
        raise ValueError(
            "Transaction period mismatch"
        )

    if ledger["contract_type"] != "NEW":
        raise ValueError(
            "Non-new contract in price sample"
        )

    if ledger["quality_status"] not in {
        "PASS",
        "WARNING",
    }:
        raise ValueError(
            "Invalid transaction source quality"
        )

    if ledger["cancellation_status"] == "CANCELLED":
        raise ValueError(
            "Cancelled transaction in price sample"
        )


def build_mapped_trade(
    ledger: SourceRow,
    assignment: SourceRow,
) -> MappedRentTrade:
    """동일 거래의 실제 원장과 행정동 배정 결과를 결합한다."""

    validate_source_pair(
        ledger,
        assignment,
    )

    if assignment["rent_type"] != "MONTHLY_RENT":
        raise ValueError(
            "Expected monthly rent transaction"
        )

    admin_dong_id = assignment["admin_dong_id"]

    quality = normalize_assignment_quality(
        admin_dong_id,
        assignment["admin_quality"],
    )

    return MappedRentTrade(
        record_id=ledger["record_id"],
        sigungu_code=ledger["sigungu_code"],
        admin_dong_id=admin_dong_id,
        assignment_quality=quality,
        housing_type=ledger["housing_type"],
        contract_date=ledger["contract_date"],
        deposit_won=ledger["deposit_won"],
        monthly_rent_won=ledger["monthly_rent_won"],

        # 연면적을 전용면적으로 대체하지 않는다.
        exclusive_area=ledger["exclusive_area"],

        cancellation_status=ledger["cancellation_status"],
        parcel_key=assignment["parcel_key"],
        data_version=assignment["data_version"],
    )


def join_mapped_monthly_trades(
    ledger_rows: Iterable[SourceRow],
    assignment_rows: Iterable[SourceRow],
    *,
    data_version: str,
) -> Iterable[MappedRentTrade]:
    """매핑 결과의 거래 ID를 기준으로 신규 월세 원장을 결합한다."""

    if not isinstance(data_version, str) or not data_version.strip():
        raise ValueError(
            "Data version is required"
        )

    assignments: dict[str, SourceRow] = {}
    seen_assignments: set[str] = set()

    for row in assignment_rows:
        record_id = row["record_id"]

        if (
            not isinstance(record_id, str)
            or not record_id.strip()
        ):
            raise ValueError(
                "Invalid assignment record ID"
            )

        if record_id in seen_assignments:
            raise ValueError(
                "Duplicate assignment record"
            )

        seen_assignments.add(record_id)

        if row["data_version"] != data_version:
            raise ValueError(
                "Assignment data version mismatch"
            )

        # 전세는 신규 월세 추천 표본에서 제외한다.
        if row["rent_type"] == "MONTHLY_RENT":
            assignments[record_id] = row

        elif row["rent_type"] != "JEONSE":
            raise ValueError(
                "Unknown assignment rent type"
            )

    seen_ledger: set[str] = set()

    for row in ledger_rows:
        record_id = row["record_id"]

        if (
            not isinstance(record_id, str)
            or not record_id.strip()
        ):
            raise ValueError(
                "Invalid ledger record ID"
            )

        if record_id in seen_ledger:
            raise ValueError(
                "Duplicate ledger record"
            )

        seen_ledger.add(record_id)

        assignment = assignments.pop(
            record_id,
            None,
        )

        if assignment is None:
            continue

        yield build_mapped_trade(
            row,
            assignment,
        )

    if assignments:
        raise ValueError(
            "Assignment records missing from ledger"
        )
