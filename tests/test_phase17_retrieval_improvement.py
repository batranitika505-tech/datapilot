from io import BytesIO
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import uuid
from pathlib import Path

from starlette.datastructures import UploadFile as StarletteUploadFile

from app.evaluation.retrieval_benchmark import (
    DeterministicSemanticHashEmbedder,
    RETRIEVAL_CASES,
    RETRIEVAL_CORPUS_DOCS,
    run_retrieval_benchmark,
)
from app.models.auth import User
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.schemas.rag import RAGAskRequest
from app.services import document_ingestion, document_storage, rag_service
from app.services.document_retrieval import _lexical_rerank_bonus, retrieve_relevant_chunks
from app.services.security import hash_password

try:
    from tests.fixtures import DatasetAPITestBase, get_test_database_url
except ImportError:
    from fixtures import DatasetAPITestBase, get_test_database_url


class TestPhase17RetrievalImprovement(unittest.TestCase, DatasetAPITestBase):
    """Regression, security, ground-truth independence, and citation tests for Phase 17 retrieval."""

    @classmethod
    def setUpClass(cls):
        cls.init_test_database()

    @classmethod
    def tearDownClass(cls):
        cls.teardown_test_database()

    def test_corpus_and_benchmark_size_and_embedder_isolation(self):
        self.assertEqual(len(RETRIEVAL_CORPUS_DOCS), 10)
        self.assertEqual(len(RETRIEVAL_CASES), 36)
        self.assertEqual(len({c.case_id for c in RETRIEVAL_CASES}), 36)
        eligible = [c for c in RETRIEVAL_CASES if c.expected_passage_markers]
        no_ans = [c for c in RETRIEVAL_CASES if not c.expected_passage_markers]
        self.assertEqual(len(eligible), 30)
        self.assertEqual(len(no_ans), 6)

        # Embedder depends solely on input text, never on case_id/labels
        emb = DeterministicSemanticHashEmbedder()
        v1 = emb.embed_texts(["What does ERR-508 mean?"]).vectors[0]
        v2 = emb.embed_texts(["What does ERR-508 mean?"]).vectors[0]
        self.assertEqual(v1, v2)

    def test_lexical_rerank_edge_cases(self):
        # Exact code tokens distinguish ERR-504 vs ERR-505, v1.2 vs v1.3, customer_id vs customer_name
        ov_id, _ = _lexical_rerank_bonus("customer_id", "Select customer_id from orders")
        ov_name, _ = _lexical_rerank_bonus("customer_id", "Select customer_name from orders")
        self.assertGreater(ov_id, ov_name)

        _, bonus_504 = _lexical_rerank_bonus("Explain ERR-504", "Error ERR-504 timeout")
        _, bonus_505 = _lexical_rerank_bonus("Explain ERR-504", "Error ERR-505 timeout")
        self.assertGreater(bonus_504, bonus_505)

        ov_v12, _ = _lexical_rerank_bonus("Release v1.2 notes", "Release v1.2 introduces fixes")
        ov_v13, _ = _lexical_rerank_bonus("Release v1.2 notes", "Release v1.3 introduces fixes")
        self.assertGreater(ov_v12, ov_v13)

        ov_ot, _ = _lexical_rerank_bonus("order_total column", "Sum of order_total")
        ov_to, _ = _lexical_rerank_bonus("order_total column", "Sum of total_order")
        self.assertGreater(ov_ot, ov_to)

        # Stopword-only query returns (0.0, 0.0) cleanly
        self.assertEqual(_lexical_rerank_bonus("what is the", "anything here"), (0.0, 0.0))

    def test_improved_hybrid_retrieval_metrics_and_precision_separation(self):
        test_url = get_test_database_url()
        baseline = run_retrieval_benchmark(
            strategy_name="baseline_pure_vector",
            database_url=test_url,
            use_hybrid=False,
            rerank=False,
            min_score=0.0,
        )
        improved = run_retrieval_benchmark(
            strategy_name="hybrid_fts_rerank_0.18",
            database_url=test_url,
            use_hybrid=True,
            rerank=True,
            min_score=0.18,
        )

        # Conventional Precision@K uses fixed K; PAR@K measures returned-result precision
        self.assertEqual(improved.precision_at_3, baseline.precision_at_3)
        self.assertGreater(improved.precision_among_returned_at_3, baseline.precision_among_returned_at_3)
        self.assertGreaterEqual(improved.precision_among_returned_at_3, 0.75)
        self.assertGreaterEqual(improved.recall_at_3, 0.90)
        self.assertGreaterEqual(improved.mrr, 0.85)
        self.assertEqual(improved.no_answer_rejection_rate, 100.0)
        self.assertEqual(baseline.no_answer_rejection_rate, 0.0)

    def test_hybrid_security_filters_ownership_scope_version_model_and_insufficient_evidence(self):
        tmp_dir = Path(tempfile.mkdtemp(prefix="dp_p17_sec_"))
        embedder = DeterministicSemanticHashEmbedder()
        user_a = uuid.uuid4()
        user_b = uuid.uuid4()

        with patch.object(document_storage, "DOCUMENT_UPLOAD_DIR", tmp_dir), patch(
            "app.services.document_ingestion.DOCUMENT_UPLOAD_DIR", tmp_dir
        ), self.TestingSessionLocal() as db:
            db.add_all([
                User(
                    id=user_a,
                    email=f"sec_a_{user_a.hex[:6]}@datapilot.local",
                    password_hash=hash_password("SecPass1234!"),
                    display_name="Sec User A",
                    role="analyst",
                    is_active=True,
                ),
                User(
                    id=user_b,
                    email=f"sec_b_{user_b.hex[:6]}@datapilot.local",
                    password_hash=hash_password("SecPass1234!"),
                    display_name="Sec User B",
                    role="analyst",
                    is_active=True,
                ),
            ])
            db.commit()

            doc_a_v1 = document_ingestion.upload_and_ingest_document(
                db,
                upload_file=StarletteUploadFile(
                    filename="secret_protocol.txt",
                    file=BytesIO(b"Error ERR-508 optical alignment drift v1."),
                ),
                embedding_provider=embedder,
                storage_dir=tmp_dir,
                owner_id=user_a,
            )
            doc_a_v2 = document_ingestion.upload_and_ingest_document(
                db,
                upload_file=StarletteUploadFile(
                    filename="secret_protocol.txt",
                    file=BytesIO(b"Error ERR-508 optical alignment drift v2."),
                ),
                embedding_provider=embedder,
                storage_dir=tmp_dir,
                owner_id=user_a,
            )
            doc_other = document_ingestion.upload_and_ingest_document(
                db,
                upload_file=StarletteUploadFile(
                    filename="other_protocol.txt",
                    file=BytesIO(b"Error ERR-508 other document."),
                ),
                embedding_provider=embedder,
                storage_dir=tmp_dir,
                owner_id=user_a,
            )

            # 1. Cross-user isolation: User B gets [] even with exact FTS/code match
            b_hits, _ = retrieve_relevant_chunks(
                db,
                question="Error ERR-508 optical alignment drift",
                embedding_provider=embedder,
                owner_id=user_b,
            )
            self.assertEqual(b_hits, [])

            # 2. Explicit document_ids scope cannot leak doc_other
            scoped_hits, _ = retrieve_relevant_chunks(
                db,
                question="Error ERR-508",
                embedding_provider=embedder,
                document_ids=[doc_a_v2.id],
                owner_id=user_a,
            )
            self.assertTrue(all(h.document_id == doc_a_v2.id for h in scoped_hits))

            # 3. Document version filter excludes v1 when version=2
            ver_hits, _ = retrieve_relevant_chunks(
                db,
                question="Error ERR-508",
                embedding_provider=embedder,
                document_version=2,
                owner_id=user_a,
            )
            self.assertTrue(all(h.document_version == 2 for h in ver_hits))

            # 4. Empty document_ids=[] returns []
            empty_hits, _ = retrieve_relevant_chunks(
                db,
                question="Error ERR-508",
                embedding_provider=embedder,
                document_ids=[],
                owner_id=user_a,
            )
            self.assertEqual(empty_hits, [])

            # 5. Incompatible embedding_model excluded
            db.query(DocumentChunk).filter(DocumentChunk.document_id == doc_other.id).update(
                {"embedding_model": "incompatible-model-v0"}
            )
            db.commit()
            compat_hits, _ = retrieve_relevant_chunks(
                db,
                question="Error ERR-508",
                embedding_provider=embedder,
                document_ids=[doc_other.id],
                owner_id=user_a,
            )
            self.assertEqual(compat_hits, [])

            # 6. Stopword-only / no-evidence RAG query returns insufficient_evidence without calling LLM
            mock_llm = MagicMock()
            rag_res = rag_service.ask_documents(
                db,
                request=RAGAskRequest(question="quantum qubit cryogenic router", document_ids=[doc_a_v2.id]),
                embedding_provider=embedder,
                llm_provider=mock_llm,
                owner_id=user_a,
            )
            self.assertEqual(rag_res.status, "insufficient_evidence")
            self.assertTrue(rag_res.insufficient_evidence)
            self.assertEqual(rag_res.citations, [])
            mock_llm.answer_from_documents.assert_not_called()

            # Cleanup
            db.query(DocumentChunk).filter(
                DocumentChunk.document_id.in_([doc_a_v1.id, doc_a_v2.id, doc_other.id])
            ).delete(synchronize_session=False)
            db.query(Document).filter(Document.owner_id.in_([user_a, user_b])).delete(
                synchronize_session=False
            )
            db.query(User).filter(User.id.in_([user_a, user_b])).delete(synchronize_session=False)
            db.commit()

    def test_expanded_deterministic_retrieval_versions_conflicts_and_pool_boundaries(self):
        tmp_dir = Path(tempfile.mkdtemp(prefix="p17_ret_expanded_"))
        embedder = DeterministicSemanticHashEmbedder()
        user_a = uuid.uuid4()
        user_b = uuid.uuid4()

        with patch.object(document_storage, "DOCUMENT_UPLOAD_DIR", tmp_dir), patch(
            "app.services.document_ingestion.DOCUMENT_UPLOAD_DIR", tmp_dir
        ), self.TestingSessionLocal() as db:
            db.add_all([
                User(
                    id=user_a,
                    email=f"exp_a_{user_a.hex[:6]}@datapilot.local",
                    password_hash=hash_password("SecPass1234!"),
                    display_name="Exp User A",
                    role="analyst",
                    is_active=True,
                ),
                User(
                    id=user_b,
                    email=f"exp_b_{user_b.hex[:6]}@datapilot.local",
                    password_hash=hash_password("SecPass1234!"),
                    display_name="Exp User B",
                    role="analyst",
                    is_active=True,
                ),
            ])
            db.commit()

            # Version conflict: v1 says 15C threshold, v2 updates to 22C threshold
            v1_doc = document_ingestion.upload_and_ingest_document(
                db,
                upload_file=StarletteUploadFile(
                    filename="thermal_sop.txt",
                    file=BytesIO(b"SOP-44 thermal cutoff threshold is 15C for chamber alpha."),
                ),
                embedding_provider=embedder,
                storage_dir=tmp_dir,
                owner_id=user_a,
            )
            v2_doc = document_ingestion.upload_and_ingest_document(
                db,
                upload_file=StarletteUploadFile(
                    filename="thermal_sop.txt",
                    file=BytesIO(b"SOP-44 thermal cutoff threshold is updated to 22C for chamber alpha."),
                ),
                embedding_provider=embedder,
                storage_dir=tmp_dir,
                owner_id=user_a,
            )
            # Conflicting technical vs non-technical docs & candidate-pool distractors
            tech_exact = document_ingestion.upload_and_ingest_document(
                db,
                upload_file=StarletteUploadFile(
                    filename="err912_spec.txt",
                    file=BytesIO(b"Technical fault ERR-912 indicates vacuum valve hysteresis on manifold C."),
                ),
                embedding_provider=embedder,
                storage_dir=tmp_dir,
                owner_id=user_a,
            )
            tech_near = document_ingestion.upload_and_ingest_document(
                db,
                upload_file=StarletteUploadFile(
                    filename="err913_spec.txt",
                    file=BytesIO(b"Technical fault ERR-913 indicates pressure gauge drift on manifold C."),
                ),
                embedding_provider=embedder,
                storage_dir=tmp_dir,
                owner_id=user_a,
            )
            nontech = document_ingestion.upload_and_ingest_document(
                db,
                upload_file=StarletteUploadFile(
                    filename="overview_brochure.txt",
                    file=BytesIO(b"Our laboratory manifolds deliver reliable quarterly throughput and quality."),
                ),
                embedding_provider=embedder,
                storage_dir=tmp_dir,
                owner_id=user_a,
            )
            other_owner_doc = document_ingestion.upload_and_ingest_document(
                db,
                upload_file=StarletteUploadFile(
                    filename="err912_private.txt",
                    file=BytesIO(b"Technical fault ERR-912 private remediation for user B only."),
                ),
                embedding_provider=embedder,
                storage_dir=tmp_dir,
                owner_id=user_b,
            )

            # 1. Versioned retrieval: explicit v2 returns updated 22C passage, never 15C
            v2_hits, _ = retrieve_relevant_chunks(
                db,
                question="What is the SOP-44 thermal cutoff threshold?",
                embedding_provider=embedder,
                document_version=2,
                owner_id=user_a,
            )
            self.assertEqual(len(v2_hits), 1)
            self.assertEqual(v2_hits[0].document_id, v2_doc.id)
            self.assertIn("22C", v2_hits[0].content)

            # 2. Exact technical token disambiguation (ERR-912 ranked #1 over ERR-913 & non-tech)
            err_hits, _ = retrieve_relevant_chunks(
                db,
                question="What causes technical fault ERR-912 on manifold C?",
                embedding_provider=embedder,
                top_k=2,
                owner_id=user_a,
            )
            self.assertLessEqual(len(err_hits), 2)
            self.assertGreaterEqual(len(err_hits), 1)
            self.assertEqual(err_hits[0].document_id, tech_exact.id)
            self.assertIn("ERR-912", err_hits[0].content)
            # Owner isolation: user B's ERR-912 doc must never appear in user A's hits
            self.assertTrue(all(h.document_id != other_owner_doc.id for h in err_hits))

            # Cleanup
            created_ids = [
                v1_doc.id,
                v2_doc.id,
                tech_exact.id,
                tech_near.id,
                nontech.id,
                other_owner_doc.id,
            ]
            db.query(DocumentChunk).filter(
                DocumentChunk.document_id.in_(created_ids)
            ).delete(synchronize_session=False)
            db.query(Document).filter(Document.owner_id.in_([user_a, user_b])).delete(
                synchronize_session=False
            )
            db.query(User).filter(User.id.in_([user_a, user_b])).delete(synchronize_session=False)
            db.commit()


if __name__ == "__main__":
    unittest.main()
