from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from json import dumps
from zoneinfo import ZoneInfo
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ..designs.lifestyle_group_presets import LIFESTYLE_GROUP_PRESETS
from ..designs.lifestyle_schemas import Weights
from .schemas import (CandidateResponse, Job, LowCostRegion, RecommendationDetail, RecommendationItem, RecommendationList, RecommendationListResponse,
                      RecommendationRequest, RepresentativePoint, ScoreBreakdown, Warning)


def create_recommendation(db: Session, owner: UUID, body: RecommendationRequest, key: str | None) -> Job:
    params = {"owner": owner, "key": key or str(uuid4()), "revision": body.revision_id,
              "weight": body.weight_id}
    try:
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('api-retry:' || CAST(:owner AS text),0))"), params)
        previous = db.execute(text("""
            SELECT r.revision_id,r.api_created,r.api_requested_weight_id,j.job_id
            FROM reco.runs r JOIN ops.jobs j USING(run_id)
            WHERE r.user_id=:owner AND r.idempotency_key=:key AND j.attempt=1
        """), params).one_or_none()
        used_for_retry = db.scalar(text("""
            SELECT retry_job_id FROM ops.api_recommendation_retries WHERE user_id=:owner AND request_key=:key
        """), params)
        if used_for_retry is not None or (previous is not None and (
            not previous.api_created or previous.revision_id != body.revision_id
            or previous.api_requested_weight_id != body.weight_id
        )):
            raise ApiError(409, "JOB_CONFLICT", "같은 요청 키가 다른 추천에 사용되었습니다.")
        if previous is not None:
            return get_job(db, owner, previous.job_id)
        return _enqueue_native(db, params)
    except OperationalError:
        db.rollback()
        raise ApiError(503, "QUEUE_UNAVAILABLE", "추천 작업을 접수할 수 없습니다.") from None
    except IntegrityError:
        db.rollback()
        raise ApiError(409, "JOB_CONFLICT", "추천 조건이 변경되었습니다. 다시 시도해 주세요.") from None
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) != "P0001":
            raise
        db.rollback()
        raise ApiError(409, "JOB_CONFLICT", "추천 조건이 변경되었습니다. 다시 시도해 주세요.") from None


def _commute_reference_time(now: datetime) -> datetime:
    local = now.astimezone(ZoneInfo("Asia/Seoul"))
    days_to_weekday = 7 - local.weekday() if local.weekday() >= 5 else 0
    return datetime.combine(local.date() + timedelta(days=days_to_weekday), time(8, 30), local.tzinfo)


def _enqueue_native(db: Session, params: dict) -> Job:
    design_id = _lock_recommendation_design(db, params)
    release, runtime = _recommendation_release(db)
    weight_id = _native_weight(db, params, release)
    _verify_workflow_weight(db, weight_id, release.release_id)
    run = db.scalar(text("""
        INSERT INTO reco.runs(user_id,design_id,revision_id,weight_id,release_id,idempotency_key,model_version,
            score_version,representative_method_version,commute_method_version,commute_reference_time,source_mode,
            api_created,api_requested_weight_id)
        VALUES (:owner,:design,:revision,:native,:release,:key,:model_version,:score_version,
                :representative_method_version,:commute_method_version,:reference_time,:mode,true,:weight)
        RETURNING run_id
    """), params | runtime | {"design": design_id, "native": weight_id, "release": release.release_id,
                              "mode": release.mode, "reference_time": _commute_reference_time(datetime.now(timezone.utc))})
    job = get_job(db, params["owner"], db.scalar(text("SELECT ops.enqueue(:run)"), {"run": run}))
    db.commit()
    return job


def _verify_workflow_weight(db: Session, weight_id: UUID, release_id: int) -> None:
    current = db.scalar(text("""
        SELECT coalesce(s.context_version=a.context_version AND f.version=a.workflow_version
          AND a.release_id=:release AND a.evidence_seq=(SELECT coalesce(max(seq),0) FROM chat.messages m
             WHERE m.session_id=a.session_id AND m.user_id=s.user_id),false)
        FROM design.api_workflow_weights a LEFT JOIN chat.sessions s USING(session_id)
        LEFT JOIN chat.api_recommendation_workflows f USING(session_id) WHERE a.weight_id=:weight
    """), {"weight": weight_id, "release": release_id})
    if current is False:
        raise ApiError(409, "CONTEXT_CONFLICT", "추천 조건이 변경되었습니다. 가중치를 다시 확정해 주세요.")


