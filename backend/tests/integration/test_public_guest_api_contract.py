import pytest


@pytest.mark.parametrize(("api_id", "method", "path"), [
    ("TBD-GUEST-CHAT", "post", "/guest/chats/messages"),
    ("API-102", "post", "/guest/designs/calculate"),
    ("TBD-GUEST-BUDGET-COMPARE", "post", "/guest/budget/compare"),
    ("TBD-GUEST-LIFESTYLE", "post", "/guest/lifestyle/analyze"),
    ("GUEST-001", "post", "/guest/recommendations"),
    ("API-103", "post", "/guest/legal/ask"),
    ("API-101", "get", "/regions"),
    ("API-020", "get", "/regions/search"),
    ("API-021", "get", "/regions/{dong_id}/boundary"),
    ("API-022", "get", "/locations/search"),
    ("API-024", "get", "/regions/{dong_id}/facilities"),
    ("API-025", "get", "/regions/{dong_id}/price-distribution"),
    ("API-104", "get", "/regions/{dong_id}/legal-dong-prices"),
    ("API-033", "get", "/policies"),
    ("API-076", "get", "/visits/templates"),
    ("TBD-KAKAO-START", "post", "/auth/kakao/start"),
    ("API-115", "post", "/auth/kakao"),
    ("API-003", "post", "/auth/refresh"),
    ("API-091", "get", "/health/live"),
    ("API-092", "get", "/health/ready"),
])
def test_issue_175_routes_are_registered_without_required_bearer(client, api_id, method, path):
    schema = client.app.openapi()
    operation = schema["paths"]["/api/v1" + path][method]
    security = operation.get("security", schema.get("security", []))
    if api_id == "API-033":
        assert {} in security and {"HTTPBearer": []} in security
    else:
        assert not security


def test_public_guest_routes_do_not_remove_member_authentication(client):
    paths = client.app.openapi()["paths"]
    assert paths["/api/v1/chats"]["post"]["security"] == [{"HTTPBearer": []}]
    assert paths["/api/v1/chats/{chat_id}/messages"]["post"]["security"] == [{"HTTPBearer": []}]
    assert client.post("/api/v1/chats", json={"chatbot_type": "ASSISTANT"}).status_code == 401
