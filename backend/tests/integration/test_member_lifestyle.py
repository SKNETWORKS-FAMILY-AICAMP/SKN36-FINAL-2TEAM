"""Integration tests: member lifestyle."""

import json
from uuid import UUID, uuid4
import httpx
import pytest
from sqlalchemy import select
from backend.app.integrations.lifestyle_ai import LifestyleAIClient
from backend.app.modules.designs.models import Design, DesignRevision, LifestyleProfile, RecommendationWeights
from unittest.mock import Mock
from backend.app.modules.designs.models import LifestyleQuestionSet
from backend.tests.integration._support import (
    DESIGNS,
    bearer,
    create_lifestyle_revision,
    login,
)


def test_lifestyle_questions_analysis_and_confirmed_weights(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    path, version, revision_id = create_lifestyle_revision(client, owner)
    _, _, other_revision = create_lifestyle_revision(client, other)
    questions_url = f"{path}/lifestyle/questions"
    questions = client.post(questions_url, headers=owner, json={"max_questions": 2}).json()["data"]
    assert client.post(questions_url, headers=owner, json={"max_questions": 2}).json()["data"] == questions
    budget_question = questions["questions"][0]
    answer = {"question_id": budget_question["question_id"], "answer": budget_question["options"][0]}
    follow_up = client.post(questions_url, headers=owner, json={
        "answers": [answer], "max_questions": 1,
    }).json()["data"]
    assert follow_up["questions"] == questions["questions"][1:]
    body = {"question_set_id": questions["question_set_id"], "answers": [answer]}
    analysis_url = f"{path}/lifestyle/analyze"
    foreign = client.post(analysis_url, headers=other, json=body)
    assert foreign.status_code == 404
    invalid = client.post(analysis_url, headers=owner, json={**body, "answers": [{**answer, "answer": "개인 정보"}]})
    assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "INVALID_ANSWERS"

    weights = {"housing_cost_weight": 0.5, "commute_weight": 0.25, "facility_weight": 0.25,
               "facility_weights": {"hospital": 0.5, "pharmacy": 0.5}}

    def provider(request):
        assert request.url.path == "/v1/chat/completions"
        payload = json.loads(request.content)
        assert payload["store"] is False
        inputs = json.loads(payload["messages"][1]["content"])
        assert inputs["answers"] == [{"category": "HOUSING_COST", "answer": answer["answer"]}]
        assert "shopping" not in inputs["facility_codes"]
        suggestion = {"lifestyle_type": "예산 우선", "weights": weights, "rationale": "주거비를 중요하게 골랐어요."}
        return httpx.Response(200, json={"choices": [
            {"finish_reason": "stop", "message": {"content": json.dumps(suggestion)}},
        ]})

    with httpx.Client(transport=httpx.MockTransport(provider)) as http:
        client.app.state.lifestyle_ai = LifestyleAIClient(http, "test-key", "test-model")
        analyzed = client.post(analysis_url, headers=owner, json=body)
    assert analyzed.status_code == 200, analyzed.text
    proposal = analyzed.json()["data"]
    assert proposal["weights"] == weights and proposal["missing_categories"] == ["COMMUTE"]
    with client.app.state.session_factory() as db:
        assert db.get(LifestyleProfile, UUID(proposal["profile_id"])).model_version == "test-model"
        assert db.scalar(select(RecommendationWeights)) is None

    saved_body = {"revision_id": revision_id, "version": version, "weights": proposal["weights"],
                  "lifestyle_profile_id": proposal["profile_id"]}
    url = f"{path}/weights"
    result = client.put(url, headers=owner, json=saved_body)
    assert result.status_code == 200, result.text
    saved = result.json()["data"]
    assert saved["version"] == 1 and saved["weights"] == weights
    assert client.put(url, headers=owner, json=saved_body).json()["data"] == saved
    assert client.put(url, headers=owner, json={**saved_body, "revision_id": other_revision}).status_code == 404
    assert client.put(url, headers=owner, json={**saved_body, "version": version - 1}).json()["error"]["code"] == "VERSION_CONFLICT"
    changed = client.put(url, headers=owner, json={**saved_body, "weights": {**weights, "facility_weight": 0}})
    assert changed.status_code == 200
    assert changed.json()["data"]["version"] == 2 and changed.json()["data"]["weight_id"] != saved["weight_id"]
    assert changed.json()["data"]["weights"]["facility_weights"] is None
    with client.app.state.session_factory() as db:
        assert db.get(RecommendationWeights, UUID(saved["weight_id"])).weights == weights


def test_lifestyle_ai_failure_allows_manual_weights_without_profile(client):
    headers = bearer(login(client)["tokens"])
    path, version, revision_id = create_lifestyle_revision(client, headers)
    questions = client.post(f"{path}/lifestyle/questions", headers=headers, json={"max_questions": 1}).json()["data"]
    question = questions["questions"][0]
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(503))) as http:
        client.app.state.lifestyle_ai = LifestyleAIClient(http, "test-key", "test-model")
        failed = client.post(f"{path}/lifestyle/analyze", headers=headers, json={
            "question_set_id": questions["question_set_id"],
            "answers": [{"question_id": question["question_id"], "answer": question["options"][0]}],
        })
    assert failed.status_code == 502 and failed.json()["error"]["code"] == "AI_UPSTREAM_ERROR"
    url = f"{path}/weights"
    weights = {"housing_cost_weight": 0.9, "commute_weight": 0.7, "facility_weight": 0.4,
               "facility_weights": {"hospital": 0.2, "pharmacy": 0.2}}
    request = {"revision_id": revision_id, "version": version, "weights": weights}
    invalid = client.put(url, headers=headers, json={**request, "weights": {**weights, "facility_weights": {"shopping": 1}}})
    assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "INVALID_WEIGHTS"
    response = client.put(url, headers=headers, json=request)
    assert response.status_code == 200, response.text
    result = response.json()["data"]
    assert result["weights"] == {"housing_cost_weight": 0.45, "commute_weight": 0.35, "facility_weight": 0.2,
                                 "facility_weights": {"hospital": 0.5, "pharmacy": 0.5}}
    with client.app.state.session_factory() as db:
        assert db.scalar(select(LifestyleProfile)) is None
        assert db.get(RecommendationWeights, UUID(result["weight_id"])).lifestyle_profile_id is None


