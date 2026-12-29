import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session

from app.database import get_db
from app.llm import LLMProvider
from app.schemas.document import (
    DocumentChunkListResponse,
    DocumentChunkResponse,
    DocumentListResponse,
    DocumentResponse,
)
from app.schemas.rag import RAGAskRequest, RAGAskResponse
from app.services import document_ingestion as doc_service
from app.services import rag_service
from app.services.document_ingestion import (
    DocumentNotFoundError,
    DocumentServiceError,
    DocumentValidationError,
)
from app.services.embedding_service import EmbeddingProvider

router = APIRouter(
    prefix="/api/documents",
    tags=["Documents"],
)


def get_doc_embedding_provider() -> EmbeddingProvider | None:
    """FastAPI dependency hook for injecting an EmbeddingProvider in tests."""
    return None


def get_doc_llm_provider() -> LLMProvider | None:
    """FastAPI dependency hook for injecting an LLMProvider in tests."""
    return None


@router.post("", response_model=DocumentResponse, status_code=201)
def upload_document(
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    db: Session = Depends(get_db),
    embedding_provider: EmbeddingProvider | None = Depends(get_doc_embedding_provider),
):
    try:
        return doc_service.upload_and_ingest_document(
            db,
            upload_file=file,
            title=title,
            embedding_provider=embedding_provider,
        )
    except DocumentValidationError as exc:
        status_code = 413 if exc.category == "file_too_large" else 400
        raise HTTPException(status_code=status_code, detail=exc.message)
    except DocumentServiceError as exc:
        raise HTTPException(status_code=500, detail=exc.message)
    finally:
        file.file.close()


@router.get("", response_model=DocumentListResponse)
def list_documents(
    status: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    items, total = doc_service.list_documents(db, status=status, limit=limit, offset=offset)
    return DocumentListResponse(
        items=[DocumentResponse.model_validate(d) for d in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{document_id}", response_model=DocumentResponse)
def get_document(
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
):
    try:
        return doc_service.get_document(db, document_id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message)


@router.get("/{document_id}/versions", response_model=list[DocumentResponse])
def get_document_versions(
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
):
    try:
        versions = doc_service.list_document_versions(db, document_id)
        return [DocumentResponse.model_validate(v) for v in versions]
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message)


@router.get("/{document_id}/chunks", response_model=DocumentChunkListResponse)
def get_document_chunks(
    document_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    try:
        doc, items, total = doc_service.list_document_chunks(
            db, document_id, limit=limit, offset=offset
        )
        return DocumentChunkListResponse(
            document_id=doc.id,
            document_version=doc.version,
            items=[DocumentChunkResponse.model_validate(c) for c in items],
            total=total,
            limit=limit,
            offset=offset,
        )
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message)


@router.delete("/{document_id}", status_code=204)
def delete_document(
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
):
    try:
        doc_service.delete_document(db, document_id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message)
    except DocumentServiceError as exc:
        raise HTTPException(status_code=500, detail=exc.message)


@router.post("/{document_id}/ask", response_model=RAGAskResponse)
def ask_single_document(
    document_id: uuid.UUID,
    payload: RAGAskRequest,
    db: Session = Depends(get_db),
    embedding_provider: EmbeddingProvider | None = Depends(get_doc_embedding_provider),
    llm_provider: LLMProvider | None = Depends(get_doc_llm_provider),
):
    try:
        doc_service.get_document(db, document_id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message)

    scoped_req = payload.model_copy(update={"document_ids": [document_id]})
    return rag_service.ask_documents(
        db,
        request=scoped_req,
        embedding_provider=embedding_provider,
        llm_provider=llm_provider,
    )
