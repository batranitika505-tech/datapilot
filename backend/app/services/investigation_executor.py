from datetime import datetime, timedelta, timezone
import json
import logging
import uuid
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import settings
from app.llm import LLMProvider, LLMProviderError, GeminiProvider
from app.models.connection import DatabaseConnection
from app.models.document import Document
from app.models.evidence_verification import VerificationRun
from app.models.investigation import Investigation
from app.models.investigation_step import InvestigationStep, InvestigationStepAttempt
from app.schemas.analysis import AnalysisRunRequest, AnalysisToolName
from app.schemas.combined_investigation import (
    DocumentEvidenceItem,
    SQLEvidenceSummary,
)
from app.schemas.context import ContextRetrieveRequest
from app.schemas.nl_sql import NLSQLAskRequest
from app.schemas.orchestration import (
    InvestigationPlanResponse,
    InvestigationRoute,
    InvestigationStepAttemptResponse,
    InvestigationStepResponse,
    OrchestratedInvestigationResponse,
    OrchestrateInvestigationRequest,
    StepType,
)
from app.schemas.query import QueryColumnMetadata
from app.schemas.rag import RAGAskRequest
from app.schemas.verification import VerifyInvestigationRequest
from app.services import claim_verification
from app.services.analysis_execution import execute_analysis_run
from app.services.connection import get_connection
from app.services.context_retrieval import retrieve_context_for_question
from app.services.document_retrieval import retrieve_relevant_chunks
from app.services.embedding_service import EmbeddingProvider, EmbeddingProviderError
from app.services.evidence_comparison import compare_sql_and_document_evidence
from app.services.investigation import InvestigationNotFoundError
from app.services.investigation_planner import build_investigation_plan
from app.services.nl_sql import (
    NLSQLConfigurationError,
    NLSQLValidationError,
    ask_natural_language_question,
)
from app.services.question_router import route_investigation_question
from app.services.rag_service import ask_documents

logger = logging.getLogger(__name__)

MAX_STEP_ATTEMPTS = 2
_RETRYABLE_CATEGORIES = frozenset(
    {
        "timeout",
        "network_error",
        "provider_error",
        "rate_limit",
        "database_error",
        "transient_error",
    }
)


