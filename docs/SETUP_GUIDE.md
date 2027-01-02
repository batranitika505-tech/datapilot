# DataPilot AI — Local & Staging Setup Guide

## 1. Prerequisites
- **Python:** `3.13+`
- **Node.js / npm:** `Node 22+` / `npm 10+`
- **PostgreSQL:** `18.4` with `pgvector` (`0.8.x`)
- **Redis:** `7.4+` (required for `RATE_LIMIT_BACKEND=redis` / `APP_ENV=production`)
- **Docker / Docker Compose:** Optional for containerized Redis, n8n, or staging stack

---

## 2. Environment Configuration
1. Copy `.env.example` to `.env`:
   ```bash
   cp .env.example .env
   ```
2. **Mandatory variables:**
   - `DATABASE_URL`: PostgreSQL connection string for `datapilot`
   - `QUERY_EXECUTION_DATABASE_URL`: Restricted `datapilot_query_reader` connection string (`SELECT`-only on `datapilot_data`)
   - `DATAPILOT_ENCRYPTION_KEY`: Fernet key for encrypting external DB credentials (never regenerate casually)
   - `AUTH_SECRET_KEY`: Random `>= 32`-char session signing secret
   - `REDIS_URL`: e.g. `redis://localhost:6379/0`
3. **AI & Automation (Optional for offline mode; Mandatory for live AI/n8n):**
   - `GEMINI_API_KEY`: Billed Google Gemini API key (`gemini-3.5-flash-lite` + `gemini-embedding-2`)
   - `N8N_ENCRYPTION_KEY`: n8n credential encryption key

---

## 3. Database Setup & Migrations
1. Create `datapilot` and isolated `datapilot_test` databases with `CREATE EXTENSION IF NOT EXISTS vector;`.
2. Provision restricted query roles (`datapilot_data_owner`, `datapilot_query_reader`):
   ```bash
   psql -d datapilot -f scripts/provision_query_role.sql
   ```
3. Run Alembic migrations:
   ```bash
   .venv/bin/alembic upgrade head
   .venv/bin/alembic current  # Expected: 9c4f2a1d8b3e (head)
   ```

---

## 4. Running Locally
1. **Start Redis:** `docker compose up -d redis`
2. **Start Backend:**
   ```bash
   PYTHONPATH=backend .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```
3. **Bootstrap Initial Admin:**
   ```bash
   PYTHONPATH=backend .venv/bin/python scripts/bootstrap_admin.py --email admin@example.com --display-name "Admin"
   ```
4. **Start Frontend:**
   ```bash
   cd frontend && npm ci && npm run dev
   ```
5. **Verify Health:** `curl http://127.0.0.1:8000/health/live` and `curl http://127.0.0.1:8000/health/ready` (`200 OK`).

---

## 5. Troubleshooting
- **`503 Rate-limiting backend unavailable`:** Redis is not running or `REDIS_URL` is unreachable.
- **`billing_quota_exceeded`:** Gemini API quota exhausted; offline endpoints, SQL/dataset/analysis tools, and mock tests remain functional.
- **`TEST_DATABASE_URL` rejected:** Ensure test runs target an isolated `*_test` database (never `datapilot`) and Redis DB `15`.
