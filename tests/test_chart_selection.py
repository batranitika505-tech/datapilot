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

    def test_chart_table_consistency_comprehensive(self):
        # 1. Grouped categorical + decimals + ordering consistency
        cat_cols = [{"name": "category", "data_type": "text"}, {"name": "total_revenue", "data_type": "float8"}]
        cat_rows = [["Instruments", 4500.25], ["Reagents", 2940.5], ["Consumables", 450.75]]
        cat_viz = build_visualization(cat_cols, cat_rows)
        self.assertEqual(cat_viz.status, "available")
        self.assertEqual(cat_viz.chart_type, "bar")
        self.assertEqual(cat_viz.x_axis.column, "category")
        self.assertEqual([s.key for s in cat_viz.series], ["total_revenue"])
        self.assertEqual(
            [(d["category"], d["total_revenue"]) for d in cat_viz.data],
            [(r[0], r[1]) for r in cat_rows],
        )

        # 2. Monthly date aggregation + sorting + null preservation (single-series drops all-null point with disclosure)
        dt_cols = [{"name": "month", "data_type": "date"}, {"name": "total_revenue", "data_type": "float8"}]
        dt_rows = [["2025-10-01", 360.0], ["2025-08-01", 1550.0], ["2025-09-01", None]]
        dt_viz = build_visualization(dt_cols, dt_rows)
        self.assertEqual(dt_viz.status, "available")
        self.assertEqual(dt_viz.chart_type, "line")
        self.assertEqual([d["month"] for d in dt_viz.data], ["2025-08-01", "2025-10-01"])
        self.assertTrue(any("null" in l.lower() for l in dt_viz.limitations))

        # Multi-series date line chart preserves null cell as None without fabricating 0
        dt2_cols = [
            {"name": "month", "data_type": "date"},
            {"name": "rev_a", "data_type": "float8"},
            {"name": "rev_b", "data_type": "float8"},
        ]
        dt2_rows = [["2025-08-01", 100.0, 200.0], ["2025-09-01", None, 250.0]]
        dt2_viz = build_visualization(dt2_cols, dt2_rows)
        self.assertEqual(dt2_viz.chart_type, "line")
        self.assertIsNone(dt2_viz.data[1]["rev_a"])
        self.assertEqual(dt2_viz.data[1]["rev_b"], 250.0)

        # 3. Multiple series alignment
        ms_cols = [
            {"name": "group_name", "data_type": "text"},
            {"name": "avg_yield", "data_type": "float8"},
            {"name": "run_count", "data_type": "int4"},
        ]
        ms_rows = [["Alpha", 85.0, 2], ["Beta", 92.5, 3]]
        ms_viz = build_visualization(ms_cols, ms_rows)
        self.assertEqual(ms_viz.status, "available")
        self.assertEqual(ms_viz.chart_type, "bar")
        self.assertEqual([s.key for s in ms_viz.series], ["avg_yield", "run_count"])
        self.assertEqual(ms_viz.data[0]["avg_yield"], 85.0)
        self.assertEqual(ms_viz.data[1]["run_count"], 3)

        # 4. Large categorical result set capped cleanly with limitation note
        many_rows = [[f"Cat-{i:02d}", float(100 - i)] for i in range(30)]
        big_viz = build_visualization(cat_cols, many_rows)
        self.assertEqual(big_viz.status, "available")
        self.assertEqual(big_viz.chart_type, "bar")
        self.assertLessEqual(len(big_viz.data), 20)
        self.assertTrue(any("top" in l.lower() or "20" in l for l in big_viz.limitations))


if __name__ == "__main__":
    unittest.main()
