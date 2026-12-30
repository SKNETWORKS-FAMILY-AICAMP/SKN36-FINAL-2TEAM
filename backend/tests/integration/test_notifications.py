from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json
from os import environ
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select

from backend.app.config import Settings
from backend.app.integrations.kakao import KakaoClient
from backend.app.main import create_app
from backend.app.modules.account.models import User, UserConsent
from backend.app.modules.notifications.models import Rule
from backend.app.modules.notifications.sources import load_sources
from backend.app.modules.notifications.worker import PushGateway, process_delivery, process_schedule
from backend.tests.integration._support import REDIRECT, KakaoStub, bearer, login


R = "/api/v1/notification-rules"
N = "/api/v1/notifications"
D = "/api/v1/users/me/devices"
REGION = "1111051500"


def test_notification_swagger(client):
    operations = {
        R: ["get", "post"], R + "/{rule_id}": ["patch", "delete"],
        R + "/price-watch": ["post"], R + "/policy-deadline": ["post"], N: ["get"],
        N + "/{notification_id}/read": ["patch"], N + "/read-all": ["post"], N + "/read-batch": ["post"],
        N + "/{notification_id}/payment": ["patch"], D: ["post"], D + "/{device_id}": ["delete"],
    }
    paths = client.get("/openapi.json").json()["paths"]
    for route, methods in operations.items():
        for method in methods:
            assert paths[route][method]["security"] == [{"HTTPBearer": []}]
            path = route
            for key in ("rule_id", "notification_id", "device_id"):
                path = path.replace("{" + key + "}", str(uuid4()))
            assert client.request(method, path).status_code == 401
    assert sum(map(len, operations.values())) == 13


def _enable_push(client):
    with client.app.state.session_factory() as db:
        for owner in db.scalars(select(User.user_id)):
            db.add(UserConsent(user_id=owner, consent_type="NOTIFICATION", policy_version="2026-12",
                               agreed_at=datetime.now(UTC)))
        db.commit()


