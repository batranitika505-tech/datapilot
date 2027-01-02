from datetime import datetime, timezone
import logging
from pathlib import Path
import uuid

from fastapi import UploadFile
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import settings
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.services.document_chunking import DocumentChunkingError, chunk_extracted_document
from app.services.document_extraction import DocumentExtractionError, extract_document_text
from app.services.document_storage import (
    DOCUMENT_UPLOAD_DIR,
    DocumentStorageError,
    remove_stored_document,
    stream_document_to_storage,
)
from app.services.embedding_service import (
    EmbeddingProvider,
    EmbeddingProviderError,
    GeminiEmbeddingProvider,
    validate_embedding_vectors,
)

logger = logging.getLogger(__name__)
EMBEDDING_STORAGE_DIMENSIONS = 1536
_VERSION_INSERT_MAX_ATTEMPTS = 5


class DocumentServiceError(Exception):
    """Base exception for document management and ingestion errors."""

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
        self.message = message


class DocumentNotFoundError(DocumentServiceError):
    """Raised when a requested document does not exist."""


class DocumentValidationError(DocumentServiceError):
    """Raised when document upload, extraction, or chunking fails validation."""


def get_embedding_provider() -> EmbeddingProvider:
    """Return the configured EmbeddingProvider instance."""
    return GeminiEmbeddingProvider()


def _is_version_conflict_integrity_error(exc: IntegrityError) -> bool:
    """Return True only when IntegrityError is caused by uq_documents_owner_filename_version or uq_documents_filename_version."""
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None) if orig is not None else None
    constraint_name = getattr(diag, "constraint_name", None)
    if constraint_name is not None:
        return constraint_name in {"uq_documents_owner_filename_version", "uq_documents_filename_version"}
    msg = str(orig or exc)
    return "uq_documents_owner_filename_version" in msg or "uq_documents_filename_version" in msg


def upload_and_ingest_document(
    db: Session,
    *,
    upload_file: UploadFile,
    title: str | None = None,
    embedding_provider: EmbeddingProvider | None = None,
    storage_dir: Path | None = None,
    owner_id: uuid.UUID | None = None,
) -> Document:
    """
    Stream upload to disk, create versioned Document record, extract text,
    chunk deterministically, generate embeddings in bounded batches, and
    persist DocumentChunks in PostgreSQL.
    """
    target_dir = storage_dir if storage_dir is not None else DOCUMENT_UPLOAD_DIR
    try:
        stored = stream_document_to_storage(upload_file, target_dir=target_dir)
    except DocumentStorageError as exc:
        raise DocumentValidationError(exc.category, exc.message) from exc

    # Determine next version for original_filename with bounded retry on concurrent IntegrityError
    doc: Document | None = None
    for attempt in range(1, _VERSION_INSERT_MAX_ATTEMPTS + 1):
        latest_stmt = select(Document).where(Document.original_filename == stored.original_filename)
        if owner_id is not None:
            latest_stmt = latest_stmt.where(Document.owner_id == owner_id)
        else:
            latest_stmt = latest_stmt.where(Document.owner_id.is_(None))
        latest_doc = db.execute(
            latest_stmt.order_by(Document.version.desc()).limit(1)
        ).scalar_one_or_none()

        next_version = (latest_doc.version + 1) if latest_doc is not None else 1
        parent_id = latest_doc.id if latest_doc is not None else None

        candidate = Document(
            id=stored.document_id,
            owner_id=owner_id,
            original_filename=stored.original_filename,
            storage_key=stored.storage_key,
            mime_type=stored.mime_type,
            file_extension=stored.extension,
            file_size_bytes=stored.file_size_bytes,
            checksum_sha256=stored.checksum_sha256,
            version=next_version,
            parent_document_id=parent_id,
            title=title.strip() if title and title.strip() else stored.original_filename,
            status="processing",
            extraction_status="pending",
            embedding_status="pending",
        )
        try:
            db.add(candidate)
            db.commit()
            db.refresh(candidate)
            doc = candidate
            break
        except IntegrityError as exc:
            db.rollback()
            if not _is_version_conflict_integrity_error(exc):
                remove_stored_document(stored.storage_key, target_dir=target_dir)
                raise DocumentServiceError(
                    "database_error",
                    "Failed to persist document metadata due to integrity constraint.",
                ) from exc
            if attempt >= _VERSION_INSERT_MAX_ATTEMPTS:
                remove_stored_document(stored.storage_key, target_dir=target_dir)
                raise DocumentServiceError(
                    "database_error",
                    "Failed to allocate unique document version after concurrent uploads.",
                ) from exc
        except SQLAlchemyError as exc:
            db.rollback()
            remove_stored_document(stored.storage_key, target_dir=target_dir)
            raise DocumentServiceError("database_error", "Failed to persist document metadata.") from exc
    assert doc is not None

    # 1. Extract text
    try:
        extracted = extract_document_text(stored.file_path, stored.extension)
        doc.extraction_status = "completed"
        doc.page_count = extracted.page_count
        doc.extraction_metadata_json = {
            "library": extracted.library_name,
            "library_version": extracted.library_version,
            "extracted_at": datetime.now(timezone.utc).isoformat(),
            "page_count": extracted.page_count,
            "total_chars": extracted.total_chars,
            "chunk_size": settings.DOCUMENT_CHUNK_SIZE,
            "chunk_overlap": settings.DOCUMENT_CHUNK_OVERLAP,
            "warnings": extracted.warnings,
        }
    except DocumentExtractionError as exc:
        doc.status = "failed"
        doc.extraction_status = "failed"
        doc.error_category = exc.category
        doc.error_message = exc.message
        db.commit()
        db.refresh(doc)
        return doc

    # 2. Chunk deterministically
    try:
        chunks = chunk_extracted_document(extracted)
    except DocumentChunkingError as exc:
        doc.status = "failed"
        doc.extraction_status = "failed"
        doc.error_category = exc.category
        doc.error_message = exc.message
        db.commit()
        db.refresh(doc)
        return doc

    # 3. Generate embeddings in bounded batches and validate storage-compatible vectors
    try:
        active_embedder = embedding_provider or get_embedding_provider()
        if active_embedder.dimensions != EMBEDDING_STORAGE_DIMENSIONS:
            raise EmbeddingProviderError(
                "embedding_dimension_mismatch",
                f"Configured embedding dimensions ({active_embedder.dimensions}) do not match storage ({EMBEDDING_STORAGE_DIMENSIONS}).",
                provider=active_embedder.provider_name,
                model=active_embedder.model_name,
            )
        embed_result = active_embedder.embed_texts([c.content for c in chunks])
        if embed_result.dimensions != EMBEDDING_STORAGE_DIMENSIONS:
            raise EmbeddingProviderError(
                "embedding_dimension_mismatch",
                f"Expected {EMBEDDING_STORAGE_DIMENSIONS} embedding dimensions, got {embed_result.dimensions}.",
                provider=active_embedder.provider_name,
                model=embed_result.model,
            )
        validated_vectors = validate_embedding_vectors(
            embed_result.vectors,
            expected_count=len(chunks),
            expected_dimensions=EMBEDDING_STORAGE_DIMENSIONS,
            provider=active_embedder.provider_name,
            model=embed_result.model,
        )
    except EmbeddingProviderError as exc:
        doc.status = "failed"
        doc.embedding_status = "failed"
        doc.error_category = exc.category
        doc.error_message = exc.message
        db.commit()
        db.refresh(doc)
        return doc

    # 4. Persist chunks + embeddings atomically and mark document ready
    try:
        for chunk_rec, vec in zip(chunks, validated_vectors):
            db.add(
                DocumentChunk(
                    document_id=doc.id,
                    document_version=doc.version,
                    chunk_index=chunk_rec.chunk_index,
                    page_start=chunk_rec.page_start,
                    page_end=chunk_rec.page_end,
                    char_start=chunk_rec.char_start,
                    char_end=chunk_rec.char_end,
                    content=chunk_rec.content,
                    embedding_model=embed_result.model,
                    embedding_dimensions=embed_result.dimensions,
                    embedding=vec,
                )
            )
        doc.chunk_count = len(chunks)
        doc.embedding_model = embed_result.model
        doc.embedding_dimensions = embed_result.dimensions
        doc.embedding_status = "completed"
        doc.status = "ready"
        doc.error_category = None
        doc.error_message = None
        db.commit()
        db.refresh(doc)
        return doc
    except SQLAlchemyError as exc:
        db.rollback()
        doc_fresh = db.get(Document, doc.id)
        if doc_fresh is not None:
            doc_fresh.status = "failed"
            doc_fresh.embedding_status = "failed"
            doc_fresh.error_category = "database_error"
            doc_fresh.error_message = "Failed to persist document chunks and embeddings."
            db.commit()
            db.refresh(doc_fresh)
            return doc_fresh
        raise DocumentServiceError("database_error", "Failed to persist document chunks.") from exc


