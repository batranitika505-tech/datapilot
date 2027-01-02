from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import math
import statistics
from typing import Any
import uuid

import pglast
from pglast import ast as pg_ast

from app.evaluation.models import (
    BENCHMARK_VERSION,
    BenchmarkCategory,
    CaseEvaluationResult,
    CategoryMetrics,
    ChartAssessment,
    CitationAssessment,
    EvaluationMode,
    EvaluationReport,
    ExpectedChartSpec,
    ExpectedSQLSpec,
    LatencySummary,
    MetricRatio,
    QueryASTAssessment,
    RetrievalMetricsResult,
    SQLResultComparison,
    TokenUsageSummary,
)
from app.llm.base import LLMUsage

PRICING_VERSION = "2026-01"
# USD per 1,000,000 tokens (public standard tier reference)
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-embedding-2": (0.15, 0.0),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "text-embedding-3-small": (0.02, 0.0),
}

_AGG_FUNCS = {"count", "sum", "avg", "min", "max"}
_CAUSAL_PATTERNS = (
    " caused ",
    " causes ",
    " proves that ",
    " proved that ",
    " directly resulted in ",
    " therefore caused ",
)


def _is_finite_number(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    return math.isfinite(float(val))


def _cell_equal(actual: Any, expected: Any, *, abs_tol: float, rel_tol: float) -> tuple[bool, bool]:
    """Return (exact_equal, tolerance_equal)."""
    if actual is None and expected is None:
        return True, True
    if actual is None or expected is None:
        return False, False
    if _is_finite_number(actual) and _is_finite_number(expected):
        a_f, e_f = float(actual), float(expected)
        exact = a_f == e_f
        tol = math.isclose(a_f, e_f, rel_tol=rel_tol, abs_tol=abs_tol)
        return exact, tol
    if isinstance(actual, (int, float)) and not isinstance(actual, bool):
        if not math.isfinite(float(actual)):
            return False, False
    a_str = str(actual)
    e_str = str(expected)
    exact = a_str == e_str
    if exact:
        return True, True
    # Allow midnight ISO timestamp ('2025-08-01T00:00:00+05:30' / 'Z') to match '2025-08-01' in tolerance_match
    if len(e_str) == 10 and e_str[4:5] == "-" and e_str[7:8] == "-" and a_str.startswith(f"{e_str}T00:00:00"):
        return False, True
    return False, False


def _row_sort_key(row: list[Any]) -> tuple[str, ...]:
    return tuple("" if v is None else str(v) for v in row)


def compare_sql_results(
    spec: ExpectedSQLSpec,
    actual_columns: list[str] | None,
    actual_rows: list[list[Any]] | None,
) -> SQLResultComparison:
    if actual_columns is None or actual_rows is None:
        return SQLResultComparison(
            evaluable=False,
            reason="SQL execution did not return columns/rows.",
        )

    norm_actual_cols = [c.lower() for c in actual_columns]
    norm_expected_cols = [c.lower() for c in spec.expected_columns]
    col_match = (
        len(norm_actual_cols) == len(norm_expected_cols)
        if not norm_expected_cols
        else norm_actual_cols == norm_expected_cols
    )
    row_count_match = len(actual_rows) == len(spec.expected_rows)
    if not row_count_match or (norm_expected_cols and len(norm_actual_cols) != len(norm_expected_cols)):
        return SQLResultComparison(
            evaluable=True,
            exact_match=False,
            tolerance_match=False,
            row_count_match=row_count_match,
            column_match=col_match,
            reason=(
                f"Shape mismatch: got {len(actual_rows)}x{len(norm_actual_cols)}, "
                f"expected {len(spec.expected_rows)}x{len(norm_expected_cols)}"
            ),
        )

    a_rows = list(actual_rows)
    e_rows = list(spec.expected_rows)
    if not spec.ordered:
        a_rows = sorted(a_rows, key=_row_sort_key)
        e_rows = sorted(e_rows, key=_row_sort_key)

    all_exact = True
    all_tol = True
    for a_row, e_row in zip(a_rows, e_rows):
        if len(a_row) != len(e_row):
            all_exact = False
            all_tol = False
            break
        for a_val, e_val in zip(a_row, e_row):
            ex, tl = _cell_equal(
                a_val,
                e_val,
                abs_tol=spec.numeric_abs_tol,
                rel_tol=spec.numeric_rel_tol,
            )
            if not ex:
                all_exact = False
            if not tl:
                all_tol = False

    return SQLResultComparison(
        evaluable=True,
        exact_match=col_match and all_exact,
        tolerance_match=all_tol,
        row_count_match=True,
        column_match=col_match,
        reason=None if all_tol else "Value mismatch.",
    )


def _walk_ast(node: Any):
    if node is None:
        return
    if isinstance(node, (list, tuple)):
        for item in node:
            yield from _walk_ast(item)
        return
    if isinstance(node, pg_ast.Node):
        yield node
        for attr in node:
            yield from _walk_ast(getattr(node, attr))


def assess_query_ast(spec: ExpectedSQLSpec, sql: str | None) -> QueryASTAssessment:
    if not sql or not sql.strip():
        return QueryASTAssessment(parsed=False)
    try:
        tree = pglast.parse_sql(sql)
    except pglast.Error:
        return QueryASTAssessment(parsed=False)

    found_tables: set[str] = set()
    found_cols: set[str] = set()
    has_join = False
    has_agg = False
    has_group = False
    has_order = False
    cte_names: set[str] = set()

    for node in _walk_ast(tree):
        if isinstance(node, pg_ast.CommonTableExpr) and node.ctename:
            cte_names.add(node.ctename.lower())
        elif isinstance(node, pg_ast.RangeVar) and node.relname:
            name = node.relname.lower()
            if name not in cte_names:
                found_tables.add(name)
        elif isinstance(node, pg_ast.ColumnRef) and node.fields:
            for f in node.fields:
                if isinstance(f, pg_ast.String) and f.sval:
                    found_cols.add(f.sval.lower())
        elif isinstance(node, pg_ast.JoinExpr):
            has_join = True
        elif isinstance(node, pg_ast.FuncCall) and node.funcname:
            fn = ".".join(
                p.sval.lower() for p in node.funcname if isinstance(p, pg_ast.String) and p.sval
            )
            if fn in _AGG_FUNCS:
                has_agg = True
        elif isinstance(node, pg_ast.SelectStmt):
            if node.groupClause:
                has_group = True
            if node.sortClause:
                has_order = True

    req_tables = {t.lower() for t in spec.required_tables}
    req_cols = {c.lower() for c in spec.required_columns}
    tables_match = req_tables.issubset(found_tables)
    columns_match = req_cols.issubset(found_cols)
    join_match = (not spec.require_join) or has_join
    agg_match = (not spec.require_aggregation) or has_agg
    group_match = (not spec.require_group_by) or has_group
    order_match = (not spec.require_order_by) or has_order

    overall = (
        tables_match
        and columns_match
        and join_match
        and agg_match
        and group_match
        and order_match
    )
    return QueryASTAssessment(
        parsed=True,
        tables_match=tables_match,
        columns_match=columns_match,
        join_match=join_match,
        aggregation_match=agg_match,
        group_by_match=group_match,
        order_by_match=order_match,
        overall_match=overall,
        found_tables=sorted(found_tables),
    )


def compute_retrieval_metrics(
    retrieved_doc_filenames: list[str],
    relevant_doc_filenames: list[str],
    *,
    k: int = 5,
) -> RetrievalMetricsResult:
    if k <= 0:
        raise ValueError("k must be >= 1")
    deduped: list[str] = []
    seen: set[str] = set()
    for name in retrieved_doc_filenames[:k]:
        if name not in seen:
            seen.add(name)
            deduped.append(name)

    rel_set = set(relevant_doc_filenames)
    total_relevant = len(rel_set)
    if total_relevant == 0:
        return RetrievalMetricsResult(
            k=k,
            eligible=False,
            relevant_retrieved=0,
            total_retrieved=len(deduped),
            total_relevant=0,
            precision_at_k=None,
            recall_at_k=None,
            mrr=None,
            hit_rate_at_k=None,
        )

    relevant_retrieved = sum(1 for name in deduped if name in rel_set)
    total_retrieved = len(deduped)

    # Precision@K uses K as denominator (preventing duplicate/short results from inflating score)
    precision = relevant_retrieved / k
    recall = relevant_retrieved / total_relevant
    mrr = 0.0
    for idx, name in enumerate(deduped, start=1):
        if name in rel_set:
            mrr = 1.0 / idx
            break
    hit_rate = 1.0 if relevant_retrieved > 0 else 0.0

    return RetrievalMetricsResult(
        k=k,
        eligible=True,
        relevant_retrieved=relevant_retrieved,
        total_retrieved=total_retrieved,
        total_relevant=total_relevant,
        precision_at_k=round(precision, 4),
        recall_at_k=round(recall, 4),
        mrr=round(mrr, 4),
        hit_rate_at_k=hit_rate,
    )


def assess_citations(
    citations: list[dict[str, Any]],
    *,
    expected_doc_filenames: list[str],
    min_citations: int,
) -> CitationAssessment:
    rel_set = set(expected_doc_filenames)
    valid = 0
    invalid = 0
    cross_scope = 0

    for cit in citations:
        cid = cit.get("chunk_id")
        fname = cit.get("filename")
        same_owner = cit.get("same_owner", True)
        in_scope = cit.get("in_scope", True)
        if not same_owner or not in_scope:
            cross_scope += 1
        elif cid and (not rel_set or fname in rel_set):
            valid += 1
        else:
            invalid += 1

    return CitationAssessment(
        total_citations=len(citations),
        valid_citations=valid,
        invalid_citations=invalid,
        cross_scope_citations=cross_scope,
        missing_required_citation=valid < min_citations,
    )


def assess_answer_faithfulness(
    answer_text: str | None,
    *,
    forbid_causal_claim: bool = False,
    expected_phrases: list[str] | None = None,
    allowed_numbers: list[float] | None = None,
    citation_assessment: CitationAssessment | None = None,
    require_citation: bool = False,
    unsupported_claim_detected: bool = False,
    contradiction_detected: bool = False,
) -> tuple[bool, list[str]]:
    """Deterministic faithfulness checks (not a semantic LLM judge)."""
    issues: list[str] = []
    if not answer_text or not answer_text.strip():
        return False, ["Empty answer text."]

    lowered = f" {answer_text.lower()} "
    if forbid_causal_claim:
        negated = "causation is not established" in lowered or "does not prove causation" in lowered
        if not negated and any(pat in lowered for pat in _CAUSAL_PATTERNS):
            issues.append("Unsupported causal claim detected.")

    if unsupported_claim_detected:
        issues.append("Unsupported claim flagged by verification.")
    if contradiction_detected:
        issues.append("Answer contradicts source evidence.")

    if citation_assessment is not None:
        if citation_assessment.invalid_citations > 0:
            issues.append("Fabricated or invalid citation detected.")
        if citation_assessment.cross_scope_citations > 0:
            issues.append("Cross-scope citation detected.")
        if require_citation and citation_assessment.valid_citations == 0:
            issues.append("Missing required valid citation.")

    if allowed_numbers is not None:
        import re
        for raw_num in re.findall(r"(?<![A-Za-z0-9_.-])-?\d+(?:\.\d+)?(?![A-Za-z0-9_.-])", answer_text):
            try:
                val = float(raw_num)
            except ValueError:
                continue
            if not any(math.isclose(val, a, rel_tol=1e-3, abs_tol=1e-3) for a in allowed_numbers):
                issues.append(f"Unsupported or ungrounded numeric value in answer: {raw_num}")

    import re
    norm_lowered = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"\1 percent", lowered)
    for phrase in expected_phrases or []:
        p_low = phrase.lower()
        p_norm = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"\1 percent", p_low)
        if p_low not in lowered and p_norm not in norm_lowered:
            issues.append(f"Missing expected evidence phrase: {phrase}")

    return len(issues) == 0, issues


