# DataPilot AI — Remaining Non-OpenAI Work Implementation Plan & Tracker

**Starting HEAD:** `42c2cba` (`main`)
**Current HEAD:** `9b43177` (plus this documentation sync commit)
**Last Updated:** 2026-12-31

---

## Excluded Work (OpenAI Billing Required)

| Task ID | Phase | Task | Status | Reason |
|---|---|---|---|---|
| `OAI-01` | Phase 7 | Live OpenAI NL-to-SQL validation | `BLOCKED` | `BLOCKED_EXTERNAL_DEPENDENCY — OpenAI billing required` |
| `OAI-02` | Phase 10 | Live OpenAI embedding validation | `BLOCKED` | `BLOCKED_EXTERNAL_DEPENDENCY — OpenAI billing required` |
| `OAI-03` | Phase 10 | Live OpenAI RAG generation validation | `BLOCKED` | `BLOCKED_EXTERNAL_DEPENDENCY — OpenAI billing required` |
| `OAI-04` | Phase 11–12 | Live OpenAI end-to-end investigation validation | `BLOCKED` | `BLOCKED_EXTERNAL_DEPENDENCY — OpenAI billing required` |
| `OAI-05` | Phase 17 | Recalibration of `RAG_MIN_RELEVANCE_SCORE` using live OpenAI embeddings | `BLOCKED` | `BLOCKED_EXTERNAL_DEPENDENCY — OpenAI billing required` |
| `OAI-06` | Phase 17 | Live OpenAI answer-faithfulness evaluation | `BLOCKED` | `BLOCKED_EXTERNAL_DEPENDENCY — OpenAI billing required` |
| `OAI-07` | Phase 17 | Live OpenAI token and cost measurement | `BLOCKED` | `BLOCKED_EXTERNAL_DEPENDENCY — OpenAI billing required` |

---

## Non-OpenAI Engineering Tasks

