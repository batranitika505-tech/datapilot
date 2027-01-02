# DataPilot AI — Project Tracker

**Project Name:** DataPilot AI
**Product Purpose:** Evidence-driven AI data investigation platform (`Question → Plan → Query and retrieve → Analyze → Verify → Explain`)
**Current Phase:** Phase 18 — n8n Automation Integration & Stage 3L Release Audit — Implemented & Offline-Verified (Live Gemini 3x Benchmarks & 10x Stability Pending Billed `GEMINI_API_KEY` Quota)
**Current Milestone:** Phases 1–18 Implemented & Offline-Verified; Historical Live Gemini Baseline `eval_03688d9f1028` (`28/30`, `93.33%`); Repeat Live Gemini Runs Blocked by Exhausted API Quota
**Overall Progress (Evidence-Based Final Acceptance):**
- **VERIFIED COMPLETE:** Core Backend & DB Foundation (Phases 1–6, 8–9, 12 lease recovery/write-fencing, 13 statistical/ML/forecasting tools, 14 deterministic verification, 16 Auth/RBAC/Redis rate limiting), Frontend Application + `/evaluation` Dashboard + Playwright E2E (`4/4` passed, Vitest `23/23`, `next build` `15/15`), Docker Image Builds & Isolated PG18 Staging Compose Smoke Test, DR Backup/Restore + App Startup (`datapilot_restore_verify_test`), CI/CD Workflow Definitions (`.github/workflows/ci.yml`, `cd.yml`), Portfolio Docs & Screenshots.
- **IMPLEMENTED BUT NOT FULLY VALIDATED:** `TestPhase18LiveN8nContainer` live workflow activation test (intentionally deselected to keep canonical n8n workflows `active=0`); `sql_generation.py` Rule 5 projection refinement for `join_01` (not yet re-tested live due to quota); GitHub Actions remote execution (not pushed).
- **BLOCKED BY EXTERNAL DEPENDENCY:** Live Gemini 3x 30-case benchmarks (Runs 2–3) & 10/10 `comb_01`/`filt_03` stability (blocked by free-tier Gemini quota); Cloud Staging/Production provisioning (awaits user approval & billed key).
- **NOT IMPLEMENTED:** S3-compatible object storage adapter for multi-node horizontal scaling (`KI-01`, local disk `DOCUMENT_UPLOAD_DIR` only).
**Last Updated:** 2027-01-01

---

## Phase Progress

