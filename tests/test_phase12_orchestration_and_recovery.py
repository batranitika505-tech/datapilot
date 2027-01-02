from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import threading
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
    CombinedSynthesisOutput,
    LLMProvider,
    LLMProviderError,
    LLMResult,
    LLMUsage,
    QuestionInterpretationOutput,
    RAGAnswerOutput,
    ResultExplanationOutput,
    SQLGenerationOutput,
)
from app.main import app as fastapi_app
from app.models.investigation import Investigation
from app.models.investigation_step import InvestigationStep
from app.services import document_storage
from app.services.crypto import encrypt_secret
from app.services.document_ingestion import upload_and_ingest_document
from app.services.embedding_service import (
    EmbeddingBatchResult,
    EmbeddingProvider,
    EmbeddingProviderError,
)
from app.services.investigation_executor import MAX_STEP_ATTEMPTS
from app.services.schema_metadata import refresh_connection_schema

try:
    from tests.fixtures import DatasetAPITestBase
except ImportError:
    from fixtures import DatasetAPITestBase


class _NovaLabP12Embedder(EmbeddingProvider):
    provider_name = "novalab-p12"
    model_name = "text-embedding-3-small"
    dimensions = 1536

    def __init__(self, *, fail_times: int = 0, fail_category: str = "timeout"):
        self._fail_times = fail_times
        self._fail_category = fail_category
        self.calls = 0

    def embed_texts(self, texts: list[str]) -> EmbeddingBatchResult:
        self.calls += 1
        if self.calls <= self._fail_times:
            raise EmbeddingProviderError(self._fail_category, f"Simulated {self._fail_category}")
        vecs: list[list[float]] = []
        for t in texts:
            v = [0.0] * self.dimensions
            tl = t.lower()
            v[0] = 1.0 if ("september" in tl or "decline" in tl or "score" in tl) else 0.1
            v[1] = 1.0 if ("alpha" in tl or "procedure" in tl) else 0.1
            vecs.append(v)
        return EmbeddingBatchResult(vectors=vecs, model=self.model_name, dimensions=self.dimensions, total_tokens=10)


class _StubOrchestrationLLM(LLMProvider):
    provider_name = "stub-p12"

    def __init__(
        self,
        *,
        sql: str,
        fail_sql_times: int = 0,
        fail_category: str = "timeout",
    ):
        self._sql = sql
        self._fail_sql_times = fail_sql_times
        self._fail_category = fail_category
        self.sql_calls = 0

    def _usage(self):
        return LLMUsage(provider="stub-p12", model="gpt-4o-mini", input_tokens=15, output_tokens=10, total_tokens=25, latency_ms=2)

    def interpret_question(self, *, question: str, context_summary: str | None = None):
        return LLMResult(
            parsed=QuestionInterpretationOutput(intent="analytical_query", is_answerable=True),
            usage=self._usage(),
        )

    def generate_sql(self, **kwargs):
        self.sql_calls += 1
        if self.sql_calls <= self._fail_sql_times:
            raise LLMProviderError(self._fail_category, f"Simulated {self._fail_category}")
        return LLMResult(
            parsed=SQLGenerationOutput(status="generated", sql=self._sql, parameters=[]),
            usage=self._usage(),
        )

    def explain_results(self, **kwargs):
        return LLMResult(
            parsed=ResultExplanationOutput(explanation="Alpha declined in September."),
            usage=self._usage(),
        )

    def answer_from_documents(self, *, question: str, passages_json: str):
        passages = json.loads(passages_json)
        return LLMResult(
            parsed=RAGAnswerOutput(
                answer="Procedure changed in September.",
                insufficient_evidence=False,
                cited_chunk_ids=[passages[0]["chunk_id"]] if passages else [],
            ),
            usage=self._usage(),
        )

    def synthesize_combined_investigation(self, *, question: str, evidence_json: str):
        payload = json.loads(evidence_json)
        docs = payload.get("document_evidence", [])
        sql_id = payload["sql_evidence"].get("query_execution_id")
        return LLMResult(
            parsed=CombinedSynthesisOutput(
                summary="Alpha scores declined in September; notes describe a September procedure change without causal proof.",
                agreements=["September overlap."],
                possible_explanations=["Procedure change may relate to score decline."],
                causation_established=False,
                cited_query_execution_ids=[sql_id] if sql_id else [],
                cited_chunk_ids=[d["chunk_id"] for d in docs[:1]],
            ),
            usage=self._usage(),
        )


