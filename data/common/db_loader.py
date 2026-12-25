"""PostgreSQL development ingestion pilot. Python 3.12+."""

from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
import pyarrow as pa
import pyarrow.parquet as pq


BATCH_SIZE = 10_000

REQUIRED_COLUMNS = (
    "base_date",
    "base_rate",
    "stat_code",
    "item_code",
    "quality_status",
    "handling_quality_status",
)


def iter_base_rates(path: Path):
    """Validate and stream Parquet records."""

    parquet = pq.ParquetFile(path)
    schema = parquet.schema_arrow

    missing = set(REQUIRED_COLUMNS) - set(schema.names)

    if missing:
        raise ValueError(f"Missing columns: {sorted(missing)}")

    if schema.field("base_date").type != pa.date32():
        raise TypeError("Invalid base_date type")

    if schema.field("base_rate").type != pa.decimal128(18, 10):
        raise TypeError("Invalid base_rate type")

    if parquet.metadata.num_rows == 0:
        raise ValueError("Empty parquet file")

    for batch in parquet.iter_batches(
        batch_size=BATCH_SIZE,
        columns=list(REQUIRED_COLUMNS),
    ):
        for row in batch.to_pylist():
            day = row["base_date"]
            rate = row["base_rate"]

            if type(day) is not date:
                raise ValueError("Invalid base_date")

            if (
                not isinstance(rate, Decimal)
                or not rate.is_finite()
                or not Decimal("0") <= rate <= Decimal("1")
            ):
                raise ValueError("Invalid base_rate")

            if (
                row["stat_code"],
                row["item_code"],
            ) != ("722Y001", "0101000"):
                raise ValueError("Invalid series code")

            if row["quality_status"] not in ("PASS", "WARNING"):
                raise ValueError("Invalid source quality")

            if row["handling_quality_status"] != "PASS":
                raise ValueError("Invalid handling quality")

            yield day, rate


def load_base_rates(conn, rows):
    """Atomically COPY and UPSERT validated records."""

    stage_name = f"stage_{uuid4().hex}"
    stage = sql.Identifier(stage_name)
    temp_table = sql.Identifier("pg_temp", stage_name)
    copied = 0

    with conn.transaction():
        with conn.cursor() as cur:

            cur.execute(
                sql.SQL("""
                    CREATE TEMP TABLE {} (
                        base_date DATE PRIMARY KEY,
                        base_rate NUMERIC(18,10) NOT NULL
                            CHECK (base_rate BETWEEN 0 AND 1)
                    ) ON COMMIT DROP
                """).format(stage)
            )

            with cur.copy(
                sql.SQL("""
                    COPY {} (base_date, base_rate)
                    FROM STDIN
                """).format(temp_table)
            ) as copy:
                for row in rows:
                    copy.write_row(row)
                    copied += 1

            if copied == 0:
                raise ValueError("No records to load")

            cur.execute(
                sql.SQL("""
                    INSERT INTO dev_ingest.base_rate_history AS dst
                        (base_date, base_rate)
                    SELECT base_date, base_rate
                    FROM {}
                    WHERE TRUE
                    ON CONFLICT (base_date)
                    DO UPDATE SET
                        base_rate = EXCLUDED.base_rate,
                        loaded_at = NOW()
                    WHERE dst.base_rate
                        IS DISTINCT FROM EXCLUDED.base_rate
                """).format(temp_table)
            )

            changed = cur.rowcount

            cur.execute(
                sql.SQL("""
                    SELECT COUNT(*)
                    FROM {} AS src
                    JOIN dev_ingest.base_rate_history AS dst
                      ON src.base_date = dst.base_date
                     AND src.base_rate = dst.base_rate
                """).format(temp_table)
            )

            verified = cur.fetchone()[0]

            if verified != copied:
                raise RuntimeError("Row verification failed")

    return {
        "status": "PASS",
        "copied": copied,
        "changed": changed,
        "unchanged": copied - changed,
        "verified": verified,
    }

