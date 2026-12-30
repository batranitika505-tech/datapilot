# DataPilot AI — Architectural Decision Log

This is an append-only log of key architectural and security decisions. Existing decisions are never silently altered; any change is recorded as a new superseding ADR.

---

## ADR-001: Keep Synchronous SQLAlchemy Monolith
- **Date:** 2026-12-29
- **Context:** Phase 3 adds external PostgreSQL connection management and schema discovery to an existing synchronous FastAPI + SQLAlchemy 2.0 + `psycopg` backend.
- **Decision:** Keep synchronous SQLAlchemy (`Session`, `create_engine`, `psycopg`) across Phase 3 services and routers.
- **Reason:** Matches existing `backend/app/database.py` and Alembic setup; avoids mixing sync/async engines or rewriting working dataset services.
- **Alternatives Considered:** Switching to `asyncpg` + `AsyncSession`.
- **Consequences:** Simpler transaction management and testing; FastAPI automatically runs sync route handlers in its threadpool.
- **Status:** Accepted

---

## ADR-002: Strict Separation of Application DB and External Analytical DBs
- **Date:** 2026-12-29
- **Context:** DataPilot needs to store its own metadata while connecting to arbitrary user-registered PostgreSQL databases.
- **Decision:** Keep `backend/app/database.py` exclusively for the DataPilot application database and introduce a separate `ConnectionManager` for external analytical PostgreSQL engines.
- **Reason:** Prevents credential bleed, connection pool exhaustion, or accidental overwrite of internal application state.
- **Alternatives Considered:** Dynamic engine swapping on a shared registry.
- **Consequences:** Clear isolation boundary; each external connection manages its own bounded engine and lifecycle.
- **Status:** Accepted

---

## ADR-003: Fernet Authenticated Encryption-at-Rest for External DB Passwords
- **Date:** 2026-12-29
- **Context:** External PostgreSQL passwords must be stored in the application database so DataPilot can reconnect for testing and schema refreshes, without storing plaintext passwords.
- **Decision:** Add the `cryptography` library and use `cryptography.fernet.Fernet` (AES-128-CBC + HMAC-SHA256) with `DATAPILOT_ENCRYPTION_KEY` supplied via environment configuration.
- **Reason:** Industry-standard authenticated symmetric encryption; detects tampering or wrong keys cleanly via `InvalidToken`.
- **Alternatives Considered:** Stdlib-only encoding/obfuscation (rejected: insecure); external KMS/Vault (deferred: unnecessary infrastructure for initial deployment).
- **Consequences:** Requires adding `cryptography` to `backend/requirements.txt` and configuring `DATAPILOT_ENCRYPTION_KEY` in `.env` when using connection encryption.
- **Status:** Approved by user

---

## ADR-004: Replace Latest Metadata Snapshot Atomically on Refresh
- **Date:** 2026-12-29
- **Context:** Schema refresh needs to detect schema changes and update stored metadata without leaving partial state or building an overly complex versioning platform.
- **Decision:** Store the latest normalized metadata snapshot per connection, replace it atomically inside a single application DB transaction during refresh, update `schema_fingerprint` (SHA-256) and `last_refreshed_at`, and return the computed diff (`added`, `removed`, `changed`).
- **Reason:** Keeps the normalized schema simple and avoids unbounded historical metadata growth while still detecting and reporting schema changes accurately.
- **Alternatives Considered:** Retaining full historical row copies for every refresh.
- **Consequences:** Historical diffs are returned at refresh time and reflected via fingerprint changes; full multi-version history can be added later if needed.
- **Status:** Approved by user

---

