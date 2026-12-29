"""#165: public member API flow using isolated SQLite and synthetic providers.

No shared DB, production data, external model or migration is used.
"""
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from backend.app.api.errors import ApiError
from backend.app.modules.chats.models import ChatTurn
from backend.app.modules.designs.models import (
    DesignCalculation, DesignRevision, RecommendationWeights,
)
from backend.app.modules.recommendations.models import RecommendationJob
from backend.tests.integration._support import (
    DESIGNS,
    IntegrationBudgetLimitProvider,
    bearer,
    login,
    make_supervisor_response,
    run_recommendation_job,
    seed_market_comparison_data,
)


def data(response, expected=200):
    assert response.status_code == expected, response.text
    return response.json()["data"]


def tool_ok(payload):
    return {"status": "OK", "data": payload, "warnings": [], "error": None}


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code
    assert response.headers["Cache-Control"] == "no-store"


def retry_failed_job(client, owner, root, job_id):
    """Fail once, then retry the same immutable recommendation snapshot."""
    original_path = f"{root}/{job_id}"
    with client.app.state.session_factory() as db:
        original = db.get(RecommendationJob, UUID(job_id))
        snapshot = original.snapshot
        revision_id, weight_id = original.revision_id, original.weight_id

    assert run_recommendation_job(client, fail_once=True) is True
    failed = data(client.get(original_path, headers=owner))["job"]
    assert failed["status"] == "FAILED"
    assert failed["error_code"] == "INTERNAL_ERROR"
    assert_error(client.get(f"{original_path}/items", headers=owner),
                 409, "JOB_NOT_COMPLETED")
    with client.app.state.session_factory() as db:
        assert db.get(RecommendationJob, UUID(job_id)).result is None

    retry_headers = {**owner, "Idempotency-Key": "member-e2e-recovery"}
    retry_path = f"{original_path}/retry"
    retried = data(client.post(retry_path, headers=retry_headers), 202)["job"]
    assert retried["job_id"] != job_id
    assert retried["status"] == "QUEUED"
    assert data(client.post(retry_path, headers=retry_headers), 202)["job"] == retried
    with client.app.state.session_factory() as db:
        stored = db.get(RecommendationJob, UUID(retried["job_id"]))
        assert stored.retry_of == UUID(job_id)
        assert stored.snapshot == snapshot
        assert stored.revision_id == revision_id
        assert stored.weight_id == weight_id
        assert len(db.scalars(select(RecommendationJob)).all()) == 2

    return retried, failed