def _lock_recommendation_design(db: Session, params: dict) -> UUID:
    revision = db.execute(text("""
        SELECT d.design_id,r.rent_limit_won,r.longitude,r.latitude,r.commute_limit_min
        FROM design.design_revisions r JOIN design.designs d USING(design_id)
        JOIN design.design_results c ON c.calculation_id=r.calculation_id AND c.draft_version=d.draft_version
        WHERE d.user_id=:owner AND r.revision_id=:revision FOR UPDATE OF d
    """), params).one_or_none()
    if revision is None or None in (revision.rent_limit_won, revision.longitude, revision.latitude, revision.commute_limit_min):
        raise ApiError(422, "INVALID_REVISION", "추천에 필요한 확정 설계와 주거·통근 조건을 확인해 주세요.")
    return revision.design_id


def _recommendation_release(db: Session):
    release = db.execute(text("""
        SELECT release_id,manifest->>'source_mode' AS mode,manifest->'recommendation_runtime' AS runtime,
               manifest->>'facility_catalog' AS catalog
        FROM ops.data_releases WHERE active AND verified_at IS NOT NULL
    """)).one_or_none()
    required = ("model_version", "score_version", "representative_method_version", "commute_method_version")
    runtime = release.runtime if release else None
    if (release is None or release.mode not in ("LIVE", "MOCK") or not isinstance(runtime, dict)
        or not all(isinstance(runtime.get(field), str) and runtime[field].strip() for field in required)
        or not db.scalar(text("SELECT EXISTS(SELECT 1 FROM reco.preview_dongs WHERE release_id=:release)"),
                         {"release": release.release_id})):
        raise ApiError(503, "DATA_UNAVAILABLE", "승인된 추천 실행 판본을 확인할 수 없습니다.")
    return release, {field: runtime[field] for field in required}


def _native_weight(db: Session, params: dict, release) -> UUID:
    saved = db.execute(text("""
        SELECT a.weight_id,a.weights,p.lifestyle_type,p.model_version FROM design.api_preference_weights a
        LEFT JOIN design.api_lifestyle_profiles p ON p.profile_id=a.lifestyle_profile_id
        WHERE a.revision_id=:revision AND (CAST(:weight AS uuid) IS NULL OR a.weight_id=:weight)
        ORDER BY a.version DESC LIMIT 1
    """), params).one_or_none()
    rows = db.execute(text("""
        SELECT w.weight_id,w.housing_cost_weight,w.commute_weight,w.facility_weight,w.facility_weights,
               w.lifestyle_type,w.classifier_version
        FROM design.preference_weights w JOIN design.preference_inputs i USING(input_id)
        WHERE w.revision_id=:revision AND i.review_state='CONFIRMED'
          AND (CAST(:weight AS uuid) IS NULL OR w.weight_id=:weight OR :has_saved)
        ORDER BY w.version DESC
    """), params | {"has_saved": saved is not None}).all()
    if saved is None and rows:
        return rows[0].weight_id
    if saved is not None:
        requested = Weights.model_validate(saved.weights)
        for row in rows:
            if _matches_confirmed_weight(row, saved, requested):
                return row.weight_id
        if not rows and saved.lifestyle_type is None:
            return _materialize_manual_weight(db, params["revision"], saved.weight_id, release)
    raise ApiError(422, "INVALID_REVISION", "확정 설계에 실행 가능한 가중치를 먼저 연결해 주세요.")


def _matches_confirmed_weight(row, saved, requested: Weights) -> bool:
    weights = Weights(housing_cost_weight=float(row.housing_cost_weight), commute_weight=float(row.commute_weight),
                      facility_weight=float(row.facility_weight), facility_weights=row.facility_weights)
    return (_without_zero_facilities(weights) == _without_zero_facilities(requested)
            and (saved.lifestyle_type is None or (saved.lifestyle_type, saved.model_version)
                 == (row.lifestyle_type, row.classifier_version)))