| Phase | Title | Status | Summary |
|---|---|---|---|
| Phase 1 | Data Foundation | Completed | CSV inspection, upload, profiling, metadata persistence, listing, detail retrieval, Alembic setup, and upload hardening. |
| Phase 2 | Backend Architecture & Reliability | Completed | Test DB safety, router/app factory reorganization, config & pool lifecycle, dataset service layer, global error handling, and README. |
| Phase 3 | Database Connection and Management | Completed | External PostgreSQL connection management, Fernet credential encryption, catalog-based schema discovery, metadata persistence, SHA-256 fingerprinting, inspection APIs, and security/acceptance tests. |
| Phase 4 | CSV-to-Database Ingestion | Completed | Import design, `datapilot_data` managed schema, streaming type inference, PostgreSQL `COPY` bulk loading, preview/import/lineage APIs, versioning, and real PostgreSQL acceptance tests. |
| Phase 5 | SQL Query Engine | Completed | PostgreSQL AST validation (`pglast`), dedicated restricted role (`datapilot_query_reader`, provisioned on `datapilot` with `datapilot_data_owner` owning `datapilot_data` and `QUERY_EXECUTION_DATABASE_URL` configured in `.env`), external execution credentials, read-only & timeout enforcement, bounded `QUERY_MAX_ROWS` + `QUERY_MAX_RESULT_BYTES`, server-side cursor streaming, and `QueryExecution` history APIs. |
| Phase 6 | Database Context & Semantic Understanding | Completed | Schema context, deterministic join-path discovery, persistent semantic metadata, question-based retrieval/ranking, refresh reconciliation, and context APIs. |
| Phase 7 | Natural Language to SQL | Completed (Live Gemini Quota Blocked) | Gemini provider abstraction (`google-genai==3.12.0` Structured Outputs), question interpretation & deterministic date resolution, parameterized SQL generation & scope-aware `pglast` schema/CTE/subquery validation, bounded correction retries, grounded result explanation with failure preservation, `NaturalLanguageQuery` persistence (`b2a5a8399cea` -> `9c4f2a1d8b3e`), `POST /api/nl-sql/ask`, and 29-case NovaLab benchmark. |
| Phase 8 | Query History and Reproducibility | Completed | Lightweight `Investigation` grouping, immutable `QueryExecution` provenance (`connection_snapshot_json`, `schema_fingerprint`, `dataset_provenance_json`, `parent_execution_id`, `natural_language_query_id`), `ON DELETE SET NULL` connection retention, filtered lightweight `GET /api/queries/history`, reopen provenance + `rerun_eligibility`, safe `POST /api/queries/{query_id}/rerun`, `/api/investigations` endpoints, Alembic `19d5e7bdd298`, and acceptance/migration tests. |
| Phase 9 | Automatic Visualizations | Completed | Deterministic result interpretation (`result_interpretation.py`), chart selection/validation/methodology (`chart_selection.py` for `line`, `bar`, `scatter`, `histogram`, and `table` fallbacks), `VisualizationResponse` attached to query execution, NL-to-SQL, reopen, and rerun APIs with zero extra migrations or LLM calls. |
| Phase 10 | Document Ingestion and RAG | Implemented & Audited (Live Gemini Quota Blocked) | PDF/TXT upload, page-aware extraction & chunking, `EmbeddingProvider` + `pgvector` HNSW index, scoped vector retrieval, grounded RAG answers with citations, concurrent versioning, and retrieval evaluation benchmark. |
| Phase 11 | Combined Database + Document Investigation | Implemented & Audited (Live Gemini Quota Blocked) | Coordinates Phase 7 NL-to-SQL and Phase 10 `pgvector` retrieval, deterministic temporal/group/contradiction comparison, grounded synthesis with strict SQL-ID/chunk-ID validation, `CombinedInvestigation` persistence (`41c1dca2815f`), and 20-scenario NovaLab benchmark. |
| Phase 12 | Investigation Planner & Controlled Orchestration | Implemented & Hardened (Live Gemini Quota Blocked) | Strict `InvestigationRoute` routing, validated DAG planner (`StepType` enum, max 8 steps), checkpointed executor (`investigation_steps`, `investigation_step_attempts`, `00f240f5a3da`), partial document fallback, deterministic `SELECT FOR UPDATE` concurrent-resume (`717f066`), lease/heartbeat self-fencing, `cancelled` fencing, `recover_stale_running_investigations` (`SKIP LOCKED`), and source-drift detection. |
| Phase 13 | Python Statistical Analysis & Machine Learning | Implemented & Tested (Live Gemini Quota Blocked) | Approved 9-tool registry (`descriptive_statistics`, `missing_value_analysis`, `correlation_analysis`, `group_comparison`, `distribution_analysis`, `outlier_detection`, `trend_analysis`, `linear_regression`, `anomaly_detection`), `AnalysisRun` persistence (`4e2cc39ce92c`), `/api/analysis/*`, Phase 12 `statistical_analysis` integration, and deferred forecasting. |
| Phase 14 | Evidence and Verification Engine | Implemented & Tested (Live Gemini Quota Blocked) | Persistent `Finding`, `EvidenceRecord`, `FindingEvidence`, and `VerificationRun` (`bdc913b09f65`), deterministic SQL/numeric/chart/document/statistical verification, atomic claim decomposition, advisory `verify_claim_semantics`, and `/api/investigations/{id}/verify` + `/api/findings/{id}/*` APIs. |
| Phase 15 | Complete Frontend | Implemented & Tested (Live Gemini Quota Blocked) | Next.js 15 + React 19 + TypeScript + Tailwind CSS + Recharts application in `frontend/` covering Overview (`/`), Investigations (`/investigations`, `/investigations/[id]` with 7 tabs & "Why do you believe this?" drawer), Data Sources (`/data-sources`), Documents (`/documents`), Query History (`/history`), and Analysis (`/analysis`). |
| Phase 16 | Authentication, Authorization, User Ownership & Operational Security | Completed & Audited | Scrypt password hashing, HttpOnly session cookies + CSRF double-submit + Bearer auth, RBAC (`admin`, `analyst`, `viewer`), `owner_id` multi-user isolation across all 11 top-level resource tables (`3574526b3a92`), transaction-safe admin lockout protection (`692ae5e`), atomic Redis Lua sliding-window distributed rate limiting (`e63d84a`, `docker-compose.yml` `redis:7.4.2-alpine`, HTTP 503 fail-closed in production, `/health/ready`), automated backup/restore (`cef0b7e`), audit logging, `bootstrap_admin.py`, frontend login/register/reset/admin UI, and 2-user IDOR/nested-resource/RBAC/Redis/migration test suite. |
| Phase 17 | Evaluation, Reliability, Benchmarking and Quality Assurance | Completed & Audited (Repeat Live Runs Pending Quota) | Versioned 30-case benchmark across 10 categories (`backend/app/evaluation/`), independent Python fixture ground truth, AST structural match/tolerance/retrieval/citation/deterministic-faithfulness/chart/latency/token-cost metrics, quota/rate-limit `evaluable=False` classification, CLI (`app.evaluation.cli`), historical live baseline `eval_03688d9f1028` (`28/30`, `93.33%`), hybrid `pgvector`+FTS+rerank+threshold retrieval, and focused Phase 17 tests. |
| Phase 18 | n8n Automation Integration | Implementation Complete / Billing-Independent Live Verified (Live Gemini Ingestion Pending Quota) | **Implemented:** Pinned `n8nio/n8n:1.88.0`, scoped SHA-256 machine credentials (`dp_auto_...`), `MetricMonitor` bounded SQL evaluation, cron/IANA-TZ due-monitor dispatch (`GET /api/automation/monitors/due`), atomic idempotency (`e07be28e2bad`), `AutomationExecution` persistence, SSRF validation, `/automation` console, deterministic `webhookId: "7d1a5e40-8b2c-4f3a-9e1d-2c5f8a7b6e01"` in `document_ingestion.json`, and local test receiver `scripts/n8n_test_webhook_receiver.py`. **Restored safe baseline:** all 3 canonical workflows `active=0` (`1uQ9L1AQju7k6PBo`, `7zquJMphyegWmzP9`, `KC0IkB9V3Ohkd9Ag`), error workflow assignments intact, both credentials (`dpOutboundAuth01`, `dpInboundHook01`) and all `11/11` node bindings intact. **Pending:** live PDF/TXT ingestion & idempotency replay/conflict (billed Gemini quota), live `no_anomaly` monitor check, timeout exhaustion, and multi-monitor failure isolation. |

