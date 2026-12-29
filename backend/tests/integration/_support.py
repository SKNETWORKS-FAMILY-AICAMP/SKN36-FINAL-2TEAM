"""Shared integration scenario builders and test doubles."""

import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse
from uuid import UUID, uuid4
import httpx
import jwt
from backend.app.integrations.kakao import ISSUER
from backend.app.modules.designs.models import Design, DesignRevision
from backend.app.modules.recommendations.models import RecommendationJob
from backend.app.modules.recommendations.service import process_next_recommendation


AUTH = "/api/v1/auth"


ME = "/api/v1/users/me"


REAUTH = f"{ME}/deletion-reauth"


DESIGNS = "/api/v1/designs"


REDIRECT = "https://frontend.example.com/kakao/callback"


CONSENT = {"accepted": True, "version": "2026-12+2026-11"}


class KakaoStub:
    def __init__(self, key, settings):
        self.key = key
        self.settings = settings
        self.codes = {}
        self.unlink_calls = []
        self.unlink_status = 200

    def handle(self, request):
        if request.url.path == "/.well-known/jwks.json":
            public_key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
            return httpx.Response(200, json={"keys": [{**public_key, "kid": "test-key"}]})
        fields = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if request.url.path == "/oauth/token":
            assert fields["client_secret"] == self.settings.kakao_client_secret
            assert fields["redirect_uri"] == REDIRECT
            claims = self.codes.pop(fields["code"], None)
            if claims is None:
                return httpx.Response(400, json={"error": "invalid_grant"})
            token = jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "test-key"})
            return httpx.Response(200, json={"id_token": token, "access_token": "provider-access-token"})
        assert request.url.path == "/v1/user/unlink"
        assert request.headers["Authorization"] == f"KakaoAK {self.settings.kakao_admin_key}"
        assert fields["target_id_type"] == "user_id"
        self.unlink_calls.append(fields["target_id"])
        if self.unlink_status == 400:
            return httpx.Response(400, json={"code": -101})
        return httpx.Response(self.unlink_status, json={"id": int(fields["target_id"])})


def authorization(client, kakao_id="123", *, headers=None, claim_changes=None):
    path = f"{REAUTH}/start" if headers is not None else f"{AUTH}/kakao/start"
    response = client.post(path, headers=headers, json={"redirect_uri": REDIRECT})
    assert response.status_code == 200
    data = response.json()["data"]
    query = parse_qs(urlparse(data["authorization_url"]).query)
    assert query.get("prompt") == (["login"] if headers is not None else None)
    assert query["scope"] == ["openid"]
    stub = client.app.state.kakao_stub
    code = f"code-{query['state'][0]}"
    now = int(datetime.now(UTC).timestamp())
    stub.codes[code] = {"iss": ISSUER, "aud": stub.settings.kakao_rest_api_key, "sub": kakao_id,
                        "nonce": query["nonce"][0], "iat": now, "auth_time": now, "exp": now + 60,
                        **(claim_changes or {})}
    return {"authorization_code": code, "redirect_uri": REDIRECT, "state": query["state"][0],
            "flow_token": data["flow_token"]}


def login(client, kakao_id="123"):
    response = client.post(f"{AUTH}/kakao", json={**authorization(client, kakao_id), "consent": CONSENT})
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    assert "provider-access-token" not in response.text
    return response.json()["data"]


def bearer(tokens):
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def refresh(client, token):
    return client.post(f"{AUTH}/refresh", json={"refresh_token": token})


def confirmed_snapshot(db, design_id):
    revision = DesignRevision(
        design_id=design_id, revision_no=1, input={"assets": 1_000_000},
        calculation={"data_status": "ESTIMATED"}, data_version="test-data", formula_version="test-formula",
    )
    db.add(revision)
    db.flush()
    design = db.get(Design, design_id)
    design.active_revision_id = revision.revision_id
    design.status = "CONFIRMED"
    return revision


def create_confirmation_draft(
    client,
    headers,
    *,
    missing_telecom=False,
    with_location=True,
):
    draft = client.post(
        DESIGNS,
        headers=headers,
        json={
            "title": "확정 테스트",
            "assets": 10_000_000,
            "monthly_income": 2_500_000,
            "income_type": "ACTUAL",
        },
    )

    assert draft.status_code == 201

    design_id = draft.json()["data"]["design"]["design_id"]
    path = f"{DESIGNS}/{design_id}"

    assert client.patch(
        path,
        headers=headers,
        json={
            "version": 1,
            "emergency_reserve_won": 0,
            "savings_goal_won": 0,
        },
    ).status_code == 200

    expenses = [
        {
            "category": code,
            "monthly_amount": 0,
        }
        for code in (
            "FOOD",
            "TRANSPORT",
            "TELECOM",
        )
    ]

    assert client.put(
        f"{path}/expenses",
        headers=headers,
        json={
            "version": 2,
            "expenses": (
                expenses[:-1]
                if missing_telecom
                else expenses
            ),
        },
    ).status_code == 200

    housing = client.put(
        f"{path}/housing-conditions",
        headers=headers,
        json={
            "version": 3,
            "housing": {
                "max_deposit": 12_000_000,
                "rent_limit_won": 400_000,
                "housing_types": ["APARTMENT"],
            },
        },
    )

    assert housing.status_code == 200

    version = housing.json()["data"]["version"]

    if with_location:
        saved = client.put(
            f"{path}/location",
            headers=headers,
            json={
                "version": version,
                "location": {
                    "destination": {
                        "longitude": 127.03,
                        "latitude": 37.5,
                    },
                    "max_commute_minutes": 40,
                },
            },
        )

        assert saved.status_code == 200

        version = saved.json()["data"]["version"]

    return path, version


