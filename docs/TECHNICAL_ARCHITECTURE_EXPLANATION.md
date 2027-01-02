# DataPilot AI — Technical Architecture Explanation

## 1. Core Architectural Choices
- **FastAPI Modular Monolith (`backend/app`):** Chosen over microservices so schema discovery, SQL validation, RAG retrieval, statistical analysis, and evidence verification share strong PostgreSQL transactional boundaries without distributed-transaction overhead.
- **PostgreSQL 18 + `pgvector` (`0.8.1`):** Single source of truth for application metadata, `datapilot_data` managed CSV tables, HNSW vector embeddings (`Vector(1536)`), and PostgreSQL full-text search (`to_tsvector` / `plainto_tsquery`). Eliminates separate vector-DB sync drift.
- **Restricted SQL Execution (`pglast` + `datapilot_query_reader`):** LLM-generated SQL is AST-parsed via `pglast` (read-only `SELECT`/`WITH` only, schema/table allowlisted, parameterized) and executed through `datapilot_query_reader` (`SELECT`-only on `datapilot_data`, `SET LOCAL statement_timeout`, bounded rows/bytes).
- **Controlled Python Analysis (9 Approved Tools):** Statistical tests (`scipy`, `scikit-learn`) run only through typed, parameter-validated service tools—never `eval()` or LLM-generated Python.
- **Google Gemini Integration (`google-genai==3.12.0`):** `GeminiProvider` handles structured question understanding, SQL generation, RAG synthesis, and advisory claim semantics; `GeminiEmbeddingProvider` generates 1536-dimensional `RETRIEVAL_DOCUMENT` / `RETRIEVAL_QUERY` vectors.
- **Phase 12 Orchestration & Lease Protection:** `Investigation` and `InvestigationStep` persist checkpoints in PostgreSQL. `_claim_investigation_lease`, `_renew_or_verify_lease`, atomic conditional finalization `UPDATE`, and `recover_stale_running_investigations` (`SKIP LOCKED`) prevent concurrent corruption and stale-worker overwrites.
- **Phase 14 Evidence & Verification Engine:** Separates `Finding`, `EvidenceRecord`, and `VerificationRun`. Deterministic checks verify SQL values, document citations, chart alignment, and statistical runs before explanation.
- **Redis Sliding-Window Rate Limiting:** Atomic Lua script in `rate_limit.py` enforces distributed rate limits across Uvicorn workers and fails closed (`503`) in production when Redis is unavailable.
- **n8n Automation (`n8n/workflows/`):** Handles scheduled metric checks, document webhooks, and sanitized failure notifications using scoped `dp_auto_...` tokens and idempotency keys.

## 2. Trade-Offs & Remaining Limitations
- **Local Document Storage (`DOCUMENT_UPLOAD_DIR`):** Simple and atomic on a single host (`os.replace`), but requires a shared POSIX volume or S3 adapter before multi-host horizontal scaling.
- **Synchronous Request Execution:** Keeps orchestration deterministic and easy to debug; long-running investigations rely on TTL leases and checkpointed `/resume`.
