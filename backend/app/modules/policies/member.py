from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from pydantic import Field, HttpUrl, StrictBool, StringConstraints, TypeAdapter, ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Session

from ...api.dependencies import CurrentUser, DatabaseSession
from ...api.errors import ApiError, ErrorResponse, SuccessResponse, response_meta
from ...db.v08 import uses_v08
from ..designs.schemas import DesignInput
from ..market_comparison.router import KST
from .router import PolicyCandidate, PublicPolicy, _paginate_policies, _policy_status


router = APIRouter(tags=["policies"], responses={code: {"model": ErrorResponse} for code in (401, 404, 409, 422, 503)})
PublicCode = Annotated[str, StringConstraints(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9_-]+$")]
AnswerValue = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_+.-]+$")]
PROFILE_FIELDS = (
    "applicant_homeless_scope", "spouse_homeless_scope", "householder_status", "marital_status",
    "applicant_income_band", "couple_income_band",
)
POLICY_COLUMNS = """
    policy_id,policy_key,version,title,summary,source_uri,category,region_scope,
    opens_on,closes_on,apply_url,required_docs
"""


class PolicyGuideRequest(DesignInput):
    revision_id: UUID | None = None
    policy_version: str | None = Field(default=None, max_length=100)


class Answer(DesignInput):
    question_id: PublicCode
    value: AnswerValue


class EligibilityRequest(PolicyGuideRequest):
    answers: list[Answer] = Field(default_factory=list, max_length=50)
    use_saved_profile: bool = False


class Consent(DesignInput):
    accepted: StrictBool
    version: str = Field(min_length=1, max_length=100)


class ProfileInput(DesignInput):
    consent: Consent | None = None
    applicant_homeless_scope: AnswerValue | None = None
    spouse_homeless_scope: AnswerValue | None = None
    householder_status: AnswerValue | None = None
    marital_status: AnswerValue | None = None
    applicant_income_band: AnswerValue | None = None
    couple_income_band: AnswerValue | None = None


def _v08(db: Session, response: Response) -> None:
    if not uses_v08(db):
        raise ApiError(503, "DATA_UNAVAILABLE", "V08 정책 저장소를 사용할 수 없습니다.")
    response.headers["Cache-Control"] = "no-store"


def _official_url(value: str | None) -> str | None:
    try:
        url = TypeAdapter(HttpUrl).validate_python(value)
    except ValidationError:
        return None
    return str(url) if url.scheme == "https" and not (url.username or url.password) else None


def _policy(db: Session, code: str):
    row = db.execute(text(f"""
        SELECT {POLICY_COLUMNS} FROM policy.published
        WHERE policy_key=:code AND (display_placement IS NULL OR display_placement='CARD')
        ORDER BY published_at DESC,policy_id DESC LIMIT 1
    """), {"code": code}).one_or_none()
    if row is None:
        raise ApiError(404, "POLICY_NOT_FOUND", "공개 정책을 찾을 수 없습니다.")
    if not _official_url(row.source_uri):
        raise ApiError(503, "DATA_UNAVAILABLE", "정책의 공식 출처를 확인할 수 없습니다.")
    return row


def _public(row) -> PublicPolicy:
    policy = PolicyCandidate(
        policy_id=row.policy_key, title=row.title, source_url=row.source_uri, category=row.category or "SUPPORT",
        region="전국" if row.region_scope == "NATION" else "서울",
        region_scope="DISTRICT" if row.region_scope == "DISTRICT" else "SEOUL",
        start_date=row.opens_on, deadline=row.closes_on, benefit_summary=row.summary,
    )
    return PublicPolicy(**policy.model_dump(exclude={"status"}), data_version=row.version,
                        status=_policy_status(policy, datetime.now(KST).date()))


def _conditions(db: Session, policy_id: UUID):
    return db.execute(text("""
        SELECT condition_id,field_code,operator,operands,description,locator
        FROM policy.conditions WHERE policy_id=:policy ORDER BY condition_id
    """), {"policy": policy_id}).all()


def _citation(policy, locator=None) -> dict:
    return {"url": _official_url(policy.source_uri), "locator": locator}


