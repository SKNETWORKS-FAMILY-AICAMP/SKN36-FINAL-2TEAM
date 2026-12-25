"""Registry-driven S3 to PostgreSQL rollback-only smoke test."""

import argparse
import os

from pathlib import Path
from tempfile import TemporaryDirectory
from getpass import getpass
from uuid import uuid4

import boto3
import psycopg

from psycopg import sql
from dotenv import load_dotenv

from data.common.db_load_registry import DBLoadRegistry
from data.common.db_load_mapping import iter_mapped_rows
from data.common.universal_db_loader import load_rows
from data.common.db_source_validation import (
    read_manifest,
    download_verified,
    validate_parquet,
)
from data.pipelines.raw_storage import RawStorage


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument("--dataset", required=True)
    parser.add_argument("--env-file", required=True, type=Path)
    parser.add_argument("--manifest-key", required=True)

    args = parser.parse_args()

    spec = DBLoadRegistry().get(args.dataset)

    require(
        spec.status == "PILOT_ONLY"
        and spec.service_enabled is False,
        "INVALID_PILOT_CONFIGURATION",
    )

    require(
        spec.dataset_id == "base_rate_history",
        "SOURCE_VALIDATOR_NOT_REGISTERED",
    )

    require(args.env_file.is_file(), "ENV_FILE_NOT_FOUND")

    load_dotenv(args.env_file, override=False)

    storage = RawStorage(
        boto3.client("s3"),
        os.environ["S3_PROCESSED_BUCKET"],
        os.environ["S3_PROCESSED_BUCKET_OWNER"],
    )

    storage.check()

    manifest = read_manifest(
        storage.client,
        storage.common,
        args.manifest_key,
    )

    require(
        manifest["dataset_id"] == spec.dataset_id,
        "DATASET_MISMATCH",
    )

    print("REGISTRY: PASS")
    print("DATASET:", spec.dataset_id)
    print("REGISTERED TARGET:", spec.target)
    print("COLUMN MAPPING:", dict(spec.column_mapping))

    with TemporaryDirectory(
        prefix="registry-db-smoke-"
    ) as tmp:

        path = Path(tmp) / "source.parquet"

        download_verified(
            storage.client,
            storage.common,
            manifest["files"][0],
            path,
        )

        summary = validate_parquet(path)
        expected = summary["rows"]

        require(
            manifest["validation"]["rows"] == expected,
            "MANIFEST_ROW_COUNT_MISMATCH",
        )

        print("SOURCE VALIDATION: PASS")
        print("SOURCE ROWS:", expected)

        with psycopg.connect(
            host="127.0.0.1",
            port=15432,
            dbname="escapehome_dev",
            user="etl_worker",
            password=getpass("ETL DB password: "),
            connect_timeout=10,
            autocommit=True,
        ) as conn:

            temp_name = f"pilot_{uuid4().hex}"

            with conn.transaction(force_rollback=True):

                conn.execute(
                    sql.SQL("""
                        CREATE TEMP TABLE {}
                        (LIKE {} INCLUDING ALL)
                        ON COMMIT DROP
                    """).format(
                        sql.Identifier(temp_name),
                        sql.Identifier(
                            spec.target_schema,
                            spec.target_table,
                        ),
                    )
                )

                params = {
                    "schema": "pg_temp",
                    "table": temp_name,
                    "columns": spec.target_columns,
                    "primary_keys": spec.primary_keys,
                }

                first = load_rows(
                    conn,
                    **params,
                    rows=iter_mapped_rows(path, spec),
                )

                require(
                    first["copied"]
                    == first["changed"]
                    == first["verified"]
                    == expected,
                    "FIRST_LOAD_FAILED",
                )

                print("FIRST LOAD:", first)

                second = load_rows(
                    conn,
                    **params,
                    rows=iter_mapped_rows(path, spec),
                )

                require(
                    second["changed"] == 0
                    and second["verified"] == expected,
                    "IDEMPOTENCY_FAILED",
                )

                print("SECOND LOAD:", second)

            exists = conn.execute(
                "SELECT to_regclass(%s)",
                (f"pg_temp.{temp_name}",),
            ).fetchone()[0]

            require(
                exists is None,
                "TEMP_TABLE_CLEANUP_FAILED",
            )

            print("ROLLBACK: PASS")
            print("TEMP TABLE CLEANUP: PASS")

    print("SERVICE DB WRITE: BLOCKED")
    print("REGISTRY DB LOADER: PASS")


if __name__ == "__main__":
    main()
