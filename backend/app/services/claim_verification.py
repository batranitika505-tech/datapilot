from datetime import datetime, timezone
import json
import logging
import math
import re
from typing import Any
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.llm import LLMProvider, LLMProviderError, GeminiProvider
from app.models.analysis_run import AnalysisRun
from app.models.combined_investigation import CombinedInvestigation
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.evidence_verification import (
    EvidenceRecord,
    Finding,
    FindingEvidence,
    VerificationRun,
)
from app.models.investigation import Investigation
from app.models.query_execution import QueryExecution
from app.schemas.verification import (
    DecomposedClaim,
    DeterministicCheckResult,
    EvidenceRecordResponse,
    FindingEvidenceLinkResponse,
    FindingInputItem,
    FindingResponse,
    ISSUE_CITATION_MISMATCH,
    ISSUE_CONFLICTING_EVIDENCE,
    ISSUE_MISSING_EVIDENCE,
    ISSUE_UNSUPPORTED_CAUSAL_INFERENCE,
    ISSUE_UNSUPPORTED_EXPLANATION,
    InvestigationVerificationResponse,
    VerificationRunResponse,
    VerificationStatus,
    VerifyInvestigationRequest,
)
from app.services.evidence_verification import (
    verify_document_citation,
    verify_numeric_claim,
    verify_sql_execution,
    verify_statistical_evidence,
    verify_visualization_evidence,
)
from app.services.investigation import InvestigationNotFoundError

logger = logging.getLogger(__name__)

_CAUSAL_SPLIT_RE = re.compile(
    r"\b(because of|due to|caused by|caused|resulted in|led to|responsible for|drove|produced)\b",
    re.IGNORECASE,
)
_CAUSAL_WORD_RE = re.compile(
    r"\b(caused|cause|causes|resulted in|led to|because of|due to|responsible for|drove|produced)\b",
    re.IGNORECASE,
)
_NUMBER_IN_TEXT_RE = re.compile(r"(?<![A-Za-z0-9_])-?\d+(?:\.\d+)?(?=%|\b)")


class FindingNotFoundError(Exception):
    """Raised when a requested finding does not exist."""

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
        self.message = message


def decompose_finding_into_claims(finding_text: str, finding_type: str) -> list[dict[str, str]]:
    """Deterministically decompose a compound finding into observation vs explanation/causal claims."""
    match = _CAUSAL_SPLIT_RE.search(finding_text)
    if match:
        left = finding_text[: match.start()].strip(" ,.;:")
        right = finding_text[match.start() :].strip(" ,.;:")
        claims: list[dict[str, str]] = []
        if left:
            claims.append({"claim_text": left, "claim_kind": "observation"})
        claims.append({"claim_text": right, "claim_kind": "causal_inference"})
        return claims

    if finding_type in ("hypothesis", "recommendation"):
        return [{"claim_text": finding_text, "claim_kind": "hypothesis"}]
    if finding_type == "explanation":
        return [{"claim_text": finding_text, "claim_kind": "explanation"}]
    if finding_type == "numerical":
        return [{"claim_text": finding_text, "claim_kind": "numerical"}]
    return [{"claim_text": finding_text, "claim_kind": "observation"}]


def _extract_numbers_from_rows(rows: list[list[Any]]) -> list[float]:
    nums: list[float] = []
    for row in rows[:200]:
        for cell in row:
            if isinstance(cell, bool):
                continue
            if isinstance(cell, (int, float)) and math.isfinite(float(cell)):
                nums.append(float(cell))
            elif isinstance(cell, str):
                try:
                    fv = float(cell)
                    if math.isfinite(fv):
                        nums.append(fv)
                except ValueError:
                    pass
    return nums


