from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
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
from app.models.automation import AutomationCredential, AutomationExecution, MetricMonitor
from app.models.connection import DatabaseConnection
from app.schemas.automation import AutomationCredentialCreateRequest
from app.services import automation as automation_service
from app.services import document_storage
from app.services.automation import AutomationError, _evaluate_anomaly, _validate_webhook_url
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

            # 4. Disabled monitor cannot execute (403)
            self.client.patch(f"/api/automation/monitors/{mon_ok_id}", json={"is_enabled": False})
            dis_res = self.client.post(
                f"/api/automation/run-monitor/{mon_ok_id}",
                headers={"X-Automation-Token": tok},
            )
            self.assertEqual(dis_res.status_code, 403)

            # 5. Execution history lists all executions for owner
            hist = self.client.get("/api/automation/executions")
            self.assertEqual(hist.status_code, 200)
            self.assertGreaterEqual(hist.json()["total"], 3)
        finally:
            server.shutdown()
            server.server_close()


class TestPhase18LiveN8nContainer(unittest.TestCase):
    def test_live_n8n_health_workflow_import_and_restart_persistence(self):
        try:
            with urllib.request.urlopen("http://127.0.0.1:5678/healthz", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
        except Exception as exc:
            self.skipTest(f"Live n8n container not reachable on 127.0.0.1:5678: {exc}")

        workflow_files = sorted((ROOT_DIR / "n8n" / "workflows").glob("*.json"))
        self.assertEqual(len(workflow_files), 3)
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

        # Restart n8n and verify workflows persist in n8n_data volume
        subprocess.run(["docker", "compose", "restart", "n8n"], cwd=ROOT_DIR, check=True, timeout=60)
        for _ in range(20):
            try:
                with urllib.request.urlopen("http://127.0.0.1:5678/healthz", timeout=2) as resp:
                    if resp.status == 200:
                        break
            except Exception:
                import time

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


if __name__ == "__main__":
    unittest.main()