---

## Phase 1 — Data Foundation (Completed)

- **Status:** Completed
- **Implemented Functionality:**
  - `POST /api/datasets/inspect`, `POST /api/datasets/upload`, `GET /api/datasets/`, `GET /api/datasets/{dataset_id}`
  - Automatic statistical profiling (`backend/app/profiling.py`)
  - `Dataset` SQLAlchemy model and initial Alembic migration (`f424885817e6`)
  - Upload validation, UUID filenames, and external upload directory path hardening
- **Tests Completed:** Profiling unit tests (`5`), dataset API integration tests (`22` total including Phase 2 additions)
- **Known Limitations:** Uploaded CSVs are stored as files and metadata only; they are not imported into queryable relational tables.

---

## Phase 2 — Backend Architecture & Reliability (Completed)

- **Status:** Completed
- **Milestones:**
  - [x] 2.1 — Test and migration reliability (`TEST_DATABASE_URL` `_test` isolation guardrails)
  - [x] 2.2 — API routing & `create_app()` factory (`backend/app/api/`, `app/datasets.py` shim)
  - [x] 2.3 — Configuration & database lifecycle (optional `DATABASE_URL`, pool bounds, `lifespan` `engine.dispose()`, `get_db()` rollback)
  - [x] 2.4 — Dataset service layer (`backend/app/services/dataset.py`, exclusive `"xb"` file creation, cleanup hardening)
  - [x] 2.5 — API reliability & error handling (`DatasetDatabaseError` handling in list/detail, global `Exception` JSON 500 handler)
  - [x] 2.6 — Final backend verification & documentation (`README.md`)
