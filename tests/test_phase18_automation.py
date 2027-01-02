from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.request
import uuid

from cryptography.fernet import Fernet
from sqlalchemy import text

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.automation import (
    get_automation_embedding_provider,
    get_automation_llm_provider,
)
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
from app.models.auth import User
from app.models.automation import (
    AutomationCredential,
    AutomationExecution,
    AutomationIdempotencyKey,
    MetricMonitor,
)
from app.models.connection import DatabaseConnection
from app.schemas.automation import AutomationCredentialCreateRequest, RunMonitorRequest
from app.services import automation as automation_service
from app.services import document_storage
from app.services.automation import (
    AutomationError,
    _evaluate_anomaly,
    _validate_webhook_url,
    cron_matches_datetime,
)
from app.services.crypto import encrypt_secret
from app.services.embedding_service import EmbeddingBatchResult, EmbeddingProvider
from app.services.schema_metadata import refresh_connection_schema
from app.services.security import hash_password

try:
    from tests.fixtures import DatasetAPITestBase
except ImportError:
    from fixtures import DatasetAPITestBase


class _StubAutoEmbedder(EmbeddingProvider):
    provider_name = "stub-p18"
    model_name = "text-embedding-3-small"
    dimensions = 1536

    def embed_texts(self, texts: list[str]) -> EmbeddingBatchResult:
        return EmbeddingBatchResult(
            vectors=[[0.9] + [0.05] * (self.dimensions - 1) for _ in texts],
            model=self.model_name,
            dimensions=self.dimensions,
            total_tokens=10,
        )


class _StubAutoLLM(LLMProvider):
    provider_name = "stub-p18"

    def __init__(self, sql: str):
        self._sql = sql

    def _usage(self):
        return LLMUsage(
            provider="stub-p18",
            model="gpt-4o-mini",
            input_tokens=10,
            output_tokens=10,
            total_tokens=20,
            latency_ms=1,
        )

    def interpret_question(self, *, question: str, context_summary: str | None = None):
        return LLMResult(
            parsed=QuestionInterpretationOutput(intent="metric_investigation", is_answerable=True),
            usage=self._usage(),
        )

    def generate_sql(self, **kwargs):
        return LLMResult(
            parsed=SQLGenerationOutput(status="generated", sql=self._sql, parameters=[]),
            usage=self._usage(),
        )

    def explain_results(self, **kwargs):
        return LLMResult(
            parsed=ResultExplanationOutput(
                explanation="Observed average metric value exceeded threshold."
            ),
            usage=self._usage(),
        )


class TestPhase18AutomationUnit(unittest.TestCase):
    def test_anomaly_evaluation_rules(self):
        self.assertTrue(
            _evaluate_anomaly(
                observed=85.0,
                baseline=50.0,
                comparison_method="upper_threshold",
                threshold=80.0,
                direction="above",
            )[0]
        )
        self.assertFalse(
            _evaluate_anomaly(
                observed=75.0,
                baseline=50.0,
                comparison_method="upper_threshold",
                threshold=80.0,
                direction="above",
            )[0]
        )
        self.assertTrue(
            _evaluate_anomaly(
                observed=20.0,
                baseline=50.0,
                comparison_method="lower_threshold",
                threshold=30.0,
                direction="below",
            )[0]
        )
        self.assertTrue(
            _evaluate_anomaly(
                observed=150.0,
                baseline=100.0,
                comparison_method="pct_change",
                threshold=25.0,
                direction="above",
            )[0]
        )

    def test_ssrf_webhook_validation_in_production(self):
        with patch.object(settings, "APP_ENV", "production"), patch.object(
            settings, "AUTOMATION_ALLOW_LOCALHOST_WEBHOOKS", False
        ):
            for bad_url in [
                "http://127.0.0.1:5678/hook",
                "http://localhost:8080/hook",
                "http://host.docker.internal:8000/hook",
                "ftp://example.com/hook",
                "https://user:pass@example.com/hook",
            ]:
                with self.assertRaises(AutomationError):
                    _validate_webhook_url(bad_url)


