from pathlib import Path
import unittest
import uuid

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

try:
    from tests.fixtures import get_test_database_url
except ImportError:
    from fixtures import get_test_database_url


PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROVISION_SCRIPT_PATH = PROJECT_ROOT / "scripts" / "provision_query_role.sql"


class TestActualProvisioningScriptIsolation(unittest.TestCase):
    """
    Isolated scratch-database integration test that executes the actual
    scripts/provision_query_role.sql script against a non-postgres owner
    and verifies PostgreSQL role attributes, schema/table isolation,
    existing and future UDF restrictions, NOBYPASSRLS, and PUBLIC scope.
    """

    @classmethod
    def setUpClass(cls):
        base_test_url = make_url(get_test_database_url())
        cls.run_id = uuid.uuid4().hex[:12]
        cls.scratch_db_name = f"datapilot_prov_test_{cls.run_id}"
        cls.owner_role = f"dp_prov_owner_{cls.run_id}"
        cls.owner_pw = f"owner_pw_{cls.run_id}"
        cls.unrelated_role = f"dp_unrelated_{cls.run_id}"
        cls.unrelated_pw = f"unrelated_pw_{cls.run_id}"
        cls.reader_role = "datapilot_query_reader"
        cls.reader_pw = f"reader_pw_{cls.run_id}"

        cls._created_scratch_db = False
        cls._created_owner_role = False
        cls._created_unrelated_role = False
        cls._reader_existed_before = False

        if cls.scratch_db_name in ("datapilot", "datapilot_test", "postgres", "template0", "template1"):
            raise RuntimeError(f"Unsafe scratch database name: {cls.scratch_db_name}")

        cls.admin_url = base_test_url.set(database="postgres")
        cls.scratch_url = base_test_url.set(database=cls.scratch_db_name)
        cls.admin_engine = create_engine(cls.admin_url, isolation_level="AUTOCOMMIT")

        with cls.admin_engine.connect() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": cls.scratch_db_name},
            ).scalar()
            if exists is not None:
                raise RuntimeError(f"Scratch database already exists: {cls.scratch_db_name}")

            cls._reader_existed_before = (
                conn.execute(
                    text("SELECT 1 FROM pg_roles WHERE rolname = :r"),
                    {"r": cls.reader_role},
                ).scalar()
                is not None
            )

            conn.execute(
                text(f"CREATE ROLE {cls.owner_role} WITH LOGIN PASSWORD '{cls.owner_pw}' NOSUPERUSER NOCREATEDB NOCREATEROLE")
            )
            cls._created_owner_role = True

            conn.execute(
                text(f"CREATE ROLE {cls.unrelated_role} WITH LOGIN PASSWORD '{cls.unrelated_pw}' NOSUPERUSER NOCREATEDB NOCREATEROLE")
            )
            cls._created_unrelated_role = True

            conn.execute(text(f"CREATE DATABASE {cls.scratch_db_name} OWNER {cls.owner_role}"))
            cls._created_scratch_db = True

        cls.scratch_admin_engine = create_engine(cls.scratch_url, pool_pre_ping=True)
        cls.owner_url = cls.scratch_url.set(username=cls.owner_role, password=cls.owner_pw)
        cls.owner_engine = create_engine(cls.owner_url, pool_pre_ping=True)

        # Prepare schemas, existing tables, RLS table, and existing functions owned by owner_role
        with cls.owner_engine.begin() as conn:
            conn.execute(text("CREATE TABLE public.internal_secrets (id INT PRIMARY KEY, secret TEXT)"))
            conn.execute(text("INSERT INTO public.internal_secrets VALUES (1, 'top_secret')"))
            conn.execute(
                text("CREATE FUNCTION public.existing_secdef() RETURNS INT LANGUAGE sql SECURITY DEFINER AS $$ SELECT 99 $$")
            )
            conn.execute(text("CREATE SCHEMA datapilot_data"))
            conn.execute(
                text(
                    "CREATE TABLE datapilot_data.orders_p ("
                    "id INT PRIMARY KEY, amount NUMERIC(10,2), label TEXT, created_at TIMESTAMPTZ)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO datapilot_data.orders_p VALUES "
                    "(1, 10.50, 'Alpha', '2026-11-18T10:00:00Z'), "
                    "(2, 20.00, 'Beta', '2026-11-19T12:00:00Z')"
                )
            )
            conn.execute(text("CREATE TABLE datapilot_data.rls_docs (id INT PRIMARY KEY, visible BOOLEAN)"))
            conn.execute(text("INSERT INTO datapilot_data.rls_docs VALUES (1, true), (2, false)"))
            conn.execute(text("ALTER TABLE datapilot_data.rls_docs ENABLE ROW LEVEL SECURITY"))
            conn.execute(text("CREATE POLICY only_visible ON datapilot_data.rls_docs FOR SELECT USING (visible)"))
            conn.execute(
                text("CREATE FUNCTION datapilot_data.existing_udf(x TEXT) RETURNS TEXT LANGUAGE sql AS $$ SELECT x $$")
            )

        # Execute the ACTUAL provisioning script as superuser/admin on the scratch DB
        script_sql = PROVISION_SCRIPT_PATH.read_text(encoding="utf-8").replace(
            "CHANGE_ME_STRONG_PASSWORD", cls.reader_pw
        )
        raw_conn = cls.scratch_admin_engine.raw_connection()
        try:
            with raw_conn.cursor() as cur:
                cur.execute(script_sql)
            raw_conn.commit()
        finally:
            raw_conn.close()

        # Ensure reader password is set to cls.reader_pw even if datapilot_query_reader already existed
        with cls.scratch_admin_engine.begin() as conn:
            conn.execute(text(f"ALTER ROLE {cls.reader_role} WITH PASSWORD '{cls.reader_pw}'"))

        cls.reader_url = cls.scratch_url.set(username=cls.reader_role, password=cls.reader_pw)
        cls.unrelated_url = cls.scratch_url.set(username=cls.unrelated_role, password=cls.unrelated_pw)

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "owner_engine") and cls.owner_engine is not None:
            cls.owner_engine.dispose()
        if hasattr(cls, "scratch_admin_engine") and cls.scratch_admin_engine is not None:
            cls.scratch_admin_engine.dispose()
        if hasattr(cls, "admin_engine") and cls.admin_engine is not None:
            with cls.admin_engine.connect() as conn:
                if getattr(cls, "_created_scratch_db", False):
                    conn.execute(text(f"DROP DATABASE IF EXISTS {cls.scratch_db_name} WITH (FORCE)"))
                if getattr(cls, "_created_owner_role", False):
                    conn.execute(text(f"DROP ROLE IF EXISTS {cls.owner_role}"))
                if getattr(cls, "_created_unrelated_role", False):
                    conn.execute(text(f"DROP ROLE IF EXISTS {cls.unrelated_role}"))
                if not getattr(cls, "_reader_existed_before", True):
                    conn.execute(text(f"DROP ROLE IF EXISTS {cls.reader_role}"))
            cls.admin_engine.dispose()

    def test_actual_provisioning_script_enforces_role_isolation_and_future_udf_denial(self):
        # 1. Verify role attributes in pg_roles
        with self.scratch_admin_engine.connect() as conn:
            attrs = conn.execute(
                text(
                    "SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, "
                    "rolinherit, rolreplication, rolbypassrls "
                    "FROM pg_roles WHERE rolname = :r"
                ),
                {"r": self.reader_role},
            ).mappings().one()
        self.assertTrue(attrs["rolcanlogin"])
        self.assertFalse(attrs["rolsuper"])
        self.assertFalse(attrs["rolcreatedb"])
        self.assertFalse(attrs["rolcreaterole"])
        self.assertFalse(attrs["rolinherit"])
        self.assertFalse(attrs["rolreplication"])
        self.assertFalse(attrs["rolbypassrls"])

        # 2. Create a NEW table and a NEW ordinary UDF by the actual owner AFTER provisioning
        with self.owner_engine.begin() as conn:
            conn.execute(text("CREATE TABLE datapilot_data.future_orders (id INT PRIMARY KEY)"))
            conn.execute(text("INSERT INTO datapilot_data.future_orders VALUES (77)"))
            conn.execute(
                text(
                    "CREATE FUNCTION datapilot_data.future_udf(val TEXT) "
                    "RETURNS TEXT LANGUAGE sql AS $$ SELECT val $$"
                )
            )

        reader_engine = create_engine(self.reader_url, pool_pre_ping=True)
        unrelated_engine = create_engine(self.unrelated_url, pool_pre_ping=True)
        try:
            with reader_engine.connect() as rconn:
                # Permitted: SELECT on existing & future managed tables + safe built-in analytical functions
                self.assertEqual(
                    rconn.execute(text("SELECT COUNT(*) FROM datapilot_data.orders_p")).scalar(),
                    2,
                )
                self.assertEqual(
                    rconn.execute(text("SELECT id FROM datapilot_data.future_orders")).scalar(),
                    77,
                )
                agg = rconn.execute(
                    text(
                        "SELECT COUNT(*), SUM(amount), AVG(amount), MIN(amount), MAX(amount), "
                        "LOWER(MIN(label)), DATE_TRUNC('day', MAX(created_at)) "
                        "FROM datapilot_data.orders_p"
                    )
                ).one()
                self.assertEqual(agg[0], 2)

                # NOBYPASSRLS: only visible=true row is returned and row_security=off is blocked
                self.assertEqual(
                    rconn.execute(text("SELECT COUNT(*) FROM datapilot_data.rls_docs")).scalar(),
                    1,
                )

            # Denied statements: public schema, existing UDFs, future UDFs, DML, DDL, RLS bypass
            denied_statements = [
                "SELECT * FROM public.internal_secrets",
                "SELECT public.existing_secdef()",
                "SELECT datapilot_data.existing_udf('hello')",
                "SELECT datapilot_data.future_udf('hello')",
                "INSERT INTO datapilot_data.orders_p (id, amount) VALUES (99, 1.00)",
                "UPDATE datapilot_data.orders_p SET amount = 0 WHERE id = 1",
                "DELETE FROM datapilot_data.orders_p WHERE id = 1",
                "CREATE TABLE datapilot_data.hack (id INT)",
                "CREATE TABLE public.hack (id INT)",
                "SET LOCAL row_security = off; SELECT COUNT(*) FROM datapilot_data.rls_docs",
            ]
            for stmt in denied_statements:
                with self.assertRaises(SQLAlchemyError, msg=f"Provisioned role should be denied: {stmt}"):
                    with reader_engine.connect() as rconn:
                        rconn.execute(text(stmt))

            # 3. Verify documented PUBLIC impact on unrelated non-owner role
            with self.assertRaises(SQLAlchemyError):
                with unrelated_engine.connect() as uconn:
                    uconn.execute(text("SELECT * FROM public.internal_secrets"))
        finally:
            reader_engine.dispose()
            unrelated_engine.dispose()


if __name__ == "__main__":
    unittest.main()
