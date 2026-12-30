import math
from typing import Any
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.analysis_run import AnalysisRun
from app.models.connection import DatabaseConnection
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.query_execution import QueryExecution
from app.schemas.verification import (
    DeterministicCheckResult,
    ISSUE_CITATION_MISMATCH,
    ISSUE_CROSS_INVESTIGATION_REFERENCE,
    ISSUE_INSUFFICIENT_EVIDENCE,
    ISSUE_INVALID_SOURCE_REFERENCE,
    ISSUE_METHOD_MISMATCH,
    ISSUE_MISSING_EVIDENCE,
    ISSUE_NUMERIC_MISMATCH,
    ISSUE_SAMPLE_SIZE_MISMATCH,
    ISSUE_SQL_EXECUTION_FAILED,
    ISSUE_STALE_SOURCE,
    ISSUE_UNAVAILABLE_PROVENANCE,
)


def verify_sql_execution(
    db: Session,
    *,
    query_execution_id: uuid.UUID,
    investigation_id: uuid.UUID,
) -> tuple[DeterministicCheckResult, QueryExecution | None, bool]:
    qe = db.get(QueryExecution, query_execution_id)
    if qe is None:
        return (
            DeterministicCheckResult(
                check_type="sql_execution",
                status="unverifiable",
                issue_codes=[ISSUE_INVALID_SOURCE_REFERENCE],
                detail=f"QueryExecution {query_execution_id} was not found.",
                source_id=query_execution_id,
            ),
            None,
            False,
        )

    if qe.investigation_id is not None and qe.investigation_id != investigation_id:
        return (
            DeterministicCheckResult(
                check_type="sql_execution",
                status="unsupported",
                issue_codes=[ISSUE_CROSS_INVESTIGATION_REFERENCE],
                detail="QueryExecution belongs to a different investigation.",
                source_id=query_execution_id,
            ),
            None,
            False,
        )

    if qe.status != "completed":
        return (
            DeterministicCheckResult(
                check_type="sql_execution",
                status="unsupported",
                issue_codes=[ISSUE_SQL_EXECUTION_FAILED],
                detail=f"QueryExecution failed with status '{qe.status}' ({qe.error_category or 'error'}).",
                source_id=query_execution_id,
            ),
            qe,
            False,
        )

    is_stale = False
    issues: list[str] = []
    if qe.connection_id is not None and qe.schema_fingerprint:
        conn = db.get(DatabaseConnection, qe.connection_id)
        if conn is not None and conn.schema_fingerprint and conn.schema_fingerprint != qe.schema_fingerprint:
            is_stale = True
            issues.append(ISSUE_STALE_SOURCE)

    detail = (
        f"QueryExecution completed with {qe.row_count} row(s)."
        if qe.row_count > 0
        else "QueryExecution completed with 0 rows."
    )
    if is_stale:
        detail += " Source schema fingerprint has changed since execution."

    return (
        DeterministicCheckResult(
            check_type="sql_execution",
            status="partially_supported" if is_stale else "supported",
            issue_codes=issues,
            detail=detail,
            source_id=query_execution_id,
            metadata={"row_count": qe.row_count, "truncated": qe.truncated, "is_stale": is_stale},
        ),
        qe,
        is_stale,
    )


