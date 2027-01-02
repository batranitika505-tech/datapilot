# DataPilot AI — Production Deployment & Operations Runbook

## 1. Recommended Hosting Architecture

| Component | Recommended Service | Trade-offs & Notes |
| --- | --- | --- |
| **Frontend (Next.js 15)** | Vercel or Containerized Node (ECS/Cloud Run) | Vercel offers zero-config SSR/edge caching; containerized deployment keeps all services inside one VPC. |
| **Backend (FastAPI + Uvicorn/Gunicorn)** | Managed Container Service (AWS ECS Fargate, GCP Cloud Run, or Fly.io) | Run `>= 2` workers behind an HTTPS load balancer with `/health/live` and `/health/ready` probes. |
| **PostgreSQL 18 + pgvector** | Managed PostgreSQL with `pgvector` (AWS RDS, GCP Cloud SQL, or Supabase Postgres) | Private VPC subnet only (no public IP). Enforce TLS (`sslmode=require`) and separate `datapilot_query_reader` (SELECT-only on `datapilot_data`). |
| **Redis** | Managed Redis (ElastiCache / Memorystore / Upstash VPC) | Required for distributed rate limiting (`RATE_LIMIT_BACKEND=redis`, `APP_ENV=production`). |
| **Document & CSV Storage** | S3-compatible Object Storage or Encrypted Persistent Volume | Local `DOCUMENT_UPLOAD_DIR` requires a persistent volume in single-node deployments or S3 adapter for multi-replica horizontal scaling. |
| **n8n Automation** | Self-hosted Docker on private VPC subnet | Persist `/home/node/.n8n` volume; back up SQLite/Postgres + `N8N_ENCRYPTION_KEY` separately; keep canonical workflows gated until webhook secrets and `DATAPILOT_API_URL` are verified. |

---

## 2. Production Environment & Security Configuration

- **`APP_ENV=production`** (enforces `RATE_LIMIT_BACKEND=redis` and validates `REDIS_URL`).
- **`AUTH_COOKIE_SECURE=true`** (HTTPS-only cookies; terminate TLS at the reverse proxy/load balancer).
- **Secrets Management:** Store `DATAPILOT_ENCRYPTION_KEY`, `GEMINI_API_KEY`, `DATABASE_URL`, `QUERY_EXECUTION_DATABASE_URL`, `REDIS_URL`, and n8n webhook secrets in a secret manager (AWS Secrets Manager / GCP Secret Manager / Vault). Never reuse local development keys.
- **CORS:** Restrict `CORS_ORIGINS` strictly to the production frontend origin(s).
- **Database Roles:**
  - Application metadata & ingestion: least-privilege app role (never superuser in production).
  - Managed query execution (`QUERY_EXECUTION_DATABASE_URL`): `datapilot_query_reader` with `SELECT`-only privileges on `datapilot_data` (`scripts/provision_query_role.sql`).
- **Health Checks:**
  - Liveness: `GET /health/live`
  - Readiness (verifies PostgreSQL + Redis): `GET /health/ready`

---

## 3. Database Backup & Recovery Procedure

### Backup
1. Run `pg_dump --format=custom --no-owner --no-privileges` against the production database (plus `tar` snapshot of `DOCUMENT_UPLOAD_DIR` and n8n volume).
2. Store encrypted backups off-instance with 30-day retention (daily snapshots + 7-day PITR where supported).

### Isolated Restore Verification (Never Overwrite Primary DB)
1. Provision an isolated target database (e.g., `datapilot_restore_verify`).
2. Restore with `pg_restore --dbname=datapilot_restore_verify --clean --if-exists <backup.dump>`.
3. Verify schema revision (`alembic current`), pgvector extension (`SELECT extversion FROM pg_extension WHERE extname = 'vector'`), row counts (`users`, `documents`, `document_chunks`, `investigations`), and `SELECT` via `datapilot_query_reader`.
4. Existing Phase 16 backup/recovery tests (`tests/test_backup_and_recovery.py`) validate automated dump/restore integrity against isolated test targets.

---

## 4. Operations, CI/CD, Monitoring & Rollback

- **Logging & Redaction:** Structured JSON logs to stdout/stderr; passwords, tokens, API keys, database URLs, and webhook secrets must never be logged.
- **Monitoring & Alerting:**
  - Alert on `/health/ready` non-200, `5xx` spike, Redis connection errors, PostgreSQL pool exhaustion, and Gemini `429`/`billing_quota_exceeded` spikes.
  - Monitor n8n `Failure Notification` (`KC0IkB9V3Ohkd9Ag`) webhook deliveries and `automation_executions` failure counts.
- **CI/CD Pipeline:**
  1. Lint & Typecheck (`npm --prefix frontend run lint`, `tsc --noEmit`, Vitest `22/22`, Next.js build).
  2. Backend non-live pytest suite against isolated `*_test` PostgreSQL + Redis DB 15.
  3. Alembic migration check (`alembic upgrade head`) on staging before production rollout.
