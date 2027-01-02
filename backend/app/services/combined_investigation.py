from datetime import datetime, timezone
import json
import logging
import uuid

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import settings
from app.llm import LLMProvider, LLMProviderError, GeminiProvider
from app.models.combined_investigation import CombinedInvestigation
from app.models.investigation import Investigation
from app.models.query_execution import QueryExecution
from app.schemas.combined_investigation import (
    CombinedInvestigationRequest,
    CombinedInvestigationResponse,
    DocumentEvidenceItem,
    EvidenceComparisonSummary,
    EvidenceItem,
    SQLEvidenceSummary,
)
from app.schemas.nl_sql import NLSQLAskRequest
from app.services.connection import get_connection
from app.services.document_retrieval import retrieve_relevant_chunks
from app.services.embedding_service import EmbeddingProvider, EmbeddingProviderError
from app.services.evidence_comparison import compare_sql_and_document_evidence
from app.services.investigation import InvestigationNotFoundError
from app.services.nl_sql import (
    NLSQLConfigurationError,
    NLSQLValidationError,
    ask_natural_language_question,
)

logger = logging.getLogger(__name__)


class CombinedInvestigationError(Exception):
    """Base exception for Phase 11 combined investigation errors."""

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
        self.message = message


class CombinedInvestigationNotFoundError(CombinedInvestigationError):
    """Raised when a combined investigation record does not exist."""


class CombinedInvestigationValidationError(CombinedInvestigationError):
    """Raised on invalid combined investigation scope or inputs."""


def get_combined_llm_provider() -> LLMProvider:
    return GeminiProvider()


