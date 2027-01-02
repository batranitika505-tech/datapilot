import os
import subprocess
import sys
import unittest
import uuid

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

try:
    from tests.fixtures import get_test_database_url
except ImportError:
    from fixtures import get_test_database_url


class TestPhase4MigrationDowngradeSafety(unittest.TestCase):
    """
    Isolated scratch-database tests verifying that Phase 4/5 Alembic downgrades
    remove their own metadata objects while preserving imported user tables in datapilot_data.
    """

    @classmethod
    def setUpClass(cls):
        base_test_url = make_url(get_test_database_url())
        cls.scratch_db_name = f"datapilot_mig_test_{uuid.uuid4().hex[:12]}"
        cls._created_scratch_db = False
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
                raise RuntimeError(f"Scratch database already exists unexpectedly: {cls.scratch_db_name}")
            conn.execute(text(f"CREATE DATABASE {cls.scratch_db_name}"))
            cls._created_scratch_db = True

        cls.scratch_engine = create_engine(cls.scratch_url, pool_pre_ping=True)

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "scratch_engine") and cls.scratch_engine is not None:
            cls.scratch_engine.dispose()
        if hasattr(cls, "admin_engine") and cls.admin_engine is not None:
            if getattr(cls, "_created_scratch_db", False):
                with cls.admin_engine.connect() as conn:
                    conn.execute(text(f"DROP DATABASE IF EXISTS {cls.scratch_db_name} WITH (FORCE)"))
            cls.admin_engine.dispose()

    def _run_alembic(self, *args: str) -> str:
        env = os.environ.copy()
        env["DATABASE_URL"] = self.scratch_url.render_as_string(hide_password=False)
        env["PYTHONPATH"] = "backend"
        alembic_bin = os.path.join(os.path.dirname(sys.executable), "alembic")
        res = subprocess.run(
            [alembic_bin, *args],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        return res.stdout + res.stderr

    def test_downgrade_preserves_imported_data_and_reupgrade_succeeds(self):
        # 1. Fresh upgrade to head
        self._run_alembic("upgrade", "head")
        insp = inspect(self.scratch_engine)
        self.assertIn("dataset_imports", insp.get_table_names())
        self.assertIn("datapilot_data", insp.get_schema_names())

        # 2. Simulate user-imported table and data inside datapilot_data
        with self.scratch_engine.begin() as conn:
            conn.execute(text("CREATE TABLE datapilot_data.user_orders (id INTEGER, note TEXT)"))
            conn.execute(text("INSERT INTO datapilot_data.user_orders VALUES (1, 'keep_me'), (2, 'safe')"))

        # 3. Downgrade past Phase 5 and Phase 4 to 44aa0e9b2789
        self._run_alembic("downgrade", "44aa0e9b2789")

        insp_after = inspect(self.scratch_engine)
        self.assertNotIn("query_executions", insp_after.get_table_names())
        self.assertNotIn("dataset_imports", insp_after.get_table_names())
        self.assertIn("datapilot_data", insp_after.get_schema_names())
        self.assertIn("user_orders", insp_after.get_table_names(schema="datapilot_data"))

        with self.scratch_engine.connect() as conn:
            rows = conn.execute(text("SELECT id, note FROM datapilot_data.user_orders ORDER BY id")).all()
        self.assertEqual(rows, [(1, "keep_me"), (2, "safe")])

        # 4. Upgrade back to head -> dataset_imports and query_executions recreated, user data intact
        self._run_alembic("upgrade", "head")
        insp_reup = inspect(self.scratch_engine)
        self.assertIn("dataset_imports", insp_reup.get_table_names())
        self.assertIn("query_executions", insp_reup.get_table_names())
        with self.scratch_engine.connect() as conn:
            rows_after = conn.execute(text("SELECT id, note FROM datapilot_data.user_orders ORDER BY id")).all()
        self.assertEqual(rows_after, [(1, "keep_me"), (2, "safe")])

        # 5. When datapilot_data is empty, downgrade to 44aa0e9b2789 drops the empty schema cleanly
        with self.scratch_engine.begin() as conn:
            conn.execute(text("DROP TABLE datapilot_data.user_orders"))
        self._run_alembic("downgrade", "44aa0e9b2789")
        self.assertNotIn("datapilot_data", inspect(self.scratch_engine).get_schema_names())

        # Leave scratch DB at head
        self._run_alembic("upgrade", "head")

    def test_phase5_migration_upgrade_downgrade_and_check(self):
        self._run_alembic("upgrade", "head")
        insp = inspect(self.scratch_engine)
        self.assertIn("query_executions", insp.get_table_names())
        conn_cols = {c["name"] for c in insp.get_columns("database_connections")}
        self.assertIn("execution_username", conn_cols)
        self.assertIn("encrypted_execution_password", conn_cols)

        # Verify alembic check reports no drift at head
        self._run_alembic("check")

        # Create user table in datapilot_data and verify Phase 5 downgrade preserves it
        with self.scratch_engine.begin() as conn:
            conn.execute(text("CREATE TABLE datapilot_data.phase5_keep (id INTEGER)"))
            conn.execute(text("INSERT INTO datapilot_data.phase5_keep VALUES (42)"))

        self._run_alembic("downgrade", "ded6ebb3354e")
        insp_down = inspect(self.scratch_engine)
        self.assertNotIn("query_executions", insp_down.get_table_names())
        conn_cols_down = {c["name"] for c in insp_down.get_columns("database_connections")}
        self.assertNotIn("execution_username", conn_cols_down)
        self.assertNotIn("encrypted_execution_password", conn_cols_down)
        self.assertIn("dataset_imports", insp_down.get_table_names())
        self.assertIn("phase5_keep", insp_down.get_table_names(schema="datapilot_data"))

        # Re-upgrade to head and clean up test table
        self._run_alembic("upgrade", "head")
        with self.scratch_engine.begin() as conn:
            conn.execute(text("DROP TABLE datapilot_data.phase5_keep"))
        self._run_alembic("check")

    def test_phase7_natural_language_queries_migration_upgrade_downgrade_and_check(self):
        self._run_alembic("upgrade", "head")
        insp = inspect(self.scratch_engine)
        self.assertIn("natural_language_queries", insp.get_table_names())
        nl_cols = {c["name"] for c in insp.get_columns("natural_language_queries")}
        self.assertTrue(
            {"id", "connection_id", "question", "status", "generated_sql", "query_execution_id"}.issubset(nl_cols)
        )
        self._run_alembic("check")

        # Downgrade Phase 7 migration b2a5a8399cea -> aa03e3bf9a4c
        self._run_alembic("downgrade", "aa03e3bf9a4c")
        insp_down = inspect(self.scratch_engine)
        self.assertNotIn("natural_language_queries", insp_down.get_table_names())
        self.assertIn("semantic_metrics", insp_down.get_table_names())

        # Re-upgrade to head and verify no drift
        self._run_alembic("upgrade", "head")
        self.assertIn("natural_language_queries", inspect(self.scratch_engine).get_table_names())
        self._run_alembic("check")

    def test_phase8_migration_upgrade_downgrade_and_preserves_phase7_rows(self):
        # 1. Upgrade to Phase 7 head (b2a5a8399cea) and insert pre-existing rows
        self._run_alembic("downgrade", "b2a5a8399cea")
        conn_id = uuid.uuid4()
        qe_id = uuid.uuid4()
        nl_id = uuid.uuid4()
        with self.scratch_engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO database_connections
                    (id, name, db_type, host, port, database_name, username, encrypted_password, status)
                    VALUES (:id, :name, 'postgresql', 'localhost', 5432, 'db', 'u', 'enc', 'untested')
                    """
                ),
                {"id": conn_id, "name": f"mig-p8-{conn_id.hex[:8]}"},
            )
            conn.execute(
                text(
                    """
                    INSERT INTO query_executions
                    (id, connection_id, target_type, sql_text, status, started_at, columns, rows, row_count, truncated, timed_out)
                    VALUES (:id, :cid, 'external', 'SELECT 1', 'completed', now(), '[]', '[]', 0, false, false)
                    """
                ),
                {"id": qe_id, "cid": conn_id},
            )
            conn.execute(
                text(
                    """
                    INSERT INTO natural_language_queries
                    (id, connection_id, question, status, clarification_questions, retry_count, query_execution_id)
                    VALUES (:id, :cid, 'Count rows', 'completed', '[]', 0, :qe_id)
                    """
                ),
                {"id": nl_id, "cid": conn_id, "qe_id": qe_id},
            )

        # 2. Upgrade to Phase 8 head (19d5e7bdd298) -> verify existing rows preserved
        self._run_alembic("upgrade", "head")
        insp = inspect(self.scratch_engine)
        self.assertIn("investigations", insp.get_table_names())
        qe_cols = {c["name"] for c in insp.get_columns("query_executions")}
        self.assertTrue({"investigation_id", "parent_execution_id", "schema_fingerprint", "dataset_provenance_json"}.issubset(qe_cols))
        with self.scratch_engine.connect() as conn:
            src = conn.execute(
                text("SELECT query_source FROM query_executions WHERE id = :id"),
                {"id": qe_id},
            ).scalar_one()
            self.assertEqual(src, "manual")

        # 3. Downgrade back to b2a5a8399cea and re-upgrade to head cleanly
        self._run_alembic("downgrade", "b2a5a8399cea")
        self.assertNotIn("investigations", inspect(self.scratch_engine).get_table_names())
        self._run_alembic("upgrade", "head")
        self._run_alembic("check")

    def test_phase10_pgvector_migration_upgrade_downgrade(self):
        self._run_alembic("upgrade", "head")
        insp = inspect(self.scratch_engine)
        self.assertIn("documents", insp.get_table_names())
        self.assertIn("document_chunks", insp.get_table_names())
        chunk_indexes = {idx["name"] for idx in insp.get_indexes("document_chunks")}
        self.assertIn("ix_document_chunks_embedding_hnsw", chunk_indexes)
        with self.scratch_engine.connect() as conn:
            ext = conn.execute(
                text("SELECT extname FROM pg_extension WHERE extname = 'vector'")
            ).scalar_one_or_none()
            self.assertEqual(ext, "vector")

        # Downgrade Phase 10 -> 19d5e7bdd298 (preserves vector extension)
        self._run_alembic("downgrade", "19d5e7bdd298")
        insp_down = inspect(self.scratch_engine)
        self.assertNotIn("document_chunks", insp_down.get_table_names())
        self.assertNotIn("documents", insp_down.get_table_names())
        self.assertIn("investigations", insp_down.get_table_names())

        self._run_alembic("upgrade", "head")
        self._run_alembic("check")

    def test_phase11_combined_investigations_migration_upgrade_downgrade(self):
        self._run_alembic("upgrade", "head")
        insp = inspect(self.scratch_engine)
        self.assertIn("combined_investigations", insp.get_table_names())

        # Downgrade Phase 11 -> 0a273f03d535 (preserves Phase 8 investigations and Phase 10 documents)
        self._run_alembic("downgrade", "0a273f03d535")
        insp_down = inspect(self.scratch_engine)
        self.assertNotIn("combined_investigations", insp_down.get_table_names())
        self.assertIn("investigations", insp_down.get_table_names())
        self.assertIn("document_chunks", insp_down.get_table_names())

        self._run_alembic("upgrade", "head")
        self._run_alembic("check")

    def test_phase12_orchestration_migration_upgrade_downgrade(self):
        self._run_alembic("upgrade", "head")
        insp = inspect(self.scratch_engine)
        self.assertIn("investigation_steps", insp.get_table_names())
        self.assertIn("investigation_step_attempts", insp.get_table_names())
        inv_cols = {c["name"] for c in insp.get_columns("investigations")}
        self.assertTrue({"route", "schema_fingerprint", "plan_json"}.issubset(inv_cols))

        # Downgrade Phase 12 -> 41c1dca2815f (preserves Phase 11 combined_investigations)
        self._run_alembic("downgrade", "41c1dca2815f")
        insp_down = inspect(self.scratch_engine)
        self.assertNotIn("investigation_steps", insp_down.get_table_names())
        self.assertIn("combined_investigations", insp_down.get_table_names())

        self._run_alembic("upgrade", "head")
        self._run_alembic("check")

    def test_phase13_analysis_runs_migration_upgrade_downgrade(self):
        self._run_alembic("upgrade", "head")
        insp = inspect(self.scratch_engine)
        self.assertIn("analysis_runs", insp.get_table_names())

        # Downgrade Phase 13 -> 00f240f5a3da (preserves Phase 12 investigation_steps)
        self._run_alembic("downgrade", "00f240f5a3da")
        insp_down = inspect(self.scratch_engine)
        self.assertNotIn("analysis_runs", insp_down.get_table_names())
        self.assertIn("investigation_steps", insp_down.get_table_names())

        self._run_alembic("upgrade", "head")
        self._run_alembic("check")

    def test_phase14_evidence_verification_migration_upgrade_downgrade(self):
        self._run_alembic("upgrade", "head")
        insp = inspect(self.scratch_engine)
        for tbl in ("findings", "evidence_records", "finding_evidence", "verification_runs"):
            self.assertIn(tbl, insp.get_table_names())

        # Downgrade Phase 14 -> 4e2cc39ce92c (preserves Phase 13 analysis_runs)
        self._run_alembic("downgrade", "4e2cc39ce92c")
        insp_down = inspect(self.scratch_engine)
        self.assertNotIn("findings", insp_down.get_table_names())
        self.assertIn("analysis_runs", insp_down.get_table_names())

        self._run_alembic("upgrade", "head")
        self._run_alembic("check")

    def test_phase16_auth_and_ownership_migration_upgrade_downgrade(self):
        self._run_alembic("upgrade", "head")
        insp = inspect(self.scratch_engine)
        for tbl in ("users", "user_sessions", "password_reset_tokens", "security_audit_logs"):
            self.assertIn(tbl, insp.get_table_names())
        for owned_tbl in (
            "database_connections",
            "datasets",
            "documents",
            "query_executions",
            "natural_language_queries",
            "investigations",
            "combined_investigations",
            "analysis_runs",
            "findings",
            "evidence_records",
            "verification_runs",
        ):
            cols = {c["name"] for c in insp.get_columns(owned_tbl)}
            self.assertIn("owner_id", cols)

        # Downgrade Phase 16 -> bdc913b09f65 (preserves Phase 14 tables)
        self._run_alembic("downgrade", "bdc913b09f65")
        insp_down = inspect(self.scratch_engine)
        self.assertNotIn("users", insp_down.get_table_names())
        self.assertIn("findings", insp_down.get_table_names())
        self.assertNotIn("owner_id", {c["name"] for c in insp_down.get_columns("datasets")})

        self._run_alembic("upgrade", "head")
        self._run_alembic("check")

    def test_nl_query_intent_text_migration_upgrade_downgrade(self):
        self._run_alembic("upgrade", "head")
        insp = inspect(self.scratch_engine)
        nlq_cols = {c["name"]: c for c in insp.get_columns("natural_language_queries")}
        self.assertIn("intent", nlq_cols)
        self.assertEqual(str(nlq_cols["intent"]["type"]).upper(), "TEXT")

        # Downgrade 9c4f2a1d8b3e -> e07be28e2bad reverts intent to VARCHAR(64)
        self._run_alembic("downgrade", "e07be28e2bad")
        insp_down = inspect(self.scratch_engine)
        nlq_cols_down = {c["name"]: c for c in insp_down.get_columns("natural_language_queries")}
        self.assertIn("VARCHAR", str(nlq_cols_down["intent"]["type"]).upper())

        self._run_alembic("upgrade", "head")
        self._run_alembic("check")


if __name__ == "__main__":
    unittest.main()