- **Deployment Rollback:**
  - Keep previous container image digest tagged; roll back ECS/Cloud Run revision if `/health/ready` or smoke checks fail.
  - Prefer forward-fix migrations; never run destructive `alembic downgrade` on production data without a verified backup snapshot.

---

## 5. Cloud Staging Readiness & Gap Analysis

### Verified Local Staging Artifacts
- `docker-compose.staging.yml` validates cleanly with `docker compose -f docker-compose.staging.yml config --quiet` (PostgreSQL `pgvector:pg18`, Redis `7.4.2-alpine`, FastAPI backend, Next.js frontend, `no-new-privileges:true`).
- `backend/Dockerfile` (non-root `datapilot` user, `uvicorn --workers 2`, `/health/ready` healthcheck) and `frontend/Dockerfile` (non-root `datapilot` user, `/login` healthcheck) build and configure healthchecks (`/health/live`, `/health/ready`, `/health/db`).
- `X-Request-ID` correlation middleware (`backend/app/main.py`) attaches request IDs to all HTTP responses and unhandled `500` exception logs without logging credentials.
- Least-privilege query role provisioning is documented and tested (`scripts/provision_query_role.sql`, `tests/test_provisioning_security.py`).
- Extended isolated `pg_dump` / `pg_restore` disaster-recovery drill verified on `datapilot_test` → `datapilot_restore_verify_test` (`alembic=9c4f2a1d8b3e`, `pgvector=0.8.1`, `fk=68`, `uq=17`, `idx=163`, 12/12 table row-count parity).

### Confirmed Architecture Gaps Before Multi-Replica Cloud Production
1. **Object Storage (Local-Only Gap):** `backend/app/services/document_storage.py` stores uploaded PDF/TXT files on local disk (`DOCUMENT_UPLOAD_DIR` under `data/documents`). No S3-compatible object storage adapter is implemented yet. Single-replica staging/production must mount a persistent encrypted volume at `/app/data/documents`; multi-replica horizontal scaling requires either a shared POSIX volume (e.g., EFS/Filestore) or an S3 adapter.
2. **External Secret Manager:** Local staging uses `.env` injection. Cloud deployment requires injecting `DATAPILOT_ENCRYPTION_KEY`, `GEMINI_API_KEY`, `DATABASE_URL`, `QUERY_EXECUTION_DATABASE_URL`, `REDIS_URL`, and n8n credentials from AWS/GCP Secret Manager.
3. **n8n Workflow Activation:** All three canonical n8n workflows remain inactive (`active=0`) in local baseline until webhook secrets and `DATAPILOT_API_URL` are bound in the target environment.

### Suggested Staging Resource Sizing (Initial)
- **Backend API:** 2 vCPU, 2–4 GB RAM (`>= 1` worker with persistent volume; `>= 2` once shared storage/S3 is attached).
- **Frontend (Next.js):** 1 vCPU, 1–2 GB RAM.
- **PostgreSQL 18 + pgvector:** 2 vCPU, 4–8 GB RAM, encrypted SSD with automated daily snapshots + PITR.
- **Redis 7:** 1 vCPU, 512 MB–1 GB RAM (private VPC subnet).

### External Inputs & Approval Required Before Cloud Provisioning
1. Explicit user approval to provision paid cloud infrastructure.
2. Target cloud provider/account (AWS ECS/RDS, GCP Cloud Run/Cloud SQL, etc.) and DNS/TLS domain.
3. Billed `GEMINI_API_KEY` (current local key reports `billing_quota_exceeded`).
4. Target secret-manager ARNs/paths for runtime secrets.

---

## 6. Operational Runbook (Local & Staging)

- **Installation & Environment:** Create `.venv` with `pip install -r backend/requirements.txt`, install frontend deps (`cd frontend && npm ci`), and configure `.env` from `.env.example` (or `.env.production.example` for staging).
- **Database Migrations:** Run `.venv/bin/alembic upgrade head` and verify `.venv/bin/alembic current` reports `9c4f2a1d8b3e (head)`.
- **Local Startup & Restart:** Start infra via `docker compose up -d redis` (and `n8n` only when testing automation), run backend with `PYTHONPATH=backend .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000`, and frontend with `cd frontend && npm run dev`. Restart cleanly via `SIGTERM` (`stop_grace_period: 30s` in staging) so SQLAlchemy pools and Redis clients dispose via `lifespan`.
- **Health Checks:** Verify `GET /health/live` (`{"status":"alive"}`), `GET /health/db`, and `GET /health/ready` (`database=connected`, `rate_limiter=redis`).
- **Troubleshooting:**
  - `503 Rate-limiting backend unavailable`: verify Redis is healthy (`docker compose exec redis redis-cli ping`).
  - `billing_quota_exceeded` on AI endpoints: `GEMINI_API_KEY` quota is exhausted; non-AI endpoints (`/health/*`, `/api/datasets/*`, `/api/queries/*`, `/api/analysis/*`, `/api/auth/*`) remain operational.
  - Interrupted `running` investigations after worker crash: stale leases expire after `INVESTIGATION_LEASE_TTL_SECONDS` (`60s`) and recover via `POST /api/investigations/{id}/resume` or `recover_stale_running_investigations`.
