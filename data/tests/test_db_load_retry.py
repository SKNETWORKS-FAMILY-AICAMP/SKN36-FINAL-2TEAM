import json
from unittest.mock import Mock

import pytest
import psycopg

from botocore.exceptions import (
    ClientError,
    EndpointConnectionError,
)

from data.common.db_load_retry import (
    ExecutionJournal,
    is_retryable,
    run_with_retry,
)


def aws_error(code, status):

    return ClientError(
        {
            "Error": {"Code": code},
            "ResponseMetadata": {
                "HTTPStatusCode": status
            },
        },
        "GetObject",
    )


def read_events(journal):

    return [
        json.loads(line)
        for line in journal.path.read_text(
            encoding="utf-8"
        ).splitlines()
    ]


def test_success(tmp_path):

    journal = ExecutionJournal(tmp_path)
    action = Mock(return_value="PASS")

    result = run_with_retry(
        action,
        journal=journal,
        operation="test_success",
    )

    assert result == "PASS"
    assert action.call_count == 1

    assert [
        e["status"] for e in read_events(journal)
    ] == ["STARTED", "SUCCESS"]


def test_transient_retry(tmp_path):

    journal = ExecutionJournal(tmp_path)
    sleep = Mock()

    action = Mock(side_effect=[
        EndpointConnectionError(
            endpoint_url="https://example.invalid"
        ),
        aws_error("SlowDown", 503),
        "PASS",
    ])

    result = run_with_retry(
        action,
        journal=journal,
        operation="test_retry",
        replay_safe=True,
        sleep=sleep,
    )

    assert result == "PASS"
    assert action.call_count == 3

    assert [
        call.args[0] for call in sleep.call_args_list
    ] == [1, 2]

    assert [
        e["status"] for e in read_events(journal)
    ] == [
        "STARTED", "RETRY",
        "STARTED", "RETRY",
        "STARTED", "SUCCESS",
    ]


def test_retry_exhausted(tmp_path):

    journal = ExecutionJournal(tmp_path)

    action = Mock(
        side_effect=aws_error("SlowDown", 503)
    )

    with pytest.raises(ClientError):

        run_with_retry(
            action,
            journal=journal,
            operation="test_exhausted",
            replay_safe=True,
            sleep=Mock(),
        )

    assert action.call_count == 3
    assert read_events(journal)[-1]["status"] == "FAILED"


@pytest.mark.parametrize(
    "error",
    [
        aws_error("AccessDenied", 403),
        aws_error("NoSuchKey", 404),
        ValueError("SHA256_MISMATCH"),
        psycopg.errors.UniqueViolation(),
        psycopg.errors.InsufficientPrivilege(),
        psycopg.OperationalError(),
    ],
)
def test_permanent_error(tmp_path, error):

    journal = ExecutionJournal(tmp_path)
    action = Mock(side_effect=error)

    with pytest.raises(type(error)):

        run_with_retry(
            action,
            journal=journal,
            operation="test_failure",
            replay_safe=True,
            sleep=Mock(),
        )

    assert action.call_count == 1
    assert read_events(journal)[-1]["status"] == "FAILED"


@pytest.mark.parametrize(
    "error",
    [
        psycopg.errors.DeadlockDetected(),
        psycopg.errors.SerializationFailure(),
    ],
)
def test_retryable_database_error(error):

    assert is_retryable(error) is True


def test_unsafe_operation_not_retried(tmp_path):

    journal = ExecutionJournal(tmp_path)

    action = Mock(
        side_effect=aws_error("SlowDown", 503)
    )

    with pytest.raises(ClientError):

        run_with_retry(
            action,
            journal=journal,
            operation="unsafe_operation",
            sleep=Mock(),
        )

    assert action.call_count == 1


def test_secret_not_logged(tmp_path):

    journal = ExecutionJournal(tmp_path)

    secret = "secret-password-example"

    with pytest.raises(ValueError):

        run_with_retry(
            Mock(side_effect=ValueError(secret)),
            journal=journal,
            operation="secret_test",
        )

    content = journal.path.read_text(encoding="utf-8")

    assert secret not in content
    assert "ValueError" in content


@pytest.mark.parametrize(
    "attempts", [0, -1, 6, True]
)
def test_invalid_max_attempts(tmp_path, attempts):

    journal = ExecutionJournal(tmp_path)

    with pytest.raises(
        ValueError, match="INVALID_MAX_ATTEMPTS"
    ):

        run_with_retry(
            Mock(),
            journal=journal,
            operation="invalid_attempts",
            max_attempts=attempts,
        )
