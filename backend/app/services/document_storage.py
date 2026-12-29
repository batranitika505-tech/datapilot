from dataclasses import dataclass
import hashlib
import logging
import os
from pathlib import Path
import tempfile
import uuid

from fastapi import UploadFile

from app.config import settings

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DOCUMENT_UPLOAD_DIR = PROJECT_ROOT / "data" / "documents"
ALLOWED_DOCUMENT_EXTENSIONS = frozenset({".pdf", ".txt"})
_ALLOWED_MIME_BY_EXT = {
    ".pdf": frozenset({"application/pdf", "application/x-pdf", "application/octet-stream", ""}),
    ".txt": frozenset({"text/plain", "application/octet-stream", ""}),
}
_STREAM_CHUNK_BYTES = 64 * 1024


class DocumentStorageError(Exception):
    """Raised on invalid document upload, size limit, or disk storage failure."""

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
        self.message = message


@dataclass(frozen=True)
class StoredDocumentFile:
    document_id: uuid.UUID
    original_filename: str
    storage_key: str
    file_path: Path
    extension: str
    mime_type: str
    file_size_bytes: int
    checksum_sha256: str


def sanitize_document_filename(raw_filename: str | None) -> tuple[str, str]:
    """Validate and normalize an uploaded document filename, returning (filename, ext)."""
    if not raw_filename or not raw_filename.strip():
        raise DocumentStorageError("invalid_filename", "Uploaded filename must not be empty.")
    if "\x00" in raw_filename or "/" in raw_filename or "\\" in raw_filename or ".." in raw_filename:
        # Reject path traversal characters rather than silently accepting malicious names
        base = os.path.basename(raw_filename.strip())
        if raw_filename.strip() != base or ".." in raw_filename:
            raise DocumentStorageError(
                "invalid_filename",
                "Filename contains invalid path characters.",
            )
    cleaned = raw_filename.strip()
    if len(cleaned) > 255:
        raise DocumentStorageError(
            "filename_too_long",
            "Filename exceeds maximum length of 255 characters.",
        )
    ext = Path(cleaned).suffix.lower()
    if ext not in ALLOWED_DOCUMENT_EXTENSIONS:
        raise DocumentStorageError(
            "unsupported_extension",
            "Only .pdf and .txt documents are supported.",
        )
    return cleaned, ext


def stream_document_to_storage(
    upload_file: UploadFile,
    *,
    target_dir: Path | None = None,
    max_bytes: int | None = None,
) -> StoredDocumentFile:
    """
    Validate filename/MIME, stream UploadFile in bounded chunks to a temp file,
    enforce size limits and PDF magic bytes, compute SHA-256 checksum, and
    atomically promote to {document_id}{ext} under target_dir.
    """
    filename, ext = sanitize_document_filename(upload_file.filename)
    declared_mime = (upload_file.content_type or "").split(";")[0].strip().lower()
    if declared_mime not in _ALLOWED_MIME_BY_EXT[ext]:
        raise DocumentStorageError(
            "mime_mismatch",
            f"Declared MIME type '{declared_mime}' does not match '{ext}' document.",
        )

    dest_dir = target_dir if target_dir is not None else DOCUMENT_UPLOAD_DIR
    limit = max_bytes if max_bytes is not None else settings.DOCUMENT_MAX_UPLOAD_SIZE_BYTES
    dest_dir.mkdir(parents=True, exist_ok=True)

    doc_id = uuid.uuid4()
    storage_key = f"{doc_id}{ext}"
    final_path = dest_dir / storage_key

    tmp_fd, tmp_name = tempfile.mkstemp(prefix="doc_upload_", suffix=ext, dir=str(dest_dir))
    tmp_path = Path(tmp_name)
    hasher = hashlib.sha256()
    total_bytes = 0
    first_bytes = bytearray()

    try:
        with os.fdopen(tmp_fd, "wb") as tmp_f:
            while True:
                chunk = upload_file.file.read(_STREAM_CHUNK_BYTES)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > limit:
                    raise DocumentStorageError(
                        "file_too_large",
                        f"Document exceeds maximum allowed size of {limit} bytes.",
                    )
                if len(first_bytes) < 8:
                    first_bytes.extend(chunk[: 8 - len(first_bytes)])
                hasher.update(chunk)
                tmp_f.write(chunk)

        if total_bytes == 0:
            raise DocumentStorageError("empty_file", "Uploaded document is empty.")

        if ext == ".pdf" and bytes(first_bytes[:5]) != b"%PDF-":
            raise DocumentStorageError(
                "invalid_pdf",
                "Uploaded file does not have a valid PDF signature (%PDF-).",
            )

        os.replace(tmp_path, final_path)
    except DocumentStorageError:
        _safe_unlink(tmp_path)
        raise
    except OSError as exc:
        _safe_unlink(tmp_path)
        raise DocumentStorageError("storage_error", "Failed to store uploaded document.") from exc

    canonical_mime = "application/pdf" if ext == ".pdf" else "text/plain"
    return StoredDocumentFile(
        document_id=doc_id,
        original_filename=filename,
        storage_key=storage_key,
        file_path=final_path,
        extension=ext,
        mime_type=canonical_mime,
        file_size_bytes=total_bytes,
        checksum_sha256=hasher.hexdigest(),
    )


def _safe_unlink(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError as exc:
        logger.warning(
            "Failed to remove stored document file '%s': %s",
            path.name,
            type(exc).__name__,
        )


def remove_stored_document(storage_key: str, *, target_dir: Path | None = None) -> None:
    base_dir = target_dir if target_dir is not None else DOCUMENT_UPLOAD_DIR
    candidate = (base_dir / storage_key).resolve()
    if candidate.parent != base_dir.resolve():
        return
    _safe_unlink(candidate)
