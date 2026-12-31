# DataPilot AI — Changelog

All notable verified changes to the project are documented in this file.

---

## [Phase 18 Completed — n8n Automation Integration] — 2026-12-31

### Added & Verified
- **n8n Infrastructure (`04f50ae`)**: Added pinned `n8nio/n8n:1.88.0` to `docker-compose.yml` (`127.0.0.1:5678`, persistent `n8n_data` volume, `N8N_ENCRYPTION_KEY`, `/healthz` healthcheck), `.env.example`, and `docs/PHASE18_N8N_INTEGRATION_DESIGN.md`.
- **Machine Auth, Models, Migration & APIs (`868dc89`, `180fdd9`)**: Added `automation_credentials`, `metric_monitors`, `automation_idempotency_keys`, and `automation_executions` via Alembic `8eba7e809295_add_phase_18_automation_tables.py`; implemented SHA-256 scoped `dp_auto_...` machine credentials, rotation/revocation/expiry, `MetricMonitor` bounded read-only SQL evaluation, Phase 12+14 investigation trigger & verified report retrieval, durable PostgreSQL idempotency (`200` replay & `409` conflict), SSRF-checked webhook URLs, document ingestion, and execution history in `backend/app/services/automation.py` and `backend/app/api/automation.py`.
- **Workflows & Frontend Console (`5b97c85`)**: Added 3 importable workflows (`n8n/workflows/{scheduled_metric_investigation,document_ingestion,failure_notification}.json`) and Next.js `/automation` console (`frontend/src/app/automation/page.tsx`, `frontend/src/lib/api/automation.ts`).
- **Verification (`180fdd9`)**: Added `tests/test_phase18_automation.py` (unit, SSRF, credential security/IDOR, real PostgreSQL `no_anomaly` & qualifying anomaly E2E with real local HTTP webhook delivery, durable idempotency, document ingestion, and live `datapilot-n8n` container import + restart persistence). Full regression suite: `262` backend tests run (`260` passed, `0` failed, `2` optional live OpenAI skipped), `alembic check` clean, `compileall` clean, frontend `21/21` Vitest + `next lint` + `tsc --noEmit` + `next build` passed.
- **Independent Audit Corrections (`3781318`)**:
  - Added bounded polling loop (`Init Bounded Poll State` → `Retrieve Verified Report` → `Investigation Terminal?` → `Increment Poll Counter` → `Within Poll Budget?` → `Wait 2s Before Repoll` / `Record Polling Timeout`) and terminal outcome branching (`completed`/`partial` vs `failed`/`blocked`/`unanswerable`) in `scheduled_metric_investigation.json`, plus `POST /api/automation/executions/{id}/polling-timeout`.
  - Replaced fixed 24h schedule with 1-minute dispatcher querying `GET /api/automation/monitors/due` (5-field cron + IANA `timezone` via `zoneinfo`).
  - Replaced check-then-act idempotency with atomic PostgreSQL `INSERT ... ON CONFLICT DO NOTHING` + `FOR UPDATE` claiming (`status="in_progress"|"completed"`, `updated_at`, Alembic `e07be28e2bad`), stale claim recovery, and document content SHA-256 hashing (`409` on same filename with different bytes).
  - Hardened `document_ingestion.json` with `headerAuth` webhook authentication, `.pdf`/`.txt` validation, and client-supplied `Idempotency-Key`/`X-Request-Id` propagation.
  - Added secret redaction (`dp_auto_...` → `***`), external failure webhook delivery, and separate notification outcome tracking to `failure_notification.json`.
  - Verified actual workflow execution inside the live `n8nio/n8n:1.88.0` container (`n8n execute`), real PostgreSQL 6-worker concurrency, and restart persistence.
- **Final Source Audit Corrections (P18-01R through P18-07R)**:
  - Fixed `Increment Poll Counter` in `scheduled_metric_investigation.json` to use `{{ $runIndex + 1 }}` and `.first().json` so `max_polls=15` and 120s timeout are genuinely enforced.
  - Implemented standard Vixie cron DOM/DOW OR semantics when both fields are restricted in `cron_matches_datetime()`, with DST transition tests (`America/New_York`).
  - Added `heartbeat_idempotency()`, `_recover_existing_monitor_execution()`, and `_recover_existing_document_execution()` so stale-claim recovery reuses already-persisted executions/documents instead of duplicating side effects.
  - Fixed `ingest_automation_document()` to return HTTP `422` and persist `AutomationExecution(status="failed")` whenever `Document.status != "ready"`.
  - Changed `POST /api/automation/failures` to initialize `notification_status="pending"` (not `"delivered"`).
  - Updated `docs/PHASE18_N8N_SETUP.md` (removed obsolete `DATAPILOT_MONITOR_ID`, documented incoming webhook `headerAuth` and Error Workflow assignment) and `docs/PHASE18_N8N_API_CONTRACT.md`.

---

## [Phase 16 Completion — Redis-Backed Distributed Rate Limiting] — 2026-12-31

### Added & Verified
- **Redis Infrastructure & Config (`e63d84a`)**: Added `docker-compose.yml` with pinned `redis:7.4.2-alpine` (`127.0.0.1:6379:6379`, healthcheck `redis-cli ping`), pinned `redis==8.2.1` in `backend/requirements.txt`, and added `APP_ENV`, `RATE_LIMIT_BACKEND`, `REDIS_URL`, `REDIS_KEY_PREFIX`, and pool/timeout settings in `backend/app/config.py` and `.env.example` (production forbids `RATE_LIMIT_BACKEND="memory"`).
- **Atomic `RedisRateLimiter` & Lifecycle (`backend/app/services/rate_limit.py`, `security.py`, `api/auth.py`, `api/system.py`, `main.py`)**: Implemented an atomic Lua sliding-window algorithm (`TIME` + `ZREMRANGEBYSCORE` + `ZCARD` + `ZADD` + `PEXPIRE`) under namespaced keys `datapilot:ratelimit:<policy>:<identity>`, `Retry-After` headers on `429`, fail-closed HTTP `503` without secret leakage when Redis is unavailable, `auth_rate_limiter.startup()`/`close()` in FastAPI `lifespan`, and `GET /health/ready`.
- **Verification (`tests/test_redis_rate_limiting.py`)**: Added 8 unit, failure, security, and live Docker Redis integration tests (2-worker shared counter across restarts, 24-request concurrent atomicity, `X-Forwarded-For` header spoofing protection, `503` on Redis failure). Full regression suite: `257` backend tests run (`255` passed, `0` failed, `2` optional live OpenAI skipped), `alembic check` clean, `compileall` clean, frontend `21/21` Vitest + `next lint` + `tsc --noEmit` + `next build` passed.

---

## [Remaining Non-OpenAI Phases 1–17 Work Completed] — 2026-12-31

### Added & Verified
- **Phase 16 Ownership & Phase 14 Verification Edge Cases (`06ac934`, `33e8886`)**: Added ownership isolation tests for `/api/connections/{id}/tables/{table}`, `/api/rag/ask`, `/api/investigations/combined`, and `/api/investigations/orchestrate`; added Phase 14 tests for wrong document page, missing chunk IDs, cross-investigation `AnalysisRun` rejection, and PostgreSQL `ON DELETE SET NULL` provenance preservation.
- **Phase 12 Lease Crash Recovery & Automatic Phase 14 Verification (`1db17fd`)**: Added `lease_owner`, `lease_expires_at`, `heartbeat_at` (`alembic/versions/32d796e77d48_add_investigation_lease_and_heartbeat_.py`, `INVESTIGATION_LEASE_TTL_SECONDS=60`) to recover stale `status="running"` investigations and automatically run deterministic Phase 14 verification after eligible Phase 12 investigations.
- **Phase 13 Bounded Forecasting (`1765c53`)**: Added `backend/app/services/forecasting_analysis.py` (`naive`, `moving_average`, `exponential_smoothing`, chronological train/test split, MAE/RMSE/WAPE/MAPE, horizon `1..24`), wired it into `analysis_registry`, `analysis_execution`, `question_router`, `investigation_executor`, and `/analysis` UI.
- **Phase 15 Playwright E2E & Responsive Coverage (`d7e0a58`)**: Added `frontend/playwright.config.ts`, `frontend/e2e/datapilot.spec.ts`, and `scripts/run_e2e_backend.py` covering auth, CSRF, CSV upload, documents/RAG, investigations, forecasting UI, and Desktop/Tablet/Mobile viewports (`3/3` passed).
- **Automated Backup & Recovery (`cef0b7e`)**: Added `backend/app/services/backup.py`, `scripts/backup_datapilot.py`, and `tests/test_backup_and_recovery.py` (`pg_dump --format=custom`, `data/uploads` + `data/documents` archive, SHA-256 verification, retention pruning, secret redaction, and disposable DB `pg_restore` verification).
- **Expanded Deterministic Retrieval & Cross-Phase Verification (`9b43177`)**: Expanded `tests/test_phase17_retrieval_improvement.py` for version superseding, conflicting passages, owner isolation, and candidate-pool bounds; verified `249` backend tests (`247` passed, `0` failed, `2` optional live OpenAI skipped), `21/21` frontend Vitest, `next lint`, `tsc --noEmit`, `next build`, `3/3` Playwright E2E, `alembic check`, and `compileall`. Noted environment blocker for `REM-07`: `redis-server` / Python `redis` not installed, so `InMemoryRateLimiter` is retained.

---

## [Phase 17 Completed — Evaluation, Reliability, Benchmarking and Quality Assurance] — 2026-12-31

### Added
- **Evaluation Design & 30-Case Benchmark** (`docs/PHASE17_EVALUATION_RELIABILITY_DESIGN.md`, `ADR-023`, `backend/app/evaluation/`, `147eb34`): Built versioned (`1.0.0`) benchmark across 10 categories (`sql_aggregation`, `sql_join`, `sql_filtering`, `sql_datetime`, `complex_multitable`, `ambiguous`, `unanswerable`, `document_retrieval`, `combined_investigation`, `security_rejection`) with independently calculated Python fixture ground truth (`fixtures.py`).
- **Metrics, Runner, CLI & Baseline Report** (`metrics.py`, `runner.py`, `report_generator.py`, `cli.py`, `docs/evaluation/benchmark_results/baseline_mock.{json,md}`, `a5ccd94`): Implemented AST query accuracy (`pglast`), numeric tolerance/unordered SQL comparison, `Precision@K`/`Recall@K`/`MRR`, citation validity, deterministic faithfulness, chart alignment, monotonic latency stats, honest `LLMUsage` token/cost reporting, and baseline comparison.
- **Automated & Reliability Tests** (`tests/test_phase17_evaluation_metrics.py`, `tests/test_phase17_benchmark_and_reliability.py`, `4c66c46`): Verified metric edge cases, 30-case reproducibility, scratch schema cleanup, concurrent isolated benchmark runs, and non-retryable billing quota handling.
- **Independent Audit Corrections (`4294522`, `8e79441`)**: Renamed `ast_structural_match` and `deterministic_faithfulness_rate` for metric honesty, fixed `Precision@K` denominator (`k`) and empty-relevant handling (`eligible=False`), filtered `comb_01` citation assessment to `cited_chunk_ids` (`4/4` in preserved `baseline_mock_v2`), scoped `finding_evidence`/`document_chunks` cleanup strictly to run `owner_id`, added 13 focused audit regression tests (`240` backend tests run: `238` passed, `0` failed, `2` skipped).
- **Retrieval Precision Improvement & 36-Question Benchmark (`bcb79e2`, `aeaceb7`)**: Added PostgreSQL `pgvector` + `ts_rank_cd` FTS hybrid retrieval, deterministic lexical/code-token reranking, and calibrated relevance threshold (`RAG_MIN_RELEVANCE_SCORE=0.18`) in `document_retrieval.py` & `config.py`. On the new 36-question passage-level benchmark (`retrieval_benchmark.py`), improved `PrecisionAmongReturned@3` (`PAR@3`) from `0.3555` to `0.8611` while preserving conventional `P@3=0.3555`, `Recall@3=0.9056`, and `MRR=1.0000`, improving `nDCG@3` from `0.9176` to `0.9246`, and raising no-answer rejection from `0.0%` to `100.0%` (`6/6`).
- **Final Retrieval Audit Corrections (`retrieval_final_audit.{json,md}`)**: Separated conventional `Precision@K` (`relevant_in_top_K / K`) from `PrecisionAmongReturned@K` (`relevant_in_top_K / min(K, len(retrieved))`), fixed dotted version tokenization (`v1.2` vs `v1.3`) in `_TOKEN_RE`, verified Phase 16 `owner_id`/scope/version/model filters and `insufficient_evidence` behavior in PostgreSQL (`244` backend tests run: `242` passed, `0` failed, `2` skipped).

---

## [Phase 16 Completed — Authentication, Authorization, User Ownership, and Operational Security] — 2026-12-31

### Added
- **Design & Architecture** (`docs/PHASE16_AUTHENTICATION_AUTHORIZATION_DESIGN.md`, `ADR-022`, `b3b76d6`): Defined Scrypt password hashing, HttpOnly cookie + CSRF double-submit + Bearer token session authentication, RBAC (`admin`, `analyst`, `viewer`), and `owner_id` isolation across all 11 top-level resource tables.
- **Auth Models, Ownership Columns & Migration** (`backend/app/models/auth.py`, `backend/app/config.py`, Alembic `3574526b3a92`, `8cbafb2`): Added `users`, `user_sessions`, `password_reset_tokens`, and `security_audit_logs` plus nullable indexed `owner_id` (`ON DELETE SET NULL`) on all 11 top-level resource tables and owner-scoped uniqueness (`uq_database_connections_owner_name`, `uq_documents_owner_filename_version`).
- **Auth Services, Dependencies, Rate Limiter & Admin CLI** (`backend/app/services/security.py`, `backend/app/services/auth.py`, `backend/app/api/deps.py`, `backend/app/api/auth.py`, `scripts/bootstrap_admin.py`, `487ccd6`, `ba35f25`): Implemented `/api/auth/*` endpoints, `InMemoryRateLimiter`, `SecurityAuditLog` recording, admin legacy-claim (`POST /api/auth/admin/claim-legacy`), single-use `with_for_update()` password reset tokens, and `bootstrap_admin.py`.
- **Backend RBAC & Ownership Enforcement** (`5fc5c98`): Enforced `get_current_user` / `require_analyst_or_admin` / `require_admin` and `owner_id` filtering across all routers and services, returning `404` on cross-user or unclaimed legacy access; fixed `uq_documents_owner_filename_version` concurrent retry detection.
- **Frontend Auth & Protected Routes** (`bfe8584`): Added `AuthProvider`, `/login`, `/register`, `/reset-password`, `/admin` security console, `ApplicationShell` user/role/sign-out integration, `credentials: "include"` + automatic `X-CSRF-Token` + `401` redirect handling in `client.ts`, and `DocumentChunkListResponse` unwrapping in `documents.ts`.
- **Security & Regression Testing** (`tests/test_phase16_auth_and_isolation.py`, `tests/test_migrations.py`, `frontend/src/test/auth.test.tsx`, `584fa50`): Verified 2-user IDOR isolation across all 11 resource types and child endpoints, RBAC, CSRF, rate limiting, disabled users, reset-token single-use, and migration upgrade/downgrade (`225` backend tests run: `223` passed, `0` failed, `2` skipped; `21/21` frontend Vitest passed).
- **Independent Audit Follow-up (`692ae5e`, `9e0b554`)**: Added transaction-safe `FOR UPDATE` administrator lockout protection (blocking self-demotion, self-deactivation, and removing the last active admin), documented manual PostgreSQL/`DATAPILOT_ENCRYPTION_KEY` backup/recovery and `InMemoryRateLimiter` per-process limitations, and added nested-resource isolation tests (`DocumentChunk`, `DatasetImport`, `InvestigationStep`, `InvestigationStepAttempt`, `FindingEvidence`, `AnalysisRun`, `VerificationRun` foreign-ID payloads; `227` backend tests run: `225` passed, `0` failed, `2` skipped).

---

## [Phase 15 Completed — Complete Frontend] — 2026-12-30

