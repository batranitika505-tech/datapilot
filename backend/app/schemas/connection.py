from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

SSLMode = Literal["disable", "allow", "prefer", "require", "verify-ca", "verify-full"]


class ConnectionCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    db_type: Literal["postgresql"] = "postgresql"
    host: str = Field(..., min_length=1, max_length=255)
    port: int = Field(default=5432, ge=1, le=65535)
    database_name: str = Field(..., min_length=1, max_length=255)
    username: str = Field(..., min_length=1, max_length=255)
    password: str = Field(..., min_length=1)
    execution_username: str | None = Field(default=None, min_length=1, max_length=255)
    execution_password: str | None = Field(default=None, min_length=1)
    ssl_mode: SSLMode | None = None

    @field_validator("name", "host", "database_name", "username")
    @classmethod
    def strip_non_empty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field must not be blank.")
        return stripped

    @field_validator("execution_username")
    @classmethod
    def strip_non_empty_exec_user(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field must not be blank.")
        return stripped


class ConnectionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    host: str | None = Field(default=None, min_length=1, max_length=255)
    port: int | None = Field(default=None, ge=1, le=65535)
    database_name: str | None = Field(default=None, min_length=1, max_length=255)
    username: str | None = Field(default=None, min_length=1, max_length=255)
    password: str | None = Field(default=None, min_length=1)
    execution_username: str | None = Field(default=None, min_length=1, max_length=255)
    execution_password: str | None = Field(default=None, min_length=1)
    ssl_mode: SSLMode | None = None
    clear_ssl_mode: bool = False

    @field_validator("name", "host", "database_name", "username")
    @classmethod
    def strip_non_empty_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field must not be blank.")
        return stripped


class ConnectionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    db_type: str
    host: str
    port: int
    database_name: str
    username: str
    execution_username: str | None = None
    ssl_mode: str | None
    status: str
    last_tested_at: datetime | None
    last_error_category: str | None
    last_refreshed_at: datetime | None
    schema_fingerprint: str | None
    created_at: datetime
    updated_at: datetime


class ConnectionTestResponse(BaseModel):
    success: bool
    status: str
    error_category: str | None = None
    message: str
    tested_at: datetime
    server_version: str | None = None


class DiscoveredSchemaResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    schema_name: str
    owner: str | None
    is_system: bool
    is_accessible: bool
    description: str | None
    discovered_at: datetime


class DiscoveredTableSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    schema_name: str
    table_name: str
    table_type: str
    owner: str | None
    estimated_rows: int | None
    primary_key_columns: list[str]
    description: str | None
    discovered_at: datetime


class DiscoveredColumnResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    column_name: str
    ordinal_position: int
    data_type: str
    udt_name: str
    is_nullable: bool
    default_expression: str | None
    is_primary_key: bool
    is_foreign_key: bool
    description: str | None


class DiscoveredIndexResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    index_name: str
    is_unique: bool
    is_primary: bool
    index_method: str | None
    columns_or_expressions: list[dict[str, str]]


class DiscoveredRelationshipResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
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


class DiscoveredTableDetail(DiscoveredTableSummary):
    columns: list[DiscoveredColumnResponse]
    indexes: list[DiscoveredIndexResponse]
    outgoing_relationships: list[DiscoveredRelationshipResponse]


class RelationshipChangeResponse(BaseModel):
    constraint_name: str
    source_schema: str
    source_table: str
    source_columns: list[str]
    target_schema: str
    target_table: str
    target_columns: list[str]
    on_update: str
    on_delete: str


class TableDiffResponse(BaseModel):
    table: str
    table_type_changed: bool = False
    old_table_type: str | None = None
    new_table_type: str | None = None
    added_columns: list[str]
    removed_columns: list[str]
    changed_columns: list[str]
    primary_key_changed: bool
    added_indexes: list[str] = Field(default_factory=list)
    removed_indexes: list[str] = Field(default_factory=list)
    modified_indexes: list[str] = Field(default_factory=list)
    indexes_changed: bool


class SchemaDiffResponse(BaseModel):
    added_tables: list[str]
    removed_tables: list[str]
    modified_tables: list[TableDiffResponse]
    added_relationships: list[RelationshipChangeResponse] = Field(default_factory=list)
    removed_relationships: list[RelationshipChangeResponse] = Field(default_factory=list)
    modified_relationships: list[RelationshipChangeResponse] = Field(default_factory=list)


class SchemaRefreshResponse(BaseModel):
    connection_id: UUID
    schema_fingerprint: str
    previous_fingerprint: str | None
    changed: bool
    is_partial: bool
    inaccessible_schemas: list[str]
    preserved_schemas: list[str] = Field(default_factory=list)
    removed_schemas: list[str] = Field(default_factory=list)
    schemas_count: int
    tables_count: int
    relationships_count: int
    refreshed_at: datetime
    diff: SchemaDiffResponse