- **Tests Completed:** 61/61 tests passing (`test_config.py`, `test_database_lifecycle.py`, `test_dataset_service.py`, `test_datasets_api.py`, `test_profiling.py`, `test_system_api.py`)

---

## Phase 3 — Database Connection and Management (Completed)

### Milestone 3.1 — Database Connection Architecture
- [x] Install and pin `cryptography` for Fernet encryption-at-rest
- [x] Add `DATAPILOT_ENCRYPTION_KEY` to `Settings` and `.env.example` placeholder
- [x] Implement credential encryption/decryption service (`backend/app/services/crypto.py`)
- [x] Create `DatabaseConnection` SQLAlchemy model and Alembic migration (`74a2d4b2a52c`)
- [x] Implement `ConnectionManager` (safe URL construction, timeouts, read-only session options, engine cache/invalidation, driver error classification)
- [x] Implement connection service operations (create, list, get, update/rotate credentials, delete, test connectivity)
- [x] Write and verify unit/integration tests for connection lifecycle, error handling, rotation, and secret protection (`tests/test_connection_architecture.py`: 10/10 passing)

### Milestone 3.2 — PostgreSQL Schema Discovery
- [x] Implement PostgreSQL catalog queries (`pg_namespace`, `pg_class`, `pg_attribute`, `pg_type`, `pg_constraint`, `pg_index`, `pg_description`)
- [x] Discover schemas (excluding system schemas by default, handling permissions gracefully)
- [x] Discover tables, views, and materialized views with estimated row counts (`reltuples`) and comments
- [x] Discover columns with accurate PostgreSQL types, nullability, defaults, PK/FK flags, and comments
- [x] Discover composite primary keys, foreign keys, and indexes (distinguishing expressions from columns)
- [x] Write and verify schema discovery tests against a real PostgreSQL test database (`tests/test_schema_discovery.py`: 2/2 passing)

### Milestone 3.3 — Schema Metadata Storage & Refresh
- [x] Create normalized metadata models (`DiscoveredSchema`, `DiscoveredTable`, `DiscoveredColumn`, `DiscoveredRelationship`, `DiscoveredIndex`) and Alembic migration (`44aa0e9b2789`)
- [x] Implement deterministic SHA-256 `schema_fingerprint` calculation
- [x] Implement transactional schema refresh with diff detection (added/removed/changed tables and columns)
- [x] Write and verify metadata persistence, fingerprinting, and refresh failure rollback tests (`tests/test_schema_metadata.py`: 3/3 passing)

### Milestone 3.4 — Database Inspection APIs
- [x] Define Pydantic request/response schemas (`backend/app/schemas/connection.py`) ensuring secrets are never exposed
- [x] Implement `/api/connections` router (`POST`, `GET`, `GET /{id}`, `PATCH /{id}`, `DELETE /{id}`, `POST /{id}/test`, `GET /{id}/schemas`, `GET /{id}/tables`, `GET /{id}/tables/{table}`, `POST /{id}/refresh`)
- [x] Wire `connections_router` into `api_router`
- [x] Write and verify API endpoint tests (`tests/test_connections_api.py`)

### Milestone 3.5 — Security, Reliability & Acceptance Testing
- [x] Verify secret protection (responses, logs, exception messages)
- [x] Verify connection isolation, read-only inspection, and resource cleanup
- [x] Execute full Phase 3 end-to-end PostgreSQL acceptance test (`test_end_to_end_phase3_acceptance_and_secret_protection`)
- [x] Run complete test suite (87/87 passing) + `git diff --check`
- [x] Finalize all project tracker documentation

---

## Phase 5 — SQL Query Engine (Completed)

- **Status:** Completed
- **Milestones:**
  - [x] 5.1 — Manual SQL query execution (`backend/app/services/query_execution.py`, `backend/app/api/queries.py`, `POST /api/queries/execute`, `GET /api/queries/history`, `GET /api/queries/{query_id}`)
  - [x] 5.2 — Multi-layer SQL safety & PostgreSQL role isolation (`backend/app/services/sql_validation.py` with `pglast==8.9`, `scripts/provision_query_role.sql` creating `datapilot_query_reader`, external `execution_username`/`encrypted_execution_password`, `default_transaction_read_only=on`, `SET TRANSACTION READ ONLY`, `statement_timeout`)
  - [x] 5.3 — Query execution history, bounded serialization & migrations (`QueryExecution` ORM model, Alembic migration `dd874c78b736`, `QUERY_MAX_ROWS + 1` truncation detection, `Decimal`/date/UUID serialization, non-sensitive logging)
