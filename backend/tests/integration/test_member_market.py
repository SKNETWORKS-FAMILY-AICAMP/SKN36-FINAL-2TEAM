"""Integration tests: member market."""

from uuid import UUID, uuid4
import pytest
from backend.app.modules.chats.models import ChatSession
from backend.app.modules.designs.models import DesignCalculation
from unittest.mock import Mock
from backend.tests.integration._support import (
    DESIGNS,
    IntegrationBudgetLimitProvider,
    bearer,
    login,
    make_supervisor_response,
    seed_market_comparison_data,
)


@pytest.mark.parametrize("active_release", [True, False])
def test_member_budget_market_comparison_flow(
    client,
    monkeypatch,
    active_release,
):
    """회원 로그인부터 예산 계산 및 시장 비교까지 검증."""

    monkeypatch.setattr(
        client.app.state,
        "budget_limit_provider",
        IntegrationBudgetLimitProvider(),
        raising=False,
    )

    commute_provider = Mock()

    commute_provider.evaluate.return_value = {
        "minutes_by_dong": {
            "1168051000": 30,
            "1168052100": 60,
        },
        "method_version": "integration-test-v1",
        "data_version": "release:1",
    }

    monkeypatch.setattr(
        client.app.state,
        "market_commute_provider",
        commute_provider,
        raising=False,
    )

    # 테스트 전용 기준이며 실제 서비스 정책이 아니다.
    monkeypatch.setattr(
        client.app.state,
        "market_comparison_min_samples",
        3,
        raising=False,
    )

    seed_market_comparison_data(
        client,
        active=active_release,
    )

    # 1. 회원 로그인 및 설계 생성
    owner = bearer(login(client, "123")["tokens"])
    other = bearer(login(client, "456")["tokens"])

    created = client.post(
        DESIGNS,
        headers=owner,
        json={
            "title": "시장 비교 통합 테스트",
            "monthly_income": 3_000_000,
        },
    )

    assert created.status_code == 201, created.text

    design = created.json()["data"]["design"]
    path = f"{DESIGNS}/{design['design_id']}"
    version = design["version"]

    # 2. 월 저축 목표 저장
    updated = client.patch(
        path,
        headers=owner,
        json={
            "version": version,
            "savings_goal_won": 600_000,
        },
    )

    assert updated.status_code == 200, updated.text

    version = updated.json()["data"]["design"]["version"]

    # 3. 월 생활비 합계 저장
    expenses = client.put(
        f"{path}/expenses",
        headers=owner,
        json={
            "version": version,
            "monthly_expenses_won": 1_400_000,
        },
    )

    assert expenses.status_code == 200, expenses.text

    version = expenses.json()["data"]["version"]

    # 4. 희망 월세 미확정 상태의 주거 조건 저장
    housing = client.put(
        f"{path}/housing-conditions",
        headers=owner,
        json={
            "version": version,
            "housing": {
                "housing_types": ["APARTMENT"],
                "max_deposit": 10_000_000,
                "rent_limit_won": None,
            },
        },
    )

    assert housing.status_code == 200, housing.text

    version = housing.json()["data"]["version"]

    # 5. 통근 목적지 및 최대 시간 저장
    location = client.put(
        f"{path}/location",
        headers=owner,
        json={
            "version": version,
            "location": {
                "destination": {
                    "latitude": 37.5,
                    "longitude": 127.03,
                },
                "max_commute_minutes": 40,
            },
        },
    )

    assert location.status_code == 200, location.text

    version = location.json()["data"]["version"]

    # 6. 가용 예산 상한 계산
    calculated = client.post(
        f"{path}/calculate",
        headers=owner,
        json={
            "version": version,
            "mode": "LIMITS",
        },
    )

    assert calculated.status_code == 200, calculated.text

    calculation = calculated.json()["data"]

    assert calculation["calculation"][
        "calculated_rent_limit_won"
    ] == 1_000_000

    body = {
        "version": version,
        "calculation_id": calculation["calculation_id"],
    }

    compare_path = f"{path}/budget/compare"

    # 7. 비인증 사용자 접근 차단
    anonymous = client.post(
        compare_path,
        json=body,
    )

    assert anonymous.status_code == 401

    # 8. 다른 회원의 설계 접근 차단
    forbidden = client.post(
        compare_path,
        headers=other,
        json=body,
    )

    assert forbidden.status_code == 404

    # 9. 잘못된 계산 ID 차단
    stale = client.post(
        compare_path,
        headers=owner,
        json={
            **body,
            "calculation_id": str(uuid4()),
        },
    )

    assert stale.status_code == 409

    commute_provider.evaluate.assert_not_called()

    # 10. 정상 시장 비교 요청
    compared = client.post(
        compare_path,
        headers=owner,
        json=body,
    )

    if not active_release:
        assert compared.status_code == 503

        assert compared.json()["error"]["code"] == (
            "MARKET_DATA_UNAVAILABLE"
        )

        commute_provider.evaluate.assert_not_called()

        return

    assert compared.status_code == 200, compared.text

    result = compared.json()["data"]

    assert result["status"] == "OK"
    assert result["comparison_status"] == "SHORT"
    assert result["comparison_rent_won"] == 1_000_000
    assert result["monthly_rent_q2_won"] == 1_200_000
    assert result["sample_count"] == 3

    assert result["coverage"]["evaluated_regions"] == 2
    assert result["coverage"]["within_regions"] == 1
    assert result["coverage"]["unknown_regions"] == 0

    assert result["scope_status"] == "COMPLETE"
    assert result["data_version"] == "release:1"
    assert result["warnings"] == []

    assert compared.headers["Cache-Control"] == "no-store"

    commute_provider.evaluate.assert_called_once()

    # 11. 시장 비교가 설계 및 계산 스냅샷을 변경하지 않는지 확인
    with client.app.state.session_factory() as db:
        snapshot = db.get(
            DesignCalculation,
            (
                UUID(design["design_id"]),
                version,
            ),
        )

        assert snapshot is not None

        assert str(snapshot.calculation_id) == (
            body["calculation_id"]
        )

        assert snapshot.calculation == calculation["calculation"]


