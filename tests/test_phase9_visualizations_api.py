from pathlib import Path
import sys
import unittest
from unittest.mock import patch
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
from app.services.crypto import encrypt_secret
from app.services.ingestion import MANAGED_DATA_SCHEMA
from app.services.query_execution import query_engine_pool
from app.services.schema_metadata import refresh_connection_schema

try:
    from tests.fixtures import DatasetAPITestBase, get_test_database_url
except ImportError:
    from fixtures import DatasetAPITestBase, get_test_database_url


class _StubNLProvider(LLMProvider):
    provider_name = "stub-p9"

    def __init__(self, sql: str, params=None):
        self._sql = sql
        self._params = params or []

    def _usage(self) -> LLMUsage:
        return LLMUsage(
            provider="stub-p9",
            model="stub-model",
            input_tokens=10,
            output_tokens=10,
            total_tokens=20,
            latency_ms=1,
        )

    def interpret_question(self, *, question: str, context_summary: str | None = None):
        return LLMResult(
            parsed=QuestionInterpretationOutput(intent="visualize metrics", is_answerable=True),
            usage=self._usage(),
        )

    def generate_sql(self, **kwargs):
        return LLMResult(
            parsed=SQLGenerationOutput(
                status="generated",
                sql=self._sql,
                parameters=self._params,
            ),
            usage=self._usage(),
        )

    def explain_results(self, **kwargs):
        return LLMResult(
            parsed=ResultExplanationOutput(explanation="Charted query results."),
            usage=self._usage(),
        )


class TestPhase9VisualizationsAPI(unittest.TestCase, DatasetAPITestBase):
    @classmethod
    def setUpClass(cls):
        cls.init_test_database()
        cls.test_db_url = get_test_database_url()
        cls.test_url = make_url(cls.test_db_url)
        cls.schema = "p9_viz_ext"
        cls.reader_role = "datapilot_p9_reader"
        cls.reader_pw = "p9_reader_secret_pw"

        with cls.engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {MANAGED_DATA_SCHEMA}"))
            conn.execute(text(f"DROP SCHEMA IF EXISTS {cls.schema} CASCADE"))
            conn.execute(text(f"CREATE SCHEMA {cls.schema}"))
            conn.execute(
                text(
                    f"""
                    CREATE TABLE {cls.schema}.measurements (
                        id INTEGER PRIMARY KEY,
                        recorded_on DATE NOT NULL,
                        category TEXT NOT NULL,
                        temperature NUMERIC(10, 2) NOT NULL,
                        yield_pct NUMERIC(10, 2) NOT NULL
                    );
                    INSERT INTO {cls.schema}.measurements VALUES
                        (1, '2026-06-01', 'Alpha', 20.0, 80.5),
                        (2, '2026-06-02', 'Beta', 22.5, 85.0),
                        (3, '2026-06-03', 'Gamma', 25.0, 90.0),
                        (4, '2026-06-04', 'Delta', 27.5, 92.5);
                    DO $$
                    BEGIN
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{cls.reader_role}') THEN
                            CREATE ROLE {cls.reader_role} WITH LOGIN PASSWORD '{cls.reader_pw}'
                            NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
                        END IF;
                    END $$;
                    GRANT USAGE ON SCHEMA {cls.schema} TO {cls.reader_role};
                    GRANT SELECT ON ALL TABLES IN SCHEMA {cls.schema} TO {cls.reader_role};
                    """
                )
            )

    @classmethod
    def tearDownClass(cls):
        query_engine_pool.dispose_all()
        with cls.engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {cls.schema} CASCADE"))
        cls.teardown_test_database()

    def setUp(self):
        self.orig_enc_key = settings.DATAPILOT_ENCRYPTION_KEY
        self.orig_openai_key = settings.OPENAI_API_KEY
        settings.DATAPILOT_ENCRYPTION_KEY = Fernet.generate_key().decode("ascii")
        settings.OPENAI_API_KEY = "sk-p9-dummy"

        with self.TestingSessionLocal() as db:
            db.execute(text("DELETE FROM query_executions"))
            db.execute(text("DELETE FROM natural_language_queries"))
            db.execute(text("DELETE FROM database_connections"))
            db.commit()

            conn_obj = DatabaseConnection(
                name=f"p9-conn-{uuid.uuid4().hex[:8]}",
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
        settings.OPENAI_API_KEY = self.orig_openai_key
        query_engine_pool.dispose_all()

    def test_manual_execute_line_bar_scatter_histogram_and_empty_fallbacks(self):
        # Line chart
        r_line = self.client.post(
            "/api/queries/execute",
            json={
                "connection_id": str(self.connection_id),
                "sql": f"SELECT recorded_on, yield_pct FROM {self.schema}.measurements ORDER BY recorded_on",
            },
        )
        self.assertEqual(r_line.status_code, 200, r_line.text)
        d_line = r_line.json()
        self.assertEqual(d_line["visualization"]["status"], "available")
        self.assertEqual(d_line["visualization"]["chart_type"], "line")
        self.assertEqual(
            d_line["visualization"]["methodology"]["source_query_execution_id"],
            d_line["id"],
        )

        # Bar chart
        r_bar = self.client.post(
            "/api/queries/execute",
            json={
                "connection_id": str(self.connection_id),
                "sql": f"SELECT category, SUM(yield_pct) AS total_yield FROM {self.schema}.measurements GROUP BY category ORDER BY total_yield DESC",
            },
        )
        self.assertEqual(r_bar.status_code, 200)
        self.assertEqual(r_bar.json()["visualization"]["chart_type"], "bar")

        # Scatter plot
        r_scatter = self.client.post(
            "/api/queries/execute",
            json={
                "connection_id": str(self.connection_id),
                "sql": f"SELECT temperature, yield_pct FROM {self.schema}.measurements ORDER BY id",
            },
        )
        self.assertEqual(r_scatter.status_code, 200)
        self.assertEqual(r_scatter.json()["visualization"]["chart_type"], "scatter")

        # Histogram
        r_hist = self.client.post(
            "/api/queries/execute",
            json={
                "connection_id": str(self.connection_id),
                "sql": f"SELECT yield_pct FROM {self.schema}.measurements ORDER BY id",
            },
        )
        self.assertEqual(r_hist.status_code, 200)
        self.assertEqual(r_hist.json()["visualization"]["chart_type"], "histogram")

        # Empty result
        r_empty = self.client.post(
            "/api/queries/execute",
            json={
                "connection_id": str(self.connection_id),
                "sql": f"SELECT recorded_on, yield_pct FROM {self.schema}.measurements WHERE category = $1",
                "parameters": ["DoesNotExist"],
            },
        )
        self.assertEqual(r_empty.status_code, 200)
        self.assertEqual(r_empty.json()["visualization"]["status"], "empty")
        self.assertNotIn("DoesNotExist", str(r_empty.json()["visualization"]))

    def test_nl_sql_reopen_and_rerun_traceability_and_no_secret_leak(self):
        secret_param = "Alpha"
        fastapi_app.dependency_overrides[get_nl_sql_provider] = lambda: _StubNLProvider(
            sql=f"SELECT category, yield_pct FROM {self.schema}.measurements WHERE category <> $1 ORDER BY id",
            params=[secret_param],
        )
        nl_resp = self.client.post(
            "/api/nl-sql/ask",
            json={
                "connection_id": str(self.connection_id),
                "question": "Compare yield_pct by category excluding Alpha",
            },
        )
        self.assertEqual(nl_resp.status_code, 200, nl_resp.text)
        nl_data = nl_resp.json()
        self.assertEqual(nl_data["status"], "completed")
        self.assertEqual(nl_data["visualization"]["status"], "available")
        self.assertEqual(nl_data["visualization"]["chart_type"], "bar")
        orig_qid = nl_data["query_execution_id"]
        self.assertEqual(
            nl_data["visualization"]["methodology"]["source_query_execution_id"],
            orig_qid,
        )
        self.assertNotIn(self.reader_pw, nl_resp.text)

        # Reopen preserves original chart traceability
        reopen = self.client.get(f"/api/queries/{orig_qid}").json()
        self.assertEqual(
            reopen["visualization"]["methodology"]["source_query_execution_id"],
            orig_qid,
        )

        # Rerun generates new execution ID and attaches chart to the NEW execution ID
        rerun = self.client.post(
            f"/api/queries/{orig_qid}/rerun",
            json={"parameters": ["Beta"]},
        )
        self.assertEqual(rerun.status_code, 200, rerun.text)
        rerun_data = rerun.json()
        self.assertNotEqual(rerun_data["id"], orig_qid)
        self.assertEqual(
            rerun_data["visualization"]["methodology"]["source_query_execution_id"],
            rerun_data["id"],
        )

    def test_visualization_error_does_not_fail_successful_sql_execution(self):
        with patch(
            "app.services.chart_selection.interpret_query_result",
            side_effect=RuntimeError("synthetic viz failure"),
        ):
            resp = self.client.post(
                "/api/queries/execute",
                json={
                    "connection_id": str(self.connection_id),
                    "sql": f"SELECT category, yield_pct FROM {self.schema}.measurements ORDER BY id",
                },
            )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["status"], "completed")
        self.assertEqual(data["row_count"], 4)
        self.assertEqual(data["visualization"]["status"], "unavailable")
        self.assertEqual(data["visualization"]["chart_type"], "table")


if __name__ == "__main__":
    unittest.main()
