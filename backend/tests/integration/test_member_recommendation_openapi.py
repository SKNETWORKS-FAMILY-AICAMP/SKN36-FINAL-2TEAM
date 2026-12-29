"""#165: 회원 추천 관련 OpenAPI 계약 및 Swagger 검증."""

from collections import Counter

import pytest


BASE = "/api/v1"
DESIGNS = f"{BASE}/designs"
DESIGN = f"{DESIGNS}/{{design_id}}"
CHATS = f"{BASE}/chats"
CHAT = f"{CHATS}/{{chat_id}}"
REC = f"{BASE}/recommendations"
JOB = f"{REC}/{{job_id}}"


# HTTP Method, Endpoint, Operation ID, 성공 상태 코드
ENDPOINTS = [
    # 독립생활 설계
    ("post", DESIGNS, "createDesign", 201),
    ("get", DESIGN, "getDesign", 200),
    ("patch", DESIGN, "updateDesign", 200),
    ("put", f"{DESIGN}/expenses", "replaceExpenses", 200),
    ("put", f"{DESIGN}/location", "setDesignLocation", 200),
    ("put", f"{DESIGN}/housing-conditions", "setHousingConditions", 200),
    ("post", f"{DESIGN}/calculate", "calculateDesign", 200),
    ("post", f"{DESIGN}/revisions", "confirmDesignRevision", 201),
    ("get", f"{DESIGN}/revisions", "listDesignRevisions", 200),

    # 추천 챗봇
    ("post", CHATS, "createChat", 201),
    ("post", f"{CHAT}/messages", "sendChatMessage", 200),
    ("get", f"{CHAT}/context", "getChatContext", 200),
    ("patch", f"{CHAT}/context", "updateChatContext", 200),

    # 시장 비교
    ("post", f"{DESIGN}/budget/compare", "compareMemberBudget", 200),

    # 생활 유형 및 가중치
    ("post", f"{DESIGN}/lifestyle/questions", "getLifestyleQuestions", 200),
    ("post", f"{DESIGN}/lifestyle/analyze", "analyzeLifestyle", 200),
    ("put", f"{DESIGN}/weights", "updateWeights", 200),
    ("get", f"{BASE}/users/me/weights/latest", "getLatestWeights", 200),

    # 주거지역 추천
    ("post", f"{REC}/candidates", "previewCandidates", 200),
    ("post", REC, "createRecommendation", 202),
    ("get", JOB, "getRecommendationJob", 200),
    ("get", f"{JOB}/items", "listRecommendationItems", 200),
    ("get", f"{JOB}/items/{{item_id}}", "getRecommendationItem", 200),
    ("post", f"{JOB}/retry", "retryRecommendation", 202),
]


@pytest.fixture
def spec(client):
    response = client.get("/openapi.json")

    assert response.status_code == 200

    document = response.json()

    assert document["openapi"].startswith("3.")
    assert "paths" in document
    assert "components" in document

    return document


def resolve(spec, schema):
    """OpenAPI 내부 JSON Reference를 해석한다."""
    visited = set()

    while "$ref" in schema:
        reference = schema["$ref"]

        assert reference.startswith("#/")
        assert reference not in visited

        visited.add(reference)

        target = spec

        for key in reference[2:].split("/"):
            target = target[
                key.replace("~1", "/").replace("~0", "~")
            ]

        schema = target

    return schema


def operation(spec, method, path):
    assert path in spec["paths"], path
    assert method in spec["paths"][path], (method, path)

    return spec["paths"][path][method]


def request_schema(spec, method, path):
    definition = operation(spec, method, path)

    return resolve(
        spec,
        definition["requestBody"]["content"]["application/json"]["schema"],
    )


def response_schema(spec, method, path, status=200):
    definition = operation(spec, method, path)

    return resolve(
        spec,
        definition["responses"][str(status)]["content"]["application/json"]["schema"],
    )


def response_data_schema(spec, method, path, status=200):
    envelope = response_schema(spec, method, path, status)

    return resolve(spec, envelope["properties"]["data"])


def alternatives(spec, schema):
    """Union 요청 및 응답 스키마의 개별 타입을 반환한다."""
    schema = resolve(spec, schema)

    for key in ("anyOf", "oneOf"):
        if key in schema:
            return [
                resolve(spec, entry)
                for entry in schema[key]
            ]

    return [schema]


# 1. Swagger 페이지 확인
def test_swagger_ui_available(client):
    response = client.get("/docs")

    assert response.status_code == 200
    assert "Swagger UI" in response.text
    assert "/openapi.json" in response.text


# 2. Operation ID 중복 검증
def test_openapi_operation_ids_are_unique(spec):
    operation_ids = [
        definition["operationId"]
        for methods in spec["paths"].values()
        for definition in methods.values()
        if isinstance(definition, dict)
        and "operationId" in definition
    ]

    duplicates = [
        key
        for key, count in Counter(operation_ids).items()
        if count > 1
    ]

    assert not duplicates, duplicates


# 3. 회원 추천 관련 24개 Endpoint 검증
@pytest.mark.parametrize(
    "method,path,operation_id,status",
    ENDPOINTS,
    ids=[endpoint[2] for endpoint in ENDPOINTS],
)
def test_member_endpoint_contract(
    spec, method, path, operation_id, status,
):
    definition = operation(spec, method, path)

    assert definition["operationId"] == operation_id

    responses = definition["responses"]

    assert str(status) in responses
    assert "401" in responses
    assert "422" in responses

    # 회원 API의 Bearer 인증 명세 확인
    security = definition.get("security", [])

    assert any("HTTPBearer" in item for item in security)

    bearer = spec["components"]["securitySchemes"]["HTTPBearer"]

    assert bearer["type"] == "http"
    assert bearer["scheme"] == "bearer"

    # 공통 성공 응답 규격 확인
    schema = response_schema(spec, method, path, status)

    assert {
        "success",
        "data",
        "meta",
    }.issubset(schema["properties"])

    # 공통 오류 응답 규격 확인
    error = response_schema(spec, method, path, 401)

    assert {
        "success",
        "error",
        "meta",
    }.issubset(error["properties"])


# 4. 예산 계산 계약 검증
def test_budget_calculation_contract(spec):
    path = f"{DESIGN}/calculate"

    schema = request_schema(spec, "post", path)

    mode = schema["properties"]["mode"]

    assert set(mode["enum"]) == {"LIMITS", "FINAL"}
    assert mode["default"] == "FINAL"
    assert "version" in schema["required"]

    output = response_data_schema(spec, "post", path)

    variants = alternatives(spec, output)

    assert len(variants) == 2

    calculations = [
        resolve(spec, variant["properties"]["calculation"])
        for variant in variants
    ]

    assert any(
        "calculated_rent_limit_won" in item["properties"]
        for item in calculations
    )

    assert any(
        "available_monthly_rent" in item["properties"]
        for item in calculations
    )

    responses = operation(spec, "post", path)["responses"]

    assert {"409", "502", "503", "504"}.issubset(responses)


# 5. 시장 비교 요청 및 응답 검증
def test_market_comparison_contract(spec):
    path = f"{DESIGN}/budget/compare"

    schema = request_schema(spec, "post", path)

    # 클라이언트가 계산 결과나 시장 시세를 조작할 수 없다.
    assert set(schema["properties"]) == {
        "version",
        "calculation_id",
    }

    assert set(schema["required"]) == {
        "version",
        "calculation_id",
    }

    assert schema["additionalProperties"] is False

    output = response_data_schema(spec, "post", path)

    assert {
        "status",
        "comparison_status",
        "monthly_rent_q2_won",
        "comparison_rent_won",
        "sample_count",
        "coverage",
        "scope_status",
        "data_version",
        "warnings",
    }.issubset(output["properties"])

    assert set(
        output["properties"]["status"]["enum"]
    ) == {"OK", "PARTIAL", "NO_DATA"}