## ADR-005: Schema-Aware Table Inspection Lookup
- **Date:** 2026-12-29
- **Context:** `GET /api/connections/{id}/tables/{table}` may encounter tables with the same name in different schemas.
- **Decision:** Support an optional `schema_name` query parameter; if omitted, resolve unambiguously across discovered schemas (or return HTTP `409 Conflict` if multiple schemas contain a table with that name).
- **Reason:** Ergonomic for single-schema `"public"` databases while remaining unambiguous for multi-schema PostgreSQL databases.
- **Alternatives Considered:** Requiring `schema.table` syntax in the path parameter or hardcoding `public`.
- **Consequences:** Clean URL paths with safe disambiguation.
- **Status:** Approved by user

---

## ADR-006: Partial Schema Refresh Preservation & Absent Schema Removal Policy
- **Date:** 2026-12-29
- **Context:** A user's PostgreSQL role may temporarily lose `USAGE` privilege on a previously discovered schema. Deleting all stored metadata before inserting the new snapshot would silently destroy valid metadata for inaccessible schemas.
- **Decision:** Partition refresh into three categories: (1) accessible schemas are replaced with fresh metadata, (2) inaccessible schemas (`is_accessible=False`) that already exist in storage have their prior metadata preserved with `is_accessible=False` and their prior `discovered_at` timestamp retained, and (3) schemas confirmed absent from `pg_namespace` are removed.
- **Reason:** Distinguishes temporary/permission-restricted partial discovery from actual schema deletion while keeping the refresh atomic inside a single transaction.
- **Alternatives Considered:** Wiping all schemas on every refresh (causes data loss on partial discovery); preserving absent schemas forever (causes stale phantom schemas).
- **Consequences:** Preserved inaccessible schemas remain queryable as stale (`is_accessible=False`) until access is restored or the schema is dropped.
- **Status:** Accepted

---

## ADR-007: Dedicated `datapilot_data` Schema & `COPY FROM STDIN` for CSV Ingestion
- **Date:** 2026-12-29
- **Context:** Phase 4 converts uploaded CSV datasets into queryable PostgreSQL tables. These tables must be isolated from DataPilot's internal metadata tables (`public`) and must never be written to Phase 3 read-only external connections.
- **Decision:**
  1. Store imported CSV tables exclusively inside a dedicated `datapilot_data` schema in DataPilot's internal PostgreSQL database.
  2. Use PostgreSQL `COPY ... FROM STDIN WITH (FORMAT CSV, NULL '')` via `psycopg` for bounded-memory bulk loading inside an atomic transaction covering `CREATE TABLE`, `COPY`, row/column validation, and `DatasetImport` lineage persistence.
  3. Use non-destructive versioned table names (`{base_name}_v{version}`) on successful imports and record failures in a separate post-rollback transaction.
- **Reason:** Keeps application metadata separate from user data, leverages PostgreSQL's transactional DDL so failed imports leave zero partial tables, and avoids loading large CSVs into Python memory for row-by-row `INSERT`s.
- **Alternatives Considered:** Writing into `public` (risks table collisions); row-by-row SQLAlchemy `INSERT` (slow and memory-heavy); writing into external Phase 3 connections (violates read-only safety).
- **Consequences:** Requires `datapilot_data` schema creation in Alembic migration; all future NL-to-SQL queries against imported CSVs target `datapilot_data`.
- **Status:** Accepted


---

