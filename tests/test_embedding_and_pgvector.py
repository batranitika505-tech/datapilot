from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
import uuid

from google.genai import errors as genai_errors
import httpx2
from sqlalchemy import text

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.services.document_retrieval import retrieve_relevant_chunks
from app.services.embedding_service import (
    EmbeddingBatchResult,
    EmbeddingProvider,
    EmbeddingProviderError,
    GeminiEmbeddingProvider,
    validate_embedding_vectors,
)

try:
    from tests.fixtures import DatasetAPITestBase
except ImportError:
    from fixtures import DatasetAPITestBase


def _unit_vec(index: int, dims: int = 1536) -> list[float]:
    v = [0.0] * dims
    v[index] = 1.0
    return v


class _DeterministicEmbedder(EmbeddingProvider):
    provider_name = "deterministic-test"
    model_name = "gemini-embedding-2"
    dimensions = 1536

    def __init__(self, target_index: int = 0):
        self._target_index = target_index

    def embed_texts(self, texts: list[str]) -> EmbeddingBatchResult:
        return EmbeddingBatchResult(
            vectors=[_unit_vec(self._target_index, self.dimensions) for _ in texts],
            model=self.model_name,
            dimensions=self.dimensions,
            total_tokens=len(texts) * 5,
        )


class TestEmbeddingProviderUnit(unittest.TestCase):
    def test_vector_validation_rejects_mismatch_and_non_finite(self):
        with self.assertRaises(EmbeddingProviderError) as ctx_cnt:
            validate_embedding_vectors([[0.1, 0.2]], expected_count=2, expected_dimensions=2)
        self.assertEqual(ctx_cnt.exception.category, "embedding_count_mismatch")

        with self.assertRaises(EmbeddingProviderError) as ctx_dim:
            validate_embedding_vectors([[0.1]], expected_count=1, expected_dimensions=2)
        self.assertEqual(ctx_dim.exception.category, "embedding_dimension_mismatch")

        with self.assertRaises(EmbeddingProviderError) as ctx_nan:
            validate_embedding_vectors([[0.1, float("nan")]], expected_count=1, expected_dimensions=2)
        self.assertEqual(ctx_nan.exception.category, "invalid_embedding_vector")

    @patch("app.services.embedding_service.time.sleep", return_value=None)
    def test_gemini_embedding_batching_task_types_retries_and_billing_error(self, _mock_sleep):
        client = MagicMock()
        client.models.embed_content.side_effect = [
            SimpleNamespace(
                embeddings=[SimpleNamespace(values=[0.1, 0.2]), SimpleNamespace(values=[0.3, 0.4])],
                metadata=SimpleNamespace(billable_character_count=10),
            ),
            SimpleNamespace(
                embeddings=[SimpleNamespace(values=[0.5, 0.6])],
                metadata=SimpleNamespace(billable_character_count=5),
            ),
            SimpleNamespace(
                embeddings=[SimpleNamespace(values=[0.7, 0.8])],
                metadata=SimpleNamespace(billable_character_count=4),
            ),
        ]
        provider = GeminiEmbeddingProvider(
            api_key="gm-test",
            model="gemini-embedding-2",
            dimensions=2,
            batch_size=2,
            max_retries=1,
            client=client,
        )
        res = provider.embed_texts(["a", "b", "c"])
        self.assertEqual(len(res.vectors), 3)
        self.assertEqual(res.total_tokens, 15)
        self.assertEqual(client.models.embed_content.call_count, 2)
        self.assertEqual(
            client.models.embed_content.call_args_list[0].kwargs["config"].task_type,
            "RETRIEVAL_DOCUMENT",
        )

        # Query embedding uses RETRIEVAL_QUERY task formatting
        qres = provider.embed_query("find metric")
        self.assertEqual(len(qres.vectors), 1)
        self.assertEqual(
            client.models.embed_content.call_args_list[2].kwargs["config"].task_type,
            "RETRIEVAL_QUERY",
        )

        # Billing quota error is not retried
        client.models.embed_content.reset_mock()
        client.models.embed_content.side_effect = genai_errors.APIError(
            429,
            {"error": {"code": 429, "message": "Quota exceeded for billing plan"}},
        )
        with self.assertRaises(EmbeddingProviderError) as ctx:
            provider.embed_texts(["a"])
        self.assertEqual(ctx.exception.category, "billing_quota_exceeded")
        self.assertEqual(client.models.embed_content.call_count, 1)

        # Timeout is retried
        client.models.embed_content.reset_mock()
        client.models.embed_content.side_effect = httpx2.TimeoutException("timed out")
        with self.assertRaises(EmbeddingProviderError) as ctx2:
            provider.embed_texts(["a"])
        self.assertEqual(ctx2.exception.category, "timeout")
        self.assertEqual(client.models.embed_content.call_count, 2)


