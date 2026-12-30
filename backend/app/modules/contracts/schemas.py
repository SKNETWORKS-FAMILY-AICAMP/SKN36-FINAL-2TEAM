from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BeforeValidator, Field, model_validator

from ..designs.schemas import DesignInput, Won


Version = Annotated[int, Field(strict=True, ge=1)]
VersionTag = Annotated[str, Field(pattern=r"^[A-Za-z0-9._-]{1,80}$")]
Fraction = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
ReviewKind = Literal["NAME", "ADDRESS", "SIGNATURE", "STAMP"]
FindingKind = Literal["NAME", "ADDRESS", "SIGNATURE", "STAMP", "RESIDENT_NUMBER", "PHONE", "ACCOUNT_NUMBER"]
FieldName = Literal["lease_type", "deposit", "monthly_rent", "start_date", "end_date", "clauses"]
Status = Literal[
    "CHECK_QUEUED", "CHECK_RUNNING", "REVIEW_REQUIRED", "CHECK_PASSED", "APPROVED",
    "EXTRACT_QUEUED", "FIELDS_READY", "REJECTED_DELETED", "EXPIRED_DELETED", "DELETE_PENDING",
]


def _require_true(value: object) -> bool:
    if value is not True:
        raise ValueError("explicit confirmation is required")
    return True


ExplicitApproval = Annotated[Literal[True], BeforeValidator(_require_true)]


class DocumentConsent(DesignInput):
    accepted: ExplicitApproval
    version: VersionTag


class DocumentQueued(DesignInput):
    document_id: UUID
    document_status: Literal["CHECK_QUEUED"] = "CHECK_QUEUED"


class DocumentStatus(DesignInput):
    document_id: UUID
    document_status: Status
    document_version: int
    review_expires_at: datetime | None
    file_delete_at: datetime


class Box(DesignInput):
    x: Fraction
    y: Fraction
    width: Annotated[Fraction, Field(gt=0)]
    height: Annotated[Fraction, Field(gt=0)]

    @model_validator(mode="after")
    def inside_page(self):
        if self.x + self.width > 1 or self.y + self.height > 1:
            raise ValueError("bbox must be within the page")
        return self


class Location(DesignInput):
    page_no: Version
    bbox: Box


class ModelFinding(Location):
    kind: FindingKind
    finding_id: UUID | None = None


class PublicFinding(Location):
    finding_id: UUID
    kind: ReviewKind
    verification_status: Literal["REVIEW_REQUIRED", "NOT_PERSONAL_INFO"]


class MaskStatus(DesignInput):
    document_status: Status
    verification_status: Literal["PENDING", "REVIEW_REQUIRED", "PASSED", "REJECTED"]
    findings: list[PublicFinding]
    check_version: int
    review_expires_at: datetime | None


class Decision(DesignInput):
    finding_id: UUID
    decision: Literal["NOT_PERSONAL_INFO"]


class ApproveMask(DesignInput):
    check_version: Version
    decisions: Annotated[list[Decision], Field(max_length=200)]
    approved: ExplicitApproval


class MaskApproved(DesignInput):
    document_status: Literal["APPROVED"] = "APPROVED"
    verification_status: Literal["PASSED"] = "PASSED"
    approved: Literal[True] = True
    file_delete_at: datetime


class StartExtraction(DesignInput):
    check_version: Version


class ExtractionQueued(DesignInput):
    document_status: Literal["EXTRACT_QUEUED"] = "EXTRACT_QUEUED"
    document_version: int
    verification_status: Literal["PASSED"] = "PASSED"
    approved: Literal[True] = True


class Clause(DesignInput):
    kind: Literal["REPAIR", "RESTORATION", "EARLY_TERMINATION", "MAINTENANCE_FEE", "OTHER"]
    amount_won: Won | None = None
    notice_days: Annotated[int, Field(strict=True, ge=0, le=3650)] | None = None


class Fields(DesignInput):
    lease_type: Literal["JEONSE", "MONTHLY_RENT", "SEMI_JEONSE"] | None = None
    deposit: Won | None = None
    monthly_rent: Won | None = None
    start_date: date | None = None
    end_date: date | None = None
    clauses: Annotated[list[Clause], Field(max_length=50)] = Field(default_factory=list)

    @model_validator(mode="after")
    def ordered_dates(self):
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("contract dates must be ordered")
        return self


class FieldEvidence(Location):
    field: FieldName
    data_status: Literal["AVAILABLE", "ESTIMATED", "MISSING_DATA"]


class UpdateFields(DesignInput):
    version: Version
    fields: Fields
    confirmed: Annotated[bool, Field(strict=True)]


class DocumentFields(DesignInput):
    fields: Fields
    version: int
    confirmed: bool
    document_version: int
    field_evidence: list[FieldEvidence]
    field_schema_version: str