@pytest.mark.parametrize(
    "market_q2, min_samples, expected_comparison, recover_failures",
    [
        pytest.param(1_200_000, 3, "SHORT", False, id="budget-short"),
        pytest.param(1_000_000, 3, "SUFFICIENT", False, id="budget-equal"),
        pytest.param(800_000, 3, "SUFFICIENT", False, id="budget-surplus"),
        pytest.param(1_200_000, 4, None, False, id="insufficient-samples"),
        pytest.param(1_200_000, 3, "SHORT", True, id="failure-recovery"),
    ],
)
def test_member_recommendation_end_to_end(
    client, market_q2, min_samples, expected_comparison, recover_failures,
):
    """Exercise the full flow and its market-comparison boundaries."""
    owner = bearer(login(client, "123")["tokens"])
    other = bearer(login(client, "456")["tokens"])
    budget = IntegrationBudgetLimitProvider()
    commute = Mock()
    commute.evaluate.return_value = {
        "minutes_by_dong": {"1168051000": 30, "1168052100": 60},
        "method_version": "integration-test-v1",
        "data_version": "release:1",
    }
    chat_model = Mock()
    lifestyle_model = Mock()
    # The client fixture creates a fresh app and database for every case.
    # Direct state assignment avoids monkeypatch undo on Starlette State.
    client.app.state.budget_limit_provider = budget
    client.app.state.market_commute_provider = commute
    client.app.state.market_comparison_min_samples = min_samples
    client.app.state.recommendation_model_provider = chat_model
    client.app.state.lifestyle_model_provider = lifestyle_model
    seed_market_comparison_data(client, active=True)
    # Modify only isolated SQLite fixture rows to exercise Q2 boundaries.
    with client.app.state.session_factory() as db:
        db.connection().exec_driver_sql(
            "UPDATE core.rent_transactions SET monthly_rent_won = ? "
            "WHERE record_id IN ('trade-1', 'trade-2', 'trade-3')",
            (market_q2,),
        )
        db.commit()

    # 1. Start the draft and linked recommendation chat.
    design = data(client.post(DESIGNS, headers=owner, json={"title": "회원 추천 E2E"}), 201)["design"]
    design_id = design["design_id"]
    path = f"{DESIGNS}/{design_id}"
    version = design["version"]
    chat = data(client.post("/api/v1/chats", headers=owner, json={
        "chat_type": "RECOMMENDATION", "design_id": design_id,
    }), 201)["chat"]
    chat_id = chat["chat_id"]
    chat_path = f"/api/v1/chats/{chat_id}"

    # 2. Model suggestions are not automatically confirmed or saved to the design.
    chat_model.respond.return_value = make_supervisor_response(
        extracted_values={"monthly_income": 3_000_000}, next_question_key="monthly_income",
    )
    message = data(client.post(f"{chat_path}/messages", headers=owner, json={
        "client_message_id": str(uuid4()), "context_version": 1,
        "content": "월 실수령액은 300만 원입니다.",
    }))
    context = message["context"]
    assert context["values"]["monthly_income"] == 3_000_000
    assert context["item_statuses"]["monthly_income"] == "SUGGESTED"
    assert data(client.get(path, headers=owner))["design"].get("monthly_income") is None

    financial = {"monthly_income": 3_000_000, "monthly_expenses_won": 1_400_000,
                 "savings_goal_won": 600_000}
    context = data(client.patch(f"{chat_path}/context", headers=owner, json={
        "version": context["version"], "values": financial,
        "item_statuses": {key: "CONFIRMED" for key in financial},
    }))["context"]
    version = data(client.patch(path, headers=owner, json={
        "version": version, "monthly_income": financial["monthly_income"],
        "savings_goal_won": financial["savings_goal_won"],
    }))["design"]["version"]
    version = data(client.put(f"{path}/expenses", headers=owner, json={
        "version": version, "monthly_expenses_won": financial["monthly_expenses_won"],
    }))["version"]

    # 3. Save housing/commute scope without a desired rent, then calculate limits.
    housing = {"max_deposit": 10_000_000, "housing_types": ["APARTMENT"]}
    location = {"destination": {"latitude": 37.5, "longitude": 127.03},
                "max_commute_minutes": 40,
                "region_selections": [{"region_level": "SIGUNGU", "region_code": "11620"}]}
    version = data(client.put(f"{path}/housing-conditions", headers=owner, json={
        "version": version, "housing": housing,
    }))["version"]
    version = data(client.put(f"{path}/location", headers=owner, json={
        "version": version, "location": location,
    }))["version"]
    context = data(client.patch(f"{chat_path}/context", headers=owner, json={
        "version": context["version"], "values": {"housing": housing, "location": location},
        "item_statuses": {key: "CONFIRMED" for key in (
            "housing.max_deposit", "housing.housing_types", "location.destination",
            "location.max_commute_minutes", "location.region_selections",
        )},
    }))["context"]
    limits_body = {"version": version, "mode": "LIMITS"}
    if recover_failures:
        # Missing budget provider must not create a calculation or revision.
        client.app.state.budget_limit_provider = None
        rejected = client.post(f"{path}/calculate", headers=owner, json=limits_body)
        assert_error(rejected, 503, "BUDGET_PROVIDER_UNAVAILABLE")
        with client.app.state.session_factory() as db:
            assert db.scalar(select(DesignCalculation)) is None
            assert db.scalar(select(DesignRevision)) is None
        assert data(client.get(path, headers=owner))["design"]["version"] == version
        client.app.state.budget_limit_provider = budget

    limits = data(client.post(f"{path}/calculate", headers=owner, json=limits_body))
    assert limits["calculation"]["calculated_rent_limit_won"] == 1_000_000
    # LIMITS is not a final calculation and cannot create a revision.
    premature = client.post(f"{path}/revisions", headers=owner, json={
        "version": version, "calculation_id": limits["calculation_id"],
    })
    assert premature.status_code == 422, premature.text
    assert premature.json()["error"]["code"] == "INCOMPLETE_DESIGN"
    assert data(client.get(path, headers=owner)).get("active_revision") is None
    comparison = data(client.post(f"{path}/budget/compare", headers=owner, json={
        "version": version, "calculation_id": limits["calculation_id"],
    }))
    assert comparison["sample_count"] == 3
    assert comparison["comparison_rent_won"] == 1_000_000
    assert comparison["comparison_status"] == expected_comparison

    if expected_comparison is None:
        assert comparison["status"] == "PARTIAL"
        assert comparison["monthly_rent_q2_won"] is None
        assert any(w["code"] == "INSUFFICIENT_SAMPLE" for w in comparison["warnings"])

        def premature_rent_question(payload):
            market = payload.structured_context.verified_market
            assert market.status == "PARTIAL"
            assert market.data.comparison_status is None
            assert payload.available_actions == ["COMPARE_MARKET"]
            return make_supervisor_response(next_question_key="housing.rent_limit_won")

        chat_model.respond.side_effect = premature_rent_question
        rejected = client.post(f"{chat_path}/messages", headers=owner, json={
            "client_message_id": str(uuid4()), "context_version": context["version"],
            "content": "시장 시세를 알려 주세요.",
        })
        assert rejected.status_code == 502, rejected.text
        assert rejected.json()["error"]["code"] == "INVALID_MODEL_RESPONSE"
        assert data(client.get(f"{chat_path}/context", headers=owner))["context"] == context
        with client.app.state.session_factory() as db:
            assert db.scalar(select(DesignRevision)) is None
            assert db.scalar(select(RecommendationWeights)) is None
            assert db.scalar(select(RecommendationJob)) is None
        lifestyle_model.classify.assert_not_called()
        lifestyle_model.suggest_weights.assert_not_called()
        return

    assert comparison["status"] == "OK"
    assert comparison["monthly_rent_q2_won"] == market_q2

    # 4. The model sees verified market evidence and suggests the user's stated rent.
    def suggest_rent(payload):
        market = payload.structured_context.verified_market
        assert market.status == "OK"
        assert market.data.comparison_status == expected_comparison
        assert market.data.monthly_rent_q2_won == market_q2
        assert payload.current_question_key == "housing.rent_limit_won"
        return make_supervisor_response(
            extracted_values={"housing": {"rent_limit_won": 500_000}},
            next_question_key="housing.rent_limit_won",
            assistant_message="희망 월세 50만 원을 확인해 주세요.",
        )

    rent_message = {
        "client_message_id": str(uuid4()), "context_version": context["version"],
        "content": "월세는 50만 원으로 하고 병원이 가까웠으면 좋겠습니다.",
    }
    if recover_failures:
        # The failed turn must leave neither a new message nor a changed context.
        with client.app.state.session_factory() as db:
            turn_ids_before = list(db.scalars(select(ChatTurn.turn_no).where(
                ChatTurn.chat_id == UUID(chat_id),
            ).order_by(ChatTurn.turn_no)))
        chat_model.respond.side_effect = ApiError(504, "MODEL_TIMEOUT", "Synthetic timeout")
        rejected = client.post(f"{chat_path}/messages", headers=owner, json=rent_message)
        assert_error(rejected, 504, "MODEL_TIMEOUT")
        assert data(client.get(f"{chat_path}/context", headers=owner))["context"] == context
        with client.app.state.session_factory() as db:
            assert list(db.scalars(select(ChatTurn.turn_no).where(
                ChatTurn.chat_id == UUID(chat_id),
            ).order_by(ChatTurn.turn_no))) == turn_ids_before

    # Retry the same client_message_id after the provider recovers.
    chat_model.respond.side_effect = suggest_rent
    message = data(client.post(f"{chat_path}/messages", headers=owner, json=rent_message))
    user_message_id = message["user_message"]["message_id"]
    context = message["context"]
    assert context["item_statuses"]["housing.rent_limit_won"] == "SUGGESTED"
    assert context["values"]["housing"]["rent_limit_won"] == 500_000
    context = data(client.patch(f"{chat_path}/context", headers=owner, json={
        "version": context["version"], "values": {},
        "item_statuses": {"housing.rent_limit_won": "CONFIRMED"},
    }))["context"]
    assert data(client.get(f"{chat_path}/context", headers=owner))["context"] == context
    housing["rent_limit_won"] = context["values"]["housing"]["rent_limit_won"]
    version = data(client.put(f"{path}/housing-conditions", headers=owner, json={
        "version": version, "housing": housing,
    }))["version"]
    final = data(client.post(f"{path}/calculate", headers=owner, json={"version": version, "mode": "FINAL"}))
    assert final["calculation_id"] != limits["calculation_id"]
    assert final["calculation"]["target_monthly_rent_won"] == 500_000
    # A superseded LIMITS calculation must not be reused to confirm this draft.
    stale = client.post(f"{path}/revisions", headers=owner, json={
        "version": version, "calculation_id": limits["calculation_id"],
    })
    assert stale.status_code == 409, stale.text
    assert stale.json()["error"]["code"] == "VERSION_CONFLICT"
    revision = data(client.post(f"{path}/revisions", headers=owner, json={
        "version": version, "calculation_id": final["calculation_id"],
    }), 201)["revision"]
    revision_id = revision["revision_id"]
    detail = data(client.get(path, headers=owner))
    assert detail["design"]["status"] == "CONFIRMED"
    assert detail["active_revision"]["revision_id"] == revision_id
    assert client.get(path, headers=other).status_code == 404

    # 5. Lifestyle inference consumes persisted user messages, not invented evidence IDs.
    def classify(payload):
        assert user_message_id in {message.id for message in payload.messages}
        return tool_ok({"candidates": [{"type": "health", "evidence_message_ids": [user_message_id],
                                       "rationale": "병원 접근성 선호"}],
                        "missing_categories": [], "followup_question": None})

    lifestyle_model.classify.side_effect = classify
    lifestyle_model.suggest_weights.return_value = tool_ok({
        "upper": {"housing_cost": 0.45, "commute": 0.35, "facility": 0.20},
        "facility_weights": {"hospital": 1.0}, "rationale": "주거비, 통근 및 의료 접근성 반영",
        "requires_confirmation": True, "weight_rule_version": "test-e2e-v1",
    })
    lifestyle_body = {
        "mode": "chat_preferences", "version": version, "chat_id": chat_id, "priority": "commute",
    }
    if recover_failures:
        client.app.state.lifestyle_model_provider = None
        rejected = client.post(f"{path}/lifestyle/analyze", headers=owner, json=lifestyle_body)
        assert_error(rejected, 503, "MODEL_PROVIDER_UNAVAILABLE")
        lifestyle_model.classify.assert_not_called()
        lifestyle_model.suggest_weights.assert_not_called()
        with client.app.state.session_factory() as db:
            assert db.scalar(select(RecommendationWeights)) is None
            assert db.scalar(select(RecommendationJob)) is None
        assert data(client.get(path, headers=owner))["active_revision"]["revision_id"] == revision_id
        client.app.state.lifestyle_model_provider = lifestyle_model

    analyzed = data(client.post(f"{path}/lifestyle/analyze", headers=owner, json=lifestyle_body))
    assert analyzed["requires_confirmation"] is True
    assert analyzed["classification_status"] == analyzed["weight_status"] == "OK"
    with client.app.state.session_factory() as db:
        assert db.scalar(select(RecommendationWeights)) is None
    saved = data(client.put(f"{path}/weights", headers=owner, json={
        "version": version, "revision_id": revision_id, "weights": analyzed["suggested_weights"],
    }))
    weight_id = saved["weight_id"]
    latest = data(client.get("/api/v1/users/me/weights/latest", headers=owner))
    assert latest["latest"]["weight_id"] == weight_id
    assert latest["latest"]["revision_id"] == revision_id

    # 6. Queue and execute a fixture recommendation using the same revision and weights.
    root = "/api/v1/recommendations"
    preview = data(client.post(f"{root}/candidates", headers=owner, json={"revision_id": revision_id}))
    assert preview["candidate_count"] > 0
    assert any(warning["code"] == "FIXTURE_DATA" for warning in preview["warnings"])
    job = data(client.post(root, headers={**owner, "Idempotency-Key": "member-e2e-success"}, json={
        "revision_id": revision_id, "weight_id": weight_id,
    }), 202)["job"]
    assert job["status"] == "QUEUED"
    job_id = job["job_id"]
    job_path = f"{root}/{job_id}"
    assert client.get(f"{job_path}/items", headers=owner).status_code == 409
    with client.app.state.session_factory() as db:
        persisted = db.get(RecommendationJob, UUID(job_id))
        assert persisted.revision_id == UUID(revision_id)
        assert persisted.weight_id == UUID(weight_id)
        assert persisted.snapshot["housing"]["rent_limit_won"] == 500_000
        assert persisted.snapshot["weights"] == analyzed["suggested_weights"]
    original_path = job_path
    failed = None
    if recover_failures:
        job, failed = retry_failed_job(client, owner, root, job_id)
        job_id = job["job_id"]
        job_path = f"{root}/{job_id}"

    assert run_recommendation_job(client) is True
    done = data(client.get(job_path, headers=owner))["job"]
    assert done["status"] == "SUCCEEDED" and done["progress"] == 100
    listing = data(client.get(f"{job_path}/items", headers=owner))
    items = [item for group in listing["lists"] for item in group["items"]]
    assert items, "Expected at least one synthetic recommendation"
    assert all(len(group["items"]) <= 3 for group in listing["lists"])
    item = items[0]
    item_path = f"{job_path}/items/{item['item_id']}"
    result = data(client.get(item_path, headers=owner))
    assert result["item"] == item
    assert result["score_breakdown"]["total_score"] == item["score"]
    assert result["data_version"] == preview["data_version"]
    assert client.get(job_path, headers=other).status_code == 404
    assert client.get(item_path, headers=other).status_code == 404
    if recover_failures:
        assert data(client.get(original_path, headers=owner))["job"] == failed
        assert_error(client.post(f"{job_path}/retry", headers=owner), 409, "JOB_NOT_RETRYABLE")
        assert run_recommendation_job(client) is False

    assert chat_model.respond.call_count == (3 if recover_failures else 2)
    lifestyle_model.classify.assert_called_once()
    lifestyle_model.suggest_weights.assert_called_once()

