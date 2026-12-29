"""Integration tests: member chat model."""

import json
from uuid import UUID, uuid4
import httpx
import pytest
from sqlalchemy import select
from backend.app.modules.chats.models import ChatSession, ChatTurn
from backend.app.modules.designs.models import DesignCalculation
from unittest.mock import Mock
from backend.tests.integration._support import (
    DESIGNS,
    bearer,
    login,
    make_supervisor_response,
)


def test_member_chat_model_integration(client):
    owner = bearer(
        login(client)["tokens"]
    )

    other = bearer(
        login(client, "456")["tokens"]
    )

    root = "/api/v1/chats"

    created = client.post(
        root,
        headers=owner,
        json={
            "chat_type": "RECOMMENDATION",
        },
    )

    assert created.status_code == 201

    chat_id = created.json()["data"]["chat"]["chat_id"]

    path = f"{root}/{chat_id}/messages"
    context_path = f"{root}/{chat_id}/context"

    provider = Mock()

    provider.respond.return_value = (
        make_supervisor_response(
            extracted_values={
                "monthly_income": 3_000_000,
            },
            next_question_key="monthly_income",
        )
    )

    client.app.state.recommendation_model_provider = (
        provider
    )

    body = {
        "client_message_id": str(uuid4()),
        "context_version": 1,
        "content": (
            "월급은 300만 원입니다. "
            "이메일은 sample@example.com입니다."
        ),
    }

    # 다른 회원은 모델 호출 자체가 불가능하다.
    rejected = client.post(
        path,
        headers=other,
        json=body,
    )

    assert rejected.status_code == 404

    provider.respond.assert_not_called()

    sent = client.post(
        path,
        headers=owner,
        json=body,
    )

    assert sent.status_code == 200, sent.text

    first = sent.json()["data"]

    assert (
        first["context"]["values"]["monthly_income"]
        == 3_000_000
    )

    assert (
        first["context"]["item_statuses"]["monthly_income"]
        == "SUGGESTED"
    )

    assert first["context"]["version"] == 2

    payload = provider.respond.call_args.args[0]

    assert payload.chat_type == "RECOMMEND"
    assert payload.current_question_key == "monthly_income"
    assert payload.recent_messages == []

    assert "sample@example.com" not in (
        payload.message.text
    )

    assert "[가림]" in payload.message.text

    # 동일 메시지 재전송은 모델을 다시 호출하지 않는다.
    replay = client.post(
        path,
        headers=owner,
        json=body,
    )

    assert replay.status_code == 200
    assert replay.json()["data"] == first

    assert provider.respond.call_count == 1

    # 사용자 확인은 별도 PATCH로 처리한다.
    confirmed = client.patch(
        context_path,
        headers=owner,
        json={
            "version": 2,
            "values": {},
            "item_statuses": {
                "monthly_income": "CONFIRMED",
            },
        },
    )

    assert confirmed.status_code == 200

    provider.respond.return_value = (
        make_supervisor_response(
            extracted_values={
                # 확정된 월소득 변경 시도
                "monthly_income": 4_000_000,
                "monthly_expenses_won": 1_400_000,
            },
            next_question_key="monthly_expenses_won",
        )
    )

    follow_up = client.post(
        path,
        headers=owner,
        json={
            "client_message_id": str(uuid4()),
            "context_version": 3,
            "content": "생활비는 월 140만 원입니다.",
        },
    )

    assert follow_up.status_code == 200, (
        follow_up.text
    )

    result = follow_up.json()["data"]

    values = result["context"]["values"]

    assert values["monthly_income"] == 3_000_000
    assert values["monthly_expenses_won"] == 1_400_000

    payload = provider.respond.call_args.args[0]

    assert len(payload.recent_messages) == 2

    assert payload.current_question_key == (
        "monthly_expenses_won"
    )

    assert (
        payload.structured_context.field_states[
            "monthly_income"
        ]
        == "CONFIRMED"
    )


