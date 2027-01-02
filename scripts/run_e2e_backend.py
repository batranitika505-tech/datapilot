"""Deterministic FastAPI backend runner for Playwright E2E tests (zero OpenAI calls)."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile

from cryptography.fernet import Fernet
import uvicorn

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Configure isolated test environment before importing app modules
test_db_url = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://postgres:postgres123@localhost:5432/datapilot_test",
)
os.environ["DATABASE_URL"] = test_db_url
os.environ.setdefault("DATAPILOT_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
os.environ.setdefault("AUTH_COOKIE_SECURE", "false")
os.environ.setdefault("AUTH_SECRET_KEY", "e2e-deterministic-test-secret-key-min-32-chars")

from app.api.documents import get_doc_embedding_provider, get_doc_llm_provider
from app.api.investigations import (
    get_combined_embedding_provider,
    get_combined_llm_provider,
    get_orchestration_embedding_provider,
    get_orchestration_llm_provider,
    get_verification_llm_provider,
)
from app.api.nl_sql import get_nl_sql_provider
from app.llm import (
    ClaimSemanticOutput,
    CombinedSynthesisOutput,
    LLMProvider,
    LLMResult,
    LLMUsage,
    QuestionInterpretationOutput,
    QuestionRouteOutput,
    RAGAnswerOutput,
    ResultExplanationOutput,
    SQLGenerationOutput,
)
from app.main import app as fastapi_app
from app.services import dataset as dataset_service
from app.services import document_storage
from app.services.embedding_service import EmbeddingBatchResult, EmbeddingProvider


class _E2EEmbeddingProvider(EmbeddingProvider):
    provider_name = "e2e-stub"
    model_name = "text-embedding-3-small"
    dimensions = 1536

    def embed_texts(self, texts: list[str]) -> EmbeddingBatchResult:
        vecs = [[0.85] + [0.05] * (self.dimensions - 1) for _ in texts]
        return EmbeddingBatchResult(
            vectors=vecs,
            model=self.model_name,
            dimensions=self.dimensions,
            total_tokens=max(1, len(texts) * 8),
        )


class _E2ELLMProvider(LLMProvider):
    provider_name = "e2e-stub"

    def _usage(self) -> LLMUsage:
        return LLMUsage(
            provider="e2e-stub",
            model="gpt-4o-mini",
            input_tokens=10,
            output_tokens=10,
            total_tokens=20,
            latency_ms=1,
        )

    def interpret_question(self, *, question: str, context_summary: str | None = None):
        return LLMResult(
            parsed=QuestionInterpretationOutput(intent="e2e_query", is_answerable=True),
            usage=self._usage(),
        )

    def classify_question_route(self, *, question: str, has_database: bool = False, has_documents: bool = False, **kwargs):
        route = "combined_sql_documents" if (has_database and has_documents) else ("sql_only" if has_database else "document_only")
        return LLMResult(
            parsed=QuestionRouteOutput(
                route=route,
                reason="Deterministic E2E route.",
            ),
            usage=self._usage(),
        )

    def generate_sql(self, *, question: str, context_json: str = "", **kwargs):
        import json as _json
        sql = "SELECT 1 AS ok"
        try:
            ctx = _json.loads(context_json) if context_json else {}
            for tbl in ctx.get("tables", []):
                full_name = tbl.get("full_name", "")
                cols = [c.get("column_name") for c in tbl.get("columns", [])]
                if full_name.startswith("datapilot_data.") and "day" in cols and "revenue" in cols:
                    sql = f"SELECT day, revenue FROM {full_name} ORDER BY day ASC"
                    break
        except Exception:
            pass
        return LLMResult(
            parsed=SQLGenerationOutput(
                status="generated",
                sql=sql,
                parameters=[],
            ),
            usage=self._usage(),
        )

    def explain_results(self, **kwargs):
        return LLMResult(
            parsed=ResultExplanationOutput(
                explanation="Deterministic E2E explanation from retrieved evidence."
            ),
            usage=self._usage(),
        )

    def synthesize_combined_investigation(self, *, question: str, evidence_json: str):
        import json as _json
        cited_chunks = []
        cited_sql = []
        try:
            ev = _json.loads(evidence_json)
            qeid = (ev.get("sql_evidence") or {}).get("query_execution_id")
            if qeid:
                cited_sql.append(str(qeid))
            for d in (ev.get("document_evidence") or [])[:1]:
                if isinstance(d, dict) and d.get("chunk_id"):
                    cited_chunks.append(str(d["chunk_id"]))
        except Exception:
            pass
        return LLMResult(
            parsed=CombinedSynthesisOutput(
                summary="Revenue rose from 100 to 140 across 2026-01-01 to 2026-01-03 while protocol notes cite sensor calibration drift.",
                agreements=["Structured SQL metrics and document evidence both retrieved."],
                contradictions=[],
                possible_explanations=["Sensor calibration drift coincided with the observed period."],
                unsupported_hypotheses=[],
                causation_established=False,
                cited_query_execution_ids=cited_sql,
                cited_chunk_ids=cited_chunks,
                limitations=["Deterministic E2E synthesis."],
                uncertainty="Causal link is not established from observational data.",
            ),
            usage=self._usage(),
        )

    def verify_claim_semantics(self, *, finding_text: str, evidence_json: str, **kwargs):
        return LLMResult(
            parsed=ClaimSemanticOutput(
                verdict="supported",
                explanation="Deterministic E2E semantic verification passed.",
            ),
            usage=self._usage(),
        )

    def answer_from_documents(self, *, question: str, passages_json: str):
        import json

        try:
            passages = json.loads(passages_json)
        except Exception:
            passages = []
        cited = [str(p["chunk_id"]) for p in passages[:1] if isinstance(p, dict) and p.get("chunk_id")]
        return LLMResult(
            parsed=RAGAnswerOutput(
                answer="Deterministic E2E RAG answer grounded in uploaded document evidence.",
                insufficient_evidence=len(cited) == 0,
                cited_chunk_ids=cited,
                limitations=[],
            ),
            usage=self._usage(),
        )


def main() -> None:
    from sqlalchemy import text
    from app.database import engine
    with engine.begin() as conn:
        conn.execute(text("CREATE SCHEMA IF NOT EXISTS datapilot_data"))

    tmp_dir = Path(tempfile.mkdtemp(prefix="datapilot_e2e_docs_"))
    document_storage.DOCUMENT_UPLOAD_DIR = tmp_dir
    dataset_service.UPLOAD_DIR = tmp_dir
    stub_llm = _E2ELLMProvider()
    stub_emb = _E2EEmbeddingProvider()

    fastapi_app.dependency_overrides[get_nl_sql_provider] = lambda: stub_llm
    fastapi_app.dependency_overrides[get_doc_llm_provider] = lambda: stub_llm
    fastapi_app.dependency_overrides[get_doc_embedding_provider] = lambda: stub_emb
    fastapi_app.dependency_overrides[get_combined_llm_provider] = lambda: stub_llm
    fastapi_app.dependency_overrides[get_combined_embedding_provider] = lambda: stub_emb
    fastapi_app.dependency_overrides[get_orchestration_llm_provider] = lambda: stub_llm
    fastapi_app.dependency_overrides[get_orchestration_embedding_provider] = lambda: stub_emb
    fastapi_app.dependency_overrides[get_verification_llm_provider] = lambda: stub_llm

    port = int(os.environ.get("E2E_BACKEND_PORT", "18000"))
    uvicorn.run(fastapi_app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
