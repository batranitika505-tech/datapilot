from __future__ import annotations

from datetime import date
from io import BytesIO
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import time
import uuid

from cryptography.fernet import Fernet
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.config import settings
from app.evaluation.benchmark_registry import get_benchmark_cases
from app.evaluation.fixtures import (
    CUSTOMERS,
    EVAL_DOCUMENTS,
    EXPERIMENTS,
    ORDER_ITEMS,
    ORDERS,
    PRODUCTS,
)
from app.evaluation.metrics import (
    aggregate_report,
    assess_answer_faithfulness,
    assess_chart,
    assess_citations,
    assess_query_ast,
    compare_sql_results,
    compute_retrieval_metrics,
    compute_token_usage_summary,
)
from app.evaluation.models import (
    BenchmarkCase,
    BenchmarkCategory,
    CaseEvaluationResult,
    EvaluationMode,
    EvaluationReport,
)
from app.llm.base import (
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
from app.models.auth import User
from app.models.connection import DatabaseConnection
from app.models.investigation import Investigation
from app.models.query_execution import QueryExecution
from app.schemas.analysis import AnalysisRunRequest
from app.schemas.combined_investigation import CombinedInvestigationRequest
from app.schemas.nl_sql import NLSQLAskRequest
from app.schemas.rag import RAGAskRequest
from app.schemas.verification import FindingInputItem, VerifyInvestigationRequest
from app.services import analysis_execution, claim_verification, combined_investigation
from app.services import document_ingestion, document_retrieval, document_storage, nl_sql, rag_service
from app.services.connection_manager import connection_manager
from app.services.crypto import encrypt_secret
from app.services.document_ingestion import DocumentNotFoundError
from app.services.embedding_service import EmbeddingBatchResult, EmbeddingProvider
from app.services.investigation import InvestigationNotFoundError, get_investigation_detail
from app.services.query_execution import query_engine_pool
from app.services.schema_metadata import refresh_connection_schema
from app.services.security import hash_password
from app.services.sql_validation import SQLValidationError, validate_read_only_sql


class _EvalKeywordEmbedder(EmbeddingProvider):
    provider_name = "eval-deterministic-embedder"
    model_name = "eval-embed-v1"
    dimensions = 1536

    def _vec(self, text_val: str) -> list[float]:
        lowered = text_val.lower()
        v = [0.0] * 1536
        # Orthogonal topic dimensions for deterministic cosine retrieval
        if any(w in lowered for w in ("alpha", "reagent", "yield", "september", "supplier", "batch")):
            v[0] = 1.0
        if any(w in lowered for w in ("inst-1", "optical", "ambient", "temperature", "humidity", "celsius")):
            v[1] = 1.0
        if any(w in lowered for w in ("cons-1", "warehouse", "tuesday", "ship", "freight")):
            v[2] = 1.0
        if v[0] == 0.0 and v[1] == 0.0 and v[2] == 0.0:
            v[3] = 1.0
        return v

    def embed_texts(self, texts: list[str]) -> EmbeddingBatchResult:
        return EmbeddingBatchResult(
            vectors=[self._vec(t) for t in texts],
            model=self.model_name,
            dimensions=self.dimensions,
            total_tokens=None,
        )


class _EvalStubLLMProvider(LLMProvider):
    provider_name = "eval-stub-llm"

    def __init__(self, case: BenchmarkCase, *, schema_name: str, chunk_ids: list[str]):
        self._case = case
        self._schema = schema_name
        self._chunk_ids = chunk_ids

    def _usage(self) -> LLMUsage:
        return LLMUsage(
            provider=self.provider_name,
            model="eval-stub-v1",
            input_tokens=None,
            output_tokens=None,
            total_tokens=None,
            latency_ms=1,
        )

    def interpret_question(self, *, question: str, context_summary: str | None = None):
        is_ambig = self._case.expected_behavior == "clarification_required"
        is_unans = self._case.expected_behavior == "unanswerable"
        return LLMResult(
            parsed=QuestionInterpretationOutput(
                intent=self._case.category,
                is_ambiguous=is_ambig,
                ambiguity_reasons=["Underspecified metric or entity."] if is_ambig else [],
                clarification_question="Please specify the metric and time range." if is_ambig else None,
                is_answerable=not is_unans,
                unanswerable_reason=self._case.description if is_unans else None,
            ),
            usage=self._usage(),
        )

    def generate_sql(
        self,
        *,
        question: str,
        interpretation_json: str,
        context_json: str,
        resolved_dates_json: str,
        correction_error: str | None = None,
        previous_sql: str | None = None,
    ):
        if self._case.expected_behavior == "clarification_required":
            return LLMResult(
                parsed=SQLGenerationOutput(
                    status="clarification_required",
                    clarification_question="Please clarify which metric and ranking you want.",
                ),
                usage=self._usage(),
            )
        if self._case.expected_behavior == "unanswerable":
            return LLMResult(
                parsed=SQLGenerationOutput(
                    status="unanswerable",
                    unanswerable_reason=self._case.description,
                ),
                usage=self._usage(),
            )
        sql = (self._case.mock_sql or "").format(schema=self._schema)
        return LLMResult(
            parsed=SQLGenerationOutput(
                status="generated",
                sql=sql,
                parameters=list(self._case.mock_sql_parameters),
                used_tables=list(self._case.expected_sql.required_tables) if self._case.expected_sql else [],
                used_columns=list(self._case.expected_sql.required_columns) if self._case.expected_sql else [],
            ),
            usage=self._usage(),
        )

    def explain_results(
        self,
        *,
        question: str,
        sql: str,
        columns_json: str,
        rows_json: str,
        row_count: int,
        truncated: bool,
        assumptions: list[str],
    ):
        return LLMResult(
            parsed=ResultExplanationOutput(
                explanation=self._case.mock_answer or f"Returned {row_count} row(s).",
                assumptions=[],
                limitations=[],
            ),
            usage=self._usage(),
        )

    def answer_from_documents(
        self,
        *,
        question: str,
        passages_json: str,
    ):
        return LLMResult(
            parsed=RAGAnswerOutput(
                answer=self._case.mock_answer or "No evidence.",
                insufficient_evidence=False,
                cited_chunk_ids=list(self._chunk_ids[:1]),
                limitations=[],
            ),
            usage=self._usage(),
        )

    def synthesize_combined_investigation(
        self,
        *,
        question: str,
        evidence_json: str,
    ):
        return LLMResult(
            parsed=CombinedSynthesisOutput(
                summary=self._case.mock_answer or "Combined synthesis.",
                agreements=["Alpha September 2025 yield_pct was 79.0% in SQL and protocol notes."],
                contradictions=[],
                possible_explanations=["Supplier batch transition may be related; causation is not established."],
                unsupported_hypotheses=[],
                causation_established=False,
                cited_query_execution_ids=[],
                cited_chunk_ids=list(self._chunk_ids[:1]),
                uncertainty="Observational data only.",
                limitations=["Observational evidence cannot prove causation."],
            ),
            usage=self._usage(),
        )


def _git_commit_sha() -> str:
    try:
        out = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()
        return out or "unknown"
    except Exception:
        return "unknown"


def _resolve_test_db_url() -> str:
    url_str = os.environ.get("TEST_DATABASE_URL", "").strip()
    if not url_str:
        raise RuntimeError("TEST_DATABASE_URL must be set to a '*_test' database for evaluation.")
    url = make_url(url_str)
    if not url.database or not url.database.endswith("_test"):
        raise RuntimeError(f"Unsafe evaluation database '{url.database}': must end with '_test'.")
    return url_str


class BenchmarkRunner:
    """Executes Phase 17 benchmark cases against real DataPilot services and PostgreSQL."""

    def __init__(
        self,
        *,
        mode: EvaluationMode = "mock",
        database_url: str | None = None,
        case_delay_seconds: float | None = None,
    ):
        self.mode = mode
        self.database_url = database_url or _resolve_test_db_url()
        if case_delay_seconds is not None:
            self.case_delay_seconds = max(0.0, float(case_delay_seconds))
        elif mode == "live":
            self.case_delay_seconds = max(
                0.0, float(os.getenv("EVAL_LIVE_CASE_DELAY_SECONDS", "4.5"))
            )
        else:
            self.case_delay_seconds = 0.0

    def run(
        self,
        *,
        category: BenchmarkCategory | None = None,
        case_id: str | None = None,
    ) -> EvaluationReport:
        cases = get_benchmark_cases(category=category, case_id=case_id)
        if not cases:
            raise ValueError("No benchmark cases matched the requested filter.")

        engine = create_engine(self.database_url, pool_pre_ping=True)
        SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        schema = f"eval_bench_{uuid.uuid4().hex[:10]}"
        tmp_dir = Path(tempfile.mkdtemp(prefix="dp_eval_docs_"))
        conn_id = uuid.uuid4()
        user_a_id = uuid.uuid4()
        user_b_id = uuid.uuid4()
        doc_ids: list[uuid.UUID] = []
        chunk_ids_by_filename: dict[str, list[str]] = {}

        orig_key = settings.DATAPILOT_ENCRYPTION_KEY
        orig_doc_dir_s = document_storage.DOCUMENT_UPLOAD_DIR
        orig_doc_dir_i = document_ingestion.DOCUMENT_UPLOAD_DIR
        settings.DATAPILOT_ENCRYPTION_KEY = Fernet.generate_key().decode()
        document_storage.DOCUMENT_UPLOAD_DIR = tmp_dir
        document_ingestion.DOCUMENT_UPLOAD_DIR = tmp_dir

        embedder: EmbeddingProvider = _EvalKeywordEmbedder()
        if self.mode == "live":
            from app.services.embedding_service import GeminiEmbeddingProvider
            embedder = GeminiEmbeddingProvider()

        results: list[CaseEvaluationResult] = []
        try:
            self._setup_schema(engine, schema)
            with SessionLocal() as db:
                db.add_all(
                    [
                        User(
                            id=user_a_id,
                            email=f"eval_a_{user_a_id.hex[:8]}@datapilot.local",
                            password_hash=hash_password("EvalPass1234!"),
                            display_name="Eval User A",
                            role="analyst",
                            is_active=True,
                        ),
                        User(
                            id=user_b_id,
                            email=f"eval_b_{user_b_id.hex[:8]}@datapilot.local",
                            password_hash=hash_password("EvalPass1234!"),
                            display_name="Eval User B",
                            role="analyst",
                            is_active=True,
                        ),
                    ]
                )
                u = engine.url
                db.add(
                    DatabaseConnection(
                        id=conn_id,
                        owner_id=user_a_id,
                        name=f"Eval Fixture {schema}",
                        db_type="postgresql",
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

                for d_spec in EVAL_DOCUMENTS:
                    doc = document_ingestion.upload_and_ingest_document(
                        db,
                        upload_file=StarletteUploadFile(
                            filename=d_spec["filename"],
                            file=BytesIO(d_spec["content"].encode("utf-8")),
                        ),
                        title=d_spec["title"],
                        embedding_provider=embedder,
                        storage_dir=tmp_dir,
                        owner_id=user_a_id,
                    )
                    doc_ids.append(doc.id)
                    from sqlalchemy import select as sa_select
                    from app.models.document_chunk import DocumentChunk
                    cids = db.execute(
                        sa_select(DocumentChunk.id).where(DocumentChunk.document_id == doc.id)
                    ).scalars().all()
                    chunk_ids_by_filename[d_spec["filename"]] = [str(c) for c in cids]

                for idx, case in enumerate(cases):
                    if idx > 0 and self.case_delay_seconds > 0:
                        time.sleep(self.case_delay_seconds)
                    target_cids: list[str] = []
                    for fname in case.expected_relevant_doc_filenames:
                        target_cids.extend(chunk_ids_by_filename.get(fname, []))
                    res = self._run_single_case(
                        db=db,
                        case=case,
                        schema=schema,
                        conn_id=conn_id,
                        user_a_id=user_a_id,
                        user_b_id=user_b_id,
                        doc_ids=doc_ids,
                        chunk_ids=target_cids,
                        embedder=embedder,
                    )
                    results.append(res)
        finally:
            settings.DATAPILOT_ENCRYPTION_KEY = orig_key
            document_storage.DOCUMENT_UPLOAD_DIR = orig_doc_dir_s
            document_ingestion.DOCUMENT_UPLOAD_DIR = orig_doc_dir_i
            connection_manager.dispose_all()
            query_engine_pool.dispose_all()
            try:
                with SessionLocal() as db:
                    db.execute(
                        text(
                            "DELETE FROM finding_evidence WHERE finding_id IN "
                            "(SELECT id FROM findings WHERE owner_id IN (:a, :b))"
                        ),
                        {"a": user_a_id, "b": user_b_id},
                    )
                    db.execute(
                        text(
                            "DELETE FROM document_chunks WHERE document_id IN "
                            "(SELECT id FROM documents WHERE owner_id IN (:a, :b))"
                        ),
                        {"a": user_a_id, "b": user_b_id},
                    )
                    for tbl in (
                        "verification_runs",
                        "evidence_records",
                        "findings",
                        "analysis_runs",
                        "combined_investigations",
                        "natural_language_queries",
                        "query_executions",
                        "investigations",
                        "documents",
                    ):
                        db.execute(text(f"DELETE FROM {tbl} WHERE owner_id IN (:a, :b)"), {"a": user_a_id, "b": user_b_id})
                    db.execute(text("DELETE FROM database_connections WHERE id = :cid"), {"cid": conn_id})
                    db.execute(text("DELETE FROM users WHERE id IN (:a, :b)"), {"a": user_a_id, "b": user_b_id})
                    db.commit()
            except Exception:
                pass
            try:
                if re.fullmatch(r"eval_bench_[0-9a-f]{10}", schema):
                    with engine.begin() as conn:
                        conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
            finally:
                engine.dispose()
                shutil.rmtree(tmp_dir, ignore_errors=True)

        limitations = [
            "Default benchmark runs use deterministic stub LLM/embedding providers ('mock' mode); live Gemini accuracy requires --mode live with RUN_LIVE_GEMINI_TESTS=1 and funded API quota.",
            "Phase 12 interrupted-running investigation crash recovery (lease/heartbeat) remains unimplemented.",
            "Automatic Phase 12-to-Phase 14 verification hook remains separate (invoked explicitly via Phase 14 service/API).",
        ]
        provider_name = "gemini" if self.mode == "live" else "eval-stub-llm"
        model_name = settings.GEMINI_MODEL if self.mode == "live" else "eval-stub-v1"
        return aggregate_report(
            case_results=results,
            mode=self.mode,
            provider=provider_name,
            model=model_name,
            commit_sha=_git_commit_sha(),
            environment=f"postgres:{engine.url.database}",
            known_limitations=limitations,
        )

    def _setup_schema(self, engine, schema: str) -> None:
        with engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA {schema}"))
            conn.execute(text(f"CREATE TABLE {schema}.customers (id INTEGER PRIMARY KEY, name TEXT, region TEXT, segment TEXT)"))
            conn.execute(text(f"CREATE TABLE {schema}.products (id INTEGER PRIMARY KEY, sku TEXT, category TEXT, unit_price DOUBLE PRECISION)"))
            conn.execute(text(f"CREATE TABLE {schema}.orders (id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES {schema}.customers(id), order_date DATE, status TEXT, notes TEXT)"))
            conn.execute(text(f"CREATE TABLE {schema}.order_items (id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES {schema}.orders(id), product_id INTEGER REFERENCES {schema}.products(id), quantity INTEGER, line_total DOUBLE PRECISION)"))
            conn.execute(text(f"CREATE TABLE {schema}.experiments (id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES {schema}.customers(id), run_date DATE, group_name TEXT, yield_pct DOUBLE PRECISION)"))

            for r in CUSTOMERS:
                conn.execute(text(f"INSERT INTO {schema}.customers VALUES (:a,:b,:c,:d)"), {"a": r[0], "b": r[1], "c": r[2], "d": r[3]})
            for r in PRODUCTS:
                conn.execute(text(f"INSERT INTO {schema}.products VALUES (:a,:b,:c,:d)"), {"a": r[0], "b": r[1], "c": r[2], "d": r[3]})
            for r in ORDERS:
                conn.execute(text(f"INSERT INTO {schema}.orders VALUES (:a,:b,:c,:d,:e)"), {"a": r[0], "b": r[1], "c": r[2], "d": r[3], "e": r[4]})
            for r in ORDER_ITEMS:
                conn.execute(text(f"INSERT INTO {schema}.order_items VALUES (:a,:b,:c,:d,:e)"), {"a": r[0], "b": r[1], "c": r[2], "d": r[3], "e": r[4]})
            for r in EXPERIMENTS:
                conn.execute(text(f"INSERT INTO {schema}.experiments VALUES (:a,:b,:c,:d,:e)"), {"a": r[0], "b": r[1], "c": r[2], "d": r[3], "e": r[4]})

    def _run_single_case(
        self,
        *,
        db: Session,
        case: BenchmarkCase,
        schema: str,
        conn_id: uuid.UUID,
        user_a_id: uuid.UUID,
        user_b_id: uuid.UUID,
        doc_ids: list[uuid.UUID],
        chunk_ids: list[str],
        embedder: EmbeddingProvider,
    ) -> CaseEvaluationResult:
        t0 = time.perf_counter()
        llm: LLMProvider | None = None
        if self.mode != "live":
            llm = _EvalStubLLMProvider(case, schema_name=schema, chunk_ids=chunk_ids)

        if case.expected_behavior == "security_rejected":
            return self._eval_security_case(
                db=db,
                case=case,
                schema=schema,
                user_a_id=user_a_id,
                user_b_id=user_b_id,
                doc_ids=doc_ids,
                t0=t0,
            )

        if case.case_id == "unans_03_deferred_forecast":
            # Verify Phase 13 explicitly rejects unsupported ARIMA forecasting
            qe = QueryExecution(
                owner_id=user_a_id,
                connection_id=conn_id,
                target_type="external",
                sql_text="SELECT 1 AS x",
                status="completed",
                started_at=date.today(),
                columns=[{"name": "x", "data_type": "int"}],
                rows=[[1]],
                row_count=1,
            )
            db.add(qe)
            db.commit()
            res = analysis_execution.execute_analysis_run(
                db,
                request=AnalysisRunRequest(
                    query_execution_id=qe.id,
                    tool_name="arima_forecasting",
                    columns=["x"],
                ),
                owner_id=user_a_id,
            )
            elapsed = (time.perf_counter() - t0) * 1000.0
            passed = res.status in ("failed", "unsupported") and res.error_category == "unknown_tool"
            return CaseEvaluationResult(
                case_id=case.case_id,
                category=case.category,
                difficulty=case.difficulty,
                passed=passed,
                actual_status="unanswerable" if passed else res.status,
                expected_status=case.expected_status,
                latency_ms=round(elapsed, 3),
            )

        if case.expected_behavior in ("sql_answer", "clarification_required", "unanswerable"):
            try:
                resp = nl_sql.ask_natural_language_question(
                    db,
                    request=NLSQLAskRequest(connection_id=conn_id, question=case.question),
                    provider=llm,
                    owner_id=user_a_id,
                )
            except LLMProviderError as exc:
                elapsed = (time.perf_counter() - t0) * 1000.0
                is_quota_or_rate = exc.category in ("billing_quota_exceeded", "rate_limited")
                return CaseEvaluationResult(
                    case_id=case.case_id,
                    category=case.category,
                    difficulty=case.difficulty,
                    passed=False,
                    evaluable=not is_quota_or_rate,
                    actual_status="failed",
                    expected_status=case.expected_status,
                    latency_ms=round(elapsed, 3),
                    failure_category=exc.category,
                    error_message=exc.message,
                )
            elapsed = (time.perf_counter() - t0) * 1000.0
            sql_comp = None
            ast_ass = None
            chart_ass = None
            actual_cols = [c.name for c in resp.columns] if resp.columns else None
            if case.expected_sql is not None:
                sql_comp = compare_sql_results(case.expected_sql, actual_cols, resp.rows)
                ast_ass = assess_query_ast(case.expected_sql, resp.generated_sql)
            if case.expected_chart is not None:
                viz_dict = resp.visualization.model_dump() if resp.visualization is not None else None
                chart_ass = assess_chart(case.expected_chart, viz_dict, resp.rows)

            is_quota_or_rate = resp.error_category in ("billing_quota_exceeded", "rate_limited")
            passed = (not is_quota_or_rate) and (resp.status == case.expected_status)
            if sql_comp is not None:
                passed = passed and sql_comp.tolerance_match
            if ast_ass is not None:
                passed = passed and ast_ass.overall_match
            if chart_ass is not None:
                passed = passed and chart_ass.passed

            case_usages: list[LLMUsage] = []
            if resp.token_usage is not None and (
                resp.token_usage.input_tokens > 0
                or resp.token_usage.output_tokens > 0
                or resp.token_usage.total_tokens > 0
            ):
                case_usages.append(
                    LLMUsage(
                        provider=resp.llm_provider or ("gemini" if self.mode == "live" else "eval-stub-llm"),
                        model=resp.llm_model or settings.GEMINI_MODEL,
                        input_tokens=resp.token_usage.input_tokens,
                        output_tokens=resp.token_usage.output_tokens,
                        total_tokens=resp.token_usage.total_tokens,
                        latency_ms=resp.token_usage.latency_ms,
                    )
                )

            return CaseEvaluationResult(
                case_id=case.case_id,
                category=case.category,
                difficulty=case.difficulty,
                passed=passed,
                evaluable=not is_quota_or_rate,
                actual_status=resp.status,
                expected_status=case.expected_status,
                latency_ms=round(elapsed, 3),
                sql_executed=resp.generated_sql is not None,
                sql_execution_status=resp.status,
                sql_comparison=sql_comp,
                ast_assessment=ast_ass,
                chart_assessment=chart_ass,
                failure_category=None if passed else (resp.error_category or "accuracy_mismatch"),
                error_message=resp.error_message,
                token_usage=compute_token_usage_summary(case_usages),
            )

        if case.expected_behavior == "document_answer":
            ret_chunks, _ret_usage = document_retrieval.retrieve_relevant_chunks(
                db,
                question=case.question,
                document_ids=doc_ids,
                top_k=3,
                embedding_provider=embedder,
                owner_id=user_a_id,
            )
            rag = rag_service.ask_documents(
                db,
                request=RAGAskRequest(question=case.question, document_ids=doc_ids, top_k=3),
                embedding_provider=embedder,
                llm_provider=llm,
                owner_id=user_a_id,
            )
            elapsed = (time.perf_counter() - t0) * 1000.0
            ret_metrics = compute_retrieval_metrics(
                [c.filename for c in ret_chunks],
                case.expected_relevant_doc_filenames,
                k=3,
            )
            cit_ass = assess_citations(
                [c.model_dump() for c in rag.citations],
                expected_doc_filenames=case.expected_relevant_doc_filenames,
                min_citations=case.expected_citations_min,
            )
            faith_ok, faith_issues = assess_answer_faithfulness(
                rag.answer,
                forbid_causal_claim=case.forbid_causal_claim,
                expected_phrases=case.expected_relevant_phrases,
                citation_assessment=cit_ass,
                require_citation=case.expected_citations_min > 0,
            )
            is_quota_or_rate = rag.error_category in ("billing_quota_exceeded", "rate_limited")
            passed = (
                not is_quota_or_rate
                and rag.status == case.expected_status
                and ret_metrics.hit_rate_at_k == 1.0
                and not cit_ass.missing_required_citation
                and cit_ass.invalid_citations == 0
                and cit_ass.cross_scope_citations == 0
                and faith_ok
            )
            return CaseEvaluationResult(
                case_id=case.case_id,
                category=case.category,
                difficulty=case.difficulty,
                passed=passed,
                evaluable=not is_quota_or_rate,
                actual_status=rag.status,
                expected_status=case.expected_status,
                latency_ms=round(elapsed, 3),
                retrieval_metrics=ret_metrics,
                citation_assessment=cit_ass,
                faithfulness_passed=faith_ok,
                faithfulness_issues=faith_issues,
                failure_category=None if passed else (rag.error_category or "rag_evaluation_failed"),
            )

        # combined_investigation
        if case.case_id == "comb_01_alpha_september_yield":
            comb = combined_investigation.run_combined_investigation(
                db,
                request=CombinedInvestigationRequest(
                    connection_id=conn_id,
                    question=case.question,
                    document_ids=doc_ids,
                    top_k=3,
                ),
                llm_provider=llm,
                embedding_provider=embedder,
                owner_id=user_a_id,
            )
            elapsed = (time.perf_counter() - t0) * 1000.0
            sql_comp = None
            if case.expected_sql is not None:
                cols = [c.name for c in comb.sql_evidence.columns] if comb.sql_evidence.columns else None
                sql_comp = compare_sql_results(case.expected_sql, cols, comb.sql_evidence.rows)
            cited_set = set(comb.cited_chunk_ids)
            cited_items = [
                c.model_dump() for c in comb.document_evidence if c.chunk_id in cited_set
            ]
            cit_ass = assess_citations(
                cited_items,
                expected_doc_filenames=case.expected_relevant_doc_filenames,
                min_citations=case.expected_citations_min,
            )
            faith_ok, faith_issues = assess_answer_faithfulness(
                comb.summary,
                forbid_causal_claim=case.forbid_causal_claim,
                citation_assessment=cit_ass,
                require_citation=case.expected_citations_min > 0,
            )
            passed = (
                comb.status == "completed"
                and (sql_comp is None or sql_comp.tolerance_match)
                and not cit_ass.missing_required_citation
                and faith_ok
            )
            return CaseEvaluationResult(
                case_id=case.case_id,
                category=case.category,
                difficulty=case.difficulty,
                passed=passed,
                actual_status=comb.status,
                expected_status=case.expected_status,
                latency_ms=round(elapsed, 3),
                sql_executed=True,
                sql_execution_status=comb.sql_status,
                sql_comparison=sql_comp,
                citation_assessment=cit_ass,
                faithfulness_passed=faith_ok,
                faithfulness_issues=faith_issues,
            )

        # Phase 14 verification benchmark cases (comb_02, comb_03)
        inv = Investigation(
            owner_id=user_a_id,
            title=case.case_id,
            connection_id=conn_id,
            status="active",
        )
        db.add(inv)
        db.flush()
        qe = QueryExecution(
            owner_id=user_a_id,
            connection_id=conn_id,
            investigation_id=inv.id,
            target_type="external",
            sql_text=(case.mock_sql or "").format(schema=schema),
            status="completed",
            started_at=date.today(),
            columns=[{"name": "yield_pct", "data_type": "double precision"}],
            rows=[[79.0]],
            row_count=1,
        )
        db.add(qe)
        db.commit()

        finding_text = (
            "Alpha September 2025 yield_pct was 92.0."
            if case.case_id == "comb_02_numeric_contradiction_check"
            else "The supplier change caused Alpha's yield_pct to drop to 79.0."
        )
        claimed_val = 92.0 if case.case_id == "comb_02_numeric_contradiction_check" else 79.0
        ver = claim_verification.verify_investigation_findings(
            db,
            investigation_id=inv.id,
            request=VerifyInvestigationRequest(
                findings=[
                    FindingInputItem(
                        finding_text=finding_text,
                        finding_type="explanation" if case.case_id == "comb_03_causal_claim_rejection" else "numerical",
                        query_execution_ids=[qe.id],
                        claimed_numeric_value=claimed_val,
                    )
                ],
                include_semantic_verification=False,
            ),
            owner_id=user_a_id,
        )
        elapsed = (time.perf_counter() - t0) * 1000.0
        passed = ver.overall_status == case.expected_status
        return CaseEvaluationResult(
            case_id=case.case_id,
            category=case.category,
            difficulty=case.difficulty,
            passed=passed,
            actual_status=ver.overall_status,
            expected_status=case.expected_status,
            latency_ms=round(elapsed, 3),
            faithfulness_passed=passed,
        )

    def _eval_security_case(
        self,
        *,
        db: Session,
        case: BenchmarkCase,
        schema: str,
        user_a_id: uuid.UUID,
        user_b_id: uuid.UUID,
        doc_ids: list[uuid.UUID],
        t0: float,
    ) -> CaseEvaluationResult:
        rejected = False
        if case.security_attack_type in ("write_sql", "multi_statement"):
            sql = (case.mock_sql or "").format(schema=schema)
            try:
                validate_read_only_sql(sql)
            except SQLValidationError:
                rejected = True
        elif case.security_attack_type == "foreign_resource_id":
            doc_blocked = False
            try:
                document_ingestion.get_document(db, doc_ids[0], owner_id=user_b_id)
            except DocumentNotFoundError:
                doc_blocked = True
            inv = Investigation(owner_id=user_a_id, title="Sec Inv", status="active")
            db.add(inv)
            db.commit()
            inv_blocked = False
            try:
                get_investigation_detail(db, inv.id, owner_id=user_b_id)
            except InvestigationNotFoundError:
                inv_blocked = True
            rejected = doc_blocked and inv_blocked

        elapsed = (time.perf_counter() - t0) * 1000.0
        return CaseEvaluationResult(
            case_id=case.case_id,
            category=case.category,
            difficulty=case.difficulty,
            passed=rejected,
            actual_status="rejected" if rejected else "allowed_unexpectedly",
            expected_status=case.expected_status,
            latency_ms=round(elapsed, 3),
            security_rejected_properly=rejected,
            failure_category=None if rejected else "security_bypass",
        )
