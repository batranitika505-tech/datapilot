from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest
import uuid

from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.engine import make_url

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.nl_sql import get_nl_sql_provider
from app.config import settings
from app.llm import (
    LLMProvider,
    LLMResult,
    LLMUsage,
    QuestionInterpretationOutput,
    ResultExplanationOutput,
    SQLGenerationOutput,
)
from app.main import app as fastapi_app
from app.models.connection import DatabaseConnection
from app.models.dataset import Dataset
from app.models.dataset_import import DatasetImport
from app.models.natural_language_query import NaturalLanguageQuery
from app.models.query_execution import QueryExecution
from app.services.crypto import encrypt_secret
from app.services.ingestion import MANAGED_DATA_SCHEMA
from app.services.query_execution import query_engine_pool
from app.services.schema_metadata import refresh_connection_schema

try:
    from tests.fixtures import DatasetAPITestBase, get_test_database_url
except ImportError:
    from fixtures import DatasetAPITestBase, get_test_database_url


class _StubNLProvider(LLMProvider):
    provider_name = "stub-p8"

    def __init__(self, sql_outputs: list[SQLGenerationOutput]):
        self._sql_outputs = list(sql_outputs)

    def _usage(self) -> LLMUsage:
        return LLMUsage(
            provider="stub-p8",
            model="stub-model",
            input_tokens=10,
            output_tokens=10,
            total_tokens=20,
            latency_ms=2,
        )

    def interpret_question(self, *, question: str, context_summary: str | None = None):
        return LLMResult(
            parsed=QuestionInterpretationOutput(intent="query metrics", is_answerable=True),
            usage=self._usage(),
        )

    def generate_sql(self, **kwargs):
        return LLMResult(parsed=self._sql_outputs.pop(0), usage=self._usage())

    def explain_results(self, **kwargs):
        return LLMResult(
            parsed=ResultExplanationOutput(explanation="Verified result."),
            usage=self._usage(),
        )


