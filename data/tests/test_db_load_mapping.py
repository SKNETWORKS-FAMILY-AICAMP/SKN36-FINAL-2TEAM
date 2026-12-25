from dataclasses import replace
from datetime import date
from decimal import Decimal

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from data.common.db_load_mapping import iter_mapped_rows
from data.common.db_load_registry import DBLoadRegistry


@pytest.fixture
def spec():
    return DBLoadRegistry().get("base_rate_history")


@pytest.fixture
def parquet_path(tmp_path):

    path = tmp_path / "source.parquet"

    table = pa.table({
        "base_rate": pa.array(
            [Decimal("0.025"), Decimal("0.030")],
            type=pa.decimal128(18, 10),
        ),
        "base_date": pa.array(
            [date(2026, 1, 1), date(2026, 1, 2)],
            type=pa.date32(),
        ),
        "unused_column": ["ignore", "ignore"],
    })

    pq.write_table(table, path)

    return path


def test_column_projection(spec, parquet_path):

    rows = list(iter_mapped_rows(parquet_path, spec))

    assert rows == [
        (date(2026, 1, 1), Decimal("0.025")),
        (date(2026, 1, 2), Decimal("0.030")),
    ]


def test_column_rename(spec, parquet_path):

    renamed = replace(
        spec,
        column_mapping={
            "base_rate": "interest_rate",
            "base_date": "record_date",
        },
        primary_keys=("record_date",),
    )

    rows = list(iter_mapped_rows(parquet_path, renamed))

    assert renamed.target_columns == (
        "interest_rate",
        "record_date",
    )

    assert rows[0] == (
        Decimal("0.025"),
        date(2026, 1, 1),
    )


def test_batch_iteration(spec, parquet_path):

    rows = list(
        iter_mapped_rows(
            parquet_path,
            spec,
            batch_size=1,
        )
    )

    assert len(rows) == 2


def test_missing_column(spec, tmp_path):

    path = tmp_path / "missing.parquet"

    pq.write_table(
        pa.table({"base_date": [date(2026, 1, 1)]}),
        path,
    )

    with pytest.raises(
        ValueError, match="MISSING_SOURCE_COLUMNS"
    ):
        list(iter_mapped_rows(path, spec))


def test_null_primary_key(spec, tmp_path):

    path = tmp_path / "null_pk.parquet"

    pq.write_table(
        pa.table({
            "base_date": pa.array(
                [None], type=pa.date32()
            ),
            "base_rate": [0.025],
        }),
        path,
    )

    with pytest.raises(
        ValueError, match="NULL_PRIMARY_KEY"
    ):
        list(iter_mapped_rows(path, spec))


def test_empty_dataset(spec, tmp_path):

    path = tmp_path / "empty.parquet"

    pq.write_table(
        pa.table({
            "base_date": pa.array([], type=pa.date32()),
            "base_rate": pa.array(
                [], type=pa.decimal128(18, 10)
            ),
        }),
        path,
    )

    with pytest.raises(
        ValueError, match="EMPTY_DATASET"
    ):
        list(iter_mapped_rows(path, spec))


@pytest.mark.parametrize("batch_size", [0, -1, True])
def test_invalid_batch_size(spec, parquet_path, batch_size):

    with pytest.raises(
        ValueError, match="INVALID_BATCH_SIZE"
    ):
        list(
            iter_mapped_rows(
                parquet_path,
                spec,
                batch_size=batch_size,
            )
        )
