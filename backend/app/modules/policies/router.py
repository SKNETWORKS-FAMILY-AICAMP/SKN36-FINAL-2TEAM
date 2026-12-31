from datetime import date, datetime
from hashlib import sha256
from json import dumps
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field, HttpUrl, StringConstraints
from pydantic import ValidationError
from sqlalchemy import text

from ...api.dependencies import BearerCredentials, DatabaseSession, get_access_identity, get_current_user
from ...api.errors import ApiError, ErrorResponse, SuccessResponse, response_meta
from ...db.v08 import uses_v08
from ...integrations.assistant_tools import call_assistant
from ..chats.privacy import mask_personal_text
from ..designs.schemas import DesignInput
from ..market_comparison.router import KST
from ..recommendations.repository import owned_completed_job_for_item
from ..regions.pagination import InvalidCursor, decode_cursor, encode_cursor
from ..regions.region_codes import seoul_region_codes
from ..regions.router import check_region_rate_limit


router = APIRouter(prefix="/policies", tags=["policies"], dependencies=[Depends(check_region_rate_limit)])
PolicyStatus = Literal["UPCOMING", "OPEN", "CLOSED", "ALWAYS_OPEN", "UNKNOWN"]
PublicText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
DataVersion = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
TOP_K = 100


class PolicySearchInput(DesignInput):
    query: str
    region_code: str | None
    as_of_date: date
    top_k: int = TOP_K
    age_band: str | None


class PolicyCandidate(BaseModel):
    policy_id: PublicText
    title: PublicText
    status: PolicyStatus = "UNKNOWN"
    source_url: HttpUrl
    age_match: Literal["MET", "NOT_MET", "UNKNOWN"] = "UNKNOWN"
    category: PublicText
    region: PublicText
    start_date: date | None = None
    deadline: date | None = None
    benefit_summary: PublicText
    region_scope: Literal["SEOUL", "DISTRICT"]


class PolicyEvidence(BaseModel):
    url: HttpUrl
    effective_date: date | None = None


class PolicySearchOutput(DesignInput):
    policies: Annotated[list[PolicyCandidate], Field(max_length=TOP_K)]
    evidence: Annotated[list[PolicyEvidence], Field(max_length=TOP_K * 4)]
    data_version: DataVersion


class PublicPolicy(PolicyCandidate):
    data_version: DataVersion


class PolicyPage(DesignInput):
    data_version: DataVersion
    policies: list[PublicPolicy]
    next_cursor: str | None = None


@router.get("", operation_id="listPolicies", openapi_extra={"security": [{}]},
            responses={code: {"model": ErrorResponse} for code in (401, 404, 422, 429, 502, 503, 504)})