def create_lifestyle_revision(client, headers):
    path, version = create_confirmation_draft(client, headers)
    calculation = client.post(f"{path}/calculate", headers=headers, json={"version": version}).json()["data"]
    confirmed = client.post(f"{path}/revisions", headers=headers, json={
        "version": version, "calculation_id": calculation["calculation_id"],
        "budget_overrun_confirmed": True,
    })
    assert confirmed.status_code == 201
    return path, version, confirmed.json()["data"]["revision"]["revision_id"]


def prepare_recommendation(client, owner, *, location_input=None):
    path, version = create_confirmation_draft(client, owner)
    housing = client.put(f"{path}/housing-conditions", headers=owner, json={
        "version": version, "housing": {
            "max_deposit": 10_000_000, "rent_limit_won": 500_000, "housing_types": ["APARTMENT"],
        },
    })
    assert housing.status_code == 200
    version = housing.json()["data"]["version"]
    location = client.put(f"{path}/location", headers=owner, json={
        "version": version, "location": location_input or {
            "region_selections": [{"region_level": "SIGUNGU", "region_code": "11620"}],
            "destination": {"longitude": 127.03, "latitude": 37.5}, "max_commute_minutes": 40,
        },
    })
    assert location.status_code == 200
    version = location.json()["data"]["version"]
    calculation = client.post(f"{path}/calculate", headers=owner, json={"version": version}).json()["data"]
    confirmed = client.post(f"{path}/revisions", headers=owner, json={
        "version": version, "calculation_id": calculation["calculation_id"],
        "budget_overrun_confirmed": True,
    })
    assert confirmed.status_code == 201
    revision_id = confirmed.json()["data"]["revision"]["revision_id"]
    saved = client.put(f"{path}/weights", headers=owner, json={
        "version": version, "revision_id": revision_id,
        "weights": {"housing_cost_weight": 0.45, "commute_weight": 0.35, "facility_weight": 0.2,
                    "facility_weights": {"hospital": 1}},
    })
    assert saved.status_code == 200
    return path, version, revision_id, saved.json()["data"]["weight_id"]


def run_recommendation_job(client, *, fail_once=False):
    with client.app.state.session_factory() as db:
        return process_next_recommendation(db, fail_once=fail_once)


def start_report_recommendation(client, owner, revision_id, weight_id):
    url = "/api/v1/recommendations"
    accepted = client.post(url, headers=owner, json={"revision_id": revision_id, "weight_id": weight_id})
    assert accepted.status_code == 202, accepted.text
    return accepted.json()["data"]["job"]["job_id"]


def recommendation_items(client, owner, job_id):
    response = client.get(f"/api/v1/recommendations/{job_id}/items", headers=owner)
    assert response.status_code == 200, response.text
    return response.json()["data"]["lists"]


def guest_example():
    draft = {
        "assets": 9_000_000, "monthly_income": 2_500_000, "income_type": "ACTUAL",
        "emergency_reserve_won": 1_000_000, "savings_goal_won": 300_000,
        "expenses": [{"category": code, "monthly_amount": amount} for code, amount in
                     (("FOOD", 300_000), ("TRANSPORT", 80_000), ("TELECOM", 50_000))],
        "housing": {"max_deposit": 10_000_000, "rent_limit_won": 500_000, "housing_types": ["APARTMENT"]},
        "location": {"region_selections": [{"region_level": "SIGUNGU", "region_code": "11620"}],
                     "destination": {"longitude": 127.03, "latitude": 37.5}, "max_commute_minutes": 40},
    }
    weights = {"housing_cost_weight": 0.45, "commute_weight": 0.35, "facility_weight": 0.2,
               "facility_weights": {"hospital": 1}}
    return draft, weights


class IntegrationBudgetLimitProvider:
    """상한 계산 API 통합 테스트용 Provider."""

    def calculate(self, payload):
        from backend.app.modules.designs.budget_limit_schemas import (
            BudgetLimitResult,
        )

        assert payload.monthly_income_won == 3_000_000
        assert payload.monthly_expenses_won == 1_400_000
        assert payload.monthly_savings_won == 600_000
        assert payload.assets_won is None
        assert payload.emergency_reserve_won is None

        return BudgetLimitResult(
            calculated_rent_limit_won=1_000_000,
            calculated_deposit_limit_won=None,
            raw_monthly_surplus_won=1_000_000,
            effective_monthly_living_expenses_won=1_400_000,
            living_expense_source="DIRECT",
            monthly_shortfall_won=0,
            initial_funding_shortfall_won=None,
            missing_fields=[
                "assets_won",
                "initial_cost_won",
                "emergency_reserve_won",
            ],
            formula_version="2.6",
        )


