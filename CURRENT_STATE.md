# DataPilot AI — Current State

**Last Updated:** 2027-01-02 (Final Release Acceptance & Gap Closure)
**Current Branch:** `main`
**Latest Verified Commit:** `ee3d850` (with Stage 1–3I uncommitted improvements; nothing committed or pushed)
**Uncommitted Changes:** Gemini provider migration, Alembic `9c4f2a1d8b3e`, Stage 3B–3I reliability/UI/evaluation/lease-recovery/staging updates (`backups/` and `datapilot_phase18_clean.zip` preserved untracked; nothing pushed to GitHub)
**Current Phase / Milestone:** Phases 1–18 Implemented; Stage 3I Offline Audit & Hardening Complete; Live Gemini Benchmarks Blocked by Exhausted API Quota

### Latest System Health & Stage 3I Audit (2027-01-01 @ `ee3d850` + Stage 3I)
- **Environment & Infra:** Python `3.13.18`, Node `v24.19.0`, npm `11.17.0`, PostgreSQL `18.4` (`pgvector 0.8.1`), Docker `datapilot-redis` (`redis:7.4.2-alpine`, healthy), `datapilot-n8n` (`n8nio/n8n:1.88.0`, healthy, `3` exact canonical workflows, `0` active).
- **Alembic & API:** `datapilot` and `datapilot_test` both at `9c4f2a1d8b3e` (`head`, widening `natural_language_queries.intent` to `TEXT`); `docker compose -f docker-compose.staging.yml config --quiet` clean.
- **Gemini & Benchmark Status:** Active provider migrated to Google Gemini (`google-genai==3.12.0`, `gemini-3.5-flash-lite` + `gemini-embedding-2` 1536d). Historical live NovaLab baseline `eval_03688d9f1028` achieved `28/30 (93.33%)`. Current local `GEMINI_API_KEY` probe returns `billing_quota_exceeded`; 3x 30-case live benchmarks and 10x `comb_01`/`filt_03` live stability runs remain blocked pending billed quota. Quota/rate-limit errors are now classified as `evaluable=False` (`unevaluable_cases`) so they are not counted as model-quality failures.
- **Phase 12 & Cloud Staging:** Lease/heartbeat self-fencing on expiration, `cancelled` resume fencing, and `recover_stale_running_investigations` (`SKIP LOCKED`) are implemented and tested; local staging artifacts (`backend/Dockerfile`, `frontend/Dockerfile`, `docker-compose.staging.yml`, [PRODUCTION_DEPLOYMENT_AND_OPERATIONS.md](docs/PRODUCTION_DEPLOYMENT_AND_OPERATIONS.md)) are validated, with local-only document storage (`DOCUMENT_UPLOAD_DIR`) documented as a pre-scaling gap.
- **n8n Baseline:** All 3 canonical workflows remain inactive (`active=0`: `1uQ9L1AQju7k6PBo`, `7zquJMphyegWmzP9`, `KC0IkB9V3Ohkd9Ag`), credentials (`dpOutboundAuth01`, `dpInboundHook01`, `11/11` bindings) and error-workflow assignments intact.

---

## 1. Project Overview

DataPilot AI is an evidence-driven AI data investigation platform built as a synchronous FastAPI monolith (PostgreSQL 18.4, `pgvector` v0.8.1, SQLAlchemy 2.0, Alembic, `scipy==1.18.1`, `scikit-learn==1.10.0`) paired with a Next.js 15 / React 19 / TypeScript / Tailwind CSS / Recharts frontend in `frontend/`. Phases 1–18 are implemented and verified (Scrypt + HttpOnly cookie/CSRF + Bearer auth, RBAC, `owner_id` multi-user isolation, mocked Gemini + real PostgreSQL/`pgvector` + Vitest + Next.js production build + Playwright E2E).

---

## 2. Current Architecture & Backend Structure

