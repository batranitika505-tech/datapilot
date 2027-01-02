import json
import uuid

import uuid

from sqlalchemy.orm import Session

from app.config import settings
from app.llm import LLMProvider, LLMProviderError, GeminiProvider
from app.schemas.rag import RAGAskRequest, RAGAskResponse, RAGCitationItem
from app.services.document_retrieval import RetrievedChunk, retrieve_relevant_chunks
from app.services.embedding_service import EmbeddingProvider, EmbeddingProviderError


def get_rag_llm_provider() -> LLMProvider:
    return GeminiProvider()


def _build_bounded_passages(
    chunks: list[RetrievedChunk],
    *,
    max_chars: int,
) -> tuple[list[RetrievedChunk], str, bool]:
    selected: list[RetrievedChunk] = []
    total = 0
    truncated = False
    for ch in chunks:
        c_len = len(ch.content)
        if selected and total + c_len > max_chars:
            truncated = True
            break
        selected.append(ch)
        total += c_len

    payload = [
        {
            "chunk_id": str(ch.chunk_id),
            "document_id": str(ch.document_id),
            "document_version": ch.document_version,
            "filename": ch.filename,
            "chunk_index": ch.chunk_index,
            "page_start": ch.page_start,
            "page_end": ch.page_end,
            "passage": ch.content,
        }
        for ch in selected
    ]
    return selected, json.dumps(payload, ensure_ascii=False), truncated


def ask_documents(
    db: Session,
    *,
    request: RAGAskRequest,
    embedding_provider: EmbeddingProvider | None = None,
    llm_provider: LLMProvider | None = None,
    owner_id: uuid.UUID | None = None,
) -> RAGAskResponse:
    """
    Retrieve relevant document chunks via pgvector, construct a bounded untrusted-data
    context, generate a grounded structured answer, and validate every citation against
    the actually retrieved chunks.
    """
    try:
        retrieved, embed_model = retrieve_relevant_chunks(
            db,
            question=request.question,
            embedding_provider=embedding_provider,
            document_ids=request.document_ids,
            document_version=request.document_version,
            top_k=request.top_k,
            owner_id=owner_id,
        )
    except EmbeddingProviderError as exc:
        return RAGAskResponse(
            question=request.question,
            status="failed",
            insufficient_evidence=True,
            error_category=exc.category,
            error_message=exc.message,
        )

    if not retrieved:
        return RAGAskResponse(
            question=request.question,
            status="insufficient_evidence",
            answer="No matching document passages were found in the available documents.",
            insufficient_evidence=True,
            citations=[],
            retrieved_count=0,
            limitations=["No relevant indexed document chunks matched the requested scope."],
            embedding_model=embed_model,
        )

    bounded_chunks, passages_json, ctx_truncated = _build_bounded_passages(
        retrieved,
        max_chars=settings.RAG_MAX_CONTEXT_CHARS,
    )
    by_chunk_id: dict[str, RetrievedChunk] = {
        str(ch.chunk_id): ch for ch in bounded_chunks
    }

    try:
        active_llm = llm_provider or get_rag_llm_provider()
        llm_res = active_llm.answer_from_documents(
            question=request.question,
            passages_json=passages_json,
        )
    except LLMProviderError as exc:
        return RAGAskResponse(
            question=request.question,
            status="failed",
            insufficient_evidence=True,
            retrieved_count=len(bounded_chunks),
            embedding_model=embed_model,
            llm_provider=exc.provider,
            llm_model=exc.model,
            error_category=exc.category,
            error_message=exc.message,
        )

    parsed = llm_res.parsed
    validated_citations: list[RAGCitationItem] = []
    dropped_invalid_citations = False
    seen_ids: set[str] = set()

    for cid in parsed.cited_chunk_ids:
        if cid in seen_ids:
            continue
        ch = by_chunk_id.get(cid)
        if ch is None:
            dropped_invalid_citations = True
            continue
        seen_ids.add(cid)
        validated_citations.append(
            RAGCitationItem(
                document_id=ch.document_id,
                document_version=ch.document_version,
                filename=ch.filename,
                chunk_id=ch.chunk_id,
                chunk_index=ch.chunk_index,
                page_start=ch.page_start,
                page_end=ch.page_end,
                passage=ch.content,
                similarity_score=ch.similarity_score,
            )
        )

    limitations = list(parsed.limitations)
    if ctx_truncated:
        limitations.append("Retrieved passage context was truncated to RAG_MAX_CONTEXT_CHARS.")
    if dropped_invalid_citations:
        limitations.append("Unverified or non-retrieved citation identifiers were excluded.")

    insufficient = bool(parsed.insufficient_evidence)
    if not insufficient and not validated_citations:
        insufficient = True
        limitations.append("No verifiable source chunk citations remained after validation.")

    status = "insufficient_evidence" if insufficient else "completed"
    return RAGAskResponse(
        question=request.question,
        status=status,
        answer=parsed.answer,
        insufficient_evidence=insufficient,
        citations=validated_citations,
        retrieved_count=len(bounded_chunks),
        limitations=limitations,
        embedding_model=embed_model,
        llm_provider=llm_res.usage.provider,
        llm_model=llm_res.usage.model,
    )
