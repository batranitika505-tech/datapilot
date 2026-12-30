from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

VerificationStatus = Literal[
    "supported",
    "partially_supported",
    "unsupported",
    "contradicted",
    "unverifiable",
    "not_applicable",
]

FindingType = Literal[
    "observation",
    "numerical",
    "statistical",
    "trend",
    "comparison",
    "hypothesis",
    "explanation",
    "recommendation",
]

ISSUE_MISSING_EVIDENCE = "missing_evidence"
ISSUE_INVALID_SOURCE_REFERENCE = "invalid_source_reference"
ISSUE_CROSS_INVESTIGATION_REFERENCE = "cross_investigation_reference"
ISSUE_STALE_SOURCE = "stale_source"
ISSUE_SQL_EXECUTION_FAILED = "sql_execution_failed"
ISSUE_NUMERIC_MISMATCH = "numeric_mismatch"
ISSUE_CITATION_MISMATCH = "citation_mismatch"
ISSUE_INSUFFICIENT_EVIDENCE = "insufficient_evidence"
ISSUE_UNSUPPORTED_EXPLANATION = "unsupported_explanation"
ISSUE_UNSUPPORTED_CAUSAL_INFERENCE = "unsupported_causal_inference"
ISSUE_CONFLICTING_EVIDENCE = "conflicting_evidence"
ISSUE_METHOD_MISMATCH = "method_mismatch"
ISSUE_SAMPLE_SIZE_MISMATCH = "sample_size_mismatch"
ISSUE_UNAVAILABLE_PROVENANCE = "unavailable_provenance"


class DeterministicCheckResult(BaseModel):
    check_type: str
    status: VerificationStatus
    issue_codes: list[str] = Field(default_factory=list)
    detail: str
    source_id: UUID | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class DecomposedClaim(BaseModel):
    claim_text: str
    claim_kind: Literal["observation", "numerical", "explanation", "causal_inference", "hypothesis"]
    status: VerificationStatus
    issue_codes: list[str] = Field(default_factory=list)
    reason: str


class FindingInputItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    finding_text: str = Field(..., min_length=1, max_length=4000)
    finding_type: FindingType = "observation"
    query_execution_ids: list[UUID] = Field(default_factory=list, max_length=20)
    document_chunk_ids: list[UUID] = Field(default_factory=list, max_length=50)
    analysis_run_ids: list[UUID] = Field(default_factory=list, max_length=20)
    claimed_numeric_value: float | None = None
    claimed_previous_value: float | None = None
    claimed_current_value: float | None = None
    is_percentage_change: bool = False
    claimed_method: str | None = None
    claimed_sample_size: int | None = None
    claimed_page_number: int | None = None
    visualization_data: dict[str, Any] | None = None

    @field_validator("finding_text")
    @classmethod
    def validate_text(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("finding_text must not be empty.")
        return cleaned


class VerifyInvestigationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    findings: list[FindingInputItem] = Field(default_factory=list, max_length=25)
    permitted_document_ids: list[UUID] | None = Field(default=None, max_length=50)
    include_semantic_verification: bool = True


class EvidenceRecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    investigation_id: UUID
    evidence_type: str
    query_execution_id: UUID | None = None
    document_chunk_id: UUID | None = None
    analysis_run_id: UUID | None = None
    source_reference: str
    source_timestamp: datetime | None = None
    source_version: int | None = None
    schema_fingerprint: str | None = None
    is_stale: bool = False
    metadata_json: dict[str, Any] | None = None
    created_at: datetime


class FindingEvidenceLinkResponse(BaseModel):
    relationship_type: str
    relevance_order: int
    evidence: EvidenceRecordResponse


class VerificationRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    investigation_id: UUID
    finding_id: UUID | None = None
    verification_status: VerificationStatus | str
    issue_codes: list[str] = Field(default_factory=list)
    explanation: str
    decomposed_claims: list[DecomposedClaim] = Field(default_factory=list)
    deterministic_checks: list[DeterministicCheckResult] = Field(default_factory=list)
    semantic_checks: dict[str, Any] | None = None
    limitations: list[str] = Field(default_factory=list)
    verified_at: datetime


class FindingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    investigation_id: UUID
    finding_text: str
    finding_type: str
    original_content: str
    generation_method: str
    confidence: float | None = None
    verification_status: VerificationStatus | str
    provenance_json: dict[str, Any] | None = None
    created_at: datetime


class InvestigationVerificationResponse(BaseModel):
    investigation_id: UUID
    overall_status: VerificationStatus | str
    findings: list[FindingResponse] = Field(default_factory=list)
    verification_runs: list[VerificationRunResponse] = Field(default_factory=list)
    evidence_records: list[EvidenceRecordResponse] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
