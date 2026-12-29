"""Integration tests: member weights."""

from uuid import UUID
from sqlalchemy import select
from backend.app.modules.designs.models import RecommendationWeights
from backend.tests.integration._support import (
    LATEST_WEIGHTS,
    bearer,
    create_lifestyle_revision,
    login,
)


def test_latest_weights_without_history(client):

    owner = bearer(login(client)["tokens"])

    assert client.get(
        LATEST_WEIGHTS
    ).status_code == 401

    response = client.get(
        LATEST_WEIGHTS,
        headers=owner,
    )

    assert response.status_code == 200

    assert response.json()["data"] == {
        "status": "NO_HISTORY",
        "latest": None,
    }


def test_latest_weights_across_designs(client):

    owner = bearer(login(client)["tokens"])

    other = bearer(
        login(client, "456")["tokens"]
    )

    path1, version1, revision1 = (
        create_lifestyle_revision(client, owner)
    )

    path2, version2, revision2 = (
        create_lifestyle_revision(client, owner)
    )

    def save_weights(
        path,
        version,
        revision,
        housing,
        commute,
    ):
        body = {
            "version": version,
            "revision_id": revision,
            "weights": {
                "housing_cost_weight": housing,
                "commute_weight": commute,
                "facility_weight": 0,
            },
        }

        result = client.put(
            f"{path}/weights",
            headers=owner,
            json=body,
        )

        assert result.status_code == 200, result.text

        return result.json()["data"], body

    first, _ = save_weights(
        path1, version1, revision1, 0.5, 0.5
    )

    second, _ = save_weights(
        path1, version1, revision1, 0.6, 0.4
    )

    latest, latest_body = save_weights(
        path2, version2, revision2, 0.2, 0.8
    )

    assert second["version"] == 2
    assert latest["version"] == 1

    # 설계별 version이 아닌 실제 저장 시각을 비교한다.
    response = client.get(
        LATEST_WEIGHTS,
        headers=owner,
    )

    assert response.status_code == 200

    result = response.json()["data"]

    assert result["status"] == "AVAILABLE"

    assert result["latest"]["weight_id"] == (
        latest["weight_id"]
    )

    assert result["latest"]["revision_id"] == revision2

    assert result["latest"]["created_at"] is not None

    # 동일 요청은 새 가중치 버전을 생성하지 않는다.
    repeated = client.put(
        f"{path2}/weights",
        headers=owner,
        json=latest_body,
    )

    assert repeated.json()["data"] == latest

    # 타 회원의 가중치는 조회할 수 없다.
    foreign = client.get(
        LATEST_WEIGHTS,
        headers=other,
    )

    assert foreign.json()["data"] == {
        "status": "NO_HISTORY",
        "latest": None,
    }

    # 기존 가중치 이력을 보존한다.
    with client.app.state.session_factory() as db:

        assert db.get(
            RecommendationWeights,
            UUID(first["weight_id"]),
        ) is not None

        assert db.get(
            RecommendationWeights,
            UUID(second["weight_id"]),
        ) is not None


def test_latest_weights_legacy_unknown(client):

    owner = bearer(login(client)["tokens"])

    path, version, revision_id = (
        create_lifestyle_revision(client, owner)
    )

    body = {
        "version": version,
        "revision_id": revision_id,
        "weights": {
            "housing_cost_weight": 0.5,
            "commute_weight": 0.5,
            "facility_weight": 0,
        },
    }

    saved = client.put(
        f"{path}/weights",
        headers=owner,
        json=body,
    )

    assert saved.status_code == 200

    first_id = saved.json()["data"]["weight_id"]

    # 마이그레이션 이전 기록을 재현한다.
    with client.app.state.session_factory() as db:

        item = db.get(
            RecommendationWeights,
            UUID(first_id),
        )

        item.created_at = None

        db.commit()

    response = client.get(
        LATEST_WEIGHTS,
        headers=owner,
    )

    assert response.json()["data"] == {
        "status": "LEGACY_UNKNOWN",
        "latest": None,
    }

    # 사용자가 다시 확정하면 신규 저장 시각을 기록한다.
    renewed = client.put(
        f"{path}/weights",
        headers=owner,
        json=body,
    )

    assert renewed.status_code == 200

    result = renewed.json()["data"]

    assert result["version"] == 2
    assert result["weight_id"] != first_id

    current = client.get(
        LATEST_WEIGHTS,
        headers=owner,
    ).json()["data"]

    assert current["status"] == "AVAILABLE"

    assert current["latest"]["weight_id"] == (
        result["weight_id"]
    )


def test_weights_reject_unconfirmed_revision_changes(
    client,
):

    owner = bearer(login(client)["tokens"])

    path, version, revision_id = (
        create_lifestyle_revision(client, owner)
    )

    changed = client.patch(
        path,
        headers=owner,
        json={
            "version": version,
            "monthly_income": 3_500_000,
        },
    )

    assert changed.status_code == 200

    current_version = changed.json()["data"][
        "design"
    ]["version"]

    rejected = client.put(
        f"{path}/weights",
        headers=owner,
        json={
            "version": current_version,
            "revision_id": revision_id,
            "weights": {
                "housing_cost_weight": 0.5,
                "commute_weight": 0.5,
                "facility_weight": 0,
            },
        },
    )

    assert rejected.status_code == 409

    assert rejected.json()["error"]["code"] == (
        "REVISION_CONFLICT"
    )

    with client.app.state.session_factory() as db:

        assert db.scalar(
            select(RecommendationWeights)
        ) is None
