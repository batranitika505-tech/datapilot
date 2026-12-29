from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class RAGAskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(..., min_length=1, max_length=2000)
    document_ids: list[UUID] | None = Field(default=None, max_length=25)
    document_version: int | None = Field(default=None, ge=1)
    top_k: int | None = Field(default=None, ge=1, le=20)

    @field_validator("question")
    @classmethod
    def validate_question(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("question must not be empty.")
        return cleaned


class RAGCitationItem(BaseModel):
    document_id: UUID
    document_version: int
    filename: str
    chunk_id: UUID
    chunk_index: int
    page_start: int | None = None
    page_end: int | None = None
    passage: str
    similarity_score: float


class RAGAskResponse(BaseModel):
    question: str
    status: Literal["completed", "insufficient_evidence", "failed"]
    answer: str | None = None
    insufficient_evidence: bool = False
    citations: list[RAGCitationItem] = Field(default_factory=list)
    retrieved_count: int = 0
    limitations: list[str] = Field(default_factory=list)
    embedding_model: str | None = None
    llm_provider: str | None = None
    llm_model: str | None = None
    error_category: str | None = None
    error_message: str | None = None
