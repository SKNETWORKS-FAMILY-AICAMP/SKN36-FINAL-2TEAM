"""Bounded retries and credential-safe execution logging."""

import json
import os
import re
import time

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from botocore.exceptions import (
    ClientError,
    EndpointConnectionError,
    ConnectTimeoutError,
    ReadTimeoutError,
    ConnectionClosedError,
)

import psycopg


DEFAULT_LOG_DIR = (
    Path(os.environ.get("LOCALAPPDATA") or Path.home())
    / "EscapeHome"
    / "db_loader"
    / "runs"
)

TRANSIENT_AWS_CODES = {
    "SlowDown",
    "Throttling",
    "ThrottlingException",
    "RequestTimeout",
    "ServiceUnavailable",
    "InternalError",
}

TRANSIENT_SQLSTATES = {
    "40001",  # Serialization failure
    "40P01",  # Deadlock
}


class ExecutionJournal:

    def __init__(self, directory=DEFAULT_LOG_DIR):

        self.run_id = str(uuid4())

        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)

        self.path = directory / f"{self.run_id}.jsonl"

        with self.path.open("x", encoding="utf-8"):
            pass

    def record(self, operation, status, attempt, error=None):

        if not re.fullmatch(r"[a-z0-9_]{1,80}", operation):
            raise ValueError("INVALID_OPERATION_NAME")

        event = {
            "run_id": self.run_id,
            "timestamp": datetime.now(
                timezone.utc
            ).isoformat(),
            "operation": operation,
            "status": status,
            "attempt": attempt,
            "error_type": error,
        }

        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(
                json.dumps(event, ensure_ascii=True) + "\n"
            )
            stream.flush()
            os.fsync(stream.fileno())


def is_retryable(exc):

    if isinstance(
        exc,
        (
            EndpointConnectionError,
            ConnectTimeoutError,
            ReadTimeoutError,
            ConnectionClosedError,
        ),
    ):
        return True

    if isinstance(exc, ClientError):

        response = exc.response

        status = response.get(
            "ResponseMetadata", {}
        ).get("HTTPStatusCode")

        code = response.get("Error", {}).get("Code")

        return (
            status in (429, 500, 502, 503, 504)
            or code in TRANSIENT_AWS_CODES
        )

    if isinstance(exc, psycopg.Error):
        return exc.sqlstate in TRANSIENT_SQLSTATES

    return False


def run_with_retry(
    action,
    *,
    journal,
    operation,
    replay_safe=False,
    max_attempts=3,
    sleep=time.sleep,
):

    if type(max_attempts) is not int or not 1 <= max_attempts <= 5:
        raise ValueError("INVALID_MAX_ATTEMPTS")

    for attempt in range(1, max_attempts + 1):

        journal.record(operation, "STARTED", attempt)

        try:
            result = action()

        except Exception as exc:

            retry = (
                replay_safe is True
                and attempt < max_attempts
                and is_retryable(exc)
            )

            journal.record(
                operation,
                "RETRY" if retry else "FAILED",
                attempt,
                error=type(exc).__name__,
            )

            if not retry:
                raise

            delay = min(2 ** (attempt - 1), 8)

            print(
                f"RETRY: {operation} "
                f"attempt={attempt}/{max_attempts} "
                f"delay={delay}s"
            )

            sleep(delay)

        else:

            journal.record(
                operation,
                "SUCCESS",
                attempt,
            )

            return result
