import json
import logging
import unittest
import uuid
from unittest.mock import patch

from cryptography.fernet import Fernet
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from app.config import settings
from app.models.connection import DatabaseConnection
from app.models.query_execution import QueryExecution
from app.services.ingestion import MANAGED_DATA_SCHEMA
from app.services.query_execution import query_engine_pool

try:
    from tests.fixtures import DatasetAPITestBase, get_test_database_url
except ImportError:
    from fixtures import DatasetAPITestBase, get_test_database_url


class _LogCaptureHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(self.format(record))


class TestQueriesAPIAndPostgreSQLSecurity(unittest.TestCase, DatasetAPITestBase):
    """
    Real PostgreSQL integration tests for Phase 5 SQL Query Engine:
    - Restricted database role permissions
    - Read-only transaction enforcement
    - Type serialization, empty results, and bounded truncation
    - Real PostgreSQL statement_timeout enforcement
    - External connection restricted execution credentials
    - Query history, detail, and log/secret safety
    """

    @classmethod
    def setUpClass(cls):
        cls.init_test_database()
        cls.test_db_url = get_test_database_url()
        cls.test_url = make_url(cls.test_db_url)
        db_name = cls.test_url.database

        cls.reader_role = "datapilot_test_query_reader"
        cls.reader_pw = "readonly_test_secret_pw"

        with cls.engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {MANAGED_DATA_SCHEMA}"))
            conn.execute(text(f"DROP TABLE IF EXISTS {MANAGED_DATA_SCHEMA}.orders_q CASCADE"))
            conn.execute(
                text(
                    f"""
                    CREATE TABLE {MANAGED_DATA_SCHEMA}.orders_q (
                        id INTEGER PRIMARY KEY,
                        ref_uuid UUID NOT NULL,
                        amount NUMERIC(10, 2),
                        is_paid BOOLEAN NOT NULL,
                        order_date DATE NOT NULL,
                        created_at TIMESTAMPTZ NOT NULL,
                        meta JSONB
                    )
                    """
                )
            )
            conn.execute(
                text(
                    f"""
                    INSERT INTO {MANAGED_DATA_SCHEMA}.orders_q VALUES
                    (1, '550e8400-e29b-41d4-a716-446655440000', 125.50, true, '2026-11-18', '2026-11-18T10:00:00Z', '{{"tier": "gold"}}'),
                    (2, '550e8400-e29b-41d4-a716-446655440001', 99.75, false, '2026-11-19', '2026-11-19T12:00:00Z', '{{"tier": "silver"}}'),
                    (3, '550e8400-e29b-41d4-a716-446655440002', NULL, true, '2026-11-20', '2026-11-20T08:30:00Z', NULL),
                    (4, '550e8400-e29b-41d4-a716-446655440003', 10.00, false, '2026-11-21', '2026-11-21T09:00:00Z', '{{}}'),
                    (5, '550e8400-e29b-41d4-a716-446655440004', 250.00, true, '2026-11-22', '2026-11-22T14:00:00Z', '{{"tier": "vip"}}')
                    """
                )
            )

            # Provision restricted read-only role on datapilot_test
            conn.execute(
                text(
                    f"""
                    DO $$
                    BEGIN
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{cls.reader_role}') THEN
                            CREATE ROLE {cls.reader_role}
                                WITH LOGIN PASSWORD '{cls.reader_pw}'
                                NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION;
                        END IF;
                    END
                    $$;
                    """
                )
            )
            conn.execute(text(f"REVOKE ALL ON SCHEMA public FROM {cls.reader_role}, PUBLIC"))
            conn.execute(text(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {cls.reader_role}"))
            conn.execute(text(f"GRANT USAGE ON SCHEMA public TO PUBLIC"))
            conn.execute(text(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {cls.reader_role}"))
            conn.execute(text(f"REVOKE CREATE ON SCHEMA {MANAGED_DATA_SCHEMA} FROM {cls.reader_role}"))
            conn.execute(text(f"GRANT CONNECT ON DATABASE {db_name} TO {cls.reader_role}"))
            conn.execute(text(f"GRANT USAGE ON SCHEMA {MANAGED_DATA_SCHEMA} TO {cls.reader_role}"))
            conn.execute(text(f"GRANT SELECT ON ALL TABLES IN SCHEMA {MANAGED_DATA_SCHEMA} TO {cls.reader_role}"))

        cls.restricted_url = cls.test_url.set(username=cls.reader_role, password=cls.reader_pw).render_as_string(
            hide_password=False
        )

    @classmethod
    def tearDownClass(cls):
        query_engine_pool.dispose_all()
        db_name = cls.test_url.database
        with cls.engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {MANAGED_DATA_SCHEMA} CASCADE"))
            conn.execute(
                text(
                    f"""
                    DO $$
                    BEGIN
                        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{cls.reader_role}') THEN
                            REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {cls.reader_role};
                            REVOKE ALL ON SCHEMA public FROM {cls.reader_role};
                            REVOKE ALL ON DATABASE {db_name} FROM {cls.reader_role};
                            DROP ROLE {cls.reader_role};
                        END IF;
                    END
                    $$;
                    """
                )
            )
        cls.teardown_test_database()

    def setUp(self):
        self.setup_temp_storage_and_db()
        self._clean_queries_and_connections()
        self.fernet_key = Fernet.generate_key().decode("utf-8")
        self.key_patcher = patch("app.services.crypto.settings.DATAPILOT_ENCRYPTION_KEY", self.fernet_key)
        self.url_patcher = patch.object(settings, "QUERY_EXECUTION_DATABASE_URL", self.restricted_url)
        self.key_patcher.start()
        self.url_patcher.start()

    def tearDown(self):
        query_engine_pool.dispose_all()
        self.url_patcher.stop()
        self.key_patcher.stop()
        self._clean_queries_and_connections()
        self.teardown_temp_storage_and_db()

    def _clean_queries_and_connections(self):
        with self.TestingSessionLocal() as session:
            session.query(QueryExecution).delete()
            session.query(DatabaseConnection).delete()
            session.commit()

    def test_restricted_role_permissions_and_read_only_transactions(self):
        """Verify PostgreSQL itself blocks DML, DDL, and application table access for the execution role."""
        eng = create_engine(
            self.restricted_url,
            connect_args={"options": "-c default_transaction_read_only=on"},
        )
        try:
            # 1. Permitted SELECT on datapilot_data works
            with eng.connect() as conn:
                count = conn.execute(text(f"SELECT COUNT(*) FROM {MANAGED_DATA_SCHEMA}.orders_q")).scalar()
                self.assertEqual(count, 5)

            # 2. Write / DDL / application table reads are rejected by PostgreSQL
            forbidden_statements = [
                f"INSERT INTO {MANAGED_DATA_SCHEMA}.orders_q (id, ref_uuid, is_paid, order_date, created_at) VALUES (99, '550e8400-e29b-41d4-a716-446655440099', true, '2026-11-23', now())",
                f"UPDATE {MANAGED_DATA_SCHEMA}.orders_q SET is_paid = false WHERE id = 1",
                f"DELETE FROM {MANAGED_DATA_SCHEMA}.orders_q WHERE id = 1",
                f"TRUNCATE TABLE {MANAGED_DATA_SCHEMA}.orders_q",
                f"CREATE TABLE {MANAGED_DATA_SCHEMA}.hack (id INT)",
                f"DROP TABLE {MANAGED_DATA_SCHEMA}.orders_q",
                "SELECT * FROM public.datasets",
                "SELECT * FROM public.database_connections",
                f"WITH ins AS (INSERT INTO {MANAGED_DATA_SCHEMA}.orders_q (id, ref_uuid, is_paid, order_date, created_at) VALUES (98, '550e8400-e29b-41d4-a716-446655440098', true, '2026-11-23', now()) RETURNING id) SELECT * FROM ins",
                f"SELECT * FROM {MANAGED_DATA_SCHEMA}.orders_q FOR UPDATE",
            ]
            for stmt in forbidden_statements:
                with self.assertRaises(SQLAlchemyError, msg=f"DB should reject: {stmt}"):
                    with eng.connect() as conn:
                        conn.execute(text("SET TRANSACTION READ ONLY"))
                        conn.execute(text(stmt))

            # 3. Verify analytical data is completely unchanged
            with self.engine.connect() as admin_conn:
                rows = admin_conn.execute(
                    text(f"SELECT id FROM {MANAGED_DATA_SCHEMA}.orders_q ORDER BY id")
                ).scalars().all()
            self.assertEqual(rows, [1, 2, 3, 4, 5])
        finally:
            eng.dispose()

    def test_execute_query_serialization_empty_and_truncation(self):
        # 1. Valid multi-type SELECT returning 5 rows
        resp = self.client.post(
            "/api/queries/execute",
            json={
                "sql": f"SELECT id, ref_uuid, amount, is_paid, order_date, created_at, meta FROM {MANAGED_DATA_SCHEMA}.orders_q ORDER BY id"
            },
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["status"], "completed")
        self.assertEqual(data["target_type"], "managed")
        self.assertEqual(data["row_count"], 5)
        self.assertFalse(data["truncated"])
        self.assertFalse(data["timed_out"])
        self.assertGreaterEqual(data["duration_ms"], 0)
        self.assertEqual([c["name"] for c in data["columns"]], ["id", "ref_uuid", "amount", "is_paid", "order_date", "created_at", "meta"])

        first_row = data["rows"][0]
        self.assertEqual(first_row[0], 1)
        self.assertEqual(first_row[1], "550e8400-e29b-41d4-a716-446655440000")
        self.assertEqual(first_row[2], "125.50")  # Exact Decimal serialized as string
        self.assertIs(first_row[3], True)
        self.assertEqual(first_row[4], "2026-11-18")
        self.assertIn("2026-11-18", first_row[5])
        self.assertEqual(first_row[6], {"tier": "gold"})
        self.assertIsNone(data["rows"][2][2])  # NULL amount

        # 2. Empty result (0 rows) is a successful execution with preserved columns
        empty_resp = self.client.post(
            "/api/queries/execute",
            json={"sql": f"SELECT id, amount FROM {MANAGED_DATA_SCHEMA}.orders_q WHERE id = -999"},
        )
        self.assertEqual(empty_resp.status_code, 200)
        empty_data = empty_resp.json()
        self.assertEqual(empty_data["status"], "completed")
        self.assertEqual(empty_data["row_count"], 0)
        self.assertEqual(empty_data["rows"], [])
        self.assertFalse(empty_data["truncated"])
        self.assertEqual([c["name"] for c in empty_data["columns"]], ["id", "amount"])

        # 3. Result-size limits and truncation detection
        with patch.object(settings, "QUERY_MAX_ROWS", 3):
            exact_resp = self.client.post(
                "/api/queries/execute",
                json={"sql": f"SELECT id FROM {MANAGED_DATA_SCHEMA}.orders_q WHERE id <= 3 ORDER BY id"},
            )
            self.assertEqual(exact_resp.status_code, 200)
            self.assertEqual(exact_resp.json()["row_count"], 3)
            self.assertFalse(exact_resp.json()["truncated"])

            trunc_resp = self.client.post(
                "/api/queries/execute",
                json={"sql": f"SELECT id FROM {MANAGED_DATA_SCHEMA}.orders_q ORDER BY id"},
            )
            self.assertEqual(trunc_resp.status_code, 200)
            self.assertEqual(trunc_resp.json()["row_count"], 3)
            self.assertTrue(trunc_resp.json()["truncated"])

        # 4. Client cannot pass unsupported options like max_rows
        bad_opt = self.client.post(
            "/api/queries/execute",
            json={"sql": "SELECT 1", "max_rows": 999999},
        )
        self.assertEqual(bad_opt.status_code, 422)

    def test_real_postgres_statement_timeout_and_recovery(self):
        """Execute a genuinely slow PostgreSQL query and verify timeout handling + subsequent recovery."""
        with patch.object(settings, "QUERY_TIMEOUT_SECONDS", 1):
            slow_sql = "SELECT COUNT(*) FROM generate_series(1, 20000000) a, generate_series(1, 20) b"
            timeout_resp = self.client.post("/api/queries/execute", json={"sql": slow_sql})
            self.assertEqual(timeout_resp.status_code, 504)
            self.assertIn("timeout", timeout_resp.json()["detail"].lower())

        # Subsequent legitimate query succeeds cleanly
        ok_resp = self.client.post(
            "/api/queries/execute",
            json={"sql": f"SELECT COUNT(*) AS cnt FROM {MANAGED_DATA_SCHEMA}.orders_q"},
        )
        self.assertEqual(ok_resp.status_code, 200)
        self.assertEqual(ok_resp.json()["rows"], [[5]])

        # Verify timeout record in history
        hist = self.client.get("/api/queries/history").json()
        timed_out_items = [h for h in hist["items"] if h["timed_out"]]
        self.assertEqual(len(timed_out_items), 1)
        self.assertEqual(timed_out_items[0]["error_category"], "query_timeout")
        self.assertEqual(timed_out_items[0]["status"], "failed")

    def test_external_connection_execution_credentials_history_and_log_safety(self):
        log_handler = _LogCaptureHandler()
        app_logger = logging.getLogger("app")
        app_logger.addHandler(log_handler)
        app_logger.setLevel(logging.INFO)

        try:
            # 1. Register external connection WITHOUT execution credentials
            c_resp = self.client.post(
                "/api/connections",
                json={
                    "name": "ext-query-conn",
                    "host": self.test_url.host or "localhost",
                    "port": self.test_url.port or 5432,
                    "database_name": self.test_url.database,
                    "username": self.test_url.username or "postgres",
                    "password": self.test_url.password or "",
                },
            )
            self.assertEqual(c_resp.status_code, 201)
            conn_id = c_resp.json()["id"]

            # Querying without restricted execution credentials must fail safely (400)
            no_exec_resp = self.client.post(
                "/api/queries/execute",
                json={"connection_id": conn_id, "sql": f"SELECT id FROM {MANAGED_DATA_SCHEMA}.orders_q"},
            )
            self.assertEqual(no_exec_resp.status_code, 400)
            self.assertIn("restricted read-only execution credentials", no_exec_resp.json()["detail"].lower())

            # 2. Configure restricted execution credentials via PATCH
            patch_resp = self.client.patch(
                f"/api/connections/{conn_id}",
                json={
                    "execution_username": self.reader_role,
                    "execution_password": self.reader_pw,
                },
            )
            self.assertEqual(patch_resp.status_code, 200)
            self.assertEqual(patch_resp.json()["execution_username"], self.reader_role)
            self.assertNotIn(self.reader_pw, patch_resp.text)

            # 3. Execute query against external connection using restricted credentials
            sensitive_literal = "SECRET_SQL_LITERAL_9911"
            exec_resp = self.client.post(
                "/api/queries/execute",
                json={
                    "connection_id": conn_id,
                    "sql": f"SELECT id, '{sensitive_literal}' AS tag FROM {MANAGED_DATA_SCHEMA}.orders_q WHERE id = 1",
                },
            )
            self.assertEqual(exec_resp.status_code, 200)
            q_data = exec_resp.json()
            q_id = q_data["id"]
            self.assertEqual(q_data["target_type"], "external")
            self.assertEqual(q_data["rows"], [[1, sensitive_literal]])

            # 4. Retrieve execution by ID + pagination/filtering in history
            get_resp = self.client.get(f"/api/queries/{q_id}")
            self.assertEqual(get_resp.status_code, 200)
            self.assertEqual(get_resp.json()["id"], q_id)
            self.assertEqual(self.client.get(f"/api/queries/{uuid.uuid4()}").status_code, 404)

            hist_filtered = self.client.get("/api/queries/history", params={"connection_id": conn_id, "limit": 1, "offset": 0})
            self.assertEqual(hist_filtered.status_code, 200)
            self.assertEqual(hist_filtered.json()["total"], 2)
            self.assertEqual(len(hist_filtered.json()["items"]), 1)

            # 5. Unsafe SQL rejected (400) & missing connection (404)
            bad_sql = self.client.post("/api/queries/execute", json={"sql": "DROP TABLE orders_q"})
            self.assertEqual(bad_sql.status_code, 400)

            missing_conn = self.client.post(
                "/api/queries/execute",
                json={"connection_id": str(uuid.uuid4()), "sql": "SELECT 1"},
            )
            self.assertEqual(missing_conn.status_code, 404)

            # 6. Verify neither passwords nor raw SQL literals appeared in app logs
            all_logs = "\n".join(log_handler.messages)
            self.assertNotIn(self.reader_pw, all_logs)
            self.assertNotIn(sensitive_literal, all_logs)
        finally:
            app_logger.removeHandler(log_handler)


if __name__ == "__main__":
    unittest.main()
