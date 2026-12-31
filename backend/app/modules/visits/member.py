from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

import jwt
from fastapi import APIRouter, Query, Request, Response
from pydantic import AwareDatetime, Field
from sqlalchemy import text

from ...api.dependencies import CurrentUser, DatabaseSession
from ...api.errors import ApiError, ErrorResponse, SuccessResponse, response_meta
from ...db.v08 import uses_v08
from ..designs.schemas import DesignInput, Title, as_utc
from .router import TEMPLATE, TEMPLATE_VERSION


router = APIRouter(prefix="/visits", tags=["visits"],
                   responses={code: {"model": ErrorResponse} for code in (401, 404, 409, 422, 503)})
CheckStatus = Literal["CONFIRMED", "NEEDS_REVIEW", "UNCONFIRMED"]
CURSOR_AUDIENCE = "member-visits"
VISIT_COLUMNS = "visit_id,title,template_version,version,memo,item_id,admin_dong_id,scheduled_at,created_at"
CHECK_COLUMNS = "check_id,category,label,status,version,stage,note,checked_at"


class CreateVisit(DesignInput):
    title: Title
    template_version: int = Field(ge=1)
    item_id: UUID | None = None
    memo: str | None = Field(default=None, max_length=2000)
    scheduled_at: AwareDatetime | None = None


class ChangeVisit(DesignInput):
    version: int = Field(ge=1)
    title: Title | None = None
    memo: str | None = Field(default=None, max_length=2000)
    scheduled_at: AwareDatetime | None = None


class ChangeCheck(DesignInput):
    version: int = Field(ge=1)
    status: CheckStatus
    note: str | None = Field(default=None, max_length=2000)


def _v08(db: DatabaseSession, response: Response) -> None:
    if not uses_v08(db):
        raise ApiError(503, "DATA_UNAVAILABLE", "V08 방문 점검 저장소를 사용할 수 없습니다.")
    response.headers["Cache-Control"] = "no-store"


def _visit_data(row) -> dict:
    result = dict(row)
    try:
        result["template_version"] = int(result["template_version"])
    except ValueError:
        raise ApiError(503, "DATA_UNAVAILABLE", "이전 방문 점검표의 템플릿 판본을 확인할 수 없습니다.") from None
    for field in ("scheduled_at", "created_at"):
        if result[field] is not None:
            result[field] = as_utc(result[field])
    return result


def _check_data(row) -> dict:
    result = dict(row)
    result["status"] = result["status"] or "UNCONFIRMED"
    if result["checked_at"] is not None:
        result["checked_at"] = as_utc(result["checked_at"])
    return result


def _owned(db: DatabaseSession, owner: UUID, visit: UUID, *, lock: bool = False):
    row = db.execute(text(f"SELECT {VISIT_COLUMNS} FROM life.visits WHERE user_id=:owner AND visit_id=:visit"
                          + (" FOR UPDATE" if lock else "")), {"owner": owner, "visit": visit}).mappings().one_or_none()
    if row is None:
        raise ApiError(404, "VISIT_NOT_FOUND", "방문 점검표를 찾을 수 없습니다.")
    return row


def _check_version(actual: int, given: int) -> None:
    if actual != given:
        raise ApiError(409, "VERSION_CONFLICT", "최신 방문 점검 상태를 다시 조회해 주세요.")