def test_member_recommendation_access_and_conflicts(client):
    """회원 소유권, 버전 충돌, 중복 요청 검증."""

    from unittest.mock import Mock
    from uuid import UUID, uuid4

    from sqlalchemy import select

    from backend.app.modules.chats.models import ChatTurn
    from backend.app.modules.recommendations.models import RecommendationJob
    from backend.tests.integration._support import (
        bearer,
        login,
        make_supervisor_response,
        prepare_recommendation,
        run_recommendation_job,
    )

    def check(response, expected=200):
        assert response.status_code == expected, response.text
        return response.json()["data"]

    def reject(response, status, code):
        assert response.status_code == status, response.text
        assert response.json()["error"]["code"] == code
        assert response.headers["Cache-Control"] == "no-store"

    owner = bearer(login(client, "123")["tokens"])
    other = bearer(login(client, "456")["tokens"])

    path, version, revision_id, weight_id = prepare_recommendation(
        client, owner,
    )

    design_before = check(client.get(path, headers=owner))

    # 1. 설계 소유권 및 버전 검증
    reject(
        client.get(path, headers=other),
        404, "DESIGN_NOT_FOUND",
    )

    reject(
        client.patch(
            path,
            headers=other,
            json={
                "version": version,
                "monthly_income": 4_000_000,
            },
        ),
        404, "DESIGN_NOT_FOUND",
    )

    reject(
        client.patch(
            path,
            headers=owner,
            json={
                "version": version - 1,
                "monthly_income": 4_000_000,
            },
        ),
        409, "VERSION_CONFLICT",
    )

    assert check(
        client.get(path, headers=owner)
    ) == design_before

    # 2. 추천 챗봇 생성
    chat = check(
        client.post(
            "/api/v1/chats",
            headers=owner,
            json={
                "chat_type": "RECOMMENDATION",
                "design_id": path.rsplit("/", 1)[-1],
            },
        ),
        201,
    )["chat"]

    chat_id = chat["chat_id"]
    chat_path = f"/api/v1/chats/{chat_id}"
    context_path = f"{chat_path}/context"
    message_path = f"{chat_path}/messages"

    provider = Mock()

    provider.respond.return_value = make_supervisor_response(
        extracted_values={
            "monthly_income": 3_000_000,
        },
        next_question_key="monthly_income",
    )

    client.app.state.recommendation_model_provider = provider

    message_body = {
        "client_message_id": str(uuid4()),
        "context_version": 1,
        "content": "월 실수령액은 300만 원입니다.",
    }

    # 3. 타 회원의 챗봇 접근 차단
    reject(
        client.get(context_path, headers=other),
        404, "CHAT_NOT_FOUND",
    )

    reject(
        client.post(
            message_path,
            headers=other,
            json=message_body,
        ),
        404, "CHAT_NOT_FOUND",
    )

    provider.respond.assert_not_called()

    # 4. 동일 메시지 중복 전송
    sent = check(
        client.post(
            message_path,
            headers=owner,
            json=message_body,
        )
    )

    context_before = sent["context"]

    repeated = check(
        client.post(
            message_path,
            headers=owner,
            json=message_body,
        )
    )

    assert repeated == sent
    provider.respond.assert_called_once()

    # 5. 메시지 및 컨텍스트 충돌
    reject(
        client.post(
            message_path,
            headers=owner,
            json={
                **message_body,
                "content": "월급은 500만 원입니다.",
            },
        ),
        409, "CONTEXT_CONFLICT",
    )

    reject(
        client.patch(
            context_path,
            headers=owner,
            json={
                "version": 1,
                "values": {"monthly_income": 5_000_000},
                "item_statuses": {
                    "monthly_income": "CONFIRMED",
                },
            },
        ),
        409, "CONTEXT_CONFLICT",
    )

    reject(
        client.patch(
            context_path,
            headers=other,
            json={
                "version": context_before["version"],
                "values": {"monthly_income": 5_000_000},
                "item_statuses": {
                    "monthly_income": "CONFIRMED",
                },
            },
        ),
        404, "CHAT_NOT_FOUND",
    )

    provider.respond.assert_called_once()

    assert check(
        client.get(context_path, headers=owner)
    )["context"] == context_before

    with client.app.state.session_factory() as db:
        turns = db.scalars(
            select(ChatTurn).where(
                ChatTurn.chat_id == UUID(chat_id)
            )
        ).all()

        assert len(turns) == 1

    # 6. 타 회원의 확정 설계 사용 차단
    root = "/api/v1/recommendations"

    body = {
        "revision_id": revision_id,
        "weight_id": weight_id,
    }

    reject(
        client.post(root, headers=other, json=body),
        422, "INVALID_REVISION",
    )

    with client.app.state.session_factory() as db:
        assert db.scalar(select(RecommendationJob)) is None

    # 7. 추천 Job 접수 및 중복 요청 방지
    headers = {
        **owner,
        "Idempotency-Key": "member-e2e-access-test",
    }

    job = check(
        client.post(root, headers=headers, json=body),
        202,
    )["job"]

    assert job["status"] == "QUEUED"

    job_id = job["job_id"]
    job_path = f"{root}/{job_id}"

    repeated_job = check(
        client.post(root, headers=headers, json=body),
        202,
    )["job"]

    assert repeated_job == job

    reject(
        client.post(
            root,
            headers=headers,
            json={
                **body,
                "weight_id": str(uuid4()),
            },
        ),
        409, "JOB_CONFLICT",
    )

    reject(
        client.post(
            root,
            headers=headers,
            json={
                **body,
                "revision_id": str(uuid4()),
            },
        ),
        409, "JOB_CONFLICT",
    )

    with client.app.state.session_factory() as db:
        jobs = db.scalars(
            select(RecommendationJob)
        ).all()

        assert len(jobs) == 1

        stored = jobs[0]

        assert stored.job_id == UUID(job_id)
        assert stored.revision_id == UUID(revision_id)
        assert stored.weight_id == UUID(weight_id)

        snapshot_before = stored.snapshot

    # 8. 추천 실행 및 결과 조회
    assert run_recommendation_job(client) is True

    completed = check(
        client.get(job_path, headers=owner)
    )["job"]

    assert completed["status"] == "SUCCEEDED"
    assert completed["progress"] == 100

    listing = check(
        client.get(f"{job_path}/items", headers=owner)
    )

    items = [
        item
        for group in listing["lists"]
        for item in group["items"]
    ]

    assert items

    item_path = f"{job_path}/items/{items[0]['item_id']}"

    detail = check(
        client.get(item_path, headers=owner)
    )

    assert detail["item"] == items[0]

    # 9. 타 회원의 추천 결과 접근 차단
    for url in (
        job_path,
        f"{job_path}/items",
        item_path,
    ):
        reject(
            client.get(url, headers=other),
            404, "JOB_NOT_FOUND",
        )

    reject(
        client.post(f"{job_path}/retry", headers=other),
        404, "JOB_NOT_FOUND",
    )

    # 10. 거부된 요청의 데이터 변경 여부 검증
    with client.app.state.session_factory() as db:
        jobs = db.scalars(
            select(RecommendationJob)
        ).all()

        assert len(jobs) == 1
        assert jobs[0].snapshot == snapshot_before
        assert jobs[0].status == "SUCCEEDED"

    assert check(
        client.get(f"{job_path}/items", headers=owner)
    ) == listing

    assert check(
        client.get(context_path, headers=owner)
    )["context"] == context_before

    assert check(
        client.get(path, headers=owner)
    ) == design_before

    assert run_recommendation_job(client) is False