def _materialize_manual_weight(db: Session, revision_id: UUID, weight_id: UUID, release) -> UUID:
    params = {"weight": weight_id, "revision": revision_id, "mode": release.mode, "catalog": release.catalog}
    existing = db.execute(text("""
        SELECT p.source_mode,w.catalog_version FROM design.preference_weights w
        JOIN ref.lifestyle_presets p USING(preset_version,lifestyle_type)
        WHERE w.weight_id=:weight AND w.revision_id=:revision AND w.input_id IS NULL
    """), params).one_or_none()
    if existing is not None:
        if existing.source_mode == release.mode and release.catalog in (None, existing.catalog_version):
            return weight_id
        raise ApiError(422, "INVALID_REVISION", "현재 추천 판본에 맞게 가중치를 다시 저장해 주세요.")
    result = db.scalar(text("""
        INSERT INTO design.preference_weights(weight_id,revision_id,version,housing_cost_weight,
            commute_weight,facility_weight,lifestyle_type,preset_version,classifier_version,
            facility_weights,rule_version,catalog_version)
        SELECT a.weight_id,a.revision_id,
            (SELECT coalesce(max(w.version),0)+1 FROM design.preference_weights w WHERE w.revision_id=a.revision_id),
            (a.weights->>'housing_cost_weight')::numeric,(a.weights->>'commute_weight')::numeric,
            (a.weights->>'facility_weight')::numeric,p.lifestyle_type,p.preset_version,'manual-v1',
            NULLIF(a.weights->'facility_weights','null'::jsonb),p.rule_version,p.catalog_version
        FROM design.api_preference_weights a JOIN LATERAL (
            SELECT p.* FROM ref.lifestyle_presets p WHERE p.lifestyle_type='balanced' AND p.source_mode=:mode
              AND (CAST(:catalog AS text) IS NULL OR p.catalog_version=:catalog)
              AND NOT EXISTS (
                  SELECT FROM jsonb_each_text(CAST(:groups AS jsonb)) g
                  WHERE p.group_weights->>g.key IS NULL
                     OR abs((p.group_weights->>g.key)::numeric-g.value::numeric)>0.000001
              )
            ORDER BY p.approved_at DESC NULLS LAST,p.preset_version DESC LIMIT 1
        ) p ON true WHERE a.weight_id=:weight AND a.revision_id=:revision
        RETURNING weight_id
    """), params | {"groups": dumps(LIFESTYLE_GROUP_PRESETS["balanced"])})
    if result is None:
        raise ApiError(503, "DATA_UNAVAILABLE", "추천 판본에 맞는 승인 생활유형 프리셋을 확인할 수 없습니다.")
    return result


def _without_zero_facilities(weights: Weights) -> Weights:
    facilities = weights.facility_weights
    if facilities is None:
        return weights
    return weights.model_copy(update={"facility_weights": {code: value for code, value in facilities.items() if value}})


def preview_candidates(db: Session, owner: UUID, revision_id: UUID) -> CandidateResponse:
    revision = db.execute(text("""
        SELECT coalesce(r.selected_dong_codes,r.preferred_dongs) AS dongs,r.selected_gu_codes AS districts
        FROM design.design_revisions r JOIN design.designs d USING(design_id)
        WHERE r.revision_id=:revision AND d.user_id=:owner
    """), {"revision": revision_id, "owner": owner}).one_or_none()
    if revision is None:
        raise ApiError(422, "INVALID_REVISION", "사용할 수 있는 확정 설계를 선택해 주세요.")
    row = db.execute(text("""
        SELECT release_id,count(*) AS candidate_count,
               count(*) FILTER(WHERE dong=ANY(CAST(:dongs AS text[])) OR gu_code=ANY(CAST(:districts AS text[])))
                   AS selected_count
        FROM reco.preview_dongs GROUP BY release_id
    """), {"dongs": revision.dongs, "districts": revision.districts or []}).one_or_none()
    if row is None:
        raise ApiError(503, "DATA_UNAVAILABLE", "추천에 사용할 후보 데이터를 불러올 수 없습니다.")
    return CandidateResponse(candidate_count=row.candidate_count, selected_count=row.selected_count,
                             data_version=f"release:{row.release_id}", warnings=[])


def get_job(db: Session, owner: UUID, job_id: UUID) -> Job:
    row = db.execute(text("""
        SELECT j.job_id,j.status,j.progress,j.stage,j.error_code,j.created_at,j.completed_at,r.commute_reference_time
        FROM ops.jobs j JOIN reco.runs r USING(run_id)
        WHERE r.user_id=:owner AND j.job_type='RECOMMEND' AND j.job_id=:id
    """), {"owner": owner, "id": job_id}).one_or_none()
    if row is None:
        raise ApiError(404, "JOB_NOT_FOUND", "추천 작업을 찾을 수 없습니다.")
    return Job(job_id=row.job_id, status="SUCCEEDED" if row.status == "PARTIAL" else row.status,
               progress=0 if row.status == "QUEUED" and row.progress is None else row.progress,
               stage=row.stage or ("COMPUTING" if row.status == "RUNNING" else None),
               error_code=row.error_code, created_at=row.created_at,
               finished_at=row.completed_at, commute_reference_time=row.commute_reference_time.astimezone(timezone.utc))