@router.post("", operation_id="createVisit", status_code=201)
def create_visit(body: CreateVisit, request: Request, response: Response, db: DatabaseSession,
                 user: CurrentUser) -> SuccessResponse[dict]:
    _v08(db, response)
    if body.template_version != TEMPLATE_VERSION:
        raise ApiError(404, "VISIT_TEMPLATE_NOT_FOUND", "요청한 방문 점검표 버전을 찾을 수 없습니다.")
    dong = None
    if body.item_id is not None:
        dong = db.scalar(text("SELECT dong FROM reco.published WHERE user_id=:owner AND item_id=:item LIMIT 1"),
                         {"owner": user.user_id, "item": body.item_id})
        if dong is None:
            raise ApiError(404, "ITEM_NOT_FOUND", "본인의 추천 항목을 찾을 수 없습니다.")
    row = db.execute(text(f"""
        INSERT INTO life.visits(user_id,title,template_version,item_id,admin_dong_id,memo,scheduled_at)
        VALUES (:owner,:title,:template,:item_id,:dong,:memo,:scheduled_at) RETURNING {VISIT_COLUMNS}
    """), body.model_dump(exclude={"template_version"}) |
        {"owner": user.user_id, "template": str(body.template_version), "dong": dong}).mappings().one()
    db.execute(text("""
        INSERT INTO life.visit_checks(visit_id,user_id,code,label,status,category,stage)
        VALUES (:visit,:owner,:code,:label,'UNCONFIRMED',:code,:stage)
    """), [{"visit": row["visit_id"], "owner": user.user_id, "code": code, "label": label, "stage": stage}
           for stage, entries in TEMPLATE.items() for code, label in entries])
    data = _visit_data(row)
    db.commit()
    return SuccessResponse(data={"visit": data}, meta=response_meta(request))


def _cursor_values(cursor: str, owner: UUID, secret: str) -> tuple[datetime, UUID]:
    try:
        claims = jwt.decode(cursor, secret, algorithms=["HS256"], audience=CURSOR_AUDIENCE, subject=str(owner),
                            options={"require": ["aud", "sub", "at", "id"]})
        at = datetime.fromisoformat(claims["at"])
        if at.tzinfo is None:
            raise ValueError
        return at, UUID(claims["id"])
    except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError):
        raise ApiError(400, "INVALID_CURSOR", "방문 점검 목록의 페이지를 확인해 주세요.") from None