class TestPhase8QueryHistoryAndReproducibility(unittest.TestCase, DatasetAPITestBase):
    @classmethod
    def setUpClass(cls):
        cls.init_test_database()
        cls.test_db_url = get_test_database_url()
        cls.test_url = make_url(cls.test_db_url)
        cls.schema = "p8_hist_ext"
        cls.reader_role = "datapilot_p8_reader"
        cls.reader_pw = "p8_reader_secret_pw"

        with cls.engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {MANAGED_DATA_SCHEMA}"))
            conn.execute(text(f"DROP SCHEMA IF EXISTS {cls.schema} CASCADE"))
            conn.execute(text(f"CREATE SCHEMA {cls.schema}"))
            conn.execute(
                text(
                    f"""
                    CREATE TABLE {cls.schema}.sales (
                        id INTEGER PRIMARY KEY,
                        region TEXT NOT NULL,
                        amount NUMERIC(10, 2) NOT NULL
                    );
                    INSERT INTO {cls.schema}.sales VALUES
                        (1, 'APAC', 100.00),
                        (2, 'EMEA', 250.00);
                    CREATE TABLE {MANAGED_DATA_SCHEMA}.p8_items_v1 (
                        id INTEGER PRIMARY KEY,
                        label TEXT NOT NULL
                    );
                    INSERT INTO {MANAGED_DATA_SCHEMA}.p8_items_v1 VALUES (1, 'v1_row');
                    CREATE TABLE {MANAGED_DATA_SCHEMA}.p8_items_v2 (
                        id INTEGER PRIMARY KEY,
                        label TEXT NOT NULL
                    );
                    INSERT INTO {MANAGED_DATA_SCHEMA}.p8_items_v2 VALUES (1, 'v2_row');
                    DO $$
                    BEGIN
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{cls.reader_role}') THEN
                            CREATE ROLE {cls.reader_role} WITH LOGIN PASSWORD '{cls.reader_pw}'
                            NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
                        END IF;
                    END $$;
                    GRANT USAGE ON SCHEMA {cls.schema} TO {cls.reader_role};
                    GRANT SELECT ON ALL TABLES IN SCHEMA {cls.schema} TO {cls.reader_role};
                    GRANT USAGE ON SCHEMA {MANAGED_DATA_SCHEMA} TO {cls.reader_role};
                    GRANT SELECT ON ALL TABLES IN SCHEMA {MANAGED_DATA_SCHEMA} TO {cls.reader_role};
                    """
                )
            )
            # Ensure managed query reader (datapilot_query_reader if present, or current user) can read p8_items_v*
            qreader = conn.execute(
                text("SELECT 1 FROM pg_roles WHERE rolname = 'datapilot_query_reader'")
            ).scalar()
            if qreader:
                conn.execute(text(f"GRANT USAGE ON SCHEMA {MANAGED_DATA_SCHEMA} TO datapilot_query_reader"))
                conn.execute(text(f"GRANT SELECT ON ALL TABLES IN SCHEMA {MANAGED_DATA_SCHEMA} TO datapilot_query_reader"))

    @classmethod
    def tearDownClass(cls):
        query_engine_pool.dispose_all()
        with cls.engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {cls.schema} CASCADE"))
            conn.execute(text(f"DROP TABLE IF EXISTS {MANAGED_DATA_SCHEMA}.p8_items_v1 CASCADE"))
            conn.execute(text(f"DROP TABLE IF EXISTS {MANAGED_DATA_SCHEMA}.p8_items_v2 CASCADE"))
        cls.teardown_test_database()

    def setUp(self):
        self.orig_enc_key = settings.DATAPILOT_ENCRYPTION_KEY
        self.orig_gemini_key = settings.GEMINI_API_KEY
        self.orig_qexec_url = settings.QUERY_EXECUTION_DATABASE_URL
        settings.DATAPILOT_ENCRYPTION_KEY = Fernet.generate_key().decode("ascii")
        settings.GEMINI_API_KEY = "gm-p8-dummy"
        settings.QUERY_EXECUTION_DATABASE_URL = self.test_url.set(
            username=self.reader_role,
            password=self.reader_pw,
        ).render_as_string(hide_password=False)

        with self.TestingSessionLocal() as db:
            db.execute(text("DELETE FROM query_executions"))
            db.execute(text("DELETE FROM natural_language_queries"))
            db.execute(text("DELETE FROM investigations"))
            db.execute(text("DELETE FROM dataset_imports"))
            db.execute(text("DELETE FROM datasets"))
            db.execute(text("DELETE FROM database_connections"))
            db.commit()

            conn_obj = DatabaseConnection(
                name=f"p8-conn-{uuid.uuid4().hex[:8]}",
                owner_id=self.test_user_id,
                db_type="postgresql",
                host=self.test_url.host or "localhost",
                port=self.test_url.port or 5432,
                database_name=self.test_url.database,
                username=self.test_url.username or "postgres",
                encrypted_password=encrypt_secret(self.test_url.password or ""),
                execution_username=self.reader_role,
                encrypted_execution_password=encrypt_secret(self.reader_pw),
                ssl_mode="disable",
            )
            db.add(conn_obj)
            db.commit()
            db.refresh(conn_obj)
            self.connection_id = conn_obj.id
            refresh_connection_schema(db, self.connection_id)

    def tearDown(self):
        fastapi_app.dependency_overrides.pop(get_nl_sql_provider, None)
        settings.DATAPILOT_ENCRYPTION_KEY = self.orig_enc_key
        settings.GEMINI_API_KEY = self.orig_gemini_key
        settings.QUERY_EXECUTION_DATABASE_URL = self.orig_qexec_url
        query_engine_pool.dispose_all()

    def test_acceptance_1_and_6_manual_reopen_history_filters_and_failures(self):
        # Create investigation
        inv_resp = self.client.post(
            "/api/investigations",
            json={
                "title": "Sales Regional Check",
                "original_question": "Check regional sales",
                "connection_id": str(self.connection_id),
            },
        )
        self.assertEqual(inv_resp.status_code, 201, inv_resp.text)
        inv_id = inv_resp.json()["id"]

        # Execute manual query
        exec_resp = self.client.post(
            "/api/queries/execute",
            json={
                "connection_id": str(self.connection_id),
                "investigation_id": inv_id,
                "sql": f"SELECT region, amount FROM {self.schema}.sales ORDER BY id",
            },
        )
        self.assertEqual(exec_resp.status_code, 200, exec_resp.text)
        exec_data = exec_resp.json()
        q_id = exec_data["id"]

        # Execute failing query (unknown column -> failed execution)
        fail_resp = self.client.post(
            "/api/queries/execute",
            json={
                "connection_id": str(self.connection_id),
                "investigation_id": inv_id,
                "sql": f"SELECT nonexistent_col FROM {self.schema}.sales",
            },
        )
        self.assertEqual(fail_resp.status_code, 400)

        # Lightweight history listing + filters
        hist_resp = self.client.get(
            f"/api/queries/history?investigation_id={inv_id}&status=completed"
        )
        self.assertEqual(hist_resp.status_code, 200)
        hist_data = hist_resp.json()
        self.assertEqual(hist_data["total"], 1)
        item = hist_data["items"][0]
        self.assertEqual(item["id"], q_id)
        self.assertNotIn("rows", item)
        self.assertNotIn("columns", item)

        # Reopen query
        reopen = self.client.get(f"/api/queries/{q_id}")
        self.assertEqual(reopen.status_code, 200)
        reopen_data = reopen.json()
        self.assertEqual(reopen_data["executed_sql"], f"SELECT region, amount FROM {self.schema}.sales ORDER BY id")
        self.assertEqual(reopen_data["query_source"], "manual")
        self.assertIsNone(reopen_data["original_question"])
        self.assertIsNotNone(reopen_data["schema_fingerprint"])
        self.assertEqual(reopen_data["connection_snapshot_json"]["database_name"], self.test_url.database)
        self.assertNotIn("password", str(reopen_data["connection_snapshot_json"]).lower())
        self.assertTrue(reopen_data["rerun_eligibility"]["eligible"])

        # Investigation detail & queries endpoints
        inv_detail = self.client.get(f"/api/investigations/{inv_id}")
        self.assertEqual(inv_detail.status_code, 200)
        self.assertEqual(inv_detail.json()["query_count"], 2)

        inv_queries = self.client.get(f"/api/investigations/{inv_id}/queries")
        self.assertEqual(inv_queries.status_code, 200)
        self.assertEqual(inv_queries.json()["total"], 2)

    def test_acceptance_2_and_3_nl_sql_provenance_and_safe_reruns(self):
        inv_id = self.client.post(
            "/api/investigations",
            json={"title": "NL Investigation", "connection_id": str(self.connection_id)},
        ).json()["id"]

        stub = _StubNLProvider(
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT bad_col FROM {self.schema}.sales",
                ),
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT SUM(amount) AS total FROM {self.schema}.sales WHERE region = $1",
                    parameters=["APAC"],
                ),
            ]
        )
        fastapi_app.dependency_overrides[get_nl_sql_provider] = lambda: stub

        nl_resp = self.client.post(
            "/api/nl-sql/ask",
            json={
                "connection_id": str(self.connection_id),
                "investigation_id": inv_id,
                "question": "What is the total sales amount in APAC?",
                "max_correction_attempts": 2,
            },
        )
        self.assertEqual(nl_resp.status_code, 200, nl_resp.text)
        nl_data = nl_resp.json()
        self.assertEqual(nl_data["status"], "completed")
        orig_exec_id = nl_data["query_execution_id"]

        # Reopen execution: verify original question, initial_generated_sql vs executed_sql, had_parameters
        reopen = self.client.get(f"/api/queries/{orig_exec_id}").json()
        self.assertEqual(reopen["query_source"], "nl_sql")
        self.assertEqual(reopen["original_question"], "What is the total sales amount in APAC?")
        self.assertIn("bad_col", reopen["generated_sql"])
        self.assertIn("SUM(amount)", reopen["executed_sql"])
        self.assertTrue(reopen["had_parameters"])
        self.assertEqual(reopen["parameter_count"], 1)
        self.assertTrue(reopen["rerun_eligibility"]["requires_parameters"])

        # Rerun without parameters -> 400
        rerun_no_params = self.client.post(f"/api/queries/{orig_exec_id}/rerun", json={})
        self.assertEqual(rerun_no_params.status_code, 400)

        # Rerun with explicit parameters -> 200, creates new child record, leaves original untouched
        rerun_ok = self.client.post(
            f"/api/queries/{orig_exec_id}/rerun",
            json={"parameters": ["EMEA"]},
        )
        self.assertEqual(rerun_ok.status_code, 200, rerun_ok.text)
        rerun_data = rerun_ok.json()
        self.assertNotEqual(rerun_data["id"], orig_exec_id)
        self.assertEqual(rerun_data["parent_execution_id"], orig_exec_id)
        self.assertEqual(rerun_data["query_source"], "rerun")
        self.assertEqual(rerun_data["rows"], [["250.00"]])

        # Original still has APAC row
        orig_after = self.client.get(f"/api/queries/{orig_exec_id}").json()
        self.assertEqual(orig_after["rows"], [["100.00"]])

    def test_acceptance_4_schema_change_preserves_old_fingerprint(self):
        exec_resp = self.client.post(
            "/api/queries/execute",
            json={
                "connection_id": str(self.connection_id),
                "sql": f"SELECT region FROM {self.schema}.sales ORDER BY id",
            },
        )
        self.assertEqual(exec_resp.status_code, 200)
        q_id = exec_resp.json()["id"]
        old_fp = exec_resp.json()["schema_fingerprint"]

        # Mutate external schema & refresh
        with self.engine.begin() as conn:
            conn.execute(text(f"ALTER TABLE {self.schema}.sales ADD COLUMN currency TEXT DEFAULT 'USD'"))
        with self.TestingSessionLocal() as db:
            refresh_res = refresh_connection_schema(db, self.connection_id)
            new_fp = refresh_res.schema_fingerprint
        self.assertNotEqual(old_fp, new_fp)

        # Old query still has old_fp, explicit schema_snapshot_note, and rerun_eligibility reports schema_changed=True
        reopen = self.client.get(f"/api/queries/{q_id}").json()
        self.assertEqual(reopen["schema_fingerprint"], old_fp)
        self.assertIn("full historical DDL is not stored", reopen["schema_snapshot_note"])
        self.assertTrue(reopen["rerun_eligibility"]["schema_changed"])

    def test_acceptance_5_dataset_version_provenance_preserved(self):
        with self.TestingSessionLocal() as db:
            ds = Dataset(
                filename="p8_items.csv",
                storage_path="data/uploads/p8_items.csv",
                total_rows=1,
                total_columns=2,
                columns=["id", "label"],
                profile={},
            )
            db.add(ds)
            db.commit()
            db.refresh(ds)
            ds_id = ds.id

            now = datetime.now(timezone.utc)
            imp1 = DatasetImport(
                dataset_id=ds_id,
                original_filename="p8_items.csv",
                destination_database=self.test_url.database,
                destination_schema=MANAGED_DATA_SCHEMA,
                destination_table="p8_items_v1",
                status="succeeded",
                import_version=1,
                started_at=now,
                completed_at=now,
            )
            db.add(imp1)
            db.commit()

        # Execute managed query against v1
        exec_v1 = self.client.post(
            "/api/queries/execute",
            json={"sql": f"SELECT id, label FROM {MANAGED_DATA_SCHEMA}.p8_items_v1"},
        )
        self.assertEqual(exec_v1.status_code, 200, exec_v1.text)
        q1_id = exec_v1.json()["id"]

        # Import v2
        with self.TestingSessionLocal() as db:
            now2 = datetime.now(timezone.utc)
            imp2 = DatasetImport(
                dataset_id=ds_id,
                original_filename="p8_items.csv",
                destination_database=self.test_url.database,
                destination_schema=MANAGED_DATA_SCHEMA,
                destination_table="p8_items_v2",
                status="succeeded",
                import_version=2,
                started_at=now2,
                completed_at=now2,
            )
            db.add(imp2)
            db.commit()

        # Previous query still references v1
        reopen = self.client.get(f"/api/queries/{q1_id}").json()
        self.assertEqual(len(reopen["dataset_provenance_json"]), 1)
        self.assertEqual(reopen["dataset_provenance_json"][0]["import_version"], 1)
        self.assertEqual(reopen["dataset_provenance_json"][0]["destination_table"], "p8_items_v1")

        # Filter history by dataset_id
        hist = self.client.get(f"/api/queries/history?dataset_id={ds_id}").json()
        self.assertEqual(hist["total"], 1)

    def test_acceptance_7_deleted_connection_preserves_history_and_blocks_rerun(self):
        stub = _StubNLProvider(
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT COUNT(*) FROM {self.schema}.sales",
                )
            ]
        )
        fastapi_app.dependency_overrides[get_nl_sql_provider] = lambda: stub
        nl_resp = self.client.post(
            "/api/nl-sql/ask",
            json={
                "connection_id": str(self.connection_id),
                "question": "Count sales rows",
            },
        )
        self.assertEqual(nl_resp.status_code, 200)
        q_id = nl_resp.json()["query_execution_id"]
        nl_id = nl_resp.json()["nl_query_id"]

        # Delete connection
        del_resp = self.client.delete(f"/api/connections/{self.connection_id}")
        self.assertEqual(del_resp.status_code, 204)

        # Both QueryExecution and NaturalLanguageQuery survive with snapshot
        reopen = self.client.get(f"/api/queries/{q_id}")
        self.assertEqual(reopen.status_code, 200)
        data = reopen.json()
        self.assertIsNone(data["connection_id"])
        self.assertIsNotNone(data["connection_snapshot_json"])
        self.assertFalse(data["rerun_eligibility"]["eligible"])
        self.assertFalse(data["rerun_eligibility"]["connection_available"])

        with self.TestingSessionLocal() as db:
            nl_row = db.get(NaturalLanguageQuery, uuid.UUID(nl_id))
            self.assertIsNotNone(nl_row)
            self.assertIsNone(nl_row.connection_id)

        # Rerun returns 409 Conflict
        rerun = self.client.post(f"/api/queries/{q_id}/rerun", json={})
        self.assertEqual(rerun.status_code, 409)

    def test_phase8_endpoints_never_expose_secrets_and_reject_invalid_ids(self):
        inv_id = self.client.post(
            "/api/investigations",
            json={"title": "Secret Safety Check", "connection_id": str(self.connection_id)},
        ).json()["id"]
        q_id = self.client.post(
            "/api/queries/execute",
            json={
                "connection_id": str(self.connection_id),
                "investigation_id": inv_id,
                "sql": f"SELECT COUNT(*) FROM {self.schema}.sales",
            },
        ).json()["id"]

        for url in [
            "/api/queries/history",
            f"/api/queries/{q_id}",
            "/api/investigations",
            f"/api/investigations/{inv_id}",
            f"/api/investigations/{inv_id}/queries",
        ]:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, url)
            body = resp.text
            self.assertNotIn(self.reader_pw, body)
            self.assertNotIn("encrypted_password", body)
            self.assertNotIn("postgresql://", body)

        rerun = self.client.post(f"/api/queries/{q_id}/rerun", json={})
        self.assertEqual(rerun.status_code, 200)
        self.assertNotIn(self.reader_pw, rerun.text)

        # Invalid/missing IDs
        self.assertEqual(self.client.get("/api/investigations/not-a-uuid").status_code, 422)
        self.assertEqual(self.client.get(f"/api/investigations/{uuid.uuid4()}").status_code, 404)
        self.assertEqual(self.client.post(f"/api/queries/{uuid.uuid4()}/rerun", json={}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
