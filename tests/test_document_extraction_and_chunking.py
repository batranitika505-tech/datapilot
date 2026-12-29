from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest

import pypdf

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.document_chunking import DocumentChunkingError, chunk_extracted_document
from app.services.document_extraction import (
    DocumentExtractionError,
    ExtractedDocument,
    ExtractedPage,
    extract_document_text,
)


def _create_sample_pdf(path: Path, page_texts: list[str]) -> None:
    """Create a minimal valid multi-page PDF using pypdf + raw PDF content streams."""
    writer = pypdf.PdfWriter()
    for text in page_texts:
        page = writer.add_blank_page(width=612, height=792)
        if text:
            # Add minimal Helvetica Type1 font & text stream
            font_dict = pypdf.generic.DictionaryObject(
                {
                    pypdf.generic.NameObject("/Type"): pypdf.generic.NameObject("/Font"),
                    pypdf.generic.NameObject("/Subtype"): pypdf.generic.NameObject("/Type1"),
                    pypdf.generic.NameObject("/BaseFont"): pypdf.generic.NameObject("/Helvetica"),
                }
            )
            font_ref = writer._add_object(font_dict)
            resources = pypdf.generic.DictionaryObject(
                {
                    pypdf.generic.NameObject("/Font"): pypdf.generic.DictionaryObject(
                        {pypdf.generic.NameObject("/F1"): font_ref}
                    )
                }
            )
            page[pypdf.generic.NameObject("/Resources")] = resources
            safe_text = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            stream_data = f"BT /F1 12 Tf 72 720 Td ({safe_text}) Tj ET".encode("latin-1")
            stream = pypdf.generic.StreamObject()
            stream.set_data(stream_data)
            page[pypdf.generic.NameObject("/Contents")] = writer._add_object(stream)
    with open(path, "wb") as f:
        writer.write(f)


class TestDocumentExtractionAndChunking(unittest.TestCase):
    def test_txt_extraction_unicode_and_no_page_numbers(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "notes.txt"
            p.write_text("First paragraph αβγ.\n\nSecond paragraph ΔΩ.", encoding="utf-8")
            extracted = extract_document_text(p, ".txt")
            self.assertIsNone(extracted.page_count)
            self.assertIn("αβγ", extracted.full_text)

            chunks = chunk_extracted_document(extracted, chunk_size=25, chunk_overlap=5)
            self.assertGreaterEqual(len(chunks), 2)
            for idx, c in enumerate(chunks):
                self.assertEqual(c.chunk_index, idx)
                self.assertIsNone(c.page_start)
                self.assertIsNone(c.page_end)
                self.assertTrue(len(c.content) > 0)

    def test_txt_invalid_utf8_and_empty_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.txt"
            bad.write_bytes(b"\xff\xfe\xfa\xfb")
            with self.assertRaises(DocumentExtractionError) as ctx:
                extract_document_text(bad, ".txt")
            self.assertEqual(ctx.exception.category, "invalid_encoding")

            empty = Path(tmp) / "empty.txt"
            empty.write_text("   \n\n  ", encoding="utf-8")
            with self.assertRaises(DocumentExtractionError) as ctx2:
                extract_document_text(empty, ".txt")
            self.assertEqual(ctx2.exception.category, "no_extractable_text")

    def test_pdf_multipage_extraction_empty_page_and_scanned_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "report.pdf"
            _create_sample_pdf(pdf_path, ["Page one findings.", "", "Page three limitations."])
            extracted = extract_document_text(pdf_path, ".pdf")
            self.assertEqual(extracted.page_count, 3)
            self.assertEqual(len(extracted.warnings), 1)
            self.assertIn("Page 2", extracted.warnings[0])

            chunks = chunk_extracted_document(extracted, chunk_size=30, chunk_overlap=0)
            self.assertEqual(chunks[0].page_start, 1)
            self.assertEqual(chunks[-1].page_end, 3)

            # Scanned / blank PDF rejected
            blank_pdf = Path(tmp) / "scanned.pdf"
            _create_sample_pdf(blank_pdf, ["", ""])
            with self.assertRaises(DocumentExtractionError) as ctx_blank:
                extract_document_text(blank_pdf, ".pdf")
            self.assertEqual(ctx_blank.exception.category, "no_extractable_text")

            # Fake PDF rejected
            fake_pdf = Path(tmp) / "fake.pdf"
            fake_pdf.write_bytes(b"MZ_NOT_A_PDF")
            with self.assertRaises(DocumentExtractionError) as ctx_fake:
                extract_document_text(fake_pdf, ".pdf")
            self.assertEqual(ctx_fake.exception.category, "invalid_pdf")

    def test_chunking_determinism_overlap_and_max_chunks(self):
        doc = ExtractedDocument(
            pages=[ExtractedPage(page_number=1, text="Word " * 200)],
            full_text="Word " * 200,
            page_count=1,
            total_chars=1000,
            library_name="test",
            library_version="1.0",
        )
        c1 = chunk_extracted_document(doc, chunk_size=200, chunk_overlap=40)
        c2 = chunk_extracted_document(doc, chunk_size=200, chunk_overlap=40)
        self.assertEqual(c1, c2)
        self.assertGreater(len(c1), 4)

        with self.assertRaises(DocumentChunkingError) as ctx:
            chunk_extracted_document(doc, chunk_size=200, chunk_overlap=40, max_chunks=2)
        self.assertEqual(ctx.exception.category, "too_many_chunks")


if __name__ == "__main__":
    unittest.main()
