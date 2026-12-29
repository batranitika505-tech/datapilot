from pathlib import Path
import sys
import unittest
import uuid

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.chart_selection import (
    MAX_BAR_CATEGORIES,
    MAX_CHART_POINTS,
    build_visualization,
)


class TestChartSelectionAndDataCorrectness(unittest.TestCase):
    def test_line_chart_chronological_sort_and_null_dates(self):
        qid = uuid.uuid4()
        viz = build_visualization(
            [{"name": "day", "data_type": "date"}, {"name": "revenue", "data_type": "numeric"}],
            [
                ["2026-06-03", "300.00"],
                ["2026-06-01", "100.00"],
                [None, "999.00"],
                ["2026-06-02", "200.00"],
            ],
            query_execution_id=qid,
        )
        self.assertEqual(viz.status, "available")
        self.assertEqual(viz.chart_type, "line")
        self.assertEqual(viz.methodology.source_query_execution_id, qid)
        self.assertEqual([d["day"] for d in viz.data], ["2026-06-01", "2026-06-02", "2026-06-03"])
        self.assertEqual([d["revenue"] for d in viz.data], [100.0, 200.0, 300.0])
        self.assertTrue(any("missing or invalid timestamps" in lim for lim in viz.limitations))

    def test_bar_chart_preserves_sql_order_nulls_and_category_limit(self):
        rows = [[f"Cat_{i}", 100 - i] for i in range(25)]
        rows[2][0] = None
        viz = build_visualization(
            [{"name": "category", "data_type": "text"}, {"name": "total", "data_type": "int8"}],
            rows,
        )
        self.assertEqual(viz.status, "available")
        self.assertEqual(viz.chart_type, "bar")
        self.assertEqual(len(viz.data), MAX_BAR_CATEGORIES)
        self.assertTrue(viz.methodology.category_limit_applied)
        self.assertEqual(viz.data[0]["category"], "Cat_0")
        self.assertEqual(viz.data[2]["category"], "(null)")
        self.assertIn("highest", viz.pattern_summary)

    def test_scatter_plot_exact_pairs_null_exclusion_and_point_limit(self):
        rows = [[i, i * 2.5] for i in range(MAX_CHART_POINTS + 10)]
        rows.append([None, 5.0])
        rows.append([10.0, float("nan")])
        viz = build_visualization(
            [{"name": "temp", "data_type": "float8"}, {"name": "yield_val", "data_type": "float8"}],
            rows,
        )
        self.assertEqual(viz.status, "available")
        self.assertEqual(viz.chart_type, "scatter")
        self.assertEqual(len(viz.data), MAX_CHART_POINTS)
        self.assertTrue(viz.methodology.point_limit_applied)
        self.assertEqual(viz.data[0]["temp"], 0.0)
        self.assertEqual(viz.data[0]["yield_val"], 0.0)
        self.assertTrue(any("does not establish correlation or causation" in l for l in viz.limitations))

    def test_histogram_bins_sum_to_total_and_handles_negatives_and_aggregates(self):
        vals = [[-5.5], [-1.0], [0.0], [2.5], [4.0], [7.5], [10.0], [None]]
        viz = build_visualization(
            [{"name": "score", "data_type": "float8"}],
            vals,
        )
        self.assertEqual(viz.status, "available")
        self.assertEqual(viz.chart_type, "histogram")
        self.assertEqual(sum(b["count"] for b in viz.data), 7)
        self.assertEqual(viz.data[0]["bin_start"], -5.5)
        self.assertEqual(viz.data[-1]["bin_end"], 10.0)

        # Aggregated column name disclosure
        agg_viz = build_visualization(
            [{"name": "avg_score", "data_type": "float8"}],
            [[1.0], [2.0], [3.0], [4.0]],
        )
        self.assertEqual(agg_viz.chart_type, "histogram")
        self.assertTrue(any("aggregated SQL metric" in l for l in agg_viz.limitations))

        # Identical values -> table fallback
        flat_viz = build_visualization(
            [{"name": "score", "data_type": "float8"}],
            [[5.0], [5.0], [5.0], [5.0]],
        )
        self.assertEqual(flat_viz.status, "not_applicable")
        self.assertEqual(flat_viz.chart_type, "table")

    def test_empty_single_row_and_text_fallbacks(self):
        empty = build_visualization([{"name": "x", "data_type": "int4"}], [])
        self.assertEqual(empty.status, "empty")
        self.assertIsNone(empty.chart_type)

        single = build_visualization([{"name": "x", "data_type": "int4"}], [[42]])
        self.assertEqual(single.status, "not_applicable")
        self.assertEqual(single.chart_type, "table")

        text_only = build_visualization(
            [{"name": "a", "data_type": "text"}, {"name": "b", "data_type": "text"}],
            [["x", "y"], ["z", "w"]],
        )
        self.assertEqual(text_only.status, "not_applicable")
        self.assertEqual(text_only.chart_type, "table")


if __name__ == "__main__":
    unittest.main()