def run_combined_investigation(
    db: Session,
    *,
    request: CombinedInvestigationRequest,
    llm_provider: LLMProvider | None = None,
    embedding_provider: EmbeddingProvider | None = None,
    owner_id: uuid.UUID | None = None,
) -> CombinedInvestigationResponse:
    """
    Coordinate Phase 7 NL-to-SQL, Phase 10 pgvector document retrieval,
    deterministic evidence comparison, bounded LLM synthesis, and persistence.
    """
    if request.connection_id is None and request.document_ids == []:
        raise CombinedInvestigationValidationError(
            "empty_scope",
            "At least one structured connection or document scope must be permitted.",
        )

    if request.connection_id is not None:
        get_connection(db, request.connection_id, owner_id=owner_id)

    investigation_id = request.investigation_id
    if investigation_id is not None:
        inv = db.get(Investigation, investigation_id)
        if inv is None or (owner_id is not None and inv.owner_id != owner_id):
            raise InvestigationNotFoundError("Investigation not found.")
    else:
        inv = Investigation(
            owner_id=owner_id,
            title=(request.title.strip() if request.title and request.title.strip() else request.question[:120]),
            original_question=request.question,
            connection_id=request.connection_id,
            status="active",
        )
        db.add(inv)
        db.commit()
        db.refresh(inv)
        investigation_id = inv.id

    now = datetime.now(timezone.utc)
    combined_id = uuid.uuid4()
    limitations: list[str] = []
    evidence_items: list[EvidenceItem] = []

    # 1. Structured SQL evidence via Phase 7/5/9
    visualization = None
    clarification_questions: list[str] = []
    if request.connection_id is not None:
        nl_req = NLSQLAskRequest(
            connection_id=request.connection_id,
            investigation_id=investigation_id,
            question=request.question,
            include_explanation=request.include_explanation,
            max_rows=request.max_rows,
            has_document_scope=(request.document_ids != []),
        )
        try:
            nl_res = ask_natural_language_question(
                db, request=nl_req, provider=llm_provider, owner_id=owner_id
            )
            schema_fp: str | None = None
            if nl_res.query_execution_id is not None:
                qe_row = db.get(QueryExecution, nl_res.query_execution_id)
                if qe_row is not None:
                    schema_fp = qe_row.schema_fingerprint
            sql_ev = SQLEvidenceSummary(
                query_execution_id=nl_res.query_execution_id,
                nl_query_id=nl_res.nl_query_id,
                connection_id=nl_res.connection_id,
                status=nl_res.status,
                generated_sql=nl_res.generated_sql,
                columns=nl_res.columns,
                rows=nl_res.rows,
                row_count=nl_res.row_count,
                truncated=nl_res.truncated,
                schema_fingerprint=schema_fp,
                answer_summary=nl_res.answer_summary,
                error_category=nl_res.error_category,
                error_message=nl_res.error_message,
                limitations=nl_res.limitations,
            )
            clarification_questions.extend(nl_res.clarification_questions)
            visualization = nl_res.visualization
            limitations.extend(nl_res.limitations)

            if nl_res.query_execution_id is not None:
                evidence_items.append(
                    EvidenceItem(
                        evidence_id=f"sql:{nl_res.query_execution_id}",
                        source_type="sql_result",
                        source_id=nl_res.query_execution_id,
                        source_version=None,
                        source_reference=schema_fp or str(nl_res.connection_id),
                        retrieved_at=now,
                        metadata={
                            "nl_query_id": str(nl_res.nl_query_id),
                            "row_count": nl_res.row_count,
                            "truncated": nl_res.truncated,
                        },
                        content={
                            "sql": nl_res.generated_sql,
                            "columns": [c.model_dump() for c in nl_res.columns],
                            "rows": nl_res.rows[:50],
                        },
                        limitations=nl_res.limitations,
                    )
                )
                if visualization is not None:
                    evidence_items.append(
                        EvidenceItem(
                            evidence_id=f"viz:{nl_res.query_execution_id}",
                            source_type="visualization",
                            source_id=nl_res.query_execution_id,
                            source_version=None,
                            source_reference=f"chart:{visualization.chart_type}",
                            retrieved_at=now,
                            metadata={"chart_type": visualization.chart_type},
                            content={"title": visualization.title, "summary": visualization.pattern_summary},
                        )
                    )
        except (NLSQLConfigurationError, NLSQLValidationError) as exc:
            msg = f"SQL investigation failed ({exc.category}): {exc.message}"
            sql_ev = SQLEvidenceSummary(
                connection_id=request.connection_id,
                status="failed",
                error_category=exc.category,
                error_message=exc.message,
                limitations=[msg],
            )
            limitations.append(msg)
    else:
        sql_ev = SQLEvidenceSummary(
            status="skipped",
            limitations=["No database connection_id was supplied; structured SQL was skipped."],
        )
        limitations.extend(sql_ev.limitations)

    # 2. Unstructured document evidence via Phase 10
    doc_ev: list[DocumentEvidenceItem] = []
    doc_error_cat: str | None = None
    doc_error_msg: str | None = None

    if request.document_ids == []:
        doc_status = "skipped"
        limitations.append("Explicit empty document_ids list provided; document retrieval was skipped.")
    else:
        try:
            retrieved_chunks, _embed_model = retrieve_relevant_chunks(
                db,
                question=request.question,
                embedding_provider=embedding_provider,
                document_ids=request.document_ids,
                document_version=request.document_version,
                top_k=request.top_k,
                owner_id=owner_id,
            )
            if retrieved_chunks:
                doc_status = "completed"
                for ch in retrieved_chunks:
                    doc_item = DocumentEvidenceItem(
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
                    doc_ev.append(doc_item)
                    page_str = f"p. {ch.page_start}" if ch.page_start is not None else "no page"
                    evidence_items.append(
                        EvidenceItem(
                            evidence_id=f"doc:{ch.chunk_id}",
                            source_type="document_passage",
                            source_id=ch.document_id,
                            source_version=ch.document_version,
                            source_reference=f"{ch.filename}#chunk_{ch.chunk_index} ({page_str})",
                            retrieved_at=now,
                            metadata={
                                "chunk_id": str(ch.chunk_id),
                                "chunk_index": ch.chunk_index,
                                "page_start": ch.page_start,
                                "page_end": ch.page_end,
                                "similarity_score": ch.similarity_score,
                            },
                            content={"passage": ch.content},
                        )
                    )
            else:
                doc_status = "insufficient_evidence"
                limitations.append("No relevant ready document passages matched the requested scope.")
        except EmbeddingProviderError as exc:
            doc_status = "failed"
            doc_error_cat = exc.category
            doc_error_msg = exc.message
            limitations.append(f"Document retrieval failed ({exc.category}): {exc.message}")

    # 3. Deterministic comparison
    comparison: EvidenceComparisonSummary = compare_sql_and_document_evidence(
        sql_evidence=sql_ev,
        document_evidence=doc_ev,
    )

    # 4. Grounded LLM synthesis + strict citation/SQL-ID validation
    summary_text: str | None = None
    uncertainty_text: str | None = None
    cited_sql_ids: list[uuid.UUID] = []
    cited_chunk_ids: list[uuid.UUID] = []

    has_sql_data = sql_ev.status == "completed"
    has_doc_data = len(doc_ev) > 0

    if has_sql_data or has_doc_data:
        bounded_docs = []
        char_budget = 0
        for d in doc_ev:
            if bounded_docs and char_budget + len(d.passage) > settings.RAG_MAX_CONTEXT_CHARS:
                limitations.append("Document evidence passed to synthesis was bounded by RAG_MAX_CONTEXT_CHARS.")
                break
            char_budget += len(d.passage)
            bounded_docs.append(
                {
                    "chunk_id": str(d.chunk_id),
                    "document_id": str(d.document_id),
                    "document_version": d.document_version,
                    "filename": d.filename,
                    "page_start": d.page_start,
                    "page_end": d.page_end,
                    "passage": d.passage,
                }
            )

        evidence_payload = {
            "sql_evidence": {
                "query_execution_id": str(sql_ev.query_execution_id) if sql_ev.query_execution_id else None,
                "status": sql_ev.status,
                "sql": sql_ev.generated_sql,
                "columns": [c.model_dump() for c in sql_ev.columns],
                "rows": sql_ev.rows[:30],
                "row_count": sql_ev.row_count,
                "schema_fingerprint": sql_ev.schema_fingerprint,
            },
            "document_evidence": bounded_docs,
            "deterministic_comparison": comparison.model_dump(),
        }

        try:
            active_llm = llm_provider or get_combined_llm_provider()
            synth_res = active_llm.synthesize_combined_investigation(
                question=request.question,
                evidence_json=json.dumps(evidence_payload, default=str, ensure_ascii=False),
            )
            parsed = synth_res.parsed
            summary_text = parsed.summary
            uncertainty_text = parsed.uncertainty

            # Validate SQL execution IDs
            valid_sql_id = str(sql_ev.query_execution_id) if sql_ev.query_execution_id else None
            dropped_sql = False
            for raw_sid in parsed.cited_query_execution_ids:
                if valid_sql_id is not None and raw_sid == valid_sql_id:
                    if sql_ev.query_execution_id not in cited_sql_ids:
                        cited_sql_ids.append(sql_ev.query_execution_id)
                else:
                    dropped_sql = True
            if dropped_sql:
                limitations.append("Unverified SQL execution IDs in model synthesis were excluded.")

            # Validate document chunk IDs
            valid_chunks = {str(d.chunk_id): d.chunk_id for d in doc_ev}
            dropped_chunk = False
            for raw_cid in parsed.cited_chunk_ids:
                matched_cid = valid_chunks.get(raw_cid)
                if matched_cid is not None:
                    if matched_cid not in cited_chunk_ids:
                        cited_chunk_ids.append(matched_cid)
                else:
                    dropped_chunk = True
            if dropped_chunk:
                limitations.append("Unverified document chunk IDs in model synthesis were excluded.")

            # Merge non-causation-violating explanations/hypotheses
            comparison.agreements = list(dict.fromkeys([*comparison.agreements, *parsed.agreements]))
            comparison.contradictions = list(dict.fromkeys([*comparison.contradictions, *parsed.contradictions]))
            comparison.possible_explanations = list(parsed.possible_explanations)
            comparison.unsupported_hypotheses = list(parsed.unsupported_hypotheses)

            if parsed.causation_established:
                # Temporal/associative evidence cannot establish causation alone
                comparison.causation_established = False
                limitations.append(
                    "Causation cannot be established solely from observational SQL results and document notes."
                )
            limitations.extend(parsed.limitations)
        except LLMProviderError as exc:
            limitations.append(f"Combined synthesis unavailable ({exc.category}): {exc.message}")
            summary_text = sql_ev.answer_summary or "Evidence retrieved, but LLM synthesis failed."

    # 5. Compute overall status honestly
    sql_requested = request.connection_id is not None
    doc_requested = request.document_ids != []

    if sql_ev.status == "clarification_required" and not has_doc_data:
        overall_status = "clarification_required"
    elif (not sql_requested or sql_ev.status == "failed") and (not doc_requested or doc_status == "failed"):
        overall_status = "failed"
    elif (sql_requested and sql_ev.status in ("failed", "unanswerable")) and has_doc_data:
        overall_status = "partial"
    elif (doc_requested and doc_status in ("failed", "insufficient_evidence")) and has_sql_data:
        overall_status = "partial"
    elif (not sql_requested or has_sql_data) and (not doc_requested or has_doc_data):
        overall_status = "completed"
    else:
        overall_status = "unanswerable"

    dedup_limitations = list(dict.fromkeys(limitations))
    err_cat = sql_ev.error_category or doc_error_cat if overall_status in ("failed", "partial") else None
    err_msg = sql_ev.error_message or doc_error_msg if overall_status in ("failed", "partial") else None

    response = CombinedInvestigationResponse(
        combined_id=combined_id,
        investigation_id=investigation_id,
        question=request.question,
        status=overall_status,
        sql_status=sql_ev.status,
        document_status=doc_status,
        summary=summary_text,
        sql_evidence=sql_ev,
        document_evidence=doc_ev,
        evidence_items=evidence_items,
        comparison=comparison,
        visualization=visualization,
        cited_query_execution_ids=cited_sql_ids,
        cited_chunk_ids=cited_chunk_ids,
        clarification_questions=clarification_questions,
        uncertainty=uncertainty_text,
        limitations=dedup_limitations,
        error_category=err_cat,
        error_message=err_msg,
        created_at=now,
    )

    record = CombinedInvestigation(
        id=combined_id,
        owner_id=owner_id,
        investigation_id=investigation_id,
        connection_id=request.connection_id,
        query_execution_id=sql_ev.query_execution_id,
        nl_query_id=sql_ev.nl_query_id,
        question=request.question,
        status=overall_status,
        sql_status=sql_ev.status,
        document_status=doc_status,
        document_scope_json={
            "document_ids": [str(x) for x in request.document_ids] if request.document_ids is not None else None,
            "document_version": request.document_version,
        },
        response_payload_json=response.model_dump(mode="json"),
        error_category=err_cat,
        error_message=err_msg,
    )
    try:
        db.add(record)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise CombinedInvestigationError("database_error", "Failed to persist combined investigation.") from exc

    return response


def get_combined_investigation(
    db: Session,
    combined_id: uuid.UUID,
    *,
    owner_id: uuid.UUID | None = None,
) -> CombinedInvestigationResponse:
    record = db.get(CombinedInvestigation, combined_id)
    if record is None or (owner_id is not None and record.owner_id != owner_id):
        raise CombinedInvestigationNotFoundError("not_found", "Combined investigation not found.")
    return CombinedInvestigationResponse.model_validate(record.response_payload_json)
