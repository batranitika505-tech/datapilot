from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.visualization import VisualizationResponse


SQLParamScalar = int | float | bool | str | None


class QueryExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connection_id: UUID | None = None
    investigation_id: UUID | None = None
    sql: str = Field(..., min_length=1)
    parameters: list[SQLParamScalar] | None = Field(default=None, max_length=50)

    @field_validator("sql")
    @classmethod
    def validate_sql_non_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("SQL query must not be empty.")
        return value


class QueryColumnMetadata(BaseModel):
    name: str
    data_type: str | None = None


class RerunEligibility(BaseModel):
    eligible: bool
    reason: str | None = None
    requires_parameters: bool = False
    connection_available: bool = True
    schema_changed: bool | None = None


class QueryRerunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parameters: list[SQLParamScalar] | None = Field(default=None, max_length=50)
    investigation_id: UUID | None = None


class QueryExecutionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    connection_id: UUID | None
    target_type: str
    sql_text: str
    status: str
    columns: list[QueryColumnMetadata]
    rows: list[list[Any]]
    row_count: int
    truncated: bool
    timed_out: bool
    duration_ms: int | None
    started_at: datetime
    completed_at: datetime | None
    error_category: str | None = None
    error_message: str | None = None
    investigation_id: UUID | None = None
    parent_execution_id: UUID | None = None
    natural_language_query_id: UUID | None = None
    query_source: str = "manual"
    original_question: str | None = None
    generated_sql: str | None = None
    executed_sql: str | None = None
    had_parameters: bool = False
    parameter_count: int = 0
    connection_snapshot_json: dict[str, Any] | None = None
    schema_fingerprint: str | None = None
    schema_snapshot_note: str | None = None
    dataset_provenance_json: list[dict[str, Any]] | None = None
    result_size_bytes: int | None = None
    result_snapshot_note: str | None = None
    rerun_eligibility: RerunEligibility | None = None
    visualization: VisualizationResponse | None = None


class QueryHistoryItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    connection_id: UUID | None
    target_type: str
    sql_text: str
    status: str
    row_count: int
    truncated: bool
    timed_out: bool
    duration_ms: int | None
    started_at: datetime
    completed_at: datetime | None
    error_category: str | None = None
    error_message: str | None = None
    investigation_id: UUID | None = None
    parent_execution_id: UUID | None = None
    natural_language_query_id: UUID | None = None
    query_source: str = "manual"
    original_question: str | None = None
    had_parameters: bool = False
    connection_snapshot_json: dict[str, Any] | None = None
    schema_fingerprint: str | None = None
    created_at: datetime


class QueryHistoryResponse(BaseModel):
    items: list[QueryHistoryItem]
    total: int
    limit: int
    offset: int