- **Tests Completed:** `test_sql_validation.py` (`6`), `test_queries_api.py` (`11`), `test_provisioning_security.py` (`3`), `test_ingestion_api.py` (`7`), `test_migrations.py` (`2`); full suite `127/127` passing

---

## Phase 6 — Database Context and Semantic Understanding (Completed)

- **Status:** Completed
- **Milestones:**
  - [x] Design & architecture documented (`docs/PHASE6_CONTEXT_DESIGN.md`, `ADR-013`)
  - [x] 6.1 — Schema context & deterministic FK join-path discovery (`schema_context.py`, `join_path.py`)
  - [x] 6.2 — Semantic metadata models, Alembic migration (`aa03e3bf9a4c`) & CRUD (`semantic_metadata.py`)
  - [x] 6.3 — Deterministic question-based context retrieval & ranking (`context_retrieval.py`)
  - [x] Schema refresh reconciliation & API routers (`/context/*`, `/semantic/*`)
  - [x] Integration, 7-question benchmark, acceptance, audit regression & full regression tests (`131/131` passing)

---

## Phase 7 — Natural Language to SQL (Implemented; Live OpenAI Pending Billing)

- **Status:** Implemented & Tested (Mocked/PostgreSQL); Pending External Dependency (OpenAI API billing credits)
- **Milestones:**
  - [x] 7.0 — Architecture & design (`docs/PHASE7_NL_SQL_DESIGN.md`, `ADR-014`)
  - [x] 7.1 — OpenAI provider abstraction, config, structured outputs & non-retryable billing error handling
  - [x] 7.2 — Question interpretation & deterministic date resolution
  - [x] 7.3 — Phase 6 context integration
  - [x] 7.4 — Structured SQL generation & scope-aware CTE/subquery/schema validation
  - [x] 7.5 — Parameterized SQL validation & restricted execution
  - [x] 7.6 — Controlled bounded SQL correction
  - [x] 7.7 — Result explanation, `NaturalLanguageQuery` model/migration (`b2a5a8399cea`) & `/api/nl-sql/ask`
  - [x] 7.8 — 29-case NovaLab benchmark & security tests
  - [ ] 7.9 — Live OpenAI structured-output & E2E verification (**Pending external dependency: OpenAI API billing credits**)

---

## Phase 8 — Query History and Reproducibility (Implemented & Verified)

- **Status:** Implemented & Tested (single-user boundary; multi-user isolation deferred to Phase 16)
- **Milestones:**
  - [x] 8.1 — Architecture audit & design (`docs/PHASE8_QUERY_HISTORY_DESIGN.md`, `ADR-015`)
  - [x] 8.2 — `Investigation` model, provenance columns & Alembic migration (`19d5e7bdd298`)
  - [x] 8.3 — Provenance capture across manual SQL & NL-to-SQL (`schema_fingerprint`, `dataset_provenance_json`, `connection_snapshot_json`)
  - [x] 8.4 — Lightweight filtered `/api/queries/history`, reopen provenance & `/api/investigations`
  - [x] 8.5 — Safe revalidated reruns (`POST /api/queries/{query_id}/rerun`)
  - [x] 8.6 — Security, connection deletion & schema/dataset preservation tests
  - [ ] 8.7 — Multi-user isolation (**Deferred to Phase 16**)

---

## Phase 10 — Document Ingestion and RAG (Implemented & Verified; Live OpenAI Pending Billing)

