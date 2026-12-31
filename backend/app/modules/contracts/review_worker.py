from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ...config import Settings
from ...integrations.assistant_tools import call_assistant
from ...integrations.model_http import ModelHttpClient
from ..chats.privacy import mask_personal_text
from .analysis import target_version
from .management_models import ClauseAnalysisJob, LeaseContract
from .management_schemas import (
    AnalysisWarning, ClauseExplanation, ContractFields, ModelFinding, ReviewInput, ReviewOutput,
)
from .models import ContractDocument
from .processor import FIELD_SCHEMA_VERSION
from .standard import load_standard


class ContractReviewer:
    def __init__(self, client: httpx.Client, settings: Settings, base: httpx.URL) -> None:
        self.client = ModelHttpClient(
            client, str(base.copy_with(path="/internal/v1/contracts/review")), settings.model_service_token,
            timeout_seconds=settings.model_timeout_seconds,
        )
        catalog = load_standard(settings.contract_standard_catalog)
        self.evidence = {rule.evidence.evidence_id: rule.evidence for rule in catalog.rules} if catalog else {}

    def review(self, fields: ContractFields, version: int) -> dict:
        payload = ReviewInput(
            confirmed_fields=fields.for_review(), evidence=list(self.evidence.values()),
            field_schema_version=FIELD_SCHEMA_VERSION, confirmed_field_version=str(version),
        )
        result = call_assistant(self.client, payload, ReviewOutput, str(uuid4()), actor_type="MEMBER")
        if result.status not in {"OK", "PARTIAL", "NO_DATA"} or result.data is None:
            raise ApiError(502, "INVALID_CONTRACT_MODEL_RESPONSE", "계약 분석 응답을 확인할 수 없습니다.")
        return self._public_review(fields, result.data, has_review=result.status != "NO_DATA")

    def _public_review(self, fields: ContractFields, data: ReviewOutput, *, has_review: bool) -> dict:
        can_verify = has_review and data.review_status != "UNKNOWN"
        findings = [self._public_finding(finding, can_verify=can_verify) for finding in data.findings]
        warnings = [AnalysisWarning(code="DISCLAIMER", message="분석은 참고용입니다. 필요한 경우 전문가와 상담해 주세요.")]
        if any(isinstance(clause, str) for clause in fields.clauses):
            warnings.append(AnalysisWarning(code="FREE_TEXT_OMITTED", message="직접 입력한 자유문 특약은 분석에 포함되지 않았습니다."))
        if any(clause.data_status == "NOT_VERIFIED" for clause in findings) or not findings:
            warnings.append(AnalysisWarning(code="NOT_VERIFIED", message="일부 계약 항목의 근거를 확인할 수 없습니다."))
        if data.review_status != "COMPLETE" or data.missing_fields:
            warnings.append(AnalysisWarning(code="PARTIAL_REVIEW", message="확정 필드 중 추가 확인이 필요한 항목이 있습니다."))
        return {"clauses": [row.model_dump(mode="json") for row in findings],
                "warnings": [warning.model_dump(mode="json") for warning in warnings]}

    def _public_finding(self, finding: ModelFinding, *, can_verify: bool) -> ClauseExplanation:
        ids = list(dict.fromkeys(finding.evidence_ids))
        if not can_verify or not ids or any(key not in self.evidence for key in ids):
            return ClauseExplanation(
                title="추가 확인이 필요한 특약",
                explanation="검증된 출처가 부족합니다. 계약 조건을 별도로 확인해 주세요.",
                check_points=[], standard_difference=None, citations=[], data_status="NOT_VERIFIED",
            )
        return ClauseExplanation(
            title=mask_personal_text(finding.title),
            explanation=mask_personal_text(finding.explanation),
            check_points=[mask_personal_text(point) for point in finding.check_points],
            standard_difference=mask_personal_text(finding.standard_difference) if finding.standard_difference else None,
            citations=[self.evidence[key] for key in ids], data_status="AVAILABLE",
        )


def _review_fields(db: Session, job: ClauseAnalysisJob) -> ContractFields | None:
    if job.document_id is not None:
        target = db.get(ContractDocument, job.document_id)
        if (target is None or target.owner_id is None or not target.confirmed
                or target.status != "FIELDS_READY" or target.verification_status != "PASSED"):
            return None
    else:
        target = db.get(LeaseContract, job.contract_id)
        if target is None:
            return None
    if target_version(target) != (job.source_version, job.field_version) or target.fields is None:
        return None
    return ContractFields.model_validate(target.fields)


def process_next_analysis(db: Session, reviewer: ContractReviewer) -> bool:
    now = datetime.now(UTC)
    with db.begin():
        job = db.scalar(select(ClauseAnalysisJob).where(or_(
            ClauseAnalysisJob.status == "QUEUED",
            and_(ClauseAnalysisJob.status == "RUNNING", ClauseAnalysisJob.work_until <= now),
        )).order_by(ClauseAnalysisJob.created_at, ClauseAnalysisJob.job_id).limit(1).with_for_update(skip_locked=True))
        if job is None:
            return False
        fields = _review_fields(db, job)
        if fields is None:
            job.status = "FAILED"
            job.work_id = job.work_until = None
            return True
        job_id, version, work_id = job.job_id, job.field_version, uuid4()
        job.status = "RUNNING"
        job.work_id = work_id
        job.work_until = now + timedelta(minutes=2)
    # Release the database lock during the model request.
    try:
        result = reviewer.review(fields, version)
    except ApiError:
        result = None
    with db.begin():
        job = db.get(ClauseAnalysisJob, job_id, with_for_update=True, populate_existing=True)
        if job is not None and job.work_id == work_id:
            job.result = result if _review_fields(db, job) is not None else None
            job.status = "SUCCEEDED" if job.result is not None else "FAILED"
            job.work_until = job.work_id = None
    return True
