from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.query import QueryColumnMetadata
from app.schemas.visualization import VisualizationResponse


class CombinedInvestigationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(..., min_length=1, max_length=2000)
    connection_id: UUID | None = None
    document_ids: list[UUID] | None = Field(default=None, max_length=25)
    document_version: int | None = Field(default=None, ge=1)
    investigation_id: UUID | None = None
    title: str | None = Field(default=None, max_length=255)
    top_k: int | None = Field(default=None, ge=1, le=20)
    include_explanation: bool = True
    max_rows: int | None = Field(default=None, ge=1, le=1000)

    @field_validator("question")
    @classmethod
    def validate_question(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("question must not be empty.")
        return cleaned


class EvidenceItem(BaseModel):
    evidence_id: str
    source_type: Literal["sql_result", "document_passage", "visualization"]
    source_id: UUID
    source_version: int | None = None
    source_reference: str
    retrieved_at: datetime
    metadata: dict[str, Any] = Field(default_factory=dict)
    content: dict[str, Any] = Field(default_factory=dict)
    limitations: list[str] = Field(default_factory=list)


class SQLEvidenceSummary(BaseModel):
    query_execution_id: UUID | None = None
    nl_query_id: UUID | None = None
    connection_id: UUID | None = None
    status: Literal["completed", "clarification_required", "unanswerable", "failed", "skipped"]
    generated_sql: str | None = None
    columns: list[QueryColumnMetadata] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    schema_fingerprint: str | None = None
    answer_summary: str | None = None
    error_category: str | None = None
    error_message: str | None = None
    limitations: list[str] = Field(default_factory=list)


class DocumentEvidenceItem(BaseModel):
    document_id: UUID
    document_version: int
    filename: str
    chunk_id: UUID
    chunk_index: int
    page_start: int | None = None
    page_end: int | None = None
    passage: str
    similarity_score: float


class TemporalComparisonResult(BaseModel):
    alignment: Literal[
        "overlapping",
        "document_precedes_sql",
        "document_follows_sql",
        "disjoint",
        "unknown",
    ]
    sql_time_markers: list[str] = Field(default_factory=list)
    document_time_markers: list[str] = Field(default_factory=list)
    note: str


class GroupComparisonResult(BaseModel):
    match_status: Literal["exact_match", "partial_or_ambiguous", "unmatched", "not_applicable"]
    sql_groups: list[str] = Field(default_factory=list)
    matched_groups: list[str] = Field(default_factory=list)
    unmatched_sql_groups: list[str] = Field(default_factory=list)
    note: str


class EvidenceComparisonSummary(BaseModel):
    temporal: TemporalComparisonResult
    groups: GroupComparisonResult
    agreements: list[str] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    verified_observations: list[str] = Field(default_factory=list)
    document_statements: list[str] = Field(default_factory=list)
    possible_explanations: list[str] = Field(default_factory=list)
    unsupported_hypotheses: list[str] = Field(default_factory=list)
    causation_established: bool = False


class CombinedInvestigationResponse(BaseModel):
    combined_id: UUID
    investigation_id: UUID | None = None
    question: str
    status: Literal["completed", "partial", "clarification_required", "unanswerable", "failed"]
    sql_status: Literal["completed", "clarification_required", "unanswerable", "failed", "skipped"]
    document_status: Literal["completed", "insufficient_evidence", "failed", "skipped"]
    summary: str | None = None
    sql_evidence: SQLEvidenceSummary
    document_evidence: list[DocumentEvidenceItem] = Field(default_factory=list)
    evidence_items: list[EvidenceItem] = Field(default_factory=list)
    comparison: EvidenceComparisonSummary
    visualization: VisualizationResponse | None = None
    cited_query_execution_ids: list[UUID] = Field(default_factory=list)
    cited_chunk_ids: list[UUID] = Field(default_factory=list)
    clarification_questions: list[str] = Field(default_factory=list)
    uncertainty: str | None = None
    limitations: list[str] = Field(default_factory=list)
    error_category: str | None = None
    error_message: str | None = None
    created_at: datetime
