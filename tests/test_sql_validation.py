import unittest

from app.services.sql_validation import SQLValidationError, validate_read_only_sql


class TestSQLValidation(unittest.TestCase):
    """Unit tests for PostgreSQL AST-based structural SQL validation (pglast)."""

    def test_valid_select_queries_accepted(self):
        valid_queries = [
            "SELECT 1",
            "SELECT 1;",
            "SELECT id, name FROM datapilot_data.users WHERE active = true",
            "SELECT u.id, COUNT(o.id) FROM users u JOIN orders o ON o.user_id = u.id GROUP BY u.id HAVING COUNT(o.id) > 1 ORDER BY u.id DESC",
            "SELECT DISTINCT city FROM customers",
            "SELECT * FROM (SELECT id FROM items) sub",
            "WITH recent AS (SELECT id, total FROM orders WHERE total > 10) SELECT * FROM recent",
            "SELECT id FROM a UNION ALL SELECT id FROM b",
            'SELECT "Select", "order" FROM "datapilot_data"."my_table"',
        ]
        for query in valid_queries:
            res = validate_read_only_sql(query)
            self.assertEqual(res.statement_type, "SELECT")

    def test_keywords_inside_literals_identifiers_and_comments_are_not_rejected(self):
        queries = [
            "SELECT 'DROP TABLE users; DELETE FROM orders; pg_sleep(5)' AS msg",
            'SELECT "INSERT", "UPDATE", "DELETE", "DROP" FROM "CREATE"',
            "-- DROP TABLE users; INSERT INTO x VALUES (1);\nSELECT 42 AS answer",
            "/* DELETE FROM users; ALTER TABLE x DROP COLUMN y; */ SELECT 1",
        ]
        for query in queries:
            res = validate_read_only_sql(query)
            self.assertEqual(res.statement_type, "SELECT")

    def test_rejected_statements_and_clauses(self):
        rejected_cases = [
            ("", "empty_sql"),
            ("   \n  ", "empty_sql"),
            ("SELECT * FROM", "sql_syntax_error"),
            ("SELECT 1; SELECT 2;", "multiple_statements"),
            ("SELECT 1; DROP TABLE users;", "multiple_statements"),
            ("INSERT INTO users (id) VALUES (1)", "unsupported_sql"),
            ("UPDATE users SET name = 'x'", "unsupported_sql"),
            ("DELETE FROM users", "unsupported_sql"),
            ("MERGE INTO t USING s ON t.id = s.id WHEN MATCHED THEN DELETE", "unsupported_sql"),
            ("CREATE TABLE evil (id INT)", "unsupported_sql"),
            ("ALTER TABLE users ADD COLUMN x INT", "unsupported_sql"),
            ("DROP TABLE users", "unsupported_sql"),
            ("TRUNCATE TABLE users", "unsupported_sql"),
            ("COPY users TO '/tmp/out.csv'", "unsupported_sql"),
            ("GRANT ALL ON SCHEMA public TO public", "unsupported_sql"),
            ("REVOKE ALL ON SCHEMA public FROM public", "unsupported_sql"),
            ("CALL my_proc()", "unsupported_sql"),
            ("DO $$ BEGIN RAISE NOTICE 'hi'; END $$", "unsupported_sql"),
            ("SET statement_timeout = 0", "unsupported_sql"),
            ("RESET ALL", "unsupported_sql"),
            ("BEGIN; SELECT 1; COMMIT", "multiple_statements"),
            ("COMMIT", "unsupported_sql"),
            ("SELECT * INTO new_table FROM users", "unsupported_sql"),
            ("SELECT * FROM users FOR UPDATE", "unsupported_sql"),
            ("SELECT * FROM users FOR SHARE", "unsupported_sql"),
            ("WITH del AS (DELETE FROM users RETURNING *) SELECT * FROM del", "unsupported_sql"),
            ("WITH ins AS (INSERT INTO users VALUES (1) RETURNING *) SELECT * FROM ins", "unsupported_sql"),
            ("WITH upd AS (UPDATE users SET a = 1 RETURNING *) SELECT * FROM upd", "unsupported_sql"),
            ("EXPLAIN SELECT 1", "unsupported_sql"),
        ]
        for query, expected_category in rejected_cases:
            with self.assertRaises(SQLValidationError, msg=f"Should reject: {query}") as ctx:
                validate_read_only_sql(query)
            self.assertEqual(ctx.exception.category, expected_category, msg=f"Query: {query}")

    def test_blocked_functions_rejected(self):
        blocked = [
            "SELECT pg_sleep(5)",
            "SELECT pg_catalog.pg_sleep(5)",
            "SELECT public.pg_sleep(5)",
            "SELECT pg_read_file('/etc/passwd')",
            "SELECT pg_catalog.pg_read_file('/etc/passwd')",
            "SELECT pg_ls_dir('.')",
            "SELECT lo_import('/etc/passwd')",
            "SELECT pg_advisory_lock(1)",
            "SELECT set_config('statement_timeout', '0', false)",
            "SELECT nextval('my_seq')",
            "SELECT query_to_xml('SELECT 1', false, true, '')",
        ]
        for query in blocked:
            with self.assertRaises(SQLValidationError) as ctx:
                validate_read_only_sql(query)
            self.assertEqual(ctx.exception.category, "blocked_function")

    def test_safe_analytical_functions_allowed(self):
        safe_queries = [
            "SELECT COUNT(*), SUM(amount), AVG(amount), MIN(amount), MAX(amount) FROM datapilot_data.orders_q",
            "SELECT DATE_TRUNC('day', created_at), LOWER(COALESCE(status, 'unknown')) FROM datapilot_data.orders_q",
        ]
        for query in safe_queries:
            res = validate_read_only_sql(query)
            self.assertEqual(res.statement_type, "SELECT")

    def test_sql_max_length_enforced(self):
        with self.assertRaises(SQLValidationError) as ctx:
            validate_read_only_sql("SELECT " + "1" * 200, max_length=50)
        self.assertEqual(ctx.exception.category, "sql_too_long")


if __name__ == "__main__":
    unittest.main()