def _get_or_create_evidence_record(
    db: Session,
    *,
    investigation_id: uuid.UUID,
    evidence_type: str,
    query_execution_id: uuid.UUID | None = None,
    document_chunk_id: uuid.UUID | None = None,
    analysis_run_id: uuid.UUID | None = None,
    source_reference: str,
    source_timestamp: datetime | None = None,
    source_version: int | None = None,
    schema_fingerprint: str | None = None,
    is_stale: bool = False,
    metadata_json: dict[str, Any] | None = None,
    content_snapshot_json: dict[str, Any] | None = None,
    owner_id: uuid.UUID | None = None,
) -> EvidenceRecord:
    stmt = select(EvidenceRecord).where(
        EvidenceRecord.investigation_id == investigation_id,
        EvidenceRecord.evidence_type == evidence_type,
    )
    if query_execution_id is not None:
        stmt = stmt.where(EvidenceRecord.query_execution_id == query_execution_id)
    if document_chunk_id is not None:
        stmt = stmt.where(EvidenceRecord.document_chunk_id == document_chunk_id)
    if analysis_run_id is not None:
        stmt = stmt.where(EvidenceRecord.analysis_run_id == analysis_run_id)
    existing = db.execute(stmt.limit(1)).scalar_one_or_none()
    if existing is not None:
        existing.is_stale = is_stale
        return existing

    rec = EvidenceRecord(
        owner_id=owner_id,
        investigation_id=investigation_id,
        evidence_type=evidence_type,
        query_execution_id=query_execution_id,
        document_chunk_id=document_chunk_id,
        analysis_run_id=analysis_run_id,
        source_reference=source_reference,
        source_timestamp=source_timestamp,
        source_version=source_version,
        schema_fingerprint=schema_fingerprint,
        is_stale=is_stale,
        metadata_json=metadata_json,
        content_snapshot_json=content_snapshot_json,
    )
    db.add(rec)
    db.flush()
    return rec


def _derive_default_findings(db: Session, inv: Investigation) -> list[FindingInputItem]:
    qes = list(
        db.execute(
            select(QueryExecution)
            .where(QueryExecution.investigation_id == inv.id)
            .order_by(QueryExecution.created_at.asc())
        )
        .scalars()
        .all()
    )
    completed_qes = [q for q in qes if q.status == "completed"]
    selected_qes = completed_qes or qes

    ars = list(
        db.execute(
            select(AnalysisRun)
            .where(AnalysisRun.investigation_id == inv.id)
            .order_by(AnalysisRun.created_at.asc())
        )
        .scalars()
        .all()
    )
    completed_ars = [a for a in ars if a.status == "completed"]
    selected_ars = completed_ars or ars
    rep = inv.report_payload_json or {}
    cids = []
    for raw_c in rep.get("cited_chunk_ids", []):
        try:
            cids.append(uuid.UUID(str(raw_c)))
        except ValueError:
            pass

    summary_text = rep.get("summary") or inv.original_question or inv.title
    return [
        FindingInputItem(
            finding_text=summary_text,
            finding_type="observation",
            query_execution_ids=[q.id for q in selected_qes],
            document_chunk_ids=cids,
            analysis_run_ids=[a.id for a in selected_ars],
        )
    ]