- **Status:** Implemented & Tested (Mocked OpenAI/PostgreSQL + real `pgvector` v0.8.1); Live OpenAI embedding/RAG calls pending API billing credits
- **Milestones:**
  - [x] 10.0 — Architecture & design (`docs/PHASE10_DOCUMENT_INGESTION_RAG_DESIGN.md`, `ADR-017`)
  - [x] 10.1 — `Document` & `DocumentChunk` ORM models, `pgvector` (`Vector(1536)` + HNSW) Alembic migration (`fbf7cd1dd885`), and Phase 10 config settings
  - [x] 10.2 — Streaming PDF/TXT storage, SHA-256 versioning, page-aware extraction (`pypdf`), and deterministic chunking (`document_storage.py`, `document_extraction.py`, `document_chunking.py`)
  - [x] 10.3 — `EmbeddingProvider` / `OpenAIEmbeddingProvider` with batching, finite/dimension validation, and retry/billing classification (`embedding_service.py`)
  - [x] 10.4 — Document management APIs (`/api/documents` upload, list, detail, versions, chunks, delete) and `pgvector` scoped retrieval (`document_ingestion.py`, `document_retrieval.py`)
  - [x] 10.5 — Grounded RAG answers with prompt-injection defense, validated citations, and insufficient-evidence handling (`/api/rag/ask`, `/api/documents/{id}/ask`)
  - [x] 10.6 — Extraction/chunking, `pgvector` integration, API/security, migration, and 7-question retrieval benchmark tests

---

## Outstanding Limitations and Deferred Guarantees

| Item | Correct Status |
|---|---|
| Multi-user isolation | Deferred to Phase 16 |
| Historical schema reconstruction | Fingerprint available; full reconstruction unavailable unless snapshots are implemented |
| Interrupted-running investigation recovery | `status == "running"` returns `409 Conflict` until lease/heartbeat recovery is added |
| Live OpenAI verification | Pending API billing credits |

---

## Phase 11 — Combined Database + Document Investigation (Implemented & Verified; Live OpenAI Pending Billing)

- **Status:** Tested (Mocked OpenAI + real PostgreSQL 18.4/`pgvector` v0.8.1)
- **Milestones:**
  - [x] 11.1 — Architecture & design (`docs/PHASE11_COMBINED_INVESTIGATION_DESIGN.md`)
  - [x] 11.2 — Typed evidence schemas (`backend/app/schemas/combined_investigation.py`)
  - [x] 11.3 — SQL & RAG coordination (`backend/app/services/combined_investigation.py`)
  - [x] 11.4 — Deterministic evidence comparison (`backend/app/services/evidence_comparison.py`)
  - [x] 11.5 — Grounded synthesis, validation & persistence (`CombinedInvestigation` + Alembic `41c1dca2815f`)
  - [x] 11.6 — `/api/investigations/combined` APIs & 20-scenario NovaLab benchmark (`tests/test_phase11_combined_investigation.py`)

---

## Phase 12 — Investigation Planner and Controlled Orchestration (Implemented & Verified; Live OpenAI Pending Billing)

- **Status:** Tested (Mocked OpenAI + real PostgreSQL 18.4/`pgvector` v0.8.1)
- **Milestones:**
  - [x] 12.1 — Architecture & lifecycle (`docs/PHASE12_INVESTIGATION_ORCHESTRATION_DESIGN.md`, `ADR-018`)
  - [x] 12.2 — Question routing (`backend/app/services/question_router.py`, `InvestigationRoute` enum)
  - [x] 12.3 — Validated DAG planner (`backend/app/services/investigation_planner.py`, `StepType` enum)
  - [x] 12.4 — Controlled executor & bounded retries (`backend/app/services/investigation_executor.py`)
  - [x] 12.5 — Checkpoints, `InvestigationStep`/`InvestigationStepAttempt` & recovery (Alembic `00f240f5a3da`)
  - [x] 12.6 — `/api/investigations/orchestrate`, `/plan`, `/resume` APIs & benchmarks (`test_phase12_routing_and_planning.py`, `test_phase12_orchestration_and_recovery.py`)
  - [x] 12.7 — Documentation & full regression suite verification

---

## Phase 13 — Python Statistical Analysis and Machine Learning (Implemented & Tested; Live OpenAI Pending Billing)