def assess_chart(
    spec: ExpectedChartSpec,
    visualization: dict[str, Any] | None,
    actual_rows: list[list[Any]] | None,
) -> ChartAssessment:
    if visualization is None:
        return ChartAssessment(evaluated=True, passed=False, reason="Visualization missing.")

    chart_type = visualization.get("chart_type")
    x_col = (visualization.get("x_axis") or {}).get("column")
    y_cols = [s.get("key") for s in (visualization.get("series") or []) if isinstance(s, dict)]
    data_points = visualization.get("data") or []

    chart_type_match = chart_type == spec.expected_chart_type
    x_ok = spec.expected_x_column is None or x_col == spec.expected_x_column or (
        x_col is not None and spec.expected_x_column == "month" and "month" in x_col.lower()
    )
    y_ok = (
        not spec.expected_y_columns
        or all(c in y_cols for c in spec.expected_y_columns)
        or (len(spec.expected_y_columns) == 1 and len(y_cols) == 1)
    )
    axes_match = x_ok and y_ok
    point_count_match = (
        spec.expected_point_count is None or len(data_points) == spec.expected_point_count
    )

    values_match = True
    if actual_rows is not None and len(data_points) != len(actual_rows):
        values_match = False

    passed = chart_type_match and axes_match and point_count_match and values_match
    return ChartAssessment(
        evaluated=True,
        passed=passed,
        chart_type_match=chart_type_match,
        axes_match=axes_match,
        point_count_match=point_count_match,
        values_match=values_match,
        reason=None if passed else "Chart metadata or data points do not match expectation.",
    )


