"""Integration tests: region endpoints."""

import httpx
from backend.app.integrations.kakao_local import KakaoLocalClient
from backend.app.modules.recommendations.fixtures import CANDIDATES
from backend.app.modules.regions import details as region_details
from backend.tests.integration._support import (
    bearer,
    login,
    prepare_recommendation,
    run_recommendation_job,
)


def test_region_and_sample_location_search_feed_design_and_recommendation(client):
    regions_url = "/api/v1/regions"
    search_url = f"{regions_url}/search"
    locations_url = "/api/v1/locations/search"
    for url in (regions_url, search_url, locations_url):
        assert client.get(url, params={"q": "관악"}).status_code == 401
    owner = bearer(login(client)["tokens"])
    response = client.get(regions_url, headers=owner)
    assert response.status_code == 200
    hierarchy = response.json()["data"]
    assert hierarchy["data_version"] == "api_design_v3-region-fixtures-v1"
    dongs = [d for district in hierarchy["items"] for d in district["dongs"]]
    assert {d["admin_dong_id"] for d in dongs} == {candidate.code for candidate in CANDIDATES}
    assert len(dongs) == len(CANDIDATES)

    params = {"q": "관악구", "limit": 1}
    first = client.get(search_url, headers=owner, params=params).json()["data"]
    assert first["items"][0]["dong_name"] == "보라매동"
    second = client.get(search_url, headers=owner, params={**params, "cursor": first["next_cursor"]}).json()["data"]
    assert second["items"][0]["admin_dong_id"] != first["items"][0]["admin_dong_id"]
    exact = client.get(search_url, headers=owner, params={"q": "1162052500"}).json()["data"]
    assert exact == {"items": first["items"]}
    bad_cursor = client.get(search_url, headers=owner, params={**params, "q": "종로", "cursor": first["next_cursor"]})
    assert bad_cursor.status_code == 400 and bad_cursor.json()["error"]["code"] == "INVALID_CURSOR"
    for url in (search_url, locations_url):
        for invalid in ({}, {"q": "  "}, {"q": "x" * 101}, {"q": "관악", "limit": 0}):
            result = client.get(url, headers=owner, params=invalid)
            assert result.status_code == 422 and result.json()["error"]["code"] == "INVALID_QUERY"
        empty = client.get(url, headers=owner, params={"q": "검색 결과 없음"})
        assert empty.status_code == 200 and empty.json()["data"] == {"items": []}

    loc_params = {"q": "테스트", "limit": 1}
    locations = client.get(locations_url, headers=owner, params=loc_params).json()["data"]
    place = locations["items"][0]
    assert place["name"] == "테스트 관악 목적지" and "admin_dong_id" not in place
    more = client.get(locations_url, headers=owner, params={**loc_params, "cursor": locations["next_cursor"]})
    assert more.json()["data"]["items"][0]["name"] == "테스트 동작 목적지"
    location_input = {
        "region_selections": [{"region_level": "SIGUNGU", "region_code": first["items"][0]["district_id"]}],
        "destination_name": place["name"], "destination": place["coordinate"], "max_commute_minutes": 40,
    }
    path, _, revision_id, weight_id = prepare_recommendation(client, owner, location_input=location_input)
    assert client.get(path, headers=owner).json()["data"]["location"] == {"selected_dong_ids": [], **location_input}
    recommendations = "/api/v1/recommendations"
    preview = client.post(f"{recommendations}/candidates", headers=owner, json={"revision_id": revision_id})
    assert preview.status_code == 200 and preview.json()["data"]["selected_count"] == 3
    queued = client.post(recommendations, headers=owner, json={"revision_id": revision_id, "weight_id": weight_id})
    assert queued.status_code == 202
    job_id = queued.json()["data"]["job"]["job_id"]
    assert run_recommendation_job(client) is True
    result = client.get(f"{recommendations}/{job_id}/items", headers=owner)
    assert result.status_code == 200
    rows = result.json()["data"]["lists"][0]
    assert rows["region_scope"] == "SELECTED"
    assert {item["admin_dong_id"] for item in rows["items"]} == {"1162052500", "1162054500"}


