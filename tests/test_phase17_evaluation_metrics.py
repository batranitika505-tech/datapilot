from datetime import datetime, timezone
import math
import unittest

from app.evaluation.benchmark_registry import get_benchmark_cases
from app.evaluation.metrics import (
    assess_answer_faithfulness,
    assess_chart,
    assess_citations,
    assess_query_ast,
    compare_sql_results,
    compute_latency_summary,
    compute_retrieval_metrics,
    compute_token_usage_summary,
)
from app.evaluation.models import (
    BENCHMARK_VERSION,
    CaseEvaluationResult,
    EvaluationReport,
    ExpectedChartSpec,
    ExpectedSQLSpec,
    LatencySummary,
    MetricRatio,
    TokenUsageSummary,
)
from app.evaluation.report_generator import compare_reports
from app.llm.base import LLMUsage


class TestPhase17EvaluationMetrics(unittest.TestCase):
    def test_benchmark_registry_has_all_10_categories_and_30_cases(self):
        cases = get_benchmark_cases()
        self.assertEqual(len(cases), 30)
        cats = {c.category for c in cases}
        self.assertEqual(len(cats), 10)
        self.assertEqual(len({c.case_id for c in cases}), 30)

    def test_sql_result_comparison_tolerance_nulls_nan_and_ordering(self):
        spec_unordered = ExpectedSQLSpec(
            ordered=False,
            expected_columns=["name", "val"],
            expected_rows=[["A", 10.0], ["B", None]],
            numeric_abs_tol=1e-3,
            numeric_rel_tol=1e-3,
        )
        # Reordered with tiny float drift -> tolerance_match True, exact_match False
        comp = compare_sql_results(spec_unordered, ["name", "val"], [["B", None], ["A", 10.0005]])
        self.assertTrue(comp.evaluable)
        self.assertFalse(comp.exact_match)
        self.assertTrue(comp.tolerance_match)

        # NaN fails safely
        comp_nan = compare_sql_results(spec_unordered, ["name", "val"], [["B", None], ["A", float("nan")]])
        self.assertFalse(comp_nan.tolerance_match)

        # None rows -> unevaluable
        comp_none = compare_sql_results(spec_unordered, None, None)
        self.assertFalse(comp_none.evaluable)

        # Ordered spec catches wrong order
        spec_ordered = ExpectedSQLSpec(
            ordered=True,
            expected_columns=["name", "val"],
            expected_rows=[["A", 10.0], ["B", 20.0]],
        )
        comp_bad_order = compare_sql_results(spec_ordered, ["name", "val"], [["B", 20.0], ["A", 10.0]])
        self.assertFalse(comp_bad_order.tolerance_match)

    def test_ast_assessment_ignores_formatting_and_catches_missing_join(self):
        spec = ExpectedSQLSpec(
            required_tables=["orders", "customers"],
            required_columns=["region", "status"],
            require_join=True,
            require_aggregation=True,
            require_group_by=True,
        )
        sql_ok = (
            "SELECT c.region, COUNT(*) AS cnt "
            "FROM s1.orders o JOIN s1.customers c ON c.id = o.customer_id "
            "WHERE o.status = 'completed' GROUP BY c.region"
        )
        ass_ok = assess_query_ast(spec, sql_ok)
        self.assertTrue(ass_ok.parsed)
        self.assertTrue(ass_ok.overall_match)

        sql_no_join = "SELECT status, COUNT(*) FROM s1.orders GROUP BY status"
        ass_bad = assess_query_ast(spec, sql_no_join)
        self.assertFalse(ass_bad.overall_match)
        self.assertFalse(ass_bad.join_match)

        self.assertFalse(assess_query_ast(spec, "SELECT * FROM").parsed)

    def test_retrieval_metrics_deduplication_and_zero_relevant(self):
        # Duplicate chunks from same doc are deduplicated
        m = compute_retrieval_metrics(["doc_b.txt", "doc_a.txt", "doc_a.txt"], ["doc_a.txt"], k=3)
        self.assertEqual(m.relevant_retrieved, 1)
        self.assertEqual(m.total_retrieved, 2)
        self.assertAlmostEqual(m.precision_at_k, 0.5)
        self.assertAlmostEqual(m.recall_at_k, 1.0)
        self.assertAlmostEqual(m.mrr, 0.5)
        self.assertEqual(m.hit_rate_at_k, 1.0)

        m_zero = compute_retrieval_metrics(["doc_b.txt"], ["doc_a.txt"], k=3)
        self.assertEqual(m_zero.recall_at_k, 0.0)
        self.assertEqual(m_zero.mrr, 0.0)
        self.assertEqual(m_zero.hit_rate_at_k, 0.0)

    def test_citation_faithfulness_and_chart_assessment(self):
        cit = assess_citations(
            [
                {"chunk_id": "c1", "filename": "a.txt", "same_owner": True, "in_scope": True},
                {"chunk_id": "c2", "filename": "b.txt", "same_owner": False, "in_scope": True},
                {"chunk_id": None, "filename": "a.txt", "same_owner": True, "in_scope": True},
            ],
            expected_doc_filenames=["a.txt"],
            min_citations=1,
        )
        self.assertEqual(cit.valid_citations, 1)
        self.assertEqual(cit.cross_scope_citations, 1)
        self.assertEqual(cit.invalid_citations, 1)
        self.assertFalse(cit.missing_required_citation)

        ok_f, issues_f = assess_answer_faithfulness(
            "Batch change caused the drop.", forbid_causal_claim=True
        )
        self.assertFalse(ok_f)
        self.assertTrue(any("causal" in i.lower() for i in issues_f))

        spec_chart = ExpectedChartSpec(
            expected_chart_type="bar",
            expected_x_column="cat",
            expected_y_columns=["rev"],
            expected_point_count=2,
        )
        viz_ok = {
            "chart_type": "bar",
            "x_axis": {"column": "cat"},
            "series": [{"key": "rev"}],
            "data": [{"cat": "A", "rev": 10}, {"cat": "B", "rev": 20}],
        }
        self.assertTrue(assess_chart(spec_chart, viz_ok, [["A", 10], ["B", 20]]).passed)
        self.assertFalse(assess_chart(spec_chart, None, []).passed)

    def test_latency_p95_threshold_token_cost_and_report_comparison(self):
        small = compute_latency_summary([10.0, 20.0, 30.0])
        self.assertIsNone(small.p95_ms)
        self.assertIn("< 20", small.p95_note or "")

        large = compute_latency_summary([float(i) for i in range(1, 25)])
        self.assertIsNotNone(large.p95_ms)

        unavail = compute_token_usage_summary(
            [LLMUsage(provider="stub", model="stub", input_tokens=None, output_tokens=None)]
        )
        self.assertFalse(unavail.available)

        avail = compute_token_usage_summary(
            [LLMUsage(provider="openai", model="gpt-4o-mini", input_tokens=1000, output_tokens=500)]
        )
        self.assertTrue(avail.available)
        self.assertEqual(avail.total_tokens, 1500)
        self.assertIsNotNone(avail.estimated_cost_usd)
        self.assertGreater(avail.estimated_cost_usd or 0.0, 0.0)

        def _make_rep(run_id: str, passed_b: bool) -> EvaluationReport:
            ratio = MetricRatio(numerator=1, denominator=1, percentage=100.0, formula="x")
            return EvaluationReport(
                run_id=run_id,
                generated_at=datetime.now(timezone.utc),
                benchmark_version=BENCHMARK_VERSION,
                commit_sha="abc",
                environment="test",
                mode="mock",
                provider="stub",
                total_cases=2,
                passed_cases=2 if passed_b else 1,
                failed_cases=0 if passed_b else 1,
                skipped_cases=0,
                unevaluable_cases=0,
                sql_execution_success=ratio,
                sql_exact_match=ratio,
                sql_tolerance_match=ratio,
                query_generation_accuracy=ratio,
                citation_validity_rate=ratio,
                answer_faithfulness_rate=ratio,
                chart_correctness_rate=ratio,
                investigation_completion_rate=ratio,
                security_rejection_rate=ratio,
                latency=small,
                token_usage=unavail,
                case_results=[
                    CaseEvaluationResult(
                        case_id="c1",
                        category="sql_aggregation",
                        difficulty="easy",
                        passed=True,
                        actual_status="completed",
                        expected_status="completed",
                        latency_ms=10.0,
                    ),
                    CaseEvaluationResult(
                        case_id="c2",
                        category="sql_aggregation",
                        difficulty="easy",
                        passed=passed_b,
                        actual_status="completed" if passed_b else "failed",
                        expected_status="completed",
                        latency_ms=12.0,
                    ),
                ],
            )

        comp = compare_reports(_make_rep("r1", False), _make_rep("r2", True))
        self.assertEqual(comp.improved_cases, ["c2"])
        self.assertEqual(comp.unchanged_passed, ["c1"])
        self.assertEqual(comp.regressed_cases, [])


if __name__ == "__main__":
    unittest.main()
