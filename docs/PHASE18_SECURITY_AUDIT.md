# DataPilot AI — Phase 18 Security Audit

**Audit Date:** 2026-12-31
**Scope:** Machine authentication, credential storage, scopes, ownership, idempotency, SSRF, SQL boundaries, rate limiting, and n8n infrastructure.

---

## Findings & Verified Controls

| Security Area | Control Implemented | Verification Evidence |
|---|---|---|
| Machine Credential Storage | `dp_auto_<urlsafe>` hashed with SHA-256 (`token_hash`); plaintext returned once on create/rotate; `hmac.compare_digest` check | `test_credential_lifecycle_scopes_revocation_expiry_and_cross_user_isolation` |
| Revocation & Expiration | Immediate rejection (`401`) for `revoked_at != None`, `is_active == False`, or `expires_at <= now()` | `test_credential_lifecycle_scopes_revocation_expiry_and_cross_user_isolation` |
| Scope Enforcement | Per-endpoint `_require_machine_credential([...])` returning `403` and recording `automation_scope_denied` audit event | `test_credential_lifecycle_scopes_revocation_expiry_and_cross_user_isolation` |
| Cross-User Isolation | All monitors, credentials, executions, investigations, and documents scoped by `owner_id`; cross-user access returns `404` | `test_credential_lifecycle_scopes_revocation_expiry_and_cross_user_isolation` |
| Durable Idempotency | Atomic PostgreSQL `INSERT ... ON CONFLICT DO NOTHING` + `FOR UPDATE` claim (`status="in_progress"|"completed"`, stale-claim recovery) in `automation_idempotency_keys`; document hash includes uploaded file SHA-256 bytes; `409` on payload conflict or active duplicate | `test_cron_timezone_due_monitors_and_atomic_pg_concurrency`, `test_scheduled_metric_no_anomaly_anomaly_idempotency_webhook_and_docs` |
| SSRF Protection | `_validate_webhook_url` rejects non-HTTP(S), embedded credentials, and in production (`APP_ENV=production`) blocks localhost/private/link-local IPs | `test_ssrf_webhook_validation_in_production` |
| SQL Execution Boundary | `MetricMonitor` validates identifiers (`_IDENT_RE`), checks discovered schema/columns, and executes read-only SQL through Phase 5 `execute_query` (`datapilot_query_reader`) | `test_scheduled_metric_no_anomaly_anomaly_idempotency_webhook_and_docs` |
| Rate Limiting & IP Trust | Machine endpoints use Redis-backed `auth_rate_limiter` (`429` + `Retry-After`, `503` fail-closed) and `get_client_ip()` ignores `X-Forwarded-For` | `tests/test_redis_rate_limiting.py` |
| n8n Container Hardening | Bound to `127.0.0.1:5678`, `N8N_ENCRYPTION_KEY` from `.env`, persistent `n8n_data` volume, `headerAuth` on document ingestion webhook, no hardcoded tokens in `n8n/workflows/*.json`, secret redaction (`dp_auto_...` → `***`) in failure workflow | `docker-compose.yml`, `test_live_n8n_workflow_execution_and_restart_persistence` |

## Residual Limitations

1. **Webhook DNS Rebinding:** `_validate_webhook_url` resolves hostnames at monitor creation/update time; outbound webhook calls from n8n should run behind an egress proxy in high-security production deployments.
2. **External Notification Channels:** Slack/Teams/SMTP nodes are not pre-wired with external SaaS credentials; outbound delivery is implemented and tested via HTTP webhook.
3. **Live OpenAI Billing:** Scheduled investigations invoked through n8n require `OPENAI_API_KEY` with active billing for live LLM SQL generation; automated tests use deterministic injected stubs.
