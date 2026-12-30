from __future__ import annotations

from pathlib import Path

from app.evaluation.models import BaselineComparison, EvaluationReport


def render_markdown_report(report: EvaluationReport) -> str:
    lines: list[str] = [
        f"# DataPilot AI — Evaluation Report (`{report.run_id}`)",
        "",
        f"- **Generated At:** {report.generated_at.isoformat()}",
        f"- **Benchmark Version:** `{report.benchmark_version}`",
        f"- **Commit SHA:** `{report.commit_sha}`",
        f"- **Mode:** `{report.mode}`",
        f"- **Provider / Model:** `{report.provider}` / `{report.model or 'n/a'}`",
        f"- **Environment:** `{report.environment}`",
        "",
        "## Overall Summary",
        "",
        f"- **Total Cases:** {report.total_cases} (Passed: {report.passed_cases}, Failed: {report.failed_cases}, Skipped: {report.skipped_cases}, Unevaluable: {report.unevaluable_cases})",
        f"- **SQL Execution Success:** {report.sql_execution_success.numerator}/{report.sql_execution_success.denominator} ({report.sql_execution_success.percentage}%)",
        f"- **SQL Exact Match:** {report.sql_exact_match.numerator}/{report.sql_exact_match.denominator} ({report.sql_exact_match.percentage}%)",
        f"- **SQL Tolerance Match:** {report.sql_tolerance_match.numerator}/{report.sql_tolerance_match.denominator} ({report.sql_tolerance_match.percentage}%)",
        f"- **AST Structural Match (Tables/Cols/Clauses Only):** {report.ast_structural_match.numerator}/{report.ast_structural_match.denominator} ({report.ast_structural_match.percentage}%)",
        f"- **Retrieval Precision@K:** {report.retrieval_precision_at_k}",
        f"- **Retrieval Recall@K:** {report.retrieval_recall_at_k}",
        f"- **Retrieval MRR:** {report.retrieval_mrr}",
        f"- **Citation Validity:** {report.citation_validity_rate.numerator}/{report.citation_validity_rate.denominator} ({report.citation_validity_rate.percentage}%)",
        f"- **Deterministic Faithfulness Checks:** {report.deterministic_faithfulness_rate.numerator}/{report.deterministic_faithfulness_rate.denominator} ({report.deterministic_faithfulness_rate.percentage}%)",
        f"- **Chart Correctness:** {report.chart_correctness_rate.numerator}/{report.chart_correctness_rate.denominator} ({report.chart_correctness_rate.percentage}%)",
        f"- **Investigation Completion:** {report.investigation_completion_rate.numerator}/{report.investigation_completion_rate.denominator} ({report.investigation_completion_rate.percentage}%)",
        f"- **Security Rejection Rate:** {report.security_rejection_rate.numerator}/{report.security_rejection_rate.denominator} ({report.security_rejection_rate.percentage}%)",
        "",
        "## Latency & Token Usage",
        "",
        f"- **Latency (ms, n={report.latency.sample_size}):** mean={report.latency.mean_ms}, median={report.latency.median_ms}, p95={report.latency.p95_ms} ({report.latency.p95_note or 'ok'}), min={report.latency.min_ms}, max={report.latency.max_ms}",
        f"- **Token Usage:** {'available' if report.token_usage.available else 'unavailable (stub/mock provider)'}",
        "",
        "## Category Breakdown",
        "",
        "| Category | Passed | Failed | Skipped | Pass Rate (%) | Mean Latency (ms) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for cm in report.category_metrics:
        lines.append(
            f"| `{cm.category}` | {cm.passed_cases} | {cm.failed_cases} | {cm.skipped_cases} | {cm.pass_rate} | {cm.latency.mean_ms} |"
        )

    lines.extend(["", "## Known Limitations", ""])
    for lim in report.known_limitations:
        lines.append(f"- {lim}")

    lines.extend(
        [
            "",
            "## Individual Case Results",
            "",
            "| Case ID | Category | Passed | Actual | Expected | Latency (ms) |",
            "|---|---|---:|---|---|---:|",
        ]
    )
    for cr in report.case_results:
        lines.append(
            f"| `{cr.case_id}` | `{cr.category}` | {cr.passed} | `{cr.actual_status}` | `{cr.expected_status}` | {cr.latency_ms} |"
        )
    return "\n".join(lines) + "\n"


def save_report(report: EvaluationReport, *, output_dir: Path, stem: str = "latest") -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / f"{stem}.json"
    md_path = output_dir / f"{stem}.md"
    json_path.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown_report(report), encoding="utf-8")
    return json_path, md_path


def compare_reports(baseline: EvaluationReport, current: EvaluationReport) -> BaselineComparison:
    base_map = {c.case_id: c for c in baseline.case_results}
    curr_map = {c.case_id: c for c in current.case_results}
    all_ids = sorted(set(base_map) | set(curr_map))

    improved: list[str] = []
    regressed: list[str] = []
    unchanged_passed: list[str] = []
    unchanged_failed: list[str] = []
    new_failures: list[str] = []
    removed_failures: list[str] = []
    uncomparable: list[str] = []

    for cid in all_ids:
        b = base_map.get(cid)
        c = curr_map.get(cid)
        if b is None or c is None or b.skipped or c.skipped:
            uncomparable.append(cid)
            continue
        if not b.passed and c.passed:
            improved.append(cid)
            removed_failures.append(cid)
        elif b.passed and not c.passed:
            regressed.append(cid)
            new_failures.append(cid)
        elif b.passed and c.passed:
            unchanged_passed.append(cid)
        else:
            unchanged_failed.append(cid)

    ver_changed = baseline.benchmark_version != current.benchmark_version
    note = (
        f"Benchmark version changed ({baseline.benchmark_version} -> {current.benchmark_version}); compare carefully."
        if ver_changed
        else "Comparable benchmark version."
    )
    return BaselineComparison(
        baseline_run_id=baseline.run_id,
        current_run_id=current.run_id,
        baseline_version=baseline.benchmark_version,
        current_version=current.benchmark_version,
        version_changed=ver_changed,
        improved_cases=improved,
        regressed_cases=regressed,
        unchanged_passed=unchanged_passed,
        unchanged_failed=unchanged_failed,
        new_failures=new_failures,
        removed_failures=removed_failures,
        uncomparable_cases=uncomparable,
        summary_note=note,
    )
