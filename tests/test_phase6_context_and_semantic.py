import threading
import unittest
import uuid
from unittest.mock import patch

from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.engine import make_url

from app.config import settings
from app.models.connection import DatabaseConnection
from app.services.connection_manager import connection_manager

try:
    from tests.fixtures import DatasetAPITestBase, get_test_database_url
except ImportError:
    from fixtures import DatasetAPITestBase, get_test_database_url


class TestPhase6ContextAndSemanticIntegration(unittest.TestCase, DatasetAPITestBase):
    """
    Comprehensive real PostgreSQL integration & acceptance tests for Phase 6:
    - Schema context overview, table/column/relationship APIs, ambiguity & bounds
    - Semantic metadata CRUD (descriptions, synonyms, metrics, terms, rules) & provenance
    - 7-question natural-language retrieval & deterministic ranking benchmark
    - Schema refresh reconciliation (stale detection without silent deletion)
    """

    @classmethod
    def setUpClass(cls):
        cls.init_test_database()
        cls.test_url = make_url(get_test_database_url())

        with cls.engine.begin() as conn:
            conn.execute(text("DROP SCHEMA IF EXISTS sales CASCADE"))
            conn.execute(text("DROP SCHEMA IF EXISTS support CASCADE"))
            conn.execute(text("DROP SCHEMA IF EXISTS archive CASCADE"))
            conn.execute(text("CREATE SCHEMA sales"))
            conn.execute(text("CREATE SCHEMA support"))
            conn.execute(text("CREATE SCHEMA archive"))

            conn.execute(
                text(
                    """
                    CREATE TABLE sales.customers (
                        cust_id INTEGER PRIMARY KEY,
                        cust_name TEXT NOT NULL,
                        region_cd VARCHAR(16) NOT NULL,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
                    );
                    COMMENT ON TABLE sales.customers IS 'Master customer directory';
                    COMMENT ON COLUMN sales.customers.region_cd IS 'Regional classification code';
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE archive.customers (
                        cust_id INTEGER PRIMARY KEY,
                        cust_name TEXT NOT NULL
                    );
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE sales.products (
                        product_id INTEGER PRIMARY KEY,
                        product_name TEXT NOT NULL,
                        category TEXT NOT NULL,
                        unit_price NUMERIC(10, 2) NOT NULL
                    );
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE sales.orders (
                        order_id INTEGER PRIMARY KEY,
                        cust_id INTEGER NOT NULL REFERENCES sales.customers(cust_id),
                        order_status VARCHAR(32) NOT NULL,
                        total_amt NUMERIC(12, 2) NOT NULL,
                        order_dt DATE NOT NULL
                    );
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE sales.order_items (
                        order_id INTEGER NOT NULL REFERENCES sales.orders(order_id),
                        product_id INTEGER NOT NULL REFERENCES sales.products(product_id),
                        quantity INTEGER NOT NULL,
                        line_amt NUMERIC(12, 2) NOT NULL,
                        PRIMARY KEY (order_id, product_id)
                    );
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE sales.payments (
                        payment_id INTEGER PRIMARY KEY,
                        order_id INTEGER NOT NULL REFERENCES sales.orders(order_id),
                        payment_method VARCHAR(32) NOT NULL,
                        paid_amt NUMERIC(12, 2) NOT NULL
                    );
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE support.tickets (
                        ticket_id INTEGER PRIMARY KEY,
                        cust_id INTEGER NOT NULL REFERENCES sales.customers(cust_id),
                        ticket_status VARCHAR(32) NOT NULL,
                        subject TEXT NOT NULL
                    );
                    """
                )
            )

    @classmethod
    def tearDownClass(cls):
        connection_manager.dispose_all()
        with cls.engine.begin() as conn:
            conn.execute(text("DROP SCHEMA IF EXISTS sales CASCADE"))
            conn.execute(text("DROP SCHEMA IF EXISTS support CASCADE"))
            conn.execute(text("DROP SCHEMA IF EXISTS archive CASCADE"))
        cls.teardown_test_database()

    def setUp(self):
        self.setup_temp_storage_and_db()
        with self.TestingSessionLocal() as db:
            db.query(DatabaseConnection).delete()
            db.commit()
        self.fernet_key = Fernet.generate_key().decode("utf-8")
        self.key_patcher = patch("app.services.crypto.settings.DATAPILOT_ENCRYPTION_KEY", self.fernet_key)
        self.key_patcher.start()

    def tearDown(self):
        connection_manager.dispose_all()
        with self.TestingSessionLocal() as db:
            db.query(DatabaseConnection).delete()
            db.commit()
        self.key_patcher.stop()
        self.teardown_temp_storage_and_db()

    def _register_and_refresh(self, name: str = "phase6-db") -> str:
        c_resp = self.client.post(
            "/api/connections",
            json={
                "name": name,
                "host": self.test_url.host or "localhost",
                "port": self.test_url.port or 5432,
                "database_name": self.test_url.database,
                "username": self.test_url.username or "postgres",
                "password": self.test_url.password or "",
            },
        )
        self.assertEqual(c_resp.status_code, 201)
        conn_id = c_resp.json()["id"]
        r_resp = self.client.post(f"/api/connections/{conn_id}/refresh")
        self.assertEqual(r_resp.status_code, 200)
        return conn_id

    def test_end_to_end_acceptance_a_through_g(self):
        conn_id = self._register_and_refresh("p6-main")

        # --- Acceptance A: Schema Context Understanding ---
        overview = self.client.get(f"/api/connections/{conn_id}/context").json()
        self.assertEqual(overview["connection_id"], conn_id)
        self.assertIsNotNone(overview["schema_fingerprint"])
        self.assertTrue(any(a["identifier"] == "customers" and a["object_type"] == "table" for a in overview["ambiguities"]))

        tbl = self.client.get(f"/api/connections/{conn_id}/context/tables/sales/customers").json()
        self.assertEqual(tbl["db_comment"], "Master customer directory")
        self.assertEqual(tbl["primary_key_columns"], ["cust_id"])
        self.assertEqual(
            self.client.get(f"/api/connections/{conn_id}/context/tables/sales/missing_tbl").status_code,
            404,
        )

        # --- Acceptance B: Semantic Metadata CRUD, Validation, Provenance & Isolation ---
        # Table description + correction provenance + reject system_inferred overwrite
        t_put1 = self.client.put(
            f"/api/connections/{conn_id}/semantic/tables/sales/orders",
            json={"business_description": "Customer purchase orders", "source": "user_confirmed", "is_confirmed": True},
        )
        self.assertEqual(t_put1.status_code, 200)
        t_put2 = self.client.put(
            f"/api/connections/{conn_id}/semantic/tables/sales/orders",
            json={"business_description": "Confirmed customer purchase orders", "source": "user_confirmed", "is_confirmed": True},
        )
        self.assertEqual(t_put2.status_code, 200)
        self.assertEqual(t_put2.json()["previous_description"], "Customer purchase orders")

        t_inf_reject = self.client.put(
            f"/api/connections/{conn_id}/semantic/tables/sales/orders",
            json={"business_description": "Guessed orders", "source": "system_inferred", "is_confirmed": False},
        )
        self.assertEqual(t_inf_reject.status_code, 400)

        # Column description + classification + unit
        c_put = self.client.put(
            f"/api/connections/{conn_id}/semantic/tables/sales/orders/columns/total_amt",
            json={
                "business_description": "Total order monetary amount in minor units",
                "semantic_classification": "currency",
                "unit_or_format": "paise",
            },
        )
        self.assertEqual(c_put.status_code, 200)

        # Synonyms + duplicate 409 + search
        syn_resp = self.client.post(
            f"/api/connections/{conn_id}/semantic/synonyms",
            json={
                "target_type": "column",
                "schema_name": "sales",
                "table_name": "orders",
                "column_name": "total_amt",
                "synonym": "spent",
            },
        )
        self.assertEqual(syn_resp.status_code, 201)
        dup_syn = self.client.post(
            f"/api/connections/{conn_id}/semantic/synonyms",
            json={
                "target_type": "column",
                "schema_name": "sales",
                "table_name": "orders",
                "column_name": "total_amt",
                "synonym": "  SPENT  ",
            },
        )
        self.assertEqual(dup_syn.status_code, 409)

        # Invalid metric expression (DDL/DML) rejected without execution
        bad_metric = self.client.post(
            f"/api/connections/{conn_id}/semantic/metrics",
            json={
                "name": "evil_metric",
                "description": "bad",
                "expression": "1; DROP TABLE sales.orders",
            },
        )
        self.assertEqual(bad_metric.status_code, 400)

        metric_resp = self.client.post(
            f"/api/connections/{conn_id}/semantic/metrics",
            json={
                "name": "total_revenue",
                "description": "Total monetary value of completed orders",
                "expression": "SUM(sales.orders.total_amt)",
                "referenced_tables": ["sales.orders"],
                "referenced_columns": ["sales.orders.total_amt"],
                "result_data_type": "NUMERIC",
            },
        )
        self.assertEqual(metric_resp.status_code, 201)
        metric_id = metric_resp.json()["id"]

        term_resp = self.client.post(
            f"/api/connections/{conn_id}/semantic/terms",
            json={
                "term": "unresolved ticket",
                "definition": "Support ticket with ticket_status = 'open'",
                "related_tables": ["support.tickets"],
                "related_columns": ["support.tickets.ticket_status"],
            },
        )
        self.assertEqual(term_resp.status_code, 201)

        rule_resp = self.client.post(
            f"/api/connections/{conn_id}/semantic/rules",
            json={
                "name": "exclude_cancelled_orders",
                "rule_type": "exclusion",
                "description": "Exclude order_status = 'cancelled' from revenue calculations",
                "associated_tables": ["sales.orders"],
                "associated_columns": ["sales.orders.order_status"],
            },
        )
        self.assertEqual(rule_resp.status_code, 201)

        # --- Acceptance C: 7-Question Benchmark & Irrelevant Table Exclusion ---
        benchmarks = [
            ("Which customers spent the most last month?", {"sales.orders", "sales.customers"}, "support.tickets"),
            ("Which products generated the highest revenue?", {"sales.products", "sales.order_items", "sales.orders"}, None),
            ("What is the average order value?", {"sales.orders"}, "support.tickets"),
            ("Which regions have the most customers?", {"sales.customers"}, "sales.payments"),
            ("Which customers have unresolved support tickets?", {"support.tickets", "sales.customers"}, "sales.payments"),
            ("Which payment methods are most frequently used?", {"sales.payments"}, "support.tickets"),
            ("Which orders contain products from a particular category?", {"sales.orders", "sales.products", "sales.order_items"}, "support.tickets"),
        ]
        for question, expected_tables, excluded_table in benchmarks:
            r1 = self.client.post(f"/api/connections/{conn_id}/context/retrieve", json={"question": question})
            r2 = self.client.post(f"/api/connections/{conn_id}/context/retrieve", json={"question": question})
            self.assertEqual(r1.status_code, 200)
            d1 = r1.json()
            d2 = r2.json()
            # Deterministic output
            self.assertEqual([t["full_name"] for t in d1["tables"]], [t["full_name"] for t in d2["tables"]])
            self.assertEqual([t["score"] for t in d1["tables"]], [t["score"] for t in d2["tables"]])
            returned_names = {t["full_name"] for t in d1["tables"]}
            self.assertTrue(
                expected_tables.issubset(returned_names),
                msg=f"Question '{question}' expected {expected_tables}, got {returned_names}",
            )
            if excluded_table:
                self.assertNotIn(excluded_table, returned_names, msg=f"Question '{question}' should exclude {excluded_table}")

        # --- Acceptance D: Ambiguity Exposed ---
        ambig = self.client.post(
            f"/api/connections/{conn_id}/context/retrieve",
            json={"question": "List all customers"},
        ).json()
        self.assertTrue(any(a["identifier"] == "customers" and set(a["candidates"]) == {"archive.customers", "sales.customers"} for a in ambig["ambiguities"]))

        # --- Acceptance F: Bounded Context & Truncation ---
        bounded = self.client.post(
            f"/api/connections/{conn_id}/context/retrieve",
            json={"question": "customers orders products payments tickets", "max_tables": 2, "max_columns": 3},
        ).json()
        self.assertLessEqual(len(bounded["tables"]), 2)
        self.assertLessEqual(sum(len(t["columns"]) for t in bounded["tables"]), 3)
        self.assertTrue(bounded["truncated"])

        # --- Acceptance G: Phase 7 Readiness ---
        p7 = self.client.post(
            f"/api/connections/{conn_id}/context/retrieve",
            json={"question": "Which customers spent the most revenue last month?"},
        ).json()
        self.assertIsNotNone(p7["schema_fingerprint"])
        self.assertTrue(len(p7["join_paths"]) >= 1)
        self.assertTrue(any(m["name"] == "total_revenue" for m in p7["metrics"]))
        self.assertTrue(any(r["name"] == "exclude_cancelled_orders" for r in p7["business_rules"]))

        # --- Acceptance E: Schema Refresh Reconciliation ---
        with self.engine.begin() as conn:
            conn.execute(text("ALTER TABLE sales.orders DROP COLUMN total_amt"))
        try:
            ref_resp = self.client.post(f"/api/connections/{conn_id}/refresh")
            self.assertEqual(ref_resp.status_code, 200)

            col_sem = self.client.get(
                f"/api/connections/{conn_id}/semantic/tables/sales/orders/columns/total_amt"
            ).json()
            self.assertTrue(col_sem["is_stale"])
            self.assertIn("no longer present", col_sem["stale_reason"])

            metric_after = self.client.get(f"/api/connections/{conn_id}/semantic/metrics/{metric_id}").json()
            self.assertTrue(metric_after["is_stale"])

            # Table semantic metadata on sales.orders survives unchanged
            tbl_sem = self.client.get(f"/api/connections/{conn_id}/semantic/tables/sales/orders").json()
            self.assertFalse(tbl_sem["is_stale"])
            self.assertEqual(tbl_sem["business_description"], "Confirmed customer purchase orders")
        finally:
            with self.engine.begin() as conn:
                conn.execute(text("ALTER TABLE sales.orders ADD COLUMN total_amt NUMERIC(12, 2) NOT NULL DEFAULT 0"))
            self.client.post(f"/api/connections/{conn_id}/refresh")
            metric_restored = self.client.get(f"/api/connections/{conn_id}/semantic/metrics/{metric_id}").json()
            self.assertFalse(metric_restored["is_stale"])

    def test_cross_connection_isolation_crud_and_byte_budget(self):
        conn1_id = self._register_and_refresh("p6-iso-1")
        conn2_id = self._register_and_refresh("p6-iso-2")

        # Create semantic items on conn1
        m1 = self.client.post(
            f"/api/connections/{conn1_id}/semantic/metrics",
            json={
                "name": "conn1_metric",
                "description": "Metric only on conn1",
                "expression": "COUNT(*)",
                "referenced_tables": ["sales.orders"],
            },
        ).json()
        syn1 = self.client.post(
            f"/api/connections/{conn1_id}/semantic/synonyms",
            json={
                "target_type": "table",
                "schema_name": "sales",
                "table_name": "orders",
                "synonym": "purchases",
            },
        ).json()
        t1 = self.client.post(
            f"/api/connections/{conn1_id}/semantic/terms",
            json={"term": "vip", "definition": "High spend customer"},
        ).json()
        r1 = self.client.post(
            f"/api/connections/{conn1_id}/semantic/rules",
            json={"name": "net_only", "rule_type": "calculation", "description": "Net of tax"},
        ).json()

        # Verify conn2 cannot see or mutate conn1's semantic items
        self.assertEqual(self.client.get(f"/api/connections/{conn2_id}/semantic/metrics").json(), [])
        self.assertEqual(self.client.get(f"/api/connections/{conn2_id}/semantic/synonyms").json(), [])
        self.assertEqual(self.client.get(f"/api/connections/{conn2_id}/semantic/terms").json(), [])
        self.assertEqual(self.client.get(f"/api/connections/{conn2_id}/semantic/rules").json(), [])
        self.assertEqual(self.client.get(f"/api/connections/{conn2_id}/semantic/metrics/{m1['id']}").status_code, 404)
        self.assertEqual(self.client.delete(f"/api/connections/{conn2_id}/semantic/synonyms/{syn1['id']}").status_code, 404)

        # Update & Delete lifecycle on conn1
        self.assertEqual(
            self.client.patch(
                f"/api/connections/{conn1_id}/semantic/synonyms/{syn1['id']}",
                json={"synonym": "orders_alias"},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.patch(
                f"/api/connections/{conn1_id}/semantic/metrics/{m1['id']}",
                json={"description": "Updated metric desc"},
            ).json()["previous_definition"]["description"],
            "Metric only on conn1",
        )
        self.assertEqual(
            self.client.patch(
                f"/api/connections/{conn1_id}/semantic/terms/{t1['id']}",
                json={"definition": "Updated VIP def"},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.patch(
                f"/api/connections/{conn1_id}/semantic/rules/{r1['id']}",
                json={"description": "Updated rule desc"},
            ).status_code,
            200,
        )

        # Byte-budget truncation enforcement
        with patch.object(settings, "CONTEXT_MAX_RESPONSE_BYTES", 4096):
            budget_resp = self.client.post(
                f"/api/connections/{conn1_id}/context/retrieve",
                json={"question": "customers orders products payments tickets"},
            ).json()
            self.assertTrue(budget_resp["truncated"])
            self.assertTrue(any("max_response_bytes" in reason for reason in budget_resp["truncation_reasons"]))

        # Clean DELETEs
        self.assertEqual(self.client.delete(f"/api/connections/{conn1_id}/semantic/synonyms/{syn1['id']}").status_code, 204)
        self.assertEqual(self.client.delete(f"/api/connections/{conn1_id}/semantic/metrics/{m1['id']}").status_code, 204)
        self.assertEqual(self.client.delete(f"/api/connections/{conn1_id}/semantic/terms/{t1['id']}").status_code, 204)
        self.assertEqual(self.client.delete(f"/api/connections/{conn1_id}/semantic/rules/{r1['id']}").status_code, 204)

    def test_audit_regressions_term_metrics_bridge_tables_byte_budget_and_upsert_concurrency(self):
        conn1_id = self._register_and_refresh("p6-audit-1")
        conn2_id = self._register_and_refresh("p6-audit-2")

        m1 = self.client.post(
            f"/api/connections/{conn1_id}/semantic/metrics",
            json={
                "name": "audit_rev",
                "description": "Audit revenue",
                "expression": "SUM(sales.orders.total_amt)",
                "referenced_tables": ["sales.orders"],
                "referenced_columns": ["sales.orders.total_amt"],
            },
        ).json()

        # 1. Term related_metric_ids validation (invalid UUID, missing UUID, cross-connection ID)
        self.assertEqual(
            self.client.post(
                f"/api/connections/{conn1_id}/semantic/terms",
                json={"term": "bad_uuid", "definition": "x", "related_metric_ids": ["not-a-uuid"]},
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                f"/api/connections/{conn1_id}/semantic/terms",
                json={"term": "missing_mid", "definition": "x", "related_metric_ids": [str(uuid.uuid4())]},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                f"/api/connections/{conn2_id}/semantic/terms",
                json={"term": "cross_conn_mid", "definition": "x", "related_metric_ids": [m1["id"]]},
            ).status_code,
            404,
        )
        good_term = self.client.post(
            f"/api/connections/{conn1_id}/semantic/terms",
            json={"term": "valid_mid", "definition": "x", "related_metric_ids": [m1["id"]]},
        )
        self.assertEqual(good_term.status_code, 201)
        self.assertEqual(
            self.client.patch(
                f"/api/connections/{conn1_id}/semantic/terms/{good_term.json()['id']}",
                json={"related_metric_ids": [str(uuid.uuid4())]},
            ).status_code,
            404,
        )

        # 2. Intermediate bridge tables included + preloaded relationships reused (no extra DB queries)
        from app.services import context_retrieval as cr_mod

        orig_discover = cr_mod.discover_join_paths
        discover_calls = []

        def tracked_discover(*args, **kwargs):
            discover_calls.append(kwargs)
            return orig_discover(*args, **kwargs)

        with patch.object(cr_mod, "discover_join_paths", side_effect=tracked_discover):
            bridge_resp = self.client.post(
                f"/api/connections/{conn1_id}/context/retrieve",
                json={"question": "List customers and products", "max_join_depth": 4, "max_tables": 8},
            )
        self.assertEqual(bridge_resp.status_code, 200)
        bridge_data = bridge_resp.json()
        returned_tables = {t["full_name"] for t in bridge_data["tables"]}
        self.assertIn("sales.customers", returned_tables)
        self.assertIn("sales.products", returned_tables)
        self.assertIn("sales.orders", returned_tables)
        self.assertIn("sales.order_items", returned_tables)
        self.assertTrue(len(discover_calls) >= 1)
        self.assertTrue(all(c.get("relationships") is not None and c.get("skip_connection_check") is True for c in discover_calls))

        # 3. Strict CONTEXT_MAX_RESPONSE_BYTES enforcement even for 1 table
        with patch.object(settings, "CONTEXT_MAX_RESPONSE_BYTES", 4096):
            tight_resp = self.client.post(
                f"/api/connections/{conn1_id}/context/retrieve",
                json={"question": "customers orders products payments tickets"},
            )
            self.assertEqual(tight_resp.status_code, 200)
            self.assertLessEqual(len(tight_resp.content), 4096)
            self.assertTrue(tight_resp.json()["truncated"])

        # 4. Concurrent table & column semantic upserts do not raise 500 IntegrityError
        barrier = threading.Barrier(2)
        tbl_statuses: list[int] = []
        col_statuses: list[int] = []

        def worker_tbl(idx: int):
            barrier.wait(timeout=5)
            r = self.client.put(
                f"/api/connections/{conn1_id}/semantic/tables/sales/products",
                json={"business_description": f"Concurrent table desc {idx}"},
            )
            tbl_statuses.append(r.status_code)

        t1 = threading.Thread(target=worker_tbl, args=(1,))
        t2 = threading.Thread(target=worker_tbl, args=(2,))
        t1.start()
        t2.start()
        t1.join(timeout=5)
        t2.join(timeout=5)
        self.assertEqual(tbl_statuses, [200, 200])

        barrier2 = threading.Barrier(2)

        def worker_col(idx: int):
            barrier2.wait(timeout=5)
            r = self.client.put(
                f"/api/connections/{conn1_id}/semantic/tables/sales/products/columns/unit_price",
                json={"business_description": f"Concurrent col desc {idx}"},
            )
            col_statuses.append(r.status_code)

        c1 = threading.Thread(target=worker_col, args=(1,))
        c2 = threading.Thread(target=worker_col, args=(2,))
        c1.start()
        c2.start()
        c1.join(timeout=5)
        c2.join(timeout=5)
        self.assertEqual(col_statuses, [200, 200])


if __name__ == "__main__":
    unittest.main()
