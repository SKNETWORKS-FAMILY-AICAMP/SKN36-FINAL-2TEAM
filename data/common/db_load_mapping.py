"""Streaming Parquet projection for registered database datasets."""

from pathlib import Path

import pyarrow.parquet as pq

from data.common.db_load_registry import LoadSpec


BATCH_SIZE = 10_000


def iter_mapped_rows(
    path: Path,
    spec: LoadSpec,
    batch_size: int = BATCH_SIZE,
):
    if type(batch_size) is not int or batch_size <= 0:
        raise ValueError("INVALID_BATCH_SIZE")

    if spec.source_format != "parquet":
        raise ValueError("UNSUPPORTED_SOURCE_FORMAT")

    parquet = pq.ParquetFile(path)

    source_columns = spec.source_columns
    target_columns = spec.target_columns

    schema_columns = parquet.schema_arrow.names

    if len(schema_columns) != len(set(schema_columns)):
        raise ValueError("DUPLICATE_SOURCE_COLUMN")

    missing = set(source_columns) - set(schema_columns)

    if missing:
        raise ValueError(
            f"MISSING_SOURCE_COLUMNS: {sorted(missing)}"
        )

    if parquet.metadata.num_rows <= 0:
        raise ValueError("EMPTY_DATASET")

    pk_indexes = tuple(
        target_columns.index(pk)
        for pk in spec.primary_keys
    )

    for batch in parquet.iter_batches(
        batch_size=batch_size,
        columns=list(source_columns),
    ):

        data = batch.to_pydict()

        # Preserve registry column order.
        for row in zip(
            *(data[col] for col in source_columns),
            strict=True,
        ):
            if any(row[i] is None for i in pk_indexes):
                raise ValueError("NULL_PRIMARY_KEY")

            yield row