@router.get("", operation_id="listVisits")
def list_visits(
    request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
    cursor: Annotated[str | None, Query(max_length=512)] = None, limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> SuccessResponse[dict]:
    _v08(db, response)
    secret = request.app.state.settings.jwt_secret
    condition, params = "", {"owner": user.user_id, "limit": limit + 1}
    if cursor is not None:
        params["before"], params["id"] = _cursor_values(cursor, user.user_id, secret)
        condition = " AND (created_at,visit_id)<(:before,:id)"
    rows = db.execute(text(f"SELECT {VISIT_COLUMNS} FROM life.visits WHERE user_id=:owner" + condition
                           + " ORDER BY created_at DESC,visit_id DESC LIMIT :limit"), params).mappings().all()
    items = [_visit_data(row) for row in rows[:limit]]
    token = None
    if len(rows) > limit:
        row = items[-1]
        token = jwt.encode({"aud": CURSOR_AUDIENCE, "sub": str(user.user_id), "at": row["created_at"].isoformat(),
                            "id": str(row["visit_id"])}, secret, algorithm="HS256")
    return SuccessResponse(data={"items": items, "next_cursor": token}, meta=response_meta(request))


@router.get("/{visit_id}", operation_id="getVisit")
def get_visit(visit_id: UUID, request: Request, response: Response, db: DatabaseSession,
              user: CurrentUser) -> SuccessResponse[dict]:
    _v08(db, response)
    row = _owned(db, user.user_id, visit_id)
    checks = db.execute(text(f"""
        SELECT {CHECK_COLUMNS} FROM life.visit_checks WHERE user_id=:owner AND visit_id=:visit
        ORDER BY CASE stage WHEN 'BEFORE' THEN 1 WHEN 'DURING' THEN 2 WHEN 'AFTER' THEN 3 ELSE 4 END, code
    """), {"owner": user.user_id, "visit": visit_id}).mappings().all()
    return SuccessResponse(data={"visit": _visit_data(row), "checks": [_check_data(check) for check in checks]},
                           meta=response_meta(request))


@router.patch("/{visit_id}/checks/{check_id}", operation_id="updateVisitCheck")
def update_check(visit_id: UUID, check_id: UUID, body: ChangeCheck, request: Request, response: Response,
                 db: DatabaseSession, user: CurrentUser) -> SuccessResponse[dict]:
    _v08(db, response)
    _owned(db, user.user_id, visit_id, lock=True)
    params = {"owner": user.user_id, "visit": visit_id, "check": check_id}
    row = db.execute(text(f"""
        SELECT {CHECK_COLUMNS} FROM life.visit_checks WHERE user_id=:owner AND visit_id=:visit AND check_id=:check
        FOR UPDATE
    """), params).mappings().one_or_none()
    if row is None:
        raise ApiError(404, "CHECK_NOT_FOUND", "방문 점검 항목을 찾을 수 없습니다.")
    _check_version(row["version"], body.version)
    note = body.note if "note" in body.model_fields_set else row["note"]
    updated = db.execute(text(f"""
        UPDATE life.visit_checks SET status=:status,note=:note,version=version+1,
            checked_at=CASE WHEN :status='UNCONFIRMED' THEN NULL ELSE clock_timestamp() END
        WHERE user_id=:owner AND visit_id=:visit AND check_id=:check RETURNING {CHECK_COLUMNS}
    """), params | {"status": body.status, "note": note}).mappings().one()
    data = _check_data(updated)
    db.commit()
    return SuccessResponse(data={"check": data}, meta=response_meta(request))


@router.patch("/{visit_id}", operation_id="updateVisit")
def update_visit(visit_id: UUID, body: ChangeVisit, request: Request, response: Response, db: DatabaseSession,
                 user: CurrentUser) -> SuccessResponse[dict]:
    _v08(db, response)
    row = _owned(db, user.user_id, visit_id, lock=True)
    _check_version(row["version"], body.version)
    changes = body.model_dump(exclude={"version"}, exclude_unset=True)
    if not changes or ("title" in changes and changes["title"] is None):
        raise ApiError(422, "INVALID_INPUT", "변경할 방문 정보와 제목을 확인해 주세요.")
    values = {field: changes.get(field, row[field]) for field in ("title", "memo", "scheduled_at")}
    updated = db.execute(text(f"""
        UPDATE life.visits SET title=:title,memo=:memo,scheduled_at=:scheduled_at,version=version+1
        WHERE user_id=:owner AND visit_id=:visit RETURNING {VISIT_COLUMNS}
    """), values | {"owner": user.user_id, "visit": visit_id}).mappings().one()
    data = _visit_data(updated)
    db.commit()
    return SuccessResponse(data={"visit": data}, meta=response_meta(request))


@router.get("/{visit_id}/summary", operation_id="getVisitSummary")
def get_summary(visit_id: UUID, request: Request, response: Response, db: DatabaseSession,
                user: CurrentUser) -> SuccessResponse[dict]:
    _v08(db, response)
    _owned(db, user.user_id, visit_id)
    counts = db.execute(text("""
        SELECT count(*) AS total_count,count(*) FILTER(WHERE status='CONFIRMED') AS confirmed_count,
            count(*) FILTER(WHERE status='NEEDS_REVIEW') AS needs_review_count,
            count(*) FILTER(WHERE coalesce(status,'UNCONFIRMED')='UNCONFIRMED') AS unconfirmed_count
        FROM life.visit_checks WHERE user_id=:owner AND visit_id=:visit
    """), {"owner": user.user_id, "visit": visit_id}).mappings().one()
    return SuccessResponse(data={"summary": dict(counts), "warnings": []}, meta=response_meta(request))


@router.delete("/{visit_id}", operation_id="deleteVisit", status_code=204)
def delete_visit(visit_id: UUID, response: Response, db: DatabaseSession, user: CurrentUser) -> Response:
    _v08(db, response)
    _owned(db, user.user_id, visit_id, lock=True)
    db.execute(text("DELETE FROM life.visits WHERE user_id=:owner AND visit_id=:visit"),
               {"owner": user.user_id, "visit": visit_id})
    db.commit()
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
