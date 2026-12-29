"""Integration tests: member budget."""

from uuid import UUID, uuid4
import pytest
from backend.app.modules.designs.models import DesignCalculation
from backend.tests.integration._support import (
    DESIGNS,
    IntegrationBudgetLimitProvider,
    bearer,
    create_confirmation_draft,
    login,
)


def test_missing_expenses_checks_saved_zeroes_and_does_not_mutate_design(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    design_id = client.post(DESIGNS, headers=owner, json={"title": "누락 검사 테스트"}).json()["data"]["design"]["design_id"]
    path = f"{DESIGNS}/{design_id}"
    check = f"{path}/missing-expenses/check"
    assert client.post(check).status_code == 401
    forbidden = client.post(check, headers=other)
    assert forbidden.status_code == 404 and forbidden.json()["error"]["code"] == "DESIGN_NOT_FOUND"
    stored = [{"category": code, "monthly_amount": 0} for code in ("FOOD", "TRANSPORT")]
    assert client.put(f"{path}/expenses", headers=owner, json={"version": 1, "expenses": stored}).status_code == 200
    response = client.post(check, headers=owner)
    assert response.status_code == 200
    assert response.json()["data"] == {"missing_categories": ["TELECOM"], "guides": [], "is_complete": False}
    stored.append({"category": "TELECOM", "monthly_amount": 0})
    assert client.put(f"{path}/expenses", headers=owner, json={"version": 2, "expenses": stored}).status_code == 200
    before = client.get(path, headers=owner).json()["data"]
    assert client.post(check, headers=owner).json()["data"] == {
        "missing_categories": [], "guides": [], "is_complete": True,
    }
    assert client.get(path, headers=owner).json()["data"] == before


def test_calculate_v21_budget_and_save_snapshot_for_current_version(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    design_id = client.post(DESIGNS, headers=owner, json={"title": "독립설계 계산 테스트"}).json()["data"]["design"]["design_id"]
    path = f"{DESIGNS}/{design_id}"
    url = f"{path}/calculate"
    incomplete = client.post(url, headers=owner, json={"version": 1})
    assert incomplete.status_code == 422 and incomplete.json()["error"]["code"] == "INCOMPLETE_DESIGN"
    assert client.post(url, headers=other, json={"version": 1}).json()["error"]["code"] == "DESIGN_NOT_FOUND"

    assert client.patch(path, headers=owner, json={
        "version": 1, "assets": 10_000_000, "monthly_income": 2_500_000, "income_type": "ACTUAL",
        "emergency_reserve_won": 1_000_000, "savings_goal_won": 500_000,
    }).status_code == 200
    expenses = [{"category": key, "monthly_amount": amount} for key, amount in {
        "FOOD": 650_000, "TRANSPORT": 100_000, "TELECOM": 50_000, "INSURANCE": 100_000,
        "UTILITIES": 100_000, "MANAGEMENT_FEE": 300_000, "LOAN_REPAYMENT": 0,
    }.items()]
    assert client.put(f"{path}/expenses", headers=owner, json={"version": 2, "expenses": expenses}).status_code == 200
    assert client.put(f"{path}/housing-conditions", headers=owner, json={
        "version": 3, "housing": {"max_deposit": 10_000_000, "rent_limit_won": 400_000, "housing_types": ["APARTMENT"]},
    }).status_code == 200
    stale = client.post(url, headers=owner, json={"version": 3})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "VERSION_CONFLICT"
    no_pair = client.post(url, headers=owner, json={"version": 4, "target_deposit_won": 2_000_000})
    assert no_pair.status_code == 422 and no_pair.json()["error"]["code"] == "INVALID_INPUT"
    calculated = client.post(url, headers=owner, json={"version": 4, "other_initial_cost_won": 300_000})
    assert calculated.status_code == 200, calculated.text
    budget = calculated.json()["data"]["calculation"]
    assert budget["available_monthly_rent"] == 700_000
    assert budget["brokerage_fee"] == 200_000 and budget["initial_cost"] == 10_500_000
    assert budget["shortfall_won"] == 1_500_000 and budget["preparation_months"] is None
    assert budget["data_status"] == "ESTIMATED"
    assert client.get(path, headers=owner).json()["data"]["design"]["calculation_stale"] is False
    result = client.post(url, headers=owner, json={
        "version": 4, "other_initial_cost_won": 300_000, "pre_move_monthly_savings_won": 550_000,
    })
    assert result.json()["data"]["calculation"]["preparation_months"] == 3
    with client.app.state.session_factory() as db:
        snapshot = db.get(DesignCalculation, (UUID(design_id), 4))
        assert snapshot.input["pre_move_monthly_savings_won"] == 550_000
        assert snapshot.calculation == result.json()["data"]["calculation"]
    actual = client.post(url, headers=owner, json={
        "version": 4, "target_deposit_won": 5_000_000, "target_monthly_rent_won": 400_000,
    })
    assert actual.status_code == 200
    actual_budget = actual.json()["data"]["calculation"]
    assert actual_budget["initial_cost"] == 5_165_000
    assert actual_budget["shortfall_won"] == 0 and actual_budget["preparation_months"] is None
    assert client.patch(path, headers=owner, json={"version": 4, "assets": 9_000_000}).status_code == 200
    assert client.get(path, headers=owner).json()["data"]["design"]["calculation_stale"] is True
    assert client.post(url, headers=owner, json={"version": 4}).status_code == 409
    partial_expenses = [{"category": "FOOD", "monthly_amount": 650_000}, {"category": "UTILITIES", "monthly_amount": 0}]
    saved = client.put(f"{path}/expenses", headers=owner, json={"version": 5, "expenses": partial_expenses})
    assert saved.status_code == 200 and saved.json()["data"]["version"] == 6
    partial = client.post(url, headers=owner, json={"version": 6, "other_initial_cost_won": 300_000})
    assert partial.status_code == 200
    budget = partial.json()["data"]["calculation"]
    assert budget["available_monthly_rent"] == 1_350_000
    assert budget["data_status"] == "ESTIMATED"
    warnings = "\n".join(budget["warnings"])
    assert "대출 월 납부액을 입력하지 않아 이번 계산에서 0원으로 가정" in warnings
    assert all(label in warnings for label in ("교통비", "통신비", "보험료", "관리비"))
    assert "공과금" not in warnings
    assert client.get(path, headers=owner).json()["data"]["expenses"] == partial_expenses
    with client.app.state.session_factory() as db:
        assert db.get(DesignCalculation, (UUID(design_id), 6)).input["expenses"] == partial_expenses

    with_loan = [*partial_expenses, {"category": "LOAN_REPAYMENT", "monthly_amount": 100_000}]
    assert client.put(f"{path}/expenses", headers=owner, json={"version": 6, "expenses": with_loan}).status_code == 200
    actual_loan = client.post(url, headers=owner, json={"version": 7}).json()["data"]["calculation"]
    assert actual_loan["available_monthly_rent"] == 1_250_000
    assert all("대출 월 납부액" not in warning for warning in actual_loan["warnings"])


def test_confirm_rejects_superseded_calculation_and_retry_keeps_same_revision(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    path, version = create_confirmation_draft(client, owner)
    revisions = f"{path}/revisions"
    calculate = f"{path}/calculate"
    assert client.get(revisions, headers=owner).json()["data"] == {"items": [], "next_cursor": None}
    missing = client.post(revisions, headers=owner, json={"version": version, "calculation_id": str(uuid4())})
    assert missing.status_code == 422 and missing.json()["error"]["code"] == "INCOMPLETE_DESIGN"
    first = client.post(calculate, headers=owner, json={"version": version}).json()["data"]
    assert client.post(calculate, headers=owner, json={"version": version}).json()["data"] == first
    latest = client.post(calculate, headers=owner, json={
        "version": version, "pre_move_monthly_savings_won": 550_000,
    }).json()["data"]
    assert latest["calculation_id"] != first["calculation_id"]

    stale = client.post(revisions, headers=owner, json={"version": version, "calculation_id": first["calculation_id"]})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "VERSION_CONFLICT"
    body = {"version": version, "calculation_id": latest["calculation_id"],
            "budget_overrun_confirmed": True}
    assert client.post(revisions, headers=other, json=body).status_code == 404
    assert client.get(revisions, headers=other).status_code == 404
    saved = client.post(revisions, headers=owner, json=body)
    assert saved.status_code == 201, saved.text
    revision = saved.json()["data"]["revision"]
    assert revision["revision_no"] == 1
    assert revision["calculation"] == latest["calculation"]
    assert revision["input"]["pre_move_monthly_savings_won"] == 550_000
    assert "weights" not in revision["input"] and "weight_id" not in revision
    assert client.post(revisions, headers=owner, json=body).json()["data"]["revision"] == revision
    assert client.get(revisions, headers=owner).json()["data"] == {"items": [revision], "next_cursor": None}
    detail = client.get(path, headers=owner).json()["data"]
    assert detail["design"]["status"] == "CONFIRMED" and detail["active_revision"] == revision
    assert any(item["active_revision_id"] == revision["revision_id"]
               for item in client.get(DESIGNS, headers=owner).json()["data"]["items"])
    repeated = client.post(calculate, headers=owner, json={
        "version": version, "pre_move_monthly_savings_won": 550_000,
    })
    assert repeated.json()["data"]["calculation_id"] == latest["calculation_id"]

    # A later confirmation keeps the original result and does not revive it when the old request is retried.
    assert client.patch(path, headers=owner, json={"version": version, "assets": 11_000_000}).status_code == 200
    newer = client.post(calculate, headers=owner, json={"version": version + 1}).json()["data"]
    saved = client.post(revisions, headers=owner, json={"version": version + 1, "calculation_id": newer["calculation_id"],
                                                                       "budget_overrun_confirmed": True})
    assert saved.status_code == 201
    next_revision = saved.json()["data"]["revision"]
    assert next_revision["revision_no"] == 2
    assert client.post(revisions, headers=owner, json=body).json()["data"]["revision"] == revision
    page = client.get(revisions, headers=owner, params={"limit": 1}).json()["data"]
    assert page["items"] == [next_revision] and page["next_cursor"]
    assert client.get(revisions, headers=owner, params={"cursor": page["next_cursor"]}).json()["data"] == {
        "items": [revision], "next_cursor": None,
    }
    assert client.get(path, headers=owner).json()["data"]["active_revision"] == next_revision
    another = client.post(DESIGNS, headers=owner, json={"title": "다른 설계"}).json()["data"]["design"]["design_id"]
    invalid = client.get(f"{DESIGNS}/{another}/revisions", headers=owner, params={"cursor": page["next_cursor"]})
    assert invalid.status_code == 400 and invalid.json()["error"]["code"] == "INVALID_CURSOR"


def test_confirm_requires_basic_expenses_even_when_calculation_can_estimate(client):
    headers = bearer(login(client)["tokens"])
    path, version = create_confirmation_draft(client, headers, missing_telecom=True)
    calculated = client.post(f"{path}/calculate", headers=headers, json={"version": version})
    assert calculated.status_code == 200
    rejected = client.post(f"{path}/revisions", headers=headers, json={
        "version": version, "calculation_id": calculated.json()["data"]["calculation_id"],
    })
    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "INCOMPLETE_DESIGN"
    assert "expenses.TELECOM" in rejected.json()["error"]["message"]
    assert client.get(f"{path}/revisions", headers=headers).json()["data"]["items"] == []
    assert client.patch(path, headers=headers, json={"version": version, "emergency_reserve_won": None}).status_code == 200
    recalculated = client.post(
        f"{path}/calculate", headers=headers, json={"version": version + 1},
    )
    assert recalculated.status_code == 200, recalculated.text
    rejected = client.post(f"{path}/revisions", headers=headers, json={
        "version": version + 1,
        "calculation_id": recalculated.json()["data"]["calculation_id"],
    })
    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "INCOMPLETE_DESIGN"
    message = rejected.json()["error"]["message"]
    assert "expenses.TELECOM" in message
    assert "emergency_reserve_won" not in message
    assert client.get(f"{path}/revisions", headers=headers).json()["data"]["items"] == []


@pytest.mark.parametrize(
    "monthly_expenses_won",
    [0, 1_400_000],
)
def test_direct_monthly_expenses(
    client,
    monthly_expenses_won,
):
    headers = bearer(login(client)["tokens"])

    path, version = create_confirmation_draft(
        client, headers
    )

    # 생활비 합계 직접 저장
    response = client.put(
        f"{path}/expenses",
        headers=headers,
        json={
            "version": version,
            "monthly_expenses_won": monthly_expenses_won,
        },
    )

    assert response.status_code == 200

    version += 1
    saved = response.json()["data"]

    assert saved["version"] == version
    assert saved["total_won"] == monthly_expenses_won
    assert saved["monthly_expenses_won"] == monthly_expenses_won
    assert saved["expenses"] == []

    # 상세 조회 검증
    detail = client.get(
        path, headers=headers
    ).json()["data"]

    assert detail["monthly_expenses_won"] == monthly_expenses_won
    assert detail["expenses"] == []

    # 세부 지출 누락 검사
    response = client.post(
        f"{path}/missing-expenses/check",
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["data"]["is_complete"] is True

    # 동일 입력 재저장 시 버전 유지
    response = client.put(
        f"{path}/expenses",
        headers=headers,
        json={
            "version": version,
            "monthly_expenses_won": monthly_expenses_won,
        },
    )

    assert response.status_code == 200
    assert response.json()["data"]["version"] == version

    # 기존 예산 계산 로직과 연동 검증
    response = client.post(
        f"{path}/calculate",
        headers=headers,
        json={"version": version},
    )

    assert response.status_code == 200, response.text

    budget = response.json()["data"]["calculation"]

    assert budget["available_monthly_rent"] == (
        2_500_000 - monthly_expenses_won
    )


def test_direct_monthly_expenses_invalid_input(client):
    headers = bearer(login(client)["tokens"])

    created = client.post(
        DESIGNS,
        headers=headers,
        json={"title": "생활비 입력 검증"},
    )

    assert created.status_code == 201

    design = created.json()["data"]["design"]
    path = f"{DESIGNS}/{design['design_id']}"

    invalid_cases = [
        {},
        {"monthly_expenses_won": None},
        {"monthly_expenses_won": -1},
        {"monthly_expenses_won": True},
        {"monthly_expenses_won": "1000000"},
        {
            "monthly_expenses_won": 1_000_000,
            "expenses": [
                {
                    "category": "FOOD",
                    "monthly_amount": 400_000,
                }
            ],
        },
    ]

    for fields in invalid_cases:
        response = client.put(
            f"{path}/expenses",
            headers=headers,
            json={
                "version": design["version"],
                **fields,
            },
        )

        assert response.status_code == 422
        assert response.json()["error"]["code"] == "INVALID_INPUT"

    # 실패한 요청으로 기존 설계가 변경되지 않아야 한다.
    detail = client.get(
        path, headers=headers
    ).json()["data"]

    assert detail["design"]["version"] == design["version"]
    assert detail["expenses"] == []
    assert "monthly_expenses_won" not in detail


def test_calculate_budget_limits_without_housing(
    client, monkeypatch
):
    monkeypatch.setattr(
        client.app.state,
        "budget_limit_provider",
        IntegrationBudgetLimitProvider(),
        raising=False,
    )

    headers = bearer(login(client)["tokens"])

    created = client.post(
        DESIGNS,
        headers=headers,
        json={
            "title": "상한 계산 테스트",
            "monthly_income": 3_000_000,
        },
    )

    assert created.status_code == 201

    design = created.json()["data"]["design"]
    design_id = design["design_id"]
    path = f"{DESIGNS}/{design_id}"

    updated = client.patch(
        path,
        headers=headers,
        json={
            "version": 1,
            "savings_goal_won": 600_000,
        },
    )

    assert updated.status_code == 200

    saved = client.put(
        f"{path}/expenses",
        headers=headers,
        json={
            "version": 2,
            "monthly_expenses_won": 1_400_000,
        },
    )

    assert saved.status_code == 200

    body = {
        "version": 3,
        "mode": "LIMITS",
    }

    response = client.post(
        f"{path}/calculate",
        headers=headers,
        json=body,
    )

    assert response.status_code == 200, response.text

    data = response.json()["data"]
    calculation = data["calculation"]

    assert data["mode"] == "LIMITS"
    assert data["formula_version"] == "2.6"

    assert calculation["calculated_rent_limit_won"] == 1_000_000
    assert calculation["calculated_deposit_limit_won"] is None

    # DB 스냅샷 저장 검증
    with client.app.state.session_factory() as db:
        snapshot = db.get(
            DesignCalculation,
            (UUID(design_id), 3),
        )

        assert snapshot is not None
        assert snapshot.input["mode"] == "LIMITS"
        assert snapshot.calculation == calculation

    # 동일 입력 재요청 시 계산 ID 유지
    repeated = client.post(
        f"{path}/calculate",
        headers=headers,
        json=body,
    )

    assert repeated.status_code == 200

    assert (
        repeated.json()["data"]["calculation_id"]
        == data["calculation_id"]
    )

    # 상한 계산만으로 설계 확정할 수 없다.
    confirmation = client.post(
        f"{path}/revisions",
        headers=headers,
        json={
            "version": 3,
            "calculation_id": data["calculation_id"],
        },
    )

    assert confirmation.status_code == 422

    assert (
        confirmation.json()["error"]["code"]
        == "INCOMPLETE_DESIGN"
    )

    # 이전 설계 버전 사용 차단
    stale = client.post(
        f"{path}/calculate",
        headers=headers,
        json={
            "version": 2,
            "mode": "LIMITS",
        },
    )

    assert stale.status_code == 409


def test_budget_limit_provider_unavailable(
    client, monkeypatch
):
    monkeypatch.setattr(
        client.app.state,
        "budget_limit_provider",
        None,
        raising=False,
    )

    headers = bearer(login(client)["tokens"])

    created = client.post(
        DESIGNS,
        headers=headers,
        json={
            "title": "모델 서비스 연결 실패",
            "monthly_income": 3_000_000,
        },
    )

    assert created.status_code == 201

    design = created.json()["data"]["design"]

    response = client.post(
        f"{DESIGNS}/{design['design_id']}/calculate",
        headers=headers,
        json={
            "version": design["version"],
            "mode": "LIMITS",
        },
    )

    assert response.status_code == 503

    assert (
        response.json()["error"]["code"]
        == "BUDGET_PROVIDER_UNAVAILABLE"
    )

    with client.app.state.session_factory() as db:
        snapshot = db.get(
            DesignCalculation,
            (
                UUID(design["design_id"]),
                design["version"],
            ),
        )

        assert snapshot is None


@pytest.mark.parametrize(
    "assets, reserve",
    [
        (None, 0),
        (10_000_000, None),
        (None, None),
        (0, 0),
    ],
)
def test_final_budget_optional_assets(
    client,
    assets,
    reserve,
):
    headers = bearer(login(client)["tokens"])

    path, version = create_confirmation_draft(
        client, headers
    )

    updated = client.patch(
        path,
        headers=headers,
        json={
            "version": version,
            "assets": assets,
            "emergency_reserve_won": reserve,
        },
    )

    assert updated.status_code == 200
    version = updated.json()["data"]["design"]["version"]

    response = client.post(
        f"{path}/calculate",
        headers=headers,
        json={
            "version": version,
            "mode": "FINAL",
        },
    )

    assert response.status_code == 200, response.text

    budget = response.json()["data"]["calculation"]

    assert budget["available_monthly_rent"] == 2_500_000
    assert budget["target_deposit_won"] == 12_000_000
    assert budget["target_monthly_rent_won"] == 400_000

    assert budget["monthly_balance_before_rent_won"] == 2_500_000
    assert budget["monthly_balance_after_rent_won"] == 2_100_000

    assert budget["brokerage_fee"] == 208_000
    assert budget["initial_cost"] == 12_208_000

    if assets is None or reserve is None:
        assert budget["max_deposit"] is None
        assert budget["shortfall_won"] is None
        assert budget["preparation_months"] is None

    else:
        assert budget["max_deposit"] == 0
        assert budget["shortfall_won"] == 12_208_000


def test_final_budget_recalculate_after_rent_change(client):
    headers = bearer(login(client)["tokens"])

    path, version = create_confirmation_draft(
        client, headers
    )

    calculate_url = f"{path}/calculate"

    first = client.post(
        calculate_url,
        headers=headers,
        json={"version": version},
    )

    assert first.status_code == 200

    first_data = first.json()["data"]

    # 희망 월세 변경
    updated = client.put(
        f"{path}/housing-conditions",
        headers=headers,
        json={
            "version": version,
            "housing": {
                "housing_types": ["APARTMENT"],
                "max_deposit": 12_000_000,
                "rent_limit_won": 600_000,
            },
        },
    )

    assert updated.status_code == 200

    new_version = updated.json()["data"]["version"]
    assert new_version == version + 1

    detail = client.get(
        path, headers=headers
    ).json()["data"]

    assert detail["design"]["calculation_stale"] is True

    # 변경 이전 버전으로 계산하는 요청은 거부
    stale = client.post(
        calculate_url,
        headers=headers,
        json={"version": version},
    )

    assert stale.status_code == 409

    # 최신 버전으로 재계산
    second = client.post(
        calculate_url,
        headers=headers,
        json={
            "version": new_version,
            "mode": "FINAL",
        },
    )

    assert second.status_code == 200

    second_data = second.json()["data"]
    budget = second_data["calculation"]

    assert (
        second_data["calculation_id"]
        != first_data["calculation_id"]
    )

    assert budget["target_monthly_rent_won"] == 600_000

    # 희망 월세만 변경되었으므로 가용 월세 자체는 동일하다.
    assert budget["available_monthly_rent"] == (
        first_data["calculation"]["available_monthly_rent"]
    )

    assert budget["monthly_balance_after_rent_won"] == 1_900_000
    assert budget["brokerage_fee"] == 288_000

    detail = client.get(
        path, headers=headers
    ).json()["data"]

    assert detail["design"]["calculation_stale"] is False


def test_confirm_revision_with_optional_assets(client):
    headers = bearer(login(client)["tokens"])
    path, version = create_confirmation_draft(client, headers)

    updated = client.patch(path, headers=headers, json={
        "version": version, "assets": None, "emergency_reserve_won": None,
    })
    assert updated.status_code == 200, updated.text
    version = updated.json()["data"]["design"]["version"]

    saved = client.put(f"{path}/expenses", headers=headers, json={
        "version": version, "monthly_expenses_won": 1_400_000,
    })
    assert saved.status_code == 200, saved.text
    version = saved.json()["data"]["version"]

    calculated = client.post(f"{path}/calculate", headers=headers, json={"version": version})
    assert calculated.status_code == 200, calculated.text
    data = calculated.json()["data"]
    assert data["calculation"]["max_deposit"] is None
    assert data["calculation"]["shortfall_won"] is None

    confirmed = client.post(f"{path}/revisions", headers=headers, json={
        "version": version, "calculation_id": data["calculation_id"],
    })
    assert confirmed.status_code == 201, confirmed.text
    revision = confirmed.json()["data"]["revision"]
    assert revision["input"]["assets"] is None
    assert revision["input"]["emergency_reserve_won"] is None
    assert revision["calculation"]["max_deposit"] is None

    detail = client.get(path, headers=headers).json()["data"]
    assert detail["design"]["status"] == "CONFIRMED"
    assert detail["active_revision"]["revision_id"] == revision["revision_id"]


@pytest.mark.parametrize("location, missing_field", [
    ({}, "location.destination"),
    ({"max_commute_minutes": 40}, "location.destination"),
    ({"destination": {"longitude": 127.03, "latitude": 37.5}}, "location.max_commute_minutes"),
])
def test_confirm_revision_requires_commute_conditions(client, location, missing_field):
    headers = bearer(login(client)["tokens"])
    path, version = create_confirmation_draft(client, headers, with_location=False)

    saved = client.put(f"{path}/location", headers=headers, json={
        "version": version, "location": location,
    })
    assert saved.status_code == 200, saved.text
    version = saved.json()["data"]["version"]

    calculated = client.post(f"{path}/calculate", headers=headers, json={"version": version})
    assert calculated.status_code == 200, calculated.text

    rejected = client.post(f"{path}/revisions", headers=headers, json={
        "version": version,
        "calculation_id": calculated.json()["data"]["calculation_id"],
        "budget_overrun_confirmed": True,
    })
    assert rejected.status_code == 422, rejected.text
    error = rejected.json()["error"]
    assert error["code"] == "INCOMPLETE_DESIGN"
    assert missing_field in error["message"]
    assert client.get(f"{path}/revisions", headers=headers).json()["data"]["items"] == []


def test_confirm_revision_requires_budget_overrun_ack(client):
    headers = bearer(login(client)["tokens"])
    path, version = create_confirmation_draft(client, headers)

    calculated = client.post(f"{path}/calculate", headers=headers, json={"version": version})
    assert calculated.status_code == 200, calculated.text
    body = {"version": version, "calculation_id": calculated.json()["data"]["calculation_id"]}
    url = f"{path}/revisions"

    # 초과 확인이 없거나 False이면 확정하지 않는다.
    for fields in ({}, {"budget_overrun_confirmed": False}):
        rejected = client.post(url, headers=headers, json={**body, **fields})
        assert rejected.status_code == 422, rejected.text
        assert rejected.json()["error"]["code"] == "BUDGET_CONFIRMATION_REQUIRED"

    # 문자열 또는 숫자로 전달된 확인값은 허용하지 않는다.
    for invalid_value in ("true", 1):
        invalid = client.post(url, headers=headers, json={**body, "budget_overrun_confirmed": invalid_value})
        assert invalid.status_code == 422, invalid.text
        assert invalid.json()["error"]["code"] == "INVALID_INPUT"

    assert client.get(url, headers=headers).json()["data"]["items"] == []
    confirmed = client.post(url, headers=headers, json={**body, "budget_overrun_confirmed": True})
    assert confirmed.status_code == 201, confirmed.text
    revision = confirmed.json()["data"]["revision"]
    assert revision["input"]["budget_overrun_confirmed"] is True


def test_confirm_revision_rejects_different_target_conditions(client):
    headers = bearer(login(client)["tokens"])
    path, version = create_confirmation_draft(client, headers)

    calculated = client.post(f"{path}/calculate", headers=headers, json={
        "version": version, "target_deposit_won": 5_000_000, "target_monthly_rent_won": 300_000,
    })
    assert calculated.status_code == 200, calculated.text

    rejected = client.post(f"{path}/revisions", headers=headers, json={
        "version": version,
        "calculation_id": calculated.json()["data"]["calculation_id"],
        "budget_overrun_confirmed": True,
    })
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()["error"]["code"] == "FINAL_CONDITIONS_MISMATCH"
    assert client.get(f"{path}/revisions", headers=headers).json()["data"]["items"] == []


def test_confirm_revision_with_confirmed_expense_breakdown(client):
    headers = bearer(login(client)["tokens"])
    path, version = create_confirmation_draft(client, headers, missing_telecom=True)

    calculated = client.post(f"{path}/calculate", headers=headers, json={
        "version": version, "breakdown_confirmed": True,
    })
    assert calculated.status_code == 200, calculated.text

    confirmed = client.post(f"{path}/revisions", headers=headers, json={
        "version": version,
        "calculation_id": calculated.json()["data"]["calculation_id"],
        "budget_overrun_confirmed": True,
    })
    assert confirmed.status_code == 201, confirmed.text
    assert confirmed.json()["data"]["revision"]["input"]["breakdown_confirmed"] is True
