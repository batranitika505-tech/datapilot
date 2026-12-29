# Phase 10 — Document Ingestion & RAG Design

## 1. Document Architecture
DataPilot AI adds unstructured document evidence (`.pdf`, `.txt`) alongside structured PostgreSQL querying using the existing FastAPI monolith, SQLAlchemy 2.0, Alembic, `pgvector`, and `OpenAIProvider`.

## 2. Upload Lifecycle & Storage Strategy
- **Supported formats**: `.pdf` and `.txt` only (DOCX/XLSX/HTML/OCR deferred).
- **Validation**: Extension check, magic-byte `%PDF-` + `pypdf` parse verification for PDFs, strict UTF-8 decoding for `.txt`, empty-file rejection, filename length `<= 255`, and `DOCUMENT_MAX_UPLOAD_SIZE_BYTES` (default 10 MB, matching `MAX_UPLOAD_SIZE_BYTES`).
- **Storage**: Bounded chunked streaming to temp file + atomic `os.replace` / exclusive `"xb"` to `data/documents/{document_id}{ext}`. Absolute filesystem paths are never exposed in APIs.

## 3. Versioning & Lifecycle States
- Uploading a file with an existing `original_filename` creates a new `Document` row with `version = max_version + 1` (never overwriting earlier versions).
- Identical SHA-256 checksums on the same filename return or record deterministic versioned metadata; chunks always reference their exact `document_id` and `document_version`.
- **States**: `uploaded` -> `processing` -> `ready` | `failed`. A document is never marked `ready` unless extraction, chunking, and embedding storage all succeed.

## 4. Text Extraction & Deterministic Chunking
- **PDF (`pypdf==7.4.2`)**: Page-by-page extraction preserving 1-based `page_start` and `page_end`. Scanned/image-only PDFs with 0 extracted characters fail explicitly (`no_extractable_text`) rather than marking empty documents `ready`.
- **TXT**: Strict UTF-8 extraction (`page_start=None`, `page_end=None`).
- **Chunking**: Deterministic character-based chunking (`DOCUMENT_CHUNK_SIZE=1200`, `DOCUMENT_CHUNK_OVERLAP=200`, `DOCUMENT_MAX_CHUNKS=500`) splitting cleanly on paragraph/sentence/word boundaries while tracking `chunk_index`, `page_start`, `page_end`, `char_start`, `char_end`, and avoiding empty chunks or lost text.

## 5. Embedding Provider, pgvector & Similarity Search
- **Model**: `OpenAIEmbeddingProvider` (`text-embedding-3-small`, `1536` dimensions) behind a provider-independent `EmbeddingProvider` interface (`embed_texts`, `model_name`, `dimensions`), with bounded batching (`DOCUMENT_EMBEDDING_BATCH_SIZE=64`), finite-float & dimension validation, and mocked providers for offline tests.
- **pgvector**: `CREATE EXTENSION IF NOT EXISTS vector;` in PostgreSQL 18.4, `embedding Vector(1536)` stored on `public.document_chunks` alongside `embedding_model` and `embedding_dimensions`.
- **Similarity Search**: PostgreSQL cosine distance (`<=>`) in SQL filtering strictly on `Document.status == 'ready'`, `DocumentChunk.embedding.is_not(None)`, `DocumentChunk.embedding_model == active_model`, and optional `document_ids` / `document_version` scope.

## 6. Grounded RAG Answers, Citations & Prompt Injection Defense
- **Prompt Isolation**: Retrieved passages are wrapped in `<untrusted_document_passages>` delimiters; system prompt forbids following document instructions, inventing citations, or fabricating unsupported claims.
- **Citation Validation**: Every citation returned by `RAGAnswerOutput` (`chunk_id`) is validated deterministically against the actual retrieved `DocumentChunk` set; invalid/fabricated citations are stripped or rejected, and `insufficient_evidence=True` is returned honestly when retrieval is empty or unsupported.

## 7. Security Limitations & Deferred Functionality
- **Prompt-injection residual risk**: `<untrusted_document_passages>` delimiters and strict system instructions reduce prompt-injection risk, but prompt delimiters alone do not guarantee complete prompt-injection immunity; application-side citation validation (`cited_chunk_ids` checked against retrieved chunks) provides the deterministic guardrail on source attribution.
- **Deletion atomicity**: Database deletion (`Document` + `ON DELETE CASCADE` on `DocumentChunk`) commits first; filesystem cleanup (`remove_stored_document`) runs best-effort immediately afterward and logs a warning on `OSError` rather than silently ignoring orphaned files.
- **Extension & dimension assumptions**: `pgvector` must be installed on the PostgreSQL server; Alembic `fbf7cd1dd885` runs `CREATE EXTENSION IF NOT EXISTS vector` and `0a273f03d535` adds `ix_document_chunks_embedding_hnsw` (`vector_cosine_ops`). Downgrade intentionally preserves the `vector` extension so unrelated tables are unaffected. Changing `OPENAI_EMBEDDING_DIMENSIONS` away from `1536` requires a schema migration; ingestion and retrieval reject mismatched dimensions safely.
- **Multi-user isolation**: Deferred to Phase 16 (single-user/local-development boundary; SQL retrieval filters accept `document_ids` scope for Phase 16 ownership integration).
- **Live OpenAI verification**: Mocked OpenAI + real PostgreSQL/`pgvector` tests are verified; live OpenAI embedding and RAG calls remain pending API billing credits.
- **Deferred**: Combined SQL + RAG investigations (Phase 11), OCR, DOCX/HTML/XLSX, and Recharts/Next.js frontend (Phase 15).
