import json
import logging
import threading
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
                                NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
                        ELSE
                            ALTER ROLE {cls.reader_role}
                                WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
                        END IF;
                    END
                    $$;
                    """
                )
            )
            conn.execute(text(f"REVOKE ALL ON SCHEMA public FROM {cls.reader_role}"))
            conn.execute(text(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {cls.reader_role}"))
            conn.execute(text(f"REVOKE CREATE ON SCHEMA {MANAGED_DATA_SCHEMA} FROM {cls.reader_role}"))
            conn.execute(text(f"GRANT CONNECT ON DATABASE {db_name} TO {cls.reader_role}"))
            conn.execute(text(f"GRANT USAGE ON SCHEMA {MANAGED_DATA_SCHEMA} TO {cls.reader_role}"))
            conn.execute(text(f"GRANT SELECT ON ALL TABLES IN SCHEMA {MANAGED_DATA_SCHEMA} TO {cls.reader_role}"))
            conn.execute(
                text(
                    f"ALTER DEFAULT PRIVILEGES IN SCHEMA {MANAGED_DATA_SCHEMA} "
                    f"GRANT SELECT ON TABLES TO {cls.reader_role}"
                )
            )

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
        """Verify PostgreSQL itself blocks DML, DDL, application table access, and RLS bypass."""
        with self.engine.begin() as admin_conn:
            admin_conn.execute(text(f"CREATE TABLE IF NOT EXISTS {MANAGED_DATA_SCHEMA}.future_orders (id INT)"))
            admin_conn.execute(text(f"INSERT INTO {MANAGED_DATA_SCHEMA}.future_orders VALUES (10)"))
            admin_conn.execute(text(f"CREATE TABLE IF NOT EXISTS {MANAGED_DATA_SCHEMA}.rls_items (id INT)"))
            admin_conn.execute(text(f"INSERT INTO {MANAGED_DATA_SCHEMA}.rls_items VALUES (1), (2), (3), (4)"))
            admin_conn.execute(text(f"ALTER TABLE {MANAGED_DATA_SCHEMA}.rls_items ENABLE ROW LEVEL SECURITY"))
            admin_conn.execute(
                text(
                    f"CREATE POLICY rls_only_small ON {MANAGED_DATA_SCHEMA}.rls_items "
                    "FOR SELECT USING (id <= 2)"
                )
            )

        eng = create_engine(
            self.restricted_url,
            connect_args={"options": "-c default_transaction_read_only=on"},
        )
        try:
            # 1. Permitted SELECT on datapilot_data + future table + standard analytical functions work
            with eng.connect() as conn:
                count = conn.execute(text(f"SELECT COUNT(*) FROM {MANAGED_DATA_SCHEMA}.orders_q")).scalar()
                self.assertEqual(count, 5)
                future_val = conn.execute(text(f"SELECT id FROM {MANAGED_DATA_SCHEMA}.future_orders")).scalar()
                self.assertEqual(future_val, 10)
                agg = conn.execute(
                    text(
                        f"SELECT COUNT(*), SUM(amount), AVG(amount), MIN(amount), MAX(amount) "
                        f"FROM {MANAGED_DATA_SCHEMA}.orders_q"
                    )
                ).one()
                self.assertEqual(agg[0], 5)

            # 2. NOBYPASSRLS enforcement: reader sees only policy-allowed rows and setting row_security = off blocks querying the RLS table
            with eng.connect() as conn:
                rls_count = conn.execute(text(f"SELECT COUNT(*) FROM {MANAGED_DATA_SCHEMA}.rls_items")).scalar()
                self.assertEqual(rls_count, 2)
                conn.execute(text("SET LOCAL row_security = off"))
                with self.assertRaises(SQLAlchemyError):
                    conn.execute(text(f"SELECT COUNT(*) FROM {MANAGED_DATA_SCHEMA}.rls_items")).scalar()

            # 3. Write / DDL / application tables rejected by PostgreSQL
            forbidden_statements = [
                f"INSERT INTO {MANAGED_DATA_SCHEMA}.orders_q (id, ref_uuid, is_paid, order_date, created_at) VALUES (99, '550e8400-e29b-41d4-a716-446655440099', true, '2026-11-23', now())",
                f"UPDATE {MANAGED_DATA_SCHEMA}.orders_q SET is_paid = false WHERE id = 1",
                f"DELETE FROM {MANAGED_DATA_SCHEMA}.orders_q WHERE id = 1",
                f"TRUNCATE TABLE {MANAGED_DATA_SCHEMA}.orders_q",
                f"CREATE TABLE {MANAGED_DATA_SCHEMA}.hack (id INT)",
                "CREATE TABLE public.hack (id INT)",
                f"DROP TABLE {MANAGED_DATA_SCHEMA}.orders_q",
                "SELECT * FROM public.datasets",
                "SELECT * FROM public.database_connections",
                "SELECT * FROM public.query_executions",
                f"WITH ins AS (INSERT INTO {MANAGED_DATA_SCHEMA}.orders_q (id, ref_uuid, is_paid, order_date, created_at) VALUES (98, '550e8400-e29b-41d4-a716-446655440098', true, '2026-11-23', now()) RETURNING id) SELECT * FROM ins",
                f"SELECT * FROM {MANAGED_DATA_SCHEMA}.orders_q FOR UPDATE",
            ]
            for stmt in forbidden_statements:
                with self.assertRaises(SQLAlchemyError, msg=f"DB should reject: {stmt}"):
                    with eng.connect() as conn:
                        conn.execute(text("SET TRANSACTION READ ONLY"))
                        conn.execute(text(stmt))

            # 4. Verify analytical data is completely unchanged
            with self.engine.connect() as admin_conn:
                rows = admin_conn.execute(
                    text(f"SELECT id FROM {MANAGED_DATA_SCHEMA}.orders_q ORDER BY id")
                ).scalars().all()
            self.assertEqual(rows, [1, 2, 3, 4, 5])
        finally:
            eng.dispose()
            with self.engine.begin() as admin_conn:
                admin_conn.execute(text(f"DROP TABLE IF EXISTS {MANAGED_DATA_SCHEMA}.rls_items"))
                admin_conn.execute(text(f"DROP TABLE IF EXISTS {MANAGED_DATA_SCHEMA}.future_orders"))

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

    def test_result_payload_byte_limit_and_history_bounds(self):
        # 1. Normal result under byte limit
        with patch.object(settings, "QUERY_MAX_RESULT_BYTES", 4096):
            ok_resp = self.client.post(
                "/api/queries/execute",
                json={"sql": f"SELECT id, amount FROM {MANAGED_DATA_SCHEMA}.orders_q ORDER BY id"},
            )
            self.assertEqual(ok_resp.status_code, 200)
            self.assertFalse(ok_resp.json()["truncated"])
            self.assertEqual(ok_resp.json()["row_count"], 5)

        # 2. Multi-row result exceeding byte limit truncates cleanly and persists bounded history
        with patch.object(settings, "QUERY_MAX_RESULT_BYTES", 1024):
            multi_resp = self.client.post(
                "/api/queries/execute",
                json={
                    "sql": "SELECT g, repeat('x', 300) AS pad FROM generate_series(1, 10) AS g"
                },
            )
            self.assertEqual(multi_resp.status_code, 200)
            multi_data = multi_resp.json()
            self.assertTrue(multi_data["truncated"])
            self.assertLess(multi_data["row_count"], 10)
            self.assertGreater(multi_data["row_count"], 0)
            hist_data = self.client.get(f"/api/queries/{multi_data['id']}").json()
            self.assertEqual(len(hist_data["rows"]), multi_data["row_count"])

        # 3. Single exceptionally large TEXT value cannot bypass byte limit
        with patch.object(settings, "QUERY_MAX_RESULT_BYTES", 1024):
            big_text_resp = self.client.post(
                "/api/queries/execute",
                json={"sql": "SELECT repeat('A', 5000) AS huge_text"},
            )
            self.assertEqual(big_text_resp.status_code, 200)
            big_text_data = big_text_resp.json()
            self.assertTrue(big_text_data["truncated"])
            self.assertEqual(big_text_data["row_count"], 0)
            self.assertEqual(big_text_data["rows"], [])
            hist_big = self.client.get(f"/api/queries/{big_text_data['id']}").json()
            self.assertEqual(hist_big["rows"], [])

        # 4. Large JSON result exceeds byte limit and truncates
        with patch.object(settings, "QUERY_MAX_RESULT_BYTES", 1024):
            big_json_resp = self.client.post(
                "/api/queries/execute",
                json={"sql": "SELECT json_build_object('blob', repeat('Z', 3000)) AS payload"},
            )
            self.assertEqual(big_json_resp.status_code, 200)
            self.assertTrue(big_json_resp.json()["truncated"])
            self.assertEqual(big_json_resp.json()["row_count"], 0)

        # 5. Simultaneous row and byte limits
        with patch.object(settings, "QUERY_MAX_ROWS", 2), patch.object(settings, "QUERY_MAX_RESULT_BYTES", 2048):
            both_resp = self.client.post(
                "/api/queries/execute",
                json={"sql": f"SELECT id FROM {MANAGED_DATA_SCHEMA}.orders_q ORDER BY id"},
            )
            self.assertEqual(both_resp.status_code, 200)
            self.assertEqual(both_resp.json()["row_count"], 2)
            self.assertTrue(both_resp.json()["truncated"])

    def test_managed_engine_concurrent_initialization_and_replacement(self):
        query_engine_pool.dispose_all()
        thread_count = 6
        barrier = threading.Barrier(thread_count)
        engines = []
        errors = []
        build_calls = 0
        orig_build = query_engine_pool._build_engine

        def tracked_build(url):
            nonlocal build_calls
            build_calls += 1
            return orig_build(url)

        def worker():
            try:
                barrier.wait(timeout=5)
                eng = query_engine_pool.get_managed_engine()
                with eng.connect() as conn:
                    val = conn.execute(text("SELECT 1")).scalar()
                engines.append((eng, val))
            except Exception as exc:
                errors.append(exc)

        with patch.object(query_engine_pool, "_build_engine", side_effect=tracked_build):
            threads = [threading.Thread(target=worker) for _ in range(thread_count)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)

        self.assertEqual(errors, [])
        self.assertEqual(len(engines), thread_count)
        self.assertEqual(build_calls, 1)
        first_eng = engines[0][0]
        for eng, val in engines:
            self.assertIs(eng, first_eng)
            self.assertEqual(val, 1)

        # Replacing configuration disposes the obsolete engine safely
        alt_url = self.test_url.set(
            username=self.reader_role,
            password=self.reader_pw,
            query={"application_name": "dp_pool_swap"},
        ).render_as_string(hide_password=False)
        with patch.object(first_eng, "dispose", wraps=first_eng.dispose) as dispose_spy:
            with patch.object(settings, "QUERY_EXECUTION_DATABASE_URL", alt_url):
                second_eng = query_engine_pool.get_managed_engine()
        self.assertIsNot(second_eng, first_eng)
        dispose_spy.assert_called_once()

    def test_server_side_cursor_used_and_stops_fetching_early(self):
        import psycopg

        cursor_types: list[type] = []
        cursor_names: list[str] = []
        fetchmany_calls: list[int] = []
        orig_cursor = psycopg.Connection.cursor
        orig_fetchmany = psycopg.ServerCursor.fetchmany

        def tracked_cursor(conn_self, *args, **kwargs):
            cur = orig_cursor(conn_self, *args, **kwargs)
            name = kwargs.get("name")
            if name and str(name).startswith("dp_q_"):
                cursor_types.append(type(cur))
                cursor_names.append(name)
            return cur

        def tracked_fetchmany(cur_self, size=1):
            if getattr(cur_self, "name", None) and str(cur_self.name).startswith("dp_q_"):
                fetchmany_calls.append(size)
            return orig_fetchmany(cur_self, size)

        with patch.object(psycopg.Connection, "cursor", tracked_cursor):
            with patch.object(psycopg.ServerCursor, "fetchmany", tracked_fetchmany):
                with patch.object(settings, "QUERY_MAX_ROWS", 5):
                    resp = self.client.post(
                        "/api/queries/execute",
                        json={"sql": "SELECT g FROM generate_series(1, 50000) AS g"},
                    )

        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["truncated"])
        self.assertEqual(data["row_count"], 5)
        self.assertEqual(len(cursor_names), 1)
        self.assertTrue(cursor_names[0].startswith("dp_q_"))
        self.assertEqual(cursor_types, [psycopg.ServerCursor])
        # Only 1 bounded fetchmany(6) call occurred instead of buffering 50,000 rows
        self.assertEqual(len(fetchmany_calls), 1)

    def test_external_engine_concurrent_initialization_and_isolation(self):
        query_engine_pool.dispose_all()
        conn_a_resp = self.client.post(
            "/api/connections",
            json={
                "name": "ext-conc-a",
                "host": self.test_url.host or "localhost",
                "port": self.test_url.port or 5432,
                "database_name": self.test_url.database,
                "username": self.test_url.username or "postgres",
                "password": self.test_url.password or "",
                "execution_username": self.reader_role,
                "execution_password": self.reader_pw,
            },
        )
        conn_b_resp = self.client.post(
            "/api/connections",
            json={
                "name": "ext-conc-b",
                "host": self.test_url.host or "localhost",
                "port": self.test_url.port or 5432,
                "database_name": self.test_url.database,
                "username": self.test_url.username or "postgres",
                "password": self.test_url.password or "",
                "execution_username": self.reader_role,
                "execution_password": self.reader_pw,
            },
        )
        self.assertEqual(conn_a_resp.status_code, 201)
        self.assertEqual(conn_b_resp.status_code, 201)
        conn_a_id = uuid.UUID(conn_a_resp.json()["id"])
        conn_b_id = uuid.UUID(conn_b_resp.json()["id"])

        with self.TestingSessionLocal() as s:
            conn_a = s.get(DatabaseConnection, conn_a_id)
            conn_b = s.get(DatabaseConnection, conn_b_id)
            s.expunge(conn_a)
            s.expunge(conn_b)

        # 1. Simultaneous initialization of conn_a builds only 1 engine and executes concurrently
        thread_count = 6
        barrier = threading.Barrier(thread_count)
        results = []
        errors = []
        build_calls = 0
        orig_build = query_engine_pool._build_engine

        def tracked_build(url):
            nonlocal build_calls
            build_calls += 1
            return orig_build(url)

        def worker_a():
            try:
                barrier.wait(timeout=5)
                eng = query_engine_pool.get_external_engine(conn_a)
                with eng.connect() as c:
                    val = c.execute(text("SELECT 1")).scalar()
                results.append((eng, val))
            except Exception as exc:
                errors.append(exc)

        with patch.object(query_engine_pool, "_build_engine", side_effect=tracked_build):
            threads = [threading.Thread(target=worker_a) for _ in range(thread_count)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)

        self.assertEqual(errors, [])
        self.assertEqual(build_calls, 1)
        eng_a = results[0][0]
        for eng, val in results:
            self.assertIs(eng, eng_a)
            self.assertEqual(val, 1)

        # 2. Different external connections do NOT block each other during initialization
        query_engine_pool.dispose_all()
        a_started = threading.Event()
        a_release = threading.Event()
        b_done = threading.Event()

        def gated_build(url):
            # Pause only on the first call (conn_a) until conn_b completes
            if not a_started.is_set():
                a_started.set()
                a_release.wait(timeout=5)
            return orig_build(url)

        with patch.object(query_engine_pool, "_build_engine", side_effect=gated_build):
            t_a = threading.Thread(target=lambda: query_engine_pool.get_external_engine(conn_a))
            t_a.start()
            self.assertTrue(a_started.wait(timeout=5))

            def run_b():
                query_engine_pool.get_external_engine(conn_b)
                b_done.set()

            t_b = threading.Thread(target=run_b)
            t_b.start()
            # conn_b must finish without waiting for a_release
            self.assertTrue(b_done.wait(timeout=5))
            a_release.set()
            t_a.join(timeout=5)
            t_b.join(timeout=5)

        # 3. Credential rotation invalidates and disposes obsolete engine, and dispose_all cleans up remaining
        eng_a_cached = query_engine_pool.get_external_engine(conn_a)
        eng_b_cached = query_engine_pool.get_external_engine(conn_b)
        with patch.object(eng_a_cached, "dispose", wraps=eng_a_cached.dispose) as dispose_a_spy:
            patch_resp = self.client.patch(
                f"/api/connections/{conn_a_id}",
                json={"execution_password": self.reader_pw},
            )
            self.assertEqual(patch_resp.status_code, 200)
        dispose_a_spy.assert_called_once()

        with patch.object(eng_b_cached, "dispose", wraps=eng_b_cached.dispose) as dispose_b_spy:
            query_engine_pool.dispose_all()
        dispose_b_spy.assert_called_once()

    def test_external_engine_invalidation_race_never_publishes_stale_engine(self):
        from app.services.crypto import encrypt_secret
        from app.services.query_execution import QueryConfigurationError

        query_engine_pool.dispose_all()
        conn_id = uuid.uuid4()
        conn_old = DatabaseConnection(
            id=conn_id,
            name="race-conn",
            owner_id=self.test_user_id,
            db_type="postgresql",
            host=self.test_url.host or "localhost",
            port=self.test_url.port or 5432,
            database_name=self.test_url.database,
            username=self.test_url.username or "postgres",
            encrypted_password=encrypt_secret(self.test_url.password or ""),
            execution_username="stale_old_reader",
            encrypted_execution_password=encrypt_secret("stale_old_pw"),
        )
        conn_new = DatabaseConnection(
            id=conn_id,
            name="race-conn",
            owner_id=self.test_user_id,
            db_type="postgresql",
            host=self.test_url.host or "localhost",
            port=self.test_url.port or 5432,
            database_name=self.test_url.database,
            username=self.test_url.username or "postgres",
            encrypted_password=encrypt_secret(self.test_url.password or ""),
            execution_username=self.reader_role,
            encrypted_execution_password=encrypt_secret(self.reader_pw),
        )

        first_entered = threading.Event()
        first_release = threading.Event()
        second_done = threading.Event()
        built_engines: list[tuple[int, object]] = []
        build_counter = 0
        orig_build = query_engine_pool._build_engine

        def raced_build(url):
            nonlocal build_counter
            build_counter += 1
            idx = build_counter
            eng = orig_build(url)
            built_engines.append((idx, eng))
            if idx == 1:
                first_entered.set()
                self.assertTrue(first_release.wait(timeout=5))
            return eng

        first_result: list[object] = []
        first_errors: list[Exception] = []
        second_result: list[object] = []
        second_errors: list[Exception] = []

        def run_first():
            try:
                first_result.append(query_engine_pool.get_external_engine(conn_old))
            except Exception as exc:
                first_errors.append(exc)

        def run_second():
            try:
                second_result.append(query_engine_pool.get_external_engine(conn_new))
            except Exception as exc:
                second_errors.append(exc)
            finally:
                second_done.set()

        with patch.object(query_engine_pool, "_build_engine", side_effect=raced_build):
            t1 = threading.Thread(target=run_first)
            t1.start()
            # 1-2. Wait until Thread A is inside _build_engine for conn_old
            self.assertTrue(first_entered.wait(timeout=5))

            # 3. Invalidate conn_id (removes init lock and increments generation)
            query_engine_pool.invalidate_external(conn_id)

            # 4-5. Start Thread C with updated credentials and let it publish eng_new
            t2 = threading.Thread(target=run_second)
            t2.start()
            self.assertTrue(second_done.wait(timeout=5))
            t2.join(timeout=5)
            self.assertEqual(second_errors, [])
            eng_new = second_result[0]

            # Wrap eng_old.dispose to verify the stale engine is disposed when Thread A resumes
            eng_old = built_engines[0][1]
            with patch.object(eng_old, "dispose", wraps=eng_old.dispose) as stale_dispose_spy:
                # 6. Release Thread A
                first_release.set()
                t1.join(timeout=5)

        # 7. Thread A must NOT return or publish the stale engine
        self.assertEqual(first_result, [])
        self.assertEqual(len(first_errors), 1)
        self.assertIsInstance(first_errors[0], QueryConfigurationError)
        self.assertEqual(first_errors[0].category, "stale_execution_credentials")

        # 8. Cache must still contain eng_new with the NEW credentials (not stale_old_reader)
        self.assertIs(query_engine_pool._external_engines[conn_id][1], eng_new)
        self.assertEqual(eng_new.url.username, self.reader_role)

        # 9. Stale engine was disposed
        stale_dispose_spy.assert_called_once()

        # 10. Subsequent lookup returns eng_new and executes cleanly
        self.assertIs(query_engine_pool.get_external_engine(conn_new), eng_new)
        with eng_new.connect() as c:
            self.assertEqual(c.execute(text("SELECT 1")).scalar(), 1)

    def test_dispose_all_during_external_engine_initialization_does_not_publish_stale_engine(self):
        from app.services.crypto import encrypt_secret
        from app.services.query_execution import QueryConfigurationError

        query_engine_pool.dispose_all()
        # Use a previously uncached connection ID absent from _external_engines and _external_generations
        conn_id = uuid.uuid4()
        conn = DatabaseConnection(
            id=conn_id,
            name="dispose-race-conn",
            owner_id=self.test_user_id,
            db_type="postgresql",
            host=self.test_url.host or "localhost",
            port=self.test_url.port or 5432,
            database_name=self.test_url.database,
            username=self.test_url.username or "postgres",
            encrypted_password=encrypt_secret(self.test_url.password or ""),
            execution_username=self.reader_role,
            encrypted_execution_password=encrypt_secret(self.reader_pw),
        )

        entered = threading.Event()
        release = threading.Event()
        built: list[object] = []
        orig_build = query_engine_pool._build_engine

        def paused_build(url):
            eng = orig_build(url)
            built.append(eng)
            entered.set()
            self.assertTrue(release.wait(timeout=5))
            return eng

        t1_res: list[object] = []
        t1_err: list[Exception] = []

        def run_t1():
            try:
                t1_res.append(query_engine_pool.get_external_engine(conn))
            except Exception as exc:
                t1_err.append(exc)

        with patch.object(query_engine_pool, "_build_engine", side_effect=paused_build):
            t1 = threading.Thread(target=run_t1)
            t1.start()
            # 1-2. Wait until Thread A is inside _build_engine for the uncached connection
            self.assertTrue(entered.wait(timeout=5))

            # 3. Call dispose_all() from Thread B while Thread A is mid-build
            disposed_done = threading.Event()
            t2 = threading.Thread(target=lambda: (query_engine_pool.dispose_all(), disposed_done.set()))
            t2.start()
            self.assertTrue(disposed_done.wait(timeout=5))
            t2.join(timeout=5)

            stale_eng = built[0]
            with patch.object(stale_eng, "dispose", wraps=stale_eng.dispose) as dispose_spy:
                # 4. Release Thread A
                release.set()
                t1.join(timeout=5)

        # 5-7. Thread A cannot publish or return the pre-disposal engine; stale engine is disposed
        self.assertEqual(t1_res, [])
        self.assertEqual(len(t1_err), 1)
        self.assertIsInstance(t1_err[0], QueryConfigurationError)
        self.assertEqual(t1_err[0].category, "stale_execution_credentials")
        dispose_spy.assert_called_once()
        self.assertNotIn(conn_id, query_engine_pool._external_engines)

        # 8-9. Subsequent initialization succeeds and caches the newly built engine
        fresh_eng = query_engine_pool.get_external_engine(conn)
        self.assertIsNot(fresh_eng, stale_eng)
        self.assertIs(query_engine_pool._external_engines[conn_id][1], fresh_eng)
        self.assertIs(query_engine_pool.get_external_engine(conn), fresh_eng)

    def test_waiting_initializer_cannot_publish_stale_engine_after_invalidation(self):
        from app.services.crypto import encrypt_secret
        from app.services.query_execution import QueryConfigurationError

        query_engine_pool.dispose_all()
        conn_id = uuid.uuid4()
        conn_old = DatabaseConnection(
            id=conn_id,
            name="waiter-race-conn",
            owner_id=self.test_user_id,
            db_type="postgresql",
            host=self.test_url.host or "localhost",
            port=self.test_url.port or 5432,
            database_name=self.test_url.database,
            username=self.test_url.username or "postgres",
            encrypted_password=encrypt_secret(self.test_url.password or ""),
            execution_username="stale_waiter_reader",
            encrypted_execution_password=encrypt_secret("stale_waiter_pw"),
        )
        conn_new = DatabaseConnection(
            id=conn_id,
            name="waiter-race-conn",
            owner_id=self.test_user_id,
            db_type="postgresql",
            host=self.test_url.host or "localhost",
            port=self.test_url.port or 5432,
            database_name=self.test_url.database,
            username=self.test_url.username or "postgres",
            encrypted_password=encrypt_secret(self.test_url.password or ""),
            execution_username=self.reader_role,
            encrypted_execution_password=encrypt_secret(self.reader_pw),
        )

        # Install a signaling wrapper on the old init_lock so Caller B deterministically
        # signals when it has captured start_gen and is about to block on init_lock.
        caller_a_entered = threading.Event()
        caller_a_release = threading.Event()
        caller_b_waiting = threading.Event()
        caller_c_done = threading.Event()

        real_lock = threading.Lock()
        acquire_count = 0

        class _SignalingLock:
            def __enter__(self_lock):
                nonlocal acquire_count
                acquire_count += 1
                if acquire_count == 2:
                    caller_b_waiting.set()
                real_lock.acquire()
                return self_lock

            def __exit__(self_lock, exc_type, exc, tb):
                real_lock.release()

        query_engine_pool._external_init_locks[conn_id] = _SignalingLock()

        built_engines: list[tuple[int, object]] = []
        build_counter = 0
        orig_build = query_engine_pool._build_engine

        def raced_build(url):
            nonlocal build_counter
            build_counter += 1
            idx = build_counter
            eng = orig_build(url)
            built_engines.append((idx, eng))
            if idx == 1:
                caller_a_entered.set()
                self.assertTrue(caller_a_release.wait(timeout=5))
            return eng

        a_res, a_err = [], []
        b_res, b_err = [], []
        c_res, c_err = [], []

        def run_a():
            try:
                a_res.append(query_engine_pool.get_external_engine(conn_old))
            except Exception as exc:
                a_err.append(exc)

        def run_b():
            try:
                b_res.append(query_engine_pool.get_external_engine(conn_old))
            except Exception as exc:
                b_err.append(exc)

        def run_c():
            try:
                c_res.append(query_engine_pool.get_external_engine(conn_new))
            except Exception as exc:
                c_err.append(exc)
            finally:
                caller_c_done.set()

        with patch.object(query_engine_pool, "_build_engine", side_effect=raced_build):
            t_a = threading.Thread(target=run_a)
            t_a.start()
            self.assertTrue(caller_a_entered.wait(timeout=5))

            # 2. Start Caller B with the same old snapshot and wait until it is waiting on init_lock
            t_b = threading.Thread(target=run_b)
            t_b.start()
            self.assertTrue(caller_b_waiting.wait(timeout=5))

            # 3. Invalidate connection (increments generation and pops old lock)
            query_engine_pool.invalidate_external(conn_id)

            # 4. Start Caller C with current credentials and let it publish eng_new
            t_c = threading.Thread(target=run_c)
            t_c.start()
            self.assertTrue(caller_c_done.wait(timeout=5))
            t_c.join(timeout=5)
            self.assertEqual(c_err, [])
            eng_new = c_res[0]

            # 5. Release Caller A; both Caller A and waiting Caller B must fail safely
            eng_old = built_engines[0][1]
            with patch.object(eng_old, "dispose", wraps=eng_old.dispose) as stale_dispose_spy:
                caller_a_release.set()
                t_a.join(timeout=5)
                t_b.join(timeout=5)

        # 6. Neither old caller published or returned an old engine, and Caller B never built one
        self.assertEqual(a_res, [])
        self.assertEqual(b_res, [])
        self.assertEqual(len(a_err), 1)
        self.assertEqual(len(b_err), 1)
        self.assertIsInstance(a_err[0], QueryConfigurationError)
        self.assertIsInstance(b_err[0], QueryConfigurationError)
        self.assertEqual(a_err[0].category, "stale_execution_credentials")
        self.assertEqual(b_err[0].category, "stale_execution_credentials")
        self.assertEqual(build_counter, 2)  # Only Caller A and Caller C built engines

        # 7-9. Stale engine disposed, cache holds eng_new with new credentials, subsequent lookup returns eng_new
        stale_dispose_spy.assert_called_once()
        self.assertIs(query_engine_pool._external_engines[conn_id][1], eng_new)
        self.assertEqual(eng_new.url.username, self.reader_role)
        self.assertIs(query_engine_pool.get_external_engine(conn_new), eng_new)
        with eng_new.connect() as c:
            self.assertEqual(c.execute(text("SELECT 1")).scalar(), 1)


if __name__ == "__main__":
    unittest.main()