## ADR-008: PostgreSQL AST Validation (`pglast`) & Dedicated Read-Only Query Execution Role
- **Date:** 2026-12-29
- **Context:** Phase 5 exposes controlled SQL execution (`POST /api/queries/execute`) against DataPilot's managed `datapilot_data` schema and registered external PostgreSQL databases. Regex/keyword blacklists are bypassable, and reusing the application/admin database role or Phase 3 inspection credentials would risk privilege escalation or mutation of application tables.
- **Decision:**
  1. Use `pglast` (wrapping PostgreSQL's `libpg_query`) for structural AST validation allowing only single `SelectStmt` read-only queries and blocking data-modifying CTEs, `SELECT INTO`, locking clauses, and dangerous system functions (`pg_sleep`, file/network/advisory-lock/session/sequence functions).
  2. Enforce database-level isolation for managed queries via a dedicated restricted PostgreSQL role (`datapilot_query_reader` provisioned by `scripts/provision_query_role.sql`, configured via `QUERY_EXECUTION_DATABASE_URL`) granted `USAGE` and `SELECT` only on `datapilot_data` and no privileges on `public`.
  3. Require explicit `execution_username` and `execution_password` on external `DatabaseConnection` records for query execution, never falling back to inspection credentials.
  4. Enforce `default_transaction_read_only=on`, `SET TRANSACTION READ ONLY`, server-side `statement_timeout` (`QUERY_TIMEOUT_SECONDS`), bounded row fetching (`QUERY_MAX_ROWS + 1` to detect truncation), and `Decimal`-as-string JSON serialization, persisting bounded results in `public.query_executions`.
- **Reason:** Provides defense-in-depth where PostgreSQL permissions form the hard security boundary, while AST validation catches disallowed SQL cleanly before execution and `QueryExecution` records provide an audit trail for future NL-to-SQL verification.
- **Alternatives Considered:** Regex-based SQL filtering (fragile and bypassable); reusing `DATABASE_URL` or Phase 3 inspection credentials (insufficient least-privilege isolation); `COUNT(*)` pre-queries (expensive on large tables).
- **Consequences:** Requires `pglast==8.9`, configuring `QUERY_EXECUTION_DATABASE_URL` for managed queries, and supplying dedicated execution credentials on external connections before running queries against them.
- **Status:** Accepted

---

## ADR-009: Phase 5 Security Hardening (Role Isolation, Function Privileges, Payload Bounds & Engine Locking)
- **Date:** 2026-12-29
- **Context:** Audit of Phase 5 identified four hardening gaps: (1) `provision_query_role.sql` lacked `NOBYPASSRLS`, `ALTER ROLE` on existing roles, and `PUBLIC` schema/function revocations; (2) `QUERY_MAX_ROWS` alone did not bound oversized `TEXT`/`JSON` payloads; (3) `RestrictedQueryEnginePool` could create competing engines under concurrent cold-start initialization; and (4) `tests/test_migrations.py` used a fixed scratch database name.
- **Decision:** Enforce `NOBYPASSRLS` and `ALTER ROLE` idempotently, revoke `USAGE` on `public` and `EXECUTE` on functions via global `ALTER DEFAULT PRIVILEGES FOR ROLE <owner> REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC`, enforce `QUERY_MAX_RESULT_BYTES` (UTF-8 JSON bytes) incrementally during cursor fetching before history persistence, serialize engine initialization per target via double-checked locking (`_managed_init_lock`, `_external_init_lock`), and isolate scratch migration databases with per-run UUIDs.
- **Status:** Accepted

---

## ADR-010: Server-Side Cursor Streaming, Owner-Aware Provisioning & Per-Connection Engine Locks
- **Date:** 2026-12-29
- **Context:** Final Phase 5 verification required (1) genuine server-side cursor streaming instead of client-side buffering, (2) owner-aware global default function privilege revocation with explicit `PUBLIC` scope documentation, and (3) per-connection external engine initialization locks.
- **Decision:**
  1. Execute queries via a named `psycopg.ServerCursor` (`dp_q_*`) inside the open read-only transaction, fetching bounded batches until `QUERY_MAX_ROWS` or `QUERY_MAX_RESULT_BYTES` is reached (acknowledging that a single oversized field still allocates memory for that value).
  2. Resolve actual database/schema/current owners dynamically in `scripts/provision_query_role.sql` for global `ALTER DEFAULT PRIVILEGES` and explicitly document that revoking `public` schema `USAGE` and default function `EXECUTE` from `PUBLIC` affects all non-superuser roles unless explicitly granted.
  3. Use per-connection `_external_init_locks` in `RestrictedQueryEnginePool` so initializing one external connection never blocks another.
- **Status:** Accepted

---

## ADR-011: Non-Superuser `NOLOGIN` Schema Owner with `SET LOCAL ROLE` Ingestion & Global Engine Epoch
- **Date:** 2026-12-29
- **Context:** A `NOLOGIN` non-superuser `datapilot_data` owner prevents direct login, so a separate non-superuser application/ingestion login needs controlled permission to create imported tables without inheriting `CREATE` privileges automatically. Additionally, `dispose_all()` needed to invalidate in-flight initializations for previously uncached external connections.
- **Decision:**
  1. Grant the non-superuser ingestion login `WITH INHERIT FALSE, SET TRUE, ADMIN FALSE` membership in the `NOLOGIN` `datapilot_data` owner, and execute `SET LOCAL ROLE <schema_owner>` inside `execute_dataset_import()` before DDL/`COPY`, followed by `RESET ROLE` (or automatic `db.rollback()` restoration on failure).
  2. Add `_external_epoch` in `RestrictedQueryEnginePool`, incremented on `dispose_all()`, checked alongside per-connection `_external_generations` before publishing any external engine.
- **Status:** Accepted

---

## ADR-012: Administrator-Only `datapilot_data` Provisioning, Strict `NOLOGIN` Owner & Pre-Lock Engine Epoch Capture
- **Date:** 2026-12-29
- **Context:** Three subtle security/lifecycle gaps remained: (1) `execute_dataset_import()` had a `CREATE SCHEMA IF NOT EXISTS datapilot_data` fallback, (2) `provision_query_role.sql` could leave a `LOGIN` role as `datapilot_data` owner, and (3) `get_external_engine()` captured `_external_epoch`/`_external_generations` *after* acquiring `_external_init_locks[conn.id]`, allowing a waiting caller with a stale connection snapshot to adopt a newer generation.
- **Decision:**
  1. Remove `CREATE SCHEMA IF NOT EXISTS datapilot_data` from `execute_dataset_import()`; fail safely with `schema_not_provisioned` if absent.
  2. Enforce `NOLOGIN` on `datapilot_data`'s owner in all provisioning branches without silently disabling `LOGIN` on existing schema/DB owners (transferring ownership to `datapilot_data_owner` instead, and rejecting explicit `LOGIN` overrides).
  3. Capture `(_external_epoch, _external_generations[conn.id])` under `_lock` **before** waiting on `_external_init_locks[conn.id]` and re-verify immediately after acquiring it.
- **Status:** Accepted

---

## ADR-013: Name-Scoped Semantic Metadata, Deterministic Retrieval & No Embeddings in Phase 6
- **Date:** 2026-12-29
- **Context:** Phase 6 adds semantic metadata (descriptions, synonyms, metrics, terms, business rules) and question-based context retrieval on top of Phase 3's discovered schema metadata, which deletes and re-inserts `Discovered*` rows on refresh.
- **Decision:**
  1. Key semantic metadata by `(connection_id, schema_name, table_name[, column_name])` rather than `discovered_table_id` FK so user-confirmed metadata survives schema refreshes and can be flagged `is_stale=True` when objects disappear.
  2. Use deterministic token/identifier/synonym/description/FK-proximity ranking and BFS join-path discovery without introducing `pgvector` or external embedding services in Phase 6.
  3. Store metric expressions and business rules strictly as non-executed definitions (with safe structural validation only).
- **Status:** Accepted

---

## ADR-014: OpenAI Responses API Structured Outputs, AST `ParamRef` Binding & `NaturalLanguageQuery` Audit Model
- **Date:** 2026-12-29
- **Context:** Phase 7 requires structured LLM outputs for question interpretation, SQL generation, and result explanation, plus safe parameter binding compatible with Phase 5's `pglast` AST validator and `psycopg.ServerCursor`.
- **Decision:**
  1. Use `openai==3.76.1` `responses.parse` behind a provider-independent `LLMProvider` interface (`backend/app/llm/base.py`).
  2. Represent SQL parameters using PostgreSQL `$1, $2, ...` placeholders (`pglast` `ParamRef` AST nodes) and convert only verified `ParamRef` byte offsets to Psycopg `%s` bindings during restricted execution.
  3. Persist natural-language interactions in `natural_language_queries` referencing `query_executions.id` (`ON DELETE SET NULL`) so clarification/unanswerable requests are also audited without duplicating `QueryExecution`.
- **Status:** Accepted

---

## ADR-015: Immutable Execution Provenance, Fingerprint-Based Schema Versioning, Safe Reruns & Single-User Boundary (Phase 8)
- **Date:** 2026-12-29
- **Context:** Phase 8 requires every manual and NL-to-SQL investigation to remain reproducible and auditable even after connections are modified/deleted, schemas are refreshed, or new CSV dataset versions are imported, while full user authentication is deferred to Phase 16.
- **Decision:**
  1. Introduce a lightweight `Investigation` model (`public.investigations`) for grouping related queries without prematurely implementing Phase 12 orchestration.
  2. Extend `QueryExecution` with immutable execution-time provenance (`connection_snapshot_json`, `schema_fingerprint`, `dataset_provenance_json`, `original_question`, `generated_sql`, `executed_sql`, `had_parameters`, `parameter_count`, `parent_execution_id`, `natural_language_query_id`, `investigation_id`), and change `NaturalLanguageQuery.connection_id` to `ON DELETE SET NULL` so deleting a connection never cascade-deletes historical records.
  3. Capture `schema_fingerprint` (Option 1: fingerprint-only provenance) at execution time rather than duplicating full immutable DDL snapshots on every query. Trade-off: avoids storage/migration bloat and preserves exact schema-version identity across refreshes, while explicitly acknowledging via `schema_snapshot_note` that dropped historical tables/columns cannot be reconstructed from the fingerprint alone.
  4. Resolve `datapilot_data` dataset provenance statically via `pglast` `RangeVar` matching against succeeded `DatasetImport` rows.
  5. Require reruns (`POST /api/queries/{query_id}/rerun`) to create a new `QueryExecution` linked via `parent_execution_id`, revalidate AST and schema references, require explicit re-submission of parameters when `had_parameters=True`, and reject reruns when the live connection no longer exists.
  6. Do not invent fake user-ownership fields before Phase 16; explicitly document the current single-user/local-development boundary.
- **Status:** Accepted

---

## ADR-016: Deterministic On-Demand Visualization Engine Without New Migrations or LLM Calls (Phase 9)
- **Date:** 2026-12-30
- **Context:** Phase 9 requires automatic, traceable visualizations (`line`, `bar`, `scatter`, `histogram`, or `table` fallback) from real PostgreSQL query results for manual queries, NL-to-SQL responses, and reopened/rerun Phase 8 executions.
- **Decision:**
  1. Compute visualizations deterministically from the actual returned `columns` and `rows` (`result_interpretation.py` + `chart_selection.py`) without executing separate SQL queries, adding `pandas` transformations, or requiring LLM calls.
  2. Do not introduce a separate `visualizations` database table or Alembic migration; attach `visualization: VisualizationResponse | None` directly to `QueryExecutionResponse` and `NLSQLAskResponse`, preserving exact `query_execution_id` traceability.
  3. Enforce strict chart bounds (`MAX_CHART_POINTS=500`, `MAX_BAR_CATEGORIES=20`, `MAX_CHART_SERIES=3`, `MAX_CHART_PAYLOAD_BYTES=128KB`), preserve the full returned `rows` table, and fall back safely to `table` (`not_applicable`, `empty`, `unavailable`) without ever failing a successful SQL execution.
- **Status:** Accepted

---

## ADR-017: PostgreSQL `pgvector` Storage, `pypdf` Extraction & `text-embedding-3-small` (1536d) for Document RAG (Phase 10)
- **Date:** 2026-12-30
- **Context:** Phase 10 requires PDF/TXT document upload, page-aware chunking, vector embeddings, PostgreSQL similarity search, and grounded citations without introducing a separate vector database or LangChain/LangGraph.
- **Decision:**
  1. Store `Document` (`public.documents`) and `DocumentChunk` (`public.document_chunks` with `embedding Vector(1536)`) in DataPilot's application PostgreSQL database using `pgvector==0.5.1` and server-side `pgvector` v0.8.1.
  2. Use `pypdf==7.4.2` for page-level PDF extraction (failing explicitly on scanned/empty PDFs) and strict UTF-8 for `.txt` files, with deterministic character-based chunking (`1200` chars, `200` overlap).
  3. Introduce a provider-independent `EmbeddingProvider` backed by `OpenAIEmbeddingProvider` (`text-embedding-3-small`, `1536` dims) and extend `LLMProvider` with `answer_from_documents()` using Pydantic Structured Outputs and deterministic citation validation.
  4. Keep retrieval filtering (`status='ready'`, `embedding_model`, optional `document_ids`/`version`) inside SQL, operating within the current single-user boundary until Phase 16 RBAC.
- **Status:** Accepted

---

## ADR-018: Controlled Service-Based Investigation Orchestration Extending Phase 8 Persistence (Phase 12)
- **Date:** 2026-12-30
- **Context:** Phase 12 requires multi-step investigation routing, planning, dependency execution, checkpoints, and safe resumption without introducing LangGraph, microservices, or duplicate investigation tables.
- **Decision:**
  1. Implement orchestration as explicit deterministic services (`question_router.py`, `investigation_planner.py`, `investigation_executor.py`) inside the existing FastAPI monolith, using strict `InvestigationRoute` and `StepType` enums so the LLM cannot invent executable tools or step types.
  2. Extend Phase 8's existing `Investigation` model (`public.investigations`) and `/api/investigations` router rather than creating a competing investigation system, adding `investigation_steps` and `investigation_step_attempts` (Alembic `00f240f5a3da`).
  3. Execute plan steps sequentially in topological order with checkpoints after plan persistence and each step, bounded retries (`MAX_STEP_ATTEMPTS=2`) for transient errors only, and row-locked (`SELECT FOR UPDATE`) resume with schema/document drift warnings.
- **Status:** Accepted

---

## ADR-019: Approved Python Statistical & ML Tool Registry Without Arbitrary Code Execution (Phase 13)
- **Date:** 2026-12-30
- **Context:** Phase 13 requires statistical analysis and selected ML capabilities (`scipy==1.18.1`, `scikit-learn==1.10.0`) integrated with Phase 12 orchestration while strictly preventing arbitrary Python execution.
- **Decision:**
  1. Expose only 9 approved tools (`descriptive_statistics`, `missing_value_analysis`, `correlation_analysis`, `group_comparison`, `distribution_analysis`, `outlier_detection`, `trend_analysis`, `linear_regression`, `anomaly_detection`) via `analysis_registry.py`; explicitly defer `forecasting` as `unsupported`.
  2. Consume bounded `QueryExecution` results or validated `rows`/`columns` payloads (`analysis_data.py`), enforcing `ANALYSIS_MAX_*` limits and `NaN`/`Inf` sanitization.
  3. Persist methods, parameters, random seeds, sample sizes, missing-value policies, bounded outputs, and limitations in `public.analysis_runs` (`4e2cc39ce92c`) with `ON DELETE SET NULL` FKs.
- **Status:** Accepted

---

## ADR-020: Deterministic-First Evidence Verification with Advisory Semantic Checks (Phase 14)
- **Date:** 2026-12-30
- **Context:** Phase 14 requires persistent findings, evidence linkage, and claim verification across SQL results, visualizations, document chunks, and Phase 13 statistical analyses without allowing LLM semantic judgments to override deterministic truth.
- **Decision:**
  1. Persist `Finding`, `EvidenceRecord`, `FindingEvidence`, and `VerificationRun` (`bdc913b09f65`) scoped to `investigation_id`, with `ON DELETE CASCADE` to investigations and `ON DELETE SET NULL` on optional source FKs (`query_executions`, `analysis_runs`, `documents`, `document_chunks`).
  2. Enforce deterministic verification first (`verify_sql_execution`, `verify_numeric_claim`, `verify_visualization_evidence`, `verify_document_citation`, `verify_statistical_evidence`) so failed SQL, zero-row unsupported claims, numerical/statistical/visualization mismatches, invalid/out-of-scope chunk citations, and unsupported causal claims always govern the final verification status.
  3. Keep `LLMProvider.verify_claim_semantics()` strictly advisory and optional; if disabled or if `LLMProviderError` occurs, deterministic verification completes with `llm_used=False`.
- **Status:** Accepted

---

## ADR-021: Next.js App Router Frontend with Same-Origin Proxy Rewrites (Phase 15)
- **Date:** 2026-12-30
- **Context:** Phase 15 introduces a TypeScript/React/Tailwind/Recharts frontend in `frontend/` integrating with the existing FastAPI backend, which does not configure `CORSMiddleware`.
- **Decision:**
  1. Build the frontend in `frontend/` using Next.js 15 (App Router), strict TypeScript, Tailwind CSS v4, Recharts, and `lucide-react`, keeping all API calls centralized in `frontend/src/lib/api/`.
  2. Proxy `/api/datasets/`, `/api/:path*`, and `/health/:path*` to `BACKEND_URL` (default `http://127.0.0.1:8000`) via `next.config.ts` `rewrites` when `NEXT_PUBLIC_API_BASE_URL` is unset, avoiding unnecessary backend CORS changes while preserving direct-origin configurability.
  3. Enforce strict UI honesty: never persist DB passwords in browser storage, never render document passages as raw HTML, and distinguish investigation completion from explicit Phase 14 verification (`Awaiting Verification`).
- **Status:** Accepted


---

## ADR-022: Phase 16 Authentication, RBAC, User Ownership, and Operational Security
- **Context:** Phases 1–15 operated under a single-user local boundary without authentication or multi-user data isolation.
- **Decision:** Implement Scrypt (`N=2^15, r=8, p=1`) password hashing, opaque SHA-256-hashed sessions stored in `user_sessions` (HttpOnly `datapilot_session` cookie + `X-CSRF-Token` double-submit for browsers, plus `Authorization: Bearer` for API clients), RBAC (`admin`, `analyst`, `viewer`), and nullable `owner_id` (`ON DELETE SET NULL`) across all 11 top-level resource tables (`database_connections`, `datasets`, `documents`, `query_executions`, `natural_language_queries`, `investigations`, `combined_investigations`, `analysis_runs`, `findings`, `evidence_records`, `verification_runs`). Cross-user or unclaimed legacy (`owner_id IS NULL`) resource access returns `404` to avoid enumeration; admins can explicitly claim legacy records via `POST /api/auth/admin/claim-legacy`. Because no email provider is configured, password resets use admin-issued single-use hashed tokens (`with_for_update()`).
- **Status:** Accepted


---

## ADR-023: Phase 17 Evaluation, Benchmarking, and Reliability Framework
- **Context:** Phases 1–16 implemented end-to-end investigation, security, and frontend capabilities, but lacked a unified, versioned benchmark suite with independent ground truth, standardized metrics, and reproducible reports.
- **Decision:** Implement `backend/app/evaluation/` with typed Pydantic models, independently computed Python fixture ground truth (`fixtures.py`), 30 structured benchmark cases across 10 categories (`benchmark_registry.py`), `pglast` AST and numeric-tolerance evaluators (`metrics.py`), a `BenchmarkRunner` reusing existing Phases 5–16 services against isolated `*_test` PostgreSQL schemas, and versioned JSON/Markdown reports under `docs/evaluation/benchmark_results/` without adding database migrations or public unauthenticated evaluation endpoints. Keep `mock` and `live` provider modes strictly separated.
- **Status:** Accepted
