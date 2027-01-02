# DataPilot AI — Security Architecture & Controls

- **Authentication & Sessions:** Scrypt password hashing, `HttpOnly` session cookies (`AUTH_COOKIE_SECURE=true` in production), `X-CSRF-Token` double-submit protection on mutating cookie requests, and `Authorization: Bearer` API tokens.
- **RBAC & User Ownership:** `admin`, `analyst`, and `viewer` roles (`require_admin`, `require_analyst_or_admin`, `get_current_user`). Top-level resources enforce `owner_id` isolation; transaction-safe last-admin lockout protection prevents deactivating or demoting the final admin.
- **Distributed Rate Limiting:** Atomic Redis Lua sliding-window limiter (`rate_limit.py`) across Uvicorn workers, failing closed (`503`) in production when Redis is unavailable.
- **SQL Execution Defense-in-Depth:** LLM-generated SQL is AST-parsed via `pglast` (read-only `SELECT`/`WITH` only, schema/table allowlist, positional `$1` parameters) and executed via `datapilot_query_reader` (`SELECT`-only on `datapilot_data`, `SET LOCAL statement_timeout`, bounded rows/bytes).
- **Document & Prompt-Injection Defense:** Filename/MIME/`%PDF-` magic-byte/size validation (`document_storage.py`), atomic `os.replace`, `owner_id` scoping on vector/FTS retrieval, and untrusted-data framing in LLM prompts.
- **Encryption & Secrets:** External DB passwords encrypted with Fernet (`DATAPILOT_ENCRYPTION_KEY`); `.env` excluded from Git and Docker images; zero secrets in logs or webhook error notifications.