def seed_market_comparison_data(client, *, active: bool):
    """SQLite 통합 테스트용 실거래 데이터 구성."""

    from backend.app.modules.market_comparison.trade_repository import (
        market_period,
    )

    # API 조회 기준일과 동일하게 한국 날짜를 사용한다.
    as_of_date = (datetime.now(UTC) + timedelta(hours=9)).date()
    contract_date = as_of_date.isoformat()
    period_start, period_end = market_period(as_of_date)

    # 합성 데이터 전용 승인 및 기간 정보.
    manifest = json.dumps({
        "service_eligible": active,
        "rent_coverage": {
            "complete": True,
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
        },
    })

    with client.app.state.session_factory() as db:
        connection = db.connection()

        # 실제 서비스와 동일한 스키마 명칭을 사용한다.
        connection.exec_driver_sql(
            "ATTACH DATABASE ':memory:' AS ops"
        )

        connection.exec_driver_sql(
            "ATTACH DATABASE ':memory:' AS core"
        )

        connection.exec_driver_sql("""
            CREATE TABLE ops.data_releases (
                release_id INTEGER PRIMARY KEY,
                active BOOLEAN NOT NULL,
                manifest TEXT NOT NULL
            )
        """)

        connection.exec_driver_sql("""
            CREATE TABLE core.rent_transactions (
                release_id INTEGER NOT NULL,
                record_id TEXT NOT NULL,
                gu TEXT NOT NULL,
                housing_type TEXT NOT NULL,
                contract_date DATE NOT NULL,
                contract_type TEXT NOT NULL,
                rent_type TEXT NOT NULL,
                deposit_won INTEGER NOT NULL,
                monthly_rent_won INTEGER NOT NULL,
                exclusive_area NUMERIC,
                cancellation_status TEXT,

                PRIMARY KEY (
                    release_id,
                    record_id
                )
            )
        """)

        connection.exec_driver_sql("""
            CREATE TABLE core.rent_assignments (
                release_id INTEGER NOT NULL,
                record_id TEXT NOT NULL,
                dong TEXT,
                quality TEXT NOT NULL,

                PRIMARY KEY (
                    release_id,
                    record_id
                )
            )
        """)

        connection.exec_driver_sql(
            """
            INSERT INTO ops.data_releases
            VALUES (?, ?, ?)
            """,
            (1, active, manifest),
        )

        trades = [
            ("trade-1", 800_000, "1168051000"),
            ("trade-2", 1_200_000, "1168051000"),
            ("trade-3", 1_400_000, "1168051000"),
            ("trade-4", 100_000, "1168052100"),
        ]

        for record_id, rent, dong in trades:
            connection.exec_driver_sql(
                """
                INSERT INTO core.rent_transactions
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    1,
                    record_id,
                    "11680",
                    "APARTMENT",
                    contract_date,
                    "NEW",
                    "MONTHLY_RENT",
                    5_000_000,
                    rent,
                    20,
                    "NOT_CANCELLED",
                ),
            )

            connection.exec_driver_sql(
                """
                INSERT INTO core.rent_assignments
                VALUES (?, ?, ?, ?)
                """,
                (
                    1,
                    record_id,
                    dong,
                    "CONFIRMED",
                ),
            )

        db.commit()


def make_supervisor_response(
    *,
    extracted_values=None,
    next_question_key=None,
    assistant_message="입력하신 조건을 확인해 주세요.",
):
    from backend.app.modules.chats.model_contract import (
        SupervisorResponse,
    )

    return SupervisorResponse(
        intent="COLLECT_CONDITION",
        answer_status="NEEDS_INPUT",
        assistant_message=assistant_message,
        extracted_values=extracted_values or {},
        field_states={},
        next_question_key=next_question_key,
        target_question_key=None,
        handoff_target=None,
        legal_answer_status=None,
        tool_results=[],
    )


LATEST_WEIGHTS = "/api/v1/users/me/weights/latest"


def create_running_development_job(client):
    owner = bearer(login(client)["tokens"])
    _, _, revision_id, weight_id = prepare_recommendation(client, owner)
    job_id = UUID(start_report_recommendation(client, owner, revision_id, weight_id))
    claim_id = uuid4()

    with client.app.state.session_factory() as db:
        job = db.get(RecommendationJob, job_id)
        job.snapshot = {**job.snapshot, "execution_mode": "MOCK"}
        job.status = "RUNNING"
        job.started_at = datetime.now(UTC) - timedelta(seconds=30)
        job.claim_id = claim_id
        db.commit()

    return owner, job_id, claim_id
