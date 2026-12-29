from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SemanticSource = Literal["user_confirmed", "system_inferred"]
SynonymTargetType = Literal["table", "column", "metric", "term"]
BusinessRuleType = Literal[
    "calculation",
    "exclusion",
    "status_mapping",
    "relationship",
    "reporting_period",
    "currency_unit",
    "other",
]


def _strip_required(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be empty.")
    return cleaned


class SynonymCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_type: SynonymTargetType
    schema_name: str | None = None
    table_name: str | None = None
    column_name: str | None = None
    metric_id: UUID | None = None
    term_id: UUID | None = None
    synonym: str = Field(..., min_length=1, max_length=255)
    source: SemanticSource = "user_confirmed"
    is_confirmed: bool = True

    @field_validator("synonym")
    @classmethod
    def validate_synonym(cls, v: str) -> str:
        return _strip_required(v, "synonym")

    @model_validator(mode="after")
    def validate_target_fields(self):
        if self.target_type == "table":
            if not self.schema_name or not self.table_name:
                raise ValueError("schema_name and table_name are required for table synonyms.")
        elif self.target_type == "column":
            if not self.schema_name or not self.table_name or not self.column_name:
                raise ValueError("schema_name, table_name, and column_name are required for column synonyms.")
        elif self.target_type == "metric":
            if self.metric_id is None:
                raise ValueError("metric_id is required for metric synonyms.")
        elif self.target_type == "term":
            if self.term_id is None:
                raise ValueError("term_id is required for term synonyms.")
        return self


class SynonymUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    synonym: str = Field(..., min_length=1, max_length=255)
    is_confirmed: bool | None = None

    @field_validator("synonym")
    @classmethod
    def validate_synonym(cls, v: str) -> str:
        return _strip_required(v, "synonym")


class SynonymResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    connection_id: UUID
    target_type: str
    schema_name: str | None = None
    table_name: str | None = None
    column_name: str | None = None
    metric_id: UUID | None = None
    term_id: UUID | None = None
    synonym: str
    normalized_synonym: str
    source: str
    is_confirmed: bool
    is_stale: bool
    created_at: datetime
    updated_at: datetime


class TableSemanticUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    business_description: str | None = None
    source: SemanticSource = "user_confirmed"
    is_confirmed: bool = True

    @field_validator("business_description")
    @classmethod
    def clean_desc(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        return cleaned if cleaned else None


class TableSemanticResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    connection_id: UUID
    schema_name: str
    table_name: str
    business_description: str | None = None
    source: str
    is_confirmed: bool
    previous_description: str | None = None
    is_stale: bool
    stale_reason: str | None = None
    synonyms: list[SynonymResponse] = []
    created_at: datetime
    updated_at: datetime


class ColumnSemanticUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    business_description: str | None = None
    semantic_classification: str | None = Field(default=None, max_length=64)
    unit_or_format: str | None = Field(default=None, max_length=128)
    source: SemanticSource = "user_confirmed"
    is_confirmed: bool = True

    @field_validator("business_description")
    @classmethod
    def clean_desc(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        return cleaned if cleaned else None


class ColumnSemanticResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    connection_id: UUID
    schema_name: str
    table_name: str
    column_name: str
    business_description: str | None = None
    semantic_classification: str | None = None
    unit_or_format: str | None = None
    source: str
    is_confirmed: bool
    previous_description: str | None = None
    is_stale: bool
    stale_reason: str | None = None
    synonyms: list[SynonymResponse] = []
    created_at: datetime
    updated_at: datetime


class MetricCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=255)
    description: str = Field(..., min_length=1)
    expression: str = Field(..., min_length=1)
    referenced_tables: list[str] = Field(default_factory=list)
    referenced_columns: list[str] = Field(default_factory=list)
    result_data_type: str | None = Field(default=None, max_length=64)
    calculation_notes: str | None = None
    is_active: bool = True

    @field_validator("name", "description", "expression")
    @classmethod
    def validate_required_text(cls, v: str, info) -> str:
        return _strip_required(v, info.field_name)


class MetricUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, min_length=1)
    expression: str | None = Field(default=None, min_length=1)
    referenced_tables: list[str] | None = None
    referenced_columns: list[str] | None = None
    result_data_type: str | None = Field(default=None, max_length=64)
    calculation_notes: str | None = None
    is_active: bool | None = None


class MetricResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    connection_id: UUID
    name: str
    normalized_name: str
    description: str
    expression: str
    referenced_tables: list[str]
    referenced_columns: list[str]
    result_data_type: str | None = None
    calculation_notes: str | None = None
    source: str
    is_confirmed: bool
    is_active: bool
    is_stale: bool
    stale_reason: str | None = None
    previous_definition: dict[str, Any] | None = None
    synonyms: list[SynonymResponse] = []
    created_at: datetime
    updated_at: datetime


class TermCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    term: str = Field(..., min_length=1, max_length=255)
    definition: str = Field(..., min_length=1)
    calculation_notes: str | None = None
    related_tables: list[str] = Field(default_factory=list)
    related_columns: list[str] = Field(default_factory=list)
    related_metric_ids: list[str] = Field(default_factory=list)
    is_active: bool = True

    @field_validator("term", "definition")
    @classmethod
    def validate_required_text(cls, v: str, info) -> str:
        return _strip_required(v, info.field_name)


class TermUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    term: str | None = Field(default=None, min_length=1, max_length=255)
    definition: str | None = Field(default=None, min_length=1)
    calculation_notes: str | None = None
    related_tables: list[str] | None = None
    related_columns: list[str] | None = None
    related_metric_ids: list[str] | None = None
    is_active: bool | None = None


class TermResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    connection_id: UUID
    term: str
    normalized_term: str
    definition: str
    calculation_notes: str | None = None
    related_tables: list[str]
    related_columns: list[str]
    related_metric_ids: list[str]
    source: str
    is_confirmed: bool
    is_active: bool
    is_stale: bool
    stale_reason: str | None = None
    previous_definition: dict[str, Any] | None = None
    synonyms: list[SynonymResponse] = []
    created_at: datetime
    updated_at: datetime


class BusinessRuleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=255)
    rule_type: BusinessRuleType = "calculation"
    description: str = Field(..., min_length=1)
    associated_tables: list[str] = Field(default_factory=list)
    associated_columns: list[str] = Field(default_factory=list)
    rule_metadata: dict[str, Any] | None = None
    is_active: bool = True

    @field_validator("name", "description")
    @classmethod
    def validate_required_text(cls, v: str, info) -> str:
        return _strip_required(v, info.field_name)


class BusinessRuleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    rule_type: BusinessRuleType | None = None
    description: str | None = Field(default=None, min_length=1)
    associated_tables: list[str] | None = None
    associated_columns: list[str] | None = None
    rule_metadata: dict[str, Any] | None = None
    is_active: bool | None = None


class BusinessRuleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    connection_id: UUID
    name: str
    normalized_name: str
    rule_type: str
    description: str
    associated_tables: list[str]
    associated_columns: list[str]
    rule_metadata: dict[str, Any] | None = None
    source: str
    is_confirmed: bool
    is_active: bool
    is_stale: bool
    stale_reason: str | None = None
    previous_definition: dict[str, Any] | None = None
    created_at: datetime
    updated_at: datetime