class TestPhase18AutomationAPIAndE2E(unittest.TestCase, DatasetAPITestBase):
    @classmethod
    def setUpClass(cls):
        if not settings.DATAPILOT_ENCRYPTION_KEY:
            import os

            key = Fernet.generate_key().decode("ascii")
            os.environ["DATAPILOT_ENCRYPTION_KEY"] = key
            settings.DATAPILOT_ENCRYPTION_KEY = key
        cls.init_test_database()
        cls.schema = f"novalab_p18_{uuid.uuid4().hex[:8]}"
        cls.conn_id = uuid.uuid4()
        cls.user_b_id = uuid.uuid4()
        with cls.engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA {cls.schema}"))
            conn.execute(
                text(
                    f"""
                    CREATE TABLE {cls.schema}.metrics (
                        id SERIAL PRIMARY KEY,
                        batch_name TEXT NOT NULL,
                        error_rate DOUBLE PRECISION NOT NULL
                    )
                    """
                )
            )
            for idx, rate in enumerate([10.0, 20.0, 60.0, 70.0], start=1):
                conn.execute(
                    text(
                        f"INSERT INTO {cls.schema}.metrics (batch_name, error_rate) VALUES (:b, :r)"
                    ),
                    {"b": f"batch_{idx}", "r": rate},
                )
        with cls.TestingSessionLocal() as db:
            u = cls.engine.url
            db.add(
                DatabaseConnection(
                    id=cls.conn_id,
                    name=f"NovaLab P18 {cls.schema}",
                    owner_id=cls.test_user_id,
                    host=u.host or "localhost",
                    port=u.port or 5432,
                    database_name=u.database or "datapilot_test",
                    username=u.username or "postgres",
                    encrypted_password=encrypt_secret(u.password or ""),
                    execution_username=u.username or "postgres",
                    encrypted_execution_password=encrypt_secret(u.password or ""),
                    ssl_mode="disable",
                )
            )
            db.add(
                User(
                    id=cls.user_b_id,
                    email=f"p18_user_b_{uuid.uuid4().hex[:6]}@example.com",
                    password_hash=hash_password("StrongPass123!"),
                    display_name="Phase 18 User B",
                    role="analyst",
                    is_active=True,
                )
            )
            db.commit()
            refresh_connection_schema(db, cls.conn_id)

    @classmethod
    def tearDownClass(cls):
        fastapi_app.dependency_overrides.clear()
        with cls.engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {cls.schema} CASCADE"))
        with cls.TestingSessionLocal() as db:
            db.query(AutomationExecution).filter(
                AutomationExecution.owner_id.in_([cls.test_user_id, cls.user_b_id])
            ).delete(synchronize_session=False)
            db.query(MetricMonitor).filter(
                MetricMonitor.owner_id.in_([cls.test_user_id, cls.user_b_id])
            ).delete(synchronize_session=False)
            db.query(AutomationCredential).filter(
                AutomationCredential.owner_id.in_([cls.test_user_id, cls.user_b_id])
            ).delete(synchronize_session=False)
            db.query(DatabaseConnection).filter(DatabaseConnection.id == cls.conn_id).delete(
                synchronize_session=False
            )
            db.query(User).filter(User.id == cls.user_b_id).delete(synchronize_session=False)
            db.commit()
        cls.teardown_test_database()

    def test_credential_lifecycle_scopes_revocation_expiry_and_cross_user_isolation(self):
        # Create credential via authenticated session UI endpoint
        res = self.client.post(
            "/api/automation/credentials",
            json={
                "name": "n8n-worker-1",
                "scopes": ["automation:execute", "investigations:create"],
                "expires_in_days": 30,
            },
        )
        self.assertEqual(res.status_code, 201, res.text)
        body = res.json()
        token = body["plaintext_token"]
        cred_id = body["credential"]["id"]
        self.assertTrue(token.startswith("dp_auto_"))
        # Plaintext never returned on list
        list_res = self.client.get("/api/automation/credentials")
        self.assertEqual(list_res.status_code, 200)
        self.assertNotIn(token, list_res.text)

        # Unauthenticated machine call rejected (401)
        unauth = self.client.post(f"/api/automation/run-monitor/{uuid.uuid4()}")
        self.assertEqual(unauth.status_code, 401)

        # Insufficient scope rejected (403) when calling document ingestion
        bad_scope = self.client.post(
            "/api/automation/documents",
            headers={"X-Automation-Token": token},
            files={"file": ("note.txt", b"hello", "text/plain")},
        )
        self.assertEqual(bad_scope.status_code, 403)

        # Rotate credential invalidates old token
        rot_res = self.client.post(f"/api/automation/credentials/{cred_id}/rotate")
        self.assertEqual(rot_res.status_code, 200)
        new_token = rot_res.json()["plaintext_token"]
        self.assertNotEqual(new_token, token)
        old_rejected = self.client.post(
            f"/api/automation/run-monitor/{uuid.uuid4()}",
            headers={"X-Automation-Token": token},
        )
        self.assertEqual(old_rejected.status_code, 401)

        # Expired credential rejected (401)
        with self.TestingSessionLocal() as db:
            cred_row = db.get(AutomationCredential, uuid.UUID(cred_id))
            cred_row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
            db.commit()
        exp_rejected = self.client.post(
            f"/api/automation/run-monitor/{uuid.uuid4()}",
            headers={"X-Automation-Token": new_token},
        )
        self.assertEqual(exp_rejected.status_code, 401)

        # Restore expiry then revoke -> rejected (401)
        with self.TestingSessionLocal() as db:
            cred_row = db.get(AutomationCredential, uuid.UUID(cred_id))
            cred_row.expires_at = datetime.now(timezone.utc) + timedelta(days=10)
            db.commit()
        rev_res = self.client.post(f"/api/automation/credentials/{cred_id}/revoke")
        self.assertEqual(rev_res.status_code, 200)
        rev_rejected = self.client.post(
            f"/api/automation/run-monitor/{uuid.uuid4()}",
            headers={"X-Automation-Token": new_token},
        )
        self.assertEqual(rev_rejected.status_code, 401)

        # User B cannot access User A's credential
        with self.TestingSessionLocal() as db:
            user_b_cred, user_b_tok = automation_service.create_automation_credential(
                db,
                owner_id=self.user_b_id,
                payload=AutomationCredentialCreateRequest(
                    name="user-b-cred",
                    scopes=["automation:execute", "investigations:create", "reports:read", "investigations:read"],
                ),
            )
            # User A cannot revoke User B's credential (404)
            cross_rev = self.client.post(f"/api/automation/credentials/{user_b_cred.id}/revoke")
            self.assertEqual(cross_rev.status_code, 404)
            self.assertTrue(user_b_tok.startswith("dp_auto_"))

    def test_scheduled_metric_no_anomaly_anomaly_idempotency_webhook_and_docs(self):
        # Start controlled local webhook receiver
        received_webhooks: list[dict] = []

        class _HookHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                received_webhooks.append(json.loads(raw.decode("utf-8")))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"ok":true}')

            def log_message(self, format, *args):
                return

        server = HTTPServer(("127.0.0.1", 0), _HookHandler)
        hook_url = f"http://127.0.0.1:{server.server_address[1]}/webhook"
        th = threading.Thread(target=server.serve_forever, daemon=True)
        th.start()

        tmp_doc_dir = Path(tempfile.mkdtemp(prefix="p18_auto_docs_"))
        try:
            fastapi_app.dependency_overrides[get_automation_llm_provider] = lambda: _StubAutoLLM(
                sql=f"SELECT batch_name, error_rate FROM {self.schema}.metrics ORDER BY id"
            )
            fastapi_app.dependency_overrides[get_automation_embedding_provider] = lambda: _StubAutoEmbedder()

            cred_res = self.client.post(
                "/api/automation/credentials",
                json={
                    "name": "n8n-e2e-cred",
                    "scopes": [
                        "automation:execute",
                        "investigations:create",
                        "investigations:read",
                        "reports:read",
                        "documents:create",
                        "documents:read",
                    ],
                    "expires_in_days": 30,
                },
            )
            self.assertEqual(cred_res.status_code, 201)
            tok = cred_res.json()["plaintext_token"]

            # 1. Create monitor with high threshold (AVG=40.0 <= 90.0 -> no_anomaly)
            mon_ok = self.client.post(
                "/api/automation/monitors",
                json={
                    "connection_id": str(self.conn_id),
                    "name": "Error Rate Normal Check",
                    "metric_name": "avg_error_rate",
                    "schema_name": self.schema,
                    "table_name": "metrics",
                    "value_column": "error_rate",
                    "aggregation": "avg",
                    "comparison_method": "upper_threshold",
                    "threshold_value": 90.0,
                    "question_template": "Why did {metric_name} reach {observed_value}?",
                    "notification_webhook_url": hook_url,
                },
            )
            self.assertEqual(mon_ok.status_code, 201, mon_ok.text)
            mon_ok_id = mon_ok.json()["id"]

            run_ok = self.client.post(
                f"/api/automation/run-monitor/{mon_ok_id}",
                headers={"X-Automation-Token": tok, "Idempotency-Key": "p18-ok-1"},
                json={"trigger_type": "schedule"},
            )
            self.assertEqual(run_ok.status_code, 200, run_ok.text)
            d_ok = run_ok.json()
            self.assertEqual(d_ok["status"], "no_anomaly")
            self.assertFalse(d_ok["anomaly_detected"])
            self.assertAlmostEqual(d_ok["observed_value"], 40.0, places=3)
            self.assertIsNone(d_ok["investigation_id"])

            # 2. Create monitor with threshold 30.0 (AVG=40.0 > 30.0 -> qualifying anomaly)
            mon_anom = self.client.post(
                "/api/automation/monitors",
                json={
                    "connection_id": str(self.conn_id),
                    "name": "Error Rate Anomaly Check",
                    "metric_name": "avg_error_rate",
                    "schema_name": self.schema,
                    "table_name": "metrics",
                    "value_column": "error_rate",
                    "aggregation": "avg",
                    "comparison_method": "upper_threshold",
                    "threshold_value": 30.0,
                    "question_template": "Investigate why {metric_name} reached {observed_value} above {threshold_value}",
                    "notification_webhook_url": hook_url,
                },
            )
            self.assertEqual(mon_anom.status_code, 201, mon_anom.text)
            mon_anom_id = mon_anom.json()["id"]

            run_anom = self.client.post(
                f"/api/automation/run-monitor/{mon_anom_id}",
                headers={"X-Automation-Token": tok, "Idempotency-Key": "p18-anom-1"},
                json={"trigger_type": "schedule", "n8n_execution_id": "n8n-exec-42"},
            )
            self.assertEqual(run_anom.status_code, 200, run_anom.text)
            d_anom = run_anom.json()
            self.assertTrue(d_anom["anomaly_detected"])
            self.assertEqual(d_anom["status"], "completed")
            self.assertIsNotNone(d_anom["investigation_id"])
            self.assertFalse(d_anom["idempotent_replay"])

            # Idempotent replay returns same investigation_id without launching a second one
            replay = self.client.post(
                f"/api/automation/run-monitor/{mon_anom_id}",
                headers={"X-Automation-Token": tok, "Idempotency-Key": "p18-anom-1"},
                json={"trigger_type": "schedule", "n8n_execution_id": "n8n-exec-42"},
            )
            self.assertEqual(replay.status_code, 200)
            self.assertTrue(replay.json()["idempotent_replay"])
            self.assertEqual(replay.json()["investigation_id"], d_anom["investigation_id"])

            # Conflicting payload with same idempotency key -> 409
            conflict = self.client.post(
                f"/api/automation/run-monitor/{mon_anom_id}",
                headers={"X-Automation-Token": tok, "Idempotency-Key": "p18-anom-1"},
                json={"trigger_type": "webhook"},
            )
            self.assertEqual(conflict.status_code, 409)

            # Retrieve persisted report and deliver to local test webhook
            rep_res = self.client.get(
                f"/api/automation/investigations/{d_anom['investigation_id']}/report",
                headers={"X-Automation-Token": tok},
            )
            self.assertEqual(rep_res.status_code, 200)
            report = rep_res.json()
            self.assertTrue(report["is_terminal"])
            self.assertEqual(report["status"], "completed")

            req = urllib.request.Request(
                hook_url,
                data=json.dumps(report).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
            self.assertEqual(len(received_webhooks), 1)
            self.assertEqual(received_webhooks[0]["investigation_id"], d_anom["investigation_id"])

            # Recording notification failure does NOT overwrite completed investigation status
            notif_res = self.client.post(
                f"/api/automation/executions/{d_anom['execution_id']}/notification",
                headers={"X-Automation-Token": tok},
                json={"notification_status": "failed", "retry_count": 3, "error_message": "Simulated webhook timeout"},
            )
            self.assertEqual(notif_res.status_code, 200)
            self.assertEqual(notif_res.json()["status"], "completed")
            self.assertEqual(notif_res.json()["notification_status"], "failed")

            # 3. Document ingestion via automation + idempotent replay
            with patch.object(document_storage, "DOCUMENT_UPLOAD_DIR", tmp_doc_dir), patch(
                "app.services.document_ingestion.DOCUMENT_UPLOAD_DIR", tmp_doc_dir
            ):
                doc_res = self.client.post(
                    "/api/automation/documents",
                    headers={"X-Automation-Token": tok, "Idempotency-Key": "p18-doc-1"},
                    files={"file": ("auto_note.txt", b"Line B calibration drift observed.", "text/plain")},
                    data={"title": "Automated Note"},
                )
                self.assertEqual(doc_res.status_code, 201, doc_res.text)
                self.assertEqual(doc_res.json()["status"], "completed")
                self.assertFalse(doc_res.json()["idempotent_replay"])

                doc_replay = self.client.post(
                    "/api/automation/documents",
                    headers={"X-Automation-Token": tok, "Idempotency-Key": "p18-doc-1"},
                    files={"file": ("auto_note.txt", b"Line B calibration drift observed.", "text/plain")},
                    data={"title": "Automated Note"},
                )
                self.assertEqual(doc_replay.status_code, 201)
                self.assertTrue(doc_replay.json()["idempotent_replay"])
                self.assertEqual(doc_replay.json()["document_id"], doc_res.json()["document_id"])

                # Different file content with same filename/title & Idempotency-Key -> 409 conflict
                doc_conflict = self.client.post(
                    "/api/automation/documents",
                    headers={"X-Automation-Token": tok, "Idempotency-Key": "p18-doc-1"},
                    files={"file": ("auto_note.txt", b"DIFFERENT content!", "text/plain")},
                    data={"title": "Automated Note"},
                )
                self.assertEqual(doc_conflict.status_code, 409)

            # 4. Polling timeout recording
            to_res = self.client.post(
                f"/api/automation/executions/{d_anom['execution_id']}/polling-timeout",
                headers={"X-Automation-Token": tok},
                json={"poll_attempts": 15, "elapsed_seconds": 120},
            )
            self.assertEqual(to_res.status_code, 200)
            self.assertEqual(to_res.json()["status"], "timed_out")
            self.assertEqual(to_res.json()["error_category"], "polling_timeout")

            # 5. Disabled monitor cannot execute (403) and does not appear in due monitors
            self.client.patch(f"/api/automation/monitors/{mon_ok_id}", json={"is_enabled": False})
            dis_res = self.client.post(
                f"/api/automation/run-monitor/{mon_ok_id}",
                headers={"X-Automation-Token": tok},
            )
            self.assertEqual(dis_res.status_code, 403)

            # 6. Execution history lists all executions for owner
            hist = self.client.get("/api/automation/executions")
            self.assertEqual(hist.status_code, 200)
            self.assertGreaterEqual(hist.json()["total"], 3)
        finally:
            server.shutdown()
            server.server_close()

    def test_cron_timezone_due_monitors_and_atomic_pg_concurrency(self):
        # 1. Cron + timezone evaluation (including standard Vixie DOM/DOW OR semantics & DST)
        dt_utc = datetime(2026, 12, 31, 2, 30, tzinfo=timezone.utc)  # 08:00 Asia/Kolkata
        self.assertTrue(cron_matches_datetime("30 2 * * *", dt_utc, "UTC"))
        self.assertTrue(cron_matches_datetime("0 8 * * *", dt_utc, "Asia/Kolkata"))
        self.assertFalse(cron_matches_datetime("0 8 * * *", dt_utc, "UTC"))

        # Both DOM and DOW restricted -> OR semantics (2026-12-31 is Thursday=4, day 31)
        self.assertTrue(cron_matches_datetime("30 2 31 * 1", dt_utc, "UTC"))   # DOM matches, DOW doesn't -> True
        self.assertTrue(cron_matches_datetime("30 2 15 * 4", dt_utc, "UTC"))   # DOW matches, DOM doesn't -> True
        self.assertFalse(cron_matches_datetime("30 2 15 * 1", dt_utc, "UTC"))  # Neither matches -> False
        # One wildcard -> AND semantics
        self.assertTrue(cron_matches_datetime("30 2 31 * *", dt_utc, "UTC"))
        self.assertFalse(cron_matches_datetime("30 2 15 * *", dt_utc, "UTC"))
        # DST transition in America/New_York (2026-03-08 02:00 EST -> 03:00 EDT)
        pre_dst_utc = datetime(2026, 3, 8, 6, 30, tzinfo=timezone.utc)   # 01:30 EST
        post_dst_utc = datetime(2026, 3, 8, 7, 30, tzinfo=timezone.utc)  # 03:30 EDT
        self.assertTrue(cron_matches_datetime("30 1 * * *", pre_dst_utc, "America/New_York"))
        self.assertTrue(cron_matches_datetime("30 3 * * *", post_dst_utc, "America/New_York"))
        self.assertFalse(cron_matches_datetime("30 2 * * *", post_dst_utc, "America/New_York"))

        # Invalid cron / timezone rejected (400)
        bad_cron = self.client.post(
            "/api/automation/monitors",
            json={
                "connection_id": str(self.conn_id),
                "name": "Bad Cron",
                "metric_name": "m",
                "schema_name": self.schema,
                "table_name": "metrics",
                "value_column": "error_rate",
                "threshold_value": 10.0,
                "question_template": "Why did {metric_name} change?",
                "schedule_cron": "invalid-cron",
            },
        )
        self.assertEqual(bad_cron.status_code, 400)

        # Create monitor with "* * * * *" in UTC so it is immediately due
        mon = self.client.post(
            "/api/automation/monitors",
            json={
                "connection_id": str(self.conn_id),
                "name": "Every Minute Monitor",
                "metric_name": "avg_error_rate",
                "schema_name": self.schema,
                "table_name": "metrics",
                "value_column": "error_rate",
                "threshold_value": 99.0,
                "question_template": "Check {metric_name} at {observed_value}",
                "schedule_cron": "* * * * *",
                "timezone": "UTC",
            },
        )
        self.assertEqual(mon.status_code, 201, mon.text)
        mon_id = uuid.UUID(mon.json()["id"])

        cred_res = self.client.post(
            "/api/automation/credentials",
            json={"name": "due-check-cred", "scopes": ["automation:execute", "investigations:create"]},
        )
        tok = cred_res.json()["plaintext_token"]

        due_res = self.client.get("/api/automation/monitors/due", headers={"X-Automation-Token": tok})
        self.assertEqual(due_res.status_code, 200)
        due_ids = [item["monitor_id"] for item in due_res.json()["items"]]
        self.assertIn(str(mon_id), due_ids)

        # Updating schedule to non-matching minute removes it from due
        self.client.patch(f"/api/automation/monitors/{mon_id}", json={"schedule_cron": "59 23 1 1 *"})
        with self.TestingSessionLocal() as db:
            _, due_after = automation_service.get_due_metric_monitors(
                db,
                owner_id=self.test_user_id,
                now_utc=datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc),
            )
            self.assertNotIn(mon_id, [d.monitor_id for d in due_after])

        # Re-enable "* * * * *" for real PostgreSQL concurrency idempotency test
        self.client.patch(f"/api/automation/monitors/{mon_id}", json={"schedule_cron": "* * * * *"})
        conc_key = f"pg-conc-{uuid.uuid4().hex[:8]}"

        def _worker(_idx: int) -> str:
            with self.TestingSessionLocal() as db:
                try:
                    res = automation_service.run_metric_monitor(
                        db,
                        monitor_id=mon_id,
                        owner_id=self.test_user_id,
                        credential_id=None,
                        payload=RunMonitorRequest(trigger_type="schedule"),
                        idempotency_key=conc_key,
                    )
                    return "replay" if res.idempotent_replay else "created"
                except AutomationError as exc:
                    if exc.category == "idempotency_in_progress":
                        return "in_progress"
                    raise

        with ThreadPoolExecutor(max_workers=6) as pool:
            outcomes = list(pool.map(_worker, range(6)))

        self.assertEqual(outcomes.count("created"), 1, f"Expected exactly 1 creation, got {outcomes}")

        # Verify stale in_progress crash recovery returns EXISTING execution (no duplicate side effect)
        crash_key = f"crash-{uuid.uuid4().hex[:8]}"
        with self.TestingSessionLocal() as db:
            req_hash = automation_service._canonical_request_hash(
                {"monitor_id": str(mon_id), "trigger_type": "schedule", "workflow_name": "scheduled_metric_investigation"}
            )
            old_ts = datetime.now(timezone.utc) - timedelta(hours=1)
            existing_exec = AutomationExecution(
                owner_id=self.test_user_id,
                monitor_id=mon_id,
                workflow_name="scheduled_metric_investigation",
                trigger_type="schedule",
                idempotency_key=crash_key,
                correlation_id=f"corr_{uuid.uuid4().hex[:12]}",
                status="no_anomaly",
                anomaly_detected=False,
                observed_value=40.0,
                threshold_value=99.0,
                notification_status="not_configured",
                started_at=old_ts,
                completed_at=old_ts,
                duration_ms=5,
            )
            db.add(existing_exec)
            db.add(
                AutomationIdempotencyKey(
                    owner_id=self.test_user_id,
                    operation="run_monitor",
                    idempotency_key=crash_key,
                    request_hash=req_hash,
                    status="in_progress",
                    response_status=0,
                    response_body_json={},
                    expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                    created_at=old_ts,
                    updated_at=old_ts,
                )
            )
            db.commit()
            recovered = automation_service.run_metric_monitor(
                db,
                monitor_id=mon_id,
                owner_id=self.test_user_id,
                credential_id=None,
                payload=RunMonitorRequest(trigger_type="schedule"),
                idempotency_key=crash_key,
            )
            self.assertEqual(recovered.status, "no_anomaly")
            self.assertEqual(recovered.execution_id, existing_exec.id)
            self.assertTrue(recovered.idempotent_replay)

        # P18-04R: Failed document processing must return 422 and persist status='failed'
        from app.models.document import Document

        fake_doc_id = uuid.uuid4()
        fake_failed_doc = Document(
            id=fake_doc_id,
            owner_id=self.test_user_id,
            original_filename=f"broken_{fake_doc_id.hex[:8]}.pdf",
            storage_key=f"broken_{fake_doc_id.hex[:8]}.pdf",
            mime_type="application/pdf",
            file_extension=".pdf",
            file_size_bytes=128,
            checksum_sha256="a" * 64,
            version=1,
            title="Broken Doc",
            status="failed",
            extraction_status="failed",
            embedding_status="pending",
            error_message="PDF extraction failed",
        )
        with self.TestingSessionLocal() as db:
            db.add(fake_failed_doc)
            db.commit()
        try:
            with self.TestingSessionLocal() as db:
                bound_doc = db.get(Document, fake_doc_id)
                with patch.object(
                    automation_service, "upload_and_ingest_document", return_value=bound_doc
                ):
                    with self.assertRaises(AutomationError) as ctx:
                        automation_service.ingest_automation_document(
                            db,
                            upload_file=type("F", (), {"filename": "broken.pdf", "file": BytesIO(b"%PDF-broken")})(),
                            title="Broken Doc",
                            owner_id=self.test_user_id,
                            credential_id=None,
                            idempotency_key=f"fail-doc-svc-{uuid.uuid4().hex[:6]}",
                        )
                    self.assertEqual(ctx.exception.status_code, 422)
                    self.assertEqual(ctx.exception.category, "document_extraction_failed")
        finally:
            with self.TestingSessionLocal() as db:
                db.query(AutomationExecution).filter(
                    AutomationExecution.document_id == fake_doc_id
                ).delete(synchronize_session=False)
                db.query(Document).filter(Document.id == fake_doc_id).delete(
                    synchronize_session=False
                )
                db.commit()

        # P18-05R: POST /api/automation/failures initializes notification_status='pending'
        fail_res = self.client.post(
            "/api/automation/failures",
            headers={"X-Automation-Token": tok},
            data={
                "workflow_name": "scheduled_metric_investigation",
                "error_category": "n8n_workflow_failure",
                "error_message": "Simulated workflow error",
                "correlation_id": f"corr_fail_{uuid.uuid4().hex[:8]}",
            },
        )
        self.assertEqual(fail_res.status_code, 201, fail_res.text)
        self.assertEqual(fail_res.json()["status"], "failed")
        self.assertEqual(fail_res.json()["notification_status"], "pending")

    def test_polling_timeout_notification_failure_and_multi_monitor_isolation(self):
        from app.schemas.automation import NotificationOutcomeRequest, PollingTimeoutRequest
        from app.services import automation as auto_svc

        cred_res = self.client.post(
            "/api/automation/credentials",
            json={
                "name": "multi-monitor-cred",
                "scopes": ["automation:execute", "investigations:create", "investigations:read"],
            },
        )
        self.assertEqual(cred_res.status_code, 201)
        tok = cred_res.json()["plaintext_token"]

        # Monitor A: table exists at creation, then dropped before scheduled execution -> fails at runtime
        with self.engine.begin() as conn:
            conn.execute(text(f"CREATE TABLE {self.schema}.temp_drop_tbl (id SERIAL PRIMARY KEY, error_rate DOUBLE PRECISION)"))
        from app.services.schema_metadata import refresh_connection_schema
        with self.TestingSessionLocal() as db:
            refresh_connection_schema(db, self.conn_id)

        mon_bad = self.client.post(
            "/api/automation/monitors",
            json={
                "connection_id": str(self.conn_id),
                "name": "Dropped Table Monitor",
                "metric_name": "missing_metric",
                "schema_name": self.schema,
                "table_name": "temp_drop_tbl",
                "value_column": "error_rate",
                "threshold_value": 50.0,
                "question_template": "Check {metric_name}",
            },
        )
        self.assertEqual(mon_bad.status_code, 201, mon_bad.text)
        mon_bad_id = mon_bad.json()["id"]
        with self.engine.begin() as conn:
            conn.execute(text(f"DROP TABLE {self.schema}.temp_drop_tbl"))

        # Monitor B: valid table, no anomaly -> succeeds independently
        mon_good = self.client.post(
            "/api/automation/monitors",
            json={
                "connection_id": str(self.conn_id),
                "name": "Healthy Monitor",
                "metric_name": "avg_error_rate",
                "schema_name": self.schema,
                "table_name": "metrics",
                "value_column": "error_rate",
                "threshold_value": 95.0,
                "question_template": "Check {metric_name}",
            },
        )
        self.assertEqual(mon_good.status_code, 201)
        mon_good_id = mon_good.json()["id"]

        res_bad = self.client.post(
            f"/api/automation/run-monitor/{mon_bad_id}",
            headers={"X-Automation-Token": tok, "Idempotency-Key": f"iso-bad-{uuid.uuid4().hex[:6]}"},
            json={"trigger_type": "schedule"},
        )
        self.assertGreaterEqual(res_bad.status_code, 400)

        res_good = self.client.post(
            f"/api/automation/run-monitor/{mon_good_id}",
            headers={"X-Automation-Token": tok, "Idempotency-Key": f"iso-good-{uuid.uuid4().hex[:6]}"},
            json={"trigger_type": "schedule"},
        )
        self.assertEqual(res_good.status_code, 200, res_good.text)
        self.assertEqual(res_good.json()["status"], "no_anomaly")
        exec_id = uuid.UUID(res_good.json()["execution_id"])

        # Verify record_polling_timeout and record_notification_outcome (failed notification)
        with self.TestingSessionLocal() as db:
            timed = auto_svc.record_polling_timeout(
                db,
                execution_id=exec_id,
                owner_id=self.test_user_id,
                payload=PollingTimeoutRequest(
                    poll_attempts=15,
                    elapsed_seconds=120,
                    error_message="Polling budget exhausted after 15 attempts.",
                ),
            )
            self.assertEqual(timed.status, "timed_out")
            self.assertEqual(timed.error_category, "polling_timeout")
            self.assertEqual(timed.retry_count, 15)

            notif = auto_svc.record_notification_outcome(
                db,
                execution_id=exec_id,
                owner_id=self.test_user_id,
                payload=NotificationOutcomeRequest(
                    notification_status="failed",
                    retry_count=15,
                ),
            )
            self.assertEqual(notif.notification_status, "failed")