@pytest.mark.parametrize(
    "status, code",
    [
        (504, "MODEL_TIMEOUT"),
        (503, "MODEL_PROVIDER_UNAVAILABLE"),
    ],
)
def test_member_chat_model_failure_does_not_save(
    client,
    status,
    code,
):
    from backend.app.api.errors import ApiError

    owner = bearer(
        login(client)["tokens"]
    )

    created = client.post(
        "/api/v1/chats",
        headers=owner,
        json={"chat_type": "RECOMMENDATION"},
    )

    chat_id = created.json()["data"]["chat"]["chat_id"]

    path = f"/api/v1/chats/{chat_id}/messages"

    provider = Mock()

    provider.respond.side_effect = ApiError(
        status,
        code,
        "모델 서버 오류",
    )

    client.app.state.recommendation_model_provider = (
        provider
    )

    body = {
        "client_message_id": str(uuid4()),
        "context_version": 1,
        "content": "월급은 300만 원입니다.",
    }

    failed = client.post(
        path,
        headers=owner,
        json=body,
    )

    assert failed.status_code == status

    assert failed.json()["error"]["code"] == code

    with client.app.state.session_factory() as db:

        chat = db.get(
            ChatSession,
            UUID(chat_id),
        )

        assert chat.context_version == 1
        assert chat.context_entries == {}
        assert chat.last_turn == 0

        assert db.scalar(
            select(ChatTurn).where(
                ChatTurn.chat_id == UUID(chat_id)
            )
        ) is None

    # 모델 장애가 해소되면 같은 요청으로 재시도 가능
    provider.respond.side_effect = None

    provider.respond.return_value = (
        make_supervisor_response(
            extracted_values={
                "monthly_income": 3_000_000,
            },
            next_question_key="monthly_income",
        )
    )

    retried = client.post(
        path,
        headers=owner,
        json=body,
    )

    assert retried.status_code == 200


def test_member_chat_rejects_stale_model_response(client):
    owner = bearer(
        login(client)["tokens"]
    )

    created = client.post(
        "/api/v1/chats",
        headers=owner,
        json={"chat_type": "RECOMMENDATION"},
    )

    chat_id = created.json()["data"]["chat"]["chat_id"]

    path = f"/api/v1/chats/{chat_id}/messages"

    provider = Mock()

    def respond(payload):
        # 모델 응답 대기 중 다른 요청이 컨텍스트를 수정한 상황
        with client.app.state.session_factory() as db:

            chat = db.get(
                ChatSession,
                UUID(chat_id),
            )

            chat.context_entries = {
                "monthly_income": {
                    "status": "CONFIRMED",
                    "value": 3_500_000,
                }
            }

            chat.context_version = 2
            db.commit()

        return make_supervisor_response(
            extracted_values={
                "monthly_income": 3_000_000,
            },
            next_question_key="monthly_income",
        )

    provider.respond.side_effect = respond

    client.app.state.recommendation_model_provider = (
        provider
    )

    result = client.post(
        path,
        headers=owner,
        json={
            "client_message_id": str(uuid4()),
            "context_version": 1,
            "content": "월급은 300만 원입니다.",
        },
    )

    assert result.status_code == 409

    assert result.json()["error"]["code"] == (
        "CONTEXT_CONFLICT"
    )

    with client.app.state.session_factory() as db:

        chat = db.get(
            ChatSession,
            UUID(chat_id),
        )

        assert chat.context_version == 2
        assert chat.last_turn == 0

        assert chat.context_entries[
            "monthly_income"
        ] == {
            "status": "CONFIRMED",
            "value": 3_500_000,
        }


