# DataPilot AI — Phase 16 Design: Authentication, Authorization, User Ownership & Operational Security

**Status:** Design Approved for Incremental Implementation (Milestone 16.0)
**Baseline:** Commit `0cea581`, Alembic `bdc913b09f65`

---

## 1. Initial Security Audit Findings (Pre-Phase 16)

1. **Authentication:** None. All 14 FastAPI routers in `backend/app/api/` are unauthenticated.
2. **Authorization & Ownership:** None. No `User` model exists; no resource tables (`database_connections`, `datasets`, `documents`, `query_executions`, `natural_language_queries`, `investigations`, `combined_investigations`, `analysis_runs`, `findings`, `evidence_records`, `verification_runs`) have an `owner_id` foreign key.
3. **IDOR Exposure:** Any caller knowing or guessing a UUID can read, modify, delete, rerun, resume, or verify any resource.
4. **Operational Security Gaps:** No authentication rate limiting, no structured security audit log table, and no formal backup/recovery documentation for Fernet encryption keys (`DATAPILOT_ENCRYPTION_KEY`) and PostgreSQL state.
5. **Preserved Strengths:** Fernet encryption-at-rest for external DB credentials (`backend/app/services/crypto.py`), `pglast` AST validation + read-only `datapilot_query_reader` execution (Phase 5), document prompt-injection isolation (Phase 10), and deterministic verification (Phase 14) are already in place and must be preserved.

---

## 2. Authentication & Session Architecture

- **Mechanism:** Server-side opaque session tokens (`secrets.token_urlsafe(32)`) stored as SHA-256 hashes (`token_hash`) in PostgreSQL `public.user_sessions`, delivered via `HttpOnly`, `SameSite=Lax` cookie (`datapilot_session`). `Authorization: Bearer <token>` is also accepted for non-browser API clients.
- **CSRF Protection:** When authenticating via cookie on mutating requests (`POST`, `PUT`, `PATCH`, `DELETE`), a double-submit `X-CSRF-Token` header matching the `datapilot_csrf` cookie is validated using `hmac.compare_digest` (CSRF is bypassed only for `Authorization: Bearer` requests).
- **Password Hashing:** `cryptography.hazmat.primitives.kdf.scrypt.Scrypt` (`n=2**15, r=8, p=1`, 16-byte random salt, constant-time `hmac.compare_digest`), avoiding custom algorithms or native build risks.
- **Registration Policy:** Public registration (`POST /api/auth/register`) creates `analyst` accounts by default (configurable via `AUTH_ALLOW_PUBLIC_REGISTRATION`). Email is normalized (`strip().lower()`). Password strength requires `>= 10` chars with letters and digits.
- **Login & Enumeration Resistance:** `POST /api/auth/login` returns identical `401 Unauthorized` (`"Invalid email or password"`) for unknown email, wrong password, or inactive account.
- **Logout & Revocation:** `POST /api/auth/logout` revokes the `UserSession` row (`revoked_at = now()`) and clears cookies. Password changes/resets revoke all active sessions for that user.
- **Password Recovery:** No external email provider is configured in DataPilot. Therefore, email-based self-service reset is **explicitly deferred**, and an **admin-assisted single-use hashed reset-token workflow** (`POST /api/auth/admin/users/{id}/reset-token` + `POST /api/auth/reset-password`) is implemented with 15-minute expiry, SHA-256 token hashing, and single-use invalidation.

---

## 3. RBAC Roles & Permission Matrix

Roles: `admin`, `analyst` (default), `viewer`.

| Operation | `admin` | `analyst` | `viewer` |
|---|---|---|---|
| Read own resources (connections, datasets, docs, queries, investigations, analysis, findings) | Yes | Yes | Yes |
| Create/update/delete own resources | Yes | Yes | No (`403`) |
| Execute SQL, NL-SQL, RAG, orchestrate, resume, analyze, verify on own resources | Yes | Yes | No (`403`) |
| Access another user's private resources | **No (`404`)** | **No (`404`)** | **No (`404`)** |
| Manage users (list, role change, activate/deactivate, reset token) & claim legacy `owner_id IS NULL` rows | Yes | No (`403`) | No (`403`) |

---

## 4. Resource Ownership & Legacy Migration Strategy

- **Direct `owner_id` (`UUID`, `FK -> users.id ON DELETE SET NULL`, indexed):** Added to `database_connections`, `datasets`, `documents`, `query_executions`, `natural_language_queries`, `investigations`, `combined_investigations`, `analysis_runs`, `findings`, `evidence_records`, and `verification_runs`.
- **Inherited Ownership:** Child tables (`discovered_*`, `semantic_*`, `dataset_imports`, `document_chunks`, `investigation_steps`, `investigation_step_attempts`, `finding_evidence`) inherit ownership from their parent resource and are always queried/verified through parent ownership checks.
- **Cross-User Policy:** Unauthorized access by UUID returns `404 Not Found` (preventing resource enumeration) and never leaks existence or metadata.
- **Legacy Records (`owner_id IS NULL`):** Existing single-user rows remain `owner_id = NULL` on migration upgrade (never made public, never auto-assigned to an arbitrary new user). An `admin` (bootstrapped via `scripts/bootstrap_admin.py` or `AUTH_BOOTSTRAP_ADMIN_*`) can explicitly claim legacy rows via `POST /api/auth/admin/claim-legacy`.