def test_recommendation_detail_dong_has_boundary_facilities_and_prices(client):
    owner = bearer(login(client)["tokens"])
    _, _, revision_id, weight_id = prepare_recommendation(client, owner)
    root = "/api/v1/recommendations"
    accepted = client.post(root, headers=owner, json={"revision_id": revision_id, "weight_id": weight_id})
    assert accepted.status_code == 202
    job_id = accepted.json()["data"]["job"]["job_id"]
    assert run_recommendation_job(client) is True
    items = client.get(f"{root}/{job_id}/items", headers=owner).json()["data"]["lists"][0]["items"]
    # Use the identifiers returned by the list/detail flow, as the frontend does.
    item = next(row for row in items if row["admin_dong_id"] == "1162052500")
    detail = client.get(f"{root}/{job_id}/items/{item['item_id']}", headers=owner)
    assert detail.status_code == 200
    dong_id = detail.json()["data"]["item"]["admin_dong_id"]
    region = f"/api/v1/regions/{dong_id}"

    boundary = client.get(f"{region}/boundary", headers=owner)
    assert boundary.status_code == 200
    shape = boundary.json()["data"]
    assert shape["data_status"] == "ESTIMATED" and shape["boundary"]["type"] == "Feature"
    assert shape["boundary"]["properties"]["admin_dong_id"] == dong_id
    assert shape["boundary"]["properties"]["dong_name"] == "보라매동"
    ring = shape["boundary"]["geometry"]["coordinates"][0]
    assert ring[0] == ring[-1] and 126 < ring[0][0] < 128 and 37 < ring[0][1] < 38

    facilities = client.get(f"{region}/facilities", headers=owner, params={"category": "FOOD", "limit": 1})
    assert facilities.status_code == 200
    first = facilities.json()["data"]
    assert first["data_status"] == "ESTIMATED" and first["items"][0]["category"] == "restaurant"
    more = client.get(f"{region}/facilities", headers=owner,
                      params={"category": "FOOD", "limit": 1, "cursor": first["next_cursor"]})
    assert more.status_code == 200 and more.json()["data"]["items"][0]["category"] == "cafe"
    assert "next_cursor" not in more.json()["data"]

    types = [("housing_types", "APARTMENT"), ("housing_types", "MULTI_FAMILY")]
    prices = client.get(f"{region}/price-distribution", headers=owner, params=types)
    assert prices.status_code == 200
    distribution = prices.json()["data"]["distribution"]
    assert distribution["sample_count"] == 64 and distribution["data_status"] == "ESTIMATED"
    assert (distribution["deposit_p25"], distribution["deposit_median"], distribution["deposit_p75"]) == (
        8_000_000, 8_000_000, 9_000_000,
    )
    assert distribution["rent_median"] == 400_000
    narrower = client.get(f"{region}/price-distribution", headers=owner,
                          params=[*types, ("min_deposit", 8_500_000), ("max_area_m2", 25)])
    assert narrower.json()["data"]["distribution"]["sample_count"] == 32

    legal_prices = client.get(f"{region}/legal-dong-prices", headers=owner, params={"housing_types": "APARTMENT"})
    assert legal_prices.status_code == 200
    legal, = legal_prices.json()["data"]["items"]
    assert legal["legal_dong_id"] == "1162010100" and legal["distribution"]["sample_count"] == 36


def test_legal_dong_prices_use_the_same_trades_across_administrative_dongs(client, monkeypatch):
    owner = bearer(login(client)["tokens"])
    bora = "/api/v1/regions/1162052500/legal-dong-prices"
    cheongnim = "/api/v1/regions/1162054500/legal-dong-prices"
    shared_code = "1162010100"
    monkeypatch.setitem(region_details.ADMIN_TO_LEGAL, "1162052500", (shared_code, shared_code))
    params = {"housing_types": "APARTMENT"}
    responses = [client.get(path, headers=owner, params=params) for path in (bora, cheongnim)]
    assert all(response.status_code == 200 for response in responses)
    first, second = (response.json()["data"] for response in responses)
    assert first == second
    assert first["data_version"] == "api_design_v3-legal-price-fixtures-v1"
    legal, = first["items"]
    assert legal["legal_dong_id"] == shared_code and legal["legal_dong_name"] == "봉천동"
    distribution = legal["distribution"]
    assert distribution["sample_count"] == 36 and distribution["data_status"] == "ESTIMATED"
    assert (distribution["deposit_p25"], distribution["deposit_median"], distribution["deposit_p75"]) == (
        8_000_000, 8_000_000, 10_000_000,
    )
    assert (distribution["rent_p25"], distribution["rent_median"], distribution["rent_p75"]) == (420_000, 420_000, 500_000)
    assert (distribution["period_start"], distribution["period_end"]) == ("2026-10-01", "2026-10-31")

    combined = client.get(bora, headers=owner, params=[("housing_types", "APARTMENT"), ("housing_types", "MULTI_FAMILY")])
    assert combined.json()["data"]["items"][0]["distribution"]["sample_count"] == 44
    filtered = client.get(bora, headers=owner, params={**params, "min_deposit": 9_000_000, "max_area_m2": 30})
    assert filtered.json()["data"]["items"][0]["distribution"]["sample_count"] == 16


