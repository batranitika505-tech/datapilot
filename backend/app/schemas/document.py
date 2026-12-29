from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    original_filename: str
    mime_type: str
    file_extension: str
    file_size_bytes: int
    checksum_sha256: str
    version: int
    parent_document_id: UUID | None = None
    title: str | None = None
    status: str
    extraction_status: str
    embedding_status: str
    page_count: int | None = None
    chunk_count: int = 0
    embedding_model: str | None = None
    embedding_dimensions: int | None = None
    extraction_metadata_json: dict[str, Any] | None = None
    error_category: str | None = None
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime


class DocumentListResponse(BaseModel):
    items: list[DocumentResponse]
    total: int
    limit: int
    offset: int


class DocumentChunkResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    document_id: UUID
    document_version: int
    chunk_index: int
    page_start: int | None = None
    page_end: int | None = None
    char_start: int
    char_end: int
    content: str
    embedding_model: str | None = None
    embedding_dimensions: int | None = None
    created_at: datetime


class DocumentChunkListResponse(BaseModel):
    document_id: UUID
    document_version: int
    items: list[DocumentChunkResponse] = Field(default_factory=list)
    total: int
    limit: int
    offset: int
