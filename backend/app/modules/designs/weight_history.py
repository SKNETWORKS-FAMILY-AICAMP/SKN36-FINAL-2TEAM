
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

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
