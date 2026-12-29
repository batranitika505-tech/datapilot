from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

ALLOWED_IMPORT_POSTGRES_TYPES = frozenset(
    {
        "TEXT",
        "INTEGER",
        "BIGINT",
        "NUMERIC",
        "DOUBLE PRECISION",
        "BOOLEAN",
        "DATE",
        "TIMESTAMP",
        "TIMESTAMPTZ",
        "UUID",
    }
)


class ColumnOverride(BaseModel):
    original_name: str = Field(..., min_length=1, max_length=255)
    normalized_name: str | None = Field(default=None, min_length=1, max_length=63)
    data_type: str | None = None

    @field_validator("data_type")
    @classmethod
    def validate_data_type(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = " ".join(value.strip().upper().split())
        if normalized not in ALLOWED_IMPORT_POSTGRES_TYPES:
            allowed = ", ".join(sorted(ALLOWED_IMPORT_POSTGRES_TYPES))
            raise ValueError(f"Unsupported PostgreSQL type '{value}'. Allowed types: {allowed}")
        return normalized


class ImportPreviewRequest(BaseModel):
    table_name: str | None = Field(default=None, min_length=1, max_length=63)
    column_overrides: list[ColumnOverride] = Field(default_factory=list)


class ImportColumnPreview(BaseModel):
    original_name: str
    normalized_name: str
    ordinal_position: int
    inferred_type: str
    selected_type: str
    nullable: bool
    sample_values: list[str]
    warnings: list[str] = Field(default_factory=list)
    name_transformed: bool = False


class ImportPreviewResponse(BaseModel):
    dataset_id: UUID
    original_filename: str
    destination_schema: str
    proposed_table_name: str
    next_version: int
    total_rows: int
    total_columns: int
    columns: list[ImportColumnPreview]
    warnings: list[str] = Field(default_factory=list)


class ImportExecuteRequest(BaseModel):
    table_name: str | None = Field(default=None, min_length=1, max_length=63)
    column_overrides: list[ColumnOverride] = Field(default_factory=list)


class DatasetImportResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    dataset_id: UUID
    original_filename: str
    destination_database: str
    destination_schema: str
    destination_table: str
    status: str
    import_version: int | None
    import_config: dict[str, Any]
    column_mapping: dict[str, str]
    inferred_types: dict[str, str]
    confirmed_types: dict[str, str]
    source_row_count: int | None
    imported_row_count: int
    imported_column_count: int
    started_at: datetime
    completed_at: datetime | None
    duration_ms: int | None
    failure_category: str | None
    failure_message: str | None
    created_at: datetime
