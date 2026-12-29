from pathlib import Path
import tempfile
import unittest

from app.services.type_inference import (
    MAX_PG_IDENTIFIER_BYTES,
    infer_csv_schema_from_path,
    normalize_column_names,
    normalize_custom_table_name,
    normalize_table_base_name,
)


class TestIdentifierNormalization(unittest.TestCase):
    """Unit tests for deterministic, safe PostgreSQL identifier normalization."""

    def test_table_base_name_normalization(self):
        self.assertEqual(normalize_table_base_name("Employees_2026.csv"), "employees_2026")
        self.assertEqual(normalize_table_base_name("2026-sales report!.csv"), "t_2026_sales_report")
        self.assertEqual(normalize_table_base_name("select.csv"), "select_tbl")
        self.assertEqual(normalize_table_base_name("---.csv"), "dataset")
        long_name = "a" * 80 + ".csv"
        self.assertLessEqual(len(normalize_table_base_name(long_name).encode("utf-8")), 52)

    def test_custom_table_name_validation(self):
        self.assertEqual(normalize_custom_table_name("My Custom Table"), "my_custom_table")
        self.assertEqual(normalize_custom_table_name("order"), "order_tbl")
        with self.assertRaises(ValueError):
            normalize_custom_table_name("   ")
        with self.assertRaises(ValueError):
            normalize_custom_table_name("!!!")

    def test_column_normalization_duplicates_reserved_and_injection(self):
        headers = [
            "First Name",
            "first_name",
            "first name",
            "select",
            "order",
            "123_code",
            "",
            'evil"; DROP TABLE datasets;--',
            "x" * 80,
            "x" * 80,
        ]
        normalized = normalize_column_names(headers)
        self.assertEqual(normalized[0], "first_name")
        self.assertEqual(normalized[1], "first_name_2")
        self.assertEqual(normalized[2], "first_name_3")
        self.assertEqual(normalized[3], "select_col")
        self.assertEqual(normalized[4], "order_col")
        self.assertEqual(normalized[5], "c_123_code")
        self.assertEqual(normalized[6], "col_7")
        self.assertNotIn('"', normalized[7])
        self.assertNotIn(";", normalized[7])
        self.assertLessEqual(len(normalized[8].encode("utf-8")), MAX_PG_IDENTIFIER_BYTES)
        self.assertLessEqual(len(normalized[9].encode("utf-8")), MAX_PG_IDENTIFIER_BYTES)
        self.assertNotEqual(normalized[8], normalized[9])


class TestStreamingTypeInference(unittest.TestCase):
    """Unit tests for streaming CSV type inference and edge-case safeguards."""

    def _infer_from_csv_text(self, csv_text: str):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sample.csv"
            p.write_text(csv_text, encoding="utf-8")
            return infer_csv_schema_from_path(p)

    def test_infers_all_supported_types_and_preserves_leading_zeros(self):
        csv_text = (
            "int_col,big_col,num_col,bool_col,date_col,ts_col,tstz_col,uuid_col,zip_col,mixed_col,empty_col\n"
            "10,3000000000,12.50,true,2026-11-18,2026-11-18T10:15:30,2026-11-18T10:15:30Z,550e8400-e29b-41d4-a716-446655440000,02138,100,\n"
            "-5,4000000000,99.75,FALSE,2026-11-19,2026-11-19 08:00:00,2026-11-19T08:00:00+05:30,550e8400-e29b-41d4-a716-446655440001,00123,abc,   \n"
            "0,,0.5,,2026-11-20,,,,,,\n"
        )
        schema = self._infer_from_csv_text(csv_text)
        self.assertEqual(schema.total_rows, 3)
        self.assertEqual(schema.total_columns, 11)

        types = {c.original_name: c.inferred_type for c in schema.columns}
        nullables = {c.original_name: c.nullable for c in schema.columns}

        self.assertEqual(types["int_col"], "INTEGER")
        self.assertFalse(nullables["int_col"])

        self.assertEqual(types["big_col"], "BIGINT")
        self.assertTrue(nullables["big_col"])

        self.assertEqual(types["num_col"], "NUMERIC")
        self.assertEqual(types["bool_col"], "BOOLEAN")
        self.assertEqual(types["date_col"], "DATE")
        self.assertEqual(types["ts_col"], "TIMESTAMP")
        self.assertEqual(types["tstz_col"], "TIMESTAMPTZ")
        self.assertEqual(types["uuid_col"], "UUID")
        # Leading zeros MUST remain TEXT
        self.assertEqual(types["zip_col"], "TEXT")
        # Mixed values MUST fall back to TEXT
        self.assertEqual(types["mixed_col"], "TEXT")
        # All-empty column falls back to TEXT nullable
        self.assertEqual(types["empty_col"], "TEXT")
        self.assertTrue(nullables["empty_col"])

    def test_numeric_0_and_1_inferred_as_integer_not_boolean(self):
        schema = self._infer_from_csv_text("flag\n0\n1\n1\n")
        self.assertEqual(schema.columns[0].inferred_type, "INTEGER")

    def test_malformed_row_column_count_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            self._infer_from_csv_text("a,b\n1,2\n3,4,5\n")
        self.assertIn("expected 2 columns, got 3", str(ctx.exception))

    def test_strict_csv_rejects_unclosed_quoted_field(self):
        with self.assertRaises(ValueError) as ctx:
            self._infer_from_csv_text('a,b\n"unclosed,2\n')
        self.assertIn("Invalid CSV format or quoting", str(ctx.exception))

    def test_strict_csv_rejects_invalid_quote_placement_after_closing_quote(self):
        with self.assertRaises(ValueError) as ctx:
            self._infer_from_csv_text('a,b\n"foo"bar,2\n')
        self.assertIn("Invalid CSV format or quoting", str(ctx.exception))

    def test_strict_csv_accepts_valid_quoted_commas_and_escaped_quotes(self):
        schema = self._infer_from_csv_text('a,b\n"hello, world","say ""hi"""\n')
        self.assertEqual(schema.total_rows, 1)
        self.assertEqual(schema.columns[0].sample_values, ["hello, world"])
        self.assertEqual(schema.columns[1].sample_values, ['say "hi"'])


if __name__ == "__main__":
    unittest.main()
