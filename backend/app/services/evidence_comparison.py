import re
from typing import Any

from app.schemas.combined_investigation import (
    DocumentEvidenceItem,
    EvidenceComparisonSummary,
    GroupComparisonResult,
    SQLEvidenceSummary,
    TemporalComparisonResult,
)

_MONTH_NUMS = {
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}
_ISO_YM_RE = re.compile(r"\b(20\d{2})-(0[1-9]|1[0-2])(?:-\d{2})?\b")
_MONTH_WORD_RE = re.compile(
    r"\b(january|jan|february|feb|march|mar|april|apr|may|june|jun|july|jul|august|aug|september|sept|sep|october|oct|november|nov|december|dec)\b",
    re.IGNORECASE,
)


def _extract_time_markers(texts: list[str]) -> tuple[list[str], list[tuple[int | None, int]]]:
    labels: list[str] = []
    seen: set[str] = set()
    parsed: list[tuple[int | None, int]] = []

    for txt in texts:
        for ym in _ISO_YM_RE.finditer(txt):
            year = int(ym.group(1))
            month = int(ym.group(2))
            label = f"{year:04d}-{month:02d}"
            if label not in seen:
                seen.add(label)
                labels.append(label)
            parsed.append((year, month))
        for mw in _MONTH_WORD_RE.finditer(txt):
            word = mw.group(1).lower()
            month = _MONTH_NUMS[word]
            label = mw.group(1).capitalize()
            if label not in seen:
                seen.add(label)
                labels.append(label)
            parsed.append((None, month))
    return labels, parsed


def _compare_temporal(
    sql_evidence: SQLEvidenceSummary,
    doc_evidence: list[DocumentEvidenceItem],
) -> TemporalComparisonResult:
    sql_texts: list[str] = []
    for row in sql_evidence.rows[:100]:
        for cell in row:
            if cell is not None:
                sql_texts.append(str(cell))
    doc_texts = [d.passage for d in doc_evidence]

    sql_labels, sql_parsed = _extract_time_markers(sql_texts)
    doc_labels, doc_parsed = _extract_time_markers(doc_texts)

    if not sql_parsed or not doc_parsed:
        return TemporalComparisonResult(
            alignment="unknown",
            sql_time_markers=sql_labels,
            document_time_markers=doc_labels,
            note="Insufficient explicit temporal markers in SQL results or documents to align periods.",
        )

    sql_months = {m for _, m in sql_parsed}
    doc_months = {m for _, m in doc_parsed}
    if sql_months & doc_months:
        return TemporalComparisonResult(
            alignment="overlapping",
            sql_time_markers=sql_labels,
            document_time_markers=doc_labels,
            note="Document time markers overlap with the period observed in SQL results.",
        )

    min_sql, max_sql = min(sql_months), max(sql_months)
    min_doc, max_doc = min(doc_months), max(doc_months)
    if max_doc < min_sql:
        return TemporalComparisonResult(
            alignment="document_precedes_sql",
            sql_time_markers=sql_labels,
            document_time_markers=doc_labels,
            note="Documented events precede the observed SQL period.",
        )
    if min_doc > max_sql:
        return TemporalComparisonResult(
            alignment="document_follows_sql",
            sql_time_markers=sql_labels,
            document_time_markers=doc_labels,
            note="Documented events occur after the observed SQL period.",
        )
    return TemporalComparisonResult(
        alignment="disjoint",
        sql_time_markers=sql_labels,
        document_time_markers=doc_labels,
        note="SQL results and documents reference non-overlapping periods.",
    )


