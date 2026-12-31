# DataPilot AI — Phase 18: n8n Setup & Operations Guide

## 1. Local Docker Infrastructure

`docker-compose.yml` runs pinned images bound to `127.0.0.1` only:
- `redis:7.4.2-alpine` (`127.0.0.1:6379:6379`, persistent volume `redis_data`, healthcheck `redis-cli ping`)
- `n8nio/n8n:1.88.0` (`127.0.0.1:5678:5678`, persistent volume `n8n_data`, healthcheck `http://127.0.0.1:5678/healthz`)

### Environment Configuration (`.env`)
Generate a strong encryption key before first startup (never commit `.env`):
```bash
openssl rand -hex 32
```
Set in `.env`:
```ini
N8N_ENCRYPTION_KEY=<64-hex-char-key>
N8N_HOST=127.0.0.1
N8N_PROTOCOL=http
N8N_WEBHOOK_URL=http://127.0.0.1:5678/
N8N_TIMEZONE=UTC
AUTOMATION_IDEMPOTENCY_TTL_HOURS=24
```

### Start, Verify & Stop
```bash
# Start Redis and n8n
docker compose up -d redis n8n

# Verify health
docker compose ps
curl -s http://127.0.0.1:5678/healthz
docker compose exec redis redis-cli ping

# Stop (preserves n8n_data and redis_data volumes)
docker compose stop n8n redis
```

---

## 2. Issuing, Configuring, Rotating & Revoking Credentials

1. Sign in to DataPilot (`http://127.0.0.1:3000/automation`) as an `analyst` or `admin`.
2. Issue a scoped machine token (`POST /api/automation/credentials`). Copy the `dp_auto_...` token immediately; it is stored as a SHA-256 hash and never displayed again.
3. In n8n (`http://127.0.0.1:5678`), create an **HTTP Header Auth** credential:
   - **Header Name:** `X-Automation-Token`
   - **Value:** `dp_auto_...`
4. Rotate (`POST /api/automation/credentials/{id}/rotate`) or revoke (`POST /api/automation/credentials/{id}/revoke`) at any time from `/automation` or the API.

---

## 3. Importing Version-Controlled Workflows

Workflow exports live in `n8n/workflows/`:
- `scheduled_metric_investigation.json`
- `document_ingestion.json`
- `failure_notification.json`

Import via CLI into the running container:
```bash
for f in n8n/workflows/*.json; do
  docker compose exec -T n8n n8n import:workflow --input=/dev/stdin < "$f"
done
docker compose exec -T n8n n8n list:workflow
```

Set in n8n's environment (no `DATAPILOT_MONITOR_ID` is needed — `scheduled_metric_investigation.json` queries `GET /api/automation/monitors/due` every minute and evaluates each enabled monitor's `schedule_cron` and IANA `timezone` automatically):
- `DATAPILOT_API_URL=http://host.docker.internal:8000` (or your HTTPS production URL)
- `DATAPILOT_FAILURE_WEBHOOK_URL=https://your-alerts-endpoint.example/webhook`

### Credential & Workflow Settings Checklist (User Configuration Required)
1. **Outbound DataPilot Auth (`httpHeaderAuth`):** Create an HTTP Header Auth credential (`X-Automation-Token: dp_auto_...`) in n8n and attach it to every HTTP Request node targeting DataPilot.
2. **Incoming Document Webhook Auth (`headerAuth`):** Create a **separate** HTTP Header Auth credential (e.g. `X-Webhook-Secret: <strong-random-secret>`) and assign it to the `Authenticated Document Webhook` node in `document_ingestion.json` so unauthenticated callers cannot trigger uploads.
3. **Automatic Error Workflow Assignment:** Open `scheduled_metric_investigation.json` and `document_ingestion.json` → **Settings → Error Workflow** → select `DataPilot - Failure Notification` so genuine runtime failures automatically record sanitized errors (`notification_status="pending"`) and send the external alert webhook.
4. **Activation:** Activate all three workflows in n8n after assigning credentials and error workflow settings.