def list_policies(
    request: Request, response: Response, db: DatabaseSession, credentials: BearerCredentials,
    region_code: Annotated[str | None, Query(pattern=r"^(11|11[0-9]{3})$")] = None,
    age_band: Annotated[str | None, Query(pattern=r"^[0-9]{2}(?:[-_][0-9]{2}|\+)$")] = None,
    q: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    status: PolicyStatus | None = None,
    cursor: Annotated[str | None, Query(min_length=1, max_length=512)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    item_id: UUID | None = None,
) -> SuccessResponse[PolicyPage]:
    region_code = _resolve_policy_region(request, db, credentials, region_code, item_id)
    if age_band is not None:
        age_band = age_band.replace("_", "-")
        if "-" in age_band and int(age_band[:2]) > int(age_band[-2:]):
            raise ApiError(422, "INVALID_AGE_BAND", "연령대의 시작과 끝을 확인해 주세요.")

    as_of = datetime.now(KST).date()
    if uses_v08(db):
        output = _read_published(db, region_code, q)
        policies = _public_policies(output, as_of, status, age_band)
        fingerprint = dumps([region_code, age_band, q, status, str(item_id), as_of.isoformat(),
                             [(policy.policy_id, policy.data_version) for policy in policies]])
        data = _paginate_policies(policies, output.data_version, fingerprint, cursor, limit,
                                  request.app.state.settings.jwt_secret)
        response.headers["Cache-Control"] = "no-store"
        return SuccessResponse(data=data, meta=response_meta(request))

    provider = request.app.state.public_policy_model
    if provider is None:
        raise ApiError(503, "MODEL_PROVIDER_UNAVAILABLE", "청년 주거정책 검색 서비스가 준비되지 않았습니다.")
    query = mask_personal_text((q or "").strip()) or "청년 주거정책"
    result = call_assistant(
        provider, PolicySearchInput(query=query, region_code=region_code, age_band=age_band, as_of_date=as_of),
        PolicySearchOutput, request.state.request_id, actor_type="MEMBER" if item_id is not None else "GUEST",
    )
    if result.status not in {"OK", "PARTIAL", "NO_DATA"} or result.data is None:
        raise _invalid_policies()
    output = result.data
    if result.status == "NO_DATA" and output.policies:
        raise _invalid_policies()
    policies = _public_policies(output, as_of, status, age_band)
    fingerprint = dumps([region_code, age_band, query, status, str(item_id), as_of.isoformat(),
                         [policy.policy_id for policy in policies]])
    data = _paginate_policies(policies, output.data_version, fingerprint, cursor, limit,
                              request.app.state.settings.jwt_secret)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


def _resolve_policy_region(
    request: Request, db: DatabaseSession, credentials: BearerCredentials,
    region_code: str | None, item_id: UUID | None,
) -> str | None:
    if item_id is not None:
        identity = get_access_identity(request, credentials)
        if region_code is not None:
            raise ApiError(422, "CONFLICTING_REGION_INPUT", "지역 코드와 추천 항목 중 하나를 선택해 주세요.")
        user = get_current_user(db, identity)
        if uses_v08(db):
            dong = db.scalar(text("""
                SELECT dong FROM reco.published WHERE user_id=:owner AND item_id=:item LIMIT 1
            """), {"owner": user.user_id, "item": item_id})
            if dong is None:
                raise ApiError(404, "ITEM_NOT_FOUND", "추천 결과를 찾을 수 없습니다.")
            region_code = dong[:5]
        else:
            job = owned_completed_job_for_item(db, user.user_id, item_id)
            if job is None:
                raise ApiError(404, "ITEM_NOT_FOUND", "추천 결과를 찾을 수 없습니다.")
            region_code = job.result["details"][str(item_id)]["item"]["admin_dong_id"][:5]
    if region_code not in {None, "11"} and region_code not in seoul_region_codes()["SIGUNGU"]:
        raise ApiError(422, "INVALID_REGION_CODE", "서울 지역 코드를 확인해 주세요.")
    return region_code


def _paginate_policies(
    policies: list[PublicPolicy], data_version: str, fingerprint: str,
    cursor: str | None, limit: int, secret: str,
) -> PolicyPage:
    audience = f"policy-list:{data_version}"
    page = 1
    if cursor is not None:
        try:
            page, _ = decode_cursor(cursor, fingerprint, limit, audience, secret, {"policies"},
                                    max_page=(len(policies) + limit - 1) // limit)
        except InvalidCursor:
            raise ApiError(422, "INVALID_CURSOR", "정책 목록을 처음부터 다시 조회해 주세요.") from None
    offset = (page - 1) * limit
    next_cursor = None
    if len(policies) > offset + limit:
        next_cursor = encode_cursor(fingerprint, limit, audience, secret, page + 1, "policies")
    return PolicyPage(data_version=data_version, policies=policies[offset:offset + limit], next_cursor=next_cursor)


def _public_policies(
    output: PolicySearchOutput, as_of: date, status: PolicyStatus | None, age_band: str | None,
) -> list[PublicPolicy]:
    official_urls = {row.url for row in output.evidence if row.effective_date is None or row.effective_date <= as_of}
    policies = []
    seen = set()
    for row in output.policies:
        if (
            row.policy_id in seen or row.source_url not in official_urls or row.source_url.scheme != "https"
            or row.source_url.username or row.source_url.password
            or (row.start_date and row.deadline and row.start_date > row.deadline)
            or (row.status == "ALWAYS_OPEN" and row.deadline is not None)
        ):
            raise _invalid_policies()
        seen.add(row.policy_id)
        current_status = _policy_status(row, as_of)
        if status is not None and current_status != status:
            continue
        if age_band is not None and row.age_match == "NOT_MET":
            continue
        policies.append(PublicPolicy(**row.model_dump(exclude={"status", "age_match"}), data_version=output.data_version,
                                     status=current_status, age_match=row.age_match if age_band else "UNKNOWN"))
    return policies


def _policy_status(row: PolicyCandidate, as_of: date) -> PolicyStatus:
    if row.start_date is not None and row.start_date > as_of:
        return "UPCOMING"
    if row.deadline is not None and row.deadline < as_of:
        return "CLOSED"
    if row.status != "ALWAYS_OPEN" and (row.start_date is not None or row.deadline is not None):
        return "OPEN"
    return row.status


def _invalid_policies() -> ApiError:
    return ApiError(502, "INVALID_POLICY_DATA", "청년 주거정책의 출처와 모집 정보를 확인할 수 없습니다.")


def _read_published(db: DatabaseSession, region_code: str | None, query: str | None) -> PolicySearchOutput:
    rows = db.execute(text("""
        SELECT DISTINCT ON (policy_key) policy_key,version,title,summary,source_uri,category,
               region_scope,region_codes,opens_on,closes_on,period_status
        FROM policy.published
        WHERE (display_placement IS NULL OR display_placement='CARD')
          AND (CAST(:region AS text) IS NULL OR :region='11' OR region_scope IN ('NATION','SEOUL_COMMON')
               OR EXISTS(SELECT 1 FROM unnest(region_codes) AS code WHERE left(code,5)=:region))
          AND (CAST(:query AS text) IS NULL OR strpos(lower(title || ' ' || summary),lower(:query))>0)
        ORDER BY policy_key,published_at DESC,policy_id DESC
        LIMIT :limit
    """), {"region": region_code, "query": query, "limit": TOP_K}).all()
    policies = []
    evidence = []
    for row in rows:
        try:
            item = PolicyCandidate(
                policy_id=row.policy_key, title=row.title, source_url=row.source_uri,
                category=row.category or "SUPPORT", region="서울" if row.region_scope != "NATION" else "전국",
                region_scope="DISTRICT" if row.region_scope == "DISTRICT" else "SEOUL",
                start_date=row.opens_on, deadline=row.closes_on, benefit_summary=row.summary,
            )
        except ValidationError:
            raise _invalid_policies() from None
        policies.append(item)
        evidence.append(PolicyEvidence(url=item.source_url))
    version = "v08:" + sha256(dumps([(row.policy_key, row.version) for row in rows]).encode()).hexdigest()
    return PolicySearchOutput(policies=policies, evidence=evidence, data_version=version)
