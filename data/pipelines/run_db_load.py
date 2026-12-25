"""Approved development database ingestion. Python 3.12+."""

import argparse
import os
from datetime import timedelta
from getpass import getpass
from pathlib import Path
from tempfile import TemporaryDirectory

import boto3
import psycopg
from dotenv import load_dotenv

from data.common.db_loader import iter_base_rates
from data.common.db_source_validation import (
    read_manifest,
    download_verified,
    validate_parquet,
)
from data.pipelines.raw_storage import RawStorage


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def check_approval(conn, manifest_key, entry, rows, missing):
    approval = conn.execute("""
        SELECT row_count, missing_dates
        FROM dev_ingest.load_approval
        WHERE manifest_key = %s
          AND source_key = %s
          AND source_sha256 = %s
          AND dataset_id = 'base_rate_history'
          AND approval_scope = 'DEV_ONLY'
          AND revoked_at IS NULL
    """, (
        manifest_key,
        entry["key"],
        entry["sha256"],
    )).fetchone()

    if approval is None:
        return False

    require(
        approval[0] == rows,
        "APPROVED_ROW_COUNT_MISMATCH",
    )

    require(
        approval[1] == missing,
        "APPROVED_MISSING_DATES_MISMATCH",
    )

    return True


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--env-file", required=True, type=Path
    )

    parser.add_argument(
        "--manifest-key", required=True
    )

    parser.add_argument(
        "--apply", action="store_true",
        help="Check approval; persistent writes remain disabled",
    )

    args = parser.parse_args()

    require(
        args.env_file.is_file(),
        "ENV_FILE_NOT_FOUND",
    )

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
        manifest["validation"]["status"]
        in ("PASS", "PASS_WITH_WARNINGS"),
        "SOURCE_QUALITY_NOT_ACCEPTED",
    )

    entry = manifest["files"][0]

    with TemporaryDirectory(
        prefix="escapehome-db-load-"
    ) as tmp:

        path = Path(tmp) / "base_rate_history.parquet"

        download_verified(
            storage.client,
            storage.common,
            entry,
            path,
        )

        summary = validate_parquet(path)
        rows = summary["rows"]

        require(
            manifest["validation"]["rows"] == rows,
            "MANIFEST_ROW_COUNT_MISMATCH",
        )

        dates = {
            day for day, _ in iter_base_rates(path)
        }

        start, end = min(dates), max(dates)

        missing = [
            start + timedelta(days=i)
            for i in range((end - start).days + 1)
            if start + timedelta(days=i) not in dates
        ]

        print("SOURCE VERIFICATION: PASS")
        print("MANIFEST:", args.manifest_key)
        print("SOURCE KEY:", entry["key"])
        print("SHA256:", entry["sha256"])
        print("ROWS:", rows)
        print("MISSING DATES:", [str(d) for d in missing])

        password = getpass("ETL DB password: ")

        with psycopg.connect(
            host="127.0.0.1",
            port=15432,
            dbname="escapehome_dev",
            user="etl_worker",
            password=password,
            connect_timeout=10,
            autocommit=True,
        ) as conn:

            with conn.transaction():

                if args.apply:
                    conn.execute("""
                        SELECT pg_advisory_xact_lock(
                            hashtextextended(
                                'dev_ingest.base_rate_history', 0
                            )
                        )
                    """)

                approved = check_approval(
                    conn,
                    args.manifest_key,
                    entry,
                    rows,
                    missing,
                )

                print(
                    "DEV APPROVAL:",
                    "PASS" if approved else "NOT APPROVED",
                )

                if not approved:
                    print("DB WRITE: BLOCKED")
                    return 2 if args.apply else 0

                if args.apply:
                    print("DB WRITE: BLOCKED (PILOT_ONLY)")
                    return 2

                print("DRY RUN: PASS")
                print("DB WRITE: SKIPPED")
                return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