```text
backend/app/
├── api/
│   ├── __init__.py       # api_router aggregating system, datasets, connections, context, semantic, queries, nl_sql, investigations, documents, rag
│   ├── connections.py    # /api/connections/* endpoints
│   ├── context.py        # /api/connections/{id}/context/* endpoints
│   ├── datasets.py       # /api/datasets/* endpoints
│   ├── documents.py      # /api/documents/* endpoints
│   ├── investigations.py # /api/investigations/* (Phase 8, 11 combined, 12 orchestrate/plan/resume)
│   ├── nl_sql.py         # /api/nl-sql/ask
│   ├── queries.py        # /api/queries/* endpoints (execute, history, detail, rerun)
│   ├── rag.py            # /api/rag/ask
│   ├── semantic.py       # /api/connections/{id}/semantic/* endpoints
│   └── system.py         # / and /health/db endpoints
├── models/               # Dataset, DatasetImport, DatabaseConnection, Discovered*, Semantic*, QueryExecution, NaturalLanguageQuery, Investigation, InvestigationStep, InvestigationStepAttempt, CombinedInvestigation, Document, DocumentChunk
├── schemas/              # Pydantic request/response schemas for Phases 1–12
├── services/             # dataset, ingestion, connection, connection_manager, crypto, schema_discovery, schema_metadata, sql_validation, query_execution, schema_context, join_path, semantic_metadata, context_retrieval, nl_sql, result_interpretation, chart_selection, document_storage, document_extraction, document_chunking, embedding_service, document_ingestion, document_retrieval, rag_service, evidence_comparison, combined_investigation, question_router, investigation_planner, investigation_executor
├── config.py             # Pydantic BaseSettings (DB, pool, DATAPILOT_ENCRYPTION_KEY, Gemini, Phase 10 doc/RAG settings)
├── database.py           # Application SQLAlchemy engine, SessionLocal, Base, get_db()
├── datasets.py           # Backward-compatible re-export shim
├── main.py               # create_app(), lifespan (engine + external engine disposal), global 500 handler
└── profiling.py          # DataFrame statistical profiling
```

---

## 3. Existing Application Database Design & Migrations

- **Database Engine:** PostgreSQL 18.4 via `postgresql+psycopg` (`SQLAlchemy==2.1.8`) with `pgvector` v0.8.1 (`pgvector==0.5.1`).
- **Alembic Head:** `9c4f2a1d8b3e` (`widen nl_query intent to text`, revising `e07be28e2bad` -> `8eba7e809295` -> `32d796e77d48` -> `3574526b3a92` -> `bdc913b09f65` -> `4e2cc39ce92c` -> `00f240f5a3da` -> `41c1dca2815f` -> `0a273f03d535` -> `fbf7cd1dd885` -> `19d5e7bdd298` -> `b2a5a8399cea` -> `aa03e3bf9a4c` -> `dd874c78b736` -> `ded6ebb3354e` -> `44aa0e9b2789` -> `74a2d4b2a52c` -> `f424885817e6`).
- **Managed Data Schema:** `datapilot_data` (stores imported CSV PostgreSQL tables).
- **Tables (`public` schema):**
  - `public.datasets`
  - `public.dataset_imports` (Phase 4 import lineage & versioning)
  - `public.database_connections` (Phase 3 connections + Phase 5 `execution_username`, `encrypted_execution_password`)
  - `public.discovered_schemas`, `public.discovered_tables`, `public.discovered_columns`, `public.discovered_relationships`, `public.discovered_indexes`
  - `public.query_executions` (Phase 5 SQL query execution audit/history & bounded result snapshots)
  - `public.semantic_table_metadata`, `public.semantic_column_metadata`, `public.semantic_synonyms`, `public.semantic_metrics`, `public.semantic_terms`, `public.semantic_business_rules` (Phase 6 semantic metadata)
  - `public.natural_language_queries` (Phase 7 NL-to-SQL audit, interpretation, generated SQL/parameters, token usage, and `QueryExecution` linkage; `connection_id` `ON DELETE SET NULL`)
  - `public.investigations` (Phase 8 lightweight investigation grouping for manual and NL-to-SQL queries)
  - `public.documents`, `public.document_chunks` (Phase 10 uploaded document metadata, versioning, page-aware text chunks, and `pgvector` `Vector(1536)` embeddings with HNSW cosine index)
  - `public.combined_investigations` (Phase 11 combined SQL + document investigation reports, evidence references, and comparison summaries)
  - `public.investigation_steps`, `public.investigation_step_attempts` (Phase 12 validated plan steps, dependencies, checkpoints, and bounded retry attempts)
