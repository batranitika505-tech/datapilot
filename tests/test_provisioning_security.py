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
    Isolated scratch-database integration tests that execute the actual
    scripts/provision_query_role.sql script with unique test-specific role names,
    verifying:
    - Existing datapilot_query_reader role is never modified
    - Superuser provisioning transfers datapilot_data to a non-superuser owner
    - Unauthorized direct CREATE and inherited role-membership CREATE are blocked
    - Authorized owner ingestion works and future UDFs deny PUBLIC EXECUTE
    - Query-reader restrictions, public schema denial, and NOBYPASSRLS hold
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
        cls.member_role = f"dp_member_{cls.run_id}"
        cls.member_pw = f"member_pw_{cls.run_id}"
        cls.reader_role = f"dp_test_reader_{cls.run_id}"
        cls.reader_pw = f"reader_pw_{cls.run_id}"
        cls.prod_role = "datapilot_query_reader"

        cls._created_scratch_db = False
        cls._created_owner_role = False
        cls._created_unrelated_role = False
        cls._created_member_role = False
        cls._created_test_reader_role = False
        cls._created_dummy_prod_role = False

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

            prod_before = conn.execute(
                text(
                    "SELECT rolsuper, rolbypassrls, rolpassword "
                    "FROM pg_authid WHERE rolname = :r"
                ),
                {"r": cls.prod_role},
            ).mappings().first()
            if prod_before is None:
                conn.execute(
                    text(
                        f"CREATE ROLE {cls.prod_role} WITH LOGIN PASSWORD 'preexisting_dummy_pw' "
                        "SUPERUSER BYPASSRLS"
                    )
                )
                cls._created_dummy_prod_role = True
                prod_before = conn.execute(
                    text(
                        "SELECT rolsuper, rolbypassrls, rolpassword "
                        "FROM pg_authid WHERE rolname = :r"
                    ),
                    {"r": cls.prod_role},
                ).mappings().one()
            cls.prod_snapshot_before = dict(prod_before)

            conn.execute(
                text(
                    f"CREATE ROLE {cls.owner_role} WITH LOGIN PASSWORD '{cls.owner_pw}' "
                    "NOSUPERUSER NOCREATEDB NOCREATEROLE"
                )
            )
            cls._created_owner_role = True

            conn.execute(
                text(
                    f"CREATE ROLE {cls.unrelated_role} WITH LOGIN PASSWORD '{cls.unrelated_pw}' "
                    "NOSUPERUSER NOCREATEDB NOCREATEROLE"
                )
            )
            cls._created_unrelated_role = True

            # Member role with INHERIT granted membership in owner_role BEFORE provisioning
            conn.execute(
                text(
                    f"CREATE ROLE {cls.member_role} WITH LOGIN PASSWORD '{cls.member_pw}' "
                    "INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE"
                )
            )
            cls._created_member_role = True
            conn.execute(text(f"GRANT {cls.owner_role} TO {cls.member_role}"))

            conn.execute(text(f"CREATE DATABASE {cls.scratch_db_name} OWNER {cls.owner_role}"))
            cls._created_scratch_db = True

        cls.scratch_admin_engine = create_engine(cls.scratch_url, pool_pre_ping=True)
        cls.owner_url = cls.scratch_url.set(username=cls.owner_role, password=cls.owner_pw)
        cls.owner_engine = create_engine(cls.owner_url, pool_pre_ping=True)

        with cls.owner_engine.begin() as conn:
            conn.execute(text("CREATE TABLE public.internal_secrets (id INT PRIMARY KEY, secret TEXT)"))
            conn.execute(text("INSERT INTO public.internal_secrets VALUES (1, 'top_secret')"))
            conn.execute(
                text("CREATE FUNCTION public.existing_secdef() RETURNS INT LANGUAGE sql SECURITY DEFINER AS $$ SELECT 99 $$")
            )
            conn.execute(text("CREATE SCHEMA datapilot_data"))
            conn.execute(text(f"GRANT USAGE, CREATE ON SCHEMA datapilot_data TO {cls.unrelated_role}"))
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

        # Execute the ACTUAL provisioning script with the configurable test-specific role name
        script_sql = PROVISION_SCRIPT_PATH.read_text(encoding="utf-8").replace(
            "CHANGE_ME_STRONG_PASSWORD", cls.reader_pw
        )
        raw_conn = cls.scratch_admin_engine.raw_connection()
        try:
            with raw_conn.cursor() as cur:
                cur.execute("SELECT set_config('datapilot.query_reader_role', %s, false)", (cls.reader_role,))
                cur.execute(script_sql)
            raw_conn.commit()
            cls._created_test_reader_role = True
        finally:
            raw_conn.close()

        cls.reader_url = cls.scratch_url.set(username=cls.reader_role, password=cls.reader_pw)
        cls.unrelated_url = cls.scratch_url.set(username=cls.unrelated_role, password=cls.unrelated_pw)
        cls.member_url = cls.scratch_url.set(username=cls.member_role, password=cls.member_pw)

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
                if getattr(cls, "_created_test_reader_role", False):
                    conn.execute(text(f"DROP ROLE IF EXISTS {cls.reader_role}"))
                if getattr(cls, "_created_member_role", False):
                    conn.execute(text(f"DROP ROLE IF EXISTS {cls.member_role}"))
                if getattr(cls, "_created_owner_role", False):
                    conn.execute(text(f"DROP ROLE IF EXISTS {cls.owner_role}"))
                if getattr(cls, "_created_unrelated_role", False):
                    conn.execute(text(f"DROP ROLE IF EXISTS {cls.unrelated_role}"))
                if getattr(cls, "_created_dummy_prod_role", False):
                    conn.execute(text(f"DROP ROLE IF EXISTS {cls.prod_role}"))
            cls.admin_engine.dispose()

    def test_existing_production_role_is_untouched(self):
        with self.admin_engine.connect() as conn:
            prod_after = conn.execute(
                text(
                    "SELECT rolsuper, rolbypassrls, rolpassword "
                    "FROM pg_authid WHERE rolname = :r"
                ),
                {"r": self.prod_role},
            ).mappings().one()
        self.assertEqual(dict(prod_after), self.prod_snapshot_before)

    def test_actual_provisioning_script_enforces_role_isolation_membership_and_ownership(self):
        # 1. Verify test-specific query reader role attributes & non-superuser schema owner
        with self.scratch_admin_engine.connect() as conn:
            attrs = conn.execute(
                text(
                    "SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, "
                    "rolinherit, rolreplication, rolbypassrls "
                    "FROM pg_roles WHERE rolname = :r"
                ),
                {"r": self.reader_role},
            ).mappings().one()
            schema_owner = conn.execute(
                text(
                    "SELECT r.rolname, r.rolsuper FROM pg_namespace n "
                    "JOIN pg_roles r ON r.oid = n.nspowner WHERE n.nspname = 'datapilot_data'"
                )
            ).mappings().one()
        self.assertTrue(attrs["rolcanlogin"])
        self.assertFalse(attrs["rolsuper"])
        self.assertFalse(attrs["rolcreatedb"])
        self.assertFalse(attrs["rolcreaterole"])
        self.assertFalse(attrs["rolinherit"])
        self.assertFalse(attrs["rolreplication"])
        self.assertFalse(attrs["rolbypassrls"])
        self.assertEqual(schema_owner["rolname"], self.owner_role)
        self.assertFalse(schema_owner["rolsuper"])

        # 2. Authorized ingestion path: owner_role creates a managed table & future functions
        with self.owner_engine.begin() as conn:
            conn.execute(text("CREATE TABLE datapilot_data.ingested_orders (id INT PRIMARY KEY, note TEXT)"))
            conn.execute(text("INSERT INTO datapilot_data.ingested_orders VALUES (77, 'ok')"))
            conn.execute(
                text(
                    "CREATE FUNCTION datapilot_data.owner_future_udf(val TEXT) "
                    "RETURNS TEXT LANGUAGE sql AS $$ SELECT val $$"
                )
            )
        with self.scratch_admin_engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE FUNCTION datapilot_data.admin_future_udf(val TEXT) "
                    "RETURNS TEXT LANGUAGE sql AS $$ SELECT val $$"
                )
            )

        reader_engine = create_engine(self.reader_url, pool_pre_ping=True)
        unrelated_engine = create_engine(self.unrelated_url, pool_pre_ping=True)
        member_engine = create_engine(self.member_url, pool_pre_ping=True)
        try:
            # 3. Unauthorized direct access (unrelated_role) AND inherited role-membership access
            #    (member_role with INHERIT) both fail to create tables or functions in datapilot_data
            for eng, label in ((unrelated_engine, "unrelated"), (member_engine, "member")):
                with self.assertRaises(SQLAlchemyError, msg=f"{label} should not create UDF"):
                    with eng.begin() as uconn:
                        uconn.execute(
                            text(
                                f"CREATE FUNCTION datapilot_data.rogue_{label}_udf(val TEXT) "
                                "RETURNS TEXT LANGUAGE sql AS $$ SELECT val $$"
                            )
                        )
                with self.assertRaises(SQLAlchemyError, msg=f"{label} should not create table"):
                    with eng.begin() as uconn:
                        uconn.execute(text(f"CREATE TABLE datapilot_data.rogue_{label}_tbl (id INT)"))

            # 4. Permitted SELECT on existing & ingested managed tables + safe analytical functions
            with reader_engine.connect() as rconn:
                self.assertEqual(
                    rconn.execute(text("SELECT COUNT(*) FROM datapilot_data.orders_p")).scalar(),
                    2,
                )
                self.assertEqual(
                    rconn.execute(text("SELECT note FROM datapilot_data.ingested_orders WHERE id = 77")).scalar(),
                    "ok",
                )
                agg = rconn.execute(
                    text(
                        "SELECT COUNT(*), SUM(amount), AVG(amount), MIN(amount), MAX(amount), "
                        "LOWER(MIN(label)), DATE_TRUNC('day', MAX(created_at)) "
                        "FROM datapilot_data.orders_p"
                    )
                ).one()
                self.assertEqual(agg[0], 2)
                self.assertEqual(
                    rconn.execute(text("SELECT COUNT(*) FROM datapilot_data.rls_docs")).scalar(),
                    1,
                )

            # 5. Denied statements for query reader
            denied_statements = [
                "SELECT * FROM public.internal_secrets",
                "SELECT public.existing_secdef()",
                "SELECT datapilot_data.existing_udf('hello')",
                "SELECT datapilot_data.owner_future_udf('hello')",
                "SELECT datapilot_data.admin_future_udf('hello')",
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
        finally:
            reader_engine.dispose()
            unrelated_engine.dispose()
            member_engine.dispose()

    def test_superuser_provisioning_transfers_schema_to_non_superuser_owner(self):
        su_run_id = uuid.uuid4().hex[:12]
        su_db = f"datapilot_su_prov_{su_run_id}"
        su_reader = f"dp_su_reader_{su_run_id}"
        su_reader_pw = f"su_reader_pw_{su_run_id}"
        created_su_db = False
        created_su_reader = False
        created_default_owner = False

        with self.admin_engine.connect() as conn:
            default_owner_existed = (
                conn.execute(
                    text("SELECT 1 FROM pg_roles WHERE rolname = 'datapilot_data_owner'")
                ).scalar()
                is not None
            )
            conn.execute(text(f"CREATE DATABASE {su_db}"))
            created_su_db = True

        su_url = self.admin_url.set(database=su_db)
        su_engine = create_engine(su_url, pool_pre_ping=True)
        try:
            # Create datapilot_data as superuser BEFORE provisioning
            with su_engine.begin() as conn:
                conn.execute(text("CREATE SCHEMA datapilot_data"))
                conn.execute(text("CREATE TABLE datapilot_data.su_items (id INT PRIMARY KEY)"))
                conn.execute(text("INSERT INTO datapilot_data.su_items VALUES (5)"))

            script_sql = PROVISION_SCRIPT_PATH.read_text(encoding="utf-8").replace(
                "CHANGE_ME_STRONG_PASSWORD", su_reader_pw
            )
            raw_conn = su_engine.raw_connection()
            try:
                with raw_conn.cursor() as cur:
                    cur.execute("SELECT set_config('datapilot.query_reader_role', %s, false)", (su_reader,))
                    cur.execute(script_sql)
                raw_conn.commit()
                created_su_reader = True
                if not default_owner_existed:
                    created_default_owner = True
            finally:
                raw_conn.close()

            with su_engine.connect() as conn:
                owner_row = conn.execute(
                    text(
                        "SELECT r.rolname, r.rolsuper FROM pg_namespace n "
                        "JOIN pg_roles r ON r.oid = n.nspowner WHERE n.nspname = 'datapilot_data'"
                    )
                ).mappings().one()
            self.assertEqual(owner_row["rolname"], "datapilot_data_owner")
            self.assertFalse(owner_row["rolsuper"])
            self.assertNotEqual(owner_row["rolname"], su_reader)

            su_reader_eng = create_engine(su_url.set(username=su_reader, password=su_reader_pw), pool_pre_ping=True)
            try:
                with su_reader_eng.connect() as rconn:
                    self.assertEqual(rconn.execute(text("SELECT id FROM datapilot_data.su_items")).scalar(), 5)
                with self.assertRaises(SQLAlchemyError):
                    with su_reader_eng.begin() as rconn:
                        rconn.execute(text("CREATE TABLE datapilot_data.fail_tbl (id INT)"))
            finally:
                su_reader_eng.dispose()
        finally:
            su_engine.dispose()
            with self.admin_engine.connect() as conn:
                if created_su_db:
                    conn.execute(text(f"DROP DATABASE IF EXISTS {su_db} WITH (FORCE)"))
                if created_su_reader:
                    conn.execute(text(f"DROP ROLE IF EXISTS {su_reader}"))
                if created_default_owner:
                    conn.execute(text("DROP ROLE IF EXISTS datapilot_data_owner"))


if __name__ == "__main__":
    unittest.main()
