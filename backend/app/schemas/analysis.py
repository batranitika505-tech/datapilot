from datetime import datetime
from enum import Enum
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AnalysisToolName(str, Enum):
    DESCRIPTIVE_STATISTICS = "descriptive_statistics"
    MISSING_VALUE_ANALYSIS = "missing_value_analysis"
    CORRELATION_ANALYSIS = "correlation_analysis"
    GROUP_COMPARISON = "group_comparison"
    DISTRIBUTION_ANALYSIS = "distribution_analysis"
    OUTLIER_DETECTION = "outlier_detection"
    TREND_ANALYSIS = "trend_analysis"
    LINEAR_REGRESSION = "linear_regression"
    ANOMALY_DETECTION = "anomaly_detection"
    FORECASTING = "forecasting"


class AnalysisRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool_name: str = Field(..., min_length=1, max_length=64)
    query_execution_id: UUID | None = None
    investigation_id: UUID | None = None
    columns: list[str] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    parameters: dict[str, Any] = Field(default_factory=dict)

    @field_validator("tool_name")
    @classmethod
    def normalize_tool_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("tool_name must not be empty.")
        return cleaned


class AnalysisRunResponse(BaseModel):
    analysis_id: UUID
    investigation_id: UUID | None = None
    query_execution_id: UUID | None = None
    connection_id: UUID | None = None
    tool_name: str
    analysis_type: str
    method: str
    input_columns: list[str] = Field(default_factory=list)
    parameters: dict[str, Any] = Field(default_factory=dict)
    random_seed: int | None = None
    sample_size: int = 0
    missing_value_policy: str
    status: Literal["completed", "failed", "unsupported"]
    result: dict[str, Any] | None = None
    limitations: list[str] = Field(default_factory=list)
    error_category: str | None = None
    error_message: str | None = None
    created_at: datetime
