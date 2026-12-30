from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

from sqlalchemy import select, text

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.investigations import (
    get_orchestration_embedding_provider,
    get_orchestration_llm_provider,
)
from app.llm import (
    LLMProvider,
    LLMResult,
    LLMUsage,
    QuestionInterpretationOutput,
    ResultExplanationOutput,
    SQLGenerationOutput,
)
from app.main import app as fastapi_app
from app.models.analysis_run import AnalysisRun
from app.services import document_storage
from app.services.crypto import encrypt_secret
from app.services.document_ingestion import upload_and_ingest_document
from app.services.embedding_service import EmbeddingBatchResult, EmbeddingProvider
from app.services.schema_metadata import refresh_connection_schema

try:
    from tests.fixtures import DatasetAPITestBase
except ImportError:
    from fixtures import DatasetAPITestBase


class _NovaLabP13Embedder(EmbeddingProvider):
    provider_name = "novalab-p13"
    model_name = "text-embedding-3-small"
    dimensions = 1536

    def embed_texts(self, texts: list[str]) -> EmbeddingBatchResult:
        vecs = [[1.0 if ("temperature" in t.lower() or "yield" in t.lower()) else 0.1] + [0.0] * (self.dimensions - 1) for t in texts]
        return EmbeddingBatchResult(vectors=vecs, model=self.model_name, dimensions=self.dimensions, total_tokens=10)


class _StubP13LLM(LLMProvider):
    provider_name = "stub-p13"

    def __init__(self, *, sql: str):
        self._sql = sql

    def _usage(self):
        return LLMUsage(provider="stub-p13", model="gpt-4o-mini", input_tokens=10, output_tokens=10, total_tokens=20, latency_ms=2)

    def interpret_question(self, *, question: str, context_summary: str | None = None):
        return LLMResult(
            parsed=QuestionInterpretationOutput(intent="statistical_query", is_answerable=True),
            usage=self._usage(),
        )

    def generate_sql(self, **kwargs):
        return LLMResult(
            parsed=SQLGenerationOutput(status="generated", sql=self._sql, parameters=[]),
            usage=self._usage(),
        )

    def explain_results(self, **kwargs):
        return LLMResult(
            parsed=ResultExplanationOutput(explanation="Retrieved bounded dataset for analysis."),
            usage=self._usage(),
        )


