"""Rollback-only smoke test for the universal loader."""

from decimal import Decimal
from getpass import getpass

import psycopg

from data.common.universal_db_loader import load_rows


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():

    params = {
        "schema": "pg_temp",
        "table": "universal_loader_smoke",
        "columns": (
            "id",
            "region_name",
            "monthly_rent",
            "location",
            "embedding",
        ),
        "primary_keys": ("id",),
    }

    rows = [
        (
            1,
            "test_region_a",
            Decimal("500000.00"),
            "SRID=4326;POINT(126.978 37.5665)",
            "[0.1,0.2,0.3]",
        ),
        (
            2,
            "test_region_b",
            Decimal("650000.00"),
            "SRID=4326;POINT(127.027 37.498)",
            "[0.4,0.5,0.6]",
        ),
    ]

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
                CREATE TEMP TABLE universal_loader_smoke (
                    id BIGINT PRIMARY KEY,
                    region_name TEXT NOT NULL,
                    monthly_rent NUMERIC(18,2) NOT NULL,
                    location GEOMETRY(POINT, 4326) NOT NULL,
                    embedding VECTOR(3) NOT NULL
                ) ON COMMIT DROP
            """)

            first = load_rows(
                conn, **params, rows=rows
            )

            require(
                first["changed"] == 2,
                "FIRST_LOAD_FAILED",
            )

            print("FIRST LOAD:", first)

            second = load_rows(
                conn, **params, rows=rows
            )

            require(
                second["changed"] == 0,
                "IDEMPOTENCY_FAILED",
            )

            print("IDEMPOTENCY:", second)

            modified = [
                (
                    1,
                    "test_region_a",
                    Decimal("550000.00"),
                    rows[0][3],
                    rows[0][4],
                ),
                rows[1],
            ]

            third = load_rows(
                conn, **params, rows=modified
            )

            require(
                third["changed"] == 1,
                "UPDATE_FAILED",
            )

            print("UPDATE:", third)

            result = conn.execute("""
                SELECT
                    monthly_rent,
                    ST_SRID(location),
                    ST_GeometryType(location),
                    vector_dims(embedding)
                FROM pg_temp.universal_loader_smoke
                WHERE id = 1
            """).fetchone()

            require(
                result == (
                    Decimal("550000.00"),
                    4326,
                    "ST_Point",
                    3,
                ),
                "TYPE_VERIFICATION_FAILED",
            )

            print("POSTGRESQL: PASS")
            print("POSTGIS: PASS")
            print("PGVECTOR: PASS")

            try:
                load_rows(
                    conn,
                    **params,
                    rows=[rows[0], rows[0]],
                )
            except psycopg.errors.UniqueViolation:
                print("DUPLICATE DETECTION: PASS")
            else:
                raise RuntimeError(
                    "DUPLICATE_NOT_REJECTED"
                )

            remaining = conn.execute("""
                SELECT COUNT(*)
                FROM pg_temp.universal_loader_smoke
            """).fetchone()[0]

            require(
                remaining == 2,
                "ROLLBACK_FAILED",
            )

            print("FAILED BATCH ROLLBACK: PASS")

        exists = conn.execute("""
            SELECT to_regclass(
                'pg_temp.universal_loader_smoke'
            )
        """).fetchone()[0]

        require(
            exists is None,
            "TEST_TABLE_NOT_REMOVED",
        )

        print("TEST TABLE CLEANUP: PASS")

    print("UNIVERSAL DB LOADER SMOKE TEST: PASS")


if __name__ == "__main__":
    main()
