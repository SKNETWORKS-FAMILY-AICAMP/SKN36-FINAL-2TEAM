
from dataclasses import replace
from datetime import date
from decimal import Decimal
from hashlib import file_digest

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from backend.app.modules.recommendations.parquet_provider import (
    MappedParquetBinding,
    PinnedParquet,
    iter_mapped_parquet_trades,
    read_parquet_rows,
)


def write_parquet(
    path,
    rows,
) -> PinnedParquet:
    pq.write_table(
        pa.Table.from_pylist(rows),
        path,
    )

    with path.open("rb") as file:
        sha256 = file_digest(
            file,
            "sha256",
        ).hexdigest()

    return PinnedParquet(
        path=path,
        sha256=sha256,
    )


@pytest.fixture
def source_rows():
    """실제 데이터와 무관한 합성 테스트 표본."""

    ledger = {
        "handled_record_id": "test-source-001",
        "record_id": "test-record-001",
        "sigungu_code": "11680",
        "housing_type": "OFFICETEL",
        "rent_type": "MONTHLY_RENT",
        "contract_type": "NEW",
        "contract_date": date(2026, 11, 15),
        "deposit_won": 10_000_000,
        "monthly_rent_won": 600_000,
        "exclusive_area": Decimal("25.5000"),
        "cancellation_status": None,
        "quality_status": "PASS",
    }

    assignment = {
        "record_id": "test-record-001",
        "sample_id": "test-sample-001",
        "sigungu_code": "11680",
        "admin_dong_id": "1168051000",
        "housing_type": "OFFICETEL",
        "rent_type": "MONTHLY_RENT",
        "period": "2026-11",
        "deposit_won": 10_000_000,
        "monthly_rent_won": 600_000,
        "cancellation_status": None,
        "admin_quality": None,
        "parcel_key": "test-parcel",
        "data_version": "test-data-v1",
    }

    sample = {
        "handled_record_id": "test-sample-001",
        "record_id": "test-record-001",
        "source_transaction_id": "test-source-001",
        "sample_status": "INCLUDED",
        "rent_type": "MONTHLY_RENT",
    }

    return {
        "ledger": [ledger],
        "assignments": [assignment],
        "price_samples": [sample],
    }


def make_binding(
    tmp_path,
    rows,
):
    return MappedParquetBinding(
        ledger=write_parquet(
            tmp_path / "ledger.parquet",
            rows["ledger"],
        ),
        assignments=write_parquet(
            tmp_path / "assignments.parquet",
            rows["assignments"],
        ),
        price_samples=write_parquet(
            tmp_path / "samples.parquet",
            rows["price_samples"],
        ),
        data_version="test-data-v1",
    )


def test_load_mapped_parquet(
    tmp_path,
    source_rows,
):
    binding = make_binding(
        tmp_path,
        source_rows,
    )

    trades = list(
        iter_mapped_parquet_trades(
            binding
        )
    )

    assert len(trades) == 1
    assert trades[0].record_id == "test-record-001"
    assert trades[0].assignment_quality == "CONFIRMED"
    assert trades[0].cancellation_status is None
    assert trades[0].exclusive_area == Decimal("25.5000")


def test_parquet_hash_mismatch(
    tmp_path,
    source_rows,
):
    binding = make_binding(
        tmp_path,
        source_rows,
    )

    binding = replace(
        binding,
        ledger=replace(
            binding.ledger,
            sha256="0" * 64,
        ),
    )

    with pytest.raises(
        ValueError,
        match="Parquet hash mismatch",
    ):
        list(
            iter_mapped_parquet_trades(
                binding
            )
        )


def test_missing_parquet_file(
    tmp_path,
):
    source = PinnedParquet(
        path=tmp_path / "missing.parquet",
        sha256="0" * 64,
    )

    with pytest.raises(FileNotFoundError):
        source.verify()


def test_missing_required_column(
    tmp_path,
    source_rows,
):
    binding = make_binding(
        tmp_path,
        source_rows,
    )

    with pytest.raises(
        ValueError,
        match="Missing parquet columns",
    ):
        list(
            read_parquet_rows(
                binding.ledger,
                ("missing_column",),
            )
        )


def test_excluded_sample_cannot_be_used(
    tmp_path,
    source_rows,
):
    source_rows["price_samples"][0][
        "sample_status"
    ] = "EXCLUDED"

    binding = make_binding(
        tmp_path,
        source_rows,
    )

    with pytest.raises(
        ValueError,
        match="no eligible price sample",
    ):
        list(
            iter_mapped_parquet_trades(
                binding
            )
        )


def test_assignment_sample_id_mismatch(
    tmp_path,
    source_rows,
):
    source_rows["assignments"][0][
        "sample_id"
    ] = "wrong-sample"

    binding = make_binding(
        tmp_path,
        source_rows,
    )

    with pytest.raises(
        ValueError,
        match="Assignment sample ID mismatch",
    ):
        list(
            iter_mapped_parquet_trades(
                binding
            )
        )


def test_ledger_source_id_mismatch(
    tmp_path,
    source_rows,
):
    source_rows["ledger"][0][
        "handled_record_id"
    ] = "wrong-source"

    binding = make_binding(
        tmp_path,
        source_rows,
    )

    with pytest.raises(
        ValueError,
        match="Ledger source transaction ID mismatch",
    ):
        list(
            iter_mapped_parquet_trades(
                binding
            )
        )


def test_duplicate_included_sample(
    tmp_path,
    source_rows,
):
    source_rows["price_samples"].append(
        source_rows["price_samples"][0].copy()
    )

    binding = make_binding(
        tmp_path,
        source_rows,
    )

    with pytest.raises(
        ValueError,
        match="Duplicate included price sample",
    ):
        list(
            iter_mapped_parquet_trades(
                binding
            )
        )


def test_missing_assignment_for_sample(
    tmp_path,
    source_rows,
):
    extra = {
        **source_rows["price_samples"][0],
        "record_id": "test-record-002",
        "handled_record_id": "test-sample-002",
    }

    source_rows["price_samples"].append(
        extra
    )

    binding = make_binding(
        tmp_path,
        source_rows,
    )

    with pytest.raises(
        ValueError,
        match="missing assignments",
    ):
        list(
            iter_mapped_parquet_trades(
                binding
            )
        )


def test_missing_ledger_for_sample(
    tmp_path,
    source_rows,
):
    source_rows["ledger"][0][
        "record_id"
    ] = "different-record"

    binding = make_binding(
        tmp_path,
        source_rows,
    )

    with pytest.raises(
        ValueError,
        match="missing ledger records",
    ):
        list(
            iter_mapped_parquet_trades(
                binding
            )
        )


def test_data_version_mismatch(
    tmp_path,
    source_rows,
):
    binding = make_binding(
        tmp_path,
        source_rows,
    )

    binding = replace(
        binding,
        data_version="test-data-v2",
    )

    with pytest.raises(
        ValueError,
        match="Assignment data version mismatch",
    ):
        list(
            iter_mapped_parquet_trades(
                binding
            )
        )


def test_file_changed_during_iteration(
    tmp_path,
    source_rows,
):
    binding = make_binding(
        tmp_path,
        source_rows,
    )

    trades = iter_mapped_parquet_trades(
        binding
    )

    assert next(trades).record_id == "test-record-001"

    # 아직 처리 중인 파일 대신 이미 읽은 표본 파일을 변경한다.
    with binding.price_samples.path.open("ab") as file:
        file.write(b"changed")

    with pytest.raises(
        ValueError,
        match="Parquet hash mismatch",
    ):
        list(trades)
