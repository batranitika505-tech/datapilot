# DataPilot AI — Phase 18: n8n Automation API Contract

## 1. User/UI Management Endpoints (Session + CSRF + RBAC)

- `POST /api/automation/credentials` (`201`, `require_analyst_or_admin`): Issue scoped machine credential (`dp_auto_...` returned once).
- `GET /api/automation/credentials` (`200`, `get_current_user`): List caller's credentials (prefix, scopes, status, `last_used_at`, `last_used_ip`; never returns hashes or plaintext).
- `POST /api/automation/credentials/{credential_id}/rotate` (`200`, `require_analyst_or_admin`): Rotate token and invalidate previous secret.
- `POST /api/automation/credentials/{credential_id}/revoke` (`200`, `require_analyst_or_admin`): Permanently deactivate credential.
- `POST /api/automation/monitors` (`201`, `require_analyst_or_admin`): Create approved `MetricMonitor` validated against `owner_id`, `DatabaseConnection`, discovered schema/columns (when discovered), SQL identifier rules, and SSRF-safe webhook URL.
- `GET /api/automation/monitors` (`200`, `get_current_user`): List caller's metric monitors.
- `PATCH /api/automation/monitors/{monitor_id}` (`200`, `require_analyst_or_admin`): Enable/disable or update threshold/schedule/webhook.
- `DELETE /api/automation/monitors/{monitor_id}` (`204`, `require_analyst_or_admin`): Delete caller's monitor.
- `GET /api/automation/executions` (`200`, `get_current_user`): Paginated execution history (`status`, `limit`, `offset`) scoped to caller `owner_id`.
- `GET /api/automation/executions/{execution_id}` (`200`, `get_current_user`): Single execution record (`404` for other users).

---

## 2. Machine-to-Machine Endpoints (`X-Automation-Token` / `Bearer dp_auto_...`)

All machine endpoints enforce Redis-backed rate limiting (`429` + `Retry-After`, `503` fail-closed when Redis unavailable), constant-time SHA-256 token verification, expiry/revocation checks, required scopes, and strict `owner_id` ownership.

- `GET /api/automation/monitors/due`
  - **Scopes:** `automation:execute`, `investigations:create`
  - **Behavior:** Evaluates each enabled `MetricMonitor`'s 5-field `schedule_cron` in its configured IANA `timezone`, skips monitors already run in the current minute, and returns deterministic `idempotency_key` (`sched:<monitor_id>:<YYYYMMDDTHHMM>`).
- `POST /api/automation/run-monitor/{monitor_id}`
  - **Scopes:** `automation:execute`, `investigations:create`
  - **Headers:** `Idempotency-Key` (optional; atomic PostgreSQL claim via `INSERT ... ON CONFLICT DO NOTHING` + `FOR UPDATE`, `status="in_progress"|"completed"`, stale claim recovery; replays identical `request_hash` with `idempotent_replay=true`, rejects mismatched payload or in-progress duplicate with `409`)
  - **Behavior:** Evaluates bounded read-only SQL aggregation via Phase 5 `execute_query`. Returns `status="no_anomaly"` (`anomaly_detected=false`) if normal, or triggers Phase 12 `orchestrate_investigation()` + Phase 14 verification and returns `investigation_id`, `investigation_status`, and `verification_status`.
- `GET /api/automation/investigations/{investigation_id}/report`
  - **Scopes:** `investigations:read`, `reports:read`
  - **Behavior:** Returns `is_terminal`, `status`, `question`, `summary`, `verification_status`, `findings`, `evidence_count`, `limitations`, and `report_path`.
- `POST /api/automation/documents` (`201` when `ready`, `422` when extraction/embedding/ingestion fails)
  - **Scopes:** `documents:create`
  - **Headers:** `Idempotency-Key` (optional; canonical request hash includes uploaded file **SHA-256 content hash** alongside filename and title, preventing duplicate ingestion on retry and returning `409` if different bytes reuse the same key)
  - **Body:** `multipart/form-data` (`file` `.pdf`/`.txt`, optional `title`), delegated to Phase 10 `upload_and_ingest_document()`. Only `Document.status == "ready"` returns `201`/`completed`; failed extraction/embedding persists `AutomationExecution(status="failed")` and returns `422`.
- `POST /api/automation/executions/{execution_id}/polling-timeout`
  - **Scopes:** `automation:execute`
  - **Body:** `{ "poll_attempts": int, "elapsed_seconds": int, "error_message": str }` — records bounded polling exhaustion (`status="timed_out"`, `error_category="polling_timeout"`).
- `POST /api/automation/executions/{execution_id}/notification`
  - **Scopes:** `automation:execute`
  - **Body:** `{ "notification_status": "delivered" | "failed", "retry_count": int, "error_category": str?, "error_message": str? }` — updates notification outcome without overwriting completed investigation status.
- `POST /api/automation/failures` (`201`)
  - **Scopes:** `automation:execute`
  - **Behavior:** Persists sanitized n8n workflow failure records with `correlation_id` and `notification_status="pending"` (only transitions to `"delivered"` or `"failed"` via `POST /api/automation/executions/{execution_id}/notification` after external webhook delivery is attempted).