def verify_numeric_claim(
    *,
    claimed_value: float,
    evidence_numbers: list[float],
    previous_value: float | None = None,
    current_value: float | None = None,
    is_percentage_change: bool = False,
    rel_tol: float = 0.005,
    abs_tol: float = 1e-6,
) -> DeterministicCheckResult:
    if not math.isfinite(claimed_value):
        return DeterministicCheckResult(
            check_type="numeric_claim",
            status="unverifiable",
            issue_codes=[ISSUE_NUMERIC_MISMATCH],
            detail="Claimed numerical value is not finite.",
        )

    if is_percentage_change:
        if previous_value is None or current_value is None:
            return DeterministicCheckResult(
                check_type="numeric_claim",
                status="unverifiable",
                issue_codes=[ISSUE_INSUFFICIENT_EVIDENCE],
                detail="Percentage change claim cannot be verified without both baseline and current values.",
            )
        if previous_value == 0:
            return DeterministicCheckResult(
                check_type="numeric_claim",
                status="unverifiable",
                issue_codes=[ISSUE_INSUFFICIENT_EVIDENCE],
                detail="Percentage change is undefined when baseline value is zero.",
            )
        if evidence_numbers:
            prev_in_ev = any(math.isclose(previous_value, ev, rel_tol=rel_tol, abs_tol=abs_tol) for ev in evidence_numbers)
            curr_in_ev = any(math.isclose(current_value, ev, rel_tol=rel_tol, abs_tol=abs_tol) for ev in evidence_numbers)
            if not (prev_in_ev and curr_in_ev):
                return DeterministicCheckResult(
                    check_type="numeric_claim",
                    status="contradicted",
                    issue_codes=[ISSUE_NUMERIC_MISMATCH],
                    detail=(
                        f"Percentage change inputs ({previous_value} -> {current_value}) "
                        "do not match values observed in linked SQL evidence."
                    ),
                    metadata={"observed_values": evidence_numbers[:10], "rel_tol": rel_tol},
                )
        computed_pct = ((current_value - previous_value) / abs(previous_value)) * 100.0
        matched = math.isclose(claimed_value, computed_pct, rel_tol=rel_tol, abs_tol=0.05)
        return DeterministicCheckResult(
            check_type="numeric_claim",
            status="supported" if matched else "contradicted",
            issue_codes=[] if matched else [ISSUE_NUMERIC_MISMATCH],
            detail=(
                f"Claimed {claimed_value:.4g}% matches computed {computed_pct:.4g}% (rel_tol={rel_tol})."
                if matched
                else f"Claimed {claimed_value:.4g}% contradicts computed {computed_pct:.4g}%."
            ),
            metadata={"computed_pct": round(computed_pct, 6), "rel_tol": rel_tol},
        )

    if not evidence_numbers:
        return DeterministicCheckResult(
            check_type="numeric_claim",
            status="unverifiable",
            issue_codes=[ISSUE_MISSING_EVIDENCE],
            detail="No numerical values were available in the linked evidence.",
        )

    for ev_val in evidence_numbers:
        if math.isclose(claimed_value, ev_val, rel_tol=rel_tol, abs_tol=abs_tol):
            return DeterministicCheckResult(
                check_type="numeric_claim",
                status="supported",
                detail=f"Claimed value {claimed_value} matches evidence value {ev_val} (rel_tol={rel_tol}).",
                metadata={"matched_value": ev_val, "rel_tol": rel_tol, "abs_tol": abs_tol},
            )

    return DeterministicCheckResult(
        check_type="numeric_claim",
        status="contradicted",
        issue_codes=[ISSUE_NUMERIC_MISMATCH],
        detail=f"Claimed value {claimed_value} does not match observed evidence values {evidence_numbers[:10]}.",
        metadata={"observed_values": evidence_numbers[:10], "rel_tol": rel_tol},
    )


