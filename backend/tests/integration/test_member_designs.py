"""Integration tests: member designs."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID
import pytest
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from backend.app.modules.designs.models import Design
from backend.tests.integration._support import (
    DESIGNS,
    ME,
    bearer,
    confirmed_snapshot,
    login,
)


def test_design_drafts_are_scoped_to_the_authenticated_member(client):
    a, b = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    response = client.post(DESIGNS, headers=a, json={"title": " 첫 독립생활 설계 "})
    assert response.status_code == 201
    first = response.json()["data"]["design"]
    assert first["title"] == "첫 독립생활 설계"
    assert first["status"] == "DRAFT" and first["version"] == 1 and first["calculation_stale"] is False
    assert all(first[field] is None for field in ("assets", "monthly_income", "income_type"))
    assert datetime.fromisoformat(first["updated_at"]).tzinfo is not None
    path = f"{DESIGNS}/{first['design_id']}"
    detail = client.get(path, headers=a)
    assert detail.status_code == 200 and detail.json()["data"] == {
        "design": first, "expenses": [], "active_revision": None,
    }
    assert client.get(DESIGNS, headers=b).json()["data"] == {"items": [], "next_cursor": None}

    response = client.post(DESIGNS, headers=b, json={
        "title": "두 번째 회원의 설계", "assets": 0, "monthly_income": 3_200_000, "income_type": "ACTUAL",
    })
    assert response.status_code == 201
    second = response.json()["data"]["design"]
    assert (second["assets"], second["monthly_income"], second["income_type"]) == (0, 3_200_000, "ACTUAL")
    assert client.get(DESIGNS, headers=a).json()["data"]["items"] == [{**first, "active_revision_id": None}]
    assert client.get(DESIGNS, headers=b).json()["data"]["items"] == [{**second, "active_revision_id": None}]
    for headers, other_id in ((a, second["design_id"]), (b, first["design_id"])):
        result = client.get(f"{DESIGNS}/{other_id}", headers=headers)
        assert result.status_code == 404 and result.json()["error"]["code"] == "DESIGN_NOT_FOUND"
    assert client.post(DESIGNS, json={"title": "미인증"}).status_code == 401
    assert client.get(DESIGNS).status_code == 401
    assert client.get(path).status_code == 401


def test_design_validation_and_cursor_pagination(client):
    headers = bearer(login(client)["tokens"])
    other = bearer(login(client, "456")["tokens"])
    invalid = client.post(DESIGNS, headers=headers, json={"title": "설계", "assets": -1})
    assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "INVALID_AMOUNT"
    for body in ({}, {"title": "  "}, {"title": "설계", "monthly_income": "3000"},
                 {"title": "설계", "user_id": "위조"}):
        assert client.post(DESIGNS, headers=headers, json=body).status_code == 422
    assert client.get(DESIGNS, headers=headers, params={"limit": 101}).status_code == 422

    created = [client.post(DESIGNS, headers=headers, json={"title": title}).json()["data"]["design"]["design_id"]
               for title in ("둘째", "첫째", "셋째")]
    latest = datetime.now(UTC)
    with client.app.state.session_factory.begin() as db:
        db.execute(update(Design).values(updated_at=latest))
        db.execute(update(Design).where(Design.design_id == UUID(created[0])).values(updated_at=latest - timedelta(days=1)))

    expected = sorted(created[1:], reverse=True) + created[:1]
    seen, cursor = [], None
    for index in range(3):
        params = {"limit": 1, **({"cursor": cursor} if cursor is not None else {})}
        response = client.get(DESIGNS, headers=headers, params=params)
        assert response.status_code == 200
        data = response.json()["data"]
        seen.append(data["items"][0]["design_id"])
        cursor = data["next_cursor"]
        if index == 0:
            assert cursor is not None
            assert client.get(DESIGNS, headers=other, params={"cursor": cursor}).status_code == 400
            assert client.get(f"{DESIGNS}/{expected[0]}", headers={"Authorization": f"Bearer {cursor}"}).status_code == 401
    assert seen == expected and cursor is None
    invalid = client.get(DESIGNS, headers=headers, params={"cursor": "invalid"})
    assert invalid.status_code == 400 and invalid.json()["error"]["code"] == "INVALID_CURSOR"


def test_design_updates_require_owner_and_current_shared_version(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    draft = client.post(DESIGNS, headers=owner, json={"title": "수정 테스트"}).json()["data"]["design"]
    path = f"{DESIGNS}/{draft['design_id']}"
    updates = (
        ("PATCH", path, {"title": "수정된 제목", "assets": 0, "monthly_income": 3_000_000}),
        ("PUT", f"{path}/expenses", {"expenses": [{"category": "FOOD", "monthly_amount": 0}]}),
        ("PUT", f"{path}/location", {"location": {"selected_dong_ids": ["1111051500"],
                                                   "destination": {"longitude": 127.03, "latitude": 37.5},
                                                   "max_commute_minutes": 45}}),
        ("PUT", f"{path}/housing-conditions", {"housing": {"max_deposit": 10_000_000,
                                                             "rent_limit_won": 600_000,
                                                             "housing_types": ["MULTI_FAMILY", "OFFICETEL", "OFFICETEL"]}}),
    )
    for version, (method, url, fields) in enumerate(updates, start=1):
        body = {**fields, "version": version}
        assert client.request(method, url, json=body).status_code == 401
        other_result = client.request(method, url, headers=other, json=body)
        assert other_result.status_code == 404 and other_result.json()["error"]["code"] == "DESIGN_NOT_FOUND"
        response = client.request(method, url, headers=owner, json=body)
        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data.get("design", data)["version"] == version + 1
        conflict = client.request(method, url, headers=owner, json=body)
        assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "VERSION_CONFLICT"

    detail = client.get(path, headers=owner).json()["data"]
    assert detail["design"]["title"] == "수정된 제목"
    assert detail["design"]["calculation_stale"] is True and detail["design"]["version"] == 5
    assert detail["expenses"] == [{"category": "FOOD", "monthly_amount": 0}]
    assert detail["location"] == updates[2][2]["location"]
    assert detail["housing"] == {"min_deposit": 0, "max_deposit": 10_000_000,
                                  "rent_limit_won": 600_000,
                                  "housing_types": ["MULTI_FAMILY", "OFFICETEL"]}

    cleared = client.put(f"{path}/expenses", headers=owner, json={"version": 5, "expenses": []})
    assert cleared.json()["data"] == {"version": 6, "expenses": [], "total_won": 0}
    repeated = client.put(f"{path}/expenses", headers=owner, json={"version": 6, "expenses": []})
    assert repeated.json()["data"] == {"version": 6, "expenses": [], "total_won": 0}
    patched = client.patch(path, headers=owner, json={"version": 6, "assets": None})
    assert patched.json()["data"]["design"]["assets"] is None
    assert patched.json()["data"]["design"]["monthly_income"] == 3_000_000
    replaced = client.put(f"{path}/location", headers=owner, json={"version": 7, "location": {}})
    assert replaced.json()["data"] == {"location": {"selected_dong_ids": []}, "version": 8}
    assert client.get(path, headers=owner).json()["data"]["location"] == {"selected_dong_ids": []}


def test_design_update_validation_does_not_change_the_draft(client):
    headers = bearer(login(client)["tokens"])
    design = client.post(DESIGNS, headers=headers, json={"title": "검증 테스트"}).json()["data"]["design"]
    path = f"{DESIGNS}/{design['design_id']}"
    cases = [
        ("PATCH", "", {"assets": -1}, "INVALID_AMOUNT"),
        ("PATCH", "", {"emergency_reserve_won": -1}, "INVALID_AMOUNT"),
        ("PATCH", "", {"title": None}, "INVALID_INPUT"),
        ("PUT", "/expenses", {"expenses": [
            {"category": "FOOD", "monthly_amount": 1}, {"category": "FOOD", "monthly_amount": 2},
        ]}, "DUPLICATE_EXPENSE"),
        ("PUT", "/expenses", {"expenses": [
            {"category": "FOOD", "monthly_amount": 9_223_372_036_854_775_807},
            {"category": "TRANSPORT", "monthly_amount": 1},
        ]}, "INVALID_INPUT"),
        ("PUT", "/location", {"location": {"selected_dong_ids": ["1199999999"]}}, "INVALID_LOCATION"),
        ("PUT", "/location", {"location": {"destination": {"longitude": 127, "latitude": 100}}}, "INVALID_LOCATION"),
        ("PUT", "/location", {"location": {"max_commute_minutes": 181}}, "INVALID_LOCATION"),
        ("PUT", "/housing-conditions", {"housing": {"housing_types": ["APARTMENT"], "min_deposit": 2,
                                                     "max_deposit": 1, "rent_limit_won": 600_000}}, "INVALID_HOUSING_RANGE"),
        ("PUT", "/housing-conditions", {"housing": {"housing_types": ["APARTMENT"], "max_deposit": 1,
                                                     "rent_limit_won": 600_000,
                                                     "min_area_m2": 40, "max_area_m2": 30}}, "INVALID_HOUSING_RANGE"),
        ("PUT", "/housing-conditions", {"housing": {"housing_types": [], "max_deposit": 1,
                                                     "rent_limit_won": 600_000}}, "INVALID_INPUT"),
    ]
    for method, suffix, fields, code in cases:
        response = client.request(method, path + suffix, headers=headers, json={**fields, "version": 1})
        assert response.status_code == 422 and response.json()["error"]["code"] == code
    assert client.patch(path, headers=headers, json={"title": "버전 누락"}).status_code == 422
    assert client.get(path, headers=headers).json()["data"] == {
        "design": design, "expenses": [], "active_revision": None,
    }


def test_housing_draft_allows_missing_rent_limit(client):
    headers = bearer(login(client)["tokens"])

    # 독립생활 설계 생성
    created = client.post(
        DESIGNS,
        headers=headers,
        json={"title": "주거 조건 초안"},
    )

    assert created.status_code == 201

    design = created.json()["data"]["design"]
    version = design["version"]
    path = f"{DESIGNS}/{design['design_id']}"
    housing_path = f"{path}/housing-conditions"

    draft_housing = {
        "min_deposit": 0,
        "max_deposit": 10_000_000,
        "housing_types": ["MULTI_FAMILY"],
    }

    # 희망 월세 없이 초안 저장
    response = client.put(
        housing_path,
        headers=headers,
        json={
            "version": version,
            "housing": draft_housing,
        },
    )

    assert response.status_code == 200
    version += 1

    assert response.json()["data"] == {
        "version": version,
        "housing": draft_housing,
    }

    # 저장된 주거 조건 조회
    response = client.get(path, headers=headers)

    assert response.status_code == 200
    assert response.json()["data"]["housing"] == draft_housing

    # 명시적 null 입력은 미입력과 동일하게 처리
    response = client.put(
        housing_path,
        headers=headers,
        json={
            "version": version,
            "housing": {
                **draft_housing,
                "rent_limit_won": None,
            },
        },
    )

    assert response.status_code == 200
    assert response.json()["data"]["version"] == version

    # 잘못된 월세 입력 차단
    for invalid_rent in (-1, "600000", True):
        response = client.put(
            housing_path,
            headers=headers,
            json={
                "version": version,
                "housing": {
                    **draft_housing,
                    "rent_limit_won": invalid_rent,
                },
            },
        )

        assert response.status_code == 422
        assert response.json()["error"]["code"] == "INVALID_INPUT"

    # 실제 0원과 미입력 상태 구분
    confirmed_housing = {
        **draft_housing,
        "rent_limit_won": 0,
    }

    response = client.put(
        housing_path,
        headers=headers,
        json={
            "version": version,
            "housing": confirmed_housing,
        },
    )

    assert response.status_code == 200
    version += 1

    assert response.json()["data"] == {
        "version": version,
        "housing": confirmed_housing,
    }

    # 희망 월세 확정 후 조회
    response = client.get(path, headers=headers)

    assert response.status_code == 200
    assert response.json()["data"]["housing"] == confirmed_housing

    # 희망 월세를 다시 미입력 상태로 변경
    response = client.put(
        housing_path,
        headers=headers,
        json={
            "version": version,
            "housing": {
                **draft_housing,
                "rent_limit_won": None,
            },
        },
    )

    assert response.status_code == 200
    assert response.json()["data"]["version"] == version + 1
    assert response.json()["data"]["housing"] == draft_housing


def test_design_update_checks_owner_and_version_before_business_validation(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    draft = client.post(DESIGNS, headers=owner, json={"title": "검증 순서"}).json()["data"]["design"]
    path = f"{DESIGNS}/{draft['design_id']}"
    changed = client.patch(path, headers=owner, json={"version": 1, "title": "버전 증가"})
    assert changed.status_code == 200 and changed.json()["data"]["design"]["version"] == 2

    invalid_updates = (
        ("expenses", {"expenses": [
            {"category": "FOOD", "monthly_amount": 1}, {"category": "FOOD", "monthly_amount": 2},
        ]}, "DUPLICATE_EXPENSE"),
        ("location", {"location": {"max_commute_minutes": 181}}, "INVALID_LOCATION"),
        ("housing-conditions", {"housing": {
            "min_deposit": 2, "max_deposit": 1, "rent_limit_won": 600_000, "housing_types": ["APARTMENT"],
        }}, "INVALID_HOUSING_RANGE"),
    )
    for endpoint, fields, error_code in invalid_updates:
        url = f"{path}/{endpoint}"
        hidden = client.put(url, headers=other, json={"version": 1, **fields})
        assert hidden.status_code == 404 and hidden.json()["error"]["code"] == "DESIGN_NOT_FOUND"
        stale = client.put(url, headers=owner, json={"version": 1, **fields})
        assert stale.status_code == 409 and stale.json()["error"]["code"] == "VERSION_CONFLICT"
        invalid = client.put(url, headers=owner, json={"version": 2, **fields})
        assert invalid.status_code == 422 and invalid.json()["error"]["code"] == error_code

    stored = client.get(path, headers=owner)
    assert stored.json()["data"] == {"design": changed.json()["data"]["design"], "expenses": [], "active_revision": None}


def test_profile_defaults_are_copied_to_the_draft_once(client):
    headers = bearer(login(client)["tokens"])
    response = client.patch(ME, headers=headers, json={
        "age_band": "35_PLUS", "age_band_detail": "35_39", "household_size": 2, "employment_type": "EMPLOYED",
    })
    assert response.status_code == 200
    assert response.json()["data"]["user"]["age_band"] == "35_PLUS"
    assert client.patch(ME, headers=headers, json={"household_size": 0}).status_code == 422
    assert client.patch(ME, headers=headers, json={"age_band": "25_29", "age_band_detail": "40_PLUS"}).status_code == 422

    defaults = {"age_band": "35_PLUS", "age_band_detail": "35_39", "household_size": 2, "employment_type": "EMPLOYED"}
    draft = client.post(DESIGNS, headers=headers, json={"title": "프로필 기본값"}).json()["data"]["design"]
    assert draft["profile"] == defaults
    override = client.post(DESIGNS, headers=headers, json={"title": "직접 입력", "profile": {"age_band_detail": "UNDER_20"}})
    assert override.status_code == 201
    assert override.json()["data"]["design"]["profile"]["age_band_detail"] == "UNDER_20"
    assert override.json()["data"]["design"]["profile"]["age_band"] is None
    cleared = client.patch(ME, headers=headers, json={"age_band_detail": None, "employment_type": None})
    user = cleared.json()["data"]["user"]
    assert (user["age_band"], user["age_band_detail"], user["household_size"], user["employment_type"]) == (
        "35_PLUS", None, 2, None,
    )
    path = f"{DESIGNS}/{draft['design_id']}"
    assert client.get(path, headers=headers).json()["data"]["design"]["profile"] == defaults

    saved = client.patch(path, headers=headers, json={
        "version": 1, "profile": {"household_size": 1}, "emergency_reserve_won": 0, "savings_goal_won": 230_000,
    })
    assert saved.status_code == 200
    data = saved.json()["data"]["design"]
    assert data["profile"] == {**defaults, "household_size": 1}
    assert (data["emergency_reserve_won"], data["savings_goal_won"], data["version"]) == (0, 230_000, 2)
    removed = client.patch(path, headers=headers, json={"version": 2, "profile": None, "savings_goal_won": None})
    data = removed.json()["data"]["design"]
    assert (data["profile"], data["emergency_reserve_won"], data["savings_goal_won"]) == (None, 0, None)
    assert client.get(path, headers=headers).json()["data"]["design"] == data


def test_expense_total_and_typed_location_selections_round_trip(client):
    headers = bearer(login(client)["tokens"])
    design_id = client.post(DESIGNS, headers=headers, json={"title": "지역·지출"}).json()["data"]["design"]["design_id"]
    path = f"{DESIGNS}/{design_id}"
    expenses = [{"category": "FOOD", "monthly_amount": 350_000}, {"category": "TRANSPORT", "monthly_amount": 80_000}]
    saved = client.put(f"{path}/expenses", headers=headers, json={"version": 1, "expenses": expenses})
    assert saved.status_code == 200 and saved.json()["data"]["total_won"] == 430_000

    selections = [
        {"region_level": "SIGUNGU", "region_code": "11620"},
        {"region_level": "ADMIN_DONG", "region_code": "1111051500"},
        {"region_level": "LEGAL_DONG", "region_code": "1111010100"},
    ]
    for selection in ({"region_level": "ADMIN_DONG", "region_code": "1111010100"},
                      {"region_level": "LEGAL_DONG", "region_code": "1111051500"},
                      {"region_level": "SIGUNGU", "region_code": "41110"}):
        rejected = client.put(f"{path}/location", headers=headers, json={
            "version": 2, "location": {"region_selections": [selection]},
        })
        assert rejected.status_code == 422 and rejected.json()["error"]["code"] == "INVALID_LOCATION"
    response = client.put(f"{path}/location", headers=headers, json={
        "version": 2, "location": {"region_selections": [*selections, selections[0]]},
    })
    assert response.status_code == 200
    expected = {"selected_dong_ids": [], "region_selections": selections}
    assert response.json()["data"]["location"] == expected
    assert client.get(path, headers=headers).json()["data"]["location"] == expected


def test_active_revision_is_owned_and_draft_edits_do_not_change_snapshot(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    own_id, other_id = (UUID(client.post(DESIGNS, headers=headers, json={"title": "확정본 테스트"})
                             .json()["data"]["design"]["design_id"]) for headers in (owner, other))
    sessions = client.app.state.session_factory
    with sessions.begin() as db:
        revision_id = confirmed_snapshot(db, own_id).revision_id
    with pytest.raises(IntegrityError), sessions.begin() as db:
        db.get(Design, other_id).active_revision_id = revision_id

    path = f"{DESIGNS}/{own_id}"
    snapshot = client.get(path, headers=owner).json()["data"]["active_revision"]
    assert snapshot["revision_id"] == str(revision_id)
    assert snapshot["calculation"]["data_status"] == "ESTIMATED"
    assert client.get(DESIGNS, headers=owner).json()["data"]["items"][0]["active_revision_id"] == str(revision_id)
    assert client.get(DESIGNS, headers=other).json()["data"]["items"][0]["active_revision_id"] is None
    assert client.get(path, headers=other).status_code == 404
    assert client.patch(path, headers=owner, json={"version": 1, "assets": 2_000_000}).status_code == 200
    data = client.get(path, headers=owner).json()["data"]
    assert data["design"]["assets"] == 2_000_000 and data["active_revision"] == snapshot


def test_expense_guides_require_member_and_read_versioned_reference_data(client):
    settings = client.app.state.settings
    headers = bearer(login(client, "42415")["tokens"])
    path = "/api/v1/expense-guides"
    assert client.get(path).status_code == 401
    assert client.get(path, headers=headers).status_code == 503
    client.app.state.settings = replace(settings, expense_guide_catalog=json.dumps({
        "data_version": "test-reference",
        "items": [
            {"age_band": "19-24", "household_size": 1, "category": "FOOD", "data_status": "AVAILABLE",
             "source": "test", "as_of": "2026-12-29", "monthly_amount_won": 220000},
            {"age_band": "19-24", "household_size": 1, "category": "TRANSPORT",
             "data_status": "INSUFFICIENT_SAMPLE", "source": "test", "as_of": "2026-12-29"},
            {"age_band": "30-34", "household_size": 2, "category": "FOOD", "data_status": "AVAILABLE",
             "source": "test", "as_of": "2026-12-29", "monthly_amount_won": 420000},
        ],
    }))
    result = client.get(path, params={"age_band": "19-24", "household_size": 1}, headers=headers)
    assert result.status_code == 200, result.text
    assert result.json()["data"]["data_version"] == "test-reference"
    items = result.json()["data"]["items"]
    assert [(item["category"], item["monthly_amount_won"]) for item in items] == [("FOOD", 220000), ("TRANSPORT", None)]
    assert items[1]["data_status"] == "INSUFFICIENT_SAMPLE"
    assert client.get(path, params={"household_size": 0}, headers=headers).status_code == 422
