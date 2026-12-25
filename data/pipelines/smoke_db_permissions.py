"""Verify ingestion permissions using the real ETL account."""

from getpass import getpass

import psycopg


def expect_denied(conn, label, query):

    try:
        with conn.transaction(force_rollback=True):
            conn.execute(query)

    except psycopg.errors.InsufficientPrivilege:
        print(f"{label}: PASS")
    else:
        raise RuntimeError(f"{label}: ACCESS NOT BLOCKED")


def main():

    with psycopg.connect(
        host="127.0.0.1",
        port=15432,
        dbname="escapehome_dev",
        user="etl_worker",
        password=getpass("ETL DB password: "),
        connect_timeout=10,
        autocommit=True,
    ) as conn:

        conn.execute("""
            SELECT COUNT(*)
            FROM dev_ingest.base_rate_history
        """).fetchone()

        print("READ ACCESS: PASS")

        tests = {
            "DIRECT INSERT BLOCKED": """
                INSERT INTO dev_ingest.base_rate_history
                    (base_date, base_rate)
                SELECT DATE '1800-01-01', 0.025
                WHERE FALSE
            """,
            "DIRECT UPDATE BLOCKED": """
                UPDATE dev_ingest.base_rate_history
                SET base_rate = 0.025
                WHERE FALSE
            """,
            "DIRECT DELETE BLOCKED": """
                DELETE FROM dev_ingest.base_rate_history
                WHERE FALSE
            """,
            "HISTORY MODIFICATION BLOCKED": """
                UPDATE dev_ingest.load_history
                SET changed = 0
                WHERE FALSE
            """,
            "APPROVAL BYPASS BLOCKED": """
                UPDATE dev_ingest.load_approval
                SET revoked_at = NULL
                WHERE FALSE
            """,
            "PERMANENT TABLE CREATION BLOCKED": """
                CREATE TABLE dev_ingest.permission_smoke (
                    id INTEGER PRIMARY KEY
                )
            """,
        }

        for label, query in tests.items():
            expect_denied(conn, label, query)

        with conn.transaction(force_rollback=True):

            conn.execute("""
                CREATE TEMP TABLE permission_smoke (
                    id INTEGER PRIMARY KEY
                ) ON COMMIT DROP
            """)

            with conn.cursor() as cur:
                with cur.copy("""
                    COPY pg_temp.permission_smoke (id)
                    FROM STDIN
                """) as copy:
                    copy.write_row((1,))
                    copy.write_row((2,))

            count = conn.execute("""
                SELECT COUNT(*)
                FROM pg_temp.permission_smoke
            """).fetchone()[0]

            if count != 2:
                raise RuntimeError("TEMP_COPY_FAILED")

            print("TEMP TABLE CREATION: PASS")
            print("TEMP TABLE COPY: PASS")

        print("DB PERMISSION SMOKE TEST: PASS")


if __name__ == "__main__":
    main()
