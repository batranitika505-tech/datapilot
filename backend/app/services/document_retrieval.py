from dataclasses import dataclass
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.services.document_ingestion import get_embedding_provider
from app.services.embedding_service import EmbeddingProvider


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_version: int
    filename: str
    chunk_index: int
    page_start: int | None
    page_end: int | None
    content: str
    similarity_score: float
    embedding_model: str


def retrieve_relevant_chunks(
    db: Session,
    *,
    question: str,
    embedding_provider: EmbeddingProvider | None = None,
    document_ids: list[uuid.UUID] | None = None,
    document_version: int | None = None,
    top_k: int | None = None,
) -> tuple[list[RetrievedChunk], str]:
    """
    Embed the user question and execute a scoped PostgreSQL pgvector cosine similarity
    search against ready documents matching the active embedding model.
    """
    embedder = embedding_provider or get_embedding_provider()
    embed_res = embedder.embed_texts([question])
    query_vec = embed_res.vectors[0]

    k = top_k if top_k is not None else settings.RAG_DEFAULT_TOP_K
    distance_expr = DocumentChunk.embedding.cosine_distance(query_vec).label("distance")

    stmt = (
        select(DocumentChunk, Document.original_filename, distance_expr)
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(
            Document.status == "ready",
            Document.embedding_status == "completed",
            DocumentChunk.embedding.is_not(None),
            DocumentChunk.embedding_model == embedder.model_name,
            DocumentChunk.embedding_dimensions == embedder.dimensions,
        )
    )
    if document_ids:
        stmt = stmt.where(DocumentChunk.document_id.in_(document_ids))
    if document_version is not None:
        stmt = stmt.where(DocumentChunk.document_version == document_version)

    stmt = stmt.order_by(distance_expr.asc(), DocumentChunk.chunk_index.asc()).limit(k)
    rows = db.execute(stmt).all()

    results: list[RetrievedChunk] = []
    seen_chunk_ids: set[uuid.UUID] = set()
    for chunk, filename, dist in rows:
        if chunk.id in seen_chunk_ids:
            continue
        seen_chunk_ids.add(chunk.id)
        # Cosine distance in [0, 2]; convert to bounded similarity in [-1, 1]
        sim = max(-1.0, min(1.0, 1.0 - float(dist)))
        results.append(
            RetrievedChunk(
                chunk_id=chunk.id,
                document_id=chunk.document_id,
                document_version=chunk.document_version,
                filename=filename,
                chunk_index=chunk.chunk_index,
                page_start=chunk.page_start,
                page_end=chunk.page_end,
                content=chunk.content,
                similarity_score=round(sim, 6),
                embedding_model=chunk.embedding_model or embedder.model_name,
            )
        )

    return results, embedder.model_name
