from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.semantic import BusinessRuleResponse, MetricResponse, TermResponse


class ColumnContextItem(BaseModel):
    column_name: str
    ordinal_position: int
    data_type: str
    udt_name: str
    is_nullable: bool
    default_expression: str | None = None
    is_primary_key: bool
    is_foreign_key: bool
    db_comment: str | None = None
    business_description: str | None = None
    semantic_classification: str | None = None
    unit_or_format: str | None = None
    synonyms: list[str] = []
    description_source: str | None = None
    is_confirmed: bool = False
    is_stale: bool = False


class IndexContextItem(BaseModel):
    index_name: str
    is_unique: bool
    is_primary: bool
    index_method: str | None = None
    columns_or_expressions: list[Any] = []


class RelationshipContextItem(BaseModel):
    constraint_name: str
    source_schema: str
    source_table: str
    source_columns: list[str]
    target_schema: str
    target_table: str
    target_columns: list[str]
    on_update: str
    on_delete: str
    relationship_type: str


class JoinHopItem(BaseModel):
    source_table: str
    target_table: str
    source_columns: list[str]
    target_columns: list[str]
    constraint_name: str
    direction: Literal["outgoing", "incoming"]


class JoinPathItem(BaseModel):
    source_table: str
    target_table: str
    path_length: int
    score: float
    relationships: list[JoinHopItem]


class TableContextItem(BaseModel):
    schema_name: str
    table_name: str
    full_name: str
    table_type: str
    estimated_rows: int | None = None
    primary_key_columns: list[str] = []
    db_comment: str | None = None
    business_description: str | None = None
    description_source: str | None = None
    is_confirmed: bool = False
    is_stale: bool = False
    synonyms: list[str] = []
    columns: list[ColumnContextItem] = []
    indexes: list[IndexContextItem] = []
    relationships: list[RelationshipContextItem] = []


class AmbiguityWarning(BaseModel):
    identifier: str
    object_type: Literal["table", "column"]
    candidates: list[str]
    message: str


class SchemaSummaryItem(BaseModel):
    schema_name: str
    is_accessible: bool
    description: str | None = None
    table_count: int


class SchemaContextOverview(BaseModel):
    connection_id: UUID
    connection_name: str
    db_type: str
    database_name: str
    schema_fingerprint: str | None = None
    last_refreshed_at: datetime | None = None
    schemas: list[SchemaSummaryItem]
    tables: list[TableContextItem]
    ambiguities: list[AmbiguityWarning] = []
    total_tables: int
    truncated: bool = False


class ContextRetrieveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(..., min_length=1, max_length=2000)
    max_tables: int | None = Field(default=None, ge=1, le=50)
    max_columns: int | None = Field(default=None, ge=1, le=500)
    max_relationships: int | None = Field(default=None, ge=1, le=100)
    max_join_depth: int | None = Field(default=None, ge=1, le=6)
    include_stale: bool = False

    @field_validator("question")
    @classmethod
    def validate_question(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("question must not be empty.")
        return cleaned


class RankedColumnContext(BaseModel):
    schema_name: str
    table_name: str
    column_name: str
    data_type: str
    is_nullable: bool
    is_primary_key: bool
    is_foreign_key: bool
    score: float
    matched_reasons: list[str] = []
    db_comment: str | None = None
    business_description: str | None = None
    semantic_classification: str | None = None
    unit_or_format: str | None = None
    synonyms: list[str] = []
    is_confirmed: bool = False


class RankedTableContext(BaseModel):
    schema_name: str
    table_name: str
    full_name: str
    table_type: str
    score: float
    matched_reasons: list[str] = []
    estimated_rows: int | None = None
    primary_key_columns: list[str] = []
    db_comment: str | None = None
    business_description: str | None = None
    description_source: str | None = None
    is_confirmed: bool = False
    synonyms: list[str] = []
    columns: list[RankedColumnContext] = []


class ContextRetrieveResponse(BaseModel):
    connection_id: UUID
    connection_name: str
    database_name: str
    question: str
    schema_fingerprint: str | None = None
    retrieved_at: datetime
    relevant_schemas: list[str]
    tables: list[RankedTableContext]
    relationships: list[RelationshipContextItem]
    join_paths: list[JoinPathItem]
    metrics: list[MetricResponse]
    terms: list[TermResponse]
    business_rules: list[BusinessRuleResponse]
    ambiguities: list[AmbiguityWarning]
    missing_metadata_warnings: list[str]
    limits: dict[str, int]
    truncated: bool = False
    truncation_reasons: list[str] = []
