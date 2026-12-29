from dataclasses import dataclass

from app.config import settings
from app.services.document_extraction import ExtractedDocument


class DocumentChunkingError(Exception):
    """Raised when document chunking violates bounds or produces invalid output."""

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
        self.message = message


@dataclass(frozen=True)
class ChunkRecord:
    chunk_index: int
    content: str
    page_start: int | None
    page_end: int | None
    char_start: int
    char_end: int


def _find_split_point(text: str, start: int, target_end: int) -> int:
    if target_end >= len(text):
        return len(text)

    min_split = start + max(1, (target_end - start) // 2)
    window = text[min_split:target_end]
    for sep in ("\n\n", "\n", ". ", " "):
        pos = window.rfind(sep)
        if pos != -1:
            candidate = min_split + pos + len(sep)
            if candidate > start:
                return candidate
    return target_end


def chunk_extracted_document(
    extracted: ExtractedDocument,
    *,
    chunk_size: int | None = None,
    chunk_overlap: int | None = None,
    max_chunks: int | None = None,
) -> list[ChunkRecord]:
    """
    Deterministically split an ExtractedDocument into ordered, overlapping chunks
    while preserving 1-based page_start/page_end spans (None for TXT).
    """
    size = chunk_size if chunk_size is not None else settings.DOCUMENT_CHUNK_SIZE
    overlap = chunk_overlap if chunk_overlap is not None else settings.DOCUMENT_CHUNK_OVERLAP
    limit = max_chunks if max_chunks is not None else settings.DOCUMENT_MAX_CHUNKS

    if size <= 0:
        raise DocumentChunkingError("invalid_chunk_config", "chunk_size must be positive.")
    if overlap < 0 or overlap >= size:
        raise DocumentChunkingError(
            "invalid_chunk_config",
            "chunk_overlap must be >= 0 and strictly less than chunk_size.",
        )

    # Build contiguous buffer with exact per-page char spans
    segments: list[tuple[int, int, int | None]] = []
    parts: list[str] = []
    cursor = 0
    for page in extracted.pages:
        if not page.text:
            continue
        if parts:
            parts.append("\n\n")
            cursor += 2
        seg_start = cursor
        parts.append(page.text)
        cursor += len(page.text)
        segments.append((seg_start, cursor, page.page_number))

    combined = "".join(parts)
    if not combined.strip():
        raise DocumentChunkingError("empty_document", "Document contains no text to chunk.")

    chunks: list[ChunkRecord] = []
    pos = 0
    n = len(combined)
    chunk_idx = 0

    while pos < n:
        if chunk_idx >= limit:
            raise DocumentChunkingError(
                "too_many_chunks",
                f"Document exceeds maximum allowed chunk count ({limit}).",
            )

        raw_end = min(n, pos + size)
        end = _find_split_point(combined, pos, raw_end)
        if end <= pos:
            end = raw_end

        slice_text = combined[pos:end]
        stripped = slice_text.strip()
        if stripped:
            leading_ws = len(slice_text) - len(slice_text.lstrip())
            trailing_ws = len(slice_text) - len(slice_text.rstrip())
            adj_start = pos + leading_ws
            adj_end = end - trailing_ws

            pages_hit = [
                p_num
                for seg_s, seg_e, p_num in segments
                if p_num is not None and seg_e > adj_start and seg_s < adj_end
            ]
            page_start = min(pages_hit) if pages_hit else None
            page_end = max(pages_hit) if pages_hit else None

            chunks.append(
                ChunkRecord(
                    chunk_index=chunk_idx,
                    content=stripped,
                    page_start=page_start,
                    page_end=page_end,
                    char_start=adj_start,
                    char_end=adj_end,
                )
            )
            chunk_idx += 1

        if end >= n:
            break
        next_pos = max(pos + 1, end - overlap)
        pos = next_pos

    if not chunks:
        raise DocumentChunkingError("empty_document", "Document produced zero non-empty chunks.")
    return chunks