def verify_visualization_evidence(
    db: Session,
    *,
    visualization_data: dict[str, Any],
    investigation_id: uuid.UUID,
) -> DeterministicCheckResult:
    raw_qe_id = visualization_data.get("source_query_execution_id")
    if not raw_qe_id:
        return DeterministicCheckResult(
            check_type="visualization",
            status="unverifiable",
            issue_codes=[ISSUE_UNAVAILABLE_PROVENANCE],
            detail="Visualization lacks source_query_execution_id provenance.",
        )
    try:
        qe_id = uuid.UUID(str(raw_qe_id))
    except ValueError:
        return DeterministicCheckResult(
            check_type="visualization",
            status="contradicted",
            issue_codes=[ISSUE_INVALID_SOURCE_REFERENCE],
            detail="Visualization source_query_execution_id is not a valid UUID.",
        )

    sql_chk, qe, _ = verify_sql_execution(db, query_execution_id=qe_id, investigation_id=investigation_id)
    if qe is None or sql_chk.status == "unsupported":
        return DeterministicCheckResult(
            check_type="visualization",
            status="unsupported",
            issue_codes=sql_chk.issue_codes,
            detail=f"Visualization source SQL failed verification: {sql_chk.detail}",
            source_id=qe_id,
        )

    col_names = [str(c.get("name", "")) if isinstance(c, dict) else str(c) for c in (qe.columns or [])]
    x_col = visualization_data.get("x_column")
    y_cols = visualization_data.get("y_columns") or []
    if x_col and x_col not in col_names:
        return DeterministicCheckResult(
            check_type="visualization",
            status="contradicted",
            issue_codes=[ISSUE_NUMERIC_MISMATCH],
            detail=f"Visualization x_column '{x_col}' is absent from source SQL columns.",
            source_id=qe_id,
        )
    for yc in y_cols:
        if yc not in col_names:
            return DeterministicCheckResult(
                check_type="visualization",
                status="contradicted",
                issue_codes=[ISSUE_NUMERIC_MISMATCH],
                detail=f"Visualization y_column '{yc}' is absent from source SQL columns.",
                source_id=qe_id,
            )

    # Verify plotted data points against source SQL rows when raw points are supplied
    chart_rows = visualization_data.get("data") or []
    if chart_rows and x_col and y_cols and qe.rows:
        x_idx = col_names.index(x_col)
        y_idx = col_names.index(y_cols[0])
        sql_pairs = {
            (str(r[x_idx]), float(r[y_idx]))
            for r in qe.rows
            if r[x_idx] is not None and r[y_idx] is not None
        }
        for pt in chart_rows[:20]:
            if isinstance(pt, dict) and x_col in pt and y_cols[0] in pt and pt[y_cols[0]] is not None:
                pair = (str(pt[x_col]), float(pt[y_cols[0]]))
                if pair not in sql_pairs:
                    return DeterministicCheckResult(
                        check_type="visualization",
                        status="contradicted",
                        issue_codes=[ISSUE_NUMERIC_MISMATCH],
                        detail=f"Visualization point {pair} does not match source SQL rows.",
                        source_id=qe_id,
                    )

    return DeterministicCheckResult(
        check_type="visualization",
        status="supported",
        detail="Visualization axes, provenance, and sampled data points match source QueryExecution.",
        source_id=qe_id,
    )


def verify_document_citation(
    db: Session,
    *,
    chunk_id: uuid.UUID,
    permitted_document_ids: list[uuid.UUID] | None = None,
    claimed_page: int | None = None,
) -> tuple[DeterministicCheckResult, DocumentChunk | None, Document | None, bool]:
    chunk = db.get(DocumentChunk, chunk_id)
    if chunk is None:
        return (
            DeterministicCheckResult(
                check_type="document_citation",
                status="contradicted",
                issue_codes=[ISSUE_CITATION_MISMATCH],
                detail=f"Cited chunk {chunk_id} does not exist.",
                source_id=chunk_id,
            ),
            None,
            None,
            False,
        )

    doc = db.get(Document, chunk.document_id)
    if doc is None or doc.status != "ready":
        return (
            DeterministicCheckResult(
                check_type="document_citation",
                status="unsupported",
                issue_codes=[ISSUE_CITATION_MISMATCH],
                detail="Cited chunk belongs to a missing or non-ready document.",
                source_id=chunk_id,
            ),
            chunk,
            doc,
            False,
        )

    if permitted_document_ids is not None and chunk.document_id not in permitted_document_ids:
        return (
            DeterministicCheckResult(
                check_type="document_citation",
                status="unsupported",
                issue_codes=[ISSUE_CROSS_INVESTIGATION_REFERENCE],
                detail="Cited chunk belongs to a document outside the investigation's permitted scope.",
                source_id=chunk_id,
            ),
            chunk,
            doc,
            False,
        )

    if claimed_page is not None:
        if chunk.page_start is None or not (chunk.page_start <= claimed_page <= (chunk.page_end or chunk.page_start)):
            return (
                DeterministicCheckResult(
                    check_type="document_citation",
                    status="contradicted",
                    issue_codes=[ISSUE_CITATION_MISMATCH],
                    detail=f"Claimed page {claimed_page} does not match chunk page span ({chunk.page_start}-{chunk.page_end}).",
                    source_id=chunk_id,
                ),
                chunk,
                doc,
                False,
            )

    latest_ver = db.execute(
        select(func.max(Document.version)).where(
            Document.original_filename == doc.original_filename,
            Document.status == "ready",
        )
    ).scalar_one_or_none()
    is_stale = bool(latest_ver is not None and int(latest_ver) > chunk.document_version)
    issues = [ISSUE_STALE_SOURCE] if is_stale else []

    return (
        DeterministicCheckResult(
            check_type="document_citation",
            status="partially_supported" if is_stale else "supported",
            issue_codes=issues,
            detail=(
                f"Citation verified against {doc.original_filename} v{chunk.document_version} chunk {chunk.chunk_index}"
                + (" (newer document version exists)." if is_stale else ".")
            ),
            source_id=chunk_id,
            metadata={"document_id": str(doc.id), "version": chunk.document_version, "is_stale": is_stale},
        ),
        chunk,
        doc,
        is_stale,
    )


