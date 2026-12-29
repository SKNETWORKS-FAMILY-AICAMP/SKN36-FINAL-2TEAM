from threading import Event
from unittest.mock import MagicMock, Mock
from uuid import uuid4

import pytest

from backend.app.api.errors import ApiError
from backend.app.modules.recommendations import lease
from backend.app.modules.recommendations.service import (
    RETRYABLE_ERRORS, _calculate_recommendation,
)


@pytest.mark.parametrize("exception, expected", [
    (ApiError(504, "MODEL_TIMEOUT", "timeout"), "MODEL_TIMEOUT"),
    (ApiError(503, "MODEL_PROVIDER_UNAVAILABLE", "unavailable"), "MODEL_PROVIDER_UNAVAILABLE"),
    (ApiError(503, "RECOMMENDATION_DATA_UNAVAILABLE", "missing"), "DATA_UNAVAILABLE"),
    (ApiError(502, "INVALID_MODEL_RESPONSE", "invalid"), "MODEL_EVALUATION_FAILED"),
    (TimeoutError(), "MODEL_TIMEOUT"),
    (ConnectionError(), "MODEL_PROVIDER_UNAVAILABLE"),
    (ValueError(), "DATA_UNAVAILABLE"),
    (FileNotFoundError(), "DATA_UNAVAILABLE"),
    (RuntimeError(), "INTERNAL_ERROR"),
])
def test_executor_error_classification(exception, expected):
    executor = Mock()
    executor.supports.return_value = True
    executor.execute.side_effect = exception
    result, error = _calculate_recommendation(
        uuid4(),
        {"data_version": "test-data", "formula_version": "test-formula"},
        fail_once=False, executor=executor,
    )
    assert result is None
    assert error == expected


def test_retryable_errors():
    assert RETRYABLE_ERRORS == {
        "INTERNAL_ERROR", "MODEL_TIMEOUT",
        "MODEL_PROVIDER_UNAVAILABLE", "WORKER_LEASE_EXPIRED",
    }


def test_heartbeat_uses_separate_session(monkeypatch):
    called = Event()
    session_factory = MagicMock()
    session = session_factory.return_value.__enter__.return_value
    job_id, claim_id = uuid4(), uuid4()

    def renew(db, actual_job, actual_claim):
        assert db is session
        assert actual_job == job_id
        assert actual_claim == claim_id
        called.set()
        return False

    monkeypatch.setattr(lease, "HEARTBEAT_SECONDS", 0.01)
    monkeypatch.setattr(lease, "renew_development_claim", renew)

    with lease.development_heartbeat(session_factory, job_id, claim_id):
        assert called.wait(timeout=3)

    session_factory.assert_called_once()
    session_factory.return_value.__exit__.assert_called_once()