def test_legal_dong_prices_distinguish_unmapped_missing_and_insufficient_data(client):
    owner = bearer(login(client)["tokens"])
    bora = "/api/v1/regions/1162052500/legal-dong-prices"
    unmapped = "/api/v1/regions/1111053000/legal-dong-prices"
    response = client.get(unmapped, headers=owner)
    assert response.status_code == 200 and response.json()["data"]["items"] == []
    for housing, expected_count, expected_status in (("OFFICETEL", 0, "MISSING_DATA"),
                                                       ("MULTI_FAMILY", 8, "INSUFFICIENT_SAMPLE")):
        response = client.get(bora, headers=owner, params={"housing_types": housing})
        assert response.status_code == 200
        item, = response.json()["data"]["items"]
        assert item["legal_dong_id"] == "1162010100"
        distribution = item["distribution"]
        assert distribution["sample_count"] == expected_count and distribution["data_status"] == expected_status
        assert "deposit_median" not in distribution and "rent_median" not in distribution

    unauthorized = client.get(bora)
    assert unauthorized.status_code == 401 and unauthorized.json()["error"]["code"] == "UNAUTHENTICATED"
    wrong_kind = client.get("/api/v1/regions/1162010100/legal-dong-prices", headers=owner)
    assert wrong_kind.status_code == 404 and wrong_kind.json()["error"]["code"] == "REGION_NOT_FOUND"
    invalid_range = client.get(unmapped, headers=owner, params={"min_deposit": 10, "max_deposit": 1})
    assert invalid_range.status_code == 422 and invalid_range.json()["error"]["code"] == "INVALID_RANGE"


def test_region_detail_endpoints_distinguish_empty_incomplete_and_unavailable_data(client, monkeypatch):
    owner = bearer(login(client)["tokens"])
    bora = "/api/v1/regions/1162052500"
    sangdo = "/api/v1/regions/1159053000"
    for endpoint in ("boundary", "facilities", "price-distribution"):
        response = client.get(f"{bora}/{endpoint}")
        assert response.status_code == 401 and response.json()["error"]["code"] == "UNAUTHENTICATED"
        unknown = client.get(f"/api/v1/regions/1100000000/{endpoint}", headers=owner)
        assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "REGION_NOT_FOUND"

    multi = client.get(f"{sangdo}/boundary", headers=owner).json()["data"]["boundary"]["geometry"]
    assert multi["type"] == "MultiPolygon" and len(multi["coordinates"]) == 2
    assert all(polygon[0][0] == polygon[0][-1] for polygon in multi["coordinates"])
    for category, status in (("pharmacy", "NO_FACILITY"), ("shopping", "MISSING_DATA")):
        response = client.get(f"{bora}/facilities", headers=owner, params={"category": category})
        assert response.status_code == 200
        assert response.json()["data"]["items"] == [] and response.json()["data"]["data_status"] == status
    invalid_facility_cursor = client.get(f"{bora}/facilities", headers=owner, params={"cursor": "bad"})
    assert invalid_facility_cursor.status_code == 422
    assert invalid_facility_cursor.json()["error"]["code"] == "INVALID_INPUT"

    low = client.get(f"{sangdo}/price-distribution", headers=owner, params={"housing_types": "APARTMENT"})
    zero = client.get(f"{sangdo}/price-distribution", headers=owner,
                      params={"housing_types": "APARTMENT", "max_area_m2": 10})
    for response, count, status in ((low, 8, "INSUFFICIENT_SAMPLE"), (zero, 0, "MISSING_DATA")):
        assert response.status_code == 200
        distribution = response.json()["data"]["distribution"]
        assert distribution["sample_count"] == count and distribution["data_status"] == status
        assert "deposit_median" not in distribution and "rent_median" not in distribution
    for params in ({"min_deposit": 10, "max_deposit": 1}, {"min_area_m2": 26, "max_area_m2": 25},
                   {"max_deposit": -1}, {"min_area_m2": "NaN"}):
        invalid = client.get(f"{bora}/price-distribution", headers=owner, params=params)
        assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "INVALID_RANGE"

    monkeypatch.setattr(region_details, "BOUNDARIES", {})
    monkeypatch.setattr(region_details, "FACILITY_INVENTORY", {})
    for endpoint, code in (("boundary", "GEOMETRY_UNAVAILABLE"), ("facilities", "DATA_UNAVAILABLE")):
        unavailable = client.get(f"{bora}/{endpoint}", headers=owner)
        assert unavailable.status_code == 503 and unavailable.json()["error"]["code"] == code


