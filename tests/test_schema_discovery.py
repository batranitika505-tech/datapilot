import unittest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.services.schema_discovery import discover_postgres_schema

try:
    from tests.fixtures import get_test_database_url
except ImportError:
    from fixtures import get_test_database_url


class TestPostgresSchemaDiscovery(unittest.TestCase):
    """Integration tests for PostgreSQL catalog-based schema discovery against real PostgreSQL."""

    @classmethod
    def setUpClass(cls):
        cls.test_db_url = get_test_database_url()
        cls.admin_engine = create_engine(cls.test_db_url, pool_pre_ping=True)

        with cls.admin_engine.begin() as conn:
            # Clean up any leftover test schemas/roles from prior interrupted runs
            conn.execute(text("DROP SCHEMA IF EXISTS sales_disc CASCADE"))
            conn.execute(text("DROP SCHEMA IF EXISTS analytics_disc CASCADE"))
            conn.execute(text("DROP SCHEMA IF EXISTS restricted_disc CASCADE"))

            conn.execute(text("CREATE SCHEMA sales_disc"))
            conn.execute(text("CREATE SCHEMA analytics_disc"))
            conn.execute(text("CREATE SCHEMA restricted_disc"))

            conn.execute(text("COMMENT ON SCHEMA sales_disc IS 'Sales operational schema'"))

            # Custom enum type
            conn.execute(text("CREATE TYPE sales_disc.order_status AS ENUM ('pending', 'paid', 'cancelled')"))

            # Table 1: customers (diverse PG types, PK, unique index, expression index, comments)
            conn.execute(
                text(
                    """
                    CREATE TABLE sales_disc.customers (
                        id UUID PRIMARY KEY,
                        email VARCHAR(255) NOT NULL,
                        full_name TEXT,
                        is_active BOOLEAN NOT NULL DEFAULT true,
                        credit_limit NUMERIC(12, 2) DEFAULT 0.00,
                        signup_date DATE NOT NULL,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                        tags TEXT[],
                        preferences JSONB
                    )
                    """
                )
            )
            conn.execute(text("CREATE UNIQUE INDEX idx_customers_email_unique ON sales_disc.customers (email)"))
            conn.execute(text("CREATE INDEX idx_customers_lower_email ON sales_disc.customers (LOWER(email))"))
            conn.execute(text("COMMENT ON TABLE sales_disc.customers IS 'Registered customer accounts'"))
            conn.execute(text("COMMENT ON COLUMN sales_disc.customers.email IS 'Primary contact email'"))

            # Table 2: orders (FK to customers with ON DELETE CASCADE, enum, bigint, double precision)
            conn.execute(
                text(
                    """
                    CREATE TABLE sales_disc.orders (
                        order_id BIGINT PRIMARY KEY,
                        customer_id UUID NOT NULL REFERENCES sales_disc.customers(id) ON DELETE CASCADE ON UPDATE NO ACTION,
                        status sales_disc.order_status NOT NULL DEFAULT 'pending',
                        score DOUBLE PRECISION
                    )
                    """
                )
            )

            # Table 3: order_items (composite PK + FK to orders)
            conn.execute(
                text(
                    """
                    CREATE TABLE sales_disc.order_items (
                        order_id BIGINT NOT NULL REFERENCES sales_disc.orders(order_id) ON DELETE CASCADE,
                        line_no INTEGER NOT NULL,
                        sku VARCHAR(64) NOT NULL,
                        quantity INTEGER NOT NULL,
                        PRIMARY KEY (order_id, line_no)
                    )
                    """
                )
            )

            # Composite PK parent + composite FK child (non-alphabetical column order)
            conn.execute(
                text(
                    """
                    CREATE TABLE sales_disc.tenant_orders (
                        tenant_id INTEGER NOT NULL,
                        order_id BIGINT NOT NULL,
                        total_cents INTEGER NOT NULL DEFAULT 0,
                        PRIMARY KEY (tenant_id, order_id)
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE sales_disc.tenant_order_lines (
                        line_id INTEGER PRIMARY KEY,
                        order_ref BIGINT NOT NULL,
                        tenant_ref INTEGER NOT NULL,
                        CONSTRAINT fk_tenant_order_lines_composite
                            FOREIGN KEY (order_ref, tenant_ref)
                            REFERENCES sales_disc.tenant_orders(order_id, tenant_id)
                            ON DELETE CASCADE
                    )
                    """
                )
            )

            # Table 4: audit_events (table without a primary key in second schema)
            conn.execute(
                text(
                    """
                    CREATE TABLE analytics_disc.audit_events (
                        event_time TIMESTAMPTZ NOT NULL,
                        event_type TEXT NOT NULL,
                        payload JSONB
                    )
                    """
                )
            )

            # View
            conn.execute(
                text(
                    """
                    CREATE VIEW analytics_disc.customer_order_summary AS
                    SELECT c.id AS customer_id, COUNT(o.order_id) AS order_count
                    FROM sales_disc.customers c
                    LEFT JOIN sales_disc.orders o ON o.customer_id = c.id
                    GROUP BY c.id
                    """
                )
            )

            # Materialized view
            conn.execute(
                text(
                    """
                    CREATE MATERIALIZED VIEW analytics_disc.daily_totals_mv AS
                    SELECT o.status, COUNT(*) AS total_orders
                    FROM sales_disc.orders o
                    GROUP BY o.status
                    """
                )
            )

            # Restricted schema table
            conn.execute(
                text(
                    """
                    CREATE TABLE restricted_disc.secrets (
                        id INTEGER PRIMARY KEY,
                        secret_note TEXT
                    )
                    """
                )
            )

            # Create a least-privilege role that cannot access restricted_disc
            conn.execute(
                text(
                    """
                    DO $$
                    BEGIN
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'datapilot_disc_reader') THEN
                            CREATE ROLE datapilot_disc_reader LOGIN PASSWORD 'reader_test_pw';
                        END IF;
                    END
                    $$;
                    """
                )
            )
            conn.execute(text("REVOKE ALL ON SCHEMA restricted_disc FROM PUBLIC, datapilot_disc_reader"))
            conn.execute(text("GRANT USAGE ON SCHEMA sales_disc, analytics_disc TO datapilot_disc_reader"))
            conn.execute(text("GRANT SELECT ON ALL TABLES IN SCHEMA sales_disc, analytics_disc TO datapilot_disc_reader"))

        # Create read-only external engine using the least-privilege role
        parsed = make_url(cls.test_db_url)
        reader_url = parsed.set(username="datapilot_disc_reader", password="reader_test_pw")
        cls.reader_engine = create_engine(
            reader_url,
            pool_pre_ping=True,
            connect_args={"options": "-c default_transaction_read_only=on"},
        )

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "reader_engine") and cls.reader_engine is not None:
            cls.reader_engine.dispose()
        if hasattr(cls, "admin_engine") and cls.admin_engine is not None:
            with cls.admin_engine.begin() as conn:
                conn.execute(text("DROP SCHEMA IF EXISTS sales_disc CASCADE"))
                conn.execute(text("DROP SCHEMA IF EXISTS analytics_disc CASCADE"))
                conn.execute(text("DROP SCHEMA IF EXISTS restricted_disc CASCADE"))
                conn.execute(text("REVOKE ALL ON DATABASE " + make_url(cls.test_db_url).database + " FROM datapilot_disc_reader"))
                conn.execute(text("DROP ROLE IF EXISTS datapilot_disc_reader"))
            cls.admin_engine.dispose()

    def test_discovers_schemas_tables_views_types_keys_indexes_comments_and_restrictions(self):
        result = discover_postgres_schema(self.reader_engine)

        self.assertEqual(result.database_name, make_url(self.test_db_url).database)
        # System schemas excluded by default
        schema_names = {s.schema_name for s in result.schemas}
        self.assertNotIn("pg_catalog", schema_names)
        self.assertNotIn("information_schema", schema_names)
        self.assertIn("sales_disc", schema_names)
        self.assertIn("analytics_disc", schema_names)
        self.assertIn("restricted_disc", schema_names)

        # Restricted schema handled gracefully without failing discovery
        self.assertTrue(result.is_partial)
        self.assertIn("restricted_disc", result.inaccessible_schemas)

        schemas_map = {s.schema_name: s for s in result.schemas}
        sales = schemas_map["sales_disc"]
        self.assertTrue(sales.is_accessible)
        self.assertEqual(sales.description, "Sales operational schema")
        self.assertEqual(schemas_map["restricted_disc"].tables, [])

        # Tables, views, materialized views
        sales_tables = {t.table_name: t for t in sales.tables}
        self.assertEqual(sales_tables["customers"].table_type, "table")
        self.assertEqual(sales_tables["customers"].description, "Registered customer accounts")

        analytics_tables = {t.table_name: t for t in schemas_map["analytics_disc"].tables}
        self.assertEqual(analytics_tables["audit_events"].table_type, "table")
        self.assertEqual(analytics_tables["audit_events"].primary_key_columns, [])
        self.assertEqual(analytics_tables["customer_order_summary"].table_type, "view")
        self.assertEqual(analytics_tables["daily_totals_mv"].table_type, "materialized_view")

        # Diverse PostgreSQL column types, nullability, defaults, comments
        cust_cols = {c.column_name: c for c in sales_tables["customers"].columns}
        self.assertEqual(cust_cols["id"].data_type, "uuid")
        self.assertTrue(cust_cols["id"].is_primary_key)
        self.assertFalse(cust_cols["id"].is_nullable)
        self.assertEqual(cust_cols["email"].data_type, "character varying(255)")
        self.assertEqual(cust_cols["email"].description, "Primary contact email")
        self.assertIsNone(cust_cols["full_name"].description)
        self.assertTrue(cust_cols["full_name"].is_nullable)
        self.assertEqual(cust_cols["credit_limit"].data_type, "numeric(12,2)")
        self.assertEqual(cust_cols["created_at"].data_type, "timestamp with time zone")
        self.assertEqual(cust_cols["tags"].data_type, "text[]")
        self.assertEqual(cust_cols["preferences"].data_type, "jsonb")

        order_cols = {c.column_name: c for c in sales_tables["orders"].columns}
        self.assertEqual(order_cols["status"].udt_name, "order_status")
        self.assertTrue(order_cols["customer_id"].is_foreign_key)

        # Composite primary key order
        order_items = sales_tables["order_items"]
        self.assertEqual(order_items.primary_key_columns, ["order_id", "line_no"])

        # Foreign key relationships
        fk_map = {(r.source_table, tuple(r.source_columns)): r for r in result.relationships}
        cust_fk = fk_map[("orders", ("customer_id",))]
        self.assertEqual(cust_fk.target_schema, "sales_disc")
        self.assertEqual(cust_fk.target_table, "customers")
        self.assertEqual(cust_fk.target_columns, ["id"])
        self.assertEqual(cust_fk.on_delete, "CASCADE")
        self.assertEqual(cust_fk.on_update, "NO ACTION")

        # Indexes (unique vs expression)
        idx_map = {ix.index_name: ix for ix in sales_tables["customers"].indexes}
        self.assertTrue(idx_map["idx_customers_email_unique"].is_unique)
        self.assertEqual(
            idx_map["idx_customers_email_unique"].columns_or_expressions,
            [{"type": "column", "name": "email"}],
        )
        expr_idx = idx_map["idx_customers_lower_email"]
        self.assertFalse(expr_idx.is_unique)
        self.assertEqual(expr_idx.columns_or_expressions[0]["type"], "expression")
        self.assertIn("lower", expr_idx.columns_or_expressions[0]["expression"].lower())

    def test_include_system_schemas_flag(self):
        result = discover_postgres_schema(self.reader_engine, include_system_schemas=True)
        schema_names = {s.schema_name for s in result.schemas}
        self.assertIn("pg_catalog", schema_names)
        self.assertIn("information_schema", schema_names)

    def test_composite_foreign_key_exact_column_ordering(self):
        result = discover_postgres_schema(self.reader_engine)
        fk_map = {
            (r.source_schema, r.source_table, r.constraint_name): r
            for r in result.relationships
        }
        comp_fk = fk_map[("sales_disc", "tenant_order_lines", "fk_tenant_order_lines_composite")]
        self.assertEqual(comp_fk.source_columns, ["order_ref", "tenant_ref"])
        self.assertEqual(comp_fk.target_schema, "sales_disc")
        self.assertEqual(comp_fk.target_table, "tenant_orders")
        self.assertEqual(comp_fk.target_columns, ["order_id", "tenant_id"])
        self.assertEqual(comp_fk.on_delete, "CASCADE")

    def test_read_only_enforcement_rejects_writes_and_keeps_connection_usable(self):
        from sqlalchemy.exc import SQLAlchemyError

        # Attempt DDL and DML on the read-only external inspection engine
        with self.assertRaises(SQLAlchemyError):
            with self.reader_engine.begin() as conn:
                conn.execute(text("CREATE TABLE sales_disc.should_not_exist (id INT)"))

        with self.assertRaises(SQLAlchemyError):
            with self.reader_engine.begin() as conn:
                conn.execute(
                    text("INSERT INTO sales_disc.tenant_orders (tenant_id, order_id) VALUES (1, 1)")
                )

        # Verify no data was modified and connection remains usable for permitted reads
        with self.admin_engine.connect() as admin_conn:
            exists = admin_conn.execute(text("SELECT to_regclass('sales_disc.should_not_exist')")).scalar()
            self.assertIsNone(exists)
            row_count = admin_conn.execute(text("SELECT COUNT(*) FROM sales_disc.tenant_orders")).scalar()
            self.assertEqual(row_count, 0)

        result = discover_postgres_schema(self.reader_engine)
        self.assertGreaterEqual(len(result.schemas), 2)


if __name__ == "__main__":
    unittest.main()
