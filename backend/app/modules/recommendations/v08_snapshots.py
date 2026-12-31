from datetime import UTC
from uuid import UUID

import jwt
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ..designs.v08_revisions import active_revision
from . import v08
from .schemas import Scope
from .snapshot_schemas import (
    HistoryEntry, OtherRecommendationItem, OtherRecommendations, PinResponse,
    RecommendationHistory, RecommendationRoutes,
)


CURSOR_AUDIENCE = "recommendation-other-items"
TRADE_FIELDS = (
    "deposit_median_won", "monthly_rent_median_won", "sample_count",
    "matching_trade_count", "estimated_trade_count",
)


def _completed_run(db: Session, owner: UUID, job_id: UUID):
    job = v08.get_job(db, owner, job_id)
    if job.status != "SUCCEEDED":
        raise ApiError(409, "JOB_NOT_COMPLETED", "완료된 추천 결과를 확인해 주세요.")
    return db.execute(text("""
        SELECT r.* FROM reco.runs r JOIN ops.jobs j USING(run_id)
        WHERE r.user_id=:owner AND j.job_id=:job
    """), {"owner": owner, "job": job_id}).one()


def _cursor_rank(cursor: str, owner: UUID, job_id: UUID, scope: Scope, secret: str) -> int:
    try:
        claims = jwt.decode(cursor, secret, algorithms=["HS256"], audience=CURSOR_AUDIENCE,
                            subject=str(owner), options={"require": ["aud", "sub", "job", "scope", "rank"]})
        rank = claims["rank"]
        if claims["job"] == str(job_id) and claims["scope"] == scope and type(rank) is int and rank >= 4:
            return rank
    except jwt.InvalidTokenError:
        pass
    raise ApiError(400, "INVALID_CURSOR", "추천 결과 페이지를 확인할 수 없습니다.")


def other_items(
    db: Session, owner: UUID, job_id: UUID, scope: Scope, cursor: str | None, limit: int, secret: str,
) -> OtherRecommendations:
    run = _completed_run(db, owner, job_id)
    after = _cursor_rank(cursor, owner, job_id, scope, secret) if cursor is not None else 3
    rows = db.execute(text("""
        SELECT c.dong,d.name,d.gu,c.total_rank,c.avg_minutes,c.housing_score,c.commute_score,
               c.facility_score,c.details
        FROM reco.candidates c JOIN ref.admin_dongs d ON d.dong=c.dong
        JOIN design.design_revisions r ON r.revision_id=:revision
        WHERE c.job_id=:job AND c.run_id=:run AND c.evaluation_status='RANKED' AND c.total_rank>:after
          AND (:scope='SEOUL' OR c.dong=ANY(coalesce(r.selected_dong_codes,r.preferred_dongs))
               OR left(c.dong,5)=ANY(r.selected_gu_codes))
        ORDER BY c.total_rank LIMIT :limit
    """), {"job": job_id, "run": run.run_id, "revision": run.revision_id, "scope": scope,
           "after": after, "limit": limit + 1}).all()
    items = [
        OtherRecommendationItem(
            admin_dong_id=row.dong, dong_name=row.name, district_name=row.gu, total_rank=row.total_rank,
            average_commute_minutes=row.avg_minutes, housing_score=row.housing_score,
            commute_score=row.commute_score, infrastructure_score=row.facility_score,
            **{key: _saved_count(row.details.get(key)) for key in TRADE_FIELDS},
        )
        for row in rows[:limit]
    ]
    token = None
    if len(rows) > limit:
        token = jwt.encode({"aud": CURSOR_AUDIENCE, "sub": str(owner), "job": str(job_id),
                            "scope": scope, "rank": items[-1].total_rank}, secret, algorithm="HS256")
    return OtherRecommendations(items=items, next_cursor=token, data_version=f"release:{run.release_id}")