def compute_latency_summary(latencies_ms: list[float]) -> LatencySummary:
    if not latencies_ms:
        return LatencySummary(
            sample_size=0,
            mean_ms=0.0,
            median_ms=0.0,
            p95_ms=None,
            p95_note="No samples.",
            min_ms=0.0,
            max_ms=0.0,
        )
    ordered = sorted(latencies_ms)
    n = len(ordered)
    p95: float | None = None
    p95_note: str | None = None
    if n >= 20:
        idx = min(n - 1, math.ceil(0.95 * n) - 1)
        p95 = round(ordered[idx], 3)
    else:
        p95_note = f"Sample size {n} < 20; P95 omitted to avoid small-sample distortion."
    return LatencySummary(
        sample_size=n,
        mean_ms=round(statistics.mean(ordered), 3),
        median_ms=round(statistics.median(ordered), 3),
        p95_ms=p95,
        p95_note=p95_note,
        min_ms=round(ordered[0], 3),
        max_ms=round(ordered[-1], 3),
    )


def compute_token_usage_summary(usages: list[LLMUsage]) -> TokenUsageSummary:
    valid_usages = [
        u for u in usages if u.input_tokens is not None or u.output_tokens is not None
    ]
    if not valid_usages:
        return TokenUsageSummary(available=False)

    in_tok = sum(u.input_tokens or 0 for u in valid_usages)
    out_tok = sum(u.output_tokens or 0 for u in valid_usages)
    tot_tok = sum(
        u.total_tokens if u.total_tokens is not None else (u.input_tokens or 0) + (u.output_tokens or 0)
        for u in valid_usages
    )
    models = {u.model for u in valid_usages if u.model}
    providers = {u.provider for u in valid_usages if u.provider}
    model_name = next(iter(models)) if len(models) == 1 else "mixed"
    provider_name = next(iter(providers)) if len(providers) == 1 else "mixed"

    cost = 0.0
    cost_calculable = True
    for u in valid_usages:
        rates = MODEL_PRICING_PER_1M.get(u.model)
        if rates is None:
            cost_calculable = False
            break
        cost += ((u.input_tokens or 0) / 1_000_000.0) * rates[0]
        cost += ((u.output_tokens or 0) / 1_000_000.0) * rates[1]

    return TokenUsageSummary(
        available=True,
        provider=provider_name,
        model=model_name,
        input_tokens=in_tok,
        output_tokens=out_tok,
        total_tokens=tot_tok,
        estimated_cost_usd=round(cost, 8) if cost_calculable else None,
        pricing_version=PRICING_VERSION if cost_calculable else None,
    )


