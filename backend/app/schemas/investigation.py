from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.query import QueryHistoryItem


class InvestigationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=1, max_length=255)
    original_question: str | None = Field(default=None, max_length=4000)
    connection_id: UUID | None = None

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be empty.")
        return cleaned


class InvestigationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    original_question: str | None = None
    status: Literal["active", "completed", "archived"] | str
    connection_id: UUID | None = None
    created_at: datetime
    updated_at: datetime
    query_count: int = 0


class InvestigationDetailResponse(InvestigationResponse):
    queries: list[QueryHistoryItem] = []


class InvestigationListResponse(BaseModel):
    items: list[InvestigationResponse]
    total: int
    limit: int
    offset: int
