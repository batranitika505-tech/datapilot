# DataPilot AI — Phase 18: n8n Automation Integration Design

**Status:** Approved Design (Pre-Implementation)
**Baseline Commit:** `22b5223` (`main`)
**Last Updated:** 2026-12-31

---

## 1. Existing Architecture Findings

- **Backend Monolith:** FastAPI (`backend/app/main.py`) + PostgreSQL 18.4 (`pgvector` v0.8.1) + SQLAlchemy 2.0 + Alembic (`32d796e77d48` head).
- **Authentication & Security (Phase 16):** Scrypt password hashing, `UserSession` (HttpOnly cookies + CSRF double-submit + Bearer tokens), RBAC (`admin`, `analyst`, `viewer`), strict `owner_id` filtering (`404` on cross-user access), Redis-backed distributed rate limiting (`RateLimiter` Lua sliding-window in `rate_limit.py`, `503` fail-closed in production), and `SecurityAuditLog`.
- **Investigations & Verification (Phases 12–14):** `orchestrate_investigation()` runs bounded DAG steps with lease/heartbeat crash recovery (`INVESTIGATION_LEASE_TTL_SECONDS=60`) and automatic Phase 14 deterministic verification (`VerificationRun`, `Finding`, `EvidenceRecord`).
- **Documents & RAG (Phase 10):** `upload_and_ingest_document()` handles `.pdf`/`.txt` validation, page-aware chunking, embeddings, and `pgvector` indexing.
- **Infrastructure:** `docker-compose.yml` currently runs `redis:7.4.2-alpine` on `127.0.0.1:6379`.

---

## 2. Integration Architecture & Separation of Responsibilities

- **DataPilot AI (Analytical Authority):** Owns authentication, RBAC, `owner_id` isolation, metric validation, SQL execution (`datapilot_query_reader`), anomaly evaluation, investigation orchestration, Phase 14 verification, document ingestion, idempotency, and execution history.
- **n8n (Workflow Orchestrator):** Owns schedule triggers, webhook receivers, bounded polling/retry orchestration, workflow branching (no-anomaly vs qualifying anomaly vs failure), and outbound report/failure notification delivery.
- **Strict Boundaries:** n8n never receives raw PostgreSQL credentials, never executes arbitrary SQL/Python, never accesses DataPilot tables directly, and never fabricates findings.

```text
n8n Schedule / Webhook Trigger
  │  (X-Automation-Token: dp_auto_...)
  ▼
DataPilot FastAPI (/api/automation/*)
  ├── AutomationCredential auth + scope check + Redis rate limit
  ├── MetricMonitor evaluation (controlled SQL via Phase 5 query_execution)
  ├── IdempotencyRecord (owner + credential + operation + request_hash)
  ├── Phase 12 orchestrate_investigation() + Phase 14 verify_investigation_findings()
  └── AutomationExecution audit & history
  │
  ▼
n8n polls status / retrieves report ──► Notification Webhook / Email / Slack
```

---

## 3. Machine-to-Machine Authentication Model

- **Model:** `AutomationCredential` (`automation_credentials` table):
  - `id`, `owner_id` (`users.id`, `ON DELETE CASCADE`), `name`, `key_prefix` (first 12 chars for display), `token_hash` (SHA-256 hex of `dp_auto_<secret>`), `scopes_json` (validated subset of `ALLOWED_AUTOMATION_SCOPES`), `is_active`, `expires_at`, `revoked_at`, `last_used_at`, `last_used_ip`, `created_at`.
- **Scopes:**
  - `investigations:create`, `investigations:read`, `documents:create`, `documents:read`, `reports:read`, `automation:execute`.
- **Security Rules:**
  - Plaintext token (`dp_auto_<urlsafe>`) is returned **once** on creation/rotation and never stored or logged.
  - Machine endpoints authenticate via `Authorization: Bearer dp_auto_...` or `X-Automation-Token: dp_auto_...` (no CSRF cookie required for header-authenticated machine calls, while user management UI endpoints use standard Phase 16 session + CSRF + `require_analyst_or_admin`).
  - Constant-time hash comparison (`hmac.compare_digest`), active/non-revoked/non-expired checks, strict `owner_id` binding (ignoring any untrusted user IDs in payloads), `get_client_ip()` ignoring `X-Forwarded-For`, and Redis rate limiting under `automation:<ip>` / `automation_cred:<prefix>`.

---

## 4. Data Models & API Contracts

