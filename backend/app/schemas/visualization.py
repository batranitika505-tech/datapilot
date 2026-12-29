from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field


VisualizationStatus = Literal["available", "not_applicable", "empty", "unavailable"]
ChartType = Literal["line", "bar", "scatter", "histogram", "table"]


class VisualizationAxis(BaseModel):
    column: str
    label: str
    data_type: str


class VisualizationSeries(BaseModel):
    key: str
    label: str
    data_type: str = "numeric"


class VisualizationMethodology(BaseModel):
    selection_reason: str
    transformation: str = "None"
    null_handling: str
    point_limit_applied: bool = False
    category_limit_applied: bool = False
    source_query_execution_id: UUID | None = None


class VisualizationResponse(BaseModel):
    status: VisualizationStatus
    chart_type: ChartType | None = None
    title: str | None = None
    description: str | None = None
    x_axis: VisualizationAxis | None = None
    y_axis: VisualizationAxis | None = None
    series: list[VisualizationSeries] = Field(default_factory=list)
    data: list[dict[str, Any]] = Field(default_factory=list)
    methodology: VisualizationMethodology | None = None
    pattern_summary: str | None = None
    limitations: list[str] = Field(default_factory=list)
    fallback_reason: str | None = None