def test_kakao_local_address_and_keyword_pages_use_v03_contract(client):
    owner = bearer(login(client)["tokens"])
    path = "/api/v1/locations/search"
    requests = []

    def handle(request):
        assert request.headers["Authorization"] == "KakaoAK local-test-key"
        assert request.url.host == "dapi.kakao.com"
        params = request.url.params
        requests.append((request.url.path, params["query"], params["page"]))
        if params["query"] == "테스트 시간 초과":
            raise httpx.ReadTimeout("local timeout", request=request)
        if params["query"] == "테스트 제공자 오류":
            return httpx.Response(403, json={"error": "forbidden"})
        if request.url.path.endswith("address.json"):
            assert params["analyze_type"] == "exact"
            if params["query"] == "서울 관악구 예시로 10":
                return httpx.Response(200, json={"meta": {"is_end": True}, "documents": [{
                    "address_name": "서울 관악구 예시동 10", "address_type": "ROAD_ADDR",
                    "road_address": {"address_name": "서울 관악구 예시로 10"},
                    "address": {"h_code": "1162052500"}, "x": "127.02", "y": "37.49",
                }]})
            return httpx.Response(200, json={"meta": {"is_end": True}, "documents": []})
        assert request.url.path.endswith("keyword.json")
        places = [{"place_name": "예시역", "address_name": "서울 관악구 예시동 1", "x": "127.03", "y": "37.5"},
                  {"place_name": "서울 밖 역", "address_name": "경기 예시구 1", "x": "127.0", "y": "37.4"}]
        if params["page"] == "2":
            return httpx.Response(200, json={"meta": {"is_end": True}, "documents": places[:1]})
        return httpx.Response(200, json={"meta": {"is_end": False}, "documents": places})

    with httpx.Client(transport=httpx.MockTransport(handle)) as http:
        client.app.state.kakao_local = KakaoLocalClient(http, "local-test-key")
        address = client.get(path, headers=owner, params={"q": "서울 관악구 예시로 10"}).json()["data"]["items"][0]
        assert address == {"name": "서울 관악구 예시로 10", "address": "서울 관악구 예시로 10",
                           "coordinate": {"longitude": 127.02, "latitude": 37.49}, "admin_dong_id": "1162052500"}
        first = client.get(path, headers=owner, params={"q": "예시역"}).json()["data"]
        assert [p["name"] for p in first["items"]] == ["예시역"]
        assert "admin_dong_id" not in first["items"][0]
        second = client.get(path, headers=owner, params={"q": "예시역", "cursor": first["next_cursor"]})
        assert second.status_code == 200 and "next_cursor" not in second.json()["data"]
        assert [r[0].rsplit("/", 1)[1] for r in requests] == ["address.json", "address.json", "keyword.json", "keyword.json"]
        assert requests[-1][-1] == "2"
        for q, expected in (("테스트 제공자 오류", (502, "LOCATION_UPSTREAM_ERROR")),
                            ("테스트 시간 초과", (504, "LOCATION_TIMEOUT"))):
            response = client.get(path, headers=owner, params={"q": q})
            assert (response.status_code, response.json()["error"]["code"]) == expected
