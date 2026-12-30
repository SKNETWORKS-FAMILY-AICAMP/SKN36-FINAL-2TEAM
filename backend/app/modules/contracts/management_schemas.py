from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints

from ..designs.schemas import DesignInput
from .schemas import Clause, FieldName, Fields, Version, VersionTag


ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
Explanation = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200)]


class ContractFields(Fields):
    lease_type: Literal["JEONSE", "MONTHLY_RENT", "MONTHLY", "SEMI_JEONSE"] | None = None
    clauses: Annotated[list[Clause | ShortText], Field(max_length=50)] = Field(default_factory=list)

    def for_review(self) -> Fields:
        values = self.model_dump(exclude={"clauses"})
        if values["lease_type"] == "MONTHLY":
            values["lease_type"] = "MONTHLY_RENT"
        return Fields(**values, clauses=[clause for clause in self.clauses if isinstance(clause, Clause)])


class ContractCreate(DesignInput):
    contract_id: UUID | None = None
    document_id: UUID | None = None
    fields: ContractFields | None = None
    notification_opt_in: Annotated[bool, Field(strict=True)] = False
    item_id: UUID | None = None


class ContractPatch(DesignInput):
    version: Version
    fields: ContractFields | None = None
    notification_opt_in: Annotated[bool, Field(strict=True)] | None = None


class ContractVersion(DesignInput):
    version: Version


class ContractData(DesignInput):
    contract_id: UUID
    fields: ContractFields
    notification_opt_in: bool
    version: int


class SavedContract(DesignInput):
    contract: ContractData


class ContractPage(DesignInput):
    items: list[ContractData]
    next_cursor: str | None


class Job(DesignInput):
    job_id: UUID
    job_type: Literal["CLAUSE_ANALYSIS"] = "CLAUSE_ANALYSIS"
    status: Literal["QUEUED", "RUNNING", "SUCCEEDED"]
    created_at: datetime
    progress: int


class QueuedAnalysis(DesignInput):
    job: Job


class StandardEvidence(DesignInput):
    evidence_id: VersionTag
    title: ShortText
    url: Annotated[str, Field(pattern=r"^https://[^\s]+$", max_length=500)]
    excerpt: Explanation


class ModelFinding(DesignInput):
    title: ShortText
    explanation: Explanation
    check_points: Annotated[list[ShortText], Field(max_length=10)]
    standard_difference: Explanation | None = None
    evidence_ids: Annotated[list[VersionTag], Field(max_length=10)]


class ReviewInput(DesignInput):
    confirmed_fields: Fields
    evidence: list[StandardEvidence]
    field_schema_version: VersionTag
    confirmed_field_version: VersionTag


class ReviewOutput(DesignInput):
    findings: Annotated[list[ModelFinding], Field(max_length=50)]
    missing_fields: Annotated[list[FieldName], Field(max_length=6)]
    review_status: Literal["COMPLETE", "PARTIAL", "UNKNOWN"]
    disclaimer: Explanation


class ClauseExplanation(DesignInput):
    title: ShortText
    explanation: Explanation
    check_points: list[ShortText]
    standard_difference: Explanation | None
    citations: list[StandardEvidence]
    data_status: Literal["AVAILABLE", "NOT_VERIFIED"]


class AnalysisWarning(DesignInput):
    code: str
    message: str


class Analysis(DesignInput):
    analysis_version: int
    stale: bool
    warnings: list[AnalysisWarning]
    clauses: list[ClauseExplanation]


class DocumentAnalysis(Analysis):
    document_version: int


class RegisteredAnalysis(Analysis):
    contract_version: int


class DocumentAnalysisResult(DesignInput):
    analysis: DocumentAnalysis


class RegisteredAnalysisResult(DesignInput):
    analysis: RegisteredAnalysis


class StandardRule(DesignInput):
    field_name: FieldName
    expected_fields: Fields
    evidence: StandardEvidence


class StandardCatalog(DesignInput):
    standard_version: VersionTag
    rules: Annotated[list[StandardRule], Field(min_length=1, max_length=6)]


class ClauseComparison(DesignInput):
    field_name: FieldName
    status: Literal["MATCH", "DIFFERENT", "MISSING"]
    explanation: Explanation
    citations: list[StandardEvidence]


class StandardComparison(DesignInput):
    items: list[ClauseComparison]
    standard_version: VersionTag
    warnings: list[AnalysisWarning]
