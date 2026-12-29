from uuid import UUID, uuid5

from .housing_aggregation import LocalHousingAggregation
from .model_contract import RecommendationEvaluationData
from .scoring import RankingResult, ScoredRegion
from .schemas import (
    RecommendationDetail, RecommendationItem,
    RecommendationList, RecommendationListResponse,
    RepresentativePoint, ScoreBreakdown, Warning,
)

DEVELOPMENT_WARNING = Warning(
    code="DEVELOPMENT_DATA",
    message="실제 거래와 모의 공간 평가를 결합한 개발용 추천 결과입니다.",
    data_status="NOT_VERIFIED",
)


def build_recommendation_result(
    job_id: UUID,
    ranking: RankingResult,
    evaluation: RecommendationEvaluationData,
    aggregation: LocalHousingAggregation,
    *,
    selected_dongs: set[str],
    has_selection: bool,
    limit: int,
) -> dict:
    """기존 추천 Job의 listing/details 저장 형식으로 변환한다."""

    if evaluation.mode != "MOCK":
        raise ValueError("Development evaluation required")

    if type(limit) is not int or not 1 <= limit <= 3:
        raise ValueError("Invalid recommendation list limit")

    regions = {row.admin_dong_id: row for row in evaluation.spatial.regions}
    warnings = [DEVELOPMENT_WARNING]

    excluded = sum(
        row.exclusion_reason == "COMMUTE_EXCEEDS"
        for row in ranking.unscored
    )
    missing = sum(
        row.exclusion_reason == "MISSING_COMPONENT"
        for row in ranking.unscored
    )

    if excluded:
        warnings.append(Warning(
            code="COMMUTE_EXCLUDED",
            message=f"통근시간 상한 초과 후보 {excluded}개를 제외했습니다.",
        ))

    if ranking.commute_unknown_count:
        warnings.append(Warning(
            code="COMMUTE_UNKNOWN",
            message=f"통근시간 미확인 후보 {ranking.commute_unknown_count}개가 있습니다.",
            data_status="ROUTE_UNAVAILABLE",
        ))

    if missing:
        warnings.append(Warning(
            code="SCORE_UNKNOWN",
            message=f"필수 점수가 누락된 후보 {missing}개가 있습니다.",
            data_status="MISSING_DATA",
        ))

    if aggregation.unassigned_count:
        warnings.append(Warning(
            code="UNASSIGNED_TRADES",
            message=f"행정동 미배정 거래 {aggregation.unassigned_count}건을 제외했습니다.",
            data_status="NOT_VERIFIED",
        ))

    lists = []
    details = {}
    scopes = ("SELECTED", "SEOUL") if has_selection else ("SEOUL",)

    for scope in scopes:
        for kind in ("DEFAULT", "WITHIN_LIMITS"):
            items = []

            for rank, row in enumerate(ranking.default_list, start=1):
                code = row.candidate.admin_dong_id

                if scope == "SELECTED" and code not in selected_dongs:
                    continue
                if kind == "WITHIN_LIMITS" and not row.within_limits:
                    continue

                detail = build_detail(
                    job_id, row, rank, scope, kind,
                    regions[code], aggregation.audit_by_dong.get(code, {}),
                    ranking,
                )

                items.append(detail.item)
                details[str(detail.item.item_id)] = detail.model_dump(mode="json")

                if len(items) == limit:
                    break

            lists.append(RecommendationList(
                region_scope=scope, list_type=kind, items=items,
            ))

    listing = RecommendationListResponse(
        lists=lists,
        within_limits_count=ranking.within_limits_count,
        commute_unknown_count=ranking.commute_unknown_count,
        warnings=warnings,
    )

    return {
        "listing": listing.model_dump(mode="json"),
        "details": details,
        "metadata": {
            "execution_mode": "MOCK",
            "data_version": ranking.data_version,
            "formula_version": ranking.formula_version,
            "service_approval_verified": False,
            "evaluation_id": str(evaluation.evaluation_id),
            "sources": evaluation.spatial.model_dump(
                mode="json",
                include={"representative_source", "commute_source", "facility_source"},
            ),
        },
    }


def build_detail(
    job_id, row: ScoredRegion, rank, scope, kind,
    spatial, audit, ranking: RankingResult,
) -> RecommendationDetail:
    candidate = row.candidate
    sample = candidate.housing_sample
    warnings = [DEVELOPMENT_WARNING]

    if row.total_score is None:
        raise ValueError("Unscored region cannot be recommended")

    if audit.get("unknown_cancellation_included", 0):
        warnings.append(Warning(
            code="CANCELLATION_NOT_VERIFIED",
            message="계약 취소 여부가 확인되지 않은 거래가 포함되었습니다.",
            data_status="NOT_VERIFIED",
        ))

    if audit.get("estimated_included", 0):
        warnings.append(Warning(
            code="ESTIMATED_ASSIGNMENTS",
            message="추정 행정동 배정 거래가 포함되었습니다.",
            data_status="ESTIMATED",
        ))

    if audit.get("area_missing", 0):
        warnings.append(Warning(
            code="AREA_MISSING",
            message=f"전용면적 미확인 거래 {audit['area_missing']}건을 제외했습니다.",
            data_status="MISSING_DATA",
        ))

    if sample is not None and sample.matching_count == 0:
        warnings.append(Warning(
            code="NO_JOINT_MATCH",
            message="보증금과 월세를 동시에 충족한 거래가 없습니다.",
        ))

    item = RecommendationItem(
        item_id=uuid5(job_id, f"{candidate.admin_dong_id}:{scope}:{kind}"),
        admin_dong_id=candidate.admin_dong_id,
        dong_name=candidate.dong_name,
        region_scope=scope,
        list_type=kind,
        total_rank=rank,
        score=round(float(row.total_score), 2),
        housing_type_counts=sample.housing_type_counts if sample else {},
        area_excluded_count=audit.get("area_outside", 0),
        average_commute_minutes=row.components.average_commute_minutes,
        commute_status="ESTIMATED",
        warnings=warnings,
    )

    points = [
        RepresentativePoint(
            point_no=point.point_no,
            coordinate=point.coordinate,
            access_mode=point.commute.access_mode,
            trade_count=point.trade_count,
            data_status="ESTIMATED",
            station_name=point.commute.station_name,
            commute_minutes=point.commute.minutes,
        )
        for point in spatial.representative_points
    ]

    return RecommendationDetail(
        item=item,
        representative_points=points,
        score_breakdown=ScoreBreakdown(
            total_score=item.score,
            housing_score=float(row.housing_score) if row.housing_score is not None else None,
            commute_score=row.components.commute_score,
            infrastructure_score=row.components.facility_score,
            formula_version=ranking.formula_version,
        ),
        warnings=warnings,
        data_version=ranking.data_version,
    )