class TestPhase12OrchestrationAndRecovery(unittest.TestCase, DatasetAPITestBase):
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
        cls.schema = f"novalab_p12_{uuid.uuid4().hex[:8]}"
        cls.conn_id = uuid.uuid4()
        with cls.engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA {cls.schema}"))
            conn.execute(
                text(
                    f"""
                    CREATE TABLE {cls.schema}.scores (
                        id SERIAL PRIMARY KEY,
                        month TEXT NOT NULL,
                        group_name TEXT NOT NULL,
                        avg_score NUMERIC(5,2) NOT NULL
                    )
                    """
                )
            )
            conn.execute(
                text(
                    f"""
                    INSERT INTO {cls.schema}.scores (month, group_name, avg_score)
                    VALUES ('2025-08', 'Alpha', 91.00), ('2025-09', 'Alpha', 72.50)
                    """
                )
            )
        with cls.TestingSessionLocal() as db:
            from app.models.connection import DatabaseConnection
            u = cls.engine.url
            db.add(
                DatabaseConnection(
                    id=cls.conn_id,
                    name=f"NovaLab P12 {cls.schema}",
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
                    filename="p12_notes.txt",
                    file=BytesIO(b"In September 2025, Alpha underwent a procedure change."),
                ),
                embedding_provider=_NovaLabP12Embedder(),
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

    def test_end_to_end_orchestration_retries_checkpoints_resume_and_concurrency(self):
        sql_ok = f"SELECT month, group_name, avg_score FROM {self.schema}.scores ORDER BY month"

        # 1. End-to-end combined multi-step orchestration succeeds + retry on transient doc timeout
        llm_stub = _StubOrchestrationLLM(sql=sql_ok)
        emb_flaky_once = _NovaLabP12Embedder(fail_times=1, fail_category="timeout")
        fastapi_app.dependency_overrides[get_orchestration_llm_provider] = lambda: llm_stub
        fastapi_app.dependency_overrides[get_orchestration_embedding_provider] = lambda: emb_flaky_once

        res = self.client.post(
            "/api/investigations/orchestrate",
            json={
                "question": "Why did the average score decrease in September, and do the notes mention a procedure change?",
                "connection_id": str(self.conn_id),
                "document_ids": [str(self.doc_id)],
            },
        )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["status"], "completed")
        self.assertEqual(body["route"], "combined_sql_documents")
        self.assertIsNotNone(body["query_execution_id"])
        self.assertEqual(len(body["cited_chunk_ids"]), 1)
        self.assertEqual(len(body["steps"]), 6)

        # Verify doc_retrieve retried once and succeeded on attempt 2
        doc_step = [s for s in body["steps"] if s["step_key"] == "doc_retrieve"][0]
        self.assertEqual(doc_step["attempt_count"], 2)
        self.assertEqual(len(doc_step["attempts"]), 2)

        # Inspect plan endpoint
        plan_resp = self.client.get(f"/api/investigations/{body['investigation_id']}/plan")
        self.assertEqual(plan_resp.status_code, 200)
        self.assertEqual(len(plan_resp.json()["steps"]), 6)

        # Phase 8 investigation detail remains compatible
        p8_resp = self.client.get(f"/api/investigations/{body['investigation_id']}")
        self.assertEqual(p8_resp.status_code, 200)

        # 2. Required SQL step non-retryable billing error fails while doc_retrieve succeeds -> partially_completed
        llm_billing = _StubOrchestrationLLM(sql=sql_ok, fail_sql_times=5, fail_category="billing_quota_exceeded")
        fastapi_app.dependency_overrides[get_orchestration_llm_provider] = lambda: llm_billing
        fastapi_app.dependency_overrides[get_orchestration_embedding_provider] = lambda: _NovaLabP12Embedder()

        res_fail = self.client.post(
            "/api/investigations/orchestrate",
            json={
                "question": "Why did the average score decrease in September, and do the notes mention a procedure change?",
                "connection_id": str(self.conn_id),
            },
        )
        self.assertEqual(res_fail.status_code, 200)
        fail_body = res_fail.json()
        self.assertEqual(fail_body["status"], "partially_completed")
        self.assertIsNone(fail_body["query_execution_id"])
        self.assertEqual(len(fail_body["cited_chunk_ids"]), 1)
        self.assertTrue(any("SQL investigation failed; partial report reflects retrieved document evidence only." in l for l in fail_body["limitations"]))
        # Non-retryable error is NOT retried (attempt_count == 1)
        sql_step = [s for s in fail_body["steps"] if s["step_key"] == "sql_exec"][0]
        self.assertEqual(sql_step["attempt_count"], 1)
        self.assertEqual(sql_step["status"], "failed")
        cmp_step = [s for s in fail_body["steps"] if s["step_key"] == "compare"][0]
        self.assertEqual(cmp_step["status"], "skipped")
        ev_step = [s for s in fail_body["steps"] if s["step_key"] == "ev_validate"][0]
        self.assertEqual(ev_step["status"], "completed")

        # 2b. When BOTH SQL and document retrieval fail -> ev_validate/report blocked & status == failed
        fastapi_app.dependency_overrides[get_orchestration_embedding_provider] = lambda: _NovaLabP12Embedder(fail_times=5, fail_category="timeout")
        res_both_fail = self.client.post(
            "/api/investigations/orchestrate",
            json={
                "question": "Why did the average score decrease in September, and do the notes mention a procedure change?",
                "connection_id": str(self.conn_id),
                "document_ids": [str(self.doc_id)],
            },
        )
        self.assertEqual(res_both_fail.status_code, 200)
        both_body = res_both_fail.json()
        self.assertEqual(both_body["status"], "failed")
        both_ev = [s for s in both_body["steps"] if s["step_key"] == "ev_validate"][0]
        self.assertEqual(both_ev["status"], "blocked")

        # 3. Upload a new document version (source drift) and resume incomplete investigation
        # WITHOUT manually resetting blocked steps; verify completed doc_retrieve is reused!
        with self.TestingSessionLocal() as db:
            from starlette.datastructures import UploadFile as StarletteUploadFile
            upload_and_ingest_document(
                db,
                upload_file=StarletteUploadFile(
                    filename="p12_notes.txt",
                    file=BytesIO(b"Updated v2 notes for September."),
                ),
                embedding_provider=_NovaLabP12Embedder(),
                storage_dir=self.doc_dir,
                owner_id=self.test_user_id,
            )

        reuse_embedder = _NovaLabP12Embedder()
        fastapi_app.dependency_overrides[get_orchestration_embedding_provider] = lambda: reuse_embedder
        fastapi_app.dependency_overrides[get_orchestration_llm_provider] = lambda: _StubOrchestrationLLM(sql=sql_ok)
        res_resume = self.client.post(f"/api/investigations/{fail_body['investigation_id']}/resume")
        self.assertEqual(res_resume.status_code, 200, res_resume.text)
        resumed = res_resume.json()
        self.assertEqual(resumed["status"], "completed")
        self.assertTrue(any("document versions changed" in w for w in resumed["source_drift_warnings"]))
        # doc_retrieve was already completed in run 1 -> reused without re-calling embedder!
        self.assertEqual(reuse_embedder.calls, 0)

        # 4. Genuine concurrent resume on an INCOMPLETE investigation using two separate PostgreSQL sessions
        llm_fail_once = _StubOrchestrationLLM(sql=sql_ok, fail_sql_times=1, fail_category="billing_quota_exceeded")
        fastapi_app.dependency_overrides[get_orchestration_llm_provider] = lambda: llm_fail_once
        fastapi_app.dependency_overrides[get_orchestration_embedding_provider] = lambda: _NovaLabP12Embedder()
        inc_resp = self.client.post(
            "/api/investigations/orchestrate",
            json={
                "question": "Why did the average score decrease in September, and do the notes mention a procedure change?",
                "connection_id": str(self.conn_id),
                "document_ids": [str(self.doc_id)],
            },
        )
        self.assertEqual(inc_resp.status_code, 200)
        inc_id = uuid.UUID(inc_resp.json()["investigation_id"])
        self.assertEqual(inc_resp.json()["status"], "partially_completed")
        inc_doc_step = [s for s in inc_resp.json()["steps"] if s["step_key"] == "doc_retrieve"][0]
        self.assertEqual(inc_doc_step["status"], "completed", f"steps={inc_resp.json()['steps']}")

        from app.services.investigation_executor import InvestigationConflictError, resume_investigation
        owner_in_flight = threading.Event()
        challenger_checked = threading.Event()

        class _ContestedSQLStubLLM(_StubOrchestrationLLM):
            def generate_sql(self, **kwargs):
                # Signal that Thread 1 holds ownership (status='running') and wait for Thread 2 to contest
                owner_in_flight.set()
                challenger_checked.wait(timeout=10)
                return super().generate_sql(**kwargs)

        concur_llm = _ContestedSQLStubLLM(sql=sql_ok)
        concur_emb = _NovaLabP12Embedder()
        concur_statuses: list[str] = []
        concur_conflicts: list[str] = []
        concur_errors: list[Exception] = []
        concur_lock = threading.Lock()

        def _owner_worker():
            db_sess = self.TestingSessionLocal()
            try:
                out = resume_investigation(
                    db_sess,
                    inc_id,
                    llm_provider=concur_llm,
                    embedding_provider=concur_emb,
                )
                with concur_lock:
                    concur_statuses.append(out.status)
            except Exception as exc:
                with concur_lock:
                    concur_errors.append(exc)
            finally:
                challenger_checked.set()
                db_sess.close()

        def _challenger_worker():
            db_sess = self.TestingSessionLocal()
            try:
                # Wait deterministically until owner has committed status='running' and entered sql_exec
                self.assertTrue(owner_in_flight.wait(timeout=10))
                out = resume_investigation(
                    db_sess,
                    inc_id,
                    llm_provider=concur_llm,
                    embedding_provider=concur_emb,
                )
                with concur_lock:
                    concur_statuses.append(out.status)
            except InvestigationConflictError as exc:
                with concur_lock:
                    concur_conflicts.append(exc.category)
            except Exception as exc:
                with concur_lock:
                    concur_errors.append(exc)
            finally:
                challenger_checked.set()
                db_sess.close()

        t1 = threading.Thread(target=_owner_worker)
        t2 = threading.Thread(target=_challenger_worker)
        t1.start()
        t2.start()
        t1.join(timeout=15)
        t2.join(timeout=15)
        self.assertEqual(concur_errors, [])
        self.assertEqual(concur_statuses, ["completed"])
        self.assertEqual(concur_conflicts, ["already_running"])
        # SELECT FOR UPDATE + atomic status='running' ensured sql_exec ran ONLY ONCE
        self.assertEqual(concur_llm.sql_calls, 1)
        self.assertEqual(concur_emb.calls, 0)

        # 5. Real PostgreSQL database schema drift detection
        with self.engine.begin() as conn:
            conn.execute(text(f"ALTER TABLE {self.schema}.scores ADD COLUMN audit_note TEXT"))
        with self.TestingSessionLocal() as db:
            refresh_connection_schema(db, self.conn_id)
        drift_resp = self.client.post(f"/api/investigations/{inc_id}/resume")
        self.assertEqual(drift_resp.status_code, 200)
        self.assertTrue(any("schema fingerprint changed" in w for w in drift_resp.json()["source_drift_warnings"]))

    def test_partial_evidence_scenarios_and_newly_completed_rebuild(self):
        sql_ok = f"SELECT month, group_name, avg_score FROM {self.schema}.scores ORDER BY month"

        # Scenario C: SQL succeeds, documents fail -> partially_completed, SQL preserved, 0 chunk citations
        fastapi_app.dependency_overrides[get_orchestration_llm_provider] = lambda: _StubOrchestrationLLM(sql=sql_ok)
        fastapi_app.dependency_overrides[get_orchestration_embedding_provider] = lambda: _NovaLabP12Embedder(
            fail_times=5, fail_category="timeout"
        )
        res_c = self.client.post(
            "/api/investigations/orchestrate",
            json={
                "question": "Why did the average score decrease in September, and do the notes mention a procedure change?",
                "connection_id": str(self.conn_id),
                "document_ids": [str(self.doc_id)],
            },
        )
        self.assertEqual(res_c.status_code, 200, res_c.text)
        body_c = res_c.json()
        self.assertEqual(body_c["status"], "partially_completed")
        self.assertIsNotNone(body_c["query_execution_id"])
        self.assertEqual(body_c["cited_chunk_ids"], [])

        # Scenario B with fabricated chunk ID excluded + document-only synthesis fallback
        class _FabricatedCitationLLM(_StubOrchestrationLLM):
            def answer_from_documents(self, *, question: str, passages_json: str):
                passages = json.loads(passages_json)
                return LLMResult(
                    parsed=RAGAnswerOutput(
                        answer="Procedure changed in September.",
                        insufficient_evidence=False,
                        cited_chunk_ids=[passages[0]["chunk_id"], str(uuid.uuid4())],
                    ),
                    usage=self._usage(),
                )

        fastapi_app.dependency_overrides[get_orchestration_llm_provider] = lambda: _FabricatedCitationLLM(
            sql=sql_ok, fail_sql_times=5, fail_category="billing_quota_exceeded"
        )
        fastapi_app.dependency_overrides[get_orchestration_embedding_provider] = lambda: _NovaLabP12Embedder()
        res_b = self.client.post(
            "/api/investigations/orchestrate",
            json={
                "question": "Why did the average score decrease in September, and do the notes mention a procedure change?",
                "connection_id": str(self.conn_id),
                "document_ids": [str(self.doc_id)],
            },
        )
        self.assertEqual(res_b.status_code, 200, res_b.text)
        body_b = res_b.json()
        self.assertEqual(body_b["status"], "partially_completed")
        self.assertIsNone(body_b["query_execution_id"])
        self.assertEqual(len(body_b["cited_chunk_ids"]), 1)
        self.assertTrue(any("Unverified document chunk IDs" in l for l in body_b["limitations"]))
        self.assertTrue(any("SQL investigation failed" in l for l in body_b["limitations"]))

        # Scenario E edge case: report already at attempt_count == MAX_STEP_ATTEMPTS before resume
        inv_b_id = uuid.UUID(body_b["investigation_id"])
        with self.TestingSessionLocal() as db:
            rep_step = db.execute(
                select(InvestigationStep).where(
                    InvestigationStep.investigation_id == inv_b_id,
                    InvestigationStep.step_key == "report",
                )
            ).scalar_one()
            rep_step.attempt_count = MAX_STEP_ATTEMPTS
            db.commit()

        reuse_emb = _NovaLabP12Embedder()
        rebuild_llm = _StubOrchestrationLLM(sql=sql_ok)
        fastapi_app.dependency_overrides[get_orchestration_llm_provider] = lambda: rebuild_llm
        fastapi_app.dependency_overrides[get_orchestration_embedding_provider] = lambda: reuse_emb

        res_e = self.client.post(f"/api/investigations/{inv_b_id}/resume")
        self.assertEqual(res_e.status_code, 200, res_e.text)
        body_e = res_e.json()
        self.assertEqual(body_e["status"], "completed")
        self.assertIsNotNone(body_e["query_execution_id"])
        self.assertEqual(len(body_e["cited_chunk_ids"]), 1)
        self.assertEqual(reuse_emb.calls, 0)
        self.assertEqual(rebuild_llm.sql_calls, 1)

        # Repeated resume on completed investigation does not re-execute SQL or embeddings
        res_e2 = self.client.post(f"/api/investigations/{inv_b_id}/resume")
        self.assertEqual(res_e2.status_code, 200)
        self.assertEqual(reuse_emb.calls, 0)
        self.assertEqual(rebuild_llm.sql_calls, 1)

    def test_retry_budget_abuse_prevention_and_cross_scope_citation_rejection(self):
        sql_ok = f"SELECT month, group_name, avg_score FROM {self.schema}.scores ORDER BY month"

        # 1. Test B: Repeated resume without new upstream completion cannot bypass MAX_STEP_ATTEMPTS
        # Simulate SQL failing with a retryable error (exhausts attempt_count == 2) while doc_retrieve succeeds,
        # AND mark report failed at attempt_count == 2. Subsequent resume with SQL still exhausted must NOT
        # grant a fresh retry budget to report.
        llm_timeout = _StubOrchestrationLLM(sql=sql_ok, fail_sql_times=10, fail_category="timeout")
        fastapi_app.dependency_overrides[get_orchestration_llm_provider] = lambda: llm_timeout
        fastapi_app.dependency_overrides[get_orchestration_embedding_provider] = lambda: _NovaLabP12Embedder()
        res_init = self.client.post(
            "/api/investigations/orchestrate",
            json={
                "question": "Why did the average score decrease in September, and do the notes mention a procedure change?",
                "connection_id": str(self.conn_id),
                "document_ids": [str(self.doc_id)],
            },
        )
        self.assertEqual(res_init.status_code, 200)
        inv_id = uuid.UUID(res_init.json()["investigation_id"])

        with self.TestingSessionLocal() as db:
            rep = db.execute(
                select(InvestigationStep).where(
                    InvestigationStep.investigation_id == inv_id,
                    InvestigationStep.step_key == "report",
                )
            ).scalar_one()
            rep.status = "failed"
            rep.attempt_count = MAX_STEP_ATTEMPTS
            db.commit()

        res_again = self.client.post(f"/api/investigations/{inv_id}/resume")
        self.assertEqual(res_again.status_code, 200)
        # Neither sql_exec (already at 2) nor report (already at 2, no new upstream) ran again
        sql_step = [s for s in res_again.json()["steps"] if s["step_key"] == "sql_exec"][0]
        rep_step = [s for s in res_again.json()["steps"] if s["step_key"] == "report"][0]
        self.assertEqual(sql_step["attempt_count"], MAX_STEP_ATTEMPTS)
        self.assertEqual(rep_step["attempt_count"], MAX_STEP_ATTEMPTS)
        self.assertEqual(rep_step["status"], "failed")

        # 2. Tests G, H, I: Cross-investigation, cross-document, fabricated, and duplicate citations
        # Upload a second independent document whose chunk exists in PostgreSQL but is outside current scope
        with self.TestingSessionLocal() as db:
            from starlette.datastructures import UploadFile as StarletteUploadFile
            from app.models.document_chunk import DocumentChunk
            other_doc = upload_and_ingest_document(
                db,
                upload_file=StarletteUploadFile(
                    filename="other_secret_doc.txt",
                    file=BytesIO(b"Other document chunk that must never be cited out of scope."),
                ),
                embedding_provider=_NovaLabP12Embedder(),
                storage_dir=self.doc_dir,
                owner_id=self.test_user_id,
            )
            other_chunk_id = str(
                db.execute(
                    select(DocumentChunk.id).where(DocumentChunk.document_id == other_doc.id)
                ).scalar_one()
            )

        class _CrossScopeCitationLLM(_StubOrchestrationLLM):
            def synthesize_combined_investigation(self, *, question: str, evidence_json: str):
                payload = json.loads(evidence_json)
                docs = payload.get("document_evidence", [])
                valid_cid = docs[0]["chunk_id"]
                sql_id = payload["sql_evidence"].get("query_execution_id")
                return LLMResult(
                    parsed=CombinedSynthesisOutput(
                        summary="Combined synthesis.",
                        cited_query_execution_ids=[sql_id] if sql_id else [],
                        # Valid + duplicate valid + real cross-doc/cross-inv chunk + fabricated UUID
                        cited_chunk_ids=[valid_cid, valid_cid, other_chunk_id, str(uuid.uuid4())],
                    ),
                    usage=self._usage(),
                )

            def answer_from_documents(self, *, question: str, passages_json: str):
                passages = json.loads(passages_json)
                valid_cid = passages[0]["chunk_id"]
                return LLMResult(
                    parsed=RAGAnswerOutput(
                        answer="Partial document-only answer.",
                        insufficient_evidence=False,
                        cited_chunk_ids=[valid_cid, valid_cid, other_chunk_id, str(uuid.uuid4())],
                    ),
                    usage=self._usage(),
                )

        # Normal combined path (Test I - normal)
        fastapi_app.dependency_overrides[get_orchestration_llm_provider] = lambda: _CrossScopeCitationLLM(sql=sql_ok)
        res_comb = self.client.post(
            "/api/investigations/orchestrate",
            json={
                "question": "Why did the average score decrease in September, and do the notes mention a procedure change?",
                "connection_id": str(self.conn_id),
                "document_ids": [str(self.doc_id)],
            },
        )
        self.assertEqual(res_comb.status_code, 200)
        comb_body = res_comb.json()
        self.assertEqual(comb_body["status"], "completed")
        self.assertEqual(len(comb_body["cited_chunk_ids"]), 1)
        self.assertNotIn(other_chunk_id, comb_body["cited_chunk_ids"])
        self.assertTrue(any("Unverified document chunk IDs" in l for l in comb_body["limitations"]))

        # Partial document-only path (Test I - partial)
        fastapi_app.dependency_overrides[get_orchestration_llm_provider] = lambda: _CrossScopeCitationLLM(
            sql=sql_ok, fail_sql_times=5, fail_category="billing_quota_exceeded"
        )
        res_part = self.client.post(
            "/api/investigations/orchestrate",
            json={
                "question": "Why did the average score decrease in September, and do the notes mention a procedure change?",
                "connection_id": str(self.conn_id),
                "document_ids": [str(self.doc_id)],
            },
        )
        self.assertEqual(res_part.status_code, 200)
        part_body = res_part.json()
        self.assertEqual(part_body["status"], "partially_completed")
        self.assertEqual(len(part_body["cited_chunk_ids"]), 1)
        self.assertNotIn(other_chunk_id, part_body["cited_chunk_ids"])
        self.assertTrue(any("Unverified document chunk IDs" in l for l in part_body["limitations"]))

    def test_plan_endpoint_preserves_report_payload_and_clarifications(self):
        # 1. Clarification-required route persists clarification_questions & limitations in GET /plan
        r_clar = self.client.post(
            "/api/investigations/orchestrate",
            json={"question": "What happened?", "connection_id": str(self.conn_id)},
        )
        self.assertEqual(r_clar.status_code, 200)
        clar_id = r_clar.json()["investigation_id"]
        p_clar = self.client.get(f"/api/investigations/{clar_id}/plan")
        self.assertEqual(p_clar.status_code, 200)
        p_clar_body = p_clar.json()
        self.assertEqual(p_clar_body["status"], "clarification_required")
        self.assertTrue(len(p_clar_body["clarification_questions"]) >= 1)
        self.assertTrue(len(p_clar_body["limitations"]) >= 1)

        # 2. Document-only route persists summary & cited_chunk_ids in GET /plan
        class _DocOnlyLLM(_StubOrchestrationLLM):
            def answer_from_documents(self, *, question: str, passages_json: str):
                passages = json.loads(passages_json)
                return LLMResult(
                    parsed=RAGAnswerOutput(
                        answer="Persisted doc-only summary.",
                        insufficient_evidence=False,
                        cited_chunk_ids=[passages[0]["chunk_id"]],
                    ),
                    usage=self._usage(),
                )

        fastapi_app.dependency_overrides[get_orchestration_llm_provider] = lambda: _DocOnlyLLM(sql="")
        fastapi_app.dependency_overrides[get_orchestration_embedding_provider] = lambda: _NovaLabP12Embedder()
        r_doc = self.client.post(
            "/api/investigations/orchestrate",
            json={
                "question": "What do the uploaded documents say about the September procedure?",
                "document_ids": [str(self.doc_id)],
            },
        )
        self.assertEqual(r_doc.status_code, 200)
        doc_inv_id = r_doc.json()["investigation_id"]
        p_doc = self.client.get(f"/api/investigations/{doc_inv_id}/plan")
        self.assertEqual(p_doc.status_code, 200)
        p_doc_body = p_doc.json()
        self.assertEqual(p_doc_body["summary"], "Persisted doc-only summary.")
        self.assertEqual(len(p_doc_body["cited_chunk_ids"]), 1)

    def test_lease_recovery_stale_worker_and_automatic_phase14_verification(self):
        from datetime import datetime, timedelta, timezone
        import threading
        from app.models.evidence_verification import VerificationRun
        from app.models.investigation import Investigation
        from app.models.investigation_step import InvestigationStep
        from app.services import investigation_executor as exec_svc

        sql_ok = f"SELECT group_name, AVG(avg_score)::float8 AS avg_score FROM {self.schema}.scores GROUP BY group_name"
        fastapi_app.dependency_overrides[get_orchestration_llm_provider] = lambda: _StubOrchestrationLLM(sql=sql_ok)
        fastapi_app.dependency_overrides[get_orchestration_embedding_provider] = lambda: _NovaLabP12Embedder()

        # 1. Orchestrate SQL investigation -> automatic Phase 14 verification runs & persists VerificationRun
        r1 = self.client.post(
            "/api/investigations/orchestrate",
            json={
                "connection_id": str(self.conn_id),
                "question": "Compare yield_pct by group_name in the database",
            },
        )
        self.assertEqual(r1.status_code, 200, r1.text)
        inv_id = uuid.UUID(r1.json()["investigation_id"])
        self.assertEqual(r1.json()["status"], "completed")

        ver_get = self.client.get(f"/api/investigations/{inv_id}/verification")
        self.assertEqual(ver_get.status_code, 200, ver_get.text)
        self.assertGreaterEqual(len(ver_get.json()["verification_runs"]), 1)
        initial_vr_count = len(ver_get.json()["verification_runs"])

        # Repeated resume on completed investigation does not duplicate VerificationRun
        r_rep = self.client.post(f"/api/investigations/{inv_id}/resume")
        self.assertEqual(r_rep.status_code, 200)
        self.assertEqual(len(self.client.get(f"/api/investigations/{inv_id}/verification").json()["verification_runs"]), initial_vr_count)

        # 2. Simulate active lease -> resume blocked with 409 Conflict
        with self.TestingSessionLocal() as db:
            inv = db.get(Investigation, inv_id)
            inv.status = "running"
            inv.lease_owner = "worker:active"
            inv.lease_expires_at = datetime.now(timezone.utc) + timedelta(seconds=60)
            db.commit()
        self.assertEqual(self.client.post(f"/api/investigations/{inv_id}/resume").status_code, 409)

        # 3. Stale worker loses ownership when trying to renew after another worker took lease
        with self.TestingSessionLocal() as db:
            with self.assertRaises(exec_svc.InvestigationConflictError):
                exec_svc._renew_or_verify_lease(db, investigation_id=inv_id, lease_owner="worker:stale_other")

        # 4. Simulate expired lease with a mid-step 'running' step (worker crashed before persistence)
        with self.TestingSessionLocal() as db:
            inv = db.get(Investigation, inv_id)
            inv.status = "running"
            inv.lease_owner = "worker:crashed"
            inv.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
            steps = list(
                db.execute(
                    select(InvestigationStep)
                    .where(InvestigationStep.investigation_id == inv_id)
                    .order_by(InvestigationStep.sequence_order.asc())
                )
                .scalars()
                .all()
            )
            # Mark last step ('report') as crashed in 'running' while keeping earlier 'sql_exec' completed
            steps[-1].status = "running"
            steps[-1].result_ref_json = None
            steps[-1].attempt_count = 1
            db.commit()

        # Concurrent recovery attempt: two workers race on expired lease -> exactly one succeeds, one gets 409
        barrier = threading.Barrier(2, timeout=10)
        codes: list[int] = []
        lock = threading.Lock()

        def recover_worker():
            with self.TestingSessionLocal() as db:
                barrier.wait()
                try:
                    out = exec_svc.resume_investigation(
                        db,
                        inv_id,
                        llm_provider=_StubOrchestrationLLM(sql=sql_ok),
                        embedding_provider=_NovaLabP12Embedder(),
                        owner_id=self.test_user_id,
                    )
                    with lock:
                        codes.append(200 if out.status == "completed" else 500)
                except exec_svc.InvestigationConflictError:
                    db.rollback()
                    with lock:
                        codes.append(409)

        t1 = threading.Thread(target=recover_worker)
        t2 = threading.Thread(target=recover_worker)
        t1.start()
        t2.start()
        t1.join(timeout=15)
        t2.join(timeout=15)
        self.assertEqual(sorted(codes), [200, 409], f"Expected [200, 409], got {codes}")

        # 5. If automatic deterministic verification returns contradicted/unsupported, investigation is marked failed
        from app.schemas.verification import InvestigationVerificationResponse
        with patch(
            "app.services.claim_verification.verify_investigation_findings",
            return_value=InvestigationVerificationResponse(
                investigation_id=inv_id,
                overall_status="contradicted",
                findings=[],
                verification_runs=[],
                evidence_records=[],
                limitations=[],
            ),
        ):
            r_fail_ver = self.client.post(
                "/api/investigations/orchestrate",
                json={
                    "connection_id": str(self.conn_id),
                    "question": "Compare yield_pct by group_name in the database",
                },
            )
        self.assertEqual(r_fail_ver.status_code, 200)
        self.assertEqual(r_fail_ver.json()["status"], "failed")
        self.assertEqual(r_fail_ver.json()["error_category"], "verification_failed")

    def test_expired_lease_self_fencing_sweeper_and_cancelled_fencing(self):
        from datetime import datetime, timedelta, timezone
        from app.models.investigation import Investigation
        from app.models.investigation_step import InvestigationStep
        from app.services import investigation_executor as exec_svc

        sql_ok = f"SELECT group_name, AVG(avg_score)::float8 AS avg_score FROM {self.schema}.scores GROUP BY group_name"
        fastapi_app.dependency_overrides[get_orchestration_llm_provider] = lambda: _StubOrchestrationLLM(sql=sql_ok)
        fastapi_app.dependency_overrides[get_orchestration_embedding_provider] = lambda: _NovaLabP12Embedder()

        r1 = self.client.post(
            "/api/investigations/orchestrate",
            json={
                "connection_id": str(self.conn_id),
                "question": "Compare yield_pct by group_name in the database",
            },
        )
        self.assertEqual(r1.status_code, 200, r1.text)
        inv_id = uuid.UUID(r1.json()["investigation_id"])

        base_now = datetime.now(timezone.utc)
        # 1. Worker holds an expired lease -> _renew_or_verify_lease must self-fence even before another worker claims it
        with self.TestingSessionLocal() as db:
            inv = db.get(Investigation, inv_id)
            inv.status = "running"
            inv.lease_owner = "worker:slow"
            inv.lease_expires_at = base_now - timedelta(seconds=5)
            steps = list(
                db.execute(
                    select(InvestigationStep)
                    .where(InvestigationStep.investigation_id == inv_id)
                    .order_by(InvestigationStep.sequence_order.asc())
                )
                .scalars()
                .all()
            )
            steps[-1].status = "running"
            steps[-1].result_ref_json = None
            db.commit()

            with self.assertRaises(exec_svc.InvestigationConflictError):
                exec_svc._renew_or_verify_lease(
                    db,
                    investigation_id=inv_id,
                    lease_owner="worker:slow",
                    now=base_now,
                )

            # 2. Stale lease sweeper marks expired running investigation & step as interrupted_by_crash
            recovered = exec_svc.recover_stale_running_investigations(db, now=base_now)
            self.assertIn(inv_id, recovered)
            # Sweeper is idempotent
            self.assertEqual(exec_svc.recover_stale_running_investigations(db, now=base_now), [])

            inv = db.get(Investigation, inv_id)
            self.assertEqual(inv.status, "failed")
            self.assertEqual(inv.error_category, "interrupted_by_crash")
            self.assertIsNone(inv.lease_owner)
            self.assertIsNone(inv.lease_expires_at)

        # 3. Resuming after sweeper recovery completes cleanly from checkpoint
        r_res = self.client.post(f"/api/investigations/{inv_id}/resume")
        self.assertEqual(r_res.status_code, 200, r_res.text)
        self.assertEqual(r_res.json()["status"], "completed")

        # 4. Cancelled investigation is fenced from resume
        with self.TestingSessionLocal() as db:
            inv = db.get(Investigation, inv_id)
            inv.status = "cancelled"
            db.commit()
        r_cancel = self.client.post(f"/api/investigations/{inv_id}/resume")
        self.assertEqual(r_cancel.status_code, 409)

        # 5. Stale worker cannot finalize investigation after another worker takes over lease
        with self.TestingSessionLocal() as db:
            inv = db.get(Investigation, inv_id)
            inv.status = "running"
            inv.lease_owner = "worker:new_owner"
            inv.lease_expires_at = datetime.now(timezone.utc) + timedelta(seconds=60)
            steps = list(
                db.execute(
                    select(InvestigationStep)
                    .where(InvestigationStep.investigation_id == inv_id)
                    .order_by(InvestigationStep.sequence_order.asc())
                )
                .scalars()
                .all()
            )
            steps[-1].status = "completed"
            steps[-1].result_ref_json = {"summary": "New owner report"}
            db.commit()
            with self.assertRaises(exec_svc.InvestigationConflictError):
                exec_svc._run_steps_with_checkpoints(
                    db,
                    inv=inv,
                    llm_provider=_StubOrchestrationLLM(sql=sql_ok),
                    embedding_provider=_NovaLabP12Embedder(),
                    lease_owner="worker:stale_takeover",
                    recovered_from_crash=False,
                )
            db.expire_all()
            inv_after = db.get(Investigation, inv_id)
            self.assertEqual(inv_after.lease_owner, "worker:new_owner")
            self.assertEqual(inv_after.status, "running")



if __name__ == "__main__":
    unittest.main()
