import json
from dataclasses import replace
from hashlib import sha256

import httpx
import pytest

from backend.app.config import Settings
from backend.app.modules.recommendations.runtime import (
    build_development_executor,
    load_development_profile,
    validate_mock_endpoint,
)


@pytest.fixture
def settings():
    return Settings(
        database_url="sqlite://",
        jwt_secret="x" * 32,
        terms_version="2026-12",
        privacy_version="2026-12",
    )


@pytest.fixture
def runtime_context(tmp_path, settings):
    """Factory 검증용 합성 파일이며 실제 거래 데이터가 아니다."""
    sources = {}

    for name in ("ledger", "assignments", "price_samples", "admin_master"):
        content = f"test-{name}".encode()
        file = tmp_path / f"{name}.parquet"
        file.write_bytes(content)
        sources[name] = {
            "path": file.name,
            "sha256": sha256(content).hexdigest(),
        }

    config = {
        "data_version": "test-data-v1",
        "period_start": "2025-12-01",
        "period_end": "2026-11-30",
        "geography_reference_date": "2026-10-30",
        "expected_region_count": 2,
        **sources,
        "housing_sample_policy": {
            "include_estimated": False,
            "include_unknown_cancellation": False,
            "min_sample_count": 30,
        },
        "ranking_policy": {
            "formula_version": "test-formula-v1",
            "min_sample_count": 30,
            "min_dong_matches": 10,
            "limit": 3,
        },
        "legal_to_admin": {
            "1168010100": ["1168051000", "1168052000"],
        },
    }

    path = tmp_path / "runtime.json"
    path.write_text(json.dumps(config), encoding="utf-8")

    settings = replace(
        settings,
        app_env="development",
        recommendation_job_mode="DEVELOPMENT",
        recommendation_development_config=str(path),
        recommendation_evaluation_endpoint=(
            "http://127.0.0.1:8001/internal/v1/recommendations/evaluate"
        ),
        model_service_token="test-token",
    )
    return settings, path, config


def test_fixture_mode_is_default(settings):
    assert settings.recommendation_job_mode == "FIXTURE"
    assert load_development_profile(settings) is None


def test_fixture_mode_has_no_development_executor(settings):
    with httpx.Client() as client:
        assert build_development_executor(settings, client, None) is None


def test_load_development_profile(runtime_context):
    settings, _, _ = runtime_context
    profile = load_development_profile(settings)
    snapshot = profile.snapshot_fields()

    assert snapshot["execution_mode"] == "MOCK"
    assert snapshot["data_version"] == "test-data-v1"
    assert snapshot["source_binding"]["expected_region_count"] == 2
    assert profile.legal_to_admin["1168010100"] == frozenset({
        "1168051000", "1168052000",
    })


def test_factory_builds_executor(runtime_context):
    settings, _, _ = runtime_context
    profile = load_development_profile(settings)

    with httpx.Client() as client:
        executor = build_development_executor(settings, client, profile)
        assert executor.supports("test-data-v1", "test-formula-v1")
        assert executor.job_profile.snapshot_fields() == profile.snapshot_fields()


def test_development_requires_explicit_environment(runtime_context):
    settings, _, _ = runtime_context

    with pytest.raises(ValueError, match="APP_ENV=development"):
        replace(settings, app_env="production")


def test_live_mode_not_supported(settings):
    with pytest.raises(ValueError, match="Invalid RECOMMENDATION_JOB_MODE"):
        replace(settings, recommendation_job_mode="LIVE")


@pytest.mark.parametrize("field", [
    "recommendation_development_config",
    "recommendation_evaluation_endpoint",
    "model_service_token",
])
def test_incomplete_configuration(runtime_context, field):
    settings, _, _ = runtime_context

    with pytest.raises(ValueError, match="configuration is incomplete"):
        replace(settings, **{field: ""})


@pytest.mark.parametrize("endpoint", [
    "https://model.example.test/internal/v1/recommendations/evaluate",
    "http://localhost:8001/wrong-path",
    "http://user:password@localhost/internal/v1/recommendations/evaluate",
    "http://localhost/internal/v1/recommendations/evaluate?token=test",
    "file:///tmp/model",
])
def test_invalid_mock_endpoint(endpoint):
    with pytest.raises(ValueError, match="Invalid mock evaluation endpoint"):
        validate_mock_endpoint(endpoint)


def test_source_hash_mismatch(runtime_context):
    settings, path, config = runtime_context
    config["ledger"]["sha256"] = "0" * 64
    path.write_text(json.dumps(config), encoding="utf-8")

    with pytest.raises(ValueError, match="hash mismatch"):
        load_development_profile(settings)


def test_missing_source_file(runtime_context):
    settings, path, config = runtime_context
    (path.parent / config["ledger"]["path"]).unlink()

    with pytest.raises(FileNotFoundError):
        load_development_profile(settings)


def test_invalid_mapping(runtime_context):
    settings, path, config = runtime_context
    config["legal_to_admin"] = {"1168010100": ["1162052500"]}
    path.write_text(json.dumps(config), encoding="utf-8")

    with pytest.raises(ValueError, match="district mismatch"):
        load_development_profile(settings)


def test_invalid_config_json(runtime_context):
    settings, path, _ = runtime_context
    path.write_text("{invalid", encoding="utf-8")

    with pytest.raises(ValueError, match="Invalid development recommendation"):
        load_development_profile(settings)


def test_missing_profile(runtime_context):
    settings, _, _ = runtime_context

    with httpx.Client() as client:
        with pytest.raises(ValueError, match="Development profile is required"):
            build_development_executor(settings, client, None)