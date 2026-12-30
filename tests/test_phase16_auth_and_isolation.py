import io
import os
import secrets
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.config import settings
from app.main import app as fastapi_app
from app.models.analysis_run import AnalysisRun
from app.models.auth import PasswordResetToken, SecurityAuditLog, User, UserSession
from app.models.combined_investigation import CombinedInvestigation
from app.models.connection import DatabaseConnection
from app.models.dataset import Dataset
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.evidence_verification import EvidenceRecord, Finding, VerificationRun
from app.models.investigation import Investigation
from app.models.natural_language_query import NaturalLanguageQuery
from app.models.query_execution import QueryExecution
from app.services import document_storage
from app.services.crypto import encrypt_secret
from app.services.security import auth_rate_limiter, hash_password, hash_token, verify_password

try:
    from tests.fixtures import DatasetAPITestBase
except ImportError:
    from fixtures import DatasetAPITestBase


class TestPhase16AuthAndIsolation(unittest.TestCase, DatasetAPITestBase):
    """Comprehensive Phase 16 authentication, RBAC, CSRF, rate-limit, and IDOR isolation tests."""

    @classmethod
    def setUpClass(cls):
        cls.init_test_database()

    @classmethod
    def tearDownClass(cls):
        cls.teardown_test_database()

    def setUp(self):
        self.setup_temp_storage_and_db()
        auth_rate_limiter.clear()
        self.doc_dir = Path(tempfile.mkdtemp(prefix="dp_p16_docs_"))
        self.doc_patch1 = patch.object(document_storage, "DOCUMENT_UPLOAD_DIR", self.doc_dir)
        self.doc_patch2 = patch("app.services.document_ingestion.DOCUMENT_UPLOAD_DIR", self.doc_dir)
        self.doc_patch1.start()
        self.doc_patch2.start()

    def tearDown(self):
        self.doc_patch1.stop()
        self.doc_patch2.stop()
        from cryptography.fernet import Fernet
        with self.TestingSessionLocal() as db, patch.object(
            settings, "DATAPILOT_ENCRYPTION_KEY", Fernet.generate_key().decode()
        ):
            for tbl in (
                "verification_runs",
                "finding_evidence",
                "evidence_records",
                "findings",
                "analysis_runs",
                "investigation_step_attempts",
                "investigation_steps",
                "investigations",
                "combined_investigations",
                "natural_language_queries",
                "query_executions",
                "document_chunks",
                "documents",
                "dataset_imports",
                "datasets",
                "database_connections",
                "security_audit_logs",
                "password_reset_tokens",
                "user_sessions",
            ):
                db.execute(text(f"DELETE FROM {tbl}"))
            db.execute(text("DELETE FROM users WHERE id != :uid"), {"uid": self.test_user_id})
            db.commit()
        self.teardown_temp_storage_and_db()

    def _new_client(self) -> TestClient:
        return TestClient(fastapi_app, raise_server_exceptions=False)

    def _create_user_and_login(
        self,
        *,
        email: str,
        password: str = "StrongPass123",
        role: str = "analyst",
        is_active: bool = True,
    ) -> tuple[uuid.UUID, TestClient, str]:
        from cryptography.fernet import Fernet
        with self.TestingSessionLocal() as db, patch.object(
            settings, "DATAPILOT_ENCRYPTION_KEY", Fernet.generate_key().decode()
        ):
            user = User(
                email=email.lower(),
                password_hash=hash_password(password),
                display_name=email.split("@")[0],
                role=role,
                is_active=is_active,
            )
            db.add(user)
            db.commit()
            db.refresh(user)
            uid = user.id

        client = self._new_client()
        if is_active:
            resp = client.post("/api/auth/login", json={"email": email, "password": password})
            self.assertEqual(resp.status_code, 200, resp.text)
            csrf = resp.json()["csrf_token"]
            return uid, client, csrf
        return uid, client, ""

    def test_scrypt_hashing_and_registration_login_logout_me(self):
        pw = "DataPilot2026!"
        hashed = hash_password(pw)
        self.assertTrue(hashed.startswith("scrypt$"))
        self.assertTrue(verify_password(pw, hashed))
        self.assertFalse(verify_password("WrongPass123", hashed))

        client = self._new_client()
        # Weak password rejected
        bad_reg = client.post(
            "/api/auth/register",
            json={"email": "weak@datapilot.local", "password": "short"},
        )
        self.assertEqual(bad_reg.status_code, 422)

        # Public registration creates analyst user
        reg = client.post(
            "/api/auth/register",
            json={"email": "Alice@DataPilot.Local", "password": pw, "display_name": "Alice"},
        )
        self.assertEqual(reg.status_code, 201, reg.text)
        reg_data = reg.json()
        self.assertEqual(reg_data["email"], "alice@datapilot.local")
        self.assertEqual(reg_data["role"], "analyst")
        self.assertNotIn("password_hash", reg_data)

        # Duplicate registration returns 409
        dup = client.post(
            "/api/auth/register",
            json={"email": "alice@datapilot.local", "password": pw, "display_name": "Alice"},
        )
        self.assertEqual(dup.status_code, 409)

        # Unauthenticated /me returns 401
        self.assertEqual(client.get("/api/auth/me").status_code, 401)

        # Login sets HttpOnly session cookie + CSRF cookie
        login_resp = client.post(
            "/api/auth/login",
            json={"email": "alice@datapilot.local", "password": pw},
        )
        self.assertEqual(login_resp.status_code, 200, login_resp.text)
        csrf_token = login_resp.json()["csrf_token"]
        self.assertIn(settings.AUTH_COOKIE_NAME, login_resp.cookies)
        self.assertIn(settings.AUTH_CSRF_COOKIE_NAME, login_resp.cookies)

        # Cookie auth works for GET /me
        me_resp = client.get("/api/auth/me")
        self.assertEqual(me_resp.status_code, 200)
        self.assertEqual(me_resp.json()["email"], "alice@datapilot.local")

        # Cookie auth rejects mutating request without X-CSRF-Token
        no_csrf = client.post("/api/auth/logout")
        self.assertEqual(no_csrf.status_code, 403)
        self.assertIn("CSRF", no_csrf.json()["detail"])

        # Cookie auth rejects mutating request with wrong X-CSRF-Token
        bad_csrf = client.post("/api/auth/logout", headers={"X-CSRF-Token": "wrong-token"})
        self.assertEqual(bad_csrf.status_code, 403)

        # Valid X-CSRF-Token succeeds and revokes session
        ok_logout = client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf_token})
        self.assertEqual(ok_logout.status_code, 204)
        self.assertEqual(client.get("/api/auth/me").status_code, 401)

    def test_disabled_user_and_rate_limiting(self):
        uid, client_a, csrf_a = self._create_user_and_login(email="disabled@datapilot.local", role="analyst")
        _admin_id, admin_client, admin_csrf = self._create_user_and_login(email="admin1@datapilot.local", role="admin")

        # Admin disables user -> existing session immediately revoked
        patch_resp = admin_client.patch(
            f"/api/auth/admin/users/{uid}",
            json={"is_active": False},
            headers={"X-CSRF-Token": admin_csrf},
        )
        self.assertEqual(patch_resp.status_code, 200)
        self.assertEqual(client_a.get("/api/auth/me").status_code, 401)

        # Disabled user cannot log in
        login_disabled = self._new_client().post(
            "/api/auth/login",
            json={"email": "disabled@datapilot.local", "password": "StrongPass123"},
        )
        self.assertEqual(login_disabled.status_code, 401)

        # Rate limiter returns 429 after max attempts
        auth_rate_limiter.clear()
        anon = self._new_client()
        with patch.object(settings, "AUTH_RATE_LIMIT_MAX_ATTEMPTS", 3):
            for _ in range(3):
                r = anon.post("/api/auth/login", json={"email": "nobody@datapilot.local", "password": "WrongPassword1"})
                self.assertEqual(r.status_code, 401)
            r_limited = anon.post("/api/auth/login", json={"email": "nobody@datapilot.local", "password": "WrongPassword1"})
            self.assertEqual(r_limited.status_code, 429)

    def test_admin_reset_token_single_use_and_rbac_enforcement(self):
        user_id, user_client, user_csrf = self._create_user_and_login(email="analyst1@datapilot.local", role="analyst")
        _viewer_id, viewer_client, viewer_csrf = self._create_user_and_login(email="viewer1@datapilot.local", role="viewer")
        _admin_id, admin_client, admin_csrf = self._create_user_and_login(email="admin2@datapilot.local", role="admin")

        # Analyst cannot access admin endpoints (403)
        self.assertEqual(user_client.get("/api/auth/admin/users").status_code, 403)
        self.assertEqual(
            user_client.post(
                "/api/auth/admin/claim-legacy",
                headers={"X-CSRF-Token": user_csrf},
            ).status_code,
            403,
        )

        # Viewer can read own list endpoints (200) but gets 403 on write endpoints
        self.assertEqual(viewer_client.get("/api/datasets/").status_code, 200)
        self.assertEqual(viewer_client.get("/api/connections").status_code, 200)
        viewer_write = viewer_client.post(
            "/api/datasets/upload",
            files={"file": ("v.csv", io.BytesIO(b"a,b\n1,2\n"), "text/csv")},
            headers={"X-CSRF-Token": viewer_csrf},
        )
        self.assertEqual(viewer_write.status_code, 403)

        # Admin issues single-use reset token for analyst
        tok_resp = admin_client.post(
            f"/api/auth/admin/users/{user_id}/reset-token",
            headers={"X-CSRF-Token": admin_csrf},
        )
        self.assertEqual(tok_resp.status_code, 200, tok_resp.text)
        raw_reset_token = tok_resp.json()["reset_token"]

        # Verify token is stored hashed in DB
        from cryptography.fernet import Fernet
        with self.TestingSessionLocal() as db, patch.object(
            settings, "DATAPILOT_ENCRYPTION_KEY", Fernet.generate_key().decode()
        ):
            row = db.query(PasswordResetToken).filter(PasswordResetToken.user_id == user_id).one()
            self.assertEqual(row.token_hash, hash_token(raw_reset_token))
            self.assertIsNone(row.used_at)

        # Reset password succeeds and revokes prior sessions
        reset_resp = self._new_client().post(
            "/api/auth/reset-password",
            json={"token": raw_reset_token, "new_password": "NewStrongPassword99"},
        )
        self.assertEqual(reset_resp.status_code, 200, reset_resp.text)
        self.assertEqual(user_client.get("/api/auth/me").status_code, 401)

        # Reusing the same reset token fails
        reuse_resp = self._new_client().post(
            "/api/auth/reset-password",
            json={"token": raw_reset_token, "new_password": "AnotherPassword99"},
        )
        self.assertEqual(reuse_resp.status_code, 400)

        # New password works
        relogin = self._new_client().post(
            "/api/auth/login",
            json={"email": "analyst1@datapilot.local", "password": "NewStrongPassword99"},
        )
        self.assertEqual(relogin.status_code, 200)

        # Admin audit logs are queryable by admin
        logs_resp = admin_client.get("/api/auth/admin/audit-logs")
        self.assertEqual(logs_resp.status_code, 200)
        event_types = {e["event_type"] for e in logs_resp.json()}
        self.assertIn("password_reset_token_issued", event_types)
        self.assertIn("password_reset", event_types)

    def test_two_user_idor_isolation_and_legacy_record_protection(self):
        user_a_id, client_a, csrf_a = self._create_user_and_login(email="usera@datapilot.local", role="analyst")
        user_b_id, client_b, csrf_b = self._create_user_and_login(email="userb@datapilot.local", role="analyst")
        admin_id, admin_client, admin_csrf = self._create_user_and_login(email="admin3@datapilot.local", role="admin")

        # Seed complete owned resource graph for User A + one legacy (owner_id=None) dataset
        conn_a_id = uuid.uuid4()
        ds_a_id = uuid.uuid4()
        ds_legacy_id = uuid.uuid4()
        doc_a_id = uuid.uuid4()
        chunk_a_id = uuid.uuid4()
        qe_a_id = uuid.uuid4()
        nlq_a_id = uuid.uuid4()
        inv_a_id = uuid.uuid4()
        comb_a_id = uuid.uuid4()
        ar_a_id = uuid.uuid4()
        finding_a_id = uuid.uuid4()
        ev_a_id = uuid.uuid4()
        ver_a_id = uuid.uuid4()

        from cryptography.fernet import Fernet
        with self.TestingSessionLocal() as db, patch.object(
            settings, "DATAPILOT_ENCRYPTION_KEY", Fernet.generate_key().decode()
        ):
            now = datetime.now(timezone.utc)
            db.add(
                DatabaseConnection(
                    id=conn_a_id,
                    owner_id=user_a_id,
                    name="User A DB",
                    db_type="postgresql",
                    host="localhost",
                    port=5432,
                    database_name="datapilot_test",
                    username="postgres",
                    encrypted_password=encrypt_secret("pw"),
                )
            )
            db.add(
                Dataset(
                    id=ds_a_id,
                    owner_id=user_a_id,
                    filename="user_a.csv",
                    storage_path=f"data/uploads/{ds_a_id}.csv",
                    total_rows=2,
                    total_columns=1,
                    columns=[{"name": "x", "data_type": "int64"}],
                    profile={"total_rows": 2, "total_columns": 1, "columns": []},
                )
            )
            db.add(
                Dataset(
                    id=ds_legacy_id,
                    owner_id=None,
                    filename="legacy_unclaimed.csv",
                    storage_path=f"data/uploads/{ds_legacy_id}.csv",
                    total_rows=1,
                    total_columns=1,
                    columns=[{"name": "x", "data_type": "int64"}],
                    profile={"total_rows": 1, "total_columns": 1, "columns": []},
                )
            )
            db.add(
                Document(
                    id=doc_a_id,
                    owner_id=user_a_id,
                    original_filename="user_a.txt",
                    storage_key=f"{doc_a_id}.txt",
                    mime_type="text/plain",
                    file_extension=".txt",
                    file_size_bytes=12,
                    checksum_sha256="a" * 64,
                    version=1,
                    title="User A Doc",
                    status="ready",
                    extraction_status="completed",
                    embedding_status="completed",
                )
            )
            db.flush()
            db.add(
                DocumentChunk(
                    id=chunk_a_id,
                    document_id=doc_a_id,
                    document_version=1,
                    chunk_index=0,
                    char_start=0,
                    char_end=10,
                    content="User A confidential text.",
                    embedding=[0.01] * 1536,
                )
            )
            db.add(
                QueryExecution(
                    id=qe_a_id,
                    owner_id=user_a_id,
                    connection_id=conn_a_id,
                    target_type="external",
                    sql_text="SELECT 1",
                    status="completed",
                    started_at=now,
                    columns=[{"name": "v", "data_type": "int"}],
                    rows=[[1]],
                    row_count=1,
                )
            )
            db.add(
                NaturalLanguageQuery(
                    id=nlq_a_id,
                    owner_id=user_a_id,
                    connection_id=conn_a_id,
                    question="How many?",
                    status="completed",
                )
            )
            db.add(
                Investigation(
                    id=inv_a_id,
                    owner_id=user_a_id,
                    title="User A Inv",
                    connection_id=conn_a_id,
                    status="completed",
                )
            )
            db.add(
                CombinedInvestigation(
                    id=comb_a_id,
                    owner_id=user_a_id,
                    connection_id=conn_a_id,
                    question="Combined A?",
                    status="completed",
                    sql_status="completed",
                    document_status="completed",
                    response_payload_json={
                        "combined_id": str(comb_a_id),
                        "question": "Combined A?",
                        "status": "completed",
                        "sql_status": "completed",
                        "document_status": "completed",
                        "sql_evidence": {"status": "completed"},
                        "comparison": {
                            "temporal": {"alignment": "unknown", "note": "n/a"},
                            "groups": {"match_status": "not_applicable", "note": "n/a"},
                        },
                        "created_at": now.isoformat(),
                    },
                )
            )
            db.flush()
            db.add(
                AnalysisRun(
                    id=ar_a_id,
                    owner_id=user_a_id,
                    investigation_id=inv_a_id,
                    query_execution_id=qe_a_id,
                    connection_id=conn_a_id,
                    tool_name="descriptive_statistics",
                    analysis_type="descriptive",
                    method="summary",
                    input_columns_json=["v"],
                    parameters_json={},
                    sample_size=1,
                    missing_value_policy="drop",
                    status="completed",
                    result_json={},
                    limitations_json=[],
                )
            )
            db.add(
                Finding(
                    id=finding_a_id,
                    owner_id=user_a_id,
                    investigation_id=inv_a_id,
                    finding_text="Value is 1",
                    finding_type="metric",
                    original_content="Value is 1",
                    verification_status="verified",
                )
            )
            db.add(
                EvidenceRecord(
                    id=ev_a_id,
                    owner_id=user_a_id,
                    investigation_id=inv_a_id,
                    evidence_type="sql_query",
                    query_execution_id=qe_a_id,
                    source_reference=f"query_execution:{qe_a_id}",
                )
            )
            db.add(
                VerificationRun(
                    id=ver_a_id,
                    owner_id=user_a_id,
                    investigation_id=inv_a_id,
                    finding_id=finding_a_id,
                    verification_status="verified",
                    explanation="Verified against SQL result.",
                )
            )
            db.commit()

        def _items(resp):
            data = resp.json()
            if isinstance(data, list):
                return data
            for key in ("items", "runs", "investigations", "queries", "documents"):
                if key in data and isinstance(data[key], list):
                    return data[key]
            raise AssertionError(f"Unexpected list response shape: {data}")

        # 1. User A sees own resources in list endpoints, NOT legacy unclaimed dataset
        self.assertEqual([x["id"] for x in _items(client_a.get("/api/connections"))], [str(conn_a_id)])
        self.assertEqual([x["id"] for x in _items(client_a.get("/api/datasets/"))], [str(ds_a_id)])
        self.assertEqual([x["id"] for x in _items(client_a.get("/api/documents"))], [str(doc_a_id)])
        self.assertEqual([x["id"] for x in _items(client_a.get("/api/queries/history"))], [str(qe_a_id)])
        self.assertEqual([x["id"] for x in _items(client_a.get("/api/investigations"))], [str(inv_a_id)])
        self.assertEqual(client_a.get(f"/api/investigations/combined/{comb_a_id}").status_code, 200)
        self.assertEqual(client_a.get(f"/api/analysis/{ar_a_id}").status_code, 200)
        self.assertEqual(client_a.get(f"/api/findings/{finding_a_id}").status_code, 200)

        # 2. User B sees empty lists and gets 404 on EVERY User A resource & child endpoint (IDOR)
        for path in (
            "/api/connections",
            "/api/datasets/",
            "/api/documents",
            "/api/queries/history",
            "/api/investigations",
        ):
            self.assertEqual(_items(client_b.get(path)), [], f"Expected empty list for User B on {path}")

        idor_get_paths = (
            f"/api/connections/{conn_a_id}",
            f"/api/connections/{conn_a_id}/schemas",
            f"/api/connections/{conn_a_id}/tables",
            f"/api/connections/{conn_a_id}/context",
            f"/api/connections/{conn_a_id}/semantic",
            f"/api/datasets/{ds_a_id}",
            f"/api/datasets/{ds_a_id}/imports",
            f"/api/datasets/{ds_legacy_id}",
            f"/api/documents/{doc_a_id}",
            f"/api/documents/{doc_a_id}/chunks",
            f"/api/documents/{doc_a_id}/versions",
            f"/api/queries/{qe_a_id}",
            f"/api/investigations/{inv_a_id}",
            f"/api/investigations/{inv_a_id}/plan",
            f"/api/investigations/{inv_a_id}/verification",
            f"/api/investigations/{inv_a_id}/queries",
            f"/api/investigations/combined/{comb_a_id}",
            f"/api/analysis/{ar_a_id}",
            f"/api/findings/{finding_a_id}",
            f"/api/findings/{finding_a_id}/evidence",
            f"/api/findings/{finding_a_id}/verification",
        )
        for path in idor_get_paths:
            resp = client_b.get(path)
            self.assertEqual(resp.status_code, 404, f"Expected 404 for User B GET {path}, got {resp.status_code}")

        idor_post_paths = (
            (f"/api/connections/{conn_a_id}/test", {}),
            (f"/api/connections/{conn_a_id}/refresh-schema", {}),
            (f"/api/datasets/{ds_a_id}/import/preview", {}),
            (f"/api/datasets/{ds_a_id}/import", {}),
            (f"/api/queries/{qe_a_id}/rerun", {}),
            (f"/api/investigations/{inv_a_id}/resume", {}),
            (f"/api/investigations/{inv_a_id}/verify", {}),
        )
        for path, body in idor_post_paths:
            resp = client_b.post(path, json=body, headers={"X-CSRF-Token": csrf_b})
            self.assertEqual(resp.status_code, 404, f"Expected 404 for User B POST {path}, got {resp.status_code}")

        self.assertEqual(
            client_b.delete(f"/api/connections/{conn_a_id}", headers={"X-CSRF-Token": csrf_b}).status_code,
            404,
        )
        self.assertEqual(
            client_b.delete(f"/api/documents/{doc_a_id}", headers={"X-CSRF-Token": csrf_b}).status_code,
            404,
        )

        # 3. Admin cannot read User A's private dataset either (ownership isolation applies to non-admin endpoints),
        #    and admin can explicitly claim legacy owner_id IS NULL records.
        self.assertEqual(admin_client.get(f"/api/datasets/{ds_a_id}").status_code, 404)
        self.assertEqual(admin_client.get(f"/api/datasets/{ds_legacy_id}").status_code, 404)

        claim_resp = admin_client.post(
            "/api/auth/admin/claim-legacy",
            headers={"X-CSRF-Token": admin_csrf},
        )
        self.assertEqual(claim_resp.status_code, 200, claim_resp.text)
        self.assertEqual(claim_resp.json()["claimed_counts"]["datasets"], 1)
        self.assertEqual(admin_client.get(f"/api/datasets/{ds_legacy_id}").status_code, 200)

    def test_admin_lockout_protection_and_concurrency(self):
        import threading
        from app.services import auth as auth_service
        from app.services.auth import AuthError

        admin1_id, admin1_client, admin1_csrf = self._create_user_and_login(
            email="lock_admin1@datapilot.local", role="admin"
        )
        admin2_id, admin2_client, admin2_csrf = self._create_user_and_login(
            email="lock_admin2@datapilot.local", role="admin"
        )

        # 1. Self-deactivation and self-demotion blocked even when another active admin exists
        self_deact = admin1_client.patch(
            f"/api/auth/admin/users/{admin1_id}",
            json={"is_active": False},
            headers={"X-CSRF-Token": admin1_csrf},
        )
        self.assertEqual(self_deact.status_code, 400)
        self.assertIn("deactivate their own account", self_deact.json()["detail"])

        self_demote = admin1_client.patch(
            f"/api/auth/admin/users/{admin1_id}",
            json={"role": "analyst"},
            headers={"X-CSRF-Token": admin1_csrf},
        )
        self.assertEqual(self_demote.status_code, 400)
        self.assertIn("demote their own role", self_demote.json()["detail"])

        # 2. Concurrent cross-admin updates: Admin 1 deactivates Admin 2 while Admin 2 demotes Admin 1.
        #    Row-level FOR UPDATE locking guarantees exactly one succeeds and one is rejected (409),
        #    never leaving zero active administrators.
        barrier = threading.Barrier(2, timeout=10)
        outcomes: list[tuple[str, int]] = []
        lock = threading.Lock()

        def worker(name: str, target_id: uuid.UUID, actor_id: uuid.UUID, **kwargs):
            with self.TestingSessionLocal() as db:
                actor = db.get(User, actor_id)
                barrier.wait()
                try:
                    auth_service.admin_update_user(
                        db,
                        target_user_id=target_id,
                        actor_admin=actor,
                        **kwargs,
                    )
                    with lock:
                        outcomes.append((name, 200))
                except AuthError as exc:
                    db.rollback()
                    with lock:
                        outcomes.append((name, exc.status_code))

        t1 = threading.Thread(
            target=worker,
            args=("deactivate_admin2", admin2_id, admin1_id),
            kwargs={"is_active": False},
        )
        t2 = threading.Thread(
            target=worker,
            args=("demote_admin1", admin1_id, admin2_id),
            kwargs={"role": "analyst"},
        )
        t1.start()
        t2.start()
        t1.join(timeout=15)
        t2.join(timeout=15)

        statuses = sorted(code for _, code in outcomes)
        self.assertEqual(statuses, [200, 409], f"Expected [200, 409], got {outcomes}")

        # 3. Verify exactly 1 active admin remains, and both deactivating & demoting that last admin are blocked (409)
        with self.TestingSessionLocal() as db:
            active_admins = (
                db.query(User).filter(User.role == "admin", User.is_active.is_(True)).all()
            )
            self.assertEqual(len(active_admins), 1)
            survivor = active_admins[0]
            survivor_id = survivor.id
            other_actor = db.get(User, admin1_id if survivor_id == admin2_id else admin2_id)

            with self.assertRaises(AuthError) as ctx_deact:
                auth_service.admin_update_user(
                    db,
                    target_user_id=survivor_id,
                    actor_admin=other_actor,
                    is_active=False,
                )
            self.assertEqual(ctx_deact.exception.status_code, 409)

            with self.assertRaises(AuthError) as ctx_demote:
                auth_service.admin_update_user(
                    db,
                    target_user_id=survivor_id,
                    actor_admin=other_actor,
                    role="viewer",
                )
            self.assertEqual(ctx_demote.exception.status_code, 409)

        # 4. Valid change succeeds when another active admin exists
        admin3_id, _c3, _csrf3 = self._create_user_and_login(
            email="lock_admin3@datapilot.local", role="admin"
        )
        survivor_client = admin1_client if survivor_id == admin1_id else admin2_client
        survivor_csrf = admin1_csrf if survivor_id == admin1_id else admin2_csrf
        ok_resp = survivor_client.patch(
            f"/api/auth/admin/users/{admin3_id}",
            json={"role": "analyst"},
            headers={"X-CSRF-Token": survivor_csrf},
        )
        self.assertEqual(ok_resp.status_code, 200)
        self.assertEqual(ok_resp.json()["role"], "analyst")

    def test_nested_resource_isolation_and_foreign_payloads(self):
        from app.models.dataset_import import DatasetImport
        from app.models.evidence_verification import FindingEvidence
        from app.models.investigation_step import InvestigationStep, InvestigationStepAttempt

        user_a_id, client_a, _csrf_a = self._create_user_and_login(
            email="nested_a@datapilot.local", role="analyst"
        )
        user_b_id, client_b, csrf_b = self._create_user_and_login(
            email="nested_b@datapilot.local", role="analyst"
        )

        conn_a_id = uuid.uuid4()
        ds_a_id = uuid.uuid4()
        doc_a_id = uuid.uuid4()
        chunk_a_id = uuid.uuid4()
        qe_a_id = uuid.uuid4()
        qe_b_id = uuid.uuid4()
        inv_a_id = uuid.uuid4()
        inv_b_id = uuid.uuid4()
        step_a_id = uuid.uuid4()
        ar_a_id = uuid.uuid4()
        finding_a_id = uuid.uuid4()
        ev_a_id = uuid.uuid4()

        with self.TestingSessionLocal() as db, patch.object(
            settings, "DATAPILOT_ENCRYPTION_KEY", "a" * 43 + "="
        ):
            from cryptography.fernet import Fernet

            settings.DATAPILOT_ENCRYPTION_KEY = Fernet.generate_key().decode()
            now = datetime.now(timezone.utc)
            db.add(
                DatabaseConnection(
                    id=conn_a_id,
                    owner_id=user_a_id,
                    name="Nested A DB",
                    db_type="postgresql",
                    host="localhost",
                    port=5432,
                    database_name="datapilot_test",
                    username="postgres",
                    encrypted_password=encrypt_secret("pw"),
                )
            )
            db.add(
                Dataset(
                    id=ds_a_id,
                    owner_id=user_a_id,
                    filename="nested_a.csv",
                    storage_path=f"data/uploads/{ds_a_id}.csv",
                    total_rows=3,
                    total_columns=1,
                    columns=[{"name": "val", "data_type": "int64"}],
                    profile={"total_rows": 3, "total_columns": 1, "columns": []},
                )
            )
            db.add(
                Document(
                    id=doc_a_id,
                    owner_id=user_a_id,
                    original_filename="nested_a.txt",
                    storage_key=f"{doc_a_id}.txt",
                    mime_type="text/plain",
                    file_extension=".txt",
                    file_size_bytes=20,
                    checksum_sha256="b" * 64,
                    version=1,
                    title="Nested A Doc",
                    status="ready",
                    extraction_status="completed",
                    embedding_status="completed",
                )
            )
            db.flush()
            db.add(
                DatasetImport(
                    dataset_id=ds_a_id,
                    original_filename="nested_a.csv",
                    destination_database="datapilot_test",
                    destination_schema="datapilot_data",
                    destination_table="nested_a_v1",
                    import_version=1,
                    source_row_count=3,
                    imported_row_count=3,
                    status="completed",
                    started_at=now,
                )
            )
            db.add(
                DocumentChunk(
                    id=chunk_a_id,
                    document_id=doc_a_id,
                    document_version=1,
                    chunk_index=0,
                    char_start=0,
                    char_end=20,
                    content="Secret User A chunk.",
                    embedding=[0.02] * 1536,
                )
            )
            db.add(
                Investigation(
                    id=inv_a_id,
                    owner_id=user_a_id,
                    title="Nested A Inv",
                    connection_id=conn_a_id,
                    status="completed",
                    route="sql_only",
                    plan_json={"route": "sql_only", "steps": []},
                )
            )
            db.add(
                Investigation(
                    id=inv_b_id,
                    owner_id=user_b_id,
                    title="Nested B Inv",
                    status="active",
                )
            )
            db.flush()
            db.add(
                InvestigationStep(
                    id=step_a_id,
                    investigation_id=inv_a_id,
                    step_key="sql_1",
                    sequence_order=1,
                    step_type="sql_query",
                    description="Run SQL",
                    status="completed",
                )
            )
            db.flush()
            db.add(
                InvestigationStepAttempt(
                    step_id=step_a_id,
                    attempt_number=1,
                    status="completed",
                )
            )
            db.add(
                QueryExecution(
                    id=qe_a_id,
                    owner_id=user_a_id,
                    connection_id=conn_a_id,
                    investigation_id=inv_a_id,
                    target_type="external",
                    sql_text="SELECT 42 AS val",
                    status="completed",
                    started_at=now,
                    columns=[{"name": "val", "data_type": "int"}],
                    rows=[[42]],
                    row_count=1,
                )
            )
            db.add(
                QueryExecution(
                    id=qe_b_id,
                    owner_id=user_b_id,
                    investigation_id=inv_b_id,
                    target_type="managed",
                    sql_text="SELECT 1 AS val",
                    status="completed",
                    started_at=now,
                    columns=[{"name": "val", "data_type": "int"}],
                    rows=[[1]],
                    row_count=1,
                )
            )
            db.flush()
            db.add(
                AnalysisRun(
                    id=ar_a_id,
                    owner_id=user_a_id,
                    investigation_id=inv_a_id,
                    query_execution_id=qe_a_id,
                    connection_id=conn_a_id,
                    tool_name="descriptive_statistics",
                    analysis_type="descriptive",
                    method="summary",
                    input_columns_json=["val"],
                    parameters_json={},
                    sample_size=1,
                    missing_value_policy="drop",
                    status="completed",
                    result_json={"val": {"mean": 42.0}},
                    limitations_json=[],
                )
            )
            db.add(
                Finding(
                    id=finding_a_id,
                    owner_id=user_a_id,
                    investigation_id=inv_a_id,
                    finding_text="Val is 42",
                    finding_type="metric",
                    original_content="Val is 42",
                    verification_status="verified",
                )
            )
            db.add(
                EvidenceRecord(
                    id=ev_a_id,
                    owner_id=user_a_id,
                    investigation_id=inv_a_id,
                    evidence_type="sql_execution",
                    query_execution_id=qe_a_id,
                    source_reference=f"query_execution:{qe_a_id}",
                )
            )
            db.flush()
            db.add(
                FindingEvidence(
                    finding_id=finding_a_id,
                    evidence_id=ev_a_id,
                    relationship_type="supports",
                    relevance_order=1,
                )
            )
            db.add(
                VerificationRun(
                    owner_id=user_a_id,
                    investigation_id=inv_a_id,
                    finding_id=finding_a_id,
                    verification_status="verified",
                    explanation="Verified.",
                )
            )
            db.commit()

        # 1. User A can read nested resources; User B gets 404 on every direct nested endpoint
        self.assertEqual(len(client_a.get(f"/api/documents/{doc_a_id}/chunks").json()["items"]), 1)
        self.assertEqual(len(client_a.get(f"/api/datasets/{ds_a_id}/imports").json()), 1)
        self.assertEqual(len(client_a.get(f"/api/investigations/{inv_a_id}/plan").json()["steps"]), 1)
        self.assertEqual(len(client_a.get(f"/api/findings/{finding_a_id}/evidence").json()), 1)

        for path in (
            f"/api/documents/{doc_a_id}/chunks",
            f"/api/datasets/{ds_a_id}/imports",
            f"/api/investigations/{inv_a_id}/plan",
            f"/api/investigations/{inv_a_id}/verification",
            f"/api/findings/{finding_a_id}/evidence",
            f"/api/findings/{finding_a_id}/verification",
            f"/api/analysis/{ar_a_id}",
        ):
            self.assertEqual(client_b.get(path).status_code, 404, f"Expected 404 for {path}")

        # 2. Foreign-user DocumentChunk / Document IDs in RAG ask
        self.assertEqual(
            client_b.post(
                f"/api/documents/{doc_a_id}/ask",
                json={"question": "What is in User A doc?"},
                headers={"X-CSRF-Token": csrf_b},
            ).status_code,
            404,
        )

        # 3. Foreign-user QueryExecution / Investigation IDs in AnalysisRun request
        foreign_qe_analysis = client_b.post(
            "/api/analysis/run",
            json={
                "query_execution_id": str(qe_a_id),
                "tool_name": "descriptive_statistics",
                "columns": ["val"],
            },
            headers={"X-CSRF-Token": csrf_b},
        )
        self.assertEqual(foreign_qe_analysis.status_code, 404)

        foreign_inv_analysis = client_b.post(
            "/api/analysis/run",
            json={
                "query_execution_id": str(qe_b_id),
                "investigation_id": str(inv_a_id),
                "tool_name": "descriptive_statistics",
                "columns": ["val"],
            },
            headers={"X-CSRF-Token": csrf_b},
        )
        self.assertEqual(foreign_inv_analysis.status_code, 404)

        # 4. Foreign-user SQL, DocumentChunk, and AnalysisRun IDs in VerificationRun request on User B's own investigation
        ver_resp = client_b.post(
            f"/api/investigations/{inv_b_id}/verify",
            json={
                "findings": [
                    {
                        "finding_text": "Claimed 42 from User A",
                        "query_execution_ids": [str(qe_a_id)],
                        "document_chunk_ids": [str(chunk_a_id)],
                        "analysis_run_ids": [str(ar_a_id)],
                    }
                ],
                "permitted_document_ids": [str(doc_a_id)],
                "include_semantic_verification": False,
            },
            headers={"X-CSRF-Token": csrf_b},
        )
        self.assertEqual(ver_resp.status_code, 200, ver_resp.text)
        ver_body = ver_resp.json()
        self.assertNotEqual(ver_body["overall_status"], "verified")
        self.assertEqual(ver_body["evidence_records"], [])

    def test_remaining_api_ownership_paths_rag_combined_orchestrate_and_table_detail(self):
        from app.api.documents import get_doc_embedding_provider, get_doc_llm_provider
        from app.api.investigations import (
            get_combined_embedding_provider,
            get_combined_llm_provider,
            get_orchestration_embedding_provider,
            get_orchestration_llm_provider,
        )
        from app.evaluation.retrieval_benchmark import DeterministicSemanticHashEmbedder
        from app.models.schema_metadata import DiscoveredSchema, DiscoveredTable
        from cryptography.fernet import Fernet

        user_a_id, _client_a, _csrf_a = self._create_user_and_login(
            email="rem_a@datapilot.local", role="analyst"
        )
        user_b_id, client_b, csrf_b = self._create_user_and_login(
            email="rem_b@datapilot.local", role="analyst"
        )

        conn_a_id = uuid.uuid4()
        conn_b_id = uuid.uuid4()
        doc_a_id = uuid.uuid4()
        doc_b_id = uuid.uuid4()
        doc_legacy_id = uuid.uuid4()
        embedder = DeterministicSemanticHashEmbedder()
        vec = embedder.embed_texts(["User A private revenue notes"]) .vectors[0]
        vec_b = embedder.embed_texts(["User B owned document"]) .vectors[0]

        with self.TestingSessionLocal() as db, patch.object(
            settings, "DATAPILOT_ENCRYPTION_KEY", Fernet.generate_key().decode()
        ):
            db.add_all([
                DatabaseConnection(
                    id=conn_a_id,
                    owner_id=user_a_id,
                    name="Rem Conn A",
                    db_type="postgresql",
                    host="localhost",
                    port=5432,
                    database_name="datapilot_test",
                    username="postgres",
                    encrypted_password=encrypt_secret("pw"),
                ),
                DatabaseConnection(
                    id=conn_b_id,
                    owner_id=user_b_id,
                    name="Rem Conn B",
                    db_type="postgresql",
                    host="localhost",
                    port=5432,
                    database_name="datapilot_test",
                    username="postgres",
                    encrypted_password=encrypt_secret("pw"),
                ),
            ])
            db.flush()
            sch_a = DiscoveredSchema(connection_id=conn_a_id, schema_name="public")
            db.add(sch_a)
            db.flush()
            db.add(DiscoveredTable(connection_id=conn_a_id, schema_id=sch_a.id, schema_name="public", table_name="secret_sales", table_type="BASE TABLE"))

            for did, oid, fname, content, emb in (
                (doc_a_id, user_a_id, "user_a_secret.txt", "User A private revenue notes", vec),
                (doc_b_id, user_b_id, "user_b_owned.txt", "User B owned document", vec_b),
                (doc_legacy_id, None, "legacy_doc.txt", "Legacy unclaimed document", vec),
            ):
                db.add(
                    Document(
                        id=did,
                        owner_id=oid,
                        original_filename=fname,
                        storage_key=f"{did}.txt",
                        mime_type="text/plain",
                        file_extension=".txt",
                        file_size_bytes=len(content),
                        checksum_sha256=uuid.uuid4().hex * 2,
                        version=1,
                        title=fname,
                        status="ready",
                        extraction_status="completed",
                        embedding_status="completed",
                    )
                )
                db.flush()
                db.add(
                    DocumentChunk(
                        document_id=did,
                        document_version=1,
                        chunk_index=0,
                        char_start=0,
                        char_end=len(content),
                        content=content,
                        embedding_model=embedder.model_name,
                        embedding_dimensions=1536,
                        embedding=emb,
                    )
                )
            db.commit()

        from unittest.mock import MagicMock
        fake_llm = MagicMock()
        fastapi_app.dependency_overrides[get_doc_embedding_provider] = lambda: embedder
        fastapi_app.dependency_overrides[get_doc_llm_provider] = lambda: fake_llm
        fastapi_app.dependency_overrides[get_combined_embedding_provider] = lambda: embedder
        fastapi_app.dependency_overrides[get_combined_llm_provider] = lambda: fake_llm
        fastapi_app.dependency_overrides[get_orchestration_embedding_provider] = lambda: embedder
        fastapi_app.dependency_overrides[get_orchestration_llm_provider] = lambda: fake_llm

        try:
            # 1. GET /api/connections/{id}/tables/{table} cross-user rejected (404)
            self.assertEqual(
                client_b.get(f"/api/connections/{conn_a_id}/tables/public.secret_sales").status_code,
                404,
            )

            # 2. POST /api/rag/ask: foreign, legacy, unknown, empty, and mixed IDs never leak User A/legacy chunks
            for bad_ids in ([str(doc_a_id)], [str(doc_legacy_id)], [str(uuid.uuid4())], []):
                r = client_b.post(
                    "/api/rag/ask",
                    json={"question": "User A private revenue notes", "document_ids": bad_ids},
                    headers={"X-CSRF-Token": csrf_b},
                )
                self.assertEqual(r.status_code, 200, r.text)
                self.assertTrue(r.json()["insufficient_evidence"])
                self.assertEqual(r.json()["citations"], [])

            # Mixed owned (doc_b) + foreign (doc_a) never cites doc_a
            from app.llm.base import LLMResult, LLMUsage, RAGAnswerOutput
            fake_llm.answer_from_documents.return_value = LLMResult(
                parsed=RAGAnswerOutput(answer="User B doc only.", insufficient_evidence=False, cited_chunk_ids=[]),
                usage=LLMUsage(provider="stub", model="stub"),
            )
            r_mix = client_b.post(
                "/api/rag/ask",
                json={"question": "User B owned document", "document_ids": [str(doc_b_id), str(doc_a_id)]},
                headers={"X-CSRF-Token": csrf_b},
            )
            self.assertEqual(r_mix.status_code, 200)
            self.assertTrue(all(c["document_id"] != str(doc_a_id) for c in r_mix.json()["citations"]))

            # 3. POST /api/investigations/combined: foreign/unknown connection_id -> 404
            for cid in (conn_a_id, uuid.uuid4()):
                r_comb = client_b.post(
                    "/api/investigations/combined",
                    json={"connection_id": str(cid), "question": "Check sales"},
                    headers={"X-CSRF-Token": csrf_b},
                )
                self.assertEqual(r_comb.status_code, 404)

            # 4. POST /api/investigations/orchestrate: foreign/unknown connection_id -> 404
            for cid in (conn_a_id, uuid.uuid4()):
                r_orch = client_b.post(
                    "/api/investigations/orchestrate",
                    json={"connection_id": str(cid), "question": "Check sales"},
                    headers={"X-CSRF-Token": csrf_b},
                )
                self.assertEqual(r_orch.status_code, 404)
        finally:
            for dep in (
                get_doc_embedding_provider,
                get_doc_llm_provider,
                get_combined_embedding_provider,
                get_combined_llm_provider,
                get_orchestration_embedding_provider,
                get_orchestration_llm_provider,
            ):
                fastapi_app.dependency_overrides.pop(dep, None)
