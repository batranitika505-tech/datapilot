from dataclasses import dataclass, field
from pathlib import Path

import pypdf
from pypdf.errors import PdfReadError


class DocumentExtractionError(Exception):
    """Raised when a document cannot be decoded or yields no extractable text."""

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
        self.message = message


@dataclass(frozen=True)
class ExtractedPage:
    page_number: int | None
    text: str


@dataclass(frozen=True)
class ExtractedDocument:
    pages: list[ExtractedPage]
    full_text: str
    page_count: int | None
    total_chars: int
    library_name: str
    library_version: str
    warnings: list[str] = field(default_factory=list)


def extract_document_text(file_path: Path, extension: str) -> ExtractedDocument:
    """
    Extract text from a validated .pdf or .txt file on disk.
    Preserves 1-based page numbers for PDFs and uses strict UTF-8 for TXT.
    """
    ext = extension.lower()
    if ext == ".pdf":
        return _extract_pdf(file_path)
    if ext == ".txt":
        return _extract_txt(file_path)
    raise DocumentExtractionError(
        "unsupported_format",
        f"Unsupported document extension '{extension}'. Only .pdf and .txt are supported.",
    )


def _extract_pdf(file_path: Path) -> ExtractedDocument:
    try:
        with open(file_path, "rb") as f:
            header = f.read(5)
        if header != b"%PDF-":
            raise DocumentExtractionError(
                "invalid_pdf",
                "File does not have a valid PDF signature (%PDF-).",
            )
        reader = pypdf.PdfReader(str(file_path), strict=False)
        if reader.is_encrypted:
            raise DocumentExtractionError(
                "encrypted_pdf",
                "Encrypted PDFs are not supported without decryption.",
            )
        total_pages = len(reader.pages)
        pages: list[ExtractedPage] = []
        warnings: list[str] = []
        non_empty_parts: list[str] = []

        for idx, page in enumerate(reader.pages, start=1):
            raw_text = page.extract_text() or ""
            cleaned = raw_text.replace("\x00", "").strip()
            pages.append(ExtractedPage(page_number=idx, text=cleaned))
            if not cleaned:
                warnings.append(f"Page {idx} contained no extractable text.")
            else:
                non_empty_parts.append(cleaned)
    except DocumentExtractionError:
        raise
    except (PdfReadError, OSError, ValueError, Exception) as exc:
        raise DocumentExtractionError(
            "invalid_pdf",
            f"Failed to parse PDF document: {type(exc).__name__}",
        ) from exc

    full_text = "\n\n".join(non_empty_parts)
    if not full_text.strip():
        raise DocumentExtractionError(
            "no_extractable_text",
            "PDF contains no extractable text (it may be scanned or image-only).",
        )

    return ExtractedDocument(
        pages=pages,
        full_text=full_text,
        page_count=total_pages,
        total_chars=len(full_text),
        library_name="pypdf",
        library_version=str(getattr(pypdf, "__version__", "unknown")),
        warnings=warnings,
    )


def _extract_txt(file_path: Path) -> ExtractedDocument:
    try:
        raw_bytes = file_path.read_bytes()
    except OSError as exc:
        raise DocumentExtractionError("storage_read_error", "Failed to read TXT file.") from exc

    try:
        text = raw_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise DocumentExtractionError(
            "invalid_encoding",
            "TXT file must be valid UTF-8 encoded text.",
        ) from exc

    cleaned = text.replace("\x00", "").strip()
    if not cleaned:
        raise DocumentExtractionError(
            "no_extractable_text",
            "TXT file contains no extractable text.",
        )

    return ExtractedDocument(
        pages=[ExtractedPage(page_number=None, text=cleaned)],
        full_text=cleaned,
        page_count=None,
        total_chars=len(cleaned),
        library_name="stdlib_utf8",
        library_version="1.0",
        warnings=[],
    )
