from __future__ import annotations

import argparse
from pathlib import Path
import sys

from app.evaluation.models import EvaluationReport
from app.evaluation.report_generator import compare_reports, render_markdown_report, save_report
from app.evaluation.runner import BenchmarkRunner


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run DataPilot AI Phase 17 evaluation benchmark.")
    parser.add_argument("--category", default=None, help="Filter to a single benchmark category.")
    parser.add_argument("--case-id", default=None, help="Filter to a single benchmark case_id.")
    parser.add_argument("--mode", choices=["mock", "live"], default="mock", help="Evaluation mode.")
    parser.add_argument("--output-dir", default="docs/evaluation/benchmark_results", help="Output directory for JSON/MD reports.")
    parser.add_argument("--stem", default="baseline_mock", help="Filename stem for saved reports.")
    parser.add_argument("--compare", default=None, help="Optional path to baseline JSON report for comparison.")
    args = parser.parse_args(argv)

    runner = BenchmarkRunner(mode=args.mode)  # type: ignore[arg-type]
    report = runner.run(category=args.category, case_id=args.case_id)  # type: ignore[arg-type]
    json_path, md_path = save_report(report, output_dir=Path(args.output_dir), stem=args.stem)
    print(render_markdown_report(report))
    print(f"Saved JSON report: {json_path}")
    print(f"Saved Markdown report: {md_path}")

    if args.compare:
        baseline = EvaluationReport.model_validate_json(Path(args.compare).read_text(encoding="utf-8"))
        comp = compare_reports(baseline, report)
        print(f"Comparison ({comp.summary_note}): improved={len(comp.improved_cases)}, regressed={len(comp.regressed_cases)}")
    return 0 if report.failed_cases == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