def retry_recommendation(db: Session, owner: UUID, job_id: UUID, key: str | None) -> Job:
    try:
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('api-retry:' || CAST(:owner AS text),0))"),
                   {"owner": owner})
        get_job(db, owner, job_id)
        params = {"owner": owner, "job": job_id, "key": key}
        if key is not None:
            reused = db.execute(text("""
                SELECT original_job_id,retry_job_id FROM ops.api_recommendation_retries
                WHERE user_id=:owner AND request_key=:key
            """), params).one_or_none()
            if reused is not None:
                if reused.original_job_id != job_id:
                    raise ApiError(409, "JOB_CONFLICT", "같은 요청 키가 다른 추천에 사용되었습니다.")
                return get_job(db, owner, reused.retry_job_id)
            if db.scalar(text("SELECT run_id FROM reco.runs WHERE user_id=:owner AND idempotency_key=:key"), params):
                raise ApiError(409, "JOB_CONFLICT", "같은 요청 키가 다른 추천에 사용되었습니다.")

        existing = db.scalar(text("SELECT job_id FROM ops.jobs WHERE retry_of=:job"), params)
        if existing is not None:
            if key is not None:
                raise ApiError(409, "JOB_CONFLICT", "이미 이 작업의 재시도를 접수했습니다.")
            return get_job(db, owner, existing)
        eligible = db.scalar(text("SELECT job_id FROM ops.retry_candidates WHERE user_id=:owner AND job_id=:job"), params)
        if eligible is None:
            raise ApiError(409, "JOB_NOT_RETRYABLE", "재시도할 수 있는 실패 작업인지 확인해 주세요.")
        retry = db.scalar(text("SELECT ops.my_retry(:job)"), params)
        db.execute(text("""
            INSERT INTO ops.api_recommendation_retries(user_id,original_job_id,retry_job_id,request_key)
            VALUES (:owner,:job,:retry,:key)
        """), params | {"retry": retry})
        result = get_job(db, owner, retry)
        db.commit()
        return result
    except OperationalError:
        db.rollback()
        raise ApiError(503, "QUEUE_UNAVAILABLE", "추천 작업을 접수할 수 없습니다.") from None


def _published(db: Session, owner: UUID, job_id: UUID, item_id: UUID | None = None):
    job = get_job(db, owner, job_id)
    if job.status != "SUCCEEDED":
        raise ApiError(409, "JOB_NOT_COMPLETED", "완료된 추천 결과를 확인해 주세요.")
    return db.execute(text("""
        SELECT p.*,r.release_id,r.revision_id,r.score_version,a.housing_type_counts AS archived_counts,
               a.area_excluded_count AS archived_excluded
        FROM reco.published p JOIN reco.runs r USING(run_id)
        LEFT JOIN reco.api_item_sample_archive a USING(item_id)
        WHERE p.user_id=:owner AND p.job_id=:job AND (CAST(:item AS uuid) IS NULL OR p.item_id=:item)
        ORDER BY p.region_scope,p.list_type,p.list_rank
    """), {"owner": owner, "job": job_id, "item": item_id}).all()


def _warnings(row):
    warnings = []
    if row.warning_code:
        warnings.append(Warning(code=row.warning_code, message="일부 추천 근거가 제한되어 있습니다.",
                                data_status="MISSING_DATA"))
    if row.source_mode == "MOCK":
        warnings.append(Warning(code="DEVELOPMENT_DATA", message="개발용 추천 데이터입니다.", data_status="NOT_VERIFIED"))
    return warnings