@pytest.mark.parametrize(
    "scenario",
    [
        "short",
        "sufficient",
        "partial",
        "unavailable",
        "missing_provider",
        "premature_rent_question",
    ],
)
def test_member_chat_market_comparison_integration(
    client,
    scenario,
):
    owner = bearer(login(client)["tokens"])

    income = 3_000_000
    expenses = 1_400_000
    savings = 600_000

    client.app.state.budget_limit_provider = (
        IntegrationBudgetLimitProvider()
    )

    commute_provider = Mock()

    commute_provider.evaluate.return_value = {
        "minutes_by_dong": {
            "1168051000": 30,
            "1168052100": 60,
        },
        "method_version": "integration-test-v1",
        "data_version": "release:1",
    }

    client.app.state.market_commute_provider = (
        None
        if scenario == "missing_provider"
        else commute_provider
    )

    # 합성 테스트 전용 표본 기준
    client.app.state.market_comparison_min_samples = (
        10 if scenario == "partial" else 3
    )

    seed_market_comparison_data(
        client,
        active=(scenario != "unavailable"),
    )

    # 시장 월세가 가용 월세보다 낮은 합성 사례
    if scenario == "sufficient":
        with client.app.state.session_factory() as db:
            db.connection().exec_driver_sql(
                """
                UPDATE core.rent_transactions
                SET monthly_rent_won = 800000
                WHERE record_id IN (
                    'trade-1',
                    'trade-2',
                    'trade-3'
                )
                """
            )
            db.commit()

    # 1. 설계 생성
    created = client.post(
        DESIGNS,
        headers=owner,
        json={
            "title": "챗봇 시장 비교 테스트",
            "monthly_income": income,
        },
    )

    assert created.status_code == 201

    design = created.json()["data"]["design"]

    design_id = design["design_id"]
    design_path = f"{DESIGNS}/{design_id}"

    version = design["version"]

    # 2. 저축 목표 저장
    updated = client.patch(
        design_path,
        headers=owner,
        json={
            "version": version,
            "savings_goal_won": savings,
        },
    )

    assert updated.status_code == 200

    version = updated.json()["data"]["design"][
        "version"
    ]

    # 3. 생활비 합계 저장
    updated = client.put(
        f"{design_path}/expenses",
        headers=owner,
        json={
            "version": version,
            "monthly_expenses_won": expenses,
        },
    )

    assert updated.status_code == 200

    version = updated.json()["data"]["version"]

    housing = {
        "max_deposit": 10_000_000,
        "housing_types": ["APARTMENT"],
    }

    location = {
        "destination": {
            "latitude": 37.5,
            "longitude": 127.03,
        },
        "max_commute_minutes": 40,
    }

    # 4. 주거 조건 저장
    updated = client.put(
        f"{design_path}/housing-conditions",
        headers=owner,
        json={
            "version": version,
            "housing": housing,
        },
    )

    assert updated.status_code == 200

    version = updated.json()["data"]["version"]

    # 5. 통근 조건 저장
    updated = client.put(
        f"{design_path}/location",
        headers=owner,
        json={
            "version": version,
            "location": location,
        },
    )

    assert updated.status_code == 200

    version = updated.json()["data"]["version"]

    # 6. 최신 설계 버전으로 예산 상한 계산
    calculated = client.post(
        f"{design_path}/calculate",
        headers=owner,
        json={
            "version": version,
            "mode": "LIMITS",
        },
    )

    assert calculated.status_code == 200

    # 7. 챗봇 생성
    created = client.post(
        "/api/v1/chats",
        headers=owner,
        json={
            "chat_type": "RECOMMENDATION",
            "design_id": design_id,
        },
    )

    assert created.status_code == 201

    chat_id = created.json()["data"]["chat"][
        "chat_id"
    ]

    chat_path = f"/api/v1/chats/{chat_id}"

    # 8. 챗봇 경제 및 주거 조건 확인
    confirmed = client.patch(
        f"{chat_path}/context",
        headers=owner,
        json={
            "version": 1,
            "values": {
                "monthly_income": income,
                "monthly_expenses_won": expenses,
                "savings_goal_won": savings,
                "housing": housing,
                "location": location,
            },
            "item_statuses": {
                "monthly_income": "CONFIRMED",
                "monthly_expenses_won": "CONFIRMED",
                "savings_goal_won": "CONFIRMED",
                "housing.max_deposit": "CONFIRMED",
                "housing.housing_types": "CONFIRMED",
                "location.destination": "CONFIRMED",
                "location.max_commute_minutes": (
                    "CONFIRMED"
                ),
            },
        },
    )

    assert confirmed.status_code == 200, (
        confirmed.text
    )

    before = confirmed.json()["data"]["context"]

    recommendation_provider = Mock()

    def respond(payload):
        market = (
            payload.structured_context.verified_market
        )

        assert market is not None

        if scenario in {
            "unavailable",
            "missing_provider",
        }:
            assert market.status == "UNAVAILABLE"
            assert market.data is None

            assert payload.available_actions == [
                "COMPARE_MARKET"
            ]

            return make_supervisor_response(
                assistant_message=(
                    "현재 시장 시세를 조회할 수 없습니다."
                )
            )

        assert market.data is not None

        # 모델에 내부 설계 및 계산 ID를 전달하지 않는다.
        assert "design_id" not in market.data.model_dump()
        assert "calculation_id" not in market.data.model_dump()

        if scenario == "partial":
            assert market.status == "PARTIAL"

            assert market.data.comparison_status is None

            assert payload.available_actions == [
                "COMPARE_MARKET"
            ]

            return make_supervisor_response(
                assistant_message=(
                    "거래 표본이 부족하여 "
                    "시장 시세를 확정할 수 없습니다."
                )
            )

        if scenario == "premature_rent_question":
            assert market.status == "PARTIAL"

            return make_supervisor_response(
                next_question_key="housing.rent_limit_won",
            )

        assert market.status == "OK"
        assert market.data.sample_count == 3

        assert payload.current_question_key == (
            "housing.rent_limit_won"
        )

        if scenario == "short":
            assert market.data.comparison_status == (
                "SHORT"
            )

            assert market.data.monthly_rent_q2_won == (
                1_200_000
            )

            message = (
                "가용 월세는 100만 원이며 "
                "시장 월세 중앙값은 120만 원입니다. "
                "희망 월세를 확인해 주세요."
            )

        else:
            assert market.data.comparison_status == (
                "SUFFICIENT"
            )

            assert market.data.monthly_rent_q2_won == (
                800_000
            )

            message = (
                "가용 월세가 시장 월세 중앙값보다 높습니다. "
                "희망 월세를 확인해 주세요."
            )

        return make_supervisor_response(
            assistant_message=message,
            next_question_key="housing.rent_limit_won",
        )

    if scenario == "premature_rent_question":
        client.app.state.market_comparison_min_samples = 10

    recommendation_provider.respond.side_effect = (
        respond
    )

    client.app.state.recommendation_model_provider = (
        recommendation_provider
    )

    # 9. 시장 비교 및 챗봇 응답
    response = client.post(
        f"{chat_path}/messages",
        headers=owner,
        json={
            "client_message_id": str(uuid4()),
            "context_version": before["version"],
            "content": "현재 조건으로 시장 시세를 알려 주세요.",
        },
    )

    recommendation_provider.respond.assert_called_once()

    if scenario == "premature_rent_question":
        assert response.status_code == 502

        assert response.json()["error"]["code"] == (
            "INVALID_MODEL_RESPONSE"
        )

        with client.app.state.session_factory() as db:
            chat = db.get(ChatSession, UUID(chat_id))
            assert chat.last_turn == 0

        return

    assert response.status_code == 200, response.text

    # 시장 비교 결과가 사용자 입력을 자동 확정하지 않는다.
    assert response.json()["data"]["context"] == before

    if scenario in {
        "unavailable",
        "missing_provider",
    }:
        commute_provider.evaluate.assert_not_called()

    else:
        commute_provider.evaluate.assert_called_once()
