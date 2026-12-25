"""Verify S3 processed candidates without database writes."""

import argparse
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

import boto3
from botocore.config import Config
from dotenv import load_dotenv

from data.common.db_source_validation import (
    PREFIX,
    MANIFEST_PATTERN,
    read_manifest,
    download_verified,
    validate_parquet,
)


def main():
    parser = argparse.ArgumentParser()

    mode = parser.add_mutually_exclusive_group(
        required=True
    )

    mode.add_argument("--list", action="store_true")
    mode.add_argument("--manifest-key")

    parser.add_argument("--env-file", type=Path)

    args = parser.parse_args()

    if args.env_file:
        if not args.env_file.is_file():
            raise FileNotFoundError(args.env_file)

        load_dotenv(args.env_file, override=False)

    bucket = os.environ.get("S3_PROCESSED_BUCKET", "")
    owner = os.environ.get(
        "S3_PROCESSED_BUCKET_OWNER", ""
    )

    if not re.fullmatch(
        r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket
    ):
        raise ValueError("Invalid processed bucket")

    if not re.fullmatch(r"[0-9]{12}", owner):
        raise ValueError("Invalid bucket owner")

    client = boto3.client(
        "s3",
        config=Config(
            connect_timeout=10,
            read_timeout=60,
            retries={
                "mode": "standard",
                "total_max_attempts": 1,
            },
        ),
    )

    common = {
        "Bucket": bucket,
        "ExpectedBucketOwner": owner,
    }

    client.head_bucket(**common)
    print("S3 CONNECTION: PASS")

    if args.list:
        paginator = client.get_paginator(
            "list_objects_v2"
        )

        keys = []

        for page in paginator.paginate(
            **common,
            Prefix=f"{PREFIX}/runs/",
        ):
            for obj in page.get("Contents", []):
                if MANIFEST_PATTERN.fullmatch(obj["Key"]):
                    keys.append(obj["Key"])

        for key in sorted(keys, reverse=True):
            print(key)

        print("MANIFEST COUNT:", len(keys))
        return

    manifest = read_manifest(
        client,
        common,
        args.manifest_key,
    )

    print("MANIFEST VALIDATION: PASS")

    with TemporaryDirectory(
        prefix="escapehome-db-source-"
    ) as tmp:
        path = Path(tmp) / "base_rate_history.parquet"

        download_verified(
            client,
            common,
            manifest["files"][0],
            path,
        )

        print("SHA256 VALIDATION: PASS")
        print("FILE SIZE VALIDATION: PASS")

        result = validate_parquet(path)

        print("PARQUET VALIDATION: PASS")
        print(json.dumps(result, indent=2))

    print("SERVICE ELIGIBLE: FALSE")
    print("DB WRITE: BLOCKED")
    print("SOURCE VERIFICATION: PASS")


if __name__ == "__main__":
    main()