def _check_source(db: Session, owner: UUID, policy, request: PolicyGuideRequest) -> None:
    if request.policy_version is not None and request.policy_version != policy.version:
        raise ApiError(409, "POLICY_VERSION_CONFLICT", "정책의 최신 판본을 다시 조회해 주세요.")
    if request.revision_id is not None and not db.scalar(text("""
        SELECT r.revision_id FROM design.design_revisions r JOIN design.designs d USING(design_id)
        WHERE d.user_id=:owner AND r.revision_id=:revision
    """), {"owner": owner, "revision": request.revision_id}):
        raise ApiError(404, "REVISION_NOT_FOUND", "본인의 확정 설계를 찾을 수 없습니다.")


@router.get("/policies/{policy_id}", operation_id="getPolicy")
def get_policy(policy_id: PublicCode, request: Request, response: Response, db: DatabaseSession,
               user: CurrentUser) -> SuccessResponse[dict]:
    _v08(db, response)
    policy = _policy(db, policy_id)
    rows = _conditions(db, policy.policy_id)
    return SuccessResponse(data={
        "policy": _public(policy),
        "conditions": [{"condition_id": row.condition_id, "description": row.description,
                        "citations": [_citation(policy, row.locator)]} for row in rows],
        "citations": [_citation(policy)],
        "questions": [{"question_id": str(row.condition_id), "prompt": row.description,
                       "answer_type": "TEXT", "options": []} for row in rows if row.operator != "MANUAL"],
    }, meta=response_meta(request))


def _lock_member(db: Session, owner: UUID) -> None:
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('policy-member:' || CAST(:owner AS text),0))"),
               {"owner": owner})


@router.put("/policies/{policy_id}/bookmark", operation_id="bookmarkPolicy")
def bookmark_policy(policy_id: PublicCode, request: Request, response: Response, db: DatabaseSession,
                    user: CurrentUser) -> SuccessResponse[dict]:
    _v08(db, response)
    row = _policy(db, policy_id)
    _lock_member(db, user.user_id)
    db.execute(text("""
        DELETE FROM life.policy_bookmarks b USING policy.published p
        WHERE b.user_id=:owner AND b.policy_id=p.policy_id AND p.policy_key=:key AND b.policy_id<>:policy
    """), {"owner": user.user_id, "key": policy_id, "policy": row.policy_id})
    db.execute(text("INSERT INTO life.policy_bookmarks(user_id,policy_id) VALUES (:owner,:policy) ON CONFLICT DO NOTHING"),
               {"owner": user.user_id, "policy": row.policy_id})
    db.commit()
    return SuccessResponse(data={"policy_id": policy_id, "bookmarked": True}, meta=response_meta(request))