def test_member_chat_uses_verified_budget_snapshot(client):
    from backend.app.integrations.budget_model import (
        BudgetLimitModelClient,
    )

    from backend.app.integrations.recommendation_model import (
        RecommendationModelClient,
    )

    owner = bearer(login(client)["tokens"])

    calls = []

    def model_handler(request):
        assert request.headers["Authorization"] == (
            "Bearer test-service-token"
        )

        payload = json.loads(request.content)

        calls.append({
            "path": request.url.path,
            "payload": payload,
        })

        if request.url.path == "/budget":
            assert payload["monthly_income_won"] == (
                3_000_000
            )

            assert payload["monthly_expenses_won"] == (
                1_400_000
            )

            assert payload["monthly_savings_won"] == (
                600_000
            )

            return httpx.Response(
                200,
                json={
                    "status": "PARTIAL",
                    "data": {
                        "calculated_rent_limit_won": 1_000_000,
                        "calculated_deposit_limit_won": None,
                        "raw_monthly_surplus_won": 1_000_000,
                        "effective_monthly_living_expenses_won": (
                            1_400_000
                        ),
                        "living_expense_source": "DIRECT",
                        "monthly_shortfall_won": 0,
                        "initial_funding_shortfall_won": None,
                        "missing_fields": [
                            "assets_won",
                            "initial_cost_won",
                            "emergency_reserve_won",
                        ],
                        "formula_version": "2.6",
                    },
                    "warnings": [],
                    "error": None,
                },
            )

        assert request.url.path == "/recommend"

        context = payload["structured_context"]

        budget = context.get("verified_budget")

        if budget is not None:
            assert budget[
                "calculated_rent_limit_won"
            ] == 1_000_000

            response = make_supervisor_response(
                assistant_message=(
                    "가용 월세 상한은 100만 원입니다. "
                    "희망 보증금을 알려 주세요."
                ),
                next_question_key="housing.max_deposit",
            )

        else:
            response = make_supervisor_response(
                assistant_message=(
                    "현재 경제 조건으로 예산을 "
                    "다시 계산해 주세요."
                ),
            )

        return httpx.Response(
            200,
            json=response.model_dump(mode="json"),
        )

    with httpx.Client(
        transport=httpx.MockTransport(model_handler),
    ) as model_http:

        client.app.state.budget_limit_provider = (
            BudgetLimitModelClient(
                model_http,
                "https://model.example.test/budget",
                "test-service-token",
            )
        )

        client.app.state.recommendation_model_provider = (
            RecommendationModelClient(
                model_http,
                "https://model.example.test/recommend",
                "test-service-token",
            )
        )

        # 1. 설계 생성
        created = client.post(
            DESIGNS,
            headers=owner,
            json={
                "title": "챗봇 예산 연동 테스트",
                "monthly_income": 3_000_000,
            },
        )

        assert created.status_code == 201

        design = created.json()["data"]["design"]

        design_id = design["design_id"]

        design_path = f"{DESIGNS}/{design_id}"

        version = design["version"]

        # 2. 월 저축 목표 저장
        updated = client.patch(
            design_path,
            headers=owner,
            json={
                "version": version,
                "savings_goal_won": 600_000,
            },
        )

        assert updated.status_code == 200

        version = updated.json()["data"]["design"][
            "version"
        ]

        # 3. 생활비 저장
        expenses = client.put(
            f"{design_path}/expenses",
            headers=owner,
            json={
                "version": version,
                "monthly_expenses_won": 1_400_000,
            },
        )

        assert expenses.status_code == 200

        version = expenses.json()["data"]["version"]

        # 4. 추천 챗봇 생성
        created_chat = client.post(
            "/api/v1/chats",
            headers=owner,
            json={
                "chat_type": "RECOMMENDATION",
                "design_id": design_id,
            },
        )

        assert created_chat.status_code == 201

        chat_id = created_chat.json()["data"]["chat"][
            "chat_id"
        ]

        chat_path = f"/api/v1/chats/{chat_id}"

        # 5. 사용자가 경제 조건을 명시적으로 확인
        confirmed = client.patch(
            f"{chat_path}/context",
            headers=owner,
            json={
                "version": 1,
                "values": {
                    "monthly_income": 3_000_000,
                    "monthly_expenses_won": 1_400_000,
                    "savings_goal_won": 600_000,
                },
                "item_statuses": {
                    "monthly_income": "CONFIRMED",
                    "monthly_expenses_won": "CONFIRMED",
                    "savings_goal_won": "CONFIRMED",
                },
            },
        )

        assert confirmed.status_code == 200

        context_version = confirmed.json()["data"][
            "context"
        ]["version"]

        # 6. API-017 → 실제 HTTP Adapter → R1-T01
        calculated = client.post(
            f"{design_path}/calculate",
            headers=owner,
            json={
                "version": version,
                "mode": "LIMITS",
            },
        )

        assert calculated.status_code == 200, (
            calculated.text
        )

        calculation = calculated.json()["data"]

        assert calculation["calculation"][
            "calculated_rent_limit_won"
        ] == 1_000_000

        # 7. API-068 → 실제 HTTP Adapter → R0
        response = client.post(
            f"{chat_path}/messages",
            headers=owner,
            json={
                "client_message_id": str(uuid4()),
                "context_version": context_version,
                "content": "가용 예산을 알려 주세요.",
            },
        )

        assert response.status_code == 200, response.text

        result = response.json()["data"]

        assert "100만 원" in result[
            "assistant_message"
        ]["content"]

        assert [
            call["path"] for call in calls
        ] == [
            "/budget",
            "/recommend",
        ]

        model_payload = calls[-1]["payload"]

        assert model_payload[
            "current_question_key"
        ] == "housing.max_deposit"

        assert model_payload["structured_context"][
            "verified_budget"
        ]["calculated_rent_limit_won"] == 1_000_000

        # 8. 계산 이후 경제 조건 변경
        changed = client.patch(
            design_path,
            headers=owner,
            json={
                "version": version,
                "savings_goal_won": 700_000,
            },
        )

        assert changed.status_code == 200

        # 9. 기존 예산 계산 근거가 모델에 전달되지 않아야 한다.
        follow_up = client.post(
            f"{chat_path}/messages",
            headers=owner,
            json={
                "client_message_id": str(uuid4()),
                "context_version": context_version,
                "content": "예산을 다시 확인해 주세요.",
            },
        )

        assert follow_up.status_code == 200, (
            follow_up.text
        )

        latest_payload = calls[-1]["payload"]

        assert latest_payload[
            "structured_context"
        ].get("verified_budget") is None

        assert latest_payload[
            "available_actions"
        ] == ["CALCULATE_LIMITS"]

        # 과거 계산 스냅샷은 이력으로 유지한다.
        with client.app.state.session_factory() as db:

            snapshot = db.get(
                DesignCalculation,
                (UUID(design_id), version),
            )

            assert snapshot is not None

            assert str(snapshot.calculation_id) == (
                calculation["calculation_id"]
            )