class StepExecutionError(Exception):
    """Internal exception raised when a step fails with a category and retryability."""

    def __init__(self, category: str, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.category = category
        self.message = message
        self.retryable = retryable


class InvestigationConflictError(Exception):
    """Raised when concurrent execution already owns an in-progress investigation."""

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
        self.message = message


def _current_schema_fingerprint(db: Session, connection_id: uuid.UUID | None) -> str | None:
    if connection_id is None:
        return None
    row = db.execute(
        select(DatabaseConnection.schema_fingerprint)
        .where(DatabaseConnection.id == connection_id)
        .limit(1)
    ).scalar_one_or_none()
    return row


def _current_document_versions(
    db: Session,
    document_ids: list[uuid.UUID] | None,
) -> dict[str, int]:
    if document_ids == []:
        return {}
    stmt = select(Document.id, Document.version).where(Document.status == "ready")
    if document_ids is not None:
        stmt = stmt.where(Document.id.in_(document_ids))
    rows = db.execute(stmt).all()
    return {str(doc_id): int(ver) for doc_id, ver in rows}


def _to_step_response(step: InvestigationStep) -> InvestigationStepResponse:
    return InvestigationStepResponse(
        id=step.id,
        step_key=step.step_key,
        step_type=step.step_type,
        sequence_order=step.sequence_order,
        description=step.description,
        depends_on=list(step.depends_on_json or []),
        required=step.required,
        status=step.status,
        attempt_count=step.attempt_count,
        result_ref_json=step.result_ref_json,
        error_category=step.error_category,
        error_message=step.error_message,
        started_at=step.started_at,
        completed_at=step.completed_at,
        attempts=[InvestigationStepAttemptResponse.model_validate(a) for a in (step.attempts or [])],
    )


def _execute_single_step(
    db: Session,
    *,
    inv: Investigation,
    step: InvestigationStep,
    plan_meta: dict[str, Any],
    step_outputs: dict[str, dict[str, Any]],
    llm_provider: LLMProvider | None,
    embedding_provider: EmbeddingProvider | None,
) -> dict[str, Any]:
    stype = step.step_type
    question = inv.original_question or inv.title
    conn_id = inv.connection_id
    raw_doc_ids = plan_meta.get("document_ids")
    doc_ids = [uuid.UUID(x) for x in raw_doc_ids] if raw_doc_ids is not None else None
    doc_version = plan_meta.get("document_version")
    top_k = plan_meta.get("top_k")
    max_rows = plan_meta.get("max_rows")

    if stype == StepType.SCHEMA_RETRIEVAL.value:
        if conn_id is None:
            raise StepExecutionError("missing_database_source", "No connection_id configured.")
        ctx = retrieve_context_for_question(
            db,
            conn_id,
            ContextRetrieveRequest(question=question),
        )
        return {
            "selected_tables": [t.full_name for t in ctx.tables],
            "truncated": ctx.truncated,
        }

    if stype == StepType.SQL_INVESTIGATION.value:
        if conn_id is None:
            raise StepExecutionError("missing_database_source", "No connection_id configured.")
        try:
            nl_res = ask_natural_language_question(
                db,
                request=NLSQLAskRequest(
                    connection_id=conn_id,
                    investigation_id=inv.id,
                    question=question,
                    max_rows=max_rows,
                ),
                provider=llm_provider,
                owner_id=inv.owner_id,
            )
        except (NLSQLConfigurationError, NLSQLValidationError) as exc:
            raise StepExecutionError(exc.category, exc.message, retryable=False) from exc
        if nl_res.status == "failed":
            cat = nl_res.error_category or "sql_error"
            raise StepExecutionError(
                cat,
                nl_res.error_message or "SQL investigation failed.",
                retryable=cat in _RETRYABLE_CATEGORIES,
            )
        if nl_res.status in ("unanswerable", "clarification_required"):
            raise StepExecutionError(
                nl_res.status,
                nl_res.answer_summary or "SQL step could not answer question.",
                retryable=False,
            )
        return {
            "query_execution_id": str(nl_res.query_execution_id) if nl_res.query_execution_id else None,
            "nl_query_id": str(nl_res.nl_query_id),
            "generated_sql": nl_res.generated_sql,
            "columns": [c.model_dump() for c in nl_res.columns],
            "rows": nl_res.rows[:50],
            "row_count": nl_res.row_count,
            "answer_summary": nl_res.answer_summary,
            "limitations": nl_res.limitations,
        }

    if stype == StepType.DOCUMENT_RETRIEVAL.value:
        try:
            chunks, embed_model = retrieve_relevant_chunks(
                db,
                question=question,
                embedding_provider=embedding_provider,
                document_ids=doc_ids,
                document_version=doc_version,
                top_k=top_k,
                owner_id=inv.owner_id,
            )
        except EmbeddingProviderError as exc:
            raise StepExecutionError(
                exc.category,
                exc.message,
                retryable=exc.category in _RETRYABLE_CATEGORIES,
            ) from exc
        return {
            "embedding_model": embed_model,
            "chunks": [
                {
                    "document_id": str(ch.document_id),
                    "document_version": ch.document_version,
                    "filename": ch.filename,
                    "chunk_id": str(ch.chunk_id),
                    "chunk_index": ch.chunk_index,
                    "page_start": ch.page_start,
                    "page_end": ch.page_end,
                    "passage": ch.content,
                    "similarity_score": ch.similarity_score,
                }
                for ch in chunks
            ],
        }

    if stype == StepType.COMBINED_EVIDENCE_COMPARISON.value:
        sql_out = step_outputs.get("sql_exec") or {}
        doc_out = step_outputs.get("doc_retrieve") or {}
        sql_ev = SQLEvidenceSummary(
            query_execution_id=uuid.UUID(sql_out["query_execution_id"]) if sql_out.get("query_execution_id") else None,
            status="completed" if sql_out else "failed",
            columns=[QueryColumnMetadata.model_validate(c) for c in sql_out.get("columns", [])],
            rows=sql_out.get("rows", []),
            row_count=int(sql_out.get("row_count", 0)),
        )
        doc_ev = [DocumentEvidenceItem.model_validate(c) for c in doc_out.get("chunks", [])]
        cmp_res = compare_sql_and_document_evidence(sql_evidence=sql_ev, document_evidence=doc_ev)
        return cmp_res.model_dump(mode="json")

    if stype == StepType.EVIDENCE_VALIDATION.value:
        sql_out = step_outputs.get("sql_exec") or {}
        doc_out = step_outputs.get("doc_retrieve") or {}
        return {
            "valid_query_execution_id": sql_out.get("query_execution_id"),
            "valid_chunk_ids": [c["chunk_id"] for c in doc_out.get("chunks", [])],
        }

    if stype == StepType.STATISTICAL_ANALYSIS.value:
        sql_out = step_outputs.get("sql_exec") or {}
        qe_raw = sql_out.get("query_execution_id")
        if not qe_raw:
            raise StepExecutionError(
                "missing_upstream_sql",
                "Statistical analysis requires a completed upstream SQL execution.",
                retryable=False,
            )
        col_defs = sql_out.get("columns", [])
        num_cols: list[str] = []
        cat_cols: list[str] = []
        time_cols: list[str] = []
        for c in col_defs:
            cname = str(c.get("name", ""))
            ctype = str(c.get("data_type") or "").lower()
            if any(t in ctype for t in ("date", "time", "timestamp")):
                time_cols.append(cname)
            elif any(t in ctype for t in ("int", "float", "numeric", "decimal", "double", "real")):
                num_cols.append(cname)
            else:
                cat_cols.append(cname)

        ql = question.lower()
        if "correlation" in ql or "associated" in ql or "related" in ql:
            tool_name = AnalysisToolName.CORRELATION_ANALYSIS.value
            params: dict[str, Any] = {"columns": num_cols[:10], "method": "spearman" if "spearman" in ql else "pearson"}
        elif "outlier" in ql or "z-score" in ql:
            tool_name = AnalysisToolName.OUTLIER_DETECTION.value
            params = {"column": num_cols[0] if num_cols else "", "method": "zscore" if "z-score" in ql else "iqr"}
        elif "anomaly" in ql or "anomalies" in ql or "unusual" in ql:
            tool_name = AnalysisToolName.ANOMALY_DETECTION.value
            params = {"feature_columns": num_cols[:10]}
        elif "regression" in ql:
            tool_name = AnalysisToolName.LINEAR_REGRESSION.value
            params = {
                "target_column": num_cols[-1] if len(num_cols) >= 2 else "",
                "feature_columns": num_cols[:-1] if len(num_cols) >= 2 else [],
            }
        elif "t-test" in ql or "anova" in ql or "kruskal" in ql or "statistically significant" in ql or "group" in ql:
            tool_name = AnalysisToolName.GROUP_COMPARISON.value
            params = {
                "group_column": cat_cols[0] if cat_cols else "",
                "value_column": num_cols[0] if num_cols else "",
            }
        elif "forecast" in ql or "predict future" in ql:
            tool_name = AnalysisToolName.FORECASTING.value
            params = {
                "time_column": time_cols[0] if time_cols else (cat_cols[0] if cat_cols else ""),
                "target_column": num_cols[0] if num_cols else "",
                "horizon": 3,
                "method": "exponential_smoothing",
            }
        elif "trend" in ql:
            tool_name = AnalysisToolName.TREND_ANALYSIS.value
            params = {
                "time_column": time_cols[0] if time_cols else (cat_cols[0] if cat_cols else ""),
                "value_column": num_cols[0] if num_cols else "",
            }
        elif "distribution" in ql or "skewness" in ql or "kurtosis" in ql:
            tool_name = AnalysisToolName.DISTRIBUTION_ANALYSIS.value
            params = {"column": num_cols[0] if num_cols else ""}
        elif "missing" in ql:
            tool_name = AnalysisToolName.MISSING_VALUE_ANALYSIS.value
            params = {"columns": [str(c.get("name", "")) for c in col_defs]}
        else:
            tool_name = AnalysisToolName.DESCRIPTIVE_STATISTICS.value
            params = {"columns": [str(c.get("name", "")) for c in col_defs]}

        analysis_res = execute_analysis_run(
            db,
            request=AnalysisRunRequest(
                tool_name=tool_name,
                query_execution_id=uuid.UUID(qe_raw),
                investigation_id=inv.id,
                parameters=params,
            ),
            owner_id=inv.owner_id,
        )
        if analysis_res.status != "completed":
            raise StepExecutionError(
                analysis_res.error_category or "analysis_error",
                analysis_res.error_message or "Statistical analysis failed.",
                retryable=False,
            )
        return {
            "analysis_id": str(analysis_res.analysis_id),
            "tool_name": analysis_res.tool_name,
            "method": analysis_res.method,
            "sample_size": analysis_res.sample_size,
            "result": analysis_res.result,
            "limitations": analysis_res.limitations,
        }

    if stype == StepType.REPORT_GENERATION.value:
        sql_out = step_outputs.get("sql_exec")
        doc_out = step_outputs.get("doc_retrieve")
        cmp_out = step_outputs.get("compare")
        stat_out = step_outputs.get("stat_analysis")
        limitations: list[str] = []
        cited_chunks = [c["chunk_id"] for c in (doc_out or {}).get("chunks", [])]

        if sql_out and doc_out and cmp_out is not None:
            active_llm = llm_provider or GeminiProvider()
            try:
                synth = active_llm.synthesize_combined_investigation(
                    question=question,
                    evidence_json=json.dumps(
                        {
                            "sql_evidence": sql_out,
                            "document_evidence": (doc_out or {}).get("chunks", []),
                            "deterministic_comparison": cmp_out,
                        },
                        default=str,
                    ),
                )
                valid_cids = set(cited_chunks)
                raw_cids = synth.parsed.cited_chunk_ids
                if any(cid not in valid_cids for cid in raw_cids):
                    limitations.append("Unverified document chunk IDs in model synthesis were excluded.")
                cited_chunks = list(dict.fromkeys(cid for cid in raw_cids if cid in valid_cids))
                summary = synth.parsed.summary
                limitations.extend(synth.parsed.limitations)
            except (LLMProviderError, NotImplementedError) as exc:
                if isinstance(exc, LLMProviderError):
                    limitations.append(f"Synthesis fallback ({exc.category}): {exc.message}")
                summary = sql_out.get("answer_summary") or "Completed SQL and document evidence retrieval."
        elif doc_out and not sql_out:
            chunks_list = doc_out.get("chunks", [])
            if inv.route == InvestigationRoute.COMBINED_SQL_DOCUMENTS.value and chunks_list:
                active_llm = llm_provider or GeminiProvider()
                try:
                    rag_ans = active_llm.answer_from_documents(
                        question=question,
                        passages_json=json.dumps(chunks_list, default=str),
                    )
                    valid_cids = set(cited_chunks)
                    raw_cids = rag_ans.parsed.cited_chunk_ids
                    if any(cid not in valid_cids for cid in raw_cids):
                        limitations.append("Unverified document chunk IDs in model synthesis were excluded.")
                    cited_chunks = list(dict.fromkeys(cid for cid in raw_cids if cid in valid_cids))
                    summary = rag_ans.parsed.answer
                    limitations.extend(rag_ans.parsed.limitations)
                except (LLMProviderError, NotImplementedError) as exc:
                    if isinstance(exc, LLMProviderError):
                        limitations.append(f"Document synthesis fallback ({exc.category}): {exc.message}")
                    summary = "Document evidence retrieved, but SQL investigation failed."
                limitations.append(
                    "SQL investigation failed; partial report reflects retrieved document evidence only."
                )
            else:
                rag_res = ask_documents(
                    db,
                    request=RAGAskRequest(
                        question=question,
                        document_ids=doc_ids,
                        document_version=doc_version,
                        top_k=top_k,
                    ),
                    embedding_provider=embedding_provider,
                    llm_provider=llm_provider,
                )
                summary = rag_res.answer
                cited_chunks = [str(c.chunk_id) for c in rag_res.citations]
                limitations.extend(rag_res.limitations)
        elif stat_out and sql_out:
            summary = (
                f"Completed {stat_out.get('tool_name')} ({stat_out.get('method')}, n={stat_out.get('sample_size')}) "
                f"on SQL execution {sql_out.get('query_execution_id')}."
            )
            limitations.extend(stat_out.get("limitations", []))
            limitations.extend(sql_out.get("limitations", []))
        elif sql_out:
            summary = sql_out.get("answer_summary") or "Completed SQL investigation."
            limitations.extend(sql_out.get("limitations", []))
        else:
            summary = "Insufficient evidence retrieved to generate a grounded report."

        return {
            "summary": summary,
            "query_execution_id": (sql_out or {}).get("query_execution_id"),
            "nl_query_id": (sql_out or {}).get("nl_query_id"),
            "analysis_id": (stat_out or {}).get("analysis_id"),
            "cited_chunk_ids": cited_chunks,
            "limitations": list(dict.fromkeys(limitations)),
        }

    raise StepExecutionError("unsupported_step_type", f"Unsupported step_type '{stype}'.")


def _new_lease_owner() -> str:
    return f"worker:{uuid.uuid4().hex}"


def _claim_investigation_lease(
    db: Session,
    inv: Investigation,
    *,
    lease_owner: str,
    now: datetime,
) -> bool:
    """
    Claim or recover an investigation execution lease.
    Returns True if an expired/abandoned running investigation was recovered.
    Raises InvestigationConflictError if an active lease is held by another worker
    or if the investigation was cancelled.
    """
    if inv.status == "cancelled":
        raise InvestigationConflictError(
            "cancelled",
            "Investigation was cancelled and cannot be resumed.",
        )
    recovered = False
    if inv.status == "running":
        if inv.lease_expires_at is not None and inv.lease_expires_at > now:
            raise InvestigationConflictError(
                "already_running",
                "Investigation is already running in another request.",
            )
        recovered = True
        # Clean up any in-flight step/attempt left in 'running' by the crashed worker
        stale_steps = list(
            db.execute(
                select(InvestigationStep)
                .where(
                    InvestigationStep.investigation_id == inv.id,
                    InvestigationStep.status == "running",
                )
            )
            .scalars()
            .all()
        )
        for st in stale_steps:
            st.status = "failed"
            st.error_category = "interrupted_by_crash"
            st.error_message = "Worker crashed before step completion; recovered after lease expiration."
            st.completed_at = now
            stale_attempts = list(
                db.execute(
                    select(InvestigationStepAttempt).where(
                        InvestigationStepAttempt.step_id == st.id,
                        InvestigationStepAttempt.status == "running",
                    )
                )
                .scalars()
                .all()
            )
            for att in stale_attempts:
                att.status = "failed"
                att.error_category = "interrupted_by_crash"
                att.error_message = "Worker crashed before attempt completion."
                att.completed_at = now

    inv.status = "running"
    inv.lease_owner = lease_owner
    inv.heartbeat_at = now
    inv.lease_expires_at = now + timedelta(seconds=settings.INVESTIGATION_LEASE_TTL_SECONDS)
    return recovered


def _renew_or_verify_lease(
    db: Session,
    *,
    investigation_id: uuid.UUID,
    lease_owner: str,
    now: datetime | None = None,
) -> None:
    """Atomically renew heartbeat/lease only if this worker still owns an unexpired running lease."""
    now = now or datetime.now(timezone.utc)
    res = db.execute(
        update(Investigation)
        .where(
            Investigation.id == investigation_id,
            Investigation.status == "running",
            Investigation.lease_owner == lease_owner,
            (Investigation.lease_expires_at.is_(None) | (Investigation.lease_expires_at > now)),
        )
        .values(
            heartbeat_at=now,
            lease_expires_at=now + timedelta(seconds=settings.INVESTIGATION_LEASE_TTL_SECONDS),
        )
    )
    if (res.rowcount or 0) == 0:
        db.rollback()
        raise InvestigationConflictError(
            "lease_lost",
            "Investigation execution lease expired or was lost to another worker.",
        )


def recover_stale_running_investigations(
    db: Session,
    *,
    now: datetime | None = None,
    limit: int = 50,
) -> list[uuid.UUID]:
    """
    Sweep running investigations whose lease has expired and mark them interrupted/failed
    so they are no longer stuck in 'running' and can be safely resumed from checkpoints.
    Uses SELECT ... FOR UPDATE SKIP LOCKED for concurrency safety.
    """
    now = now or datetime.now(timezone.utc)
    stale_invs = list(
        db.execute(
            select(Investigation)
            .where(
                Investigation.status == "running",
                Investigation.lease_expires_at.is_not(None),
                Investigation.lease_expires_at <= now,
            )
            .order_by(Investigation.lease_expires_at.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        .scalars()
        .all()
    )
    recovered_ids: list[uuid.UUID] = []
    for inv in stale_invs:
        stale_steps = list(
            db.execute(
                select(InvestigationStep).where(
                    InvestigationStep.investigation_id == inv.id,
                    InvestigationStep.status == "running",
                )
            )
            .scalars()
            .all()
        )
        for st in stale_steps:
            st.status = "failed"
            st.error_category = "interrupted_by_crash"
            st.error_message = "Worker crashed before step completion; recovered after lease expiration."
            st.completed_at = now
            stale_attempts = list(
                db.execute(
                    select(InvestigationStepAttempt).where(
                        InvestigationStepAttempt.step_id == st.id,
                        InvestigationStepAttempt.status == "running",
                    )
                )
                .scalars()
                .all()
            )
            for att in stale_attempts:
                att.status = "failed"
                att.error_category = "interrupted_by_crash"
                att.error_message = "Worker crashed before attempt completion."
                att.completed_at = now

        inv.status = "failed"
        inv.error_category = "interrupted_by_crash"
        inv.error_message = "Investigation execution lease expired before completion."
        inv.lease_owner = None
        inv.lease_expires_at = None
        recovered_ids.append(inv.id)

    if recovered_ids:
        db.commit()
    return recovered_ids


def _run_steps_with_checkpoints(
    db: Session,
    *,
    inv: Investigation,
    llm_provider: LLMProvider | None,
    embedding_provider: EmbeddingProvider | None,
    source_drift_warnings: list[str] | None = None,
    lease_owner: str | None = None,
    recovered_from_crash: bool = False,
) -> OrchestratedInvestigationResponse:
    active_lease = lease_owner or _new_lease_owner()
    if inv.status != "running" or inv.lease_owner != active_lease:
        _claim_investigation_lease(db, inv, lease_owner=active_lease, now=datetime.now(timezone.utc))
        db.commit()

    steps = list(
        db.execute(
            select(InvestigationStep)
            .where(InvestigationStep.investigation_id == inv.id)
            .order_by(InvestigationStep.sequence_order.asc())
        )
        .scalars()
        .all()
    )
    plan_meta = inv.plan_json or {}
    step_by_key = {s.step_key: s for s in steps}
    step_outputs: dict[str, dict[str, Any]] = {
        s.step_key: dict(s.result_ref_json)
        for s in steps
        if s.status == "completed" and s.result_ref_json is not None
    }

    newly_completed_keys: set[str] = set()

    for step in steps:
        deps = list(step.depends_on_json or [])
        has_new_upstream = any(d in newly_completed_keys for d in deps)
        if step.status == "completed" and not has_new_upstream:
            continue
        if step.attempt_count >= MAX_STEP_ATTEMPTS and not has_new_upstream:
            continue

        # Check dependencies
        is_combined = inv.route == InvestigationRoute.COMBINED_SQL_DOCUMENTS.value
        doc_chunks_ready = bool((step_outputs.get("doc_retrieve") or {}).get("chunks"))

        if is_combined and step.step_type == StepType.COMBINED_EVIDENCE_COMPARISON.value:
            any_dep_not_completed = any(
                step_by_key[d].status != "completed"
                for d in deps
                if d in step_by_key
            )
            if any_dep_not_completed:
                _renew_or_verify_lease(db, investigation_id=inv.id, lease_owner=active_lease)
                step.status = "skipped"
                step.error_category = "partial_evidence"
                step.error_message = "Skipped comparison because both SQL and document evidence are required."
                db.commit()
                continue

        if is_combined and step.step_type in (
            StepType.EVIDENCE_VALIDATION.value,
            StepType.REPORT_GENERATION.value,
        ):
            sql_ready = bool(step_outputs.get("sql_exec"))
            if not sql_ready and not doc_chunks_ready:
                _renew_or_verify_lease(db, investigation_id=inv.id, lease_owner=active_lease)
                step.status = "blocked"
                step.error_category = "dependency_failed"
                step.error_message = "Blocked because neither SQL nor document evidence succeeded."
                db.commit()
                continue
        else:
            blocked_by_req = any(
                step_by_key[d].status in ("failed", "blocked") and step_by_key[d].required
                for d in deps
                if d in step_by_key
            )
            if blocked_by_req:
                _renew_or_verify_lease(db, investigation_id=inv.id, lease_owner=active_lease)
                step.status = "blocked"
                step.error_category = "dependency_failed"
                step.error_message = "Blocked because a required dependency failed."
                db.commit()
                continue

        # Execute with bounded retry for retryable errors; grant fresh budget if upstream newly completed
        step_attempt_cap = (
            step.attempt_count + MAX_STEP_ATTEMPTS if has_new_upstream else MAX_STEP_ATTEMPTS
        )
        while step.attempt_count < step_attempt_cap:
            _renew_or_verify_lease(db, investigation_id=inv.id, lease_owner=active_lease)
            step.attempt_count += 1
            attempt_num = step.attempt_count
            now = datetime.now(timezone.utc)
            if step.started_at is None:
                step.started_at = now
            step.status = "running"
            attempt = InvestigationStepAttempt(
                step_id=step.id,
                attempt_number=attempt_num,
                status="running",
                started_at=now,
            )
            db.add(attempt)
            db.commit()

            try:
                out = _execute_single_step(
                    db,
                    inv=inv,
                    step=step,
                    plan_meta=plan_meta,
                    step_outputs=step_outputs,
                    llm_provider=llm_provider,
                    embedding_provider=embedding_provider,
                )
                _renew_or_verify_lease(db, investigation_id=inv.id, lease_owner=active_lease)
                done_at = datetime.now(timezone.utc)
                step.status = "completed"
                step.result_ref_json = out
                step.error_category = None
                step.error_message = None
                step.completed_at = done_at
                attempt.status = "completed"
                attempt.completed_at = done_at
                step_outputs[step.step_key] = out
                newly_completed_keys.add(step.step_key)
                db.commit()
                break
            except StepExecutionError as exc:
                _renew_or_verify_lease(db, investigation_id=inv.id, lease_owner=active_lease)
                done_at = datetime.now(timezone.utc)
                attempt.status = "failed"
                attempt.error_category = exc.category
                attempt.error_message = exc.message
                attempt.completed_at = done_at
                step.status = "failed"
                step.error_category = exc.category
                step.error_message = exc.message
                step.completed_at = done_at
                db.commit()
                if not exc.retryable or step.attempt_count >= step_attempt_cap:
                    break

    # Compute final Investigation status from actual step outcomes
    all_steps = list(
        db.execute(
            select(InvestigationStep)
            .where(InvestigationStep.investigation_id == inv.id)
            .order_by(InvestigationStep.sequence_order.asc())
        )
        .scalars()
        .all()
    )
    req_failed = any(s.required and s.status in ("failed", "blocked") for s in all_steps)
    opt_failed = any((not s.required) and s.status in ("failed", "blocked", "skipped") for s in all_steps)
    report_out = step_outputs.get("report") or {}

    if req_failed:
        any_completed = any(s.status == "completed" for s in all_steps)
        final_status = "partially_completed" if (any_completed and report_out) else "failed"
    elif opt_failed:
        final_status = "partially_completed"
    else:
        final_status = "completed"

    # Persist report payload before Phase 14 automatic verification so default derivation can inspect citations
    _renew_or_verify_lease(db, investigation_id=inv.id, lease_owner=active_lease)
    inv.report_payload_json = report_out or None
    db.commit()

    # Phase 12 -> Phase 14 automatic deterministic verification for eligible completed/partial investigations
    has_verifiable_evidence = bool(
        (step_outputs.get("sql_exec") and step_outputs["sql_exec"].get("query_execution_id"))
        or (step_outputs.get("doc_retrieve") and step_outputs["doc_retrieve"].get("chunks"))
        or (step_outputs.get("stat_analysis") and step_outputs["stat_analysis"].get("analysis_id"))
    )
    if final_status in ("completed", "partially_completed") and has_verifiable_evidence:
        existing_vr = db.execute(
            select(VerificationRun.id).where(VerificationRun.investigation_id == inv.id).limit(1)
        ).scalar_one_or_none()
        if existing_vr is None or newly_completed_keys:
            ver_res = claim_verification.verify_investigation_findings(
                db,
                investigation_id=inv.id,
                request=VerifyInvestigationRequest(include_semantic_verification=False),
                owner_id=inv.owner_id,
            )
            if ver_res.overall_status in ("contradicted", "unsupported"):
                final_status = "failed"
                inv.error_category = "verification_failed"
                inv.error_message = (
                    f"Automatic deterministic verification status: {ver_res.overall_status}."
                )

    final_now = datetime.now(timezone.utc)
    final_res = db.execute(
        update(Investigation)
        .where(
            Investigation.id == inv.id,
            Investigation.status == "running",
            Investigation.lease_owner == active_lease,
            (Investigation.lease_expires_at.is_(None) | (Investigation.lease_expires_at > final_now)),
        )
        .values(
            status=final_status,
            error_category=inv.error_category,
            error_message=inv.error_message,
            lease_owner=None,
            lease_expires_at=None,
            heartbeat_at=final_now,
        )
    )
    if (final_res.rowcount or 0) == 0:
        db.rollback()
        raise InvestigationConflictError(
            "lease_lost",
            "Investigation execution lease expired or was lost before finalization.",
        )
    db.commit()
    db.refresh(inv)

    cited_chunks = [uuid.UUID(c) for c in report_out.get("cited_chunk_ids", [])]
    qe_id = uuid.UUID(report_out["query_execution_id"]) if report_out.get("query_execution_id") else None
    nl_id = uuid.UUID(report_out["nl_query_id"]) if report_out.get("nl_query_id") else None
    an_id = uuid.UUID(report_out["analysis_id"]) if report_out.get("analysis_id") else None

    return OrchestratedInvestigationResponse(
        investigation_id=inv.id,
        question=inv.original_question or inv.title,
        route=InvestigationRoute(inv.route or InvestigationRoute.UNANSWERABLE.value),
        status=inv.status,
        summary=report_out.get("summary"),
        query_execution_id=qe_id,
        nl_query_id=nl_id,
        analysis_id=an_id,
        cited_chunk_ids=cited_chunks,
        limitations=list(report_out.get("limitations", [])),
        source_drift_warnings=source_drift_warnings or [],
        steps=[_to_step_response(s) for s in all_steps],
        error_category=inv.error_category,
        error_message=inv.error_message,
    )


def orchestrate_investigation(
    db: Session,
    *,
    request: OrchestrateInvestigationRequest,
    llm_provider: LLMProvider | None = None,
    embedding_provider: EmbeddingProvider | None = None,
    owner_id: uuid.UUID | None = None,
) -> OrchestratedInvestigationResponse:
    if request.connection_id is not None:
        get_connection(db, request.connection_id, owner_id=owner_id)
    if owner_id is not None and request.document_ids:
        owned_docs = set(
            db.execute(
                select(Document.id).where(
                    Document.id.in_(request.document_ids),
                    Document.owner_id == owner_id,
                )
            )
            .scalars()
            .all()
        )
        if len(owned_docs) != len(set(request.document_ids)):
            raise InvestigationNotFoundError("not_found", "Document not found.")

    decision = route_investigation_question(
        question=request.question,
        connection_id=request.connection_id,
        document_ids=request.document_ids,
        statistical_tool_available=request.statistical_tool_available,
        llm_provider=llm_provider,
    )

    schema_fp = _current_schema_fingerprint(db, request.connection_id)
    doc_versions = _current_document_versions(db, request.document_ids)
    plan_meta = {
        "document_ids": [str(x) for x in request.document_ids] if request.document_ids is not None else None,
        "document_version": request.document_version,
        "top_k": request.top_k,
        "max_rows": request.max_rows,
    }

    inv = Investigation(
        owner_id=owner_id,
        title=(request.title.strip() if request.title and request.title.strip() else request.question[:120]),
        original_question=request.question,
        connection_id=request.connection_id,
        route=decision.route.value,
        schema_fingerprint=schema_fp,
        document_versions_json=doc_versions,
        plan_json=plan_meta,
        status="planning",
    )
    db.add(inv)
    db.commit()
    db.refresh(inv)

    if (
        decision.route in (InvestigationRoute.CLARIFICATION_REQUIRED, InvestigationRoute.UNANSWERABLE)
        or decision.capability_limitation is not None
    ):
        if decision.route == InvestigationRoute.CLARIFICATION_REQUIRED:
            inv.status = "clarification_required"
        else:
            inv.status = "unanswerable"
        limitations = [decision.capability_limitation] if decision.capability_limitation else [decision.reason]
        inv.report_payload_json = {
            "summary": None,
            "clarification_questions": list(decision.clarification_questions),
            "limitations": list(limitations),
        }
        db.commit()
        return OrchestratedInvestigationResponse(
            investigation_id=inv.id,
            question=request.question,
            route=decision.route,
            status=inv.status,
            clarification_questions=decision.clarification_questions,
            limitations=limitations,
            steps=[],
        )

    plan = build_investigation_plan(
        route_decision=decision,
        connection_id=request.connection_id,
        document_ids=request.document_ids,
    )
    for st in plan.steps:
        db.add(
            InvestigationStep(
                investigation_id=inv.id,
                step_key=st.step_key,
                step_type=st.step_type,
                sequence_order=st.sequence_order,
                description=st.description,
                depends_on_json=st.depends_on,
                required=st.required,
                status="pending",
            )
        )
    inv.status = "planned"
    db.commit()

    return _run_steps_with_checkpoints(
        db,
        inv=inv,
        llm_provider=llm_provider,
        embedding_provider=embedding_provider,
    )


def _compute_source_drift_warnings(db: Session, inv: Investigation) -> list[str]:
    drift_warnings: list[str] = []
    cur_fp = _current_schema_fingerprint(db, inv.connection_id)
    if inv.schema_fingerprint and cur_fp and cur_fp != inv.schema_fingerprint:
        drift_warnings.append("Database schema fingerprint changed since the original investigation run.")

    plan_meta = inv.plan_json or {}
    raw_doc_ids = plan_meta.get("document_ids")
    doc_ids = [uuid.UUID(x) for x in raw_doc_ids] if raw_doc_ids is not None else None
    cur_doc_vers = _current_document_versions(db, doc_ids)
    if inv.document_versions_json is not None and cur_doc_vers != inv.document_versions_json:
        drift_warnings.append("Available document versions changed since the original investigation run.")
    return drift_warnings


def get_investigation_plan(
    db: Session,
    investigation_id: uuid.UUID,
    *,
    owner_id: uuid.UUID | None = None,
) -> InvestigationPlanResponse:
    inv = db.get(Investigation, investigation_id)
    if inv is None or (owner_id is not None and inv.owner_id != owner_id):
        raise InvestigationNotFoundError("not_found", "Investigation not found.")
    steps = list(
        db.execute(
            select(InvestigationStep)
            .where(InvestigationStep.investigation_id == inv.id)
            .order_by(InvestigationStep.sequence_order.asc())
        )
        .scalars()
        .all()
    )
    rep = inv.report_payload_json or {}
    cited_chunks: list[uuid.UUID] = []
    for raw_c in rep.get("cited_chunk_ids", []):
        try:
            cited_chunks.append(uuid.UUID(str(raw_c)))
        except ValueError:
            pass
    drift_warnings = (
        _compute_source_drift_warnings(db, inv)
        if inv.status in ("completed", "partially_completed", "failed")
        else []
    )

    return InvestigationPlanResponse(
        investigation_id=inv.id,
        question=inv.original_question or inv.title,
        route=inv.route or InvestigationRoute.UNANSWERABLE.value,
        status=inv.status,
        schema_fingerprint=inv.schema_fingerprint,
        document_versions_json=inv.document_versions_json,
        summary=rep.get("summary"),
        clarification_questions=list(rep.get("clarification_questions", [])),
        limitations=list(rep.get("limitations", [])),
        source_drift_warnings=drift_warnings,
        cited_chunk_ids=cited_chunks,
        error_category=inv.error_category,
        error_message=inv.error_message,
        steps=[_to_step_response(s) for s in steps],
    )


def resume_investigation(
    db: Session,
    investigation_id: uuid.UUID,
    *,
    llm_provider: LLMProvider | None = None,
    embedding_provider: EmbeddingProvider | None = None,
    owner_id: uuid.UUID | None = None,
) -> OrchestratedInvestigationResponse:
    inv = db.execute(
        select(Investigation)
        .where(Investigation.id == investigation_id)
        .with_for_update()
    ).scalar_one_or_none()
    if inv is None or (owner_id is not None and inv.owner_id != owner_id):
        raise InvestigationNotFoundError("not_found", "Investigation not found.")

    drift_warnings = _compute_source_drift_warnings(db, inv)
    plan_meta = inv.plan_json or {}
    raw_doc_ids = plan_meta.get("document_ids")
    doc_ids = [uuid.UUID(x) for x in raw_doc_ids] if raw_doc_ids is not None else None
    cur_doc_vers = _current_document_versions(db, doc_ids)

    if inv.status == "completed":
        steps = list(
            db.execute(
                select(InvestigationStep)
                .where(InvestigationStep.investigation_id == inv.id)
                .order_by(InvestigationStep.sequence_order.asc())
            )
            .scalars()
            .all()
        )
        rep = inv.report_payload_json or {}
        return OrchestratedInvestigationResponse(
            investigation_id=inv.id,
            question=inv.original_question or inv.title,
            route=InvestigationRoute(inv.route or InvestigationRoute.UNANSWERABLE.value),
            status=inv.status,
            summary=rep.get("summary"),
            query_execution_id=uuid.UUID(rep["query_execution_id"]) if rep.get("query_execution_id") else None,
            nl_query_id=uuid.UUID(rep["nl_query_id"]) if rep.get("nl_query_id") else None,
            cited_chunk_ids=[uuid.UUID(c) for c in rep.get("cited_chunk_ids", [])],
            limitations=list(rep.get("limitations", [])),
            source_drift_warnings=drift_warnings,
            steps=[_to_step_response(s) for s in steps],
        )

    lease_owner = _new_lease_owner()
    recovered = _claim_investigation_lease(
        db,
        inv,
        lease_owner=lease_owner,
        now=datetime.now(timezone.utc),
    )
    db.commit()

    return _run_steps_with_checkpoints(
        db,
        inv=inv,
        llm_provider=llm_provider,
        embedding_provider=embedding_provider,
        source_drift_warnings=drift_warnings,
        lease_owner=lease_owner,
        recovered_from_crash=recovered,
    )
