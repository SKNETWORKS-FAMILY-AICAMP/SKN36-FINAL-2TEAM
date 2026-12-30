from threading import Event
from types import SimpleNamespace

from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from backend.app.api import health


LIVE = "/api/v1/health/live"
READY = "/api/v1/health/ready"


def test_health_swagger_and_database_failure_recovery(client):
    assert client.get("/docs").status_code == 200
    paths = client.get("/openapi.json").json()["paths"]
    for path, status in ((LIVE, "UP"), (READY, "READY")):
        assert not paths[path]["get"].get("security")
        assert "503" in paths[path]["get"]["responses"]
        healthy = client.get(path)
        assert healthy.status_code == 200 and healthy.json()["data"] == {"status": status}
        assert healthy.headers["Cache-Control"] == "no-store"
        assert healthy.json()["meta"]["request_id"] == healthy.headers["X-Request-ID"]

    def disconnected():
        raise OperationalError(None, None, OSError("private-database-address"))

    sessions = client.app.state.session_factory
    client.app.state.session_factory = disconnected
    try:
        assert client.get(LIVE).status_code == 200
        failure = client.get(READY)
        assert failure.status_code == 503 and failure.json()["error"]["code"] == "NOT_READY"
        assert "private-database-address" not in failure.text
    finally:
        client.app.state.session_factory = sessions
    assert client.get(READY).status_code == 200


def test_health_checks_queue_schema_and_selected_data_files(client, tmp_path, monkeypatch):
    sessions = client.app.state.session_factory
    with sessions.begin() as db:
        db.execute(text("ALTER TABLE report_jobs RENAME TO unavailable_report_jobs"))
    assert client.get(READY).status_code == 503
    with sessions.begin() as db:
        db.execute(text("ALTER TABLE unavailable_report_jobs RENAME TO report_jobs"))
    assert client.get(READY).status_code == 200

    paths = [tmp_path / f"source-{index}.parquet" for index in range(4)]
    master, ledger, assignments, price_samples = (SimpleNamespace(path=path) for path in paths)
    provider = SimpleNamespace(master=master, binding=SimpleNamespace(
        ledger=ledger, assignments=assignments, price_samples=price_samples,
    ))
    monkeypatch.setattr(client.app.state, "recommendation_development_profile",
                        SimpleNamespace(housing_provider=provider))
    assert client.get(READY).status_code == 503
    for path in paths:
        path.touch()
    assert client.get(READY).status_code == 200


def test_readiness_timeout_does_not_block_liveness_or_stack_probes(client, monkeypatch):
    waiting, release, finished = Event(), Event(), Event()
    original = client.app.state.session_factory

    def slow_connection():
        waiting.set()
        release.wait(timeout=5)
        try:
            return original()
        finally:
            finished.set()

    monkeypatch.setattr(client.app.state, "session_factory", slow_connection)
    monkeypatch.setattr(health, "READY_TIMEOUT_SECONDS", 0.1)
    try:
        assert client.get(READY).status_code == 503
        assert waiting.is_set() and not finished.is_set()
        assert client.get(LIVE).status_code == 200
        assert client.get(READY).status_code == 503
    finally:
        release.set()
        assert finished.wait(timeout=2)
        # Ensure the abandoned worker has finished using the test database.
        lock = client.app.state.readiness_probe_lock
        assert lock.acquire(timeout=2)
        lock.release()