### New Tables (Single Alembic Migration)
1. `public.automation_credentials`: Machine credentials, scopes, revocation/expiry, last-used metadata.
2. `public.metric_monitors`: Approved scheduled monitor configs (`owner_id`, `connection_id`, `name`, `metric_name`, `schema_name`, `table_name`, `value_column`, `time_column`, `aggregation` [`avg`|`sum`|`count`|`min`|`max`], `window_days`, `baseline_days`, `comparison_method` [`upper_threshold`|`lower_threshold`|`pct_change`], `threshold_value`, `direction` [`above`|`below`|`abs`], `min_samples`, `question_template`, `schedule_cron`, `timezone`, `notification_webhook_url`, `is_enabled`).
3. `public.automation_idempotency_keys`: Durable deduplication (`owner_id`, `operation`, `idempotency_key`, `request_hash`, `response_status`, `response_body_json`, `expires_at`, unique constraint on `(owner_id, operation, idempotency_key)`).
4. `public.automation_executions`: Full execution observability (`owner_id`, `credential_id`, `monitor_id`, `workflow_name`, `n8n_execution_id`, `trigger_type`, `idempotency_key`, `correlation_id`, `status`, `anomaly_detected`, `observed_value`, `baseline_value`, `threshold_value`, `investigation_id`, `document_id`, `notification_status`, `error_category`, `error_message`, `retry_count`, `started_at`, `completed_at`, `duration_ms`).

### Endpoints
- **User/UI Management (`/api/automation/credentials`, `/api/automation/monitors`, `/api/automation/executions`):** Protected by Phase 16 session + `require_analyst_or_admin` / `get_current_user`.
- **n8n Machine Endpoints (`/api/automation/run-monitor/{monitor_id}`, `/api/automation/investigations/{investigation_id}/report`, `/api/automation/documents`, `/api/automation/executions/{execution_id}/notification`):** Protected by `AutomationCredential` + required scope + `owner_id` check + durable `Idempotency-Key` header support (`409` on hash mismatch, replay cached response on exact match).

---

## 5. Execution Lifecycle, Idempotency, Retries & Failure Handling

- **Workflow A (Scheduled Metric Investigation):**
  1. n8n Schedule Trigger → `POST /api/automation/run-monitor/{monitor_id}` with `Idempotency-Key`.
  2. DataPilot validates monitor ownership & enabled state, runs bounded read-only SQL aggregation via Phase 5 `execute_readonly_query` (strict identifier quoting, `execution_username` / read-only enforcement, no arbitrary SQL), evaluates deterministic anomaly rule (`upper_threshold`, `lower_threshold`, or `pct_change`).
  3. **No anomaly:** Persists `AutomationExecution(status="no_anomaly", anomaly_detected=False)` and returns immediately.
  4. **Qualifying anomaly:** Triggers `orchestrate_investigation()` (Phase 12 + Phase 14 verification), persists `AutomationExecution` with `investigation_id` and `correlation_id`.
  5. n8n polls `GET /api/automation/investigations/{investigation_id}/report` up to bounded max iterations until terminal status (`completed`, `partial`, `failed`, `blocked`, `unanswerable`).
  6. n8n delivers report to configured destination (webhook) and records `notification_status` separately (`POST /api/automation/executions/{execution_id}/notification`) so notification failure never overwrites a completed investigation.
- **Workflow B (New Document Ingestion):**
  - n8n Webhook/Trigger → `POST /api/automation/documents` (multipart `.pdf`/`.txt`, `Idempotency-Key`, `documents:create` scope) → Phase 10 `upload_and_ingest_document()` → records `AutomationExecution` → optional notification.
- **Workflow C (Failure Notification):**
  - Dedicated error-handling workflow triggered on workflow failure, delivering sanitized correlation ID, error category, and safe message without secrets.

---

## 6. n8n Infrastructure (`docker-compose.yml`)

- Pinned image: `n8nio/n8n:1.88.0` bound to `127.0.0.1:5678:5678`.
- Persistent volume `n8n_data:/home/node/.n8n` so workflows and credentials survive container restarts.
- `N8N_ENCRYPTION_KEY` supplied via `.env` (never committed).
- Health check on `http://127.0.0.1:5678/healthz`.
- `extra_hosts: ["host.docker.internal:host-gateway"]` so containerized n8n can call local FastAPI (`http://host.docker.internal:8000`) and test webhook receivers during local integration tests.

---

## 7. Milestones & Testing Strategy

- **Milestones:** 18.1 Infrastructure → 18.2 Auth & Models + Migration → 18.3–18.11 Automation Services, Metric Monitor, Idempotency, Execution History, Document & Notification Endpoints → 18.12 Importable Workflows (`n8n/workflows/*.json`) → 18.13 Frontend `/automation` Console → 18.14 Unit, API, Live n8n Container Integration, E2E, Security Audit, Full Regression & Docs.
- **Known Limitations:** Live external SaaS notifications (Slack/Teams/SMTP) are optional; automated tests verify real HTTP webhook delivery to a controlled local receiver. Live OpenAI calls remain gated by billing; deterministic/stubbed LLM providers can be injected for automated E2E verification.
