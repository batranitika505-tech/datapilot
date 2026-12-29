from pathlib import Path
import tempfile
import unittest
import uuid

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.dataset import Dataset
from app.models.dataset_import import DatasetImport
from app.schemas.dataset_import import ColumnOverride
from app.services.ingestion import IngestionExecutionError, execute_dataset_import

try:
    from tests.fixtures import get_test_database_url
except ImportError:
    from fixtures import get_test_database_url


PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROVISION_SCRIPT_PATH = PROJECT_ROOT / "scripts" / "provision_query_role.sql"


class TestActualProvisioningScriptIsolation(unittest.TestCase):
    """
    Isolated scratch-database integration tests verifying:
    - Configurable role names (query_reader, managed_schema_owner, managed_schema_ingestion_role)
      never mutate existing cluster-wide roles (datapilot_query_reader / datapilot_data_owner)
    - Single controlled NOLOGIN non-superuser managed-schema owner
    - Non-superuser ingestion LOGIN role with INHERIT FALSE, SET TRUE, ADMIN FALSE
    - Actual CSV ingestion service (import_dataset) running as the non-superuser ingestion login
      via SET LOCAL ROLE + RESET ROLE / rollback restoration
    - Unauthorized direct CREATE and inherited role-membership CREATE prevention
    - Query-reader restrictions, future UDF PUBLIC EXECUTE denial, and NOBYPASSRLS
    """

    @classmethod
    def setUpClass(cls):
        base_test_url = make_url(get_test_database_url())
        cls.run_id = uuid.uuid4().hex[:12]
        cls.scratch_db_name = f"datapilot_prov_test_{cls.run_id}"
        cls.managed_owner_role = f"dp_managed_owner_{cls.run_id}"
        cls.ingestion_role = f"dp_ingest_{cls.run_id}"
        cls.ingestion_pw = f"ingest_pw_{cls.run_id}"
        cls.unrelated_role = f"dp_unrelated_{cls.run_id}"
        cls.unrelated_pw = f"unrelated_pw_{cls.run_id}"
        cls.member_role = f"dp_member_{cls.run_id}"
        cls.member_pw = f"member_pw_{cls.run_id}"
        cls.reader_role = f"dp_test_reader_{cls.run_id}"
        cls.reader_pw = f"reader_pw_{cls.run_id}"
        cls.prod_reader_role = "datapilot_query_reader"
        cls.prod_owner_role = "datapilot_data_owner"

        cls._created_scratch_db = False
        cls._created_managed_owner_role = False
        cls._created_ingestion_role = False
        cls._created_unrelated_role = False
        cls._created_member_role = False
        cls._created_test_reader_role = False
        cls._created_dummy_prod_reader = False
        cls._created_dummy_prod_owner = False

        if cls.scratch_db_name in ("datapilot", "datapilot_test", "postgres", "template0", "template1"):
            raise RuntimeError(f"Unsafe scratch database name: {cls.scratch_db_name}")

        cls.admin_url = base_test_url.set(database="postgres")
        cls.scratch_url = base_test_url.set(database=cls.scratch_db_name)
        cls.admin_engine = create_engine(cls.admin_url, isolation_level="AUTOCOMMIT")

        try:
            with cls.admin_engine.connect() as conn:
                exists = conn.execute(
                    text("SELECT 1 FROM pg_database WHERE datname = :name"),
                    {"name": cls.scratch_db_name},
                ).scalar()
                if exists is not None:
                    raise RuntimeError(f"Scratch database already exists: {cls.scratch_db_name}")

                # Snapshot existing cluster-wide roles (or create temporary dummy ones to prove untouched)
                prod_reader = conn.execute(
                    text("SELECT rolsuper, rolbypassrls, rolpassword FROM pg_authid WHERE rolname = :r"),
                    {"r": cls.prod_reader_role},
                ).mappings().first()
                if prod_reader is None:
                    conn.execute(
                        text(
                            f"CREATE ROLE {cls.prod_reader_role} WITH LOGIN PASSWORD 'preexisting_dummy_pw' "
                            "SUPERUSER BYPASSRLS"
                        )
                    )
                    cls._created_dummy_prod_reader = True
                    prod_reader = conn.execute(
                        text("SELECT rolsuper, rolbypassrls, rolpassword FROM pg_authid WHERE rolname = :r"),
                        {"r": cls.prod_reader_role},
                    ).mappings().one()
                cls.prod_reader_snapshot = dict(prod_reader)

                prod_owner = conn.execute(
                    text("SELECT rolcanlogin, rolsuper, rolpassword FROM pg_authid WHERE rolname = :r"),
                    {"r": cls.prod_owner_role},
                ).mappings().first()
                if prod_owner is None:
                    conn.execute(
                        text(
                            f"CREATE ROLE {cls.prod_owner_role} WITH NOLOGIN NOSUPERUSER"
                        )
                    )
                    cls._created_dummy_prod_owner = True
                    prod_owner = conn.execute(
                        text("SELECT rolcanlogin, rolsuper, rolpassword FROM pg_authid WHERE rolname = :r"),
                        {"r": cls.prod_owner_role},
                    ).mappings().one()
                cls.prod_owner_snapshot = dict(prod_owner)

                # Create unique non-superuser managed owner (NOLOGIN), ingestion login, unrelated, and member roles
                conn.execute(
                    text(
                        f"CREATE ROLE {cls.managed_owner_role} WITH NOLOGIN "
                        "NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS"
                    )
                )
                cls._created_managed_owner_role = True

                conn.execute(
                    text(
                        f"CREATE ROLE {cls.ingestion_role} WITH LOGIN PASSWORD '{cls.ingestion_pw}' "
                        "NOSUPERUSER NOCREATEDB NOCREATEROLE"
                    )
                )
                cls._created_ingestion_role = True

                conn.execute(
                    text(
                        f"CREATE ROLE {cls.unrelated_role} WITH LOGIN PASSWORD '{cls.unrelated_pw}' "
                        "NOSUPERUSER NOCREATEDB NOCREATEROLE"
                    )
                )
                cls._created_unrelated_role = True

                # Member role with INHERIT granted membership in managed_owner BEFORE provisioning
                conn.execute(
                    text(
                        f"CREATE ROLE {cls.member_role} WITH LOGIN PASSWORD '{cls.member_pw}' "
                        "INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE"
                    )
                )
                cls._created_member_role = True
                conn.execute(text(f"GRANT {cls.managed_owner_role} TO {cls.member_role}"))

                conn.execute(text(f"CREATE DATABASE {cls.scratch_db_name}"))
                cls._created_scratch_db = True

            cls.scratch_admin_engine = create_engine(cls.scratch_url, pool_pre_ping=True)

            # Initialize application tables in scratch DB and grant app metadata CRUD to ingestion_role
            with cls.scratch_admin_engine.begin() as conn:
                conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            Base.metadata.create_all(bind=cls.scratch_admin_engine)
            with cls.scratch_admin_engine.begin() as conn:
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
                # Grant ingestion login access to application metadata tables in public
                conn.execute(
                    text(
                        f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.datasets, public.dataset_imports "
                        f"TO {cls.ingestion_role}"
                    )
                )

            # Execute the ACTUAL provisioning script with unique test-specific role names
            script_sql = PROVISION_SCRIPT_PATH.read_text(encoding="utf-8").replace(
                "CHANGE_ME_STRONG_PASSWORD", cls.reader_pw
            )
            raw_conn = cls.scratch_admin_engine.raw_connection()
            try:
                with raw_conn.cursor() as cur:
                    cur.execute("SELECT set_config('datapilot.query_reader_role', %s, false)", (cls.reader_role,))
                    cur.execute("SELECT set_config('datapilot.managed_schema_owner', %s, false)", (cls.managed_owner_role,))
                    cur.execute("SELECT set_config('datapilot.managed_schema_ingestion_role', %s, false)", (cls.ingestion_role,))
                    cur.execute(script_sql)
                raw_conn.commit()
                cls._created_test_reader_role = True
            finally:
                raw_conn.close()

            cls.reader_url = cls.scratch_url.set(username=cls.reader_role, password=cls.reader_pw)
            cls.ingestion_url = cls.scratch_url.set(username=cls.ingestion_role, password=cls.ingestion_pw)
            cls.unrelated_url = cls.scratch_url.set(username=cls.unrelated_role, password=cls.unrelated_pw)
            cls.member_url = cls.scratch_url.set(username=cls.member_role, password=cls.member_pw)
        except Exception:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls):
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
                if getattr(cls, "_created_ingestion_role", False):
                    conn.execute(text(f"DROP ROLE IF EXISTS {cls.ingestion_role}"))
                if getattr(cls, "_created_managed_owner_role", False):
                    conn.execute(text(f"DROP ROLE IF EXISTS {cls.managed_owner_role}"))
                if getattr(cls, "_created_unrelated_role", False):
                    conn.execute(text(f"DROP ROLE IF EXISTS {cls.unrelated_role}"))
                if getattr(cls, "_created_dummy_prod_reader", False):
                    conn.execute(text(f"DROP ROLE IF EXISTS {cls.prod_reader_role}"))
                if getattr(cls, "_created_dummy_prod_owner", False):
                    conn.execute(text(f"DROP ROLE IF EXISTS {cls.prod_owner_role}"))
            cls.admin_engine.dispose()

    def test_existing_production_roles_are_untouched(self):
        with self.admin_engine.connect() as conn:
            prod_reader_after = conn.execute(
                text("SELECT rolsuper, rolbypassrls, rolpassword FROM pg_authid WHERE rolname = :r"),
                {"r": self.prod_reader_role},
            ).mappings().one()
            prod_owner_after = conn.execute(
                text("SELECT rolcanlogin, rolsuper, rolpassword FROM pg_authid WHERE rolname = :r"),
                {"r": self.prod_owner_role},
            ).mappings().one()
        self.assertEqual(dict(prod_reader_after), self.prod_reader_snapshot)
        self.assertEqual(dict(prod_owner_after), self.prod_owner_snapshot)

    def test_non_superuser_provisioning_controlled_set_role_and_actual_csv_ingestion(self):
        # A. Verify role attributes and schema ownership
        with self.scratch_admin_engine.connect() as conn:
            reader_attrs = conn.execute(
                text(
                    "SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, "
                    "rolinherit, rolreplication, rolbypassrls "
                    "FROM pg_roles WHERE rolname = :r"
                ),
                {"r": self.reader_role},
            ).mappings().one()
            owner_attrs = conn.execute(
                text("SELECT rolcanlogin, rolsuper FROM pg_roles WHERE rolname = :r"),
                {"r": self.managed_owner_role},
            ).mappings().one()
            ingest_attrs = conn.execute(
                text("SELECT rolcanlogin, rolsuper FROM pg_roles WHERE rolname = :r"),
                {"r": self.ingestion_role},
            ).mappings().one()
            schema_owner = conn.execute(
                text(
                    "SELECT r.rolname, r.rolsuper FROM pg_namespace n "
                    "JOIN pg_roles r ON r.oid = n.nspowner WHERE n.nspname = 'datapilot_data'"
                )
            ).mappings().one()

        self.assertTrue(reader_attrs["rolcanlogin"])
        self.assertFalse(reader_attrs["rolsuper"])
        self.assertFalse(reader_attrs["rolcreatedb"])
        self.assertFalse(reader_attrs["rolcreaterole"])
        self.assertFalse(reader_attrs["rolinherit"])
        self.assertFalse(reader_attrs["rolreplication"])
        self.assertFalse(reader_attrs["rolbypassrls"])

        self.assertFalse(owner_attrs["rolcanlogin"])
        self.assertFalse(owner_attrs["rolsuper"])
        self.assertTrue(ingest_attrs["rolcanlogin"])
        self.assertFalse(ingest_attrs["rolsuper"])
        self.assertEqual(schema_owner["rolname"], self.managed_owner_role)
        self.assertFalse(schema_owner["rolsuper"])

        ingestion_engine = create_engine(self.ingestion_url, pool_pre_ping=True)
        reader_engine = create_engine(self.reader_url, pool_pre_ping=True)
        unrelated_engine = create_engine(self.unrelated_url, pool_pre_ping=True)
        member_engine = create_engine(self.member_url, pool_pre_ping=True)
        try:
            # B. Controlled role switching as non-superuser ingestion login
            with self.assertRaises(SQLAlchemyError):
                with ingestion_engine.begin() as iconn:
                    iconn.execute(text("CREATE TABLE datapilot_data.direct_denied (id INT)"))

            with self.assertRaises(SQLAlchemyError):
                with ingestion_engine.begin() as iconn:
                    iconn.execute(text("SET LOCAL ROLE postgres"))

            with ingestion_engine.begin() as iconn:
                iconn.execute(text(f"SET LOCAL ROLE {self.managed_owner_role}"))
                eff_user = iconn.execute(text("SELECT current_user")).scalar()
                self.assertEqual(eff_user, self.managed_owner_role)
                iconn.execute(
                    text(
                        "CREATE FUNCTION datapilot_data.owner_future_udf(val TEXT) "
                        "RETURNS TEXT LANGUAGE sql AS $$ SELECT val $$"
                    )
                )

            # Create a second schema owned by managed_owner_role with USAGE granted to unrelated_role
            # to prove global ALTER DEFAULT PRIVILEGES blocks PUBLIC EXECUTE across all schemas.
            with self.scratch_admin_engine.begin() as aconn:
                aconn.execute(text(f"CREATE SCHEMA other_schema AUTHORIZATION {self.managed_owner_role}"))
                aconn.execute(text(f"GRANT USAGE ON SCHEMA other_schema TO {self.unrelated_role}"))
            with ingestion_engine.begin() as iconn:
                iconn.execute(text(f"SET LOCAL ROLE {self.managed_owner_role}"))
                iconn.execute(
                    text(
                        "CREATE FUNCTION other_schema.cross_schema_udf(val TEXT) "
                        "RETURNS TEXT LANGUAGE sql AS $$ SELECT val $$"
                    )
                )

            # Verify pg_proc.proacl excludes PUBLIC (grantee = 0) and has_function_privilege is False for unrelated_role
            with self.scratch_admin_engine.connect() as aconn:
                for fq_fn in ("datapilot_data.owner_future_udf(text)", "other_schema.cross_schema_udf(text)"):
                    acl = aconn.execute(
                        text("SELECT proacl::text FROM pg_proc WHERE oid = to_regprocedure(:fn)"),
                        {"fn": fq_fn},
                    ).scalar()
                    self.assertIsNotNone(acl, msg=f"Expected explicit non-default ACL on {fq_fn}")
                    public_grants = aconn.execute(
                        text(
                            "SELECT COUNT(*) FROM pg_proc p, LATERAL aclexplode(p.proacl) a "
                            "WHERE p.oid = to_regprocedure(:fn) AND a.grantee = 0"
                        ),
                        {"fn": fq_fn},
                    ).scalar()
                    self.assertEqual(public_grants, 0, msg=f"PUBLIC EXECUTE must be revoked on {fq_fn}: {acl}")
                    can_exec = aconn.execute(
                        text("SELECT has_function_privilege(:u, :fn, 'EXECUTE')"),
                        {"u": self.unrelated_role, "fn": fq_fn},
                    ).scalar()
                    self.assertFalse(can_exec, msg=f"Unrelated role must not execute {fq_fn}")

            with self.assertRaises(SQLAlchemyError):
                with unrelated_engine.connect() as uconn:
                    uconn.execute(text("SELECT other_schema.cross_schema_udf('blocked')"))

            # C. Actual CSV ingestion service (import_dataset) running as non-superuser ingestion login
            with tempfile.TemporaryDirectory() as tmpdir:
                csv_path = Path(tmpdir) / "sales_ingest.csv"
                csv_path.write_text("id,item,qty\n1,Widget,10\n2,Gadget,25\n", encoding="utf-8")

                IngestSession = sessionmaker(bind=ingestion_engine, autocommit=False, autoflush=False)
                with IngestSession() as ing_db:
                    ds = Dataset(
                        filename="sales_ingest.csv",
                        storage_path=str(csv_path),
                        total_rows=2,
                        total_columns=3,
                        columns=["id", "item", "qty"],
                        profile={"columns": {}},
                    )
                    ing_db.add(ds)
                    ing_db.commit()
                    ing_db.refresh(ds)

                    imp = execute_dataset_import(
                        ing_db,
                        ds.id,
                        table_name="sales_non_super",
                        project_root=Path(tmpdir),
                    )
                    self.assertEqual(imp.status, "succeeded")
                    self.assertEqual(imp.destination_schema, "datapilot_data")
                    self.assertEqual(imp.destination_table, "sales_non_super")
                    self.assertEqual(imp.imported_row_count, 2)
                    # Connection role context must be restored to ingestion_role after import
                    self.assertEqual(ing_db.execute(text("SELECT current_user")).scalar(), self.ingestion_role)

                    # Verify table ownership is the NOLOGIN managed_owner_role, not ingestion_role
                    tbl_owner = ing_db.execute(
                        text(
                            "SELECT tableowner FROM pg_tables "
                            "WHERE schemaname = 'datapilot_data' AND tablename = 'sales_non_super'"
                        )
                    ).scalar()
                    self.assertEqual(tbl_owner, self.managed_owner_role)

                    # Failing ingestion (invalid override) rolls back cleanly and restores role context
                    with self.assertRaises(IngestionExecutionError):
                        execute_dataset_import(
                            ing_db,
                            ds.id,
                            table_name="sales_fail_tbl",
                            column_overrides=[ColumnOverride(original_name="item", data_type="INTEGER")],
                            project_root=Path(tmpdir),
                        )
                    self.assertEqual(ing_db.execute(text("SELECT current_user")).scalar(), self.ingestion_role)
                    fail_tbl_exists = ing_db.execute(
                        text(
                            "SELECT 1 FROM pg_tables "
                            "WHERE schemaname = 'datapilot_data' AND tablename = 'sales_fail_tbl'"
                        )
                    ).scalar()
                    self.assertIsNone(fail_tbl_exists)
                    failed_rec = (
                        ing_db.query(DatasetImport)
                        .filter(DatasetImport.dataset_id == ds.id, DatasetImport.status == "failed")
                        .one()
                    )
                    self.assertEqual(failed_rec.destination_table, "sales_fail_tbl")

            # D. Unauthorized roles (unrelated and INHERIT member) cannot create or SET ROLE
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
                with self.assertRaises(SQLAlchemyError, msg=f"{label} should not SET ROLE"):
                    with eng.begin() as uconn:
                        uconn.execute(text(f"SET LOCAL ROLE {self.managed_owner_role}"))

            # E. Query-reader SELECT on existing & ingested tables + future UDF/public/RLS denial
            with reader_engine.connect() as rconn:
                self.assertEqual(
                    rconn.execute(text("SELECT COUNT(*) FROM datapilot_data.orders_p")).scalar(),
                    2,
                )
                self.assertEqual(
                    rconn.execute(text("SELECT qty FROM datapilot_data.sales_non_super WHERE id = 2")).scalar(),
                    25,
                )
                self.assertEqual(
                    rconn.execute(text("SELECT COUNT(*) FROM datapilot_data.rls_docs")).scalar(),
                    1,
                )

            denied_statements = [
                "SELECT * FROM public.internal_secrets",
                "SELECT public.existing_secdef()",
                "SELECT datapilot_data.existing_udf('hello')",
                "SELECT datapilot_data.owner_future_udf('hello')",
                "INSERT INTO datapilot_data.orders_p (id, amount) VALUES (99, 1.00)",
                "UPDATE datapilot_data.orders_p SET amount = 0 WHERE id = 1",
                "DELETE FROM datapilot_data.orders_p WHERE id = 1",
                "CREATE TABLE datapilot_data.hack (id INT)",
                "CREATE TABLE public.hack (id INT)",
                f"SET LOCAL ROLE {self.managed_owner_role}",
                "SET LOCAL row_security = off; SELECT COUNT(*) FROM datapilot_data.rls_docs",
            ]
            for stmt in denied_statements:
                with self.assertRaises(SQLAlchemyError, msg=f"Query reader should be denied: {stmt}"):
                    with reader_engine.connect() as rconn:
                        rconn.execute(text(stmt))
        finally:
            ingestion_engine.dispose()
            reader_engine.dispose()
            unrelated_engine.dispose()
            member_engine.dispose()

    def test_login_schema_and_db_owners_preserved_and_transferred_to_nologin_owner(self):
        """
        Verify that when existing DB and schema owners have LOGIN, provisioning:
        1. Transfers datapilot_data ownership to the configured unique NOLOGIN fallback owner
        2. Preserves LOGIN on existing DB and schema owner roles
        3. Fails explicitly if managed_schema_owner is configured as a LOGIN role
        4. Never creates, modifies, or drops the fixed production datapilot_data_owner role
        """
        sub_id = uuid.uuid4().hex[:12]
        sub_db = f"datapilot_nologin_test_{sub_id}"
        login_db_owner = f"dp_login_db_{sub_id}"
        login_schema_owner = f"dp_login_sch_{sub_id}"
        sub_reader = f"dp_sub_reader_{sub_id}"
        sub_fallback_owner = f"dp_fallback_owner_{sub_id}"
        sub_pw = f"sub_pw_{sub_id}"

        created_sub_db = False
        created_login_db_owner = False
        created_login_schema_owner = False
        created_sub_reader = False
        created_fallback_owner = False

        try:
            with self.admin_engine.connect() as conn:
                prod_fallback_before = conn.execute(
                    text("SELECT rolcanlogin, rolsuper, rolpassword FROM pg_authid WHERE rolname = 'datapilot_data_owner'")
                ).mappings().first()
                conn.execute(
                    text(
                        f"CREATE ROLE {login_db_owner} WITH LOGIN PASSWORD '{sub_pw}' "
                        "NOSUPERUSER NOCREATEDB NOCREATEROLE"
                    )
                )
                created_login_db_owner = True
                conn.execute(
                    text(
                        f"CREATE ROLE {login_schema_owner} WITH LOGIN PASSWORD '{sub_pw}' "
                        "NOSUPERUSER NOCREATEDB NOCREATEROLE"
                    )
                )
                created_login_schema_owner = True
                conn.execute(text(f"CREATE DATABASE {sub_db} OWNER {login_db_owner}"))
                created_sub_db = True

            sub_admin_eng = create_engine(self.admin_url.set(database=sub_db), pool_pre_ping=True)
            try:
                # Create datapilot_data owned by login_schema_owner (a LOGIN role)
                with sub_admin_eng.begin() as conn:
                    conn.execute(text(f"CREATE SCHEMA datapilot_data AUTHORIZATION {login_schema_owner}"))

                script_sql = PROVISION_SCRIPT_PATH.read_text(encoding="utf-8").replace(
                    "CHANGE_ME_STRONG_PASSWORD", sub_pw
                )

                # 1. Explicit LOGIN managed_schema_owner must fail rather than disabling LOGIN
                raw_conn = sub_admin_eng.raw_connection()
                try:
                    with self.assertRaises(Exception):
                        with raw_conn.cursor() as cur:
                            cur.execute("SELECT set_config('datapilot.query_reader_role', %s, false)", (sub_reader,))
                            cur.execute(
                                "SELECT set_config('datapilot.managed_schema_owner', %s, false)",
                                (login_schema_owner,),
                            )
                            cur.execute(script_sql)
                    raw_conn.rollback()
                finally:
                    raw_conn.close()

                # 2. Fallback path transfers ownership to unique NOLOGIN fallback owner
                #    without disabling LOGIN on login_db_owner or login_schema_owner
                raw_conn = sub_admin_eng.raw_connection()
                try:
                    with raw_conn.cursor() as cur:
                        cur.execute("SELECT set_config('datapilot.query_reader_role', %s, false)", (sub_reader,))
                        cur.execute(
                            "SELECT set_config('datapilot.fallback_managed_schema_owner', %s, false)",
                            (sub_fallback_owner,),
                        )
                        cur.execute(script_sql)
                    raw_conn.commit()
                    created_sub_reader = True
                    created_fallback_owner = True
                finally:
                    raw_conn.close()

                with sub_admin_eng.connect() as conn:
                    final_owner = conn.execute(
                        text(
                            "SELECT r.rolname, r.rolcanlogin, r.rolsuper, r.rolcreatedb, "
                            "r.rolcreaterole, r.rolinherit, r.rolreplication, r.rolbypassrls "
                            "FROM pg_namespace n JOIN pg_roles r ON r.oid = n.nspowner "
                            "WHERE n.nspname = 'datapilot_data'"
                        )
                    ).mappings().one()
                    db_owner_login_after = conn.execute(
                        text("SELECT rolcanlogin FROM pg_roles WHERE rolname = :r"),
                        {"r": login_db_owner},
                    ).scalar()
                    sch_owner_login_after = conn.execute(
                        text("SELECT rolcanlogin FROM pg_roles WHERE rolname = :r"),
                        {"r": login_schema_owner},
                    ).scalar()

                self.assertEqual(final_owner["rolname"], sub_fallback_owner)
                self.assertFalse(final_owner["rolcanlogin"])
                self.assertFalse(final_owner["rolsuper"])
                self.assertFalse(final_owner["rolcreatedb"])
                self.assertFalse(final_owner["rolcreaterole"])
                self.assertFalse(final_owner["rolinherit"])
                self.assertFalse(final_owner["rolreplication"])
                self.assertFalse(final_owner["rolbypassrls"])
                self.assertTrue(db_owner_login_after)
                self.assertTrue(sch_owner_login_after)

                # Production fixed fallback role must remain completely untouched
                with self.admin_engine.connect() as conn:
                    prod_fallback_after = conn.execute(
                        text("SELECT rolcanlogin, rolsuper, rolpassword FROM pg_authid WHERE rolname = 'datapilot_data_owner'")
                    ).mappings().first()
                self.assertEqual(
                    dict(prod_fallback_after) if prod_fallback_after else None,
                    dict(prod_fallback_before) if prod_fallback_before else None,
                )
            finally:
                sub_admin_eng.dispose()
        finally:
            with self.admin_engine.connect() as conn:
                if created_sub_db:
                    conn.execute(text(f"DROP DATABASE IF EXISTS {sub_db} WITH (FORCE)"))
                if created_sub_reader:
                    conn.execute(text(f"DROP ROLE IF EXISTS {sub_reader}"))
                if created_login_schema_owner:
                    conn.execute(text(f"DROP ROLE IF EXISTS {login_schema_owner}"))
                if created_login_db_owner:
                    conn.execute(text(f"DROP ROLE IF EXISTS {login_db_owner}"))
                if created_fallback_owner:
                    conn.execute(text(f"DROP ROLE IF EXISTS {sub_fallback_owner}"))


if __name__ == "__main__":
    unittest.main()