- **Managed Data Schema (`datapilot_data`):**
  - Stores user-imported CSV relational tables (`{base}_v1`, `{base}_v2`, etc.).
  - Phase 4 Alembic downgrade (`ded6ebb3354e`) drops `public.dataset_imports` and only drops `datapilot_data` if it contains zero objects, preserving imported user tables on rollback.

---

## 4. Implemented API Endpoints

### System & Datasets
- `GET /`, `GET /health/db`
- `POST /api/datasets/inspect`, `POST /api/datasets/upload`, `GET /api/datasets/`, `GET /api/datasets/{dataset_id}`

### External Database Connections & Schema Inspection
- `POST /api/connections` — Register PostgreSQL connection (`201` / `409` / `422` / `500`)
- `GET /api/connections` — List registered connections (`200`)
- `GET /api/connections/{connection_id}` — Get connection metadata (`200` / `404` / `422`)
- `PATCH /api/connections/{connection_id}` — Update settings or rotate password (`200` / `404` / `409` / `422`)
- `DELETE /api/connections/{connection_id}` — Delete connection, secret, engine, and metadata (`204` / `404`)
- `POST /api/connections/{connection_id}/test` — Test connectivity safely (`200` / `404`)
- `GET /api/connections/{connection_id}/schemas` — List stored schemas (`200` / `404`)
- `GET /api/connections/{connection_id}/tables` — List stored tables/views (`200` / `404`)
- `GET /api/connections/{connection_id}/tables/{table}` — Inspect table columns, PK/FK, indexes (`200` / `404` / `409`)
- `POST /api/connections/{connection_id}/refresh` — Refresh schema metadata & compute diff/fingerprint (`200` / `404` / `502` / `503`)

### SQL Query Execution & History (Phase 5)
- `POST /api/queries/execute` — Validate SQL via `pglast` AST, execute against managed `datapilot_data` (`QUERY_EXECUTION_DATABASE_URL`) or a connection's dedicated `execution_username`/`execution_password`, enforce read-only + `statement_timeout` + `QUERY_MAX_ROWS` and `QUERY_MAX_RESULT_BYTES` (UTF-8 JSON byte limit), persist bounded `QueryExecution`, and return structured JSON results (`200` / `400` / `403` / `404` / `422` / `500` / `503` / `504`).
- `GET /api/queries/history` — List persisted query execution metadata ordered by `created_at` descending (`200`, optional `?connection_id=...&limit=...&offset=...`).
- `GET /api/queries/{query_id}` — Retrieve full query execution metadata and stored bounded result snapshot (`200` / `404` / `422`).

### NL-to-SQL & Query History / Reproducibility (Phases 7–8)
- `POST /api/nl-sql/ask` — NL-to-SQL via `OpenAIProvider` (`openai==3.76.1`), Phase 6 context, `pglast` + schema validation, Phase 5 restricted execution, bounded retries, grounded explanation, and `NaturalLanguageQuery` persistence.
- `GET /api/queries/history` — Lightweight paginated query history (`load_only`) filtered by `connection_id`, `investigation_id`, `status`, `query_source`, `dataset_id`, `start_date`, `end_date`.
- `GET /api/queries/{query_id}` — Reopen historical execution with provenance, `schema_fingerprint`, `dataset_provenance_json`, `connection_snapshot_json`, `result_snapshot_note`, and `rerun_eligibility`.
- `POST /api/queries/{query_id}/rerun` — Safe revalidated rerun creating a linked child `QueryExecution`.
- `POST /api/investigations`, `GET /api/investigations`, `GET /api/investigations/{investigation_id}`, `GET /api/investigations/{investigation_id}/queries` — Lightweight investigation grouping.
- **Phase 9 Automatic Visualizations**: `visualization` (`VisualizationResponse`) attached deterministically on `POST /api/queries/execute`, `GET /api/queries/{query_id}`, `POST /api/queries/{query_id}/rerun`, and `POST /api/nl-sql/ask` (`line`, `bar`, `scatter`, `histogram`, `table` fallback) via `result_interpretation.py` and `chart_selection.py` without extra SQL or migrations.