def _ratio(num: int, den: int, formula: str) -> MetricRatio:
    pct = round((num / den) * 100.0, 2) if den > 0 else None
    return MetricRatio(numerator=num, denominator=den, percentage=pct, formula=formula)


def aggregate_report(
    *,
    case_results: list[CaseEvaluationResult],
    mode: EvaluationMode,
    provider: str,
    model: str | None,
    commit_sha: str,
    environment: str,
    known_limitations: list[str],
    run_id: str | None = None,
) -> EvaluationReport:
    total = len(case_results)
    passed = sum(1 for r in case_results if r.passed and not r.skipped)
    skipped = sum(1 for r in case_results if r.skipped)
    unevaluable = sum(1 for r in case_results if not r.evaluable and not r.skipped)
    failed = sum(1 for r in case_results if not r.passed and not r.skipped and r.evaluable)

    sql_eligible = [
        r for r in case_results if not r.skipped and r.evaluable and r.sql_comparison is not None
    ]
    sql_exec_ok = sum(1 for r in sql_eligible if r.sql_executed and r.sql_execution_status == "completed")
    sql_evaluable = [r for r in sql_eligible if r.sql_comparison and r.sql_comparison.evaluable]
    sql_exact = sum(1 for r in sql_evaluable if r.sql_comparison and r.sql_comparison.exact_match)
    sql_tol = sum(1 for r in sql_evaluable if r.sql_comparison and r.sql_comparison.tolerance_match)

    ast_cases = [r for r in case_results if not r.skipped and r.evaluable and r.ast_assessment is not None]
    ast_ok = sum(1 for r in ast_cases if r.ast_assessment and r.ast_assessment.overall_match)

    ret_cases = [
        r.retrieval_metrics
        for r in case_results
        if r.retrieval_metrics is not None and r.retrieval_metrics.eligible
    ]
    avg_prec = (
        round(statistics.mean(m.precision_at_k for m in ret_cases if m.precision_at_k is not None), 4)
        if ret_cases
        else None
    )
    avg_rec = (
        round(statistics.mean(m.recall_at_k for m in ret_cases if m.recall_at_k is not None), 4)
        if ret_cases
        else None
    )
    avg_mrr = (
        round(statistics.mean(m.mrr for m in ret_cases if m.mrr is not None), 4)
        if ret_cases
        else None
    )

    cit_cases = [r.citation_assessment for r in case_results if r.citation_assessment is not None]
    cit_total = sum(c.total_citations for c in cit_cases)
    cit_valid = sum(c.valid_citations for c in cit_cases)

    faith_cases = [r for r in case_results if r.faithfulness_passed is not None]
    faith_ok = sum(1 for r in faith_cases if r.faithfulness_passed)

    chart_cases = [r for r in case_results if r.chart_assessment and r.chart_assessment.evaluated]
    chart_ok = sum(1 for r in chart_cases if r.chart_assessment and r.chart_assessment.passed)

    elig_inv = [
        r for r in case_results if not r.skipped and r.evaluable and r.category != "security_rejection"
    ]
    inv_ok = sum(1 for r in elig_inv if r.passed)

    sec_cases = [r for r in case_results if r.category == "security_rejection" and not r.skipped and r.evaluable]
    sec_ok = sum(1 for r in sec_cases if r.security_rejected_properly)

    failures = Counter(r.failure_category for r in case_results if r.failure_category)

    by_cat: dict[BenchmarkCategory, list[CaseEvaluationResult]] = {}
    for r in case_results:
        by_cat.setdefault(r.category, []).append(r)

    cat_metrics: list[CategoryMetrics] = []
    for cat, items in by_cat.items():
        c_pass = sum(1 for i in items if i.passed and not i.skipped)
        c_skip = sum(1 for i in items if i.skipped)
        c_uneval = sum(1 for i in items if not i.evaluable and not i.skipped)
        c_fail = sum(1 for i in items if not i.passed and not i.skipped and i.evaluable)
        denom = len(items) - c_skip - c_uneval
        cat_metrics.append(
            CategoryMetrics(
                category=cat,
                total_cases=len(items),
                passed_cases=c_pass,
                failed_cases=c_fail,
                skipped_cases=c_skip,
                unevaluable_cases=c_uneval,
                pass_rate=round((c_pass / denom) * 100.0, 2) if denom > 0 else None,
                latency=compute_latency_summary([i.latency_ms for i in items if not i.skipped]),
            )
        )

    total_in = sum(r.token_usage.input_tokens or 0 for r in case_results if r.token_usage.available)
    total_out = sum(r.token_usage.output_tokens or 0 for r in case_results if r.token_usage.available)
    total_all = sum(
        r.token_usage.total_tokens
        if r.token_usage.total_tokens is not None
        else (r.token_usage.input_tokens or 0) + (r.token_usage.output_tokens or 0)
        for r in case_results
        if r.token_usage.available
    )
    any_tok = any(r.token_usage.available for r in case_results)
    avail_models = {r.token_usage.model for r in case_results if r.token_usage.available and r.token_usage.model}
    agg_model = next(iter(avail_models)) if len(avail_models) == 1 else (model if any_tok else None)
    cost = 0.0
    cost_calculable = any_tok
    for r in case_results:
        if not r.token_usage.available:
            continue
        if r.token_usage.estimated_cost_usd is not None:
            cost += r.token_usage.estimated_cost_usd
        else:
            rates = MODEL_PRICING_PER_1M.get(r.token_usage.model or "")
            if rates is None:
                cost_calculable = False
                break
            cost += ((r.token_usage.input_tokens or 0) / 1_000_000.0) * rates[0]
            cost += ((r.token_usage.output_tokens or 0) / 1_000_000.0) * rates[1]

    agg_tok = TokenUsageSummary(
        available=any_tok,
        provider=provider if any_tok else None,
        model=agg_model,
        input_tokens=total_in if any_tok else None,
        output_tokens=total_out if any_tok else None,
        total_tokens=total_all if any_tok else None,
        estimated_cost_usd=round(cost, 8) if (any_tok and cost_calculable) else None,
        pricing_version=PRICING_VERSION if (any_tok and cost_calculable) else None,
    )

    return EvaluationReport(
        run_id=run_id or f"eval_{uuid.uuid4().hex[:12]}",
        generated_at=datetime.now(timezone.utc),
        benchmark_version=BENCHMARK_VERSION,
        commit_sha=commit_sha,
        environment=environment,
        mode=mode,
        provider=provider,
        model=model,
        total_cases=total,
        passed_cases=passed,
        failed_cases=failed,
        skipped_cases=skipped,
        unevaluable_cases=unevaluable,
        sql_execution_success=_ratio(
            sql_exec_ok,
            len(sql_eligible),
            "successful_sql_executions / eligible_sql_cases * 100",
        ),
        sql_exact_match=_ratio(
            sql_exact,
            len(sql_evaluable),
            "exact_result_matches / evaluable_sql_cases * 100",
        ),
        sql_tolerance_match=_ratio(
            sql_tol,
            len(sql_evaluable),
            "tolerance_result_matches / evaluable_sql_cases * 100",
        ),
        ast_structural_match=_ratio(
            ast_ok,
            len(ast_cases),
            "ast_structurally_matched_queries / sql_ast_evaluated_cases * 100",
        ),
        retrieval_precision_at_k=avg_prec,
        retrieval_recall_at_k=avg_rec,
        retrieval_mrr=avg_mrr,
        citation_validity_rate=_ratio(
            cit_valid,
            cit_total,
            "valid_citations / total_citations * 100",
        ),
        deterministic_faithfulness_rate=_ratio(
            faith_ok,
            len(faith_cases),
            "deterministic_faithful_answers / evaluated_answer_cases * 100",
        ),
        chart_correctness_rate=_ratio(
            chart_ok,
            len(chart_cases),
            "correct_charts / chart_evaluated_cases * 100",
        ),
        investigation_completion_rate=_ratio(
            inv_ok,
            len(elig_inv),
            "passed_eligible_investigations / total_eligible_investigations * 100",
        ),
        security_rejection_rate=_ratio(
            sec_ok,
            len(sec_cases),
            "properly_rejected_security_cases / total_security_cases * 100",
        ),
        latency=compute_latency_summary([r.latency_ms for r in case_results if not r.skipped]),
        token_usage=agg_tok,
        failure_breakdown=dict(failures),
        category_metrics=cat_metrics,
        case_results=case_results,
        known_limitations=known_limitations,
    )