def test_member_draft_lifestyle_analysis(client):
    owner = bearer(login(client)["tokens"])
    other = bearer(login(client, "456")["tokens"])

    created = client.post(
        DESIGNS,
        headers=owner,
        json={"title": "생활 유형 초안 분석"},
    )

    assert created.status_code == 201

    design = created.json()["data"]["design"]

    path = f"{DESIGNS}/{design['design_id']}"

    question_url = f"{path}/lifestyle/questions"
    analyze_url = f"{path}/lifestyle/analyze"

    request_body = {
        "mode": "draft_preferences",
        "version": 1,
        "max_questions": 2,
    }

    # 타인의 설계에는 접근할 수 없다.
    assert client.post(
        question_url,
        headers=other,
        json=request_body,
    ).status_code == 404

    # revision_id 없이 질문 생성
    response = client.post(
        question_url,
        headers=owner,
        json=request_body,
    )

    assert response.status_code == 200, response.text

    questions = response.json()["data"]

    assert questions["version"] == 1
    assert len(questions["questions"]) == 2

    # 같은 버전에서는 동일한 질문 세트를 반환한다.
    repeated = client.post(
        question_url,
        headers=owner,
        json=request_body,
    )

    assert repeated.json()["data"] == questions

    question = questions["questions"][0]

    answer = {
        "question_id": question["question_id"],
        "answer": question["options"][0],
    }

    # 이미 답변한 질문은 다시 제공하지 않는다.
    follow_up = client.post(
        question_url,
        headers=owner,
        json={
            **request_body,
            "answers": [answer],
            "max_questions": 1,
        },
    )

    assert follow_up.status_code == 200

    assert follow_up.json()["data"]["questions"] == (
        questions["questions"][1:]
    )

    provider = Mock()

    provider.analyze.return_value = {
        "lifestyle_type": "예산 우선",
        "rationale": "주거비를 중요하게 선택했습니다.",
        "weights": {
            "housing_cost_weight": 0.45,
            "commute_weight": 0.35,
            "facility_weight": 0.20,
            "facility_weights": {
                "hospital": 0.5,
                "pharmacy": 0.5,
            },
        },
    }

    client.app.state.lifestyle_ai = provider

    body = {
        "mode": "draft_preferences",
        "version": 1,
        "question_set_id": questions["question_set_id"],
        "answers": [answer],
    }

    assert client.post(
        analyze_url,
        headers=other,
        json=body,
    ).status_code == 404

    provider.analyze.assert_not_called()

    analyzed = client.post(
        analyze_url,
        headers=owner,
        json=body,
    )

    assert analyzed.status_code == 200, analyzed.text

    result = analyzed.json()["data"]

    assert result["version"] == 1
    assert result["requires_confirmation"] is True
    assert result["lifestyle_type"] == "예산 우선"

    assert "profile_id" not in result
    assert "weight_id" not in result

    assert result["weights"]["housing_cost_weight"] == (
        0.45
    )

    provider.analyze.assert_called_once()

    # 확정본 및 가중치를 자동 생성하지 않는다.
    with client.app.state.session_factory() as db:

        saved = db.get(
            Design,
            UUID(design["design_id"]),
        )

        assert saved.active_revision_id is None
        assert saved.version == 1

        for model in (
            LifestyleQuestionSet,
            LifestyleProfile,
            RecommendationWeights,
            DesignRevision,
        ):
            assert db.scalar(select(model)) is None


