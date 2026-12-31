import httpx
from pydantic import Field
from typing import Annotated, Literal
from uuid import uuid4

from ...api.errors import ApiError
from ...config import Settings
from ...integrations.assistant_tools import call_assistant
from ...integrations.model_http import ModelHttpClient
from ..designs.schemas import DesignInput
from .models import ContractDocument
from .schemas import FieldEvidence, FieldName, Fields, ModelFinding, VersionTag
from .storage import document_ref, utc


FIELD_SCHEMA_VERSION = "contract-fields-v1"
MASKING_RULE_VERSION = "contract-mask-v1"


class VerifyInput(DesignInput):
    document_ref: str
    document_version: str
    masking_rule_version: str = MASKING_RULE_VERSION


class Verification(DesignInput):
    decision: Literal["PASS", "REJECT", "REVIEW_REQUIRED"]
    findings: Annotated[list[ModelFinding], Field(max_length=200)]
    reason_codes: Annotated[list[VersionTag], Field(max_length=25)]
    requires_reupload: Annotated[bool, Field(strict=True)]
    approval_eligible: Annotated[bool, Field(strict=True)]
    bbox_format: Literal["NORMALIZED_XYWH"]
    delete_required: Annotated[bool, Field(strict=True)]
    document_version: str
    verification_version: VersionTag


class ExtractInput(DesignInput):
    approved_document_ref: str
    approval_token: str = Field(repr=False)
    document_version: str
    check_version: str
    verification_version: str
    approval_expires_at: str
    approved: Literal[True] = True
    field_schema_version: str = FIELD_SCHEMA_VERSION


class Extraction(DesignInput):
    fields: Fields
    field_evidence: Annotated[list[FieldEvidence], Field(max_length=100)]
    missing_fields: Annotated[list[FieldName], Field(max_length=6)]
    requires_confirmation: Annotated[bool, Field(strict=True)]
    document_version: str


def local_processor_base(settings: Settings) -> httpx.URL | None:
    try:
        url = httpx.URL(settings.contract_processor_url)
    except (httpx.InvalidURL, ValueError):
        return None
    if (url.scheme not in {"http", "https"} or url.host not in {"127.0.0.1", "::1"}
            or url.path != "/" or url.userinfo or url.query or url.fragment or not settings.model_service_token.strip()):
        return None
    return url


class LocalContractProcessor:
    def __init__(self, client: httpx.Client, settings: Settings, base: httpx.URL) -> None:
        self.root = settings.contract_quarantine_dir
        self.verifier = ModelHttpClient(
            client, str(base.copy_with(path="/internal/v1/contracts/verify")), settings.model_service_token,
            timeout_seconds=settings.model_timeout_seconds,
        )
        self.extractor = ModelHttpClient(
            client, str(base.copy_with(path="/internal/v1/contracts/extract")), settings.model_service_token,
            timeout_seconds=settings.model_timeout_seconds,
        )

    def verify(self, document: ContractDocument) -> Verification:
        payload = VerifyInput(
            document_ref=document_ref(self.root, document.document_id), document_version=str(document.document_version),
        )
        result = call_assistant(self.verifier, payload, Verification, str(uuid4()), actor_type="MEMBER")
        return _checked_result(result.status, result.data, payload.document_version)

    def extract(self, document: ContractDocument) -> Extraction:
        if document.approval_token is None or document.verification_version is None:
            raise _invalid_result()
        payload = ExtractInput(
            approved_document_ref=document_ref(self.root, document.document_id),
            approval_token=document.approval_token, document_version=str(document.document_version),
            check_version=str(document.check_version), verification_version=document.verification_version,
            approval_expires_at=utc(document.file_delete_at).isoformat(),
        )
        result = call_assistant(self.extractor, payload, Extraction, str(uuid4()), actor_type="MEMBER")
        extraction = _checked_result(result.status, result.data, payload.document_version)
        _validate_extraction_evidence(extraction)
        return extraction


def _validate_extraction_evidence(extraction: Extraction) -> None:
    present = {
        field for field, value in extraction.fields.model_dump().items()
        if value is not None and value != []
    }
    if present.intersection(extraction.missing_fields) or any(
        evidence.data_status in {"AVAILABLE", "ESTIMATED"} and evidence.field not in present
        for evidence in extraction.field_evidence
    ):
        raise _invalid_result()


def _checked_result[T: (Verification, Extraction)](status: str, data: T | None, document_version: str) -> T:
    if status not in {"OK", "PARTIAL"} or data is None or data.document_version != document_version:
        raise _invalid_result()
    return data


def _invalid_result() -> ApiError:
    return ApiError(502, "INVALID_CONTRACT_MODEL_RESPONSE", "계약서 처리 결과를 확인할 수 없습니다.")
