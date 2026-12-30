import unittest

from app.evaluation.retrieval_benchmark import (
    RETRIEVAL_CASES,
    RETRIEVAL_CORPUS_DOCS,
    run_retrieval_benchmark,
)
from app.services.document_retrieval import _lexical_rerank_bonus

try:
    from tests.fixtures import DatasetAPITestBase, get_test_database_url
except ImportError:
    from fixtures import DatasetAPITestBase, get_test_database_url


class TestPhase17RetrievalImprovement(unittest.TestCase, DatasetAPITestBase):
    """Regression and comparative evaluation tests for Phase 17 retrieval improvements."""

    @classmethod
    def setUpClass(cls):
        cls.init_test_database()

    @classmethod
    def tearDownClass(cls):
        cls.teardown_test_database()

    def test_corpus_and_benchmark_size(self):
        self.assertEqual(len(RETRIEVAL_CORPUS_DOCS), 10)
        self.assertEqual(len(RETRIEVAL_CASES), 36)
        eligible = [c for c in RETRIEVAL_CASES if c.expected_passage_markers]
        no_ans = [c for c in RETRIEVAL_CASES if not c.expected_passage_markers]
        self.assertEqual(len(eligible), 30)
        self.assertEqual(len(no_ans), 6)

    def test_lexical_rerank_bonus_prefers_exact_codes(self):
        ov1, bonus1 = _lexical_rerank_bonus(
            "What does ERR-508 mean?",
            "Error ERR-508 indicates optical alignment drift.",
        )
        ov2, bonus2 = _lexical_rerank_bonus(
            "What does ERR-508 mean?",
            "Error ERR-210 indicates rotor imbalance.",
        )
        self.assertGreater(ov1, ov2)
        self.assertGreater(bonus1, bonus2)

    def test_improved_hybrid_retrieval_beats_baseline_precision_and_no_answer_rejection(self):
        test_url = get_test_database_url()
        baseline = run_retrieval_benchmark(
            strategy_name="baseline_pure_vector",
            database_url=test_url,
            use_hybrid=False,
            rerank=False,
            min_score=0.0,
        )
        improved = run_retrieval_benchmark(
            strategy_name="hybrid_fts_rerank_0.18",
            database_url=test_url,
            use_hybrid=True,
            rerank=True,
            min_score=0.18,
        )

        # Precision@3 and Precision@5 improve dramatically over unthresholded baseline
        self.assertGreater(improved.precision_at_3, baseline.precision_at_3)
        self.assertGreaterEqual(improved.precision_at_3, 0.75)
        self.assertGreaterEqual(improved.recall_at_3, 0.90)
        self.assertGreaterEqual(improved.mrr, 0.85)
        self.assertEqual(improved.no_answer_rejection_rate, 100.0)
        self.assertEqual(baseline.no_answer_rejection_rate, 0.0)


if __name__ == "__main__":
    unittest.main()