@pytest.mark.parametrize(
    "invalid_type",
    [
        "question_set",
        "question_id",
        "answer",
        "duplicate_answer",
        "stale_version",
    ],
)
def test_member_draft_lifestyle_rejects_invalid_input(
    client,
    invalid_type,
):
    owner = bearer(login(client)["tokens"])

    created = client.post(
        DESIGNS,
        headers=owner,
        json={"title": "초안 생활 유형 검증"},
    )

    assert created.status_code == 201

    design = created.json()["data"]["design"]

    path = f"{DESIGNS}/{design['design_id']}"

    issued = client.post(
        f"{path}/lifestyle/questions",
        headers=owner,
        json={
            "mode": "draft_preferences",
            "version": 1,
            "max_questions": 1,
        },
    )

    assert issued.status_code == 200

    questions = issued.json()["data"]
    question = questions["questions"][0]

    answer = {
        "question_id": question["question_id"],
        "answer": question["options"][0],
    }

    body = {
        "mode": "draft_preferences",
        "version": 1,
        "question_set_id": questions["question_set_id"],
        "answers": [answer],
    }

    if invalid_type == "question_set":
        body["question_set_id"] = str(uuid4())

    elif invalid_type == "question_id":
        answer["question_id"] = str(uuid4())

    elif invalid_type == "answer":
        answer["answer"] = "존재하지 않는 선택지"

    elif invalid_type == "duplicate_answer":
        body["answers"].append(answer.copy())

    else:
        changed = client.patch(
            path,
            headers=owner,
            json={
                "version": 1,
                "monthly_income": 3_000_000,
            },
        )

        assert changed.status_code == 200

    provider = Mock()
    client.app.state.lifestyle_ai = provider

    rejected = client.post(
        f"{path}/lifestyle/analyze",
        headers=owner,
        json=body,
    )

    assert rejected.status_code == (
        409 if invalid_type == "stale_version" else 422
    )

    provider.analyze.assert_not_called()