@router.delete("/policies/{policy_id}/bookmark", status_code=204, operation_id="unbookmarkPolicy")
def unbookmark_policy(policy_id: PublicCode, response: Response, db: DatabaseSession, user: CurrentUser) -> Response:
    _v08(db, response)
    _policy(db, policy_id)
    _lock_member(db, user.user_id)
    db.execute(text("""
        DELETE FROM life.policy_bookmarks b USING policy.published p
        WHERE b.user_id=:owner AND b.policy_id=p.policy_id AND p.policy_key=:key
    """), {"owner": user.user_id, "key": policy_id})
    db.commit()
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.get("/users/me/policy-bookmarks", operation_id="listPolicyBookmarks")
def list_policy_bookmarks(
    request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
    cursor: Annotated[str | None, Query(max_length=512)] = None, limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> SuccessResponse[dict]:
    _v08(db, response)
    rows = db.execute(text(f"""
        SELECT {POLICY_COLUMNS} FROM policy.published WHERE policy_id IN (
            SELECT policy_id FROM life.policy_bookmarks WHERE user_id=:owner)
          AND (display_placement IS NULL OR display_placement='CARD')
        ORDER BY policy_key,version DESC
    """), {"owner": user.user_id}).all()
    items = list({row.policy_key: _public(row) for row in reversed(rows)}.values())[::-1]
    fingerprint = f"{user.user_id}:{[(item.policy_id,item.data_version) for item in items]}"
    page = _paginate_policies(items, "bookmarks", fingerprint, cursor, limit, request.app.state.settings.jwt_secret)
    return SuccessResponse(data={"items": page.policies, "next_cursor": page.next_cursor}, meta=response_meta(request))


@router.post("/policies/{policy_id}/document-draft", operation_id="getPolicyDocumentGuidance")
def guidance(policy_id: PublicCode, body: PolicyGuideRequest, request: Request, response: Response,
             db: DatabaseSession, user: CurrentUser) -> SuccessResponse[dict]:
    _v08(db, response)
    row = _policy(db, policy_id)
    _check_source(db, user.user_id, row, body)
    url = _official_url(row.apply_url)
    return SuccessResponse(data={
        "documents": [{"name": name, "help_text": "공식 공고에서 제출 기준을 확인해 주세요.", "conditional": None}
                      for name in (row.required_docs or [])],
        "form_fields": [], "steps": [], "missing_fields": [] if row.required_docs else ["documents"],
        "application_url": url, "citations": [_citation(row)], "data_version": row.version,
    }, meta=response_meta(request))


def _profile(db: Session, owner: UUID):
    return db.execute(text("""
        SELECT p.*,c.policy_version,c.granted_at,c.revoked_at
        FROM auth.policy_profiles p JOIN auth.user_consents c USING(user_id,consent_id)
        WHERE p.user_id=:owner AND c.purpose='POLICY' AND c.revoked_at IS NULL
    """), {"owner": owner}).mappings().one_or_none()


def _profile_data(row) -> dict | None:
    return ({field: row[field] for field in PROFILE_FIELDS} |
            {"confirmed_at": row["confirmed_at"], "reconfirm_at": row["reconfirm_at"]}) if row else None


@router.get("/users/me/policy-profile", operation_id="getPolicyProfile")
def get_policy_profile(request: Request, response: Response, db: DatabaseSession, user: CurrentUser) -> SuccessResponse[dict]:
    _v08(db, response)
    row = _profile(db, user.user_id)
    return SuccessResponse(data={"profile": _profile_data(row), "consent": None if row is None else {
        "accepted": True, "version": row["policy_version"], "granted_at": row["granted_at"],
    }}, meta=response_meta(request))


def _revoke(db: Session, owner: UUID) -> None:
    db.execute(text("""
        UPDATE auth.user_consents SET revoked_at=clock_timestamp()
        WHERE user_id=:owner AND purpose='POLICY' AND revoked_at IS NULL
    """), {"owner": owner})


@router.put("/users/me/policy-profile", operation_id="savePolicyProfile")
def save_policy_profile(body: ProfileInput, request: Request, response: Response, db: DatabaseSession,
                        user: CurrentUser) -> SuccessResponse[dict]:
    _v08(db, response)
    owner = user.user_id
    _lock_member(db, owner)
    existing = _profile(db, owner)
    active_version = request.app.state.settings.privacy_version
    needs_consent = (existing is None or existing["policy_version"] != active_version
                     or existing["reconfirm_at"] <= datetime.now(KST))
    if body.consent is not None and (not body.consent.accepted or body.consent.version != active_version):
        raise ApiError(422, "INVALID_CONSENT", "현재 정책 추가 정보 저장에 동의해 주세요.")
    if needs_consent and body.consent is None:
        raise ApiError(422, "CONSENT_REQUIRED", "정책 추가 정보 저장 동의를 확인해 주세요.")
    values = {field: existing[field] if existing else None for field in PROFILE_FIELDS}
    values.update(body.model_dump(exclude={"consent"}, exclude_unset=True))
    if needs_consent:
        _revoke(db, owner)
        consent_id = db.scalar(text("""
            INSERT INTO auth.user_consents(user_id,purpose,policy_version) VALUES (:owner,'POLICY',:version)
            RETURNING consent_id
        """), {"owner": owner, "version": active_version})
    else:
        consent_id = existing["consent_id"]
    columns = ",".join(PROFILE_FIELDS)
    bind_values = ",".join(":" + field for field in PROFILE_FIELDS)
    updates = ",".join(f"{field}=excluded.{field}" for field in PROFILE_FIELDS)
    row = db.execute(text(f"""
        INSERT INTO auth.policy_profiles(user_id,consent_id,{columns},confirmed_at,reconfirm_at)
        VALUES (:owner,:consent,{bind_values},now(),now()+interval '1 year')
        ON CONFLICT(user_id) DO UPDATE SET consent_id=excluded.consent_id,{updates},
            confirmed_at=excluded.confirmed_at,reconfirm_at=excluded.reconfirm_at RETURNING *
    """), values | {"owner": owner, "consent": consent_id}).mappings().one()
    data = _profile_data(row)
    db.commit()
    return SuccessResponse(data={"profile": data}, meta=response_meta(request))


@router.delete("/users/me/policy-profile", status_code=204, operation_id="deletePolicyProfile")
def delete_policy_profile(response: Response, db: DatabaseSession, user: CurrentUser) -> Response:
    _v08(db, response)
    _lock_member(db, user.user_id)
    _revoke(db, user.user_id)
    db.commit()
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


def _evaluate(row, value: str | None) -> str:
    if value in {None, "UNKNOWN"} or not row.operands or row.operator == "MANUAL":
        return "UNKNOWN"
    if row.operator in {"EQ", "IN"}:
        return "MET" if (value == row.operands[0] if row.operator == "EQ" else value in row.operands) else "NOT_MET"
    try:
        actual = Decimal(value)
        bounds = [Decimal(bound) for bound in row.operands]
        if not all(number.is_finite() for number in [actual, *bounds]):
            return "UNKNOWN"
        if row.operator == "GTE" and len(bounds) == 1:
            return "MET" if actual >= bounds[0] else "NOT_MET"
        if row.operator == "LTE" and len(bounds) == 1:
            return "MET" if actual <= bounds[0] else "NOT_MET"
        if row.operator == "BETWEEN" and len(bounds) == 2 and bounds[0] <= bounds[1]:
            return "MET" if bounds[0] <= actual <= bounds[1] else "NOT_MET"
    except (InvalidOperation, TypeError, ValueError):
        pass
    return "UNKNOWN"


@router.post("/policies/{policy_id}/eligibility-check", operation_id="checkPolicyEligibility")
def eligibility(policy_id: PublicCode, body: EligibilityRequest, request: Request, response: Response,
                db: DatabaseSession, user: CurrentUser) -> SuccessResponse[dict]:
    _v08(db, response)
    policy = _policy(db, policy_id)
    _check_source(db, user.user_id, policy, body)
    rules = _conditions(db, policy.policy_id)
    responses = {answer.question_id: answer.value for answer in body.answers}
    identifiers = {str(rule.condition_id) for rule in rules if rule.operator != "MANUAL"}
    if len(responses) != len(body.answers) or not responses.keys() <= identifiers:
        raise ApiError(422, "INVALID_ANSWERS", "이 판본의 질문과 중복 답변을 확인해 주세요.")
    profile = _profile(db, user.user_id) if body.use_saved_profile else None
    if profile and (profile["reconfirm_at"] <= datetime.now(KST)
                    or profile["policy_version"] != request.app.state.settings.privacy_version):
        profile = None
    results = []
    for rule in rules:
        key = str(rule.condition_id)
        value = responses.get(key, profile.get(rule.field_code) if profile else None)
        status = _evaluate(rule, value)
        results.append({"condition_id": key, "question_id": key, "status": status, "reason": rule.description,
                        "missing_fields": [rule.field_code] if status == "UNKNOWN" else [],
                        "verification_hint": rule.locator or "공식 공고의 자격 조건을 확인해 주세요."})
    # The V08 table stores independent predicates. Only a single condition establishes an overall result.
    overall = "UNKNOWN"
    if len(results) == 1 and _public(policy).status in {"OPEN", "ALWAYS_OPEN"}:
        overall = {"MET": "ELIGIBLE", "NOT_MET": "INELIGIBLE", "UNKNOWN": "UNKNOWN"}[results[0]["status"]]
    return SuccessResponse(data={"eligibility": overall, "conditions": results, "citations": [_citation(policy)]},
                           meta=response_meta(request))