### Added
- **Frontend Architecture & Design** (`docs/PHASE15_FRONTEND_DESIGN.md`, `ADR-021`, `acf6748`): Established Next.js 15 (App Router) + React 19 + strict TypeScript + Tailwind CSS + Recharts application in `frontend/` with same-origin `/api/*` and `/health/*` proxy rewrites to FastAPI (`987d6f7`).
- **Application Foundation & Shared Components** (`76981cd`): Built `ApplicationShell`, `PageHeader`, `StatusBadge`, `LoadingState`/`EmptyState`/`ErrorState`, centralized `apiFetch` client (`NEXT_PUBLIC_API_BASE_URL`), `SQLViewer`, `ResultsTable`, `VisualizationPanel`, and `StatisticalAnalysisPanel`.
- **Overview, Data Sources & Documents** (`ebc4fec`): Built `/` overview dashboard, `/data-sources` (encrypted PostgreSQL connections, schema/column/FK browser, safe 25-row table preview, CSV upload & `datapilot_data` ingestion), and `/documents` (PDF/TXT upload, version/chunk inspection, grounded RAG Q&A).
- **Investigation Workspace & Verification UX** (`aa11c15`): Built `/investigations` launcher/list and `/investigations/[id]` centerpiece workspace with 7 tabs (`Findings`, `SQL`, `Data`, `Visualizations`, `Analysis`, `Evidence`, `Verification`), step-based `InvestigationTimeline` with resume support, `VerificationPanel`, and the `"Why do you believe this?"` traceability drawer (`WhyBelieveDrawer`).
- **History, Analysis & Tests** (`faf7196`): Built `/history` (provenance inspection & safe reruns), `/analysis` (9 approved statistical/ML tools), and Vitest + React Testing Library coverage.
- **Phase 15 Audit Corrections (`9bb4930`, `dd774e4`, `2a05815`, `96b7ca4`)**:
  - **D-01 (`SchemaBrowser.tsx`, `types.ts`):** Removed non-existent `DiscoveredTableSummary.column_count` (`undefined cols`) and `incoming_relationships`; displayed `table_type` and actual `tableDetail.columns.length`.
  - **D-02 (`backend/app/schemas/orchestration.py`, `investigation_executor.py`, `investigations/[id]/page.tsx`):** Persisted `clarification_questions` & `limitations` in `Investigation.report_payload_json` for `clarification_required`/`unanswerable` routes, exposed `summary`, `clarification_questions`, `limitations`, `source_drift_warnings`, `cited_chunk_ids`, and `error_message` in `GET /api/investigations/{id}/plan`, and rendered them across reload/history navigation.
  - **D-03 (`queries.ts`, `history/page.tsx`):** Corrected `QueryRerunRequest.parameters` typing to scalar JSON array (`SQLParamScalar[]`) and added validated JSON parameter input when `rerun_eligibility.requires_parameters` is true.
  - **D-04, D-05 & API Reliability (`eslint.config.mjs`, `client.ts`, `documents/page.tsx`, `schema-browser.test.tsx`, `workspace-and-history.test.tsx`):** Configured `npm run lint` (`0` warnings/errors), expanded Vitest suite from `6` to `14` passing tests, added bounded `AbortController` timeout (`120s` default) to `apiFetch`, and added optional document title input on upload.

---

## [Phase 14 Completed — Evidence and Verification Engine] — 2026-12-30

### Added
- **Design & Audit** (`docs/PHASE14_INITIAL_AUDIT.md`, `docs/PHASE14_EVIDENCE_VERIFICATION_DESIGN.md`, `ADR-020`, `aab96d0`): Defined deterministic-first evidence verification where advisory LLM checks can never override deterministic failures.
- **Persistent Verification Models & Migration** (`backend/app/models/evidence_verification.py`, `backend/app/models/__init__.py`, Alembic `bdc913b09f65`, `8bcdf64`): Added `Finding`, `EvidenceRecord`, `FindingEvidence`, and `VerificationRun` with `ON DELETE CASCADE` / `ON DELETE SET NULL` foreign keys.
- **Deterministic Verification, Claim Decomposition & Advisory LLM Check** (`backend/app/services/evidence_verification.py`, `claim_verification.py`, `backend/app/schemas/verification.py`, `backend/app/llm/openai_provider.py`, `backend/app/llm/prompts/claim_verification.py`, `e56e955`): Implemented SQL, numeric tolerance, visualization alignment, document chunk citation/scope, and Phase 13 `AnalysisRun` statistical/causality verification, plus atomic claim decomposition and optional `verify_claim_semantics`.
- **Verification APIs & Tests** (`backend/app/api/findings.py`, `backend/app/api/investigations.py`, `tests/test_phase14_evidence_and_verification.py`, `tests/test_migrations.py`, `37bc2df`, `77f8bbc`): Added `POST /api/investigations/{id}/verify`, `GET /api/investigations/{id}/verification`, and `GET /api/findings/{id}[/evidence|/verification]`, plus unit, integration, scope-isolation, stale-source, `ON DELETE SET NULL`, and migration tests (focused Phase 14: 3 passed, 0 failed; full suite: 219 run, 217 passed, 0 failed, 2 skipped under `RUN_LIVE_OPENAI_TESTS=1` opt-in).
- **Audit Fixes & Remaining Limitations** (`77f8bbc`): Fixed percentage-change baseline/current validation against SQL evidence, stale-source `partially_supported` status resolution, completed-record preference in default finding derivation, and lazy `OpenAIProvider` initialization for semantic verification. Phase 14 verification is invoked via its dedicated API (automatic invocation from Phase 12 `investigation_executor.py` remains future work), and live OpenAI semantic verification remains unverified due to API billing exhaustion.

---

## [Phase 13 Completed — Python Statistical Analysis & Machine Learning] — 2026-12-30