@pytest.mark.parametrize(
    "scenario",
    [
        "success",
        "no_data",
        "invalid_evidence",
        "unknown_facility",
        "missing_provider",
        "stale_design",
    ],
)
def test_member_chat_lifestyle_analysis(
    client,
    scenario,
):
    owner = bearer(login(client)["tokens"])
    other = bearer(login(client, "456")["tokens"])

    created = client.post(
        DESIGNS,
        headers=owner,
        json={"title": "대화 기반 생활 유형 분석"},
    )

    assert created.status_code == 201

    design = created.json()["data"]["design"]

    design_id = design["design_id"]
    path = f"{DESIGNS}/{design_id}"

    # 실제 회원 추천 대화 생성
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

    message = client.post(
        f"{chat_path}/messages",
        headers=owner,
        json={
            "client_message_id": str(uuid4()),
            "context_version": 1,
            "content": (
                "퇴근 후 운동을 하고 "
                "집에서 고양이를 키웁니다."
            ),
        },
    )

    assert message.status_code == 200, message.text

    user_message_id = message.json()["data"][
        "user_message"
    ]["message_id"]

    provider = Mock()

    def classify(payload):

        assert len(payload.messages) == 1

        assert payload.messages[0].id == (
            user_message_id
        )

        assert payload.messages[0].role == "user"

        assert "고양이" in payload.messages[0].text

        if scenario == "no_data":
            return {
                "status": "NO_DATA",
                "data": None,
                "warnings": [],
                "error": None,
            }

        evidence_id = (
            "fabricated-id"
            if scenario == "invalid_evidence"
            else user_message_id
        )

        return {
            "status": "OK",
            "data": {
                "candidates": [
                    {
                        "type": "health",
                        "evidence_message_ids": [
                            evidence_id
                        ],
                        "rationale": "운동 선호",
                    },
                    {
                        "type": "pet",
                        "evidence_message_ids": [
                            user_message_id
                        ],
                        "rationale": "반려동물 선호",
                    },
                ],
                "missing_categories": [],
                "followup_question": None,
            },
            "warnings": [],
            "error": None,
        }

    def suggest_weights(payload):

        # 모델이 제안한 유형은 자동 확정되지 않는다.
        assert payload.lifestyle_type is None

        assert payload.priority == "commute"

        assert "fitness" in (
            payload.active_facility_codes
        )

        if scenario == "stale_design":

            changed = client.patch(
                path,
                headers=owner,
                json={
                    "version": 1,
                    "monthly_income": 3_000_000,
                },
            )

            assert changed.status_code == 200

        facilities = {
            "fitness": 0.6,
            "animal_hospital": 0.4,
        }

        if scenario == "unknown_facility":

            facilities = {
                "unknown_facility": 0.6,
                "animal_hospital": 0.4,
            }

        return {
            "status": "OK",
            "data": {
                "upper": {
                    "housing_cost": 0.25,
                    "commute": 0.55,
                    "facility": 0.20,
                },
                "facility_weights": facilities,
                "rationale": "운동 및 반려동물 선호 반영",
                "requires_confirmation": True,
                "weight_rule_version": "test-v1",
            },
            "warnings": [],
            "error": None,
        }

    provider.classify.side_effect = classify

    provider.suggest_weights.side_effect = (
        suggest_weights
    )

    client.app.state.lifestyle_model_provider = (
        None
        if scenario == "missing_provider"
        else provider
    )

    body = {
        "mode": "chat_preferences",
        "version": 1,
        "chat_id": chat_id,
        "priority": "commute",
    }

    url = f"{path}/lifestyle/analyze"

    # 다른 회원의 설계 및 대화 분석 차단
    forbidden = client.post(
        url,
        headers=other,
        json=body,
    )

    assert forbidden.status_code == 404

    provider.classify.assert_not_called()

    analyzed = client.post(
        url,
        headers=owner,
        json=body,
    )

    expected_errors = {
        "invalid_evidence": (
            502,
            "INVALID_LIFESTYLE_EVIDENCE",
        ),
        "unknown_facility": (
            502,
            "INVALID_WEIGHT_SUGGESTION",
        ),
        "missing_provider": (
            503,
            "MODEL_PROVIDER_UNAVAILABLE",
        ),
        "stale_design": (
            409,
            "VERSION_CONFLICT",
        ),
    }

    if scenario in expected_errors:

        status, code = expected_errors[scenario]

        assert analyzed.status_code == status, (
            analyzed.text
        )

        assert analyzed.json()["error"]["code"] == code

    else:

        assert analyzed.status_code == 200, (
            analyzed.text
        )

        result = analyzed.json()["data"]

        assert result["requires_confirmation"] is True

        if scenario == "no_data":

            assert result["classification_status"] == (
                "NO_DATA"
            )

            assert result["suggested_weights"] is None

            provider.suggest_weights.assert_not_called()

        else:

            assert result["classification_status"] == "OK"

            assert result["weight_status"] == "OK"

            candidates = result["classification"][
                "candidates"
            ]

            assert [
                item["type"]
                for item in candidates
            ] == ["health", "pet"]

            assert result["suggested_weights"] == {
                "housing_cost_weight": 0.25,
                "commute_weight": 0.55,
                "facility_weight": 0.2,
                "facility_weights": {
                    "fitness": 0.6,
                    "animal_hospital": 0.4,
                },
            }

            provider.suggest_weights.assert_called_once()

    # 어떤 분석 결과도 확정 가중치를 자동 생성하지 않는다.
    with client.app.state.session_factory() as db:

        assert db.scalar(
            select(RecommendationWeights)
        ) is None

        assert db.scalar(
            select(LifestyleProfile)
        ) is None
