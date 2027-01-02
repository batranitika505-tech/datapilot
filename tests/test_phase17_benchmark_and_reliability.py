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

    def test_evaluation_schema_isolation_excludes_public_tables(self):
        schema = f"eval_iso_{uuid.uuid4().hex[:8]}"
        with self.engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA {schema}"))
            conn.execute(text(f"CREATE TABLE {schema}.isolated_orders (id INTEGER PRIMARY KEY, total NUMERIC)"))
        try:
            with self.TestingSessionLocal() as db, patch.object(
                settings, "DATAPILOT_ENCRYPTION_KEY", Fernet.generate_key().decode()
            ):
                conn_obj = DatabaseConnection(
                    owner_id=self.test_user_id,
                    name=f"p17-iso-{uuid.uuid4().hex[:8]}",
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
                from app.models.schema_metadata import DiscoveredTable
                from app.services.schema_metadata import refresh_connection_schema
                from sqlalchemy import select as sa_select

                refresh_connection_schema(db, conn_obj.id, schema_names=[schema])
                discovered = db.execute(
                    sa_select(DiscoveredTable.schema_name, DiscoveredTable.table_name)
                    .where(DiscoveredTable.connection_id == conn_obj.id)
                ).all()
                self.assertEqual(discovered, [(schema, "isolated_orders")])
        finally:
            with self.engine.begin() as conn:
                conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))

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

    def test_cleanup_after_partial_init_execution_failure_and_unrelated_schema_preserved(self):
        test_url = get_test_database_url()
        unrelated_schema = f"keep_unrelated_{uuid.uuid4().hex[:8]}"
        with self.engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA {unrelated_schema}"))

        try:
            # 1. Exception during _setup_schema (partial initialization)
            runner1 = BenchmarkRunner(mode="mock", database_url=test_url)
            with patch.object(BenchmarkRunner, "_setup_schema", side_effect=RuntimeError("boom_setup")):
                with self.assertRaises(RuntimeError):
                    runner1.run(category="sql_aggregation")

            # 2. Exception during _run_single_case (mid-execution failure)
            runner2 = BenchmarkRunner(mode="mock", database_url=test_url)
            with patch.object(BenchmarkRunner, "_run_single_case", side_effect=RuntimeError("boom_exec")):
                with self.assertRaises(RuntimeError):
                    runner2.run(category="sql_aggregation")

            # 3. Verify no eval_bench_* schemas remain AND unrelated schema is untouched
            with self.engine.connect() as conn:
                leftover = conn.execute(
                    text("SELECT schema_name FROM information_schema.schemata WHERE schema_name LIKE 'eval_bench_%'")
                ).fetchall()
                self.assertEqual(leftover, [])
                kept = conn.execute(
                    text("SELECT schema_name FROM information_schema.schemata WHERE schema_name = :s"),
                    {"s": unrelated_schema},
                ).scalar()
                self.assertEqual(kept, unrelated_schema)
        finally:
            with self.engine.begin() as conn:
                conn.execute(text(f"DROP SCHEMA IF EXISTS {unrelated_schema} CASCADE"))

    def test_context_retrieval_revenue_and_multihop_fk_expansion(self):
        from app.schemas.context import ContextRetrieveRequest
        from app.services.context_retrieval import retrieve_context_for_question
        from app.services.schema_metadata import refresh_connection_schema

        schema = f"ctx_fk_{uuid.uuid4().hex[:8]}"
        conn_id = uuid.uuid4()
        u = self.engine.url
        with self.engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA {schema}"))
            conn.execute(text(f"""
                CREATE TABLE {schema}.customers (id INT PRIMARY KEY, name TEXT, region TEXT, segment TEXT);
                CREATE TABLE {schema}.products (id INT PRIMARY KEY, sku TEXT, category TEXT, unit_price NUMERIC);
                CREATE TABLE {schema}.orders (id INT PRIMARY KEY, customer_id INT REFERENCES {schema}.customers(id), order_date DATE, status TEXT, notes TEXT);
                CREATE TABLE {schema}.order_items (id INT PRIMARY KEY, order_id INT REFERENCES {schema}.orders(id), product_id INT REFERENCES {schema}.products(id), quantity INT, line_total NUMERIC);
            """))

        try:
            with self.TestingSessionLocal() as db:
                db.add(
                    DatabaseConnection(
                        id=conn_id,
                        name=f"Ctx FK {schema}",
                        owner_id=self.test_user_id,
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
                refresh_connection_schema(db, conn_id, schema_names=[schema])

                ctx1 = retrieve_context_for_question(
                    db,
                    conn_id,
                    ContextRetrieveRequest(question="Which product category generated the highest total completed revenue?"),
                )
                names1 = {t.table_name for t in ctx1.tables}
                self.assertTrue({"products", "order_items", "orders"}.issubset(names1), names1)

                ctx2 = retrieve_context_for_question(
                    db,
                    conn_id,
                    ContextRetrieveRequest(question="What is the completed Reagents revenue by customer region for Enterprise segment customers?"),
                )
                names2 = {t.table_name for t in ctx2.tables}
                self.assertTrue({"customers", "orders", "order_items", "products"}.issubset(names2), names2)
        finally:
            with self.engine.begin() as conn:
                conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
            with self.TestingSessionLocal() as db:
                db.execute(text("DELETE FROM database_connections WHERE id = :cid"), {"cid": conn_id})
                db.commit()

    def test_nl_sql_has_document_scope_propagates_to_prompts(self):
        from types import SimpleNamespace
        from app.llm.base import LLMResult, LLMUsage, QuestionInterpretationOutput, SQLGenerationOutput

        mock_ctx = SimpleNamespace(
            connection_id=uuid.uuid4(),
            relevant_schemas=["eval_bench"],
            tables=[
                SimpleNamespace(
                    schema_name="eval_bench",
                    table_name="experiments",
                    full_name="eval_bench.experiments",
                    table_type="table",
                    primary_key_columns=[],
                    business_description=None,
                    db_comment=None,
                    synonyms=[],
                    columns=[
                        SimpleNamespace(
                            column_name="group_name",
                            data_type="text",
                            is_nullable=True,
                            is_primary_key=False,
                            is_foreign_key=False,
                            business_description=None,
                            db_comment=None,
                            unit_or_format=None,
                            synonyms=[],
                        ),
                        SimpleNamespace(
                            column_name="yield_pct",
                            data_type="double precision",
                            is_nullable=True,
                            is_primary_key=False,
                            is_foreign_key=False,
                            business_description=None,
                            db_comment=None,
                            unit_or_format=None,
                            synonyms=[],
                        ),
                    ],
                )
            ],
            relationships=[],
            join_paths=[],
            metrics=[],
            terms=[],
            business_rules=[],
            ambiguities=[],
            truncated=False,
        )
        captured = {}

        class _StubLLM:
            def interpret_question(self, *, question, context_summary=None):
                captured["interp_ctx"] = context_summary
                return LLMResult(
                    parsed=QuestionInterpretationOutput(
                        intent="query_yield",
                        is_answerable=True,
                        is_ambiguous=False,
                    ),
                    usage=LLMUsage(provider="stub", model="stub", status="completed"),
                )

            def generate_sql(self, **kwargs):
                captured["resolved_dates_json"] = kwargs.get("resolved_dates_json")
                return LLMResult(
                    parsed=SQLGenerationOutput(
                        status="generated",
                        sql="SELECT group_name, yield_pct FROM eval_bench.experiments",
                        parameters=[],
                    ),
                    usage=LLMUsage(provider="stub", model="stub", status="completed"),
                )

        stub_llm = _StubLLM()

        with self.TestingSessionLocal() as db, patch(
            "app.services.nl_sql.get_connection", return_value=SimpleNamespace(id=mock_ctx.connection_id, schema_fingerprint="fp")
        ), patch(
            "app.services.nl_sql._persist_nl_query",
            return_value=SimpleNamespace(id=uuid.uuid4(), generated_sql="SELECT 1", sql_explanation=None, answer_summary=None),
        ), patch(
            "app.services.nl_sql.retrieve_context_for_question", return_value=mock_ctx
        ), patch("app.services.nl_sql.validate_generated_sql_against_schema") as val_mock, patch(
            "app.services.nl_sql.execute_query"
        ) as exec_mock:
            val_mock.return_value.validated_sql.sql = "SELECT group_name, yield_pct FROM eval_bench.experiments"
            exec_mock.return_value.id = uuid.uuid4()
            exec_mock.return_value.schema_fingerprint = "fp"
            exec_mock.return_value.columns = []
            exec_mock.return_value.rows = []
            exec_mock.return_value.row_count = 0
            exec_mock.return_value.truncated = False
            exec_mock.return_value.duration_ms = 1

            ask_natural_language_question(
                db,
                request=NLSQLAskRequest(
                    connection_id=mock_ctx.connection_id,
                    question="What was Alpha's yield_pct in September 2025 and what did protocol notes say?",
                    has_document_scope=True,
                    include_explanation=False,
                ),
                provider=stub_llm,
            )

        self.assertIn("table_columns", captured["interp_ctx"])
        self.assertIn('"document_scope_available": true', captured["interp_ctx"])
        self.assertIn('"document_scope_available": true', captured["resolved_dates_json"])

    def test_join01_unordered_and_comb01_alignment_contract(self):
        from app.evaluation.benchmark_registry import get_benchmark_cases
        from app.evaluation.metrics import assess_citations, assess_answer_faithfulness, compare_sql_results

        cases = {c.case_id: c for c in get_benchmark_cases()}
        j1 = cases["join_01_customer_order_stats"]
        self.assertFalse(j1.expected_sql.ordered)
        cmp_j1 = compare_sql_results(
            j1.expected_sql,
            ["name", "order_count", "total_revenue", "average_order_value"],
            [["Acme Labs", 2, 3030.0, 1515.0], ["Beacon Bio", 2, 860.0, 430.0], ["Crest Clinical", 2, 4000.0, 2000.0]],
        )
        self.assertTrue(cmp_j1.tolerance_match)

        c1 = cases["comb_01_alpha_september_yield"]
        cmp_c1 = compare_sql_results(c1.expected_sql, ["group_name", "yield_pct"], [["Alpha", 79.0]])
        self.assertTrue(cmp_c1.exact_match)
        cit = assess_citations(
            [{"chunk_id": "c1", "filename": "eval_reagent_protocol.txt", "same_owner": True, "in_scope": True}],
            expected_doc_filenames=c1.expected_relevant_doc_filenames,
            min_citations=c1.expected_citations_min,
        )
        faith_ok, _ = assess_answer_faithfulness(
            "SQL shows Alpha's September 2025 yield_pct was 79.0%. Protocol notes indicate a supplier transition coincided with it.",
            forbid_causal_claim=c1.forbid_causal_claim,
            citation_assessment=cit,
            require_citation=True,
        )
        self.assertTrue(faith_ok)

        # Verify doc_01 exact numeric precision check rejects rounded '79%' when '79.0%' is required
        d1 = cases["doc_01_reagent_supplier_drop"]
        cit_d1 = assess_citations(
            [{"chunk_id": "d1", "filename": "eval_reagent_protocol.txt", "same_owner": True, "in_scope": True}],
            expected_doc_filenames=d1.expected_relevant_doc_filenames,
            min_citations=d1.expected_citations_min,
        )
        ok_exact, _ = assess_answer_faithfulness(
            "Alpha experienced a reagent batch supplier transition with yield 79.0%.",
            expected_phrases=d1.expected_relevant_phrases,
            citation_assessment=cit_d1,
            require_citation=True,
        )
        self.assertTrue(ok_exact)
        ok_rounded, issues_rounded = assess_answer_faithfulness(
            "Alpha experienced a reagent batch supplier transition with yield 79%.",
            expected_phrases=d1.expected_relevant_phrases,
            citation_assessment=cit_d1,
            require_citation=True,
        )
        self.assertFalse(ok_rounded)
        self.assertTrue(any("79.0%" in i for i in issues_rounded))


if __name__ == "__main__":
    unittest.main()
