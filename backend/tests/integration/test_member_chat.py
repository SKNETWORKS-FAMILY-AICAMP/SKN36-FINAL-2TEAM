"""Integration tests: member chat."""

from uuid import UUID, uuid4
from sqlalchemy import select
from backend.app.modules.chats.models import ChatSession, ChatTurn
from backend.tests.integration._support import (
    DESIGNS,
    bearer,
    create_confirmation_draft,
    login,
    prepare_recommendation,
)


def test_extracted_conditions_require_explicit_save_and_weights_do_not_change_budget(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    path, version = create_confirmation_draft(
        client,
        owner,
        with_location=False,
    )
    original = client.get(path, headers=owner).json()["data"]
    before = client.post(f"{path}/calculate", headers=owner, json={"version": version}).json()["data"]
    question = client.post(f"{path}/lifestyle/questions", headers=owner, json={"mode": "conditions"})
    assert question.status_code == 200
    body = {
        "mode": "conditions", "version": version, "question_set_id": question.json()["data"]["question_set_id"],
        "message": "희망 지역은 관악구, 보증금 최대 1000만 원, 월세 50만 원, 통근 45분 이내. 주택 유형은 오피스텔.",
    }
    endpoint = f"{path}/lifestyle/analyze"
    assert client.post(endpoint, headers=other, json=body).status_code == 404
    answer = client.post(endpoint, headers=owner, json=body)
    assert answer.status_code == 200, answer.text
    proposed = answer.json()["data"]["extracted_conditions"]
    assert proposed == {
        "region_names": ["관악구"], "deposit_won": 10_000_000, "monthly_rent_won": 500_000,
        "commute_limit_min": 45, "housing_types": ["OFFICETEL"], "missing_fields": [],
    }
    for rent in ("월세 50만 원은 안 돼요", "월세 50만 원대"):
        unresolved = client.post(endpoint, headers=owner, json={
            **body, "message": f"{rent}. 보증금 최대 1000만 원.",
        })
        assert unresolved.status_code == 200
        conditions = unresolved.json()["data"]["extracted_conditions"]
        assert conditions["monthly_rent_won"] is None and conditions["deposit_won"] == 10_000_000
        assert "monthly_rent_won" in conditions["missing_fields"]
    detail = client.get(path, headers=owner).json()["data"]
    assert detail["housing"] == original["housing"] and "location" not in detail
    assert detail["design"]["version"] == version
    assert client.post(f"{path}/calculate", headers=owner, json={"version": version}).json()["data"] == before
    assert client.put(f"{path}/location", headers=owner, json={
        "version": version,
        "location": {"region_selections": [{"region_code": "11620", "region_level": "SIGUNGU"}],
                     "destination": {"longitude": 127.03, "latitude": 37.5},
                     "max_commute_minutes": proposed["commute_limit_min"]},
    }).status_code == 200
    assert client.post(endpoint, headers=owner, json=body).status_code == 409
    saved = client.put(f"{path}/housing-conditions", headers=owner, json={
        "version": version + 1,
        "housing": {"max_deposit": proposed["deposit_won"], "rent_limit_won": proposed["monthly_rent_won"],
                    "housing_types": proposed["housing_types"]},
    })
    assert saved.status_code == 200
    current = saved.json()["data"]["version"]
    budget = client.post(f"{path}/calculate", headers=owner, json={"version": current}).json()["data"]
    assert budget["calculation_id"] != before["calculation_id"]
    confirmed = client.post(f"{path}/revisions", headers=owner, json={
        "version": current, "calculation_id": budget["calculation_id"],
        "budget_overrun_confirmed": True,
    })
    assert confirmed.status_code == 201
    revision = confirmed.json()["data"]["revision"]
    assert revision["input"]["target_monthly_rent_won"] == 500_000
    assert revision["input"]["location"]["region_selections"][0]["region_code"] == "11620"
    assert client.put(f"{path}/weights", headers=owner, json={
        "revision_id": revision["revision_id"], "version": current,
        "weights": {"housing_cost_weight": 0.3, "commute_weight": 0.7, "facility_weight": 0},
    }).status_code == 200
    assert client.post(f"{path}/calculate", headers=owner, json={"version": current}).json()["data"] == budget
    assert client.get(f"{path}/revisions", headers=owner).json()["data"]["items"] == [revision]


def test_design_and_chat_location_validation_keep_their_api_errors(client):
    owner = bearer(login(client)["tokens"])
    design = client.post(DESIGNS, headers=owner, json={"title": "위치 검증"}).json()["data"]["design"]
    created = client.post("/api/v1/chats", headers=owner, json={"chat_type": "RECOMMENDATION"})
    chat_id = created.json()["data"]["chat"]["chat_id"]
    context_url = f"/api/v1/chats/{chat_id}/context"
    location_url = f"{DESIGNS}/{design['design_id']}/location"
    for location in (
        {"destination": {"longitude": 181, "latitude": 37.5}},
        {"max_commute_minutes": 181},
        {"selected_dong_ids": ["11620"]},
        {"region_selections": [{"region_level": "ADMIN_DONG", "region_code": "11620"}]},
    ):
        rejected_location = client.put(location_url, headers=owner, json={"version": 1, "location": location})
        rejected_context = client.patch(context_url, headers=owner, json={"version": 1, "values": {"location": location}})
        assert rejected_location.status_code == rejected_context.status_code == 422
        assert rejected_location.json()["error"]["code"] == "INVALID_LOCATION"
        assert rejected_context.json()["error"]["code"] == "INVALID_INPUT"
    context = client.get(context_url, headers=owner).json()["data"]["context"]
    assert context["values"] == {} and context["version"] == 1


def test_recommendation_chat_lifecycle_and_context_states(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    design, _, revision_id, _ = prepare_recommendation(client, owner)
    design_id = design.rsplit("/", 1)[1]
    body = {"chat_type": "RECOMMENDATION", "design_id": design_id}
    assert client.post("/api/v1/chats", json=body).status_code == 401
    unauthorized_design = client.post("/api/v1/chats", headers=other, json=body)
    assert unauthorized_design.status_code == 404 and unauthorized_design.json()["error"]["code"] == "RESOURCE_NOT_FOUND"
    created = client.post("/api/v1/chats", headers=owner, json=body)
    assert created.status_code == 201
    chat_id = created.json()["data"]["chat"]["chat_id"]
    path = f"/api/v1/chats/{chat_id}"
    context_url = f"{path}/context"
    messages_url = f"{path}/messages"
    empty = client.get(context_url, headers=owner).json()["data"]["context"]
    assert empty == {"version": 1, "values": {}, "item_statuses": {}}

    message = {"client_message_id": str(uuid4()), "context_version": 1,
               "content": "희망 지역은 관악구, 월세는 50만 원, 보증금 1000만 원. 이메일 me@example.com, 010-1234-5678."}
    sent = client.post(messages_url, headers=owner, json=message)
    assert sent.status_code == 200
    first = sent.json()["data"]
    assert first["user_message"]["content"].endswith("이메일 [가림], [가림].")
    context = first["context"]
    assert context["version"] == 2 and context["item_statuses"]["housing.rent_limit_won"] == "SUGGESTED"
    assert context["values"]["location"]["region_selections"] == [{"region_level": "SIGUNGU", "region_code": "11620"}]
    assert context["values"]["housing"] == {"max_deposit": 10_000_000, "rent_limit_won": 500_000}
    assert client.post(messages_url, headers=owner, json=message).json()["data"] == first
    conflicting = client.post(messages_url, headers=owner, json={**message, "content": "다른 메시지"})
    assert conflicting.status_code == 409 and conflicting.json()["error"]["code"] == "CONTEXT_CONFLICT"

    patched = client.patch(context_url, headers=owner, json={
        "version": 2, "values": {"housing": {"rent_limit_won": 450_000}},
        "item_statuses": {"housing.rent_limit_won": "CONFIRMED", "housing.max_deposit": "DELETED"},
    })
    assert patched.status_code == 200
    next_context = patched.json()["data"]["context"]
    assert next_context["version"] == 3
    assert next_context["item_statuses"]["housing.max_deposit"] == "DELETED"
    assert next_context["values"]["housing"] == {"rent_limit_won": 450_000}
    replay = client.post(messages_url, headers=owner, json=message).json()["data"]
    assert replay["user_message"] == first["user_message"] and replay["context"] == next_context
    assert client.patch(context_url, headers=owner, json={"version": 2, "values": {}}).status_code == 409
    follow_up = {"client_message_id": str(uuid4()), "content": "월세 80만 원, 보증금 3000만 원, 통근 40분 이내."}
    stale = client.post(messages_url, headers=owner, json={**follow_up, "context_version": 2})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "CONTEXT_CONFLICT"
    fresh = client.post(messages_url, headers=owner, json={**follow_up, "context_version": 3})
    assert fresh.status_code == 200
    restored = fresh.json()["data"]["context"]
    assert restored["values"]["housing"] == {"rent_limit_won": 450_000}
    assert restored["values"]["location"]["max_commute_minutes"] == 40

    reconnected = bearer(login(client, "123")["tokens"])
    assert client.get(context_url, headers=reconnected).json()["data"]["context"] == restored
    assert not client.get("/api/v1/chats", headers=other).json()["data"]["items"]
    for method, url, kwargs in (("GET", context_url, {}), ("GET", messages_url, {}), ("DELETE", path, {}),
                                ("PATCH", context_url, {"json": {"version": 4, "values": {}}}),
                                ("POST", messages_url, {"json": follow_up})):
        response = client.request(method, url, headers=other, **kwargs)
        assert response.status_code == 404 and response.json()["error"]["code"] == "CHAT_NOT_FOUND"

    with client.app.state.session_factory() as db:
        turns = list(db.scalars(select(ChatTurn).where(ChatTurn.chat_id == UUID(chat_id)).order_by(ChatTurn.turn_no)))
        assert len(turns) == 2 and "me@example.com" not in turns[0].user_content
    deleted = client.delete(path, headers=owner)
    assert deleted.status_code == 204 and deleted.content == b""
    assert client.get(messages_url, headers=owner).status_code == 404
    assert client.get(context_url, headers=owner).status_code == 404
    assert client.get(design, headers=owner).json()["data"]["active_revision"]["revision_id"] == revision_id
    with client.app.state.session_factory() as db:
        assert db.get(ChatSession, UUID(chat_id)) is None
        assert db.scalar(select(ChatTurn).where(ChatTurn.chat_id == UUID(chat_id))) is None


def test_chat_and_message_pagination_keep_stable_order(client):
    owner = bearer(login(client)["tokens"])
    root = "/api/v1/chats"
    chat_ids = [client.post(root, headers=owner, json={"chat_type": "RECOMMENDATION"}).json()["data"]["chat"]["chat_id"]
                for _ in range(2)]
    messages_url = f"{root}/{chat_ids[0]}/messages"
    for _ in range(2):
        assert client.post(messages_url, headers=owner, json={"content": "안녕하세요", "client_message_id": str(uuid4())}).status_code == 200
    first = client.get(root, headers=owner, params={"limit": 1}).json()["data"]
    second = client.get(root, headers=owner, params={"limit": 1, "cursor": first["next_cursor"]}).json()["data"]
    assert [data["items"][0]["chat_id"] for data in (first, second)] == chat_ids

    cursor = None
    messages = []
    for _ in range(4):
        params = {"limit": 1}
        if cursor is not None:
            params["cursor"] = cursor
        page = client.get(messages_url, headers=owner, params=params).json()["data"]
        messages.extend(page["items"])
        cursor = page.get("next_cursor")
    assert [message["role"] for message in messages] == ["USER", "ASSISTANT", "USER", "ASSISTANT"]
    assert len({message["message_id"] for message in messages}) == 4 and cursor is None
    invalid = client.get(messages_url, headers=owner, params={"cursor": first["next_cursor"]})
    assert invalid.status_code == 400 and invalid.json()["error"]["code"] == "INVALID_CURSOR"
