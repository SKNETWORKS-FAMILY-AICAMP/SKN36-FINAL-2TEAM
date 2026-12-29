
"""로컬 개발용 매핑 Parquet 조회 어댑터.

운영 데이터 승인 또는 활성 릴리스를 대체하지 않는다.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path
import re

from .mapped_trade_repository import (
    MappedRentTrade,
    join_mapped_monthly_trades,
)


LEDGER_COLUMNS = (
    "handled_record_id",
    "record_id",
    "sigungu_code",
    "housing_type",
    "rent_type",
    "contract_type",
    "contract_date",
    "deposit_won",
    "monthly_rent_won",
    "exclusive_area",
    "cancellation_status",
    "quality_status",
)

ASSIGNMENT_COLUMNS = (
    "record_id",
    "sample_id",
    "sigungu_code",
    "admin_dong_id",
    "housing_type",
    "rent_type",
    "period",
    "deposit_won",
    "monthly_rent_won",
    "cancellation_status",
    "admin_quality",
    "parcel_key",
    "data_version",
)

SAMPLE_COLUMNS = (
    "handled_record_id",
    "record_id",
    "source_transaction_id",
    "sample_status",
    "rent_type",
)


@dataclass(frozen=True)
class PinnedParquet:
    """확인된 파일 경로와 해시."""

    path: Path
    sha256: str

    def verify(self) -> None:
        if not re.fullmatch(
            r"[a-f0-9]{64}",
            self.sha256,
        ):
            raise ValueError(
                "Invalid SHA256"
            )

        if not self.path.is_file():
            raise FileNotFoundError(
                self.path.name
            )

        with self.path.open("rb") as file:
            actual = file_digest(
                file,
                "sha256",
            ).hexdigest()

        if actual != self.sha256:
            raise ValueError(
                f"Parquet hash mismatch: "
                f"{self.path.name}"
            )


@dataclass(frozen=True)
class MappedParquetBinding:
    """동일 개발 작업에 사용할 실제 데이터 파일."""

    ledger: PinnedParquet
    assignments: PinnedParquet
    price_samples: PinnedParquet

    data_version: str

    def verify(self) -> None:
        if (
            not isinstance(self.data_version, str)
            or not self.data_version.strip()
        ):
            raise ValueError(
                "Data version is required"
            )

        for source in (
            self.ledger,
            self.assignments,
            self.price_samples,
        ):
            source.verify()


def read_parquet_rows(
    source: PinnedParquet,
    columns: tuple[str, ...],
    *,
    batch_size: int = 8192,
) -> Iterator[dict]:
    """필요한 컬럼만 배치 단위로 읽는다."""

    import pyarrow.parquet as pq

    if batch_size <= 0:
        raise ValueError(
            "Invalid batch size"
        )

    parquet = pq.ParquetFile(
        source.path
    )

    try:
        missing = (
            set(columns)
            - set(parquet.schema_arrow.names)
        )

        if missing:
            raise ValueError(
                "Missing parquet columns: "
                + ", ".join(sorted(missing))
            )

        for batch in parquet.iter_batches(
            columns=list(columns),
            batch_size=batch_size,
        ):
            yield from batch.to_pylist()

    finally:
        parquet.close()


def require_identifier(
    value: object,
) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
    ):
        raise ValueError(
            "Missing source identifier"
        )

    return value


def load_monthly_sample_index(
    source: PinnedParquet,
) -> dict[str, tuple[str, str]]:
    """신규 월세 유효 표본의 거래 계보를 구성한다."""

    index = {}

    for row in read_parquet_rows(
        source,
        SAMPLE_COLUMNS,
    ):
        if row["sample_status"] != "INCLUDED":
            continue

        if row["rent_type"] != "MONTHLY_RENT":
            continue

        record_id = require_identifier(
            row["record_id"]
        )

        if record_id in index:
            raise ValueError(
                "Duplicate included price sample"
            )

        index[record_id] = (
            require_identifier(
                row["handled_record_id"]
            ),
            require_identifier(
                row["source_transaction_id"]
            ),
        )

    return index


def checked_assignment_rows(
    source: PinnedParquet,
    expected: dict[str, tuple[str, str]],
) -> Iterator[dict]:
    """매핑 결과가 유효 거래 표본을 참조하는지 검증한다."""

    seen = set()

    for row in read_parquet_rows(
        source,
        ASSIGNMENT_COLUMNS,
    ):
        if row["rent_type"] == "MONTHLY_RENT":
            record_id = require_identifier(
                row["record_id"]
            )

            sample = expected.get(
                record_id
            )

            if sample is None:
                raise ValueError(
                    "Assignment has no eligible price sample"
                )

            if row["sample_id"] != sample[0]:
                raise ValueError(
                    "Assignment sample ID mismatch"
                )

            if record_id in seen:
                raise ValueError(
                    "Duplicate monthly assignment"
                )

            seen.add(record_id)

        yield row

    if len(seen) != len(expected):
        raise ValueError(
            "Eligible price samples missing assignments"
        )


def checked_ledger_rows(
    source: PinnedParquet,
    expected: dict[str, tuple[str, str]],
) -> Iterator[dict]:
    """실거래 원장과 유효 표본의 원본 거래 ID를 검증한다."""

    for row in read_parquet_rows(
        source,
        LEDGER_COLUMNS,
    ):
        record_id = row["record_id"]

        if record_id in expected:
            sample = expected.pop(
                record_id
            )

            if row["handled_record_id"] != sample[1]:
                raise ValueError(
                    "Ledger source transaction ID mismatch"
                )

        yield row

    if expected:
        raise ValueError(
            "Eligible price samples missing ledger records"
        )


def iter_mapped_parquet_trades(
    binding: MappedParquetBinding,
) -> Iterator[MappedRentTrade]:
    """고정된 실제 파일의 신규 월세 거래를 읽는다.

    반드시 반복자를 끝까지 소비한 뒤
    검증 결과를 사용해야 한다.
    """

    binding.verify()

    expected = load_monthly_sample_index(
        binding.price_samples
    )

    assignments = checked_assignment_rows(
        binding.assignments,
        expected,
    )

    ledger = checked_ledger_rows(
        binding.ledger,
        expected,
    )

    yield from join_mapped_monthly_trades(
        ledger,
        assignments,
        data_version=binding.data_version,
    )

    # 읽는 동안 파일 변경 여부를 재검증한다.
    binding.verify()
