
from unittest.mock import Mock
from uuid import uuid4

import pytest

from backend.app.modules.recommendations import (
    executor as executor_module,
)
from backend.app.modules.recommendations.executor import (
    FixtureRecommendationExecutor,
)
from backend.app.modules.recommendations.fixtures import (
    DATA_VERSION,
    FORMULA_VERSION,
    SUPPORTED_VERSIONS,
)
from backend.app.modules.recommendations.service import (
    _calculate_recommendation,
)


def fixture_snapshot() -> dict:
    """테스트 전용 데이터 판본."""
    return {
        "data_version": DATA_VERSION,
        "formula_version": FORMULA_VERSION,
    }


@pytest.mark.parametrize(
    ("data_version", "formula_version"),
    sorted(SUPPORTED_VERSIONS),
)
def test_fixture_executor_supports_existing_versions(
    data_version,
    formula_version,
):
    executor = FixtureRecommendationExecutor()

    assert executor.supports(
        data_version,
        formula_version,
    )


def test_fixture_executor_rejects_unknown_version():
    executor = FixtureRecommendationExecutor()

    assert not executor.supports(
        "test-unknown-data-version",
        "test-unknown-formula-version",
    )


def test_default_executor_preserves_fixture_execution(
    monkeypatch,
):
    job_id = uuid4()
    snapshot = fixture_snapshot()

    expected = {
        "listing": {},
        "details": {},
    }

    calculate = Mock(return_value=expected)

    monkeypatch.setattr(
        executor_module,
        "build_result",
        calculate,
    )

    result, error = _calculate_recommendation(
        job_id,
        snapshot,
        fail_once=False,
    )

    assert result == expected
    assert error is None

    calculate.assert_called_once_with(
        job_id,
        snapshot,
    )


def test_injected_executor_is_used():
    job_id = uuid4()

    snapshot = {
        "data_version": "test-data-version",
        "formula_version": "test-formula-version",
    }

    executor = Mock()
    executor.supports.return_value = True
    executor.execute.return_value = {
        "listing": {},
        "details": {},
    }

    result, error = _calculate_recommendation(
        job_id,
        snapshot,
        fail_once=False,
        executor=executor,
    )

    assert result == executor.execute.return_value
    assert error is None

    executor.supports.assert_called_once_with(
        snapshot["data_version"],
        snapshot["formula_version"],
    )

    executor.execute.assert_called_once_with(
        job_id,
        snapshot,
    )


def test_unsupported_executor_does_not_fallback(
    monkeypatch,
):
    executor = Mock()
    executor.supports.return_value = False

    fixture_calculate = Mock()

    monkeypatch.setattr(
        executor_module,
        "build_result",
        fixture_calculate,
    )

    result, error = _calculate_recommendation(
        uuid4(),
        fixture_snapshot(),
        fail_once=False,
        executor=executor,
    )

    assert result is None
    assert error == "DATA_UNAVAILABLE"

    executor.execute.assert_not_called()
    fixture_calculate.assert_not_called()


@pytest.mark.parametrize(
    "snapshot",
    [
        {},
        {"data_version": DATA_VERSION},
        {"formula_version": FORMULA_VERSION},
        {
            "data_version": None,
            "formula_version": FORMULA_VERSION,
        },
        {
            "data_version": [],
            "formula_version": FORMULA_VERSION,
        },
        {
            "data_version": "",
            "formula_version": FORMULA_VERSION,
        },
    ],
)
def test_invalid_snapshot_version(snapshot):
    executor = Mock()

    result, error = _calculate_recommendation(
        uuid4(),
        snapshot,
        fail_once=False,
        executor=executor,
    )

    assert result is None
    assert error == "DATA_UNAVAILABLE"

    executor.supports.assert_not_called()
    executor.execute.assert_not_called()


def test_unknown_version_without_executor():
    result, error = _calculate_recommendation(
        uuid4(),
        {
            "data_version": "test-unknown-version",
            "formula_version": FORMULA_VERSION,
        },
        fail_once=False,
    )

    assert result is None
    assert error == "DATA_UNAVAILABLE"


@pytest.mark.parametrize(
    ("exception", "expected_error"),
    [
        (KeyError("missing"), "DATA_UNAVAILABLE"),
        (TypeError("invalid"), "DATA_UNAVAILABLE"),
        (RuntimeError("execution failed"), "INTERNAL_ERROR"),
    ],
)
def test_executor_error_handling(
    exception,
    expected_error,
):
    executor = Mock()
    executor.supports.return_value = True
    executor.execute.side_effect = exception

    result, error = _calculate_recommendation(
        uuid4(),
        fixture_snapshot(),
        fail_once=False,
        executor=executor,
    )

    assert result is None
    assert error == expected_error


def test_fail_once_does_not_execute():
    executor = Mock()

    result, error = _calculate_recommendation(
        uuid4(),
        fixture_snapshot(),
        fail_once=True,
        executor=executor,
    )

    assert result is None
    assert error == "INTERNAL_ERROR"

    executor.supports.assert_not_called()
    executor.execute.assert_not_called()