def _item(row):
    counts = row.details.get("housing_type_counts")
    excluded = row.details.get("area_excluded_count")
    if counts is None:
        counts = row.archived_counts
    if excluded is None:
        excluded = row.archived_excluded
    if (not isinstance(counts, dict) or any(type(value) is not int or value < 0 for value in counts.values())
        or type(excluded) is not int or excluded < 0):
        raise ApiError(503, "RECOMMENDATION_DETAILS_UNAVAILABLE", "추천 결과의 주택 표본 정보가 준비되지 않았습니다.")
    return RecommendationItem(
        item_id=row.item_id, admin_dong_id=row.dong, dong_name=row.name, region_scope=row.region_scope,
        list_type=row.list_type, total_rank=row.total_rank, score=float(row.total_score), housing_type_counts=counts,
        area_excluded_count=excluded, average_commute_minutes=row.avg_minutes,
        commute_status="ROUTE_UNAVAILABLE" if row.avg_minutes is None else "ESTIMATED" if row.source_mode == "MOCK"
        else "AVAILABLE", warnings=_warnings(row),
    )


def _published_low_cost_items(db: Session, owner: UUID, job_id: UUID) -> list[LowCostRegion]:
    rows = db.execute(text("""
        SELECT c.dong,c.details->'api_low_cost' AS summary
        FROM reco.candidates c JOIN reco.runs r USING(run_id) JOIN design.api_workflow_weights w USING(weight_id)
        WHERE c.job_id=:job AND r.user_id=:owner AND c.details ? 'api_low_cost'
        ORDER BY (c.details->'api_low_cost'->>'rank')::integer LIMIT 3
    """), {"owner": owner, "job": job_id}).all()
    return [LowCostRegion(admin_dong_id=row.dong, **row.summary) for row in rows]


def get_items(db: Session, owner: UUID, job_id: UUID) -> RecommendationListResponse:
    rows = _published(db, owner, job_id)
    groups = defaultdict(list)
    for row in rows:
        groups[row.region_scope, row.list_type].append(_item(row))
    counts = db.execute(text("""
        SELECT count(*) FILTER(WHERE c.within_limits IS TRUE) AS within_limits,
               count(*) FILTER(WHERE c.avg_minutes IS NULL) AS unknown
        FROM reco.candidates c JOIN reco.runs r USING(run_id) WHERE c.job_id=:job AND r.user_id=:owner
    """), {"owner": owner, "job": job_id}).one()
    return RecommendationListResponse(
        lists=[RecommendationList(region_scope=scope, list_type=kind, items=items)
               for (scope, kind), items in groups.items()],
        within_limits_count=counts.within_limits, commute_unknown_count=counts.unknown,
        warnings=_warnings(rows[0]) if rows else [],
        low_cost_list=_published_low_cost_items(db, owner, job_id) or None,
    )


def get_item(db: Session, owner: UUID, job_id: UUID, item_id: UUID) -> RecommendationDetail:
    rows = _published(db, owner, job_id, item_id)
    if not rows:
        raise ApiError(404, "ITEM_NOT_FOUND", "추천 행정동을 찾을 수 없습니다.")
    row = rows[0]
    points = db.execute(text("""
        SELECT p.point_no,p.longitude,p.latitude,p.access_method,coalesce(p.trade_count,a.trade_count) AS trade_count,
               p.calculation_status,p.data_status,p.station_name,p.commute_minutes
        FROM reco.points p LEFT JOIN reco.api_point_sample_archive a USING(item_id,point_no)
        WHERE p.item_id=:id ORDER BY p.point_no
    """), {"id": item_id}).all()
    if any(point.trade_count is None for point in points):
        raise ApiError(503, "RECOMMENDATION_DETAILS_UNAVAILABLE", "대표 지점의 표본 정보가 준비되지 않았습니다.")
    return RecommendationDetail(
        item=_item(row), representative_points=[RepresentativePoint(
            point_no=point.point_no, coordinate={"longitude": float(point.longitude), "latitude": float(point.latitude)},
            access_mode=point.access_method if point.access_method in {"WALK", "BUS"} else "UNKNOWN",
            trade_count=point.trade_count, station_name=point.station_name, commute_minutes=point.commute_minutes,
            data_status="ROUTE_UNAVAILABLE" if point.calculation_status == "NO_ROUTE" else
            {"OK": "AVAILABLE", "FALLBACK": "ESTIMATED", "MISSING": "MISSING_DATA"}[point.data_status],
        ) for point in points],
        score_breakdown=ScoreBreakdown(total_score=row.total_score,housing_score=row.housing_score,
            commute_score=row.commute_score,infrastructure_score=row.facility_score,formula_version=row.score_version),
        warnings=_warnings(row), data_version=f"release:{row.release_id}",
    )
