import threading
import unittest
from unittest.mock import MagicMock, patch
import uuid

from cryptography.fernet import Fernet
from sqlalchemy import text

from app.config import settings
from app.evaluation.report_generator import compare_reports
from app.evaluation.runner import BenchmarkRunner
from app.llm.base import LLMProviderError
from app.models.auth import User
from app.models.connection import DatabaseConnection
from app.services.crypto import encrypt_secret
from app.services.nl_sql import ask_natural_language_question
from app.schemas.nl_sql import NLSQLAskRequest

try:
    from tests.fixtures import DatasetAPITestBase, get_test_database_url
except ImportError:
    from fixtures import DatasetAPITestBase, get_test_database_url


class TestPhase17BenchmarkAndReliability(unittest.TestCase, DatasetAPITestBase):
    """PostgreSQL integration, concurrency, failure-mode, and E2E reliability tests."""

    @classmethod
    def setUpClass(cls):
        cls.init_test_database()

    @classmethod
    def tearDownClass(cls):
        cls.teardown_test_database()

    def setUp(self):
        self.setup_temp_storage_and_db()

    def tearDown(self):
        self.teardown_temp_storage_and_db()

    def test_full_30_case_benchmark_reproducibility_and_cleanup(self):
        test_url = get_test_database_url()
        runner = BenchmarkRunner(mode="mock", database_url=test_url)
        rep1 = runner.run()
        rep2 = runner.run()

        self.assertEqual(rep1.total_cases, 30)
        self.assertEqual(rep1.passed_cases, 30)
        self.assertEqual(rep1.failed_cases, 0)
        self.assertEqual(rep2.passed_cases, 30)

        comp = compare_reports(rep1, rep2)
        self.assertEqual(comp.regressed_cases, [])
        self.assertEqual(len(comp.unchanged_passed), 30)

        # Verify no leftover eval_bench_* schemas remain
        with self.engine.connect() as conn:
            leftover = conn.execute(
                text("SELECT schema_name FROM information_schema.schemata WHERE schema_name LIKE 'eval_bench_%'")
            ).fetchall()
            self.assertEqual(leftover, [])

    def test_concurrent_benchmark_runs_isolated(self):
        test_url = get_test_database_url()
        barrier = threading.Barrier(2, timeout=15)
        reports = []
        errors = []
        lock = threading.Lock()

        def worker():
            try:
                barrier.wait()
                rep = BenchmarkRunner(mode="mock", database_url=test_url).run(category="sql_aggregation")
                with lock:
                    reports.append(rep)
            except Exception as exc:
                with lock:
                    errors.append(exc)

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join(timeout=30)
        t2.join(timeout=30)

        self.assertEqual(errors, [])
        self.assertEqual(len(reports), 2)
        for r in reports:
            self.assertEqual(r.total_cases, 3)
            self.assertEqual(r.passed_cases, 3)

    def test_provider_billing_quota_not_retried_and_db_failure_preserved(self):
        with self.TestingSessionLocal() as db, patch.object(
            settings, "DATAPILOT_ENCRYPTION_KEY", Fernet.generate_key().decode()
        ):
            conn_obj = DatabaseConnection(
                owner_id=self.test_user_id,
                name=f"p17-fail-{uuid.uuid4().hex[:8]}",
                db_type="postgresql",
                host=self.engine.url.host or "localhost",
                port=self.engine.url.port or 5432,
                database_name=self.engine.url.database or "datapilot_test",
                username=self.engine.url.username or "postgres",
                encrypted_password=encrypt_secret(self.engine.url.password or ""),
            )
            db.add(conn_obj)
            db.commit()
            db.refresh(conn_obj)
            from app.services.schema_metadata import refresh_connection_schema
            refresh_connection_schema(db, conn_obj.id)

            provider = MagicMock()
            provider.provider_name = "openai"
            provider.interpret_question.side_effect = LLMProviderError(
                "billing_quota_exceeded",
                "OpenAI billing quota exceeded.",
                provider="openai",
                model="gpt-4o-mini",
            )

            res = ask_natural_language_question(
                db,
                request=NLSQLAskRequest(connection_id=conn_obj.id, question="Count orders"),
                provider=provider,
                owner_id=self.test_user_id,
            )
            self.assertEqual(res.status, "failed")
            self.assertEqual(res.error_category, "billing_quota_exceeded")
            # Must not retry permanent billing exhaustion
            self.assertEqual(provider.interpret_question.call_count, 1)

            db.delete(conn_obj)
            db.commit()


if __name__ == "__main__":
    unittest.main()