def list_documents(
    db: Session,
    *,
    status: str | None = None,
    limit: int = 20,
    offset: int = 0,
    owner_id: uuid.UUID | None = None,
) -> tuple[list[Document], int]:
    filters = []
    if owner_id is not None:
        filters.append(Document.owner_id == owner_id)
    if status is not None:
        filters.append(Document.status == status)
    total = int(db.execute(select(func.count(Document.id)).where(*filters)).scalar_one())
    items = list(
        db.execute(
            select(Document)
            .where(*filters)
            .order_by(Document.created_at.desc(), Document.id.desc())
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    return items, total


def get_document(
    db: Session, document_id: uuid.UUID, *, owner_id: uuid.UUID | None = None
) -> Document:
    doc = db.get(Document, document_id)
    if doc is None or (owner_id is not None and doc.owner_id != owner_id):
        raise DocumentNotFoundError("not_found", "Document not found.")
    return doc


def list_document_versions(
    db: Session, document_id: uuid.UUID, *, owner_id: uuid.UUID | None = None
) -> list[Document]:
    doc = get_document(db, document_id, owner_id=owner_id)
    stmt = select(Document).where(Document.original_filename == doc.original_filename)
    if doc.owner_id is not None:
        stmt = stmt.where(Document.owner_id == doc.owner_id)
    else:
        stmt = stmt.where(Document.owner_id.is_(None))
    return list(
        db.execute(stmt.order_by(Document.version.desc()))
        .scalars()
        .all()
    )


def list_document_chunks(
    db: Session,
    document_id: uuid.UUID,
    *,
    limit: int = 50,
    offset: int = 0,
    owner_id: uuid.UUID | None = None,
) -> tuple[Document, list[DocumentChunk], int]:
    doc = get_document(db, document_id, owner_id=owner_id)
    total = int(
        db.execute(
            select(func.count(DocumentChunk.id)).where(DocumentChunk.document_id == document_id)
        ).scalar_one()
    )
    items = list(
        db.execute(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document_id)
            .order_by(DocumentChunk.chunk_index.asc())
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    return doc, items, total


def delete_document(
    db: Session,
    document_id: uuid.UUID,
    *,
    storage_dir: Path | None = None,
    owner_id: uuid.UUID | None = None,
) -> None:
    doc = get_document(db, document_id, owner_id=owner_id)
    storage_key = doc.storage_key
    try:
        db.delete(doc)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise DocumentServiceError("database_error", "Failed to delete document.") from exc
    remove_stored_document(storage_key, target_dir=storage_dir)