def verify_investigation_findings(
    db: Session,
    *,
    investigation_id: uuid.UUID,
    request: VerifyInvestigationRequest,
    llm_provider: LLMProvider | None = None,
    owner_id: uuid.UUID | None = None,
) -> InvestigationVerificationResponse:
    inv = db.get(Investigation, investigation_id)
    if inv is None or (owner_id is not None and inv.owner_id != owner_id):
        raise InvestigationNotFoundError("not_found", "Investigation not found.")

    effective_permitted_docs = request.permitted_document_ids
    if owner_id is not None and effective_permitted_docs is not None:
        owned_docs = set(
            db.execute(
                select(Document.id).where(
                    Document.id.in_(effective_permitted_docs),
                    Document.owner_id == owner_id,
                )
            )
            .scalars()
            .all()
        )
        effective_permitted_docs = [d for d in effective_permitted_docs if d in owned_docs]

    items = request.findings or _derive_default_findings(db, inv)
    created_findings: list[Finding] = []
    created_runs: list[VerificationRun] = []
    all_limitations: list[str] = []

    for f_item in items:
        finding = Finding(
            owner_id=owner_id,
            investigation_id=inv.id,
            finding_text=f_item.finding_text,
            finding_type=f_item.finding_type,
            original_content=f_item.finding_text,
            generation_method="explicit_input" if request.findings else "investigation_report",
            verification_status="unverifiable",
        )
        db.add(finding)
        db.flush()

        det_checks: list[DeterministicCheckResult] = []
        issue_codes: list[str] = []
        linked_evidence: list[tuple[EvidenceRecord, str]] = []
        sql_numbers: list[float] = []
        doc_texts: list[str] = []
        has_observational_only = False

        # 1. Verify SQL executions
        for qe_id in f_item.query_execution_ids:
            chk, qe, is_stale = verify_sql_execution(db, query_execution_id=qe_id, investigation_id=inv.id)
            det_checks.append(chk)
            issue_codes.extend(chk.issue_codes)
            if qe is not None and (owner_id is None or qe.owner_id == owner_id) and chk.status in ("supported", "partially_supported"):
                has_observational_only = True
                sql_numbers.extend(_extract_numbers_from_rows(qe.rows or []))
                ev = _get_or_create_evidence_record(
                    db,
                    investigation_id=inv.id,
                    evidence_type="sql_execution",
                    query_execution_id=qe.id,
                    source_reference=f"query_execution:{qe.id}",
                    source_timestamp=qe.completed_at or qe.created_at,
                    schema_fingerprint=qe.schema_fingerprint,
                    is_stale=is_stale,
                    metadata_json={"row_count": qe.row_count, "truncated": qe.truncated},
                    content_snapshot_json={"columns": qe.columns, "rows_preview": (qe.rows or [])[:10]},
                    owner_id=owner_id,
                )
                linked_evidence.append((ev, "partially_supports" if is_stale else "supports"))

        # 2. Verify Document citations
        for cid in f_item.document_chunk_ids:
            chk, chunk, doc, is_stale = verify_document_citation(
                db,
                chunk_id=cid,
                permitted_document_ids=effective_permitted_docs,
                claimed_page=f_item.claimed_page_number,
            )
            if owner_id is not None and doc is not None and doc.owner_id != owner_id:
                chk = DeterministicCheckResult(
                    check_type="document_citation",
                    status="unsupported",
                    issue_codes=[ISSUE_CITATION_MISMATCH],
                    detail="Cited chunk belongs to another user's document.",
                    source_id=cid,
                )
            det_checks.append(chk)
            issue_codes.extend(chk.issue_codes)
            if chunk is not None and doc is not None and (owner_id is None or doc.owner_id == owner_id) and chk.status in ("supported", "partially_supported"):
                has_observational_only = True
                doc_texts.append(chunk.content)
                ev = _get_or_create_evidence_record(
                    db,
                    investigation_id=inv.id,
                    evidence_type="document_chunk",
                    document_chunk_id=chunk.id,
                    source_reference=f"{doc.original_filename}#chunk_{chunk.chunk_index}",
                    source_timestamp=doc.created_at,
                    source_version=chunk.document_version,
                    is_stale=is_stale,
                    metadata_json={"page_start": chunk.page_start, "page_end": chunk.page_end},
                    content_snapshot_json={"passage": chunk.content[:1000]},
                    owner_id=owner_id,
                )
                linked_evidence.append((ev, "partially_supports" if is_stale else "supports"))

        # 3. Verify Statistical AnalysisRuns
        for ar_id in f_item.analysis_run_ids:
            chk, ar = verify_statistical_evidence(
                db,
                analysis_run_id=ar_id,
                investigation_id=inv.id,
                claimed_method=f_item.claimed_method,
                claimed_sample_size=f_item.claimed_sample_size,
                claimed_value=f_item.claimed_numeric_value,
            )
            det_checks.append(chk)
            issue_codes.extend(chk.issue_codes)
            if ar is not None and (owner_id is None or ar.owner_id == owner_id) and chk.status == "supported":
                has_observational_only = True
                ev = _get_or_create_evidence_record(
                    db,
                    investigation_id=inv.id,
                    evidence_type="analysis_run",
                    analysis_run_id=ar.id,
                    source_reference=f"analysis:{ar.tool_name}({ar.method})",
                    source_timestamp=ar.created_at,
                    metadata_json={"sample_size": ar.sample_size, "method": ar.method},
                    content_snapshot_json=ar.result_json,
                    owner_id=owner_id,
                )
                linked_evidence.append((ev, "supports"))

        # 4. Verify Visualization
        if f_item.visualization_data is not None:
            v_chk = verify_visualization_evidence(
                db,
                visualization_data=f_item.visualization_data,
                investigation_id=inv.id,
            )
            det_checks.append(v_chk)
            issue_codes.extend(v_chk.issue_codes)

        # 5. Verify Numerical Claim
        if f_item.claimed_numeric_value is not None and not f_item.analysis_run_ids:
            n_chk = verify_numeric_claim(
                claimed_value=f_item.claimed_numeric_value,
                evidence_numbers=sql_numbers,
                previous_value=f_item.claimed_previous_value,
                current_value=f_item.claimed_current_value,
                is_percentage_change=f_item.is_percentage_change,
            )
            det_checks.append(n_chk)
            issue_codes.extend(n_chk.issue_codes)

        # 6. Link EvidenceRecords to Finding
        seen_ev_ids: set[uuid.UUID] = set()
        for idx, (ev, rel_type) in enumerate(linked_evidence, start=1):
            if ev.id in seen_ev_ids:
                continue
            seen_ev_ids.add(ev.id)
            db.add(
                FindingEvidence(
                    finding_id=finding.id,
                    evidence_id=ev.id,
                    relationship_type=rel_type,
                    relevance_order=idx,
                )
            )

        # 7. Decompose Claims & Enforce Observation vs Causal/Explanation Rules
        raw_claims = decompose_finding_into_claims(f_item.finding_text, f_item.finding_type)
        has_causal_wording = bool(_CAUSAL_WORD_RE.search(f_item.finding_text))
        decomposed_claims: list[DecomposedClaim] = []
        finding_lims: list[str] = []

        if not det_checks:
            issue_codes.append(ISSUE_MISSING_EVIDENCE)

        any_contradicted = any(c.status == "contradicted" for c in det_checks)
        any_unsupported = any(c.status == "unsupported" for c in det_checks)
        any_unverifiable = any(c.status == "unverifiable" for c in det_checks)
        any_stale = any(c.status == "partially_supported" for c in det_checks)
        any_supported = any(c.status in ("supported", "partially_supported") for c in det_checks)

        # Detect cross-source numeric conflict (SQL vs document numbers)
        if sql_numbers and doc_texts and f_item.claimed_numeric_value is None:
            doc_nums: list[float] = []
            for dt in doc_texts:
                for m in _NUMBER_IN_TEXT_RE.findall(dt):
                    try:
                        doc_nums.append(float(m))
                    except ValueError:
                        pass
            if doc_nums and not any(
                math.isclose(sn, dn, rel_tol=0.01, abs_tol=1e-6)
                for sn in sql_numbers
                for dn in doc_nums
            ):
                # Check if both mention percentages or counts that conflict
                if any("%" in dt for dt in doc_texts):
                    issue_codes.append(ISSUE_CONFLICTING_EVIDENCE)
                    finding_lims.append("Document numeric percentages differ from executed SQL values.")

        for rc in raw_claims:
            ckind = rc["claim_kind"]
            if ckind == "causal_inference" or (has_causal_wording and ckind != "observation"):
                issue_codes.append(ISSUE_UNSUPPORTED_CAUSAL_INFERENCE)
                decomposed_claims.append(
                    DecomposedClaim(
                        claim_text=rc["claim_text"],
                        claim_kind="causal_inference",
                        status="unsupported",
                        issue_codes=[ISSUE_UNSUPPORTED_CAUSAL_INFERENCE],
                        reason="Observational SQL, correlation, or document notes cannot establish causation.",
                    )
                )
            elif ckind == "explanation" and not doc_texts:
                issue_codes.append(ISSUE_UNSUPPORTED_EXPLANATION)
                decomposed_claims.append(
                    DecomposedClaim(
                        claim_text=rc["claim_text"],
                        claim_kind="explanation",
                        status="unsupported",
                        issue_codes=[ISSUE_UNSUPPORTED_EXPLANATION],
                        reason="No supporting document or explanatory evidence was linked.",
                    )
                )
            elif ckind == "hypothesis":
                decomposed_claims.append(
                    DecomposedClaim(
                        claim_text=rc["claim_text"],
                        claim_kind="hypothesis",
                        status="unverifiable",
                        issue_codes=[],
                        reason="Hypotheses and recommendations are not treated as verified facts.",
                    )
                )
            else:
                if any_contradicted:
                    st: VerificationStatus = "contradicted"
                elif not det_checks or not any_supported:
                    st = "unsupported" if any_unsupported else "unverifiable"
                elif any_stale or any_unsupported:
                    st = "partially_supported"
                else:
                    st = "supported"
                decomposed_claims.append(
                    DecomposedClaim(
                        claim_text=rc["claim_text"],
                        claim_kind=ckind,  # type: ignore[arg-type]
                        status=st,
                        issue_codes=list(dict.fromkeys(issue_codes)),
                        reason="; ".join(c.detail for c in det_checks) or "No evidence provided.",
                    )
                )

        # 8. Optional Bounded LLM Semantic Verification (cannot override deterministic failures)
        semantic_result_dict: dict[str, Any] | None = None
        active_llm = llm_provider
        if active_llm is None and request.include_semantic_verification and settings.GEMINI_API_KEY:
            try:
                active_llm = GeminiProvider()
            except LLMProviderError as exc:
                semantic_result_dict = {"status": "unavailable", "reason": str(exc)}
                finding_lims.append("Semantic verification unavailable; deterministic checks preserved.")

        if (
            request.include_semantic_verification
            and active_llm is not None
            and linked_evidence
            and not any_contradicted
        ):
            valid_ev_map = {str(ev.id): ev for ev, _ in linked_evidence}
            ev_payload = [
                {
                    "evidence_id": str(ev.id),
                    "evidence_type": ev.evidence_type,
                    "source_reference": ev.source_reference,
                    "content": ev.content_snapshot_json,
                }
                for ev, _ in linked_evidence
            ]
            try:
                sem_res = active_llm.verify_claim_semantics(
                    claim_text=f_item.finding_text,
                    evidence_json=json.dumps(ev_payload, default=str, ensure_ascii=False),
                )
                parsed_sem = sem_res.parsed
                sup_ids = [eid for eid in parsed_sem.supporting_evidence_ids if eid in valid_ev_map]
                con_ids = [eid for eid in parsed_sem.contradicting_evidence_ids if eid in valid_ev_map]
                dropped = (
                    len(sup_ids) != len(parsed_sem.supporting_evidence_ids)
                    or len(con_ids) != len(parsed_sem.contradicting_evidence_ids)
                )
                if dropped:
                    finding_lims.append("Unverified evidence IDs returned by semantic verifier were excluded.")
                semantic_result_dict = {
                    "verdict": parsed_sem.verdict,
                    "explanation": parsed_sem.explanation,
                    "supporting_evidence_ids": sup_ids,
                    "contradicting_evidence_ids": con_ids,
                    "limitations": parsed_sem.limitations,
                }
                if parsed_sem.verdict == "contradicted":
                    any_contradicted = True
                    issue_codes.append(ISSUE_CONFLICTING_EVIDENCE)
            except (LLMProviderError, NotImplementedError) as exc:
                semantic_result_dict = {"status": "unavailable", "reason": str(exc)}
                finding_lims.append("Semantic verification unavailable; deterministic checks preserved.")

        # 9. Compute Final Finding Status (deterministic failures & causality never overridden)
        dedup_issues = list(dict.fromkeys(issue_codes))
        if f_item.finding_type == "recommendation":
            final_status: VerificationStatus = "not_applicable"
        elif any_contradicted:
            final_status = "contradicted"
        elif ISSUE_MISSING_EVIDENCE in dedup_issues:
            final_status = "unverifiable"
        elif not any_supported:
            final_status = "unsupported" if (any_unsupported or ISSUE_UNSUPPORTED_CAUSAL_INFERENCE in dedup_issues) else "unverifiable"
        elif (
            ISSUE_UNSUPPORTED_CAUSAL_INFERENCE in dedup_issues
            or ISSUE_UNSUPPORTED_EXPLANATION in dedup_issues
            or ISSUE_CONFLICTING_EVIDENCE in dedup_issues
            or any_stale
            or any_unsupported
            or any_unverifiable
        ):
            # If every claim was causal/unsupported, mark unsupported; if observation supported/partially_supported, partially_supported
            has_supported_obs = any(dc.status in ("supported", "partially_supported") for dc in decomposed_claims)
            final_status = "partially_supported" if has_supported_obs else "unsupported"
        else:
            final_status = "supported"

        finding.verification_status = final_status
        finding.provenance_json = {
            "query_execution_ids": [str(x) for x in f_item.query_execution_ids],
            "document_chunk_ids": [str(x) for x in f_item.document_chunk_ids],
            "analysis_run_ids": [str(x) for x in f_item.analysis_run_ids],
        }
        explanation_parts = [c.detail for c in det_checks]
        if ISSUE_UNSUPPORTED_CAUSAL_INFERENCE in dedup_issues:
            explanation_parts.append("Causal wording is unsupported by observational evidence.")
        if not explanation_parts:
            explanation_parts.append("No evidence was linked to this finding.")

        vrun = VerificationRun(
            owner_id=owner_id,
            investigation_id=inv.id,
            finding_id=finding.id,
            verification_status=final_status,
            issue_codes_json=dedup_issues,
            explanation=" ".join(explanation_parts),
            decomposed_claims_json=[dc.model_dump() for dc in decomposed_claims],
            deterministic_checks_json=[dc.model_dump(mode="json") for dc in det_checks],
            semantic_checks_json=semantic_result_dict,
            limitations_json=list(dict.fromkeys(finding_lims)),
        )
        db.add(vrun)
        created_findings.append(finding)
        created_runs.append(vrun)
        all_limitations.extend(finding_lims)

    db.commit()
    for f in created_findings:
        db.refresh(f)
    for vr in created_runs:
        db.refresh(vr)

    return get_investigation_verification(db, investigation_id=inv.id, owner_id=owner_id)