- **Status:** Tested (Mocked OpenAI + real PostgreSQL 18.4/`pgvector` v0.8.1 + `scipy==1.18.1` + `scikit-learn==1.10.0`)
- **Milestones:**
  - [x] 13.1 — Core statistical analysis (`statistical_analysis.py`: descriptive, missing-value, Pearson/Spearman correlation, Welch's t / Mann-Whitney U / ANOVA / Kruskal-Wallis, distribution, IQR/Z-score outliers, linear trend) — `d3cfd9c`
  - [x] 13.2 — Advanced analysis (`advanced_analysis.py`: OLS linear regression with train/test split, Isolation Forest anomaly detection; forecasting explicitly **DEFERRED**) — `d3cfd9c`
  - [x] 13.3 — Controlled execution & Phase 12 integration (`analysis_registry.py`, `analysis_validation.py`, `analysis_data.py`, `AnalysisRun` + Alembic `4e2cc39ce92c`, `/api/analysis/run`, `/api/analysis/{id}`, `statistical_analysis` route/step) — `e8ea6e1`, `0a758da`, `fa9d24c`

---

## Phase 14 — Evidence and Verification Engine (Implemented & Tested; Live OpenAI Pending Billing)

- **Status:** Tested (Mocked OpenAI + real PostgreSQL 18.4/`pgvector` v0.8.1)
- **Milestones:**
  - [x] 14.1 — Initial audit & design (`docs/PHASE14_INITIAL_AUDIT.md`, `docs/PHASE14_EVIDENCE_VERIFICATION_DESIGN.md`, `ADR-020`) — `aab96d0`
  - [x] 14.2 — Persistent models & Alembic migration (`Finding`, `EvidenceRecord`, `FindingEvidence`, `VerificationRun`, `bdc913b09f65`) — `8bcdf64`
  - [x] 14.3 — Deterministic verification, atomic claim decomposition, advisory `verify_claim_semantics`, and verification APIs (`/api/investigations/{id}/verify`, `/api/findings/{id}/*`) — `e56e955`
  - [x] 14.4 — Verification, security/scope, migration, and full regression tests (`test_phase14_evidence_and_verification.py`, `test_migrations.py`) — `37bc2df`, `77f8bbc`

---

## Phase 15 — Complete Frontend (Implemented & Tested; Live OpenAI Pending Billing)

- **Status:** Tested (Vitest `6/6` + `tsc --noEmit` + `next build` + Live FastAPI/Next.js proxy integration)
- **Milestones:**
  - [x] 15.0 — Repository & OpenAPI audit (`docs/PHASE15_FRONTEND_DESIGN.md`) — `acf6748`
  - [x] 15.1 — Next.js foundation, design tokens, `ApplicationShell`, typed API client, `SQLViewer`, `ResultsTable`, `VisualizationPanel`, `StatisticalAnalysisPanel` — `76981cd`
  - [x] 15.2 — Overview dashboard, PostgreSQL connections/schema explorer, CSV datasets & ingestion, PDF/TXT documents & RAG — `ebc4fec`
  - [x] 15.3–15.5 — Investigation launcher, centerpiece `/investigations/[id]` workspace (7 tabs, timeline/resume, `VerificationPanel`, "Why do you believe this?" drawer) — `aa11c15`
  - [x] 15.6–15.7 — Query History & Provenance (`/history`), Statistical Analysis (`/analysis`), ESLint (`npm run lint`), Vitest (`14/14`), D-01/D-02/D-03/D-04/D-05 audit corrections, and `/api/datasets/` proxy rewrite fix — `faf7196`, `987d6f7`, `9bb4930`, `dd774e4`, `2a05815`, `96b7ca4`

---

## Progress Summary

- **Completed & Tested:** Phases 1–15 (Backend: 220 run, 218 passed, 0 failed, 2 skipped; Frontend: 14/14 Vitest across 3 files, `npm run lint`, `tsc --noEmit`, `next build`, and live Next.js + FastAPI proxy smoke check)
- **Remaining Work (Phase 14 Integration):** Automatic invocation of Phase 14 `verify_investigation_findings` from Phase 12's `investigation_executor.py` (Phase 12 `EVIDENCE_VALIDATION` currently performs lightweight evidence-ID-set validation; Phase 14 verification is available via its dedicated API)
- **Deferred:** Multi-user isolation / RBAC (Phase 16)
- **Pending External Dependency:** Live OpenAI API verification (mocked semantic-verification tests and fallback error handling passed; actual live OpenAI execution remains unverified due to API billing exhaustion)