### Document Ingestion & Grounded RAG (Phase 10)
- `POST /api/documents`, `GET /api/documents`, `GET /api/documents/{document_id}`, `GET /api/documents/{document_id}/versions`, `GET /api/documents/{document_id}/chunks`, `DELETE /api/documents/{document_id}` — Streaming `.pdf`/`.txt` upload (`pypdf==7.4.2`), SHA-256 deduplication and filename-scoped versioning, page-aware extraction, deterministic chunking, and `EmbeddingProvider` (`pgvector`) persistence.
- `POST /api/documents/{document_id}/ask`, `POST /api/rag/ask` — Scoped `pgvector` cosine similarity retrieval over `status="ready"` documents, prompt-injection isolation, `RAGAnswerOutput` Structured Outputs, validated chunk citations, and explicit `insufficient_evidence` handling.

---

## 5. Test Suite & Latest Verified Results

- **Command:**
  ```bash
  TEST_DATABASE_URL="postgresql+psycopg://postgres:<password>@localhost:5432/datapilot_test" \
  PYTHONPATH=backend .venv/bin/python -m unittest discover -s tests -v
  ```
- **Latest Verified Result:** **Backend: 244 tests run — 242 passed, 0 failed, 2 skipped** (opt-in `RUN_LIVE_OPENAI_TESTS=1`); **Phase 17 30-Case Benchmark (`mock` mode, `baseline_mock_v2`):** 30/30 passed; **Phase 17 36-Question Retrieval Audit (`retrieval_final_audit`):** `P@3=0.3555`, `PAR@3=0.8611`, `R@3=0.9056`, `MRR=1.0000`, `nDCG@3=0.9246`, `No-Answer Rejection=100.0%` (6/6); **Frontend: 21/21 Vitest passed**, `npm run lint` (`0` warnings/errors), `tsc --noEmit` (`0` errors), and `next build` (`0` errors, 13 routes). Actual live OpenAI execution remains unverified due to API billing exhaustion; headless Playwright responsive viewport testing was not run (Playwright not installed).

---

## 6. Outstanding Limitations and Deferred Guarantees

| Item | Correct Status |
| :--- | :--- |
| Multi-user isolation | Implemented in Phase 16 (`owner_id` enforced across all 11 top-level resource tables; legacy `owner_id IS NULL` records hidden until claimed by `admin`) |
| Email self-service password reset | Deferred (no email provider configured; admin-assisted single-use hashed reset tokens implemented) |
| Distributed rate limiting | Process-local `InMemoryRateLimiter` (Redis-backed distributed rate limiting deferred) |
| Historical schema reconstruction | Fingerprint available; full reconstruction unavailable unless snapshots are implemented |
| Interrupted-running investigation recovery | `status == "running"` returns `409 Conflict` without lease/heartbeat expiration |
| Automatic Phase 12-to-14 verification | Available via dedicated API; automatic orchestration integration remaining | Phase 14 `verify_investigation_findings` is available through `/api/investigations/{id}/verify` and `/api/findings/*`; Phase 12 `investigation_executor.py` `EVIDENCE_VALIDATION` still performs lightweight evidence-ID-set validation |
| Live OpenAI verification | Unverified due to API billing exhaustion | Mocked semantic-verification tests and fallback error handling passed; `OPENAI_API_KEY` loads & authenticates, and `billing_quota_exceeded` 429 is handled without retry, while actual live API execution remains unverified |
