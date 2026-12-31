
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session
from ...db.v08 import uses_v08

from .lifestyle_schemas import (
    LatestWeightsData,
    LatestWeightsResponse,
    Weights,
)

from .models import (
    Design,
    DesignRevision,
    RecommendationWeights,
)


def get_latest_weights(
    db: Session,
    owner_id: UUID,
) -> LatestWeightsResponse:
    """회원의 가장 최근 확정 가중치를 조회한다."""

    if uses_v08(db):
        saved = db.execute(text("""
            SELECT w.weight_id,w.revision_id,w.version,r.design_id,w.weights,w.created_at
            FROM design.api_preference_weights w JOIN design.design_revisions r USING(revision_id)
            JOIN design.designs d USING(design_id) WHERE d.user_id=:owner
            ORDER BY w.created_at DESC,w.weight_id DESC LIMIT 1
        """), {"owner": owner_id}).one_or_none()
        if saved is not None:
            return LatestWeightsResponse(status="AVAILABLE", latest=LatestWeightsData(
                design_id=saved.design_id, revision_id=saved.revision_id, weight_id=saved.weight_id,
                version=saved.version, created_at=saved.created_at, weights=Weights.model_validate(saved.weights),
            ))
        row = db.execute(text("""
            SELECT w.weight_id,w.revision_id,w.version,r.design_id,w.housing_cost_weight,w.commute_weight,
                   w.facility_weight,w.facility_weights,CAST(to_jsonb(w)->>'created_at' AS timestamptz) AS saved_at
            FROM design.preference_weights w JOIN design.design_revisions r USING(revision_id)
            JOIN design.designs d USING(design_id) WHERE d.user_id=:owner
            ORDER BY saved_at DESC NULLS LAST,w.weight_id DESC LIMIT 1
        """), {"owner": owner_id}).one_or_none()
        if row is None:
            return LatestWeightsResponse(status="NO_HISTORY", latest=None)
        if row.saved_at is None:
            return LatestWeightsResponse(status="LEGACY_UNKNOWN", latest=None)
        return LatestWeightsResponse(status="AVAILABLE", latest=LatestWeightsData(
            design_id=row.design_id, revision_id=row.revision_id, weight_id=row.weight_id,
            version=row.version, created_at=row.saved_at,
            weights=Weights(housing_cost_weight=float(row.housing_cost_weight), commute_weight=float(row.commute_weight),
                            facility_weight=float(row.facility_weight), facility_weights=row.facility_weights),
        ))

    query = (
        select(
            RecommendationWeights,
            DesignRevision.design_id,
        )
        .join(
            DesignRevision,
            DesignRevision.revision_id
            == RecommendationWeights.revision_id,
        )
        .join(
            Design,
            Design.design_id
            == DesignRevision.design_id,
        )
        .where(
            Design.user_id == owner_id,
        )
        .order_by(
            RecommendationWeights.created_at
            .desc()
            .nulls_last(),

            RecommendationWeights.weight_id.desc(),
        )
        .limit(1)
    )

    row = db.execute(query).first()

    if row is None:

        return LatestWeightsResponse(
            status="NO_HISTORY",
            latest=None,
        )

    item, design_id = row

    # 실제 저장 시각을 알 수 없는 이전 기록이다.
    if item.created_at is None:

        return LatestWeightsResponse(
            status="LEGACY_UNKNOWN",
            latest=None,
        )

    latest = LatestWeightsData(
        design_id=design_id,

        revision_id=item.revision_id,

        weight_id=item.weight_id,

        version=item.version,

        weights=Weights.model_validate(
            item.weights
        ),

        created_at=item.created_at,
    )

    return LatestWeightsResponse(
        status="AVAILABLE",
        latest=latest,
    )
