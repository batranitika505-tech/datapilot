import json
import logging
import unittest
import uuid
from unittest.mock import patch

from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url

from app.models.connection import DatabaseConnection
from app.models.schema_metadata import (
    DiscoveredColumn,
    DiscoveredIndex,
    DiscoveredRelationship,
    DiscoveredSchema,
    DiscoveredTable,
)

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


class TestConnectionsAPIAndPhase3Acceptance(unittest.TestCase, DatasetAPITestBase):
    """
    Comprehensive API, security, and end-to-end Phase 3 acceptance tests
    against a real controlled multi-schema PostgreSQL database.
    """

    @classmethod
    def setUpClass(cls):
        cls.init_test_database()
        cls.test_db_url = get_test_database_url()
        cls.test_url = make_url(cls.test_db_url)
        cls.ext_admin_engine = create_engine(cls.test_db_url, pool_pre_ping=True)

    @classmethod
    def tearDownClass(cls):
        if cls.ext_admin_engine is not None:
            with cls.ext_admin_engine.begin() as conn:
                conn.execute(text("DROP SCHEMA IF EXISTS p3_sales CASCADE"))
                conn.execute(text("DROP SCHEMA IF EXISTS p3_analytics CASCADE"))
                conn.execute(text("DROP SCHEMA IF EXISTS p3_restricted CASCADE"))
                db_name = make_url(cls.test_db_url).database
                conn.execute(
                    text(
                        f"""
                        DO $$
                        BEGIN
                            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'p3_reader') THEN
                                REVOKE ALL ON DATABASE {db_name} FROM p3_reader;
                                DROP ROLE p3_reader;
                            END IF;
                        END
                        $$;
                        """
                    )
                )
            cls.ext_admin_engine.dispose()
        cls.teardown_test_database()

    def setUp(self):
        self.setup_temp_storage_and_db()
        self.clean_connections()
        self.fernet_key = Fernet.generate_key().decode("utf-8")
        self.key_patcher = patch("app.services.crypto.settings.DATAPILOT_ENCRYPTION_KEY", self.fernet_key)
        self.key_patcher.start()
        self._setup_controlled_pg_schemas()

    def tearDown(self):
        from app.services.connection_manager import connection_manager
        connection_manager.dispose_all()
        self.key_patcher.stop()
        self.clean_connections()
        with self.ext_admin_engine.begin() as conn:
            conn.execute(text("DROP SCHEMA IF EXISTS p3_sales CASCADE"))
            conn.execute(text("DROP SCHEMA IF EXISTS p3_analytics CASCADE"))
            conn.execute(text("DROP SCHEMA IF EXISTS p3_restricted CASCADE"))
        self.teardown_temp_storage_and_db()

    def clean_connections(self):
        with self.TestingSessionLocal() as session:
            session.query(DatabaseConnection).delete()
            session.commit()

    def _setup_controlled_pg_schemas(self):
        db_name = self.test_url.database
        with self.ext_admin_engine.begin() as conn:
            conn.execute(text("DROP SCHEMA IF EXISTS p3_sales CASCADE"))
            conn.execute(text("DROP SCHEMA IF EXISTS p3_analytics CASCADE"))
            conn.execute(text("DROP SCHEMA IF EXISTS p3_restricted CASCADE"))

            conn.execute(text("CREATE SCHEMA p3_sales"))
            conn.execute(text("CREATE SCHEMA p3_analytics"))
            conn.execute(text("CREATE SCHEMA p3_restricted"))

            conn.execute(
                text(
                    """
                    CREATE TABLE p3_sales.customers (
                        id UUID PRIMARY KEY,
                        email VARCHAR(255) NOT NULL,
                        is_active BOOLEAN NOT NULL DEFAULT true,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
                    )
                    """
                )
            )
            conn.execute(text("CREATE UNIQUE INDEX idx_p3_cust_email ON p3_sales.customers (email)"))
            conn.execute(text("COMMENT ON TABLE p3_sales.customers IS 'Customer directory'"))
            conn.execute(text("COMMENT ON COLUMN p3_sales.customers.email IS 'Verified email'"))

            conn.execute(
                text(
                    """
                    CREATE TABLE p3_sales.order_items (
                        order_id BIGINT NOT NULL,
                        line_no INTEGER NOT NULL,
                        customer_id UUID NOT NULL REFERENCES p3_sales.customers(id) ON DELETE CASCADE,
                        amount NUMERIC(10, 2),
                        PRIMARY KEY (order_id, line_no)
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE p3_sales.order_notes (
                        note_id INTEGER PRIMARY KEY,
                        line_ref INTEGER NOT NULL,
                        order_ref BIGINT NOT NULL,
                        note TEXT NOT NULL,
                        CONSTRAINT fk_order_notes_composite
                            FOREIGN KEY (order_ref, line_ref)
                            REFERENCES p3_sales.order_items(order_id, line_no)
                            ON DELETE CASCADE
                    )
                    """
                )
            )

            conn.execute(
                text(
                    """
                    CREATE TABLE p3_analytics.events (
                        event_name TEXT NOT NULL,
                        payload JSONB
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE VIEW p3_analytics.customer_items_view AS
                    SELECT c.id, COUNT(oi.order_id) AS item_count
                    FROM p3_sales.customers c
                    LEFT JOIN p3_sales.order_items oi ON oi.customer_id = c.id
                    GROUP BY c.id
                    """
                )
            )
            # Same table name in two schemas to test 409 ambiguity
            conn.execute(text("CREATE TABLE p3_analytics.customers (id INTEGER PRIMARY KEY)"))

            conn.execute(text("CREATE TABLE p3_restricted.private_keys (id INTEGER PRIMARY KEY)"))

            conn.execute(
                text(
                    f"""
                    DO $$
                    BEGIN
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'p3_reader') THEN
                            CREATE ROLE p3_reader LOGIN PASSWORD 'p3_reader_secret_pw';
                        END IF;
                    END
                    $$;
                    GRANT CONNECT ON DATABASE {db_name} TO p3_reader;
                    """
                )
            )
            conn.execute(text("REVOKE ALL ON SCHEMA p3_restricted FROM PUBLIC, p3_reader"))
            conn.execute(text("GRANT USAGE ON SCHEMA p3_sales, p3_analytics TO p3_reader"))
            conn.execute(text("GRANT SELECT ON ALL TABLES IN SCHEMA p3_sales, p3_analytics TO p3_reader"))

    def test_end_to_end_phase3_acceptance_and_secret_protection(self):
        secret_pw = "p3_reader_secret_pw"
        log_handler = _LogCaptureHandler()
        root_logger = logging.getLogger("app")
        root_logger.addHandler(log_handler)

        try:
            # 1. Register connection with least-privilege reader role
            create_resp = self.client.post(
                "/api/connections",
                json={
                    "name": "p3-acceptance-db",
                    "db_type": "postgresql",
                    "host": self.test_url.host or "localhost",
                    "port": self.test_url.port or 5432,
                    "database_name": self.test_url.database,
                    "username": "p3_reader",
                    "password": secret_pw,
                },
            )
            self.assertEqual(create_resp.status_code, 201)
            conn_data = create_resp.json()
            conn_id = conn_data["id"]

            # Verify password never returned in API response
            self.assertNotIn("password", conn_data)
            self.assertNotIn("encrypted_password", conn_data)
            self.assertNotIn(secret_pw, json.dumps(conn_data))

            # 2. Confirm password is encrypted in application DB
            with self.TestingSessionLocal() as session:
                db_conn = session.get(DatabaseConnection, uuid.UUID(conn_id))
                self.assertIsNotNone(db_conn)
                self.assertNotEqual(db_conn.encrypted_password, secret_pw)
                self.assertNotIn(secret_pw, db_conn.encrypted_password)

            # 3. Duplicate name rejected (409)
            dup_resp = self.client.post(
                "/api/connections",
                json={
                    "name": "p3-acceptance-db",
                    "host": "localhost",
                    "port": 5432,
                    "database_name": self.test_url.database,
                    "username": "p3_reader",
                    "password": secret_pw,
                },
            )
            self.assertEqual(dup_resp.status_code, 409)

            # 4. Test connection succeeds
            test_resp = self.client.post(f"/api/connections/{conn_id}/test")
            self.assertEqual(test_resp.status_code, 200)
            test_json = test_resp.json()
            self.assertTrue(test_json["success"])
            self.assertEqual(test_json["status"], "connected")
            self.assertIsNotNone(test_json["server_version"])

            # 5. Refresh schema metadata
            refresh_resp = self.client.post(f"/api/connections/{conn_id}/refresh")
            self.assertEqual(refresh_resp.status_code, 200)
            refresh_json = refresh_resp.json()
            self.assertTrue(refresh_json["changed"])
            self.assertTrue(refresh_json["is_partial"])
            self.assertIn("p3_restricted", refresh_json["inaccessible_schemas"])
            fp1 = refresh_json["schema_fingerprint"]
            self.assertIsNotNone(fp1)

            # 6. List schemas
            schemas_resp = self.client.get(f"/api/connections/{conn_id}/schemas")
            self.assertEqual(schemas_resp.status_code, 200)
            schema_names = {s["schema_name"] for s in schemas_resp.json()}
            self.assertIn("p3_sales", schema_names)
            self.assertIn("p3_analytics", schema_names)
            self.assertIn("p3_restricted", schema_names)

            # 7. List tables & views
            tables_resp = self.client.get(f"/api/connections/{conn_id}/tables", params={"schema_name": "p3_analytics"})
            self.assertEqual(tables_resp.status_code, 200)
            analytics_map = {t["table_name"]: t for t in tables_resp.json()}
            self.assertEqual(analytics_map["events"]["table_type"], "table")
            self.assertEqual(analytics_map["customer_items_view"]["table_type"], "view")

            # 8. Inspect table detail (columns, types, composite PK, FK, indexes, comments)
            oi_resp = self.client.get(
                f"/api/connections/{conn_id}/tables/order_items",
                params={"schema_name": "p3_sales"},
            )
            self.assertEqual(oi_resp.status_code, 200)
            oi_json = oi_resp.json()
            self.assertEqual(oi_json["primary_key_columns"], ["order_id", "line_no"])
            self.assertEqual(len(oi_json["outgoing_relationships"]), 1)
            self.assertEqual(oi_json["outgoing_relationships"][0]["target_table"], "customers")

            # Inspect composite FK table via API
            notes_resp = self.client.get(
                f"/api/connections/{conn_id}/tables/order_notes",
                params={"schema_name": "p3_sales"},
            )
            self.assertEqual(notes_resp.status_code, 200)
            notes_rels = notes_resp.json()["outgoing_relationships"]
            self.assertEqual(len(notes_rels), 1)
            self.assertEqual(notes_rels[0]["constraint_name"], "fk_order_notes_composite")
            self.assertEqual(notes_rels[0]["source_columns"], ["order_ref", "line_ref"])
            self.assertEqual(notes_rels[0]["target_table"], "order_items")
            self.assertEqual(notes_rels[0]["target_columns"], ["order_id", "line_no"])

            cust_resp = self.client.get(
                f"/api/connections/{conn_id}/tables/customers",
                params={"schema_name": "p3_sales"},
            )
            self.assertEqual(cust_resp.status_code, 200)
            cust_json = cust_resp.json()
            self.assertEqual(cust_json["description"], "Customer directory")
            cust_cols = {c["column_name"]: c for c in cust_json["columns"]}
            self.assertEqual(cust_cols["email"]["description"], "Verified email")
            self.assertEqual(cust_cols["created_at"]["data_type"], "timestamp with time zone")

            # Ambiguous table without schema_name -> 409
            ambig_resp = self.client.get(f"/api/connections/{conn_id}/tables/customers")
            self.assertEqual(ambig_resp.status_code, 409)

            # 9. Mutate external schema -> refresh detects changes and updates fingerprint
            with self.ext_admin_engine.begin() as ext_conn:
                ext_conn.execute(text("CREATE TABLE p3_sales.invoices (id INTEGER PRIMARY KEY)"))
                ext_conn.execute(text("ALTER TABLE p3_sales.customers ADD COLUMN phone TEXT"))
                ext_conn.execute(text("DROP TABLE p3_analytics.customers"))

            refresh_2 = self.client.post(f"/api/connections/{conn_id}/refresh")
            self.assertEqual(refresh_2.status_code, 200)
            r2_json = refresh_2.json()
            self.assertTrue(r2_json["changed"])
            self.assertNotEqual(r2_json["schema_fingerprint"], fp1)
            self.assertIn("p3_sales.invoices", r2_json["diff"]["added_tables"])
            self.assertIn("p3_analytics.customers", r2_json["diff"]["removed_tables"])
            mod_tables = {m["table"]: m for m in r2_json["diff"]["modified_tables"]}
            self.assertIn("p3_sales.customers", mod_tables)
            self.assertEqual(mod_tables["p3_sales.customers"]["added_columns"], ["phone"])

            # 10. Invalid credentials test via PATCH + POST /test
            wrong_pw = "wrong_secret_xyz_999"
            patch_bad = self.client.patch(f"/api/connections/{conn_id}", json={"password": wrong_pw})
            self.assertEqual(patch_bad.status_code, 200)
            self.assertNotIn(wrong_pw, patch_bad.text)

            fail_test = self.client.post(f"/api/connections/{conn_id}/test")
            self.assertEqual(fail_test.status_code, 200)
            self.assertFalse(fail_test.json()["success"])
            self.assertEqual(fail_test.json()["error_category"], "authentication_failed")
            self.assertNotIn(wrong_pw, fail_test.text)

            # Rotate back to valid password
            patch_ok = self.client.patch(f"/api/connections/{conn_id}", json={"password": secret_pw})
            self.assertEqual(patch_ok.status_code, 200)
            ok_test = self.client.post(f"/api/connections/{conn_id}/test")
            self.assertTrue(ok_test.json()["success"])

            # 11. Delete connection -> cleans up DataPilot-owned metadata, preserves external DB
            del_resp = self.client.delete(f"/api/connections/{conn_id}")
            self.assertEqual(del_resp.status_code, 204)
            self.assertEqual(self.client.get(f"/api/connections/{conn_id}").status_code, 404)

            with self.TestingSessionLocal() as session:
                uid = uuid.UUID(conn_id)
                self.assertEqual(
                    session.execute(select(DiscoveredSchema).where(DiscoveredSchema.connection_id == uid)).scalars().all(),
                    [],
                )
                self.assertEqual(
                    session.execute(select(DiscoveredTable).where(DiscoveredTable.connection_id == uid)).scalars().all(),
                    [],
                )
                self.assertEqual(
                    session.execute(select(DiscoveredRelationship).where(DiscoveredRelationship.connection_id == uid)).scalars().all(),
                    [],
                )

            # Verify external table still exists untouched
            with self.ext_admin_engine.connect() as ext_conn:
                exists = ext_conn.execute(text("SELECT to_regclass('p3_sales.customers')")).scalar()
                self.assertIsNotNone(exists)

            # 12. Verify no secrets appeared anywhere in server logs
            all_logs = "\n".join(log_handler.messages)
            self.assertNotIn(secret_pw, all_logs)
            self.assertNotIn(wrong_pw, all_logs)
        finally:
            root_logger.removeHandler(log_handler)

    def test_validation_and_not_found_responses(self):
        # Invalid payload -> 422
        bad_payload = self.client.post(
            "/api/connections",
            json={
                "name": "   ",
                "host": "localhost",
                "port": 0,
                "database_name": "db",
                "username": "u",
                "password": "p",
            },
        )
        self.assertEqual(bad_payload.status_code, 422)

        # Invalid UUID -> 422
        self.assertEqual(self.client.get("/api/connections/not-a-uuid").status_code, 422)

        # Missing UUID -> 404
        missing = uuid.uuid4()
        self.assertEqual(self.client.get(f"/api/connections/{missing}").status_code, 404)
        self.assertEqual(self.client.delete(f"/api/connections/{missing}").status_code, 404)
        self.assertEqual(self.client.post(f"/api/connections/{missing}/test").status_code, 404)
        self.assertEqual(self.client.get(f"/api/connections/{missing}/schemas").status_code, 404)
        self.assertEqual(self.client.get(f"/api/connections/{missing}/tables").status_code, 404)
        self.assertEqual(self.client.post(f"/api/connections/{missing}/refresh").status_code, 404)


if __name__ == "__main__":
    unittest.main()