def _flow(client, tmp_path):
    owner = bearer(login(client)["tokens"])
    other = bearer(login(client, "456")["tokens"])
    sessions = client.app.state.session_factory
    push = {"push_token": "synthetic-tester-token", "platform": "ANDROID"}
    assert client.post(D, headers=owner, json=push).status_code == 403
    _enable_push(client)
    registered = client.post(D, headers=owner, json=push)
    assert registered.status_code == 201 and push["push_token"] not in registered.text
    device = registered.json()["data"]["device_id"]
    assert client.post(D, headers=owner, json=push).json()["data"]["device_id"] == device

    now = datetime.now(UTC)
    body = {"rule_type": "RENT_DUE", "scheduled_at": "2027-01-31T09:00:00+09:00",
            "recurrence": "MONTHLY", "day_of_month": 31, "lead_days": 1, "title": "월세"}
    rent = client.post(R, headers=owner, json=body)
    assert rent.status_code == 201, rent.text
    rule = rent.json()["data"]["rule"]["rule_id"]
    assert client.patch(f"{R}/{rule}", headers=other, json={"version": 1, "enabled": False}).status_code == 404
    assert client.patch(f"{R}/{rule}", headers=owner, json={"version": 2, "enabled": False}).status_code == 409
    assert client.get(R, headers=owner, params={"cursor": "bad"}).status_code == 400
    move = client.post(R, headers=owner, json={
        "rule_type": "MOVE_IN", "scheduled_at": "2030-04-10T09:00:00+09:00", "title": "이사",
    }).json()["data"]["rule"]
    page = client.get(R, headers=owner, params={"limit": 1}).json()["data"]
    assert page["next_cursor"]
    assert client.patch(f"{R}/{move['rule_id']}", headers=owner, json={
        "version": 1, "scheduled_at": "2030-05-10T09:00:00+09:00",
    }).status_code == 200
    rows = client.get(R, headers=owner).json()["data"]["items"]
    assert {r["lead_days"] for r in rows if r["rule_type"] == "MOVE_IN"} == {1, 7}
    assert all(r["scheduled_at"].startswith("2030-05-10") for r in rows if r["rule_type"] == "MOVE_IN")
    assert client.delete(f"{R}/{move['rule_id']}", headers=owner).status_code == 204
    assert len(client.get(R, headers=owner).json()["data"]["items"]) == 1

    sources = tmp_path / "sources.json"
    sources.write_text(json.dumps({
        "period_days": 30, "min_samples": 5, "direction": "UP",
        "prices": [{"version": "fixture-v1", "admin_dong_id": REGION, "housing_types": [],
                    "period_days": 30, "previous": 100, "current": 120, "previous_samples": 8, "current_samples": 9}],
        "policies": [{"policy_id": "TEST_HOUSING", "version": "fixture-v1",
                      "deadline": "2099-01-01", "status": "OPEN"}],
    }), encoding="utf-8")
    client.app.state.settings = replace(client.app.state.settings, notification_sources_file=str(sources))
    price = client.post(R + "/price-watch", headers=owner, json={"admin_dong_id": REGION, "threshold_pct": 10})
    assert price.status_code == 201, price.text
    policy = client.post(R + "/policy-deadline", headers=other, json={"policy_id": "TEST_HOUSING", "lead_days": 1})
    assert policy.status_code == 201, policy.text

    def run(time):
        with sessions() as db:
            return process_schedule(db, load_sources(str(sources)), time)

    assert run(now + timedelta(minutes=1))
    assert run(now + timedelta(minutes=1))
    assert run(now + timedelta(minutes=7))
    with sessions() as db:
        rent_row = db.get(Rule, UUID(rule))
        first = rent_row.next_at
        if first.tzinfo is None:
            first = first.replace(tzinfo=UTC)
    for _ in range(3):
        run(first)
    with sessions() as db:
        second = db.get(Rule, UUID(rule)).next_at
        if second.tzinfo is None:
            second = second.replace(tzinfo=UTC)
    for _ in range(3):
        run(second)

    listing = client.get(N, headers=owner).json()["data"]
    months = [row for row in listing["items"] if row["notification_type"] == "RENT_DUE"]
    assert len(months) == 2
    assert sum(row["notification_type"] == "PRICE_WATCH" for row in listing["items"]) == 1
    first_id, second_id = [row["notification_id"] for row in months]
    assert client.post(N + "/read-batch", headers=owner, json={
        "notification_ids": [first_id, str(uuid4())],
    }).status_code == 404
    assert client.get(N, headers=owner).json()["data"]["unread_count"] == listing["unread_count"]
    assert client.patch(f"{N}/{first_id}/read", headers=other).status_code == 404
    read = client.patch(f"{N}/{first_id}/read", headers=owner).json()["data"]["notification"]
    assert read["payment_status"] == "UNCONFIRMED" and read["read_at"]
    paid = client.patch(f"{N}/{first_id}/payment", headers=owner, json={"confirmed": True}).json()["data"]
    assert paid["payment_status"] == "CONFIRMED" and paid["paid_at"]
    assert client.patch(f"{N}/{first_id}/payment", headers=owner, json={"confirmed": True}).json()["data"] == paid
    assert client.patch(f"{N}/{first_id}/payment", headers=owner, json={"confirmed": False}).json()["data"]["paid_at"] is None
    assert client.post(N + "/read-batch", headers=owner, json={
        "notification_ids": [second_id, second_id],
    }).json()["data"]["updated_count"] == 1
    assert client.post(N + "/read-all", headers=owner).json()["data"]["unread_count"] == 0
    assert client.post(N + "/read-all", headers=owner).json()["data"]["updated_count"] == 0

    # Delivery succeeds once over the mock gateway, then the account switch invalidates pending work.
    requests = []
    with httpx.Client(transport=httpx.MockTransport(lambda req: requests.append(req) or httpx.Response(200))) as http:
        gateway = PushGateway(http, "https://push.example.test", "gateway-test-token")
        with sessions() as db:
            assert process_delivery(db, gateway, now + timedelta(minutes=2))
        assert len(requests) == 1
        assert client.post(D, headers=other, json=push).json()["data"]["device_id"] == device
        for _ in range(5):
            with sessions() as db:
                process_delivery(db, gateway, second + timedelta(days=1))
        assert len(requests) == 1
    assert client.delete(f"{D}/{device}", headers=owner).status_code == 404
    assert client.delete(f"{D}/{device}", headers=other).status_code == 204
    assert client.delete(f"{D}/{device}", headers=other).status_code == 204

    registered = client.post("/api/v1/contracts", headers=owner,
                             json={"fields": {"end_date": "2099-02-01"}, "notification_opt_in": True})
    assert registered.status_code == 201, registered.text
    contract = registered.json()["data"]["contract"]["contract_id"]
    assert any(row["rule_type"] == "CONTRACT_END" for row in client.get(R, headers=owner).json()["data"]["items"])
    assert client.patch(f"/api/v1/contracts/{contract}", headers=owner, json={
        "version": 1, "notification_opt_in": False,
    }).status_code == 200
    assert not any(row["rule_type"] == "CONTRACT_END" for row in client.get(R, headers=owner).json()["data"]["items"])


def test_notification_workflow(client, tmp_path):
    _flow(client, tmp_path)


@pytest.mark.skipif(not environ.get("NOTIFICATION_TEST_POSTGRES_URL"), reason="requires isolated migrated PostgreSQL")
def test_notification_postgres(signing_key, tmp_path):
    url = environ["NOTIFICATION_TEST_POSTGRES_URL"]
    engine = create_engine(url)
    settings = Settings(database_url=url, jwt_secret="test-key-for-local-integration-tests-only",
                        terms_version="2026-12", privacy_version="2026-11", login_limit_per_minute=20,
                        kakao_rest_api_key="test-app", kakao_client_secret="test-secret",
                        kakao_admin_key="test-admin", kakao_redirect_uris=(REDIRECT,))
    stub = KakaoStub(signing_key, settings)
    try:
        with httpx.Client(transport=httpx.MockTransport(stub.handle)) as provider:
            with TestClient(create_app(settings, engine=engine), base_url="https://testserver") as client:
                client.app.state.kakao = KakaoClient(settings, provider)
                client.app.state.kakao_stub = stub
                _flow(client, tmp_path)
    finally:
        engine.dispose()
