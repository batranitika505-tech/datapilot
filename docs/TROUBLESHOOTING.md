# DataPilot AI — Troubleshooting Guide

1. **`503 Rate-limiting service is temporarily unavailable` / `/health/ready` 503:**
   - Cause: `RATE_LIMIT_BACKEND=redis` cannot reach `REDIS_URL` (`datapilot-redis` stopped or misconfigured).
   - Fix: Run `docker compose up -d redis` and verify `docker compose exec redis redis-cli ping` returns `PONG`.
2. **`billing_quota_exceeded` on AI endpoints or benchmark runs:**
   - Cause: Free-tier `GEMINI_API_KEY` daily/per-minute quota exhausted.
   - Fix: Offline endpoints (`/health/*`, `/api/datasets/*`, `/api/queries/*`, `/api/analysis/*`, `/api/evaluation/*`, `/api/auth/*`) continue working; wait for quota reset or configure a billed `GEMINI_API_KEY`.
3. **`pgvector/pgvector:pg18` container fails to start with PGDATA error:**
   - Cause: PostgreSQL 18+ Docker images require mounting at `/var/lib/postgresql`, not `/var/lib/postgresql/data`.
   - Fix: Already fixed in `docker-compose.staging.yml` (`postgres_data:/var/lib/postgresql`).
4. **`TEST_DATABASE_URL` rejected by test fixtures:**
   - Cause: `tests/fixtures.py` aborts if `TEST_DATABASE_URL` is missing or points to `datapilot`.
   - Fix: Point `TEST_DATABASE_URL` to `datapilot_test` and `REDIS_URL` to Redis DB `15`.
5. **Interrupted `running` investigation stuck after worker crash:**
   - Cause: Worker died before clearing its lease.
   - Fix: Wait for `INVESTIGATION_LEASE_TTL_SECONDS` (`60s`) and call `POST /api/investigations/{id}/resume` or `recover_stale_running_investigations`.
