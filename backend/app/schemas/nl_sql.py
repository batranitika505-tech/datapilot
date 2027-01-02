from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.context import AmbiguityWarning
from app.schemas.query import QueryColumnMetadata, SQLParamScalar
from app.schemas.visualization import VisualizationResponse


class NLSQLAskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connection_id: UUID
    investigation_id: UUID | None = None
    question: str = Field(..., min_length=1, max_length=2000)
    include_explanation: bool = True
    max_tables: int | None = Field(default=None, ge=1, le=50)
    max_columns: int | None = Field(default=None, ge=1, le=500)
    max_correction_attempts: int | None = Field(default=None, ge=0, le=5)
    max_rows: int | None = Field(default=None, ge=1, le=1000)
    has_document_scope: bool = False

    @field_validator("question")
    @classmethod
    def validate_question(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("question must not be empty.")
        return cleaned


class NLSQLContextSummary(BaseModel):
    relevant_schemas: list[str] = []
    selected_tables: list[str] = []
    join_paths_used: list[str] = []
    metrics_used: list[str] = []
    terms_used: list[str] = []
    ambiguities: list[AmbiguityWarning] = []
    truncated: bool = False


class NLSQLInterpretationSummary(BaseModel):
    intent: str
    normalized_question: str
    requires_clarification: bool
    is_answerable: bool
    requested_metrics: list[str] = []
    requested_dimensions: list[str] = []
    time_range_expression: str | None = None
    resolved_date_range: dict[str, Any] | None = None


class NLSQLTokenUsage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    latency_ms: int = 0


class NLSQLAskResponse(BaseModel):
    nl_query_id: UUID
    connection_id: UUID
    investigation_id: UUID | None = None
    question: str
    status: Literal["completed", "clarification_required", "unanswerable", "failed"]
    interpretation: NLSQLInterpretationSummary | None = None
    context_summary: NLSQLContextSummary | None = None
    relevant_tables: list[str] = []
    relevant_columns: list[str] = []
    generated_sql: str | None = None
    sql_parameters: list[SQLParamScalar] | None = None
    sql_explanation: str | None = None
    answer_summary: str | None = None
    assumptions: list[str] = []
    limitations: list[str] = []
    confidence: Literal["high", "medium", "low"] | None = None
    clarification_questions: list[str] = []
    columns: list[QueryColumnMetadata] = []
    rows: list[list[Any]] = []
    row_count: int = 0
    truncated: bool = False
    retry_count: int = 0
    query_execution_id: UUID | None = None
    duration_ms: int | None = None
    llm_provider: str | None = None
    llm_model: str | None = None
    token_usage: NLSQLTokenUsage | None = None
    visualization: VisualizationResponse | None = None
    error_category: str | None = None
    error_message: str | None = None