---

## 5. Operational Security Controls

- **In-Memory Rate Limiting:** Sliding-window per-IP/key limiter on `/api/auth/register`, `/api/auth/login`, `/api/auth/reset-password` (process-local limitation documented; distributed Redis limiter deferred).
- **Security Audit Logging:** Persistent `public.security_audit_logs` table recording `login_success`, `login_failed`, `logout`, `register`, `password_reset`, `user_status_changed`, `role_changed`, `authorization_denied`, `resource_deleted`, and `legacy_claimed` without logging passwords, hashes, tokens, or encryption keys.
- **SQL & Upload Limits Preserved:** Phase 5 read-only `datapilot_query_reader` + `pglast` AST validation and Phase 4/10 upload size limits remain strictly enforced.


---

## Rate-Limiting Architecture & Limitations

`RedisRateLimiter` ([rate_limit.py](file:///Users/nitika/Desktop/datapilot/backend/app/services/rate_limit.py)) is the default rate-limiting backend when `APP_ENV="production"` (or `RATE_LIMIT_BACKEND="redis"`), enforcing an atomic Redis Lua sliding-window (`TIME` + `ZREMRANGEBYSCORE` + `ZCARD` + `ZADD` + `PEXPIRE`) on `POST /api/auth/register`, `POST /api/auth/login`, and `POST /api/auth/reset-password` keyed by `datapilot:ratelimit:<policy>:<client_ip>`. `InMemoryRateLimiter` remains available for isolated unit tests and local single-worker development (`RATE_LIMIT_BACKEND="memory"` is rejected in production). When Redis is unavailable, protected auth routes fail closed with HTTP `503` (and `GET /health/ready` reports `503`) without falling back to in-memory counters or leaking credentials.

- **Per-process state:** Event timestamps are stored in process memory (`self._events`). Restarting the server resets all counters.
- **Multi-worker / multi-instance limitations:** Under multi-worker Uvicorn/Gunicorn or horizontally scaled instances, each worker maintains an independent counter, so an attacker can multiply allowed attempts by the number of workers/instances.
- **IP-based bypass considerations:** `get_client_ip()` reads `request.client.host` (or proxy headers only if configured at the reverse-proxy layer). Attackers rotating source IPs or sharing NAT gateways can bypass or contend on per-IP buckets; distributed/Redis-backed rate limiting remains deferred.

---

## Backup & Recovery Procedures (Manual)

DataPilot AI **does not include automated backup scheduling**. Operators must perform manual backups of the PostgreSQL database, encryption key, application secrets, and uploaded files together.

### 1. PostgreSQL Database Backup & Restoration
- **Backup (`pg_dump` custom format):**
  ```bash
  pg_dump --format=custom --no-owner --no-acl \
    --dbname="postgresql://postgres:<password>@localhost:5432/datapilot" \
    --file="datapilot_backup_$(date +%Y%m%d_%H%M%S).dump"
  ```
- **Restoration (`pg_restore`):**
  ```bash
  createdb -h localhost -U postgres datapilot_restored
  pg_restore --no-owner --no-acl --dbname="postgresql://postgres:<password>@localhost:5432/datapilot_restored" \
    datapilot_backup_YYYYMMDD_HHMMSS.dump
  ```
- **Migration considerations during restoration:** Always restore into a clean target database or ensure the schema matches the dump's `alembic_version`. After restoring, verify and advance migrations if deploying newer code:
  ```bash
  PYTHONPATH=backend .venv/bin/alembic current
  PYTHONPATH=backend .venv/bin/alembic upgrade head
  PYTHONPATH=backend .venv/bin/alembic check
  ```

### 2. `DATAPILOT_ENCRYPTION_KEY` & Application Secret Backup
- **What to back up:** Back up `DATAPILOT_ENCRYPTION_KEY`, `DATABASE_URL` / `DB_*` credentials, `QUERY_EXECUTION_DATABASE_URL`, and `OPENAI_API_KEY` from `.env` in a secure secrets manager or encrypted offline vault (never commit `.env` or real secrets to Git).
- **Consequences of losing `DATAPILOT_ENCRYPTION_KEY`:** All stored `encrypted_password` and `encrypted_execution_password` values in `database_connections` become permanently undecryptable; every external database connection credential must be re-entered/rotated.
- **Uploaded files:** Back up `data/uploads/` (CSV datasets) and `data/documents/` (PDF/TXT sources) alongside the database dump so stored `storage_path` and `storage_key` references remain valid.

### 3. Post-Restore Verification
1. Run `PYTHONPATH=backend .venv/bin/alembic current` and confirm head matches `3574526b3a92` (or current release).
2. Hit `GET /health/db` and confirm `200 OK`.
3. Sign in via `POST /api/auth/login` (or `frontend /login`) and verify user sessions, datasets, documents, and an external connection test (`POST /api/connections/{id}/test`) succeed, confirming `DATAPILOT_ENCRYPTION_KEY` decrypts stored credentials cleanly.
