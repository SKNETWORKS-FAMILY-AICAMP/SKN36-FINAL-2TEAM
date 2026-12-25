"""End-to-end spatial and vector ingestion smoke test."""

from functools import partial
from getpass import getpass
from pathlib import Path
from tempfile import TemporaryDirectory

import psycopg
import pyarrow as pa
import pyarrow.parquet as pq
import shapely

from data.common.db_load_registry import LoadSpec
from data.common.db_load_transforms import (
    geometry_to_ewkb,
    vector_to_pgvector,
    iter_transformed_rows,
)
from data.common.universal_db_loader import load_rows


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


SPEC = LoadSpec(
    dataset_id="spatial_vector_smoke",
    domain="test",
    source_format="parquet",
    target_schema="pg_temp",
    target_table="spatial_vector_smoke",
    primary_keys=("region_id",),
    column_mapping={
        "source_id": "region_id",
        "source_name": "region_name",
        "point_wkb": "location",
        "boundary_wkt": "boundary",
        "vector_values": "embedding",
    },
    load_strategy="upsert",
    status="PILOT_ONLY",
    service_enabled=False,
)

CONVERTERS = {
    "location": partial(
        geometry_to_ewkb,
        srid=4326,
        geometry_type="Point",
    ),
    "boundary": partial(
        geometry_to_ewkb,
        srid=4326,
        geometry_type="MultiPolygon",
    ),
    "embedding": partial(
        vector_to_pgvector,
        dimensions=3,
    ),
}

BOUNDARY = (
    "MULTIPOLYGON(((126 37,128 37,"
    "128 38,126 38,126 37)))"
)


def write_source(path, *, modified=False, invalid=False):

    vectors = [
        [0.7, 0.8, 0.9] if modified else [0.1, 0.2, 0.3],
        [0.4, 0.5] if invalid else [0.4, 0.5, 0.6],
    ]

    table = pa.table({
        "source_id": ["test_001", "test_002"],
        "source_name": [
            "modified_region" if modified else "region_a",
            "region_b",
        ],
        "point_wkb": [
            shapely.to_wkb(
                shapely.Point(
                    127.1 if modified else 127,
                    37.5,
                )
            ),
            shapely.to_wkb(
                shapely.Point(127.2, 37.6)
            ),
        ],
        "boundary_wkt": [BOUNDARY, BOUNDARY],
        "vector_values": vectors,
    })

    pq.write_table(table, path)


def execute_load(conn, path):

    return load_rows(
        conn,
        schema=SPEC.target_schema,
        table=SPEC.target_table,
        columns=SPEC.target_columns,
        primary_keys=SPEC.primary_keys,
        rows=iter_transformed_rows(
            path,
            SPEC,
            converters=CONVERTERS,
        ),
    )


def fingerprint(conn):

    return conn.execute("""
        SELECT
            region_id,
            region_name,
            ST_AsEWKB(location),
            ST_AsEWKB(boundary),
            embedding::text
        FROM pg_temp.spatial_vector_smoke
        ORDER BY region_id
    """).fetchall()


def main():

    with TemporaryDirectory(
        prefix="spatial-vector-smoke-"
    ) as tmp:

        path = Path(tmp) / "source.parquet"
        write_source(path)

        print("PARQUET GENERATION: PASS")

        with psycopg.connect(
            host="127.0.0.1",
            port=15432,
            dbname="escapehome_dev",
            user="etl_worker",
            password=getpass("ETL DB password: "),
            connect_timeout=10,
            autocommit=True,
        ) as conn:

            print("DB CONNECTION: PASS")

            with conn.transaction(force_rollback=True):

                conn.execute("""
                    CREATE TEMP TABLE spatial_vector_smoke (
                        region_id TEXT PRIMARY KEY,
                        region_name TEXT NOT NULL,
                        location GEOMETRY(POINT, 4326)
                            NOT NULL,
                        boundary GEOMETRY(MULTIPOLYGON, 4326)
                            NOT NULL,
                        embedding VECTOR(3) NOT NULL
                    ) ON COMMIT DROP
                """)

                first = execute_load(conn, path)

                require(
                    first["changed"] == 2
                    and first["verified"] == 2,
                    "FIRST_LOAD_FAILED",
                )

                print("FIRST LOAD:", first)

                second = execute_load(conn, path)

                require(
                    second["changed"] == 0
                    and second["verified"] == 2,
                    "IDEMPOTENCY_FAILED",
                )

                print("IDEMPOTENCY:", second)

                valid = conn.execute("""
                    SELECT COUNT(*)
                    FROM pg_temp.spatial_vector_smoke
                    WHERE ST_SRID(location) = 4326
                      AND ST_SRID(boundary) = 4326
                      AND ST_IsValid(location)
                      AND ST_IsValid(boundary)
                      AND ST_Covers(boundary, location)
                      AND vector_dims(embedding) = 3
                """).fetchone()[0]

                require(valid == 2, "TYPE_VALIDATION_FAILED")

                print("WKB POINT: PASS")
                print("WKT MULTIPOLYGON: PASS")
                print("SRID VALIDATION: PASS")
                print("SPATIAL CONTAINMENT: PASS")
                print("VECTOR DIMENSIONS: PASS")

                distance = conn.execute("""
                    SELECT embedding <-> '[0.1,0.2,0.3]'::vector
                    FROM pg_temp.spatial_vector_smoke
                    WHERE region_id = 'test_001'
                """).fetchone()[0]

                require(
                    abs(distance) < 1e-6,
                    "VECTOR_DISTANCE_FAILED",
                )

                print("VECTOR DISTANCE: PASS")

                # Update geometry, text and embedding.
                write_source(path, modified=True)

                updated = execute_load(conn, path)

                require(
                    updated["changed"] == 1
                    and updated["verified"] == 2,
                    "UPDATE_FAILED",
                )

                print("UPDATE:", updated)

                before = fingerprint(conn)

                # A later invalid row must roll back the entire batch.
                write_source(path, invalid=True)

                try:
                    execute_load(conn, path)
                except ValueError as exc:

                    require(
                        str(exc) == "VECTOR_DIMENSION_MISMATCH",
                        "UNEXPECTED_VALIDATION_ERROR",
                    )

                    print("INVALID VECTOR REJECTION: PASS")

                else:
                    raise RuntimeError(
                        "INVALID_VECTOR_ACCEPTED"
                    )

                require(
                    fingerprint(conn) == before,
                    "BATCH_ROLLBACK_FAILED",
                )

                print("BATCH ROLLBACK: PASS")

            remaining = conn.execute("""
                SELECT to_regclass(
                    'pg_temp.spatial_vector_smoke'
                )
            """).fetchone()[0]

            require(
                remaining is None,
                "TEMP_TABLE_CLEANUP_FAILED",
            )

            print("TEMP TABLE CLEANUP: PASS")

    print("PERSISTENT DB WRITE: NONE")
    print("SPATIAL VECTOR E2E TEST: PASS")


if __name__ == "__main__":
    main()
