from pathlib import Path
import sys
import unittest

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.result_interpretation import (
    interpret_query_result,
    parse_finite_float,
    parse_temporal_value,
)


class TestResultInterpretation(unittest.TestCase):
    def test_empty_and_single_row_results_not_chartable(self):
        empty = interpret_query_result(
            [{"name": "month", "data_type": "date"}, {"name": "total", "data_type": "numeric"}],
            [],
        )
        self.assertFalse(empty.chartable)
        self.assertEqual(empty.row_count, 0)

        single = interpret_query_result(
            [{"name": "total", "data_type": "numeric"}],
            [["350.50"]],
        )
        self.assertFalse(single.chartable)
        self.assertEqual(single.row_count, 1)

    def test_numeric_decimal_null_and_non_finite_handling(self):
        self.assertEqual(parse_finite_float("123.45", "numeric"), 123.45)
        self.assertIsNone(parse_finite_float(True, "bool"))
        self.assertIsNone(parse_finite_float(float("nan"), "float8"))
        self.assertIsNone(parse_finite_float(float("inf"), "float8"))
        self.assertIsNone(parse_finite_float("abc", "text"))

        interp = interpret_query_result(
            [
                {"name": "dept", "data_type": "text"},
                {"name": "avg_score", "data_type": "numeric"},
                {"name": "samples", "data_type": "int8"},
            ],
            [
                ["Engineering", "88.50", 12],
                ["Sales", None, 8],
            ],
        )
        self.assertTrue(interp.chartable)
        self.assertEqual([c.name for c in interp.categorical_columns], ["dept"])
        self.assertEqual([c.name for c in interp.numeric_columns], ["avg_score", "samples"])
        self.assertEqual(interp.numeric_columns[0].null_count, 1)

    def test_temporal_date_and_timestamp_preservation(self):
        d = parse_temporal_value("2026-06-01", "date")
        self.assertIsNotNone(d)
        self.assertEqual(d[1], "2026-06-01")

        ts = parse_temporal_value("2026-06-01T10:00:00+05:30", "timestamptz")
        self.assertIsNotNone(ts)
        self.assertEqual(ts[1], "2026-06-01T10:00:00+05:30")

        interp = interpret_query_result(
            [{"name": "observed_on", "data_type": "date"}, {"name": "val", "data_type": "float8"}],
            [["2026-06-01", 10.0], ["2026-06-02", 15.5]],
        )
        self.assertEqual([c.name for c in interp.temporal_columns], ["observed_on"])
        self.assertTrue(interp.chartable)

    def test_identifier_uuid_and_long_free_text_excluded_from_categories(self):
        interp = interpret_query_result(
            [
                {"name": "user_uuid", "data_type": "uuid"},
                {"name": "order_id", "data_type": "int4"},
                {"name": "notes", "data_type": "text"},
                {"name": "amount", "data_type": "numeric"},
            ],
            [
                ["550e8400-e29b-41d4-a716-446655440000", 101, "A" * 80, "10.00"],
                ["550e8400-e29b-41d4-a716-446655440001", 102, "B" * 80, "20.00"],
                ["550e8400-e29b-41d4-a716-446655440002", 103, "C" * 80, "30.00"],
            ],
        )
        self.assertEqual(interp.categorical_columns, [])
        self.assertEqual([c.name for c in interp.numeric_columns], ["amount"])
        self.assertEqual(interp.columns[0].semantic_role, "identifier")
        self.assertEqual(interp.columns[1].semantic_role, "identifier")
        self.assertEqual(interp.columns[2].semantic_role, "free_text")

    def test_text_only_not_chartable(self):
        interp = interpret_query_result(
            [{"name": "name", "data_type": "text"}, {"name": "status", "data_type": "text"}],
            [["Alice", "active"], ["Bob", "inactive"]],
        )
        self.assertFalse(interp.chartable)


if __name__ == "__main__":
    unittest.main()
