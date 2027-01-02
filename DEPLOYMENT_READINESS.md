# DataPilot AI — Deployment Readiness

**Last Updated:** 2027-01-02
**Overall Deployment Status:** Local Docker Runtime & Staging Compose Verified (`NOT_CLOUD_DEPLOYED`)

| Area | Status | Evidence / Details | Outstanding Risks / Prerequisites |
| --- | --- | --- | --- |
| **Docker Compose Config** | `VERIFIED` | `docker compose -f docker-compose.staging.yml config --quiet` exited `0`; fixed PG18 volume mount (`/var/lib/postgresql`). | Local staging verified; cloud infra not provisioned. |
| **Docker Image Builds** | `VERIFIED` | Built `datapilot-backend:verify` and `datapilot-frontend:verify` (non-root `uid=100(datapilot)`, no `.env` embedded, healthchecks configured). | None locally. |
| **Container Smoke Tests** | `VERIFIED` | Isolated `datapilot_staging_verify` stack (`pgvector:pg18`, `redis:7.4.2-alpine`, `backend`, `frontend`): `alembic upgrade head` -> `9c4f2a1d8b3e`, `/health/live` & `/health/db` & `/health/ready` & `/login` all `200`, restart persistence verified. | Local container runtime only; not cloud deployed. |
| **Database Compatibility** | `VERIFIED` | Local PostgreSQL 18.4 + `pgvector 0.8.1`; staging aligned to `pgvector/pgvector:pg18`; Alembic head `9c4f2a1d8b3e` on both `datapilot` and `datapilot_test`. | Execute `scripts/provision_query_role.sql` on fresh cloud DBs. |
| **Migrations** | `VERIFIED` | `alembic current` -> `9c4f2a1d8b3e (head)`; isolated `pg_dump`/`pg_restore` preserves revision and 12-table parity. | Run `alembic upgrade head` in staging/prod release step before starting app workers. |
| **Persistent Storage** | `PARTIAL` | `docker-compose.staging.yml` mounts `postgres_data`, `redis_data`, `datapilot_uploads` (`/app/data`). | Single-host volume only; multi-node requires shared POSIX volume or S3 adapter (`KI-01`). |
| **Environment & Secrets** | `VERIFIED` (Local) | `.env` excluded from Git; `.env.example` & `.env.production.example` use placeholders; `DATAPILOT_ENCRYPTION_KEY` Fernet round-trip verified. | Wire AWS/GCP Secret Manager in cloud; never rotate `DATAPILOT_ENCRYPTION_KEY` without re-encryption migration. |
| **TLS & CORS** | `DOCUMENTED` | `AUTH_COOKIE_SECURE=true` and `CORS_ORIGINS` documented in `PRODUCTION_DEPLOYMENT_AND_OPERATIONS.md`. | Terminate TLS at cloud ALB/reverse proxy. |
| **Health Checks** | `VERIFIED` | `/health/live`, `/health/db`, `/health/ready` (DB + Redis fail-closed `503`), `X-Request-ID` correlation middleware verified live on Uvicorn. | Configure cloud target-group health checks on `/health/ready` and `/health/live`. |
| **Logging & Monitoring** | `IMPLEMENTED` | Structured exception logging with `request_id`; zero secrets in logs verified. | Connect stdout/stderr to CloudWatch/GCP Logging and alert on `5xx` / `503` spikes. |
| **CI/CD** | `IN_PROGRESS` | Adding `.github/workflows/ci.yml` for non-live backend, frontend, migration, and Docker build checks. | Cloud deploy workflow remains approval-gated (`NOT_DEPLOYED`). |
| **Cloud Provisioning** | `BLOCKED` | No cloud infrastructure provisioned or paid services created. | Requires explicit user approval, cloud account, domain/TLS, and Secret Manager ARNs. |