# 6. 챗봇 메시지 및 컨텍스트 계약
def test_chat_context_contract(spec):
    message = request_schema(
        spec, "post", f"{CHAT}/messages",
    )

    assert {
        "client_message_id",
        "content",
    }.issubset(message["required"])

    assert "context_version" in message["properties"]

    context = request_schema(
        spec, "patch", f"{CHAT}/context",
    )

    assert {
        "version",
        "values",
        "item_statuses",
    }.issubset(context["properties"])

    responses = operation(
        spec, "post", f"{CHAT}/messages",
    )["responses"]

    assert {
        "409",
        "429",
        "502",
        "503",
        "504",
    }.issubset(responses)


# 7. 생활 유형 분석 계약 검증
def test_lifestyle_analysis_contract(spec):
    schema = request_schema(
        spec, "post", f"{DESIGN}/lifestyle/analyze",
    )

    variants = alternatives(spec, schema)

    chat_variant = next(
        item
        for item in variants
        if item.get("properties", {})
        .get("mode", {})
        .get("const") == "chat_preferences"
    )

    assert {
        "version",
        "chat_id",
        "priority",
        "mode",
    }.issubset(chat_variant["required"])

    output = response_data_schema(
        spec, "post", f"{DESIGN}/lifestyle/analyze",
    )

    assert any(
        {
            "classification_status",
            "suggested_weights",
            "requires_confirmation",
        }.issubset(item.get("properties", {}))
        for item in alternatives(spec, output)
    )


# 8. 가중치 저장 및 최신 가중치 조회 계약
def test_weights_contract(spec):
    schema = request_schema(
        spec, "put", f"{DESIGN}/weights",
    )

    assert {
        "version",
        "revision_id",
        "weights",
    }.issubset(schema["required"])

    weights = resolve(spec, schema["properties"]["weights"])

    assert {
        "housing_cost_weight",
        "commute_weight",
        "facility_weight",
        "facility_weights",
    }.issubset(weights["properties"])

    latest = response_data_schema(
        spec,
        "get",
        f"{BASE}/users/me/weights/latest",
    )

    assert set(
        latest["properties"]["status"]["enum"]
    ) == {
        "AVAILABLE",
        "NO_HISTORY",
        "LEGACY_UNKNOWN",
    }

    assert "latest" in latest["properties"]


# 9. 추천 요청 및 Idempotency-Key 계약 검증
def test_recommendation_request_contract(spec):
    schema = request_schema(spec, "post", REC)

    assert "revision_id" in schema["required"]
    assert "weight_id" in schema["properties"]
    assert "weight_id" not in schema["required"]

    for path in (REC, f"{JOB}/retry"):
        definition = operation(spec, "post", path)

        parameter = next(
            item
            for item in definition["parameters"]
            if item["name"] == "Idempotency-Key"
        )

        assert parameter["in"] == "header"
        assert parameter["required"] is False

        assert "202" in definition["responses"]
        assert "409" in definition["responses"]
        assert "503" in definition["responses"]


# 10. 추천 결과 목록 및 상세 계약 검증
def test_recommendation_result_contract(spec):
    listing = response_data_schema(
        spec, "get", f"{JOB}/items",
    )

    assert {
        "lists",
        "within_limits_count",
        "commute_unknown_count",
        "warnings",
    }.issubset(listing["properties"])

    detail = response_data_schema(
        spec, "get", f"{JOB}/items/{{item_id}}",
    )

    assert {
        "item",
        "representative_points",
        "score_breakdown",
        "data_version",
        "warnings",
    }.issubset(detail["properties"])

    job = response_data_schema(spec, "get", JOB)

    job_schema = resolve(spec, job["properties"]["job"])

    assert {
        "job_id",
        "status",
        "progress",
        "error_code",
        "created_at",
        "finished_at",
    }.issubset(job_schema["properties"])