class TestPhase13OrchestrationAndAPI(unittest.TestCase, DatasetAPITestBase):
    @classmethod
    def setUpClass(cls):
        from cryptography.fernet import Fernet
        import os
        from app.config import settings
        if not settings.DATAPILOT_ENCRYPTION_KEY:
            key = Fernet.generate_key().decode("ascii")
            os.environ["DATAPILOT_ENCRYPTION_KEY"] = key
            settings.DATAPILOT_ENCRYPTION_KEY = key
        cls.init_test_database()
        cls.schema = f"novalab_p13_{uuid.uuid4().hex[:8]}"
        cls.conn_id = uuid.uuid4()
        with cls.engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA {cls.schema}"))
            conn.execute(
                text(
                    f"""
                    CREATE TABLE {cls.schema}.runs (
                        id SERIAL PRIMARY KEY,
                        group_name TEXT NOT NULL,
                        temperature DOUBLE PRECISION NOT NULL,
                        yield_pct DOUBLE PRECISION NOT NULL
                    )
                    """
                )
            )
            for i in range(1, 11):
                temp = 20.0 + i * 2.0
                yld = 50.0 + i * 3.0 if i < 10 else 10.0  # i=10 is an outlier on yield_pct
                grp = "A" if i <= 5 else "B"
                conn.execute(
                    text(
                        f"INSERT INTO {cls.schema}.runs (group_name, temperature, yield_pct) VALUES (:g, :t, :y)"
                    ),
                    {"g": grp, "t": temp, "y": yld},
                )
        with cls.TestingSessionLocal() as db:
            from app.models.connection import DatabaseConnection
            u = cls.engine.url
            db.add(
                DatabaseConnection(
                    id=cls.conn_id,
                    name=f"NovaLab P13 {cls.schema}",
                    owner_id=cls.test_user_id,
                    host=u.host or "localhost",
                    port=u.port or 5432,
                    database_name=u.database or "datapilot_test",
                    username=u.username or "postgres",
                    encrypted_password=encrypt_secret(u.password or ""),
                    execution_username=u.username or "postgres",
                    encrypted_execution_password=encrypt_secret(u.password or ""),
                )
            )
            db.commit()
            refresh_connection_schema(db, cls.conn_id)

    @classmethod
    def tearDownClass(cls):
        with cls.engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {cls.schema} CASCADE"))
        with cls.TestingSessionLocal() as db:
            db.execute(text("DELETE FROM analysis_runs"))
            db.execute(text("DELETE FROM investigation_step_attempts"))
            db.execute(text("DELETE FROM investigation_steps"))
            db.execute(text("DELETE FROM investigations"))
            db.execute(text("DELETE FROM database_connections WHERE id = :cid"), {"cid": cls.conn_id})
            db.commit()
        cls.teardown_test_database()

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.doc_dir = Path(self.tmp_dir.name)
        self.p1 = patch.object(document_storage, "DOCUMENT_UPLOAD_DIR", self.doc_dir)
        self.p2 = patch("app.services.document_ingestion.DOCUMENT_UPLOAD_DIR", self.doc_dir)
        self.p1.start()
        self.p2.start()
        with self.TestingSessionLocal() as db:
            db.execute(text("DELETE FROM analysis_runs"))
            db.execute(text("DELETE FROM investigation_step_attempts"))
            db.execute(text("DELETE FROM investigation_steps"))
            db.execute(text("DELETE FROM investigations"))
            db.execute(text("DELETE FROM document_chunks"))
            db.execute(text("DELETE FROM documents"))
            db.commit()
            from starlette.datastructures import UploadFile as StarletteUploadFile
            doc = upload_and_ingest_document(
                db,
                upload_file=StarletteUploadFile(
                    filename="p13_notes.txt",
                    file=BytesIO(b"Temperature and yield_pct were recorded across groups A and B."),
                ),
                embedding_provider=_NovaLabP13Embedder(),
                storage_dir=self.doc_dir,
                owner_id=self.test_user_id,
            )
            self.doc_id = doc.id

    def tearDown(self):
        fastapi_app.dependency_overrides.pop(get_orchestration_llm_provider, None)
        fastapi_app.dependency_overrides.pop(get_orchestration_embedding_provider, None)
        self.p1.stop()
        self.p2.stop()
        self.tmp_dir.cleanup()

    def test_direct_analysis_api_and_orchestrated_novalab_workflows(self):
        # 1. Direct POST /api/analysis/run and GET /api/analysis/{id}
        r_corr = self.client.post(
            "/api/analysis/run",
            json={
                "tool_name": "correlation_analysis",
                "columns": ["x", "y"],
                "rows": [[1, 2], [2, 4], [3, 6], [4, 8]],
                "parameters": {"columns": ["x", "y"], "method": "pearson"},
            },
        )
        self.assertEqual(r_corr.status_code, 200, r_corr.text)
        corr_data = r_corr.json()
        self.assertEqual(corr_data["status"], "completed")
        self.assertAlmostEqual(corr_data["result"]["matrix"]["x"]["y"], 1.0, places=6)

        r_get = self.client.get(f"/api/analysis/{corr_data['analysis_id']}")
        self.assertEqual(r_get.status_code, 200)
        self.assertEqual(r_get.json()["analysis_id"], corr_data["analysis_id"])

        # Controlled local forecasting succeeds with valid time-series data; unknown tools still return unsupported
        r_fc = self.client.post(
            "/api/analysis/run",
            json={
                "tool_name": "forecasting",
                "columns": ["day", "val"],
                "rows": [[f"2025-01-0{i}", 10.0 + i] for i in range(1, 9)],
                "parameters": {"time_column": "day", "target_column": "val", "horizon": 2, "method": "moving_average"},
            },
        )
        self.assertEqual(r_fc.status_code, 200, r_fc.text)
        self.assertEqual(r_fc.json()["status"], "completed")
        self.assertEqual(len(r_fc.json()["result"]["forecasts"]), 2)

        r_unk = self.client.post(
            "/api/analysis/run",
            json={"tool_name": "arima_forecasting", "columns": ["x"], "rows": [[1], [2], [3]]},
        )
        self.assertEqual(r_unk.status_code, 200)
        self.assertEqual(r_unk.json()["status"], "unsupported")

        # 2. Orchestrated SQL -> Statistical Analysis (NovaLab correlation)
        sql_runs = f"SELECT group_name, temperature, yield_pct FROM {self.schema}.runs ORDER BY id"
        fastapi_app.dependency_overrides[get_orchestration_llm_provider] = lambda: _StubP13LLM(sql=sql_runs)
        fastapi_app.dependency_overrides[get_orchestration_embedding_provider] = lambda: _NovaLabP13Embedder()

        orch_corr = self.client.post(
            "/api/investigations/orchestrate",
            json={
                "question": "Calculate the Pearson correlation between temperature and yield_pct",
                "connection_id": str(self.conn_id),
                "document_ids": [],
            },
        )
        self.assertEqual(orch_corr.status_code, 200, orch_corr.text)
        b_corr = orch_corr.json()
        self.assertEqual(b_corr["status"], "completed")
        self.assertEqual(b_corr["route"], "statistical_analysis")
        self.assertIsNotNone(b_corr["query_execution_id"])
        self.assertIsNotNone(b_corr["analysis_id"])

        with self.TestingSessionLocal() as db:
            ar = db.get(AnalysisRun, uuid.UUID(b_corr["analysis_id"]))
            self.assertIsNotNone(ar)
            self.assertEqual(ar.tool_name, "correlation_analysis")
            self.assertEqual(str(ar.query_execution_id), b_corr["query_execution_id"])

        # 3. Orchestrated SQL + Statistical Analysis + Document retrieval
        orch_comb = self.client.post(
            "/api/investigations/orchestrate",
            json={
                "question": "Identify outliers in temperature and yield_pct, and check the notes",
                "connection_id": str(self.conn_id),
                "document_ids": [str(self.doc_id)],
            },
        )
        self.assertEqual(orch_comb.status_code, 200, orch_comb.text)
        self.assertEqual(orch_comb.json()["status"], "completed")
        self.assertIsNotNone(orch_comb.json()["analysis_id"])

        # 4. SQL failure blocks dependent stat_analysis
        fastapi_app.dependency_overrides[get_orchestration_llm_provider] = lambda: _StubP13LLM(
            sql="SELECT * FROM nonexistent_p13_table"
        )
        orch_fail = self.client.post(
            "/api/investigations/orchestrate",
            json={
                "question": "Calculate the correlation between temperature and yield_pct",
                "connection_id": str(self.conn_id),
                "document_ids": [],
            },
        )
        self.assertEqual(orch_fail.status_code, 200)
        self.assertEqual(orch_fail.json()["status"], "failed")
        stat_step = [s for s in orch_fail.json()["steps"] if s["step_key"] == "stat_analysis"][0]
        self.assertEqual(stat_step["status"], "blocked")

        # 5. Forecasting question routed to bounded local forecasting analysis
        fastapi_app.dependency_overrides[get_orchestration_llm_provider] = lambda: _StubP13LLM(
            sql=f"SELECT ('2026-01-' || LPAD(id::text, 2, '0'))::date AS run_date, yield_pct FROM {self.schema}.runs ORDER BY id"
        )
        orch_fc = self.client.post(
            "/api/investigations/orchestrate",
            json={
                "question": "Forecast future yield_pct for next quarter",
                "connection_id": str(self.conn_id),
                "document_ids": [],
            },
        )
        self.assertEqual(orch_fc.status_code, 200)
        fc_data = orch_fc.json()
        self.assertEqual(fc_data["status"], "completed")
        self.assertIsNotNone(fc_data.get("analysis_id"))
        stat_fc = [s for s in fc_data["steps"] if s["step_key"] == "stat_analysis"][0]
        self.assertEqual(stat_fc["status"], "completed")
        with self.TestingSessionLocal() as db:
            ar_fc = db.get(AnalysisRun, uuid.UUID(fc_data["analysis_id"]))
            self.assertIsNotNone(ar_fc)
            self.assertEqual(ar_fc.tool_name, "forecasting")


if __name__ == "__main__":
    unittest.main()