def _to_run_response(vr: VerificationRun) -> VerificationRunResponse:
    return VerificationRunResponse(
        id=vr.id,
        investigation_id=vr.investigation_id,
        finding_id=vr.finding_id,
        verification_status=vr.verification_status,
        issue_codes=list(vr.issue_codes_json or []),
        explanation=vr.explanation,
        decomposed_claims=[DecomposedClaim.model_validate(c) for c in (vr.decomposed_claims_json or [])],
        deterministic_checks=[DeterministicCheckResult.model_validate(c) for c in (vr.deterministic_checks_json or [])],
        semantic_checks=vr.semantic_checks_json,
        limitations=list(vr.limitations_json or []),
        verified_at=vr.verified_at,
    )


def get_investigation_verification(
    db: Session,
    *,
    investigation_id: uuid.UUID,
    owner_id: uuid.UUID | None = None,
) -> InvestigationVerificationResponse:
    inv = db.get(Investigation, investigation_id)
    if inv is None or (owner_id is not None and inv.owner_id != owner_id):
        raise InvestigationNotFoundError("not_found", "Investigation not found.")

    findings = list(
        db.execute(
            select(Finding)
            .where(Finding.investigation_id == investigation_id)
            .order_by(Finding.created_at.asc())
        )
        .scalars()
        .all()
    )
    runs = list(
        db.execute(
            select(VerificationRun)
            .where(VerificationRun.investigation_id == investigation_id)
            .order_by(VerificationRun.verified_at.asc())
        )
        .scalars()
        .all()
    )
    ev_records = list(
        db.execute(
            select(EvidenceRecord)
            .where(EvidenceRecord.investigation_id == investigation_id)
            .order_by(EvidenceRecord.created_at.asc())
        )
        .scalars()
        .all()
    )

    statuses = [f.verification_status for f in findings]
    if not statuses:
        overall: VerificationStatus = "unverifiable"
    elif "contradicted" in statuses:
        overall = "contradicted"
    elif all(s == "supported" for s in statuses):
        overall = "supported"
    elif all(s == "unsupported" for s in statuses):
        overall = "unsupported"
    elif any(s in ("supported", "partially_supported") for s in statuses):
        overall = "partially_supported"
    else:
        overall = "unverifiable"

    lims: list[str] = []
    for vr in runs:
        lims.extend(vr.limitations_json or [])

    return InvestigationVerificationResponse(
        investigation_id=investigation_id,
        overall_status=overall,
        findings=[FindingResponse.model_validate(f) for f in findings],
        verification_runs=[_to_run_response(vr) for vr in runs],
        evidence_records=[EvidenceRecordResponse.model_validate(e) for e in ev_records],
        limitations=list(dict.fromkeys(lims)),
    )


