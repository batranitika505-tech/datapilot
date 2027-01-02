from datetime import datetime, timezone
import math
import unittest

from app.evaluation.benchmark_registry import get_benchmark_cases
from app.evaluation.metrics import (
    aggregate_report,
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

    def test_retrieval_metrics_manual_cases_and_empty_relevant(self):
        # Case 1: Relevant={A,B}, Retrieved=[A,B,C] -> P@3=2/3, R@3=1.0, MRR=1.0
        c1 = compute_retrieval_metrics(["A", "B", "C"], ["A", "B"], k=3)
        self.assertTrue(c1.eligible)
        self.assertAlmostEqual(c1.precision_at_k or 0.0, 0.6667)
        self.assertAlmostEqual(c1.recall_at_k or 0.0, 1.0)
        self.assertAlmostEqual(c1.mrr or 0.0, 1.0)

        # Case 2: Relevant={A,B,C}, Retrieved=[A,X,Y] -> P@3=1/3, R@3=1/3, MRR=1.0
        c2 = compute_retrieval_metrics(["A", "X", "Y"], ["A", "B", "C"], k=3)
        self.assertAlmostEqual(c2.precision_at_k or 0.0, 0.3333)
        self.assertAlmostEqual(c2.recall_at_k or 0.0, 0.3333)
        self.assertAlmostEqual(c2.mrr or 0.0, 1.0)

        # Case 3: Relevant={A}, Retrieved=[X,A,Y] -> P@3=1/3, R@3=1.0, MRR=0.5
        c3 = compute_retrieval_metrics(["X", "A", "Y"], ["A"], k=3)
        self.assertAlmostEqual(c3.precision_at_k or 0.0, 0.3333)
        self.assertAlmostEqual(c3.recall_at_k or 0.0, 1.0)
        self.assertAlmostEqual(c3.mrr or 0.0, 0.5)

        # Case 4: Relevant={A}, Retrieved=[X,Y,Z] -> 0.0 across all
        c4 = compute_retrieval_metrics(["X", "Y", "Z"], ["A"], k=3)
        self.assertEqual(c4.precision_at_k, 0.0)
        self.assertEqual(c4.recall_at_k, 0.0)
        self.assertEqual(c4.mrr, 0.0)
        self.assertEqual(c4.hit_rate_at_k, 0.0)

        # Case 5: Duplicate retrieved chunks [A, A, X] -> deduplicated, denominator still k=3
        c5 = compute_retrieval_metrics(["A", "A", "X"], ["A"], k=3)
        self.assertEqual(c5.relevant_retrieved, 1)
        self.assertAlmostEqual(c5.precision_at_k or 0.0, 0.3333)

        # Case 6: No relevant documents -> ineligible, excluded from denominator
        c6 = compute_retrieval_metrics(["A", "B", "C"], [], k=3)
        self.assertFalse(c6.eligible)
        self.assertIsNone(c6.precision_at_k)
        self.assertIsNone(c6.recall_at_k)
        self.assertIsNone(c6.mrr)

    def test_ast_structural_match_does_not_imply_semantic_correctness(self):
        spec = ExpectedSQLSpec(
            required_tables=["orders"],
            required_columns=["status"],
            require_aggregation=True,
            require_group_by=True,
            expected_columns=["status", "order_count"],
            expected_rows=[["cancelled", 1], ["completed", 6]],
        )
        # Semantically wrong filter (excludes completed), yet structurally matches AST
        semantically_wrong_sql = (
            "SELECT status, COUNT(*) AS order_count "
            "FROM s1.orders WHERE status = 'cancelled' GROUP BY status"
        )
        ast_res = assess_query_ast(spec, semantically_wrong_sql)
        self.assertTrue(ast_res.overall_match)
        res_comp = compare_sql_results(spec, ["status", "order_count"], [["cancelled", 1]])
        self.assertFalse(res_comp.tolerance_match)

    def test_faithfulness_all_nine_failure_and_success_modes(self):
        valid_cit = assess_citations(
            [{"chunk_id": "c1", "filename": "a.txt", "same_owner": True, "in_scope": True}],
            expected_doc_filenames=["a.txt"],
            min_citations=1,
        )
        fab_cit = assess_citations(
            [{"chunk_id": None, "filename": "a.txt", "same_owner": True, "in_scope": True}],
            expected_doc_filenames=["a.txt"],
            min_citations=1,
        )
        cross_cit = assess_citations(
            [{"chunk_id": "c2", "filename": "b.txt", "same_owner": False, "in_scope": True}],
            expected_doc_filenames=["a.txt"],
            min_citations=1,
        )

        # 1. Fully supported
        ok1, _ = assess_answer_faithfulness(
            "Observed yield was 79.0%.",
            allowed_numbers=[79.0],
            expected_phrases=["79.0%"],
            citation_assessment=valid_cit,
            require_citation=True,
        )
        self.assertTrue(ok1)
        # 2. Partially supported (missing expected phrase)
        ok2, _ = assess_answer_faithfulness(
            "Observed yield was 79.0%.", expected_phrases=["79.0%", "supplier transition"]
        )
        self.assertFalse(ok2)
        # 3. Completely unsupported (empty / missing citation)
        ok3, _ = assess_answer_faithfulness("", require_citation=True)
        self.assertFalse(ok3)
        # 4. Incorrect numerical value
        ok4, _ = assess_answer_faithfulness("Observed yield was 92.0%.", allowed_numbers=[79.0])
        self.assertFalse(ok4)
        # 5. Fabricated citation
        ok5, _ = assess_answer_faithfulness("Observed yield was 79.0%.", citation_assessment=fab_cit)
        self.assertFalse(ok5)
        # 6. Cross-scope / unsupported conclusion with valid-looking citation
        ok6, _ = assess_answer_faithfulness("Observed yield was 79.0%.", citation_assessment=cross_cit)
        self.assertFalse(ok6)
        # 7. Contradicts source evidence
        ok7, _ = assess_answer_faithfulness("Observed yield was 79.0%.", contradiction_detected=True)
        self.assertFalse(ok7)
        # 8. Causal claim from observational evidence
        ok8, _ = assess_answer_faithfulness("The batch change caused the drop.", forbid_causal_claim=True)
        self.assertFalse(ok8)
        # 9. Mixed supported + unsupported claims
        ok9, _ = assess_answer_faithfulness("Yield was 79.0%.", unsupported_claim_detected=True)
        self.assertFalse(ok9)

    def test_ground_truth_module_is_independent_of_sql_and_nl_sql(self):
        import app.evaluation.fixtures as fx
        import inspect
        src = inspect.getsource(fx)
        self.assertNotIn("nl_sql", src)
        self.assertNotIn("query_execution", src)
        self.assertNotIn("sqlalchemy", src)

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
                ast_structural_match=ratio,
                citation_validity_rate=ratio,
                deterministic_faithfulness_rate=ratio,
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

    def test_aggregate_report_mixed_token_usage_preserves_available_counts_and_cost(self):
        from app.evaluation.metrics import aggregate_report

        avail_tok = compute_token_usage_summary(
            [LLMUsage(provider="gemini", model="gemini-3.5-flash-lite", input_tokens=1000, output_tokens=500, total_tokens=1500)]
        )
        unavail_tok = compute_token_usage_summary([])
        rep = aggregate_report(
            case_results=[
                CaseEvaluationResult(
                    case_id="c1",
                    category="sql_aggregation",
                    difficulty="easy",
                    passed=True,
                    actual_status="completed",
                    expected_status="completed",
                    latency_ms=10.0,
                    token_usage=avail_tok,
                ),
                CaseEvaluationResult(
                    case_id="c2",
                    category="security_rejection",
                    difficulty="easy",
                    passed=True,
                    actual_status="rejected",
                    expected_status="rejected",
                    latency_ms=5.0,
                    security_rejected_properly=True,
                    token_usage=unavail_tok,
                ),
            ],
            mode="live",
            provider="gemini",
            model="gemini-3.5-flash-lite",
            commit_sha="test",
            environment="postgres:datapilot_test",
            known_limitations=[],
        )
        self.assertTrue(rep.token_usage.available)
        self.assertEqual(rep.token_usage.input_tokens, 1000)
        self.assertEqual(rep.token_usage.output_tokens, 500)
        self.assertEqual(rep.token_usage.total_tokens, 1500)
        self.assertIsNotNone(rep.token_usage.estimated_cost_usd)

    def test_quota_and_rate_limit_errors_excluded_from_model_failures(self):
        rep = aggregate_report(
            case_results=[
                CaseEvaluationResult(
                    case_id="agg_01",
                    category="sql_aggregation",
                    difficulty="easy",
                    passed=True,
                    evaluable=True,
                    actual_status="completed",
                    expected_status="completed",
                    latency_ms=10.0,
                ),
                CaseEvaluationResult(
                    case_id="agg_02",
                    category="sql_aggregation",
                    difficulty="medium",
                    passed=False,
                    evaluable=False,
                    actual_status="failed",
                    expected_status="completed",
                    latency_ms=5.0,
                    failure_category="billing_quota_exceeded",
                    error_message="Gemini API quota exhausted",
                ),
            ],
            mode="live",
            provider="gemini",
            model="gemini-3.5-flash-lite",
            commit_sha="test",
            environment="postgres:datapilot_test",
            known_limitations=[],
        )
        self.assertEqual(rep.total_cases, 2)
        self.assertEqual(rep.passed_cases, 1)
        self.assertEqual(rep.unevaluable_cases, 1)
        self.assertEqual(rep.failed_cases, 0)
        self.assertEqual(rep.failure_breakdown.get("billing_quota_exceeded"), 1)
        self.assertEqual(rep.investigation_completion_rate.numerator, 1)
        self.assertEqual(rep.investigation_completion_rate.denominator, 1)
        self.assertEqual(rep.investigation_completion_rate.percentage, 100.0)


if __name__ == "__main__":
    unittest.main()