def test_member_chat_model_mode_requires_provider(
    client,
):
    from dataclasses import replace

    owner = bearer(login(client)["tokens"])

    client.app.state.settings = replace(
        client.app.state.settings,
        recommendation_chat_mode="MODEL",
    )

    client.app.state.recommendation_model_provider = None

    created = client.post(
        "/api/v1/chats",
        headers=owner,
        json={
            "chat_type": "RECOMMENDATION",
        },
    )

    assert created.status_code == 201

    chat_id = created.json()["data"]["chat"]["chat_id"]

    response = client.post(
        f"/api/v1/chats/{chat_id}/messages",
        headers=owner,
        json={
            "client_message_id": str(uuid4()),
            "context_version": 1,
            "content": "월급은 300만 원입니다.",
        },
    )

    assert response.status_code == 503

    assert response.json()["error"]["code"] == (
        "MODEL_PROVIDER_UNAVAILABLE"
    )

    with client.app.state.session_factory() as db:

        chat = db.get(
            ChatSession,
            UUID(chat_id),
        )

        assert chat.last_turn == 0
        assert chat.context_version == 1
        assert chat.context_entries == {}


@pytest.mark.parametrize(
    "invalid_response_type",
    [
        "unknown_question",
        "confirmed_question",
        "invalid_housing_range",
    ],
)
def test_member_chat_rejects_invalid_model_output(
    client,
    invalid_response_type,
):
    owner = bearer(login(client)["tokens"])

    created = client.post(
        "/api/v1/chats",
        headers=owner,
        json={
            "chat_type": "RECOMMENDATION",
        },
    )

    assert created.status_code == 201

    chat_id = created.json()["data"]["chat"]["chat_id"]

    path = f"/api/v1/chats/{chat_id}"

    confirmed = client.patch(
        f"{path}/context",
        headers=owner,
        json={
            "version": 1,
            "values": {
                "monthly_income": 3_000_000,
            },
            "item_statuses": {
                "monthly_income": "CONFIRMED",
            },
        },
    )

    assert confirmed.status_code == 200

    before = confirmed.json()["data"]["context"]

    if invalid_response_type == "unknown_question":

        model_response = make_supervisor_response(
            next_question_key="unknown_field",
        )

    elif invalid_response_type == "confirmed_question":

        model_response = make_supervisor_response(
            next_question_key="monthly_income",
        )

    else:

        model_response = make_supervisor_response(
            extracted_values={
                "housing": {
                    "min_deposit": 20_000_000,
                    "max_deposit": 10_000_000,
                },
            },
        )

    provider = Mock()

    provider.respond.return_value = model_response

    client.app.state.recommendation_model_provider = (
        provider
    )

    response = client.post(
        f"{path}/messages",
        headers=owner,
        json={
            "client_message_id": str(uuid4()),
            "context_version": before["version"],
            "content": "다음 조건을 입력하겠습니다.",
        },
    )

    assert response.status_code == 502

    assert response.json()["error"]["code"] == (
        "INVALID_MODEL_RESPONSE"
    )

    # 잘못된 모델 응답으로 컨텍스트가 변경되면 안 된다.
    current = client.get(
        f"{path}/context",
        headers=owner,
    ).json()["data"]["context"]

    assert current == before

    with client.app.state.session_factory() as db:

        chat = db.get(
            ChatSession,
            UUID(chat_id),
        )

        assert chat.last_turn == 0

        assert db.scalar(
            select(ChatTurn).where(
                ChatTurn.chat_id == UUID(chat_id)
            )
        ) is None