| Task ID | Phase | Task | Initial Status | Current Status | Files Changed | Tests | Verification | Commit | Limitations |
|---|---|---|---|---|---|---|---|---|---|
| `REM-01` | Phase 16 | Remaining API ownership tests (`/api/rag/ask`, `/api/investigations/combined`, `/api/investigations/orchestrate`, `/api/connections/{id}/tables/{table}`) | Pending | `COMPLETED` | `tests/test_phase16_auth_and_isolation.py` | `test_remaining_api_ownership_paths_rag_combined_orchestrate_and_table_detail` | Passed in `unittest` & full suite | `06ac934` | None |
| `REM-02` | Phase 14 | Missing verification tests (wrong doc page, missing chunk IDs via API, cross-investigation `AnalysisRun`, PostgreSQL `ON DELETE SET NULL`) | Pending | `COMPLETED` | `tests/test_phase14_evidence_and_verification.py` | `test_audit_regressions_stale_sources_provenance_and_error_fallbacks` | Passed in `unittest` & full suite | `33e8886` | None |
| `REM-03` | Phase 12 | Lease/heartbeat investigation crash recovery (`status="running"`) | Incomplete | `COMPLETED` | `backend/app/config.py`, `backend/app/models/investigation.py`, `backend/app/services/investigation_executor.py`, `alembic/versions/32d796e77d48_add_investigation_lease_and_heartbeat_.py`, `tests/test_phase12_orchestration_and_recovery.py` | `test_lease_recovery_stale_worker_and_automatic_phase14_verification` | `alembic check` clean; 5/5 in `test_phase12_orchestration_and_recovery.py` | `1db17fd` | Uses configurable `INVESTIGATION_LEASE_TTL_SECONDS` (`60`s default) |
| `REM-04` | Phase 12→14 | Automatic Phase 14 deterministic verification after eligible Phase 12 investigations | Incomplete | `COMPLETED` | `backend/app/services/investigation_executor.py`, `tests/test_phase12_orchestration_and_recovery.py` | `test_lease_recovery_stale_worker_and_automatic_phase14_verification` | Verified persisted `VerificationRun` after Phase 12 orchestration | `1db17fd` | Deterministic checks run automatically; LLM semantic verification remains opt-in/stubbed without OpenAI billing |
| `REM-05` | Phase 13 | Controlled local Python forecasting (methods, limits, planner, verification, UI) | Deferred | `COMPLETED` | `backend/app/services/forecasting_analysis.py`, `backend/app/schemas/analysis.py`, `backend/app/services/analysis_registry.py`, `backend/app/services/analysis_execution.py`, `backend/app/services/question_router.py`, `backend/app/services/investigation_executor.py`, `backend/app/evaluation/runner.py`, `frontend/src/lib/api/types.ts`, `frontend/src/app/analysis/page.tsx`, `tests/test_phase13_statistical_and_ml.py`, `tests/test_phase13_orchestration_and_api.py` | `test_registry_bounds_and_forecasting_validation`, `test_direct_analysis_api_and_orchestrated_novalab_workflows` | 14/14 Phase 13+17 tests passed; frontend `typecheck` & `vitest` passed | `1765c53` | Supports `naive`, `moving_average`, `exponential_smoothing` (horizon `1..24`); ARIMA/Prophet remain unsupported (`unans_03_deferred_forecast` uses `arima_forecasting`) |
| `REM-06` | Phase 15 | Playwright end-to-end browser & responsive tests (Desktop/Tablet/Mobile) | Pending | `COMPLETED` | `frontend/playwright.config.ts`, `frontend/e2e/datapilot.spec.ts`, `frontend/package.json`, `frontend/package-lock.json`, `scripts/run_e2e_backend.py`, `.gitignore` | 3 Playwright E2E specs (Auth+CSRF, Data Sources/Docs/RAG/Investigations/Analysis, Desktop/Tablet/Mobile responsive) | `npm run test:e2e`: 3/3 passed against Next.js prod build + deterministic FastAPI backend | `d7e0a58` | Uses deterministic LLM/embedding stub in `scripts/run_e2e_backend.py` |
| `REM-07` | Phase 16 | Distributed rate limiting evaluation (Redis vs in-process) | Incomplete | `BLOCKED_ENVIRONMENT` | Documented in tracker & `CURRENT_STATE.md` | Existing `InMemoryRateLimiter` tests in `tests/test_phase16_auth_and_isolation.py` | Verified `redis-server`, `redis-cli`, and Python `redis` package are absent in environment | This sync commit | `InMemoryRateLimiter` retained; Redis distributed rate limiting requires Redis server + `redis` package |
| `REM-08` | Ops/16 | Automated PostgreSQL + uploads + key backup/retention/restore verification | Pending | `COMPLETED` | `backend/app/services/backup.py`, `scripts/backup_datapilot.py`, `tests/test_backup_and_recovery.py` | `test_backup_verify_retention_secret_redaction_and_disposable_restore`, `test_backup_failure_redacts_password` | 2/2 passed (real `pg_dump`, SHA-256 tamper check, retention pruning, real `pg_restore` into disposable DB) | `cef0b7e` | Never stores plaintext DB password or `DATAPILOT_ENCRYPTION_KEY` in `manifest.json` |
| `REM-09` | Phase 17 | Expanded deterministic retrieval evaluation (versions, ownership, conflicting passages, candidate pool) | Pending | `COMPLETED` | `tests/test_phase17_retrieval_improvement.py` | `test_expanded_deterministic_retrieval_versions_conflicts_and_pool_boundaries` | 5/5 passed in `tests/test_phase17_retrieval_improvement.py` | `9b43177` | Uses `DeterministicSemanticHashEmbedder` (live OpenAI embeddings blocked by billing) |
| `REM-10` | Cross-Phase | Cross-phase integration, full regression, and documentation synchronization | Pending | `COMPLETED` | `frontend/vitest.config.ts`, `docs/REMAINING_WORK_IMPLEMENTATION_PLAN.md`, `CURRENT_STATE.md`, `CHANGELOG.md` | Full backend `unittest` (`249` run: `247` passed, `0` failed, `2` skipped), frontend `vitest` (`21/21`), `next lint`, `tsc --noEmit`, `next build`, Playwright E2E (`3/3`), `alembic check`, `compileall` | All non-OpenAI checks passed | This sync commit | `2` optional live OpenAI tests skipped (`RUN_LIVE_OPENAI_TESTS=1`) |