class TestPhase18LiveN8nContainer(unittest.TestCase, DatasetAPITestBase):
    @classmethod
    def setUpClass(cls):
        try:
            with urllib.request.urlopen("http://127.0.0.1:5678/healthz", timeout=3) as resp:
                if resp.status != 200:
                    raise RuntimeError("n8n unhealthy")
        except Exception as exc:
            raise unittest.SkipTest(f"Live n8n container not reachable on 127.0.0.1:5678: {exc}")

        if not settings.DATAPILOT_ENCRYPTION_KEY:
            import os

            key = Fernet.generate_key().decode("ascii")
            os.environ["DATAPILOT_ENCRYPTION_KEY"] = key
            settings.DATAPILOT_ENCRYPTION_KEY = key
        cls.init_test_database()
        cls.schema = f"novalab_n8n_live_{uuid.uuid4().hex[:8]}"
        cls.conn_id = uuid.uuid4()
        with cls.engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA {cls.schema}"))
            conn.execute(
                text(f"CREATE TABLE {cls.schema}.metrics (id SERIAL PRIMARY KEY, val DOUBLE PRECISION NOT NULL)")
            )
            conn.execute(text(f"INSERT INTO {cls.schema}.metrics (val) VALUES (55.0), (65.0)"))
        with cls.TestingSessionLocal() as db:
            u = cls.engine.url
            db.add(
                DatabaseConnection(
                    id=cls.conn_id,
                    name=f"NovaLab Live n8n {cls.schema}",
                    owner_id=cls.test_user_id,
                    host=u.host or "localhost",
                    port=u.port or 5432,
                    database_name=u.database or "datapilot_test",
                    username=u.username or "postgres",
                    encrypted_password=encrypt_secret(u.password or ""),
                    execution_username=u.username or "postgres",
                    encrypted_execution_password=encrypt_secret(u.password or ""),
                    ssl_mode="disable",
                )
            )
            db.commit()
            from app.services.schema_metadata import refresh_connection_schema

            refresh_connection_schema(db, cls.conn_id)

    @classmethod
    def tearDownClass(cls):
        fastapi_app.dependency_overrides.clear()
        with cls.engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {cls.schema} CASCADE"))
        with cls.TestingSessionLocal() as db:
            db.query(AutomationExecution).filter(AutomationExecution.owner_id == cls.test_user_id).delete(
                synchronize_session=False
            )
            db.query(MetricMonitor).filter(MetricMonitor.owner_id == cls.test_user_id).delete(
                synchronize_session=False
            )
            db.query(AutomationCredential).filter(AutomationCredential.owner_id == cls.test_user_id).delete(
                synchronize_session=False
            )
            db.query(DatabaseConnection).filter(DatabaseConnection.id == cls.conn_id).delete(
                synchronize_session=False
            )
            db.commit()
        cls.teardown_test_database()

    def test_live_n8n_workflow_execution_and_restart_persistence(self):
        # 1. Verify workflow JSON structure (including $runIndex + 1 polling counter) & import all 3 workflows
        workflow_files = sorted((ROOT_DIR / "n8n" / "workflows").glob("*.json"))
        self.assertEqual(len(workflow_files), 3)
        sched_wf = json.loads((ROOT_DIR / "n8n" / "workflows" / "scheduled_metric_investigation.json").read_text())
        inc_node = [n for n in sched_wf["nodes"] if n["name"] == "Increment Poll Counter"][0]
        poll_expr = inc_node["parameters"]["assignments"]["assignments"][0]["value"]
        self.assertIn("$runIndex + 1", poll_expr)

        # 2. Start local webhook receiver & live uvicorn DataPilot server reachable from container via host.docker.internal
        received_reports: list[dict] = []

        class _LiveHookHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                received_reports.append(json.loads(raw.decode("utf-8")))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"ok":true}')

            def log_message(self, format, *args):
                return

        hook_server = HTTPServer(("0.0.0.0", 0), _LiveHookHandler)
        hook_port = hook_server.server_address[1]
        hook_url = f"http://host.docker.internal:{hook_port}/report"
        hook_thread = threading.Thread(target=hook_server.serve_forever, daemon=True)
        hook_thread.start()

        # Find a free port for live uvicorn
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("0.0.0.0", 0))
            api_port = s.getsockname()[1]

        fastapi_app.dependency_overrides[get_automation_llm_provider] = lambda: _StubAutoLLM(
            sql=f"SELECT id, val FROM {self.schema}.metrics ORDER BY id"
        )
        fastapi_app.dependency_overrides[get_automation_embedding_provider] = lambda: _StubAutoEmbedder()

        import uvicorn

        config = uvicorn.Config(fastapi_app, host="0.0.0.0", port=api_port, log_level="warning")
        api_server = uvicorn.Server(config)
        api_thread = threading.Thread(target=api_server.run, daemon=True)
        api_thread.start()

        try:
            for _ in range(30):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{api_port}/health/db", timeout=1) as r:
                        if r.status == 200:
                            break
                except Exception:
                    time.sleep(0.2)

            # Create machine credential & due monitor via live HTTP
            cred_res = self.client.post(
                "/api/automation/credentials",
                json={
                    "name": "live-n8n-exec-cred",
                    "scopes": [
                        "automation:execute",
                        "investigations:create",
                        "investigations:read",
                        "reports:read",
                    ],
                },
            )
            self.assertEqual(cred_res.status_code, 201)
            raw_token = cred_res.json()["plaintext_token"]

            mon_res = self.client.post(
                "/api/automation/monitors",
                json={
                    "connection_id": str(self.conn_id),
                    "name": "Live n8n Anomaly Monitor",
                    "metric_name": "avg_val",
                    "schema_name": self.schema,
                    "table_name": "metrics",
                    "value_column": "val",
                    "threshold_value": 40.0,
                    "question_template": "Investigate {metric_name} = {observed_value}",
                    "schedule_cron": "* * * * *",
                    "timezone": "UTC",
                    "notification_webhook_url": hook_url,
                },
            )
            self.assertEqual(mon_res.status_code, 201)

            # Import encrypted httpHeaderAuth credential into n8n
            n8n_cred_id = f"dpCred{uuid.uuid4().hex[:10]}"
            cred_import = json.dumps([
                {
                    "id": n8n_cred_id,
                    "name": "DataPilot Automation Token",
                    "type": "httpHeaderAuth",
                    "data": {"name": "X-Automation-Token", "value": raw_token},
                }
            ])
            c_proc = subprocess.run(
                ["docker", "compose", "exec", "-T", "n8n", "n8n", "import:credentials", "--input=/dev/stdin"],
                input=cred_import,
                text=True,
                capture_output=True,
                cwd=ROOT_DIR,
                timeout=30,
            )
            self.assertEqual(c_proc.returncode, 0, c_proc.stderr)

            # Patch workflow JSON in-memory with live api_port & credential ID, import, and execute in n8n!
            wf_obj = json.loads((ROOT_DIR / "n8n" / "workflows" / "scheduled_metric_investigation.json").read_text())
            wf_id = f"dpLiveWf{uuid.uuid4().hex[:8]}"
            wf_obj["id"] = wf_id
            wf_obj["name"] = f"Live E2E Test {wf_id}"
            for node in wf_obj["nodes"]:
                if node.get("type") == "n8n-nodes-base.scheduleTrigger":
                    node["type"] = "n8n-nodes-base.executeWorkflowTrigger"
                    node["typeVersion"] = 1.1
                    node["parameters"] = {"inputSource": "passthrough"}
                if node.get("type") == "n8n-nodes-base.httpRequest":
                    if "genericAuthType" in node.get("parameters", {}):
                        node["credentials"] = {
                            "httpHeaderAuth": {"id": n8n_cred_id, "name": "DataPilot Automation Token"}
                        }
                    url_val = node["parameters"].get("url", "")
                    if "host.docker.internal:8000" in url_val:
                        node["parameters"]["url"] = url_val.replace(
                            "http://host.docker.internal:8000",
                            f"http://host.docker.internal:{api_port}",
                        )

            imp = subprocess.run(
                ["docker", "compose", "exec", "-T", "n8n", "n8n", "import:workflow", "--input=/dev/stdin"],
                input=json.dumps(wf_obj),
                text=True,
                capture_output=True,
                cwd=ROOT_DIR,
                timeout=30,
            )
            self.assertEqual(imp.returncode, 0, imp.stderr)

            exec_proc = subprocess.run(
                ["docker", "compose", "exec", "-T", "n8n", "n8n", "execute", f"--id={wf_id}", "--rawOutput"],
                text=True,
                capture_output=True,
                cwd=ROOT_DIR,
                timeout=60,
            )
            self.assertEqual(exec_proc.returncode, 0, f"n8n execute failed: {exec_proc.stdout}\n{exec_proc.stderr}")

            # Verify real webhook received the investigation report from live n8n!
            self.assertEqual(len(received_reports), 1, f"Expected 1 webhook report, got {received_reports}")
            self.assertEqual(received_reports[0]["event"], "datapilot_investigation_report")
            self.assertEqual(received_reports[0]["status"], "completed")

            # Verify DataPilot recorded notification_status='delivered'
            execs = self.client.get("/api/automation/executions").json()["items"]
            matching = [e for e in execs if e.get("investigation_id") == received_reports[0]["investigation_id"]]
            self.assertEqual(len(matching), 1)
            self.assertEqual(matching[0]["notification_status"], "delivered")

            # Also import the 3 canonical workflows and verify persistence across container restart
            for wf in workflow_files:
                proc = subprocess.run(
                    ["docker", "compose", "exec", "-T", "n8n", "n8n", "import:workflow", "--input=/dev/stdin"],
                    input=wf.read_text(encoding="utf-8"),
                    text=True,
                    capture_output=True,
                    cwd=ROOT_DIR,
                    timeout=30,
                )
                self.assertEqual(proc.returncode, 0, f"Import failed for {wf.name}: {proc.stderr}")

            subprocess.run(["docker", "compose", "restart", "n8n"], cwd=ROOT_DIR, check=True, timeout=60)
            for _ in range(25):
                try:
                    with urllib.request.urlopen("http://127.0.0.1:5678/healthz", timeout=2) as resp:
                        if resp.status == 200:
                            break
                except Exception:
                    time.sleep(1)
            listed = subprocess.run(
                ["docker", "compose", "exec", "-T", "n8n", "n8n", "list:workflow"],
                text=True,
                capture_output=True,
                cwd=ROOT_DIR,
                timeout=30,
            )
            self.assertEqual(listed.returncode, 0, listed.stderr)
            self.assertIn("DataPilot - Scheduled Metric Investigation", listed.stdout)
            self.assertIn("DataPilot - Document Ingestion", listed.stdout)
            self.assertIn("DataPilot - Failure Notification", listed.stdout)
        finally:
            api_server.should_exit = True
            api_thread.join(timeout=5)
            hook_server.shutdown()
            hook_server.server_close()


if __name__ == "__main__":
    unittest.main()