def _saved_count(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def point_routes(db: Session, owner: UUID, job_id: UUID, item_id: UUID, point_no: int) -> RecommendationRoutes:
    run = _completed_run(db, owner, job_id)
    point = db.execute(text("""
        SELECT c.details,p.calculation_status FROM reco.candidates c JOIN reco.points p USING(item_id)
        WHERE c.job_id=:job AND c.run_id=:run AND c.item_id=:item AND p.point_no=:point
    """), {"job": job_id, "run": run.run_id, "item": item_id, "point": point_no}).one_or_none()
    if point is None:
        raise ApiError(404, "POINT_NOT_FOUND", "추천 대표점을 찾을 수 없습니다.")
    route_map = point.details.get("routes_by_point")
    routes = route_map.get(str(point_no), []) if isinstance(route_map, dict) else []
    if point.calculation_status != "OK":
        routes = []
    try:
        result = RecommendationRoutes(
            routes=routes, data_status=("ESTIMATED" if run.source_mode == "MOCK" else "AVAILABLE")
            if routes else "ROUTE_UNAVAILABLE", data_version=f"release:{run.release_id}",
            reference_time=run.commute_reference_time.astimezone(UTC),
            commute_method_version=run.commute_method_version,
        )
        if len({route.route_no for route in result.routes}) != len(result.routes):
            raise ValueError("duplicate route numbers")
    except (ValidationError, ValueError):
        raise ApiError(503, "DATA_UNAVAILABLE", "저장된 교통 경로를 확인할 수 없습니다.") from None
    return result


def _history_entry(db: Session, owner: UUID, job_id: UUID, run) -> HistoryEntry:
    revision = active_revision(db, run.design_id, run.revision_id)
    weight = db.execute(text("""
        SELECT housing_cost_weight,commute_weight,facility_weight,facility_weights,
               rule_version,catalog_version,lifestyle_type
        FROM design.preference_weights WHERE revision_id=:rev AND weight_id=:weight
    """), {"rev": run.revision_id, "weight": run.weight_id}).one()
    condition = revision.input
    budget = dict(revision.calculation)
    budget.setdefault("calculated_rent_limit_won", budget.pop("available_monthly_rent", None))
    budget.setdefault("calculated_deposit_limit_won", budget.pop("max_deposit", None))
    expenses = condition.get("expenses") or []
    profile = condition.get("profile") or {}
    expense_total = (sum(item["monthly_amount"] for item in expenses) if expenses else
                     condition.get("monthly_expenses_total_won"))
    income, savings = condition.get("monthly_income"), condition.get("savings_goal_won")
    remaining = income - expense_total if income is not None and expense_total is not None else None
    budget.setdefault("monthly_remaining", remaining)
    after_savings = remaining - savings if remaining is not None and savings is not None else None
    budget.setdefault("monthly_remaining_after_savings", after_savings)
    budget.setdefault("data_status", "MISSING_DATA")
    budget["warnings"] = [note if isinstance(note, dict) else {"message": note}
                          for note in budget.get("warnings", [])]
    points = db.execute(text("""
        SELECT item_id,dong AS admin_dong_id,name AS dong_name,total_rank,total_score::float AS score
        FROM reco.published WHERE user_id=:owner AND job_id=:job AND region_scope='SEOUL' AND list_type='DEFAULT'
        ORDER BY list_rank LIMIT 3
    """), {"owner": owner, "job": job_id}).mappings().all()
    return HistoryEntry(
        job_id=job_id, created_at=run.created_at.astimezone(UTC), pinned=run.pinned_at is not None,
        conditions={key: condition.get(key) for key in (
            "assets", "emergency_reserve_won", "monthly_income", "income_type", "savings_goal_won", "location", "housing",
        )} | {"age_band": profile.get("age_band", condition.get("age_band")), "monthly_expenses_total_won": expense_total},
        budget=budget,
        weights={"housing_cost_weight": float(weight.housing_cost_weight), "commute_weight": float(weight.commute_weight),
                 "facility_weight": float(weight.facility_weight), "facility_weights": weight.facility_weights,
                 "facility_weight_version": weight.rule_version, "facility_catalog_version": weight.catalog_version},
        lifestyle_type=weight.lifestyle_type, top_items=[dict(point) for point in points],
        data_version=f"release:{run.release_id}",
    )


def history_detail(db: Session, owner: UUID, job_id: UUID) -> HistoryEntry:
    return _history_entry(db, owner, job_id, _completed_run(db, owner, job_id))


def history(db: Session, owner: UUID) -> RecommendationHistory:
    rows = db.execute(text("""
        WITH completed AS (
            SELECT r.*,j.job_id,
                   row_number() OVER (ORDER BY r.created_at DESC,j.job_id DESC) AS recent_rank
            FROM reco.runs r JOIN ops.jobs j USING(run_id)
            WHERE r.user_id=:owner AND j.job_type='RECOMMEND' AND j.status IN ('SUCCEEDED','PARTIAL')
        )
        SELECT * FROM completed WHERE recent_rank<=10 OR pinned_at IS NOT NULL
        ORDER BY recent_rank
    """), {"owner": owner}).all()
    entries = [(row, _history_entry(db, owner, row.job_id, row)) for row in rows]
    pinned = sorted(((row.pinned_at, entry) for row, entry in entries if row.pinned_at is not None),
                    key=lambda pair: (pair[0], pair[1].job_id), reverse=True)
    return RecommendationHistory(recent=[entry for row, entry in entries if row.recent_rank <= 10],
                                 pinned=[entry for _, entry in pinned[:5]])


def set_pin(db: Session, owner: UUID, job_id: UUID, pinned: bool) -> PinResponse:
    run = _completed_run(db, owner, job_id)
    try:
        db.execute(text("SELECT reco.set_pin(:run,:pinned)"), {"run": run.run_id, "pinned": pinned})
        db.commit()
    except DBAPIError as exc:
        db.rollback()
        if getattr(exc.orig, "sqlstate", None) != "23514":
            raise
        raise ApiError(409, "PIN_LIMIT_REACHED", "추천은 최대 5개까지 고정할 수 있습니다.") from None
    return PinResponse(job_id=job_id, pinned=pinned)
