from datetime import datetime
from enum import Enum
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class InvestigationRoute(str, Enum):
    SQL_ONLY = "sql_only"
    DOCUMENT_ONLY = "document_only"
    COMBINED_SQL_DOCUMENTS = "combined_sql_documents"
    STATISTICAL_ANALYSIS = "statistical_analysis"
    UNANSWERABLE = "unanswerable"
    CLARIFICATION_REQUIRED = "clarification_required"


class StepType(str, Enum):
    SCHEMA_RETRIEVAL = "schema_retrieval"
    SQL_INVESTIGATION = "sql_investigation"
    DOCUMENT_RETRIEVAL = "document_retrieval"
    COMBINED_EVIDENCE_COMPARISON = "combined_evidence_comparison"
    EVIDENCE_VALIDATION = "evidence_validation"
    STATISTICAL_ANALYSIS = "statistical_analysis"
    REPORT_GENERATION = "report_generation"


InvestigationLifecycleStatus = Literal[
    "active",
    "pending",
    "planning",
    "planned",
    "running",
    "completed",
    "partially_completed",
    "clarification_required",
    "unanswerable",
    "failed",
    "cancelled",
]

StepLifecycleStatus = Literal[
    "pending",
    "running",
    "completed",
    "failed",
    "skipped",
    "blocked",
]


class RouteDecision(BaseModel):
    route: InvestigationRoute
    reason: str
    requires_sql: bool = False
    requires_documents: bool = False
    clarification_questions: list[str] = Field(default_factory=list)
    capability_limitation: str | None = None


class PlannedStepSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_key: str = Field(..., min_length=1, max_length=64)
    step_type: str
    sequence_order: int = Field(..., ge=1)
    description: str = Field(..., min_length=1, max_length=500)
    depends_on: list[str] = Field(default_factory=list)
    required: bool = True
    input_refs: dict[str, Any] = Field(default_factory=dict)


class InvestigationPlanSpec(BaseModel):
    route: InvestigationRoute
    steps: list[PlannedStepSpec] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class OrchestrateInvestigationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(..., min_length=1, max_length=2000)
    title: str | None = Field(default=None, max_length=255)
    connection_id: UUID | None = None
    document_ids: list[UUID] | None = Field(default=None, max_length=25)
    document_version: int | None = Field(default=None, ge=1)
    top_k: int | None = Field(default=None, ge=1, le=20)
    max_rows: int | None = Field(default=None, ge=1, le=1000)
    statistical_tool_available: bool = True

    @field_validator("question")
    @classmethod
    def validate_question(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("question must not be empty.")
        return cleaned


class InvestigationStepAttemptResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    attempt_number: int
    status: str
    error_category: str | None = None
    error_message: str | None = None
    started_at: datetime
    completed_at: datetime | None = None


class InvestigationStepResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    step_key: str
    step_type: str
    sequence_order: int
    description: str
    depends_on: list[str] = Field(default_factory=list)
    required: bool = True
    status: StepLifecycleStatus | str
    attempt_count: int = 0
    result_ref_json: dict[str, Any] | None = None
    error_category: str | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    attempts: list[InvestigationStepAttemptResponse] = Field(default_factory=list)


class InvestigationPlanResponse(BaseModel):
    investigation_id: UUID
    question: str
    route: str
    status: str
    schema_fingerprint: str | None = None
    document_versions_json: dict[str, int] | None = None
    summary: str | None = None
    clarification_questions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    source_drift_warnings: list[str] = Field(default_factory=list)
    cited_chunk_ids: list[UUID] = Field(default_factory=list)
    error_category: str | None = None
    error_message: str | None = None
    steps: list[InvestigationStepResponse] = Field(default_factory=list)


class OrchestratedInvestigationResponse(BaseModel):
    investigation_id: UUID
    question: str
    route: InvestigationRoute
    status: InvestigationLifecycleStatus | str
    summary: str | None = None
    combined_id: UUID | None = None
    query_execution_id: UUID | None = None
    nl_query_id: UUID | None = None
    analysis_id: UUID | None = None
    cited_chunk_ids: list[UUID] = Field(default_factory=list)
    clarification_questions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    source_drift_warnings: list[str] = Field(default_factory=list)
    steps: list[InvestigationStepResponse] = Field(default_factory=list)
    error_category: str | None = None
    error_message: str | None = None
