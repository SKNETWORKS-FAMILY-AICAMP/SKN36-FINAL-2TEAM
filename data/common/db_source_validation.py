"""Read-only verification of processed S3 candidates."""

from contextlib import closing

import base64
import hashlib
import json
import re
from pathlib import Path

from data.common.db_loader import iter_base_rates


DATASET_ID = "base_rate_history"
PREFIX = f"processed/candidates/finance/{DATASET_ID}"
MAX_FILE_BYTES = 4 * 1024**3
MAX_MANIFEST_BYTES = 1024**2

MANIFEST_PATTERN = re.compile(
    rf"{PREFIX}/runs/"
    r"(\d{8}T\d{6}Z_[0-9a-f]{32})/manifest\.json"
)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def verify_checksum(response, digest):
    expected = base64.b64encode(digest).decode("ascii")

    require(
        response.get("ChecksumSHA256") == expected,
        "S3_CHECKSUM_MISMATCH",
    )


def read_manifest(client, common, key):
    match = MANIFEST_PATTERN.fullmatch(key)

    require(match is not None, "INVALID_MANIFEST_KEY")

    response = client.get_object(
        **common,
        Key=key,
        ChecksumMode="ENABLED",
    )

    with closing(response["Body"]) as body:
        raw = body.read(MAX_MANIFEST_BYTES + 1)

    require(
        0 < len(raw) <= MAX_MANIFEST_BYTES,
        "INVALID_MANIFEST_SIZE",
    )

    require(
        len(raw) == response["ContentLength"],
        "MANIFEST_SIZE_MISMATCH",
    )

    verify_checksum(response, hashlib.sha256(raw).digest())

    manifest = json.loads(raw)

    require(
        manifest["dataset_id"] == DATASET_ID,
        "DATASET_MISMATCH",
    )

    require(
        manifest["domain"] == "finance",
        "DOMAIN_MISMATCH",
    )

    require(
        manifest["run_id"] == match.group(1),
        "RUN_ID_MISMATCH",
    )

    require(
        manifest["status"] == "PROCESSED_CANDIDATE",
        "INVALID_MANIFEST_STATUS",
    )

    require(
        manifest["service_eligible"] is False,
        "UNEXPECTED_CANDIDATE_ELIGIBILITY",
    )

    require(
        len(manifest["files"]) == 1,
        "INVALID_FILE_COUNT",
    )

    return manifest


def download_verified(client, common, entry, output: Path):
    sha256 = entry["sha256"]
    size = entry["bytes"]
    key = entry["key"]

    require(
        re.fullmatch(r"[0-9a-f]{64}", sha256),
        "INVALID_SHA256",
    )

    require(
        type(size) is int and 0 < size <= MAX_FILE_BYTES,
        "INVALID_FILE_SIZE",
    )

    require(
        key == (
            f"{PREFIX}/objects/{sha256}/"
            "base_rate_history.parquet"
        ),
        "INVALID_OBJECT_KEY",
    )

    response = client.get_object(
        **common,
        Key=key,
        ChecksumMode="ENABLED",
    )

    digest = hashlib.sha256()
    total = 0

    with closing(response["Body"]) as body:
        require(
            response["ContentLength"] == size,
            "CONTENT_LENGTH_MISMATCH",
        )

        with output.open("xb") as stream:
            for block in body.iter_chunks(
                chunk_size=1024 * 1024
            ):
                total += len(block)

                require(
                    total <= size,
                    "DOWNLOAD_SIZE_EXCEEDED",
                )

                digest.update(block)
                stream.write(block)

    require(total == size, "FILE_SIZE_MISMATCH")

    require(
        digest.hexdigest() == sha256,
        "FILE_SHA256_MISMATCH",
    )

    verify_checksum(response, digest.digest())

    return output


def validate_parquet(path: Path):
    dates = set()
    min_rate = None
    max_rate = None

    for day, rate in iter_base_rates(path):
        require(
            day not in dates,
            "DUPLICATE_BASE_DATE",
        )

        dates.add(day)

        min_rate = rate if min_rate is None else min(
            min_rate, rate
        )

        max_rate = rate if max_rate is None else max(
            max_rate, rate
        )

    require(bool(dates), "EMPTY_DATASET")

    return {
        "rows": len(dates),
        "min_date": str(min(dates)),
        "max_date": str(max(dates)),
        "min_rate": str(min_rate),
        "max_rate": str(max_rate),
    }