class TestPgVectorRetrievalIntegration(unittest.TestCase, DatasetAPITestBase):
    @classmethod
    def setUpClass(cls):
        cls.init_test_database()

    @classmethod
    def tearDownClass(cls):
        cls.teardown_test_database()

    def setUp(self):
        with self.TestingSessionLocal() as db:
            db.execute(text("DELETE FROM document_chunks"))
            db.execute(text("DELETE FROM documents"))
            db.commit()

    def test_pgvector_cosine_ranking_scoping_and_failed_doc_exclusion(self):
        with self.TestingSessionLocal() as db:
            ready_doc_1 = Document(
                id=uuid.uuid4(),
                original_filename="alpha.txt",
                storage_key=f"{uuid.uuid4()}.txt",
                mime_type="text/plain",
                file_extension=".txt",
                file_size_bytes=100,
                checksum_sha256="a" * 64,
                version=1,
                status="ready",
                extraction_status="completed",
                embedding_status="completed",
                chunk_count=2,
                embedding_model="gemini-embedding-2",
                embedding_dimensions=1536,
            )
            ready_doc_2 = Document(
                id=uuid.uuid4(),
                original_filename="beta.txt",
                storage_key=f"{uuid.uuid4()}.txt",
                mime_type="text/plain",
                file_extension=".txt",
                file_size_bytes=100,
                checksum_sha256="b" * 64,
                version=1,
                status="ready",
                extraction_status="completed",
                embedding_status="completed",
                chunk_count=1,
                embedding_model="gemini-embedding-2",
                embedding_dimensions=1536,
            )
            failed_doc = Document(
                id=uuid.uuid4(),
                original_filename="failed.txt",
                storage_key=f"{uuid.uuid4()}.txt",
                mime_type="text/plain",
                file_extension=".txt",
                file_size_bytes=100,
                checksum_sha256="c" * 64,
                version=1,
                status="failed",
                extraction_status="completed",
                embedding_status="failed",
                chunk_count=1,
                embedding_model="gemini-embedding-2",
                embedding_dimensions=1536,
            )
            db.add_all([ready_doc_1, ready_doc_2, failed_doc])
            db.commit()

            # Exact match on dim 0 in alpha, orthogonal on dim 1 in alpha, exact match in beta & failed
            db.add_all(
                [
                    DocumentChunk(
                        document_id=ready_doc_1.id,
                        document_version=1,
                        chunk_index=0,
                        char_start=0,
                        char_end=20,
                        content="Exact match alpha.",
                        embedding_model="gemini-embedding-2",
                        embedding_dimensions=1536,
                        embedding=_unit_vec(0),
                    ),
                    DocumentChunk(
                        document_id=ready_doc_1.id,
                        document_version=1,
                        chunk_index=1,
                        char_start=20,
                        char_end=40,
                        content="Unrelated alpha.",
                        embedding_model="gemini-embedding-2",
                        embedding_dimensions=1536,
                        embedding=_unit_vec(1),
                    ),
                    DocumentChunk(
                        document_id=ready_doc_2.id,
                        document_version=1,
                        chunk_index=0,
                        char_start=0,
                        char_end=20,
                        content="Exact match beta.",
                        embedding_model="gemini-embedding-2",
                        embedding_dimensions=1536,
                        embedding=_unit_vec(0),
                    ),
                    DocumentChunk(
                        document_id=failed_doc.id,
                        document_version=1,
                        chunk_index=0,
                        char_start=0,
                        char_end=20,
                        content="Must not leak from failed doc.",
                        embedding_model="gemini-embedding-2",
                        embedding_dimensions=1536,
                        embedding=_unit_vec(0),
                    ),
                ]
            )
            db.commit()

            # Unscoped search excludes failed_doc and ranks dim 0 (sim=1.0) above dim 1 (sim=0.0)
            hits, _ = retrieve_relevant_chunks(
                db,
                question="query",
                embedding_provider=_DeterministicEmbedder(target_index=0),
                top_k=5,
                use_hybrid=False,
                rerank=False,
                min_score=0.0,
            )
            self.assertEqual(len(hits), 3)
            self.assertTrue(all(h.document_id != failed_doc.id for h in hits))
            self.assertEqual(hits[0].similarity_score, 1.0)
            self.assertEqual(hits[-1].similarity_score, 0.0)

            # Scoped search to ready_doc_1 only
            scoped_hits, _ = retrieve_relevant_chunks(
                db,
                question="query",
                embedding_provider=_DeterministicEmbedder(target_index=0),
                document_ids=[ready_doc_1.id],
                top_k=5,
                use_hybrid=False,
                rerank=False,
                min_score=0.0,
            )
            self.assertEqual(len(scoped_hits), 2)
            self.assertTrue(all(h.document_id == ready_doc_1.id for h in scoped_hits))

            # Empty document_ids list must return [] rather than broadening to all documents
            empty_hits, _ = retrieve_relevant_chunks(
                db,
                question="query",
                embedding_provider=_DeterministicEmbedder(target_index=0),
                document_ids=[],
                top_k=5,
            )
            self.assertEqual(empty_hits, [])

            # Query embedding dimension mismatch is rejected safely
            class _BadDimEmbedder(EmbeddingProvider):
                provider_name = "bad-dim"
                model_name = "gemini-embedding-2"
                dimensions = 512

                def embed_texts(self, texts: list[str]) -> EmbeddingBatchResult:
                    return EmbeddingBatchResult(vectors=[[0.1] * 512 for _ in texts], model=self.model_name, dimensions=512)

            with self.assertRaises(EmbeddingProviderError) as dim_err:
                retrieve_relevant_chunks(db, question="query", embedding_provider=_BadDimEmbedder())
            self.assertEqual(dim_err.exception.category, "embedding_dimension_mismatch")

            # NaN query vector is rejected safely even if provider claims 1536 dims
            class _NaNEmbedder(EmbeddingProvider):
                provider_name = "nan-embedder"
                model_name = "gemini-embedding-2"
                dimensions = 1536

                def embed_texts(self, texts: list[str]) -> EmbeddingBatchResult:
                    vec = _unit_vec(0)
                    vec[10] = float("nan")
                    return EmbeddingBatchResult(vectors=[vec for _ in texts], model=self.model_name, dimensions=1536)

            with self.assertRaises(EmbeddingProviderError) as nan_err:
                retrieve_relevant_chunks(db, question="query", embedding_provider=_NaNEmbedder())
            self.assertEqual(nan_err.exception.category, "invalid_embedding_vector")


if __name__ == "__main__":
    unittest.main()
