from dataclasses import dataclass
import re
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.services.document_ingestion import EMBEDDING_STORAGE_DIMENSIONS, get_embedding_provider
from app.services.embedding_service import (
    EmbeddingProvider,
    EmbeddingProviderError,
    validate_embedding_vectors,
)

_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "did", "do", "does", "for",
    "from", "how", "in", "is", "it", "of", "on", "or", "that", "the", "this",
    "to", "was", "were", "what", "when", "where", "which", "who", "why", "with",
})
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*")
_CODE_TOKEN_RE = re.compile(r"\b[A-Za-z]{2,}-\d+[A-Za-z0-9-]*\b|\b[A-Za-z]+-\d+\b")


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


def _lexical_rerank_bonus(question: str, content: str) -> tuple[float, float]:
    """Return (token_overlap_ratio, exact_code_bonus) without touching any external labels."""
    q_tokens = [t for t in _TOKEN_RE.findall(question.lower()) if t not in _STOPWORDS and len(t) >= 2]
    if not q_tokens:
        return 0.0, 0.0
    c_lower = content.lower()
    c_tokens = set(_TOKEN_RE.findall(c_lower))
    matched = sum(1 for t in q_tokens if t in c_tokens)
    overlap = matched / len(q_tokens)

    # Exact identifier/code match bonus (e.g., ERR-508, B-204, SOP-412, SKU-CONS-1, CAL-9)
    code_bonus = 0.0
    codes = _CODE_TOKEN_RE.findall(question)
    if codes:
        hits = sum(1 for code in codes if code.lower() in c_lower)
        code_bonus = 0.15 * (hits / len(codes))
    return overlap, code_bonus


def retrieve_relevant_chunks(
    db: Session,
    *,
    question: str,
    embedding_provider: EmbeddingProvider | None = None,
    document_ids: list[uuid.UUID] | None = None,
    document_version: int | None = None,
    top_k: int | None = None,
    owner_id: uuid.UUID | None = None,
    use_hybrid: bool | None = None,
    rerank: bool | None = None,
    min_score: float | None = None,
) -> tuple[list[RetrievedChunk], str]:
    """
    Embed the user question and execute a scoped PostgreSQL pgvector + FTS hybrid
    search with deterministic lexical reranking and relevance thresholding.
    """
    embedder = embedding_provider or get_embedding_provider()
    if embedder.dimensions != EMBEDDING_STORAGE_DIMENSIONS:
        raise EmbeddingProviderError(
            "embedding_dimension_mismatch",
            f"Query embedding dimensions ({embedder.dimensions}) do not match storage ({EMBEDDING_STORAGE_DIMENSIONS}).",
            provider=embedder.provider_name,
            model=embedder.model_name,
        )
    embed_res = embedder.embed_texts([question])
    if embed_res.model != embedder.model_name or embed_res.dimensions != EMBEDDING_STORAGE_DIMENSIONS:
        raise EmbeddingProviderError(
            "embedding_dimension_mismatch",
            f"Query embedding result ({embed_res.model}, {embed_res.dimensions}d) do not match expected storage ({embedder.model_name}, {EMBEDDING_STORAGE_DIMENSIONS}d).",
            provider=embedder.provider_name,
            model=embed_res.model,
        )
    validated = validate_embedding_vectors(
        embed_res.vectors,
        expected_count=1,
        expected_dimensions=EMBEDDING_STORAGE_DIMENSIONS,
        provider=embedder.provider_name,
        model=embed_res.model,
    )
    query_vec = validated[0]

    k = top_k if top_k is not None else settings.RAG_DEFAULT_TOP_K
    hybrid_on = settings.RAG_HYBRID_ENABLED if use_hybrid is None else use_hybrid
    rerank_on = settings.RAG_RERANK_ENABLED if rerank is None else rerank
    threshold = settings.RAG_MIN_RELEVANCE_SCORE if min_score is None else min_score

    distance_expr = DocumentChunk.embedding.cosine_distance(query_vec).label("distance")
    fts_expr = (
        func.ts_rank_cd(
            func.to_tsvector("english", DocumentChunk.content),
            func.plainto_tsquery("english", question),
        ).label("fts_rank")
        if hybrid_on
        else func.cast(0.0, type_=DocumentChunk.embedding_dimensions.type).label("fts_rank")
    )

    stmt = (
        select(DocumentChunk, Document.original_filename, distance_expr, fts_expr)
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(
            Document.status == "ready",
            Document.embedding_status == "completed",
            DocumentChunk.embedding.is_not(None),
            DocumentChunk.embedding_model == embedder.model_name,
            DocumentChunk.embedding_dimensions == EMBEDDING_STORAGE_DIMENSIONS,
        )
    )
    if owner_id is not None:
        stmt = stmt.where(Document.owner_id == owner_id)
    if document_ids is not None:
        if not document_ids:
            return [], embedder.model_name
        stmt = stmt.where(DocumentChunk.document_id.in_(document_ids))
    if document_version is not None:
        stmt = stmt.where(DocumentChunk.document_version == document_version)

    candidate_limit = max(k * 4, 20) if (hybrid_on or rerank_on) else k
    stmt = stmt.order_by(distance_expr.asc(), DocumentChunk.chunk_index.asc()).limit(candidate_limit)
    rows = db.execute(stmt).all()

    scored: list[tuple[float, DocumentChunk, str]] = []
    seen_chunk_ids: set[uuid.UUID] = set()
    for chunk, filename, dist, fts_rank in rows:
        if chunk.id in seen_chunk_ids:
            continue
        seen_chunk_ids.add(chunk.id)
        vec_sim = max(-1.0, min(1.0, 1.0 - float(dist)))
        if not hybrid_on and not rerank_on:
            final_score = vec_sim
        else:
            fts_norm = min(1.0, float(fts_rank or 0.0) / 0.4) if hybrid_on else 0.0
            overlap, code_bonus = _lexical_rerank_bonus(question, chunk.content) if rerank_on else (0.0, 0.0)
            if hybrid_on and rerank_on:
                final_score = min(
                    1.0,
                    0.60 * max(0.0, vec_sim) + 0.20 * fts_norm + 0.20 * overlap + code_bonus,
                )
            elif hybrid_on:
                final_score = min(1.0, 0.75 * max(0.0, vec_sim) + 0.25 * fts_norm)
            else:
                final_score = min(1.0, 0.80 * max(0.0, vec_sim) + 0.20 * overlap + code_bonus)

        if final_score < threshold:
            continue
        scored.append((final_score, chunk, filename))

    scored.sort(key=lambda item: (-item[0], item[1].chunk_index))
    results: list[RetrievedChunk] = []
    for final_score, chunk, filename in scored[:k]:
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
                similarity_score=round(final_score, 6),
                embedding_model=chunk.embedding_model or embedder.model_name,
            )
        )

    return results, embedder.model_name