def verify_statistical_evidence(
    db: Session,
    *,
    analysis_run_id: uuid.UUID,
    investigation_id: uuid.UUID,
    claimed_method: str | None = None,
    claimed_sample_size: int | None = None,
    claimed_value: float | None = None,
) -> tuple[DeterministicCheckResult, AnalysisRun | None]:
    ar = db.get(AnalysisRun, analysis_run_id)
    if ar is None:
        return (
            DeterministicCheckResult(
                check_type="statistical_analysis",
                status="unverifiable",
                issue_codes=[ISSUE_INVALID_SOURCE_REFERENCE],
                detail=f"AnalysisRun {analysis_run_id} was not found.",
                source_id=analysis_run_id,
            ),
            None,
        )

    if ar.investigation_id is not None and ar.investigation_id != investigation_id:
        return (
            DeterministicCheckResult(
                check_type="statistical_analysis",
                status="unsupported",
                issue_codes=[ISSUE_CROSS_INVESTIGATION_REFERENCE],
                detail="AnalysisRun belongs to a different investigation.",
                source_id=analysis_run_id,
            ),
            None,
        )

    if ar.status != "completed" or ar.result_json is None:
        return (
            DeterministicCheckResult(
                check_type="statistical_analysis",
                status="unsupported",
                issue_codes=[ISSUE_INSUFFICIENT_EVIDENCE],
                detail=f"AnalysisRun has status '{ar.status}' and cannot support claims.",
                source_id=analysis_run_id,
            ),
            ar,
        )

    if claimed_method and claimed_method.strip().lower() not in ar.method.lower() and claimed_method.strip().lower() != ar.tool_name.lower():
        return (
            DeterministicCheckResult(
                check_type="statistical_analysis",
                status="contradicted",
                issue_codes=[ISSUE_METHOD_MISMATCH],
                detail=f"Claimed method '{claimed_method}' contradicts AnalysisRun method '{ar.method}'.",
                source_id=analysis_run_id,
            ),
            ar,
        )

    if claimed_sample_size is not None and claimed_sample_size != ar.sample_size:
        return (
            DeterministicCheckResult(
                check_type="statistical_analysis",
                status="contradicted",
                issue_codes=[ISSUE_SAMPLE_SIZE_MISMATCH],
                detail=f"Claimed sample size {claimed_sample_size} contradicts AnalysisRun sample_size={ar.sample_size}.",
                source_id=analysis_run_id,
            ),
            ar,
        )

    if claimed_value is not None:
        nums: list[float] = []
        _collect_numbers(ar.result_json, nums)
        num_chk = verify_numeric_claim(claimed_value=claimed_value, evidence_numbers=nums)
        if num_chk.status != "supported":
            return (
                DeterministicCheckResult(
                    check_type="statistical_analysis",
                    status=num_chk.status,
                    issue_codes=num_chk.issue_codes,
                    detail=num_chk.detail,
                    source_id=analysis_run_id,
                ),
                ar,
            )

    return (
        DeterministicCheckResult(
            check_type="statistical_analysis",
            status="supported",
            detail=f"AnalysisRun {ar.tool_name} ({ar.method}, n={ar.sample_size}) verified.",
            source_id=analysis_run_id,
        ),
        ar,
    )


def _collect_numbers(obj: Any, out: list[float]) -> None:
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)) and math.isfinite(float(obj)):
        out.append(float(obj))
    elif isinstance(obj, dict):
        for v in obj.values():
            _collect_numbers(v, out)
    elif isinstance(obj, list):
        for item in obj:
            _collect_numbers(item, out)
