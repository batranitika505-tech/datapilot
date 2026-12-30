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
    LLMProvider,
    LLMResult,
    LLMUsage,
    QuestionInterpretationOutput,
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

    def generate_sql(self, **kwargs):
        return LLMResult(
            parsed=SQLGenerationOutput(
                status="generated",
                sql="SELECT 1 AS ok",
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
