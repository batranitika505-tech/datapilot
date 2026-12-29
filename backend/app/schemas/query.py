from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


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
    created_at: datetime


class QueryHistoryResponse(BaseModel):
    items: list[QueryHistoryItem]
    total: int
    limit: int
    offset: int