def _compare_groups(
    sql_evidence: SQLEvidenceSummary,
    doc_evidence: list[DocumentEvidenceItem],
) -> GroupComparisonResult:
    if not sql_evidence.rows or not sql_evidence.columns:
        return GroupComparisonResult(
            match_status="not_applicable",
            note="No SQL rows available for group comparison.",
        )

    group_values: list[str] = []
    seen: set[str] = set()
    for col_idx, col in enumerate(sql_evidence.columns):
        col_type = (col.data_type or "").lower()
        if any(tok in col_type for tok in ("int", "float", "numeric", "decimal", "bool", "date", "time")):
            continue
        for row in sql_evidence.rows[:50]:
            if col_idx >= len(row):
                continue
            val = row[col_idx]
            if val is None:
                continue
            s = str(val).strip()
            if not s or _ISO_YM_RE.match(s) or s.replace(".", "", 1).isdigit():
                continue
            if s not in seen:
                seen.add(s)
                group_values.append(s)

    if not group_values:
        return GroupComparisonResult(
            match_status="not_applicable",
            note="No categorical group columns detected in SQL results.",
        )

    combined_doc_text = " \n ".join(d.passage.lower() for d in doc_evidence)
    matched: list[str] = []
    unmatched: list[str] = []
    for g in group_values:
        if g.lower() in combined_doc_text:
            matched.append(g)
        else:
            unmatched.append(g)

    if matched and not unmatched:
        status = "exact_match"
        note = "All SQL group values appear in the retrieved document passages."
    elif matched:
        status = "partial_or_ambiguous"
        note = "Some SQL group values appear in documents while others are absent."
    else:
        status = "unmatched"
        note = "None of the SQL group values appear verbatim in the retrieved document passages."

    return GroupComparisonResult(
        match_status=status,
        sql_groups=group_values,
        matched_groups=matched,
        unmatched_sql_groups=unmatched,
        note=note,
    )


def compare_sql_and_document_evidence(
    *,
    sql_evidence: SQLEvidenceSummary,
    document_evidence: list[DocumentEvidenceItem],
) -> EvidenceComparisonSummary:
    """
    Deterministically compare structured SQL findings against retrieved document
    passages before LLM synthesis, separating verified observations from hypotheses.
    """
    temporal = _compare_temporal(sql_evidence, document_evidence)
    groups = _compare_groups(sql_evidence, document_evidence)

    agreements: list[str] = []
    contradictions: list[str] = []
    verified_observations: list[str] = []
    document_statements: list[str] = []

    if sql_evidence.status == "completed" and sql_evidence.row_count > 0:
        verified_observations.append(
            f"SQL execution {sql_evidence.query_execution_id} returned {sql_evidence.row_count} row(s)."
        )
    elif sql_evidence.status == "completed" and sql_evidence.row_count == 0:
        verified_observations.append("SQL execution succeeded but returned 0 rows.")

    for d in document_evidence:
        page_label = f"p. {d.page_start}" if d.page_start is not None else "no page number"
        document_statements.append(
            f"{d.filename} (v{d.document_version}, chunk {d.chunk_index}, {page_label}) retrieved."
        )

    if temporal.alignment == "overlapping":
        agreements.append("SQL results and document passages reference overlapping time periods.")
    elif temporal.alignment in ("disjoint", "document_follows_sql"):
        contradictions.append(temporal.note)

    if groups.match_status == "exact_match":
        agreements.append("SQL categorical groups match terms in retrieved documents.")
    elif groups.match_status == "unmatched" and document_evidence:
        contradictions.append(groups.note)

    if sql_evidence.status == "completed" and sql_evidence.row_count == 0 and document_evidence:
        contradictions.append(
            "Documents contain relevant passages, but the executed SQL query returned 0 matching rows."
        )
    elif sql_evidence.status == "completed" and sql_evidence.row_count > 0 and not document_evidence:
        contradictions.append(
            "SQL returned numerical evidence, but no matching document passages were retrieved."
        )

    return EvidenceComparisonSummary(
        temporal=temporal,
        groups=groups,
        agreements=agreements,
        contradictions=contradictions,
        verified_observations=verified_observations,
        document_statements=document_statements,
        possible_explanations=[],
        unsupported_hypotheses=[],
        causation_established=False,
    )