def get_finding_detail(
    db: Session, finding_id: uuid.UUID, *, owner_id: uuid.UUID | None = None
) -> FindingResponse:
    f = db.get(Finding, finding_id)
    if f is None or (owner_id is not None and f.owner_id != owner_id):
        raise FindingNotFoundError("not_found", "Finding not found.")
    return FindingResponse.model_validate(f)


def get_finding_evidence(
    db: Session, finding_id: uuid.UUID, *, owner_id: uuid.UUID | None = None
) -> list[FindingEvidenceLinkResponse]:
    f = db.get(Finding, finding_id)
    if f is None or (owner_id is not None and f.owner_id != owner_id):
        raise FindingNotFoundError("not_found", "Finding not found.")
    links = list(
        db.execute(
            select(FindingEvidence)
            .where(FindingEvidence.finding_id == finding_id)
            .order_by(FindingEvidence.relevance_order.asc())
        )
        .scalars()
        .all()
    )
    return [
        FindingEvidenceLinkResponse(
            relationship_type=lnk.relationship_type,
            relevance_order=lnk.relevance_order,
            evidence=EvidenceRecordResponse.model_validate(lnk.evidence),
        )
        for lnk in links
    ]


def get_finding_verification(
    db: Session, finding_id: uuid.UUID, *, owner_id: uuid.UUID | None = None
) -> list[VerificationRunResponse]:
    f = db.get(Finding, finding_id)
    if f is None or (owner_id is not None and f.owner_id != owner_id):
        raise FindingNotFoundError("not_found", "Finding not found.")
    runs = list(
        db.execute(
            select(VerificationRun)
            .where(VerificationRun.finding_id == finding_id)
            .order_by(VerificationRun.verified_at.asc())
        )
        .scalars()
        .all()
    )
    return [_to_run_response(vr) for vr in runs]
