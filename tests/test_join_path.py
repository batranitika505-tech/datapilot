import unittest
import uuid

from cryptography.fernet import Fernet
from unittest.mock import patch

from app.models.connection import DatabaseConnection
from app.models.schema_metadata import DiscoveredRelationship, DiscoveredSchema, DiscoveredTable
from app.services.crypto import encrypt_secret
from app.services.join_path import discover_join_paths

try:
    from tests.fixtures import DatasetAPITestBase
except ImportError:
    from fixtures import DatasetAPITestBase


class TestJoinPathDiscovery(unittest.TestCase, DatasetAPITestBase):
    """Tests for deterministic bidirectional foreign-key join-path discovery."""

    @classmethod
    def setUpClass(cls):
        cls.init_test_database()

    @classmethod
    def tearDownClass(cls):
        cls.teardown_test_database()

    def setUp(self):
        self.setup_temp_storage_and_db()
        self.fernet_key = Fernet.generate_key().decode("utf-8")
        self.key_patcher = patch("app.services.crypto.settings.DATAPILOT_ENCRYPTION_KEY", self.fernet_key)
        self.key_patcher.start()
        with self.TestingSessionLocal() as db:
            db.query(DatabaseConnection).delete()
            db.commit()

    def tearDown(self):
        with self.TestingSessionLocal() as db:
            db.query(DatabaseConnection).delete()
            db.commit()
        self.key_patcher.stop()
        self.teardown_temp_storage_and_db()

    def _seed_graph(self, db) -> uuid.UUID:
        conn = DatabaseConnection(
            name=f"jp-{uuid.uuid4().hex[:8]}",
            db_type="postgresql",
            host="localhost",
            port=5432,
            database_name="testdb",
            username="u",
            encrypted_password=encrypt_secret("p"),
        )
        db.add(conn)
        db.flush()

        sch = DiscoveredSchema(connection_id=conn.id, schema_name="sales")
        db.add(sch)
        db.flush()

        tables = {}
        for name in ("customers", "orders", "order_items", "products", "regions", "orphan"):
            t = DiscoveredTable(
                connection_id=conn.id,
                schema_id=sch.id,
                schema_name="sales",
                table_name=name,
                table_type="table",
                primary_key_columns=["id"],
            )
            db.add(t)
            db.flush()
            tables[name] = t

        # Cycle: customers -> regions -> customers (via alt edge) + multi-hop orders -> order_items -> products
        # Also composite FK on order_items -> orders
        rels = [
            DiscoveredRelationship(
                connection_id=conn.id,
                source_table_id=tables["orders"].id,
                constraint_name="fk_orders_customer",
                source_schema="sales",
                source_table="orders",
                source_columns=["customer_id"],
                target_schema="sales",
                target_table="customers",
                target_columns=["id"],
            ),
            DiscoveredRelationship(
                connection_id=conn.id,
                source_table_id=tables["order_items"].id,
                constraint_name="fk_items_order_comp",
                source_schema="sales",
                source_table="order_items",
                source_columns=["tenant_id", "order_id"],
                target_schema="sales",
                target_table="orders",
                target_columns=["tenant_id", "id"],
            ),
            DiscoveredRelationship(
                connection_id=conn.id,
                source_table_id=tables["order_items"].id,
                constraint_name="fk_items_product",
                source_schema="sales",
                source_table="order_items",
                source_columns=["product_id"],
                target_schema="sales",
                target_table="products",
                target_columns=["id"],
            ),
            DiscoveredRelationship(
                connection_id=conn.id,
                source_table_id=tables["customers"].id,
                constraint_name="fk_cust_region",
                source_schema="sales",
                source_table="customers",
                source_columns=["region_id"],
                target_schema="sales",
                target_table="regions",
                target_columns=["id"],
            ),
            DiscoveredRelationship(
                connection_id=conn.id,
                source_table_id=tables["regions"].id,
                constraint_name="fk_region_lead",
                source_schema="sales",
                source_table="regions",
                source_columns=["lead_customer_id"],
                target_schema="sales",
                target_table="customers",
                target_columns=["id"],
            ),
        ]
        db.add_all(rels)
        db.commit()
        return conn.id

    def test_direct_multihop_composite_cycles_depth_and_missing(self):
        with self.TestingSessionLocal() as db:
            conn_id = self._seed_graph(db)

            # 1. Direct 1-hop
            direct = discover_join_paths(db, conn_id, "sales.orders", "sales.customers")
            self.assertEqual(len(direct), 1)
            self.assertEqual(direct[0].path_length, 1)
            self.assertEqual(direct[0].relationships[0].source_columns, ["customer_id"])

            # 2. Multi-hop (customers <- orders <- order_items -> products = 3 hops) + composite FK order preserved
            multi = discover_join_paths(db, conn_id, "sales.customers", "sales.products", max_depth=4)
            self.assertEqual(len(multi), 1)
            self.assertEqual(multi[0].path_length, 3)
            self.assertEqual(multi[0].relationships[1].source_columns, ["tenant_id", "id"])
            self.assertEqual(multi[0].relationships[1].target_columns, ["tenant_id", "order_id"])

            # 3. max_depth=2 blocks 3-hop path
            shallow = discover_join_paths(db, conn_id, "sales.customers", "sales.products", max_depth=2)
            self.assertEqual(shallow, [])

            # 4. Cycles do not cause infinite traversal; multiple paths ranked deterministically
            cyc = discover_join_paths(db, conn_id, "sales.customers", "sales.regions", max_depth=3)
            self.assertGreaterEqual(len(cyc), 1)
            self.assertEqual(cyc[0].path_length, 1)

            # 5. Missing relationship
            missing = discover_join_paths(db, conn_id, "sales.customers", "sales.orphan")
            self.assertEqual(missing, [])

            # 6. max_paths caps returned paths deterministically without unbounded enumeration
            capped = discover_join_paths(db, conn_id, "sales.customers", "sales.regions", max_depth=3, max_paths=1)
            self.assertEqual(len(capped), 1)
            self.assertEqual(capped[0].path_length, 1)


if __name__ == "__main__":
    unittest.main()
