# DataPilot AI — Testing and Validation Report

**Last Updated:** 2027-01-02
**Test Database:** `datapilot_test` (PostgreSQL 18.4, `pgvector 0.8.1`, Alembic `9c4f2a1d8b3e`)
**Main Database (`datapilot`):** Preserved untouched (`documents=0, investigations=0, nl_queries=0`)

---

## 1. Latest Verified Offline Regression Baseline (Stage 3K/3L)
- **Full Non-Live Backend Pytest (with Redis DB 15 running):** `.venv/bin/pytest -q tests -k "not TestPhase18LiveN8nContainer"`
  - **Result:** `277 passed, 2 skipped, 1 deselected, 38 subtests passed in 113.94s`
- **Focused Behavioural Security Suite (Stage 3L):** `63 passed, 9 subtests passed in 42.07s`
- **Frontend Lint, Typecheck, Unit & Build:**
  - `npm run lint`: 0 warnings/errors
  - `npx tsc --noEmit`: 0 errors
  - `npm test -- --run` (Vitest): `22 passed` (4 files)
  - `npm run build` (`next build`): `14/14` routes built
- **Playwright E2E (`npx playwright test e2e/datapilot.spec.ts`):** `4 passed in 30.8s`
- **Disaster Recovery Parity (`pg_dump` -> `pg_restore` into `datapilot_restore_verify_test`):**
  - `alembic=9c4f2a1d8b3e`, `pgvector=0.8.1`, `fk=68`, `uq=17`, `idx=163`, 12/12 table row-count parity, `CRYPTO_ROUNDTRIP_OK`, `DOC_RECOVERY_OK: sha256_match=True`.

---

## 2. 2027-01-02 Checks (Master Final Completion)
- **Live Gemini Connectivity Probe (`GeminiProvider(max_retries=0)`):** `GEMINI_PROBE_OK: gemini-3.5-flash-lite 589`
- **Live 30-Case Benchmark Run 1 (`eval_dcac574dfeb7`):**
  - **Status:** `INCOMPLETE / QUOTA-INTERRUPTED`
  - **Result:** `Passed: 24`, `Failed: 2` (`join_01` accuracy_mismatch [`3x5` vs `3x4`, AST `overall_match=True`], `join_02` Gemini 503), `Skipped: 0`, `Unevaluable: 4` (`filt_03`, `dt_01..dt_03` hit `billing_quota_exceeded`).
  - **Historical Baseline Preserved:** `eval_03688d9f1028` — `28/30 (93.33%)`.
  - **Remaining Live Runs:** Run 2 and Run 3 marked `BLOCKED` due to intermittent `billing_quota_exceeded`.
- **Live PDF & TXT RAG Validation (`datapilot_test`, `gemini-embedding-2` + `gemini-3.5-flash-lite`):**
  - `TXT_INGEST`: `ready`, `completed`, `1` chunk, `gemini-embedding-2`
  - `PDF_INGEST`: `ready`, `completed`, `1` chunk, `gemini-embedding-2`
  - `RAG_TXT`: `completed`, `cites=1`, `insufficient=False`
  - `RAG_PDF`: `completed`, `cites=1`, `insufficient=False`
  - `RAG_ISOLATION` (foreign `owner_id`): `insufficient_evidence`, `cites=0`, `insufficient=True`
- **Targeted Live Stability Runs (`2027-01-02`):**
  - `filt_03_text_ilike_priority`: `4/4` evaluable passed (`#1–#4`), `#5` hit `billing_quota_exceeded` (`STOPPED_ON_QUOTA`).
  - `comb_01_alpha_september_yield`: `3/10` passed (`#6`, `#8`, `#9` `completed`), `6` degraded to `partial` during transient `provider_error`, `1` (`#10`) `completed` mismatch.
- **Workstream C1 (Uvicorn `SIGTERM` Shutdown):** Verified logs show `Shutting down` -> `Waiting for application shutdown.` -> `Application shutdown complete.` -> `Finished server process`.
- **Workstream C2 (PostgreSQL Effective Grants):** Verified `datapilot_query_reader` (`USAGE=True, CREATE=False` on `datapilot_data` and `public`), `DEFAULT_ACL` read-only (`r`), and `CREATE TABLE datapilot_data._probe_deny` rejected with `ProgrammingError`.
- **Docker Image Builds & Isolated Staging Smoke Test (`2027-01-02`):**
  - `datapilot-backend:verify` & `datapilot-frontend:verify` built cleanly (`uid=100(datapilot)`, no `.env` embedded, healthchecks configured).
  - Isolated `datapilot_staging_verify` Compose stack (`pgvector:pg18`, `redis:7.4.2-alpine`, `backend`, `frontend`): `alembic upgrade head` -> `9c4f2a1d8b3e`, `/health/live` (`200`), `/health/db` (`200`), `/health/ready` (`200`, `rate_limiter=redis`), `/login` (`200`), restart volume persistence (`persist_ok`), and clean teardown (`down -v`).
- **Redis-Backed Security & Phase 18 Tests (`RATE_LIMIT_BACKEND=redis`, Redis DB 15):** `26 passed, 1 deselected in 37.71s`.
- **n8n Container Baseline (`datapilot-n8n`):** `3` canonical workflows (`1uQ9L1AQju7k6PBo`, `7zquJMphyegWmzP9`, `KC0IkB9V3Ohkd9Ag`), `0` active.