### Added
- **Design, Dependencies & Limits** (`docs/PHASE13_STATISTICAL_ANALYSIS_DESIGN.md`, `backend/requirements.txt`, `backend/app/config.py`, `cbde978`): Pinned `scipy==1.18.1` and `scikit-learn==1.10.0`; added `ANALYSIS_MAX_INPUT_ROWS`, `ANALYSIS_MAX_INPUT_COLUMNS`, `ANALYSIS_MAX_CORRELATION_COLUMNS`, `ANALYSIS_MAX_HISTOGRAM_BINS`, `ANALYSIS_MAX_EXAMPLES`, `ANALYSIS_MAX_FEATURES`, and `ANALYSIS_MAX_RESULT_BYTES`.
- **Approved Tool Registry, Validation & Data Loader** (`backend/app/schemas/analysis.py`, `analysis_registry.py`, `analysis_validation.py`, `analysis_data.py`, `e8ea6e1`): Enforced 9 approved tools, strict column/type/bounds validation, `NaN`/`Inf` sanitization, bounded `QueryExecution` consumption, and explicit `deferred_capability` rejection for `forecasting` (no `eval()`/`exec()`).
- **Core Statistical & ML Implementations** (`backend/app/services/statistical_analysis.py`, `advanced_analysis.py`, `d3cfd9c`): Implemented descriptive statistics, missing-value analysis, Pearson/Spearman correlation, group comparisons (Welch's t, Mann-Whitney U, ANOVA, Kruskal-Wallis), distribution analysis, IQR/Z-score outlier detection, linear trend analysis, OLS linear regression (with train/test split for `n >= 20`), and deterministic Isolation Forest anomaly detection.
- **Persistence, API & Phase 12 Integration** (`backend/app/models/analysis_run.py`, Alembic `4e2cc39ce92c`, `analysis_execution.py`, `backend/app/api/analysis.py`, `question_router.py`, `investigation_planner.py`, `investigation_executor.py`, `0a758da`, `fa9d24c`): Added `POST /api/analysis/run`, `GET /api/analysis/{analysis_id}`, `AnalysisRun` provenance persistence, and active `statistical_analysis` routing/planning/execution in Phase 12 orchestration.

---

## [Phase 1–12 Final Consistency & Partial-Evidence Audit] — 2026-12-30

### Fixed & Synchronized
- **Deterministic Concurrent-Resume Handshake (`717f066`)** (`tests/test_phase12_orchestration_and_recovery.py`, `docs/PHASE12_INVESTIGATION_ORCHESTRATION_DESIGN.md`): Replaced timing-sensitive barrier test with a deterministic two-event handshake (`owner_in_flight` / `challenger_checked`) proving one concurrent session completes (`sql_calls == 1`) while the contesting session receives `InvestigationConflictError` (`409`); documented the interrupted-running-investigation limitation.
- **Phase 12 Partial Document Fallback (`fa1c068`)** (`backend/app/services/investigation_planner.py`, `investigation_executor.py`, `tests/test_phase12_orchestration_and_recovery.py`): In `combined_sql_documents` plans, when `sql_exec` fails while `doc_retrieve` succeeds with chunks, `compare` is `skipped` and `ev_validate` + `report` produce a `partially_completed` grounded document report (without fabricating SQL evidence); when both fail, `ev_validate` and `report` are `blocked` and status is `failed`.
- **Documentation & Tracker Synchronization** (`PROJECT_TRACKER.md`, `CURRENT_STATE.md`, `CHANGELOG.md`, `README.md`, `docs/PHASE12_INVESTIGATION_ORCHESTRATION_DESIGN.md`): Reconciled stale Phase 9/10 headers so all docs consistently reflect Phases 1–12 implemented and verified (mocked OpenAI + PostgreSQL/`pgvector`), Phase 13+ as future work, and live OpenAI verification as pending API billing credits.

---

## [Phase 11 & 12 Independent Audit & Corrections] — 2026-12-30

### Fixed & Verified
- **Phase 11 NL-SQL Configuration Partial-Failure Handling** (`backend/app/services/combined_investigation.py`, `tests/test_phase11_combined_investigation.py`): Caught `NLSQLConfigurationError` and `NLSQLValidationError` inside `run_combined_investigation` so document evidence is preserved (`status="partial"`) rather than failing with HTTP 500; added explicit Scenario B regression tests (SQL fails + documents succeed).
- **Phase 12 Exclusive Concurrent Resume Ownership & Step Error Handling** (`backend/app/services/investigation_executor.py`, `backend/app/api/investigations.py`, `tests/test_phase12_orchestration_and_recovery.py`): Atomically claimed `Investigation.status="running"` under PostgreSQL `SELECT ... FOR UPDATE` before releasing the transaction lock, returning HTTP `409 Conflict` (`InvestigationConflictError`) to competing concurrent resume requests; caught `NLSQLConfigurationError`/`NLSQLValidationError` inside `SQL_INVESTIGATION`; verified completed-step reuse, two-session concurrent resume on an incomplete investigation, and real PostgreSQL `ALTER TABLE` schema drift detection.

---

## [Phase 12 Completed — Investigation Planner & Controlled Orchestration] — 2026-12-30

### Added
- **Design & ADR** (`docs/PHASE12_INVESTIGATION_ORCHESTRATION_DESIGN.md`, `ADR-018` in `DECISIONS.md`): Defined controlled service-based orchestration extending Phase 8 `Investigation` without LangGraph or autonomous multi-agent frameworks.
- **Question Routing & Validated DAG Planning** (`backend/app/schemas/orchestration.py`, `backend/app/services/question_router.py`, `investigation_planner.py`, `backend/app/llm/base.py`): Added strict `InvestigationRoute` and `StepType` enums, Phase 13 statistical capability limitation reporting, and DAG validation (cycles, missing dependencies, duplicate keys, max 8 steps, max depth 6, source availability).
- **Models, Migration, Executor, Checkpoints & Recovery** (`backend/app/models/investigation.py`, `investigation_step.py`, Alembic `00f240f5a3da`, `backend/app/services/investigation_executor.py`, `backend/app/api/investigations.py`): Added `InvestigationStep` and `InvestigationStepAttempt`, sequential dependency execution, bounded transient retries (`MAX_STEP_ATTEMPTS=2`), `POST /api/investigations/orchestrate`, `GET /api/investigations/{id}/plan`, and `POST /api/investigations/{id}/resume` with `SELECT FOR UPDATE` and schema/document drift detection.
- **Tests** (`tests/test_phase12_routing_and_planning.py`, `test_phase12_orchestration_and_recovery.py`, `test_migrations.py`): Verified 11 routing cases, 12 planning cases, retries, checkpoints, source drift, concurrent resume, and `00f240f5a3da` upgrade/downgrade/check.

---

## [Phase 11 Completed — Combined Database + Document Investigation] — 2026-12-30

### Added
- **Design** (`docs/PHASE11_COMBINED_INVESTIGATION_DESIGN.md`): Defined typed evidence structures, deterministic SQL + document comparison, grounded synthesis, `ON DELETE SET NULL` persistence, and partial-failure semantics.
- **Evidence Schemas, Comparison & LLM Synthesis** (`backend/app/schemas/combined_investigation.py`, `backend/app/services/evidence_comparison.py`, `backend/app/llm/prompts/combined_investigation.py`, `backend/app/llm/base.py`, `openai_provider.py`): Implemented `EvidenceItem`, deterministic temporal/group/contradiction checks (`compare_sql_and_document_evidence`), and `CombinedSynthesisOutput` Structured Outputs.
- **Model, Migration, Service & APIs** (`backend/app/models/combined_investigation.py`, Alembic `41c1dca2815f`, `backend/app/services/combined_investigation.py`, `backend/app/api/investigations.py`): Added `POST /api/investigations/combined` and `GET /api/investigations/combined/{combined_id}` coordinating Phase 7 NL-to-SQL and Phase 10 `pgvector` retrieval with strict SQL-ID/chunk-ID validation and causality-claim enforcement.
- **Benchmark & Migration Tests** (`tests/test_phase11_combined_investigation.py`, `tests/test_migrations.py`): Verified all 20 NovaLab combined investigation scenarios and `41c1dca2815f` upgrade/downgrade/check.

---

## [Phase 10 Independent Audit & Corrections] — 2026-12-30

### Fixed & Added
- **Embedding & Retrieval Consistency** (`backend/app/services/document_ingestion.py`, `document_retrieval.py`, `tests/test_embedding_and_pgvector.py`): Enforced 1536-dim storage compatibility (`EMBEDDING_STORAGE_DIMENSIONS = 1536`) and `validate_embedding_vectors` checks on both ingested chunk embeddings and query embeddings; fixed `document_ids=[]` to return `[]` instead of broadening retrieval to all documents.
- **Concurrent Versioning, Unlink Logging & Config Validation** (`backend/app/services/document_ingestion.py`, `document_storage.py`, `backend/app/config.py`, `tests/test_documents_and_rag_api.py`): Added bounded `IntegrityError` retry loop for concurrent uploads of the same filename, added warning logging on `OSError` during stored-file deletion, and validated `DOCUMENT_CHUNK_OVERLAP < DOCUMENT_CHUNK_SIZE` in `Settings`.
- **pgvector HNSW Cosine Index** (`backend/app/models/document_chunk.py`, Alembic `0a273f03d535`, `tests/test_migrations.py`): Added `ix_document_chunks_embedding_hnsw` (`USING hnsw (embedding vector_cosine_ops)`) matching `cosine_distance(...)` queries.
- **Documentation** (`docs/PHASE10_DOCUMENT_INGESTION_RAG_DESIGN.md`, `CURRENT_STATE.md`, `PROJECT_TRACKER.md`, `CHANGELOG.md`): Documented HNSW index, non-atomic DB/filesystem deletion behavior, prompt-delimiter residual limitations, and verified 193-test suite (`191 passed, 0 failed, 2 skipped`).

---

## [Phase 10 Completed — Document Ingestion & Grounded RAG] — 2026-12-30

### Added
- **Design & ADR**: `docs/PHASE10_DOCUMENT_INGESTION_RAG_DESIGN.md` and `ADR-017` in `DECISIONS.md` defining local document storage, `pypdf` page-aware extraction, deterministic chunking, `pgvector` storage, scoped cosine retrieval, and grounded citation validation.
- **Models, Config & Migration** (`backend/app/models/document.py`, `document_chunk.py`, `backend/app/config.py`, `.env.example`, Alembic `fbf7cd1dd885`): Added `documents` and `document_chunks` tables with `pgvector` `Vector(1536)` embedding column and HNSW cosine index (`pgvector` v0.8.1 on PostgreSQL 18.4, `pypdf==7.4.2`, `pgvector==0.5.1`).
- **Storage, Extraction, Chunking & Embeddings** (`backend/app/services/document_storage.py`, `document_extraction.py`, `document_chunking.py`, `embedding_service.py`, `document_ingestion.py`): Streaming `.pdf`/`.txt` upload with SHA-256 versioning and compensating rollback cleanup, page-aware PDF/TXT extraction, deterministic chunking with overlap, and `OpenAIEmbeddingProvider` with batching and vector validation.
- **Retrieval, Grounded RAG & APIs** (`backend/app/services/document_retrieval.py`, `rag_service.py`, `backend/app/llm/prompts/rag_answer.py`, `backend/app/api/documents.py`, `rag.py`): Implemented `/api/documents` CRUD/versions/chunks/ask endpoints and `/api/rag/ask` with scoped `pgvector` cosine search, `<document_evidence>` prompt-injection isolation, `RAGAnswerOutput` Structured Outputs, strict citation filtering, and `insufficient_evidence` fallback.
- **Tests** (`tests/test_document_extraction_and_chunking.py`, `test_embedding_and_pgvector.py`, `test_documents_and_rag_api.py`, `test_phase10_rag_benchmark.py`, `test_migrations.py`): Verified extraction/chunking, `pgvector` cosine ranking & scoping, API upload/versioning/delete/RAG security, `fbf7cd1dd885` upgrade/downgrade, and a 7-question retrieval benchmark.

---

## [Phase 9 Completed — Automatic Visualizations] — 2026-12-30

### Added
- **Design & ADR**: `docs/PHASE9_AUTOMATIC_VISUALIZATIONS_DESIGN.md` and `ADR-016` in `DECISIONS.md` defining deterministic on-demand chart selection without new migrations or LLM calls.
- **Result Interpretation & Chart Selection** (`backend/app/schemas/visualization.py`, `backend/app/services/result_interpretation.py`, `backend/app/services/chart_selection.py`): Column classification (numeric, temporal, categorical, identifier/free-text exclusion), deterministic selection (`line`, `bar`, `scatter`, `histogram`, `table` fallback), compatibility validation, bounded limits (`MAX_CHART_POINTS=500`, `MAX_BAR_CATEGORIES=20`, `MAX_CHART_PAYLOAD_BYTES=128KB`), methodology, and grounded pattern summaries.
- **Pipeline Integration** (`backend/app/schemas/query.py`, `nl_sql.py`, `backend/app/services/query_execution.py`, `nl_sql.py`, `backend/app/api/queries.py`): Attached `visualization` to `POST /api/queries/execute`, `GET /api/queries/{query_id}`, `POST /api/queries/{query_id}/rerun`, and `POST /api/nl-sql/ask` with exact `source_query_execution_id` traceability.
- **Tests** (`tests/test_result_interpretation.py`, `tests/test_chart_selection.py`, `tests/test_phase9_visualizations_api.py`): Verified column classification, chart data correctness, edge cases, safety fallbacks, and real PostgreSQL API integration.

---

## [Optional Live OpenAI Test Behavior] — 2026-12-30

### Updated
- **Billing-exhaustion skip guard on opt-in live tests** (`tests/test_llm_provider.py`, `tests/test_phase7_benchmark.py`, `tests/test_nl_sql_api_and_security.py`): Updated `test_optional_live_openai_smoke` and `test_optional_live_openai_end_to_end_novalab` (`RUN_LIVE_OPENAI_TESTS=1`) to skip explicitly only when the live API returns `billing_quota_exceeded` (while preserving `status="failed"` persistence in the application and continuing to fail on auth, model, validation, or DB errors). Mocked integration tests: verified; billing exhaustion: correctly handled; live API integration: pending successful API billing.

---

## [Phase 8 Final Corrections & Limitation Management] — 2026-12-29

### Fixed & Clarified
- **Non-retryable OpenAI billing quota handling** (`backend/app/llm/openai_provider.py`, `tests/test_llm_provider.py`): Classified `RateLimitError` with `credit_balance_exhausted`, `insufficient_quota`, or `billing_hard_limit_reached` as `billing_quota_exceeded` and raised immediately without unnecessary retries.
- **Secret-safety & schema-note regression tests** (`tests/test_phase8_query_history_and_reproducibility.py`): Added `test_phase8_endpoints_never_expose_secrets_and_reject_invalid_ids` and verified `schema_snapshot_note` persistence across schema refreshes.
- **Outstanding Limitations & Deferred Guarantees**: Synchronized `README.md`, `ARCHITECTURE.md`, `CURRENT_STATE.md`, `PROJECT_TRACKER.md`, `DECISIONS.md`, and `docs/PHASE8_QUERY_HISTORY_DESIGN.md` to clearly distinguish implemented/tested behavior from Phase 16 multi-user isolation, fingerprint-only schema provenance, and pending OpenAI billing verification.

---

## [Phase 8 Completed — Query History & Reproducibility] — 2026-12-29

### Added
- **Design & ADR**: `docs/PHASE8_QUERY_HISTORY_DESIGN.md` and `ADR-015` in `DECISIONS.md` defining immutable execution provenance, fingerprint-based schema versioning, static `datapilot_data` dataset provenance, safe reruns, and the single-user boundary prior to Phase 16 authentication.
- **Data Model & Migration** (`backend/app/models/investigation.py`, `query_execution.py`, `natural_language_query.py`, Alembic `19d5e7bdd298`): Added `investigations` table, provenance/rerun columns on `query_executions` (`investigation_id`, `parent_execution_id`, `natural_language_query_id`, `query_source`, `original_question`, `generated_sql`, `executed_sql`, `had_parameters`, `parameter_count`, `connection_snapshot_json`, `schema_fingerprint`, `schema_snapshot_note`, `dataset_provenance_json`, `result_size_bytes`), and updated `natural_language_queries.connection_id` to `ON DELETE SET NULL`.
- **Provenance Capture, History Filtering, Investigations & Safe Reruns** (`backend/app/services/query_execution.py`, `backend/app/services/investigation.py`, `backend/app/services/nl_sql.py`, `backend/app/api/queries.py`, `backend/app/api/investigations.py`): Lightweight `GET /api/queries/history` with `load_only` and filters (`connection_id`, `investigation_id`, `status`, `query_source`, `dataset_id`, `start_date`, `end_date`), `GET /api/queries/{query_id}` with `rerun_eligibility`, `POST /api/queries/{query_id}/rerun`, and `/api/investigations` CRUD/query listing.
- **Acceptance & Migration Tests** (`tests/test_phase8_query_history_and_reproducibility.py`, `tests/test_migrations.py`): Verified all 7 Phase 8 acceptance scenarios and `19d5e7bdd298` upgrade/downgrade/row-preservation checks.

---

## [Phase 7 Final SQL Validation & Closure] — 2026-12-29

### Fixed
- **Scope-aware CTE & derived-subquery projected-column validation** (`backend/app/services/generated_sql_validation.py`): Replaced flat global visitor logic with recursive lexical-scope resolution (`_resolve_select_stmt`), resolving `SELECT *` and `alias.*` against discovered table columns, tracking chained CTEs and explicit CTE/subquery column aliases, and validating `sub.col` against derived-subquery projected columns (including nested subqueries and subqueries containing CTEs). Unaliased expression projections without inferable output names fall back conservatively to PostgreSQL execution.
- **Projection regression tests** (`tests/test_nl_sql_api_and_security.py`): Added `test_cte_projection_validation` and `test_derived_subquery_projection_validation` covering `SELECT *`, `o.*`, chained CTEs, explicit aliases, nested derived subqueries, subqueries with CTEs, and nonexistent column rejection.
- **Live OpenAI smoke test status**: Not run (no `OPENAI_API_KEY` configured in `.env`); verified mocked provider unit tests and full PostgreSQL integration/benchmark suite.

---

## [Phase 7 Independent Audit & Corrections] — 2026-12-29

### Fixed
- **CTE & subquery schema-reference validation** (`backend/app/services/generated_sql_validation.py`): Removed the broad `or collector.cte_names` bypass so unqualified unknown columns on base tables are still rejected when CTEs are present, while tracking CTE output columns (`cte_output_cols`) and subquery aliases (`visit_RangeSubselect`).
- **Response status & explanation-failure handling** (`backend/app/schemas/nl_sql.py`, `backend/app/services/nl_sql.py`): Standardized success status to `"completed"`, exposed `relevant_tables`, `relevant_columns`, `assumptions`, and `limitations` on `NLSQLAskResponse`, and preserved successful `QueryExecution` records with an explicit explanation-failure notice and limitation when `explain_results` fails.
- **Expanded verification & benchmark** (`tests/test_llm_provider.py`, `tests/test_migrations.py`, `tests/test_nl_sql_api_and_security.py`, `tests/test_phase7_benchmark.py`): Added optional skipped-by-default live OpenAI smoke test, isolated `b2a5a8399cea` upgrade/downgrade/check migration test, parameter/CTE/cross-connection/prompt-injection/truncation/explanation-failure tests, and expanded the NovaLab benchmark to 29 distinct questions covering all 28 categories.

---

## [Phase 7 Completed — Natural Language to SQL] — 2026-12-29

### Added
- **Design & ADR**: `docs/PHASE7_NL_SQL_DESIGN.md` and `ADR-014` in `DECISIONS.md` defining provider abstraction, structured outputs, deterministic date resolution, `$N` -> `%s` AST-offset parameter binding, schema-grounded validation, and bounded correction retries.
- **LLM Provider Layer** (`backend/app/llm/`): Provider-independent `LLMProvider` interface, `OpenAIProvider` (`openai==3.76.1` Responses API Structured Outputs), prompt modules with `<untrusted_database_context>` prompt-injection isolation, token/latency tracking, and safe error classification (`tests/test_llm_provider.py`).
- **Question Understanding & Date Resolution** (`backend/app/services/question_understanding.py`): Deterministic UTC half-open `[start_date, end_date)` resolution for relative date expressions (`today`, `yesterday`, `last N days`, `this/last month/quarter/year`, `year to date`).
- **Parameterized SQL & Schema-Grounded Validation** (`backend/app/services/sql_validation.py`, `backend/app/services/generated_sql_validation.py`, `backend/app/services/query_execution.py`, `backend/app/schemas/query.py`, `backend/app/api/queries.py`): `pglast` `ast.ParamRef` byte-offset validation and conversion to `psycopg` `%s` parameters, plus validation of generated SQL table/column references against `DiscoveredTable`/`DiscoveredColumn` metadata.
- **NL-to-SQL Orchestration, Persistence & API** (`backend/app/models/natural_language_query.py`, Alembic `b2a5a8399cea`, `backend/app/schemas/nl_sql.py`, `backend/app/services/nl_sql.py`, `backend/app/api/nl_sql.py`): `POST /api/nl-sql/ask` integrating Phase 6 context retrieval, interpretation, SQL generation, schema/AST validation, Phase 5 restricted execution, bounded correction retries, grounded explanation, and `NaturalLanguageQuery` persistence.
- **Security, Integration & Benchmark Tests** (`tests/test_nl_sql_api_and_security.py`, `tests/test_phase7_benchmark.py`): Verified parameterized SQLi defense, security-violation non-retry rejection, clarification/unanswerable handling, and 26 NovaLab benchmark cases (`151/151` total suite passing).

---

## [Phase 6 Independent Audit & Corrections] — 2026-12-29

### Fixed
- **Term `related_metric_ids` validation** (`backend/app/services/semantic_metadata.py`): Added `_validate_metric_ids()` in `create_term` and `update_term` to validate UUID syntax, metric existence, and same-connection ownership.
- **Concurrent table/column upsert safety** (`backend/app/services/semantic_metadata.py`): Handled `IntegrityError` race on concurrent `PUT` upserts by rolling back, re-fetching, enforcing `user_confirmed` vs `system_inferred` protection, and committing cleanly.
- **Early BFS `max_paths` termination & preloaded relationships** (`backend/app/services/join_path.py`, `backend/app/services/context_retrieval.py`): Stopped BFS once `max_paths` paths are found and reused preloaded `rels` in `retrieve_context_for_question()` without redundant DB round-trips.
- **Intermediate bridge table inclusion & strict byte-budget enforcement** (`backend/app/services/context_retrieval.py`): Included intermediate join-path bridge tables in `ranked_tables` and enforced `CONTEXT_MAX_RESPONSE_BYTES` strictly across tables, secondary lists, and columns (`131/131` total suite passing).

---

## [Phase 6 Completed — Database Context & Semantic Understanding] — 2026-12-29

### Added
- Design specification (`docs/PHASE6_CONTEXT_DESIGN.md`) and `ADR-013` defining name-scoped semantic metadata, deterministic retrieval without embeddings, and non-executed metric/rule definitions.
- Persistent semantic ORM models (`SemanticTableMetadata`, `SemanticColumnMetadata`, `SemanticSynonym`, `SemanticMetric`, `SemanticTerm`, `SemanticBusinessRule` in `backend/app/models/semantic.py`) and Alembic migration `aa03e3bf9a4c`.
- Schema context & bidirectional FK join-path discovery (`backend/app/services/schema_context.py`, `backend/app/services/join_path.py`).
- Semantic metadata CRUD, provenance/correction tracking, `pglast` structural metric expression validation, and transactional schema refresh reconciliation (`backend/app/services/semantic_metadata.py`, hooked into `refresh_connection_schema()`).
- Deterministic question-based tokenization, ranking, ambiguity/warning reporting, and bounded response assembly (`backend/app/services/context_retrieval.py`, `CONTEXT_MAX_*` config settings).
- Context & semantic API routers (`backend/app/api/context.py`, `backend/app/api/semantic.py`) and real PostgreSQL integration/acceptance tests (`tests/test_join_path.py`, `tests/test_phase6_context_and_semantic.py`; `130/130` total suite passing).

---

## [Phase 5 Consolidated Verification & Fallback Owner Isolation] — 2026-12-29

### Security & Tests
- **Configurable fallback managed owner** (`scripts/provision_query_role.sql`, `tests/test_provisioning_security.py`): Added `datapilot.fallback_managed_schema_owner` (defaulting to `datapilot_data_owner`) so integration tests use unique per-run fallback roles without creating, altering, or dropping fixed cluster-wide production roles.
- **Cross-schema global default function verification** (`tests/test_provisioning_security.py`): Verified via `pg_proc.proacl` (`aclexplode` `grantee = 0`) and `has_function_privilege` that future functions created by the authorized managed owner in both `datapilot_data` and a separate schema deny `PUBLIC EXECUTE` and cannot be executed by unrelated logins.
- **Distinct-credential race verification** (`tests/test_queries_api.py`): Updated `test_external_engine_invalidation_race_never_publishes_stale_engine` and `test_waiting_initializer_cannot_publish_stale_engine_after_invalidation` to use distinct old vs. new credentials and verify `eng_new.url.username` and live SQL execution (`127/127` total suite passing).

---

## [Phase 5 Final Security & Lifecycle Corrections] — 2026-12-29

### Security & Lifecycle
- **Removed application-side `datapilot_data` creation** (`backend/app/services/ingestion.py`, `tests/test_ingestion_api.py`): `execute_dataset_import()` no longer runs `CREATE SCHEMA IF NOT EXISTS datapilot_data`; if the administrator-provisioned schema is absent, it rolls back, records a `schema_not_provisioned` failed import lineage, and raises `IngestionExecutionError`.
- **Fixed stale waiting-initializer race** (`backend/app/services/query_execution.py`, `tests/test_queries_api.py`): `get_external_engine()` now captures `_external_epoch` and `_external_generations[conn.id]` **before** waiting on `_external_init_locks[conn.id]` and rejects stale waiters immediately after acquiring the lock, verified by `test_waiting_initializer_cannot_publish_stale_engine_after_invalidation`.
- **Enforced `NOLOGIN` managed-owner policy across all provisioning paths** (`scripts/provision_query_role.sql`, `tests/test_provisioning_security.py`): Existing `LOGIN` schema/DB owners are never silently converted to `NOLOGIN`; instead, `datapilot_data` ownership transfers to the dedicated `NOLOGIN` role (`datapilot_data_owner` or explicit `NOLOGIN` override), while explicit `LOGIN` overrides fail safely (`127/127` total suite passing).

---

## [Phase 5 Non-Superuser Ingestion & `dispose_all()` Epoch Hardening] — 2026-12-29

### Security & Concurrency
- **Non-superuser `SET LOCAL ROLE` ingestion & provisioning** (`scripts/provision_query_role.sql`, `backend/app/services/ingestion.py`, `tests/test_provisioning_security.py`): Added `datapilot.managed_schema_ingestion_role` with `WITH INHERIT FALSE, SET TRUE, ADMIN FALSE` membership in the `NOLOGIN` non-superuser `datapilot_data` owner; `execute_dataset_import()` executes `SET LOCAL ROLE <schema_owner>` before managed-schema DDL/`COPY` and `RESET ROLE` before lineage persistence (with automatic rollback restoration on failure); verified with isolated non-superuser CSV ingestion and fully isolated unique test roles.
- **Global external-engine disposal epoch** (`backend/app/services/query_execution.py`, `tests/test_queries_api.py`): Added `_external_epoch` incremented on `dispose_all()` so pre-disposal in-flight initializations—including previously uncached connections—dispose stale engines and raise `QueryConfigurationError("stale_execution_credentials")` instead of publishing after `dispose_all()`; verified with `test_dispose_all_during_external_engine_initialization_does_not_publish_stale_engine` (`124/124` total suite passing).

---

## [Phase 5 Ownership & Invalidation Race Corrections] — 2026-12-29

### Security & Concurrency
- **Non-superuser `datapilot_data` ownership & membership revocation** (`scripts/provision_query_role.sql`, `tests/test_provisioning_security.py`): Enforced that `datapilot_data` is never silently owned by a superuser (provisioning `NOLOGIN` `datapilot_data_owner` when needed), revoked any unintended non-superuser memberships in `v_managed_owner` (`pg_auth_members`) so `INHERIT` roles cannot acquire `CREATE` on `datapilot_data`, and added isolated superuser, membership, and authorized ingestion tests.
- **Generation-safe external engine invalidation** (`backend/app/services/query_execution.py`, `tests/test_queries_api.py`): Added monotonic per-connection `_external_generations` so an in-flight initializer invalidated mid-build disposes its stale engine and raises `QueryConfigurationError("stale_execution_credentials")` instead of overwriting a newer engine; verified with a deterministic `threading.Event` race test (`124/124` total suite passing).

---

## [Phase 5 Provisioning Isolation & Ownership Policy] — 2026-12-29

### Security & Tests
- **Configurable query-reader role & managed-schema ownership policy** (`scripts/provision_query_role.sql`): Added safe `datapilot.query_reader_role` session-setting override (defaulting to `datapilot_query_reader`) using `format('%I', ...)` / `format('%L', ...)`, and enforced a single controlled non-superuser object-creation owner for `datapilot_data` by revoking `CREATE ON SCHEMA datapilot_data` from `PUBLIC` and all other non-superuser roles while provisioning global `ALTER DEFAULT PRIVILEGES` for all authorized object-creating roles.
- **Isolated provisioning & ownership regression tests** (`tests/test_provisioning_security.py`): Uses a unique `dp_test_reader_<hex>` role name, verifies an existing `datapilot_query_reader` role (attributes and `pg_authid.rolpassword`) is untouched, and verifies unauthorized roles cannot create tables/functions in `datapilot_data` while authorized creators' future functions deny `PUBLIC EXECUTE` (`122/122` total suite passing).

---

## [Phase 5 Final Targeted Corrections] — 2026-12-29

### Security & Reliability
- **Provisioning script owner & PUBLIC documentation** (`scripts/provision_query_role.sql`): Dynamically resolved actual object owners (`pg_database.datdba`, `datapilot_data` schema owner, `current_user`) for global `ALTER DEFAULT PRIVILEGES ... REVOKE EXECUTE ON FUNCTIONS FROM datapilot_query_reader, PUBLIC`, and explicitly documented database-wide `PUBLIC` privilege impacts on unrelated roles.
- **Actual provisioning script integration test** (`tests/test_provisioning_security.py`): Executes `scripts/provision_query_role.sql` against an isolated UUID scratch database with a non-`postgres` owner, verifying role attributes, `public` denial, existing/future UDF denial, `NOBYPASSRLS`, safe analytical functions, and `PUBLIC` scope.
- **Genuine server-side cursor streaming** (`backend/app/services/query_execution.py`): Switched `execute_query()` to a named Psycopg `ServerCursor` (`dp_q_*`) inside the open read-only transaction with incremental batch fetching and early stop on `QUERY_MAX_ROWS` / `QUERY_MAX_RESULT_BYTES`.
- **Isolated permission tests & external engine concurrency** (`backend/app/services/query_execution.py`, `tests/test_queries_api.py`): Removed `PUBLIC` mutations from `datapilot_test`, added per-connection `_external_init_locks` so different external connections do not block each other, and added deterministic server-side cursor and external-engine concurrency tests (`121/121` total suite passing).

---

## [Phase 5 Security Hardening & Audit Corrections] — 2026-12-29

### Security & Fixes
- **PostgreSQL query role hardening** (`scripts/provision_query_role.sql`): Added `NOBYPASSRLS`, enforced `ALTER ROLE` attributes on pre-existing roles, revoked `USAGE`/`CREATE` on `public` from both `datapilot_query_reader` and `PUBLIC` (preserving `public` for the app owner), and used dynamic `current_database()` / `current_user`.
- **Function execution security** (`scripts/provision_query_role.sql`, `backend/app/services/sql_validation.py`): Revoked `EXECUTE` on functions in `public` and `datapilot_data` including global `ALTER DEFAULT PRIVILEGES ... REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC`, and expanded AST function denylist (`query_to_xml`, `query_to_json`, `pg_execute_server_program`, etc.) while keeping analytical aggregates/functions usable.
- **Maximum result payload size** (`backend/app/config.py`, `backend/app/services/query_execution.py`, `.env.example`): Added `QUERY_MAX_RESULT_BYTES` (`1048576` default UTF-8 JSON bytes) enforced incrementally during batched cursor streaming before materialization or `QueryExecution` history persistence.
- **Concurrency-safe engine initialization** (`backend/app/services/query_execution.py`): Added `_managed_init_lock` and `_external_init_lock` double-checked locking in `RestrictedQueryEnginePool` and disposed obsolete engines outside `_lock`.
- **Migration scratch DB isolation** (`tests/test_migrations.py`): Switched to unique `uuid4` scratch DB names, verified non-existence before `CREATE DATABASE`, and only dropped databases created by the test.
- **Documentation**: Corrected query timeout HTTP status (`504` instead of `408`) and documented `QUERY_MAX_RESULT_BYTES`, role permission boundaries, function restrictions, and engine lifecycle.

---

## [Phase 5 Completed — SQL Query Engine] — 2026-12-29

### Added
- `pglast==8.9` PostgreSQL-aware AST parser and structural validator (`backend/app/services/sql_validation.py`) allowing single read-only `SELECT` / CTE queries while rejecting DDL/DML, data-modifying CTEs, `SELECT INTO`, locking clauses, multiple statements, and dangerous system functions.
- Dedicated restricted PostgreSQL role provisioning script (`scripts/provision_query_role.sql` creating `datapilot_query_reader` scoped exclusively to `datapilot_data`) and `QUERY_EXECUTION_DATABASE_URL`, `QUERY_MAX_ROWS`, `QUERY_TIMEOUT_SECONDS`, `QUERY_MAX_SQL_LENGTH`, and `QUERY_CONNECTION_TIMEOUT_SECONDS` settings in `backend/app/config.py` and `.env.example`.
- `QueryExecution` ORM model (`backend/app/models/query_execution.py`), external `execution_username` / `encrypted_execution_password` fields on `DatabaseConnection`, and Alembic migration `dd874c78b736` (`alembic upgrade head` & `alembic check` verified).
- Controlled SQL query execution service (`backend/app/services/query_execution.py`) with `QueryEnginePool` (disposed on `lifespan` shutdown), `default_transaction_read_only=on`, `SET TRANSACTION READ ONLY`, `statement_timeout`, `QUERY_MAX_ROWS + 1` bounded fetch, JSON-safe serialization (`Decimal` as string), and non-sensitive logging.
- Query API router (`backend/app/api/queries.py`) exposing `POST /api/queries/execute`, `GET /api/queries/history`, and `GET /api/queries/{query_id}`.
- `tests/test_sql_validation.py` (`5` unit tests), `tests/test_queries_api.py` (`4` real PostgreSQL security/timeout/serialization/history integration tests), and Phase 5 migration downgrade/re-upgrade verification in `tests/test_migrations.py` (`115/115` total suite tests passing).

---

## [Phase 2 Completed] — 2026-11-19

### Added
- Root `README.md` covering architecture, environment setup, migrations, API endpoints, validation rules, and safe testing (`09d153d`).
- Global unhandled `Exception` handler in `backend/app/main.py` returning sanitized `{"detail": "Internal server error"}` JSON (`02bfd84`).
- Dataset service layer (`backend/app/services/dataset.py`) with exclusive `"xb"` file creation and hardened rollback/partial-write cleanup (`a9137ee`).
- `Settings` enhancements: optional `DATABASE_URL` precedence, validated port and pool bounds, `extra="ignore"`, `lifespan` `engine.dispose()`, and `get_db()` rollback (`61142e1`).
- `create_app()` factory and modular `backend/app/api/` routers (`b2ad215`).

### Fixed
- Handled `SQLAlchemyError` in `list_datasets` and `get_dataset` (`02bfd84`).
- Hardened external upload directory path resolution (`24b50d8`).

---

## [Phase 1 Completed] — 2026-11-15

### Added
- CSV inspection (`POST /api/datasets/inspect`), upload (`POST /api/datasets/upload`), listing (`GET /api/datasets/`), and detail (`GET /api/datasets/{dataset_id}`) endpoints.
- Statistical profiling engine (`backend/app/profiling.py`).
- `Dataset` SQLAlchemy model and initial Alembic migration (`f424885817e6`).
- Isolated `_test` database safety fixtures (`tests/fixtures.py`).

---

## [Phase 4 Final Corrections] — 2026-12-29

### Fixed
- **Disk-backed upload streaming** (`backend/app/api/datasets.py`, `backend/app/services/dataset.py`): Replaced in-memory `bytearray` accumulation with `_stream_upload_to_temp_file` streaming chunks directly to a temporary file on disk, enforcing `MAX_UPLOAD_SIZE_BYTES` on the fly, profiling from disk (`parse_and_profile_csv_path`), and atomically promoting via `os.replace` (`create_dataset_from_file`).
- **Strict CSV parsing** (`backend/app/services/type_inference.py`, `backend/app/services/ingestion.py`): Enabled `csv.reader(..., strict=True)` across type inference and `COPY` ingestion, catching `csv.Error`/`UnicodeDecodeError` with clean transaction rollback and HTTP `400` responses.
- **Safe migration downgrade** (`alembic/versions/ded6ebb3354e_create_dataset_imports_table_and_.py`): Replaced `DROP SCHEMA IF EXISTS datapilot_data CASCADE` with an emptiness check so `datapilot_data` and all imported user tables survive downgrade.

### Added
- Upload streaming & oversized temp-file cleanup tests (`tests/test_datasets_api.py`), strict CSV quoting tests (`tests/test_type_inference.py`, `tests/test_ingestion_api.py`), and isolated scratch-DB migration downgrade/re-upgrade tests (`tests/test_migrations.py`); total suite 105/105 passing.

## [Phase 4 Completed — CSV-to-Database Ingestion] — 2026-12-29

### Added
- `docs/CSV_INGESTION_DESIGN.md` and `ADR-007` defining the `datapilot_data` managed schema, identifier normalization, streaming type inference, and `COPY FROM STDIN` ingestion architecture.
- `DatasetImport` ORM model (`backend/app/models/dataset_import.py`), Pydantic import preview/execution/lineage schemas (`backend/app/schemas/dataset_import.py`), and Alembic migration `ded6ebb3354e` creating `dataset_imports` and `datapilot_data`.
- `backend/app/services/type_inference.py` for safe PostgreSQL identifier normalization and bounded-memory streaming type inference with leading-zero preservation.
- `backend/app/services/ingestion.py` for schema preview, atomic `CREATE TABLE` + `COPY FROM STDIN` bulk loading, post-import row/column/type validation, versioned re-imports (`{base}_v1`, `{base}_v2`), concurrency locking (`SELECT ... FOR UPDATE`), and post-rollback failure lineage recording.
- `MAX_UPLOAD_SIZE_BYTES` configuration and chunked streaming upload size enforcement in `backend/app/api/datasets.py`.
- Import endpoints: `POST /api/datasets/{dataset_id}/import/preview`, `POST /api/datasets/{dataset_id}/import`, `GET /api/datasets/{dataset_id}/imports`, and `GET /api/datasets/{dataset_id}/imports/{import_id}`.
- `tests/test_type_inference.py` (6 tests) and `tests/test_ingestion_api.py` (4 real PostgreSQL integration & end-to-end acceptance tests); total suite 97/97 passing.

## [Phase 3 Completion & Hardening] — 2026-12-29

### Fixed
- Fixed `backend/app/models/__init__.py` duplicate `__all__` declaration so all 7 ORM models are cleanly exported.
- Fixed partial schema refresh in `backend/app/services/schema_metadata.py` to preserve prior metadata for inaccessible schemas (`is_accessible=False`), update accessible schemas, and remove schemas confirmed absent.
- Aligned `compute_schema_diff()` with `compute_schema_fingerprint()` to report `table_type` changes, column `ordinal_position` changes, structured index diffs (`added_indexes`, `removed_indexes`, `modified_indexes`), and relationship diffs (`added_relationships`, `removed_relationships`, `modified_relationships`).

### Added
- Composite foreign-key discovery, persistence, and API retrieval integration tests with non-alphabetical column ordering (`tests/test_schema_discovery.py`, `tests/test_connections_api.py`).
- Real PostgreSQL read-only enforcement test verifying DDL/DML rejection and continued read usability (`tests/test_schema_discovery.py`).
- Partial refresh preservation, absent schema removal, relationship/index diff consistency, and model export tests (`tests/test_schema_metadata.py`).
- Complete Phase 3 documentation in `README.md`, `ARCHITECTURE.md`, `docs/PROJECT_SPEC.md`, and `DECISIONS.md` (`ADR-006`).
- Added unit and integration tests for table type changes, column ordinal position/nullability/default/type changes, index modification/removal, FK addition/removal/composite ordering, descriptive/volatile field stability, partial refresh access restoration, and excluded system schema preservation (`87/87` total tests passing).
- Fresh Alembic migration verification from an empty scratch database (`alembic upgrade head` and `alembic check`).

## [Milestone 3.4 & 3.5 — Phase 3 Completed] — 2026-12-29

### Added
- Pydantic request/response schemas in `backend/app/schemas/connection.py` (omitting all password/ciphertext fields).
- `/api/connections` FastAPI router in `backend/app/api/connections.py` wired into `api_router` (`backend/app/api/__init__.py`).
- External engine pool disposal (`connection_manager.dispose_all()`) integrated into `lifespan` in `backend/app/main.py`.
- `tests/test_connections_api.py` covering API validation, error codes, secret protection in responses/logs, and the full end-to-end Phase 3 PostgreSQL acceptance test (78/78 total suite tests passing).

## [Milestone 3.3] — 2026-12-29

### Added
- Normalized metadata ORM models (`DiscoveredSchema`, `DiscoveredTable`, `DiscoveredColumn`, `DiscoveredRelationship`, `DiscoveredIndex`) in `backend/app/models/schema_metadata.py` and Alembic migration `44aa0e9b2789`.
- `backend/app/services/schema_metadata.py` with deterministic SHA-256 `schema_fingerprint`, schema diffing, atomic transactional refresh, and stored metadata retrieval.
- `tests/test_schema_metadata.py` verifying persistence, deterministic fingerprinting, change detection, failure preservation, and connection isolation.

## [Milestone 3.2] — 2026-12-29

### Added
- `backend/app/services/schema_discovery.py` using PostgreSQL system catalogs with read-only transaction enforcement, privilege-aware partial discovery, composite PK/FK ordering, expression vs. column index distinction, and comment retrieval.
- `tests/test_schema_discovery.py` verifying discovery against a real multi-schema PostgreSQL test database with a least-privilege role.

## [Milestone 3.1] — 2026-12-29

### Added
- `cryptography==51.0.1` dependency for Fernet authenticated encryption-at-rest.
- `DATAPILOT_ENCRYPTION_KEY` setting in `backend/app/config.py` and `.env.example`.
- `backend/app/services/crypto.py` for secret encryption/decryption.
- `DatabaseConnection` SQLAlchemy model (`backend/app/models/connection.py`) and Alembic migration `74a2d4b2a52c`.
- `backend/app/services/connection_manager.py` with isolated bounded engines, `connect_timeout`, read-only inspection defaults, engine cache invalidation, and safe driver error classification.
- `backend/app/services/connection.py` for connection CRUD, credential rotation, deletion, and connectivity testing.
- `tests/test_connection_architecture.py` (10 unit & PostgreSQL integration tests).

## [Phase 3 Documentation Baseline] — 2026-12-29

### Added
- Project tracking and architecture baseline files: `PROJECT_TRACKER.md`, `CURRENT_STATE.md`, `ARCHITECTURE.md`, `DECISIONS.md`, and `CHANGELOG.md`.
