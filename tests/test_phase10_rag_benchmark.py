from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import pypdf
from sqlalchemy import text

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.documents import get_doc_embedding_provider
from app.main import app as fastapi_app
from app.services import document_storage
from app.services.document_retrieval import retrieve_relevant_chunks
from app.services.embedding_service import EmbeddingBatchResult, EmbeddingProvider

try:
    from tests.fixtures import DatasetAPITestBase
except ImportError:
    from fixtures import DatasetAPITestBase


def _make_pdf_bytes(pages: list[str]) -> bytes:
    writer = pypdf.PdfWriter()
    for txt in pages:
        page = writer.add_blank_page(width=612, height=792)
        font_dict = pypdf.generic.DictionaryObject(
            {
                pypdf.generic.NameObject("/Type"): pypdf.generic.NameObject("/Font"),
                pypdf.generic.NameObject("/Subtype"): pypdf.generic.NameObject("/Type1"),
                pypdf.generic.NameObject("/BaseFont"): pypdf.generic.NameObject("/Helvetica"),
            }
        )
        font_ref = writer._add_object(font_dict)
        page[pypdf.generic.NameObject("/Resources")] = pypdf.generic.DictionaryObject(
            {
                pypdf.generic.NameObject("/Font"): pypdf.generic.DictionaryObject(
                    {pypdf.generic.NameObject("/F1"): font_ref}
                )
            }
        )
        safe = txt.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = pypdf.generic.StreamObject()
        stream.set_data(f"BT /F1 12 Tf 72 720 Td ({safe}) Tj ET".encode("latin-1"))
        page[pypdf.generic.NameObject("/Contents")] = writer._add_object(stream)
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


class _SemanticTopicEmbedder(EmbeddingProvider):
    """Deterministic topic-space embedder for offline retrieval evaluation."""

    provider_name = "eval-topic-embedder"
    model_name = "text-embedding-3-small"
    dimensions = 1536

    _TOPICS = [
        ("methodology", "sterile", "filtration", "spectrometry"),
        ("limitation", "sample size", "sensor drift", "limitations"),
        ("september", "decline", "temperature spike", "page 3"),
        ("contamination", "reagent", "pipette", "procedure"),
        ("calibration", "baseline", "drift"),
    ]

    def embed_texts(self, texts: list[str]) -> EmbeddingBatchResult:
        vectors: list[list[float]] = []
        for text in texts:
            tl = text.lower()
            v = [0.0] * self.dimensions
            for idx, keywords in enumerate(self._TOPICS):
                score = sum(1.0 for kw in keywords if kw in tl)
                v[idx] = score
            if sum(v) == 0.0:
                v[99] = 1.0
            vectors.append(v)
        return EmbeddingBatchResult(
            vectors=vectors,
            model=self.model_name,
            dimensions=self.dimensions,
            total_tokens=len(texts) * 5,
        )


class TestPhase10RetrievalBenchmark(unittest.TestCase, DatasetAPITestBase):
    @classmethod
    def setUpClass(cls):
        cls.init_test_database()

    @classmethod
    def tearDownClass(cls):
        cls.teardown_test_database()

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.doc_dir = Path(self.tmp_dir.name)
        self.p1 = patch.object(document_storage, "DOCUMENT_UPLOAD_DIR", self.doc_dir)
        self.p2 = patch("app.services.document_ingestion.DOCUMENT_UPLOAD_DIR", self.doc_dir)
        self.p1.start()
        self.p2.start()

        with self.TestingSessionLocal() as db:
            db.execute(text("DELETE FROM document_chunks"))
            db.execute(text("DELETE FROM documents"))
            db.commit()

        self.embedder = _SemanticTopicEmbedder()
        fastapi_app.dependency_overrides[get_doc_embedding_provider] = lambda: self.embedder

    def tearDown(self):
        fastapi_app.dependency_overrides.pop(get_doc_embedding_provider, None)
        self.p1.stop()
        self.p2.stop()
        self.tmp_dir.cleanup()

    def test_7_question_retrieval_benchmark(self):
        pdf_a = _make_pdf_bytes(
            [
                "Methodology uses sterile filtration and mass spectrometry.",
                "Limitations include small sample size and sensor drift.",
                "The September decline followed a cooling temperature spike.",
                "Contamination procedure requires replacing the reagent pipette.",
            ]
        )
        txt_b = b"Secondary log: reagent contamination procedure was also noted in Lab B."

        r_a = self.client.post(
            "/api/documents",
            files={"file": ("novalab_report.pdf", pdf_a, "application/pdf")},
        )
        r_b = self.client.post(
            "/api/documents",
            files={"file": ("lab_b_notes.txt", txt_b, "text/plain")},
        )
        self.assertEqual(r_a.status_code, 201)
        self.assertEqual(r_b.status_code, 201)
        doc_a_id = r_a.json()["id"]

        cases = [
            ("Which methodology does the document describe?", "novalab_report.pdf", "sterile filtration", None),
            ("What limitations does the report mention?", "novalab_report.pdf", "sensor drift", None),
            ("What caused the September decline?", "novalab_report.pdf", "temperature spike", None),
            ("Explain the contamination procedure.", "novalab_report.pdf", "reagent pipette", None),
            ("What calibration baseline drift occurred?", "novalab_report.pdf", "sensor drift", None),
            ("How is contamination handled in novalab_report?", "novalab_report.pdf", "reagent pipette", [doc_a_id]),
        ]

        hits_at_3 = 0
        rr_sum = 0.0
        with self.TestingSessionLocal() as db:
            for question, expected_file, expected_phrase, scope_ids in cases:
                import uuid as _uuid
                parsed_scope = [_uuid.UUID(s) for s in scope_ids] if scope_ids else None
                retrieved, _ = retrieve_relevant_chunks(
                    db,
                    question=question,
                    embedding_provider=self.embedder,
                    document_ids=parsed_scope,
                    top_k=3,
                    min_score=0.0,
                )
                self.assertGreater(len(retrieved), 0)
                if scope_ids:
                    self.assertTrue(all(str(r.document_id) == doc_a_id for r in retrieved))

                rank = next(
                    (
                        idx
                        for idx, r in enumerate(retrieved, start=1)
                        if r.filename == expected_file and expected_phrase in r.content.lower()
                    ),
                    None,
                )
                if rank is not None:
                    hits_at_3 += 1
                    rr_sum += 1.0 / rank

            # Question 7: No supporting evidence -> low similarity (< 0.2)
            unans, _ = retrieve_relevant_chunks(
                db,
                question="What is the lunar orbital velocity?",
                embedding_provider=self.embedder,
                top_k=3,
            )
            self.assertTrue(all(r.similarity_score < 0.2 for r in unans))

        recall_at_3 = hits_at_3 / len(cases)
        mrr = rr_sum / len(cases)
        self.assertGreaterEqual(recall_at_3, 0.8)
        self.assertGreaterEqual(mrr, 0.5)


if __name__ == "__main__":
    unittest.main()
