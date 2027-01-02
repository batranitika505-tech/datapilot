# DataPilot AI — Reproducible Demo Script & Shot List

> **Note:** This is a written walkthrough and shot list; no video file is claimed to exist. For offline/quota-blocked demonstrations, use `scripts/run_e2e_backend.py` (deterministic stub LLM/embeddings) against `datapilot_test`.

## Pre-Demo Startup Commands
```bash
# 1. Start Redis (if using Docker)
docker compose up -d redis

# 2. Start Backend (real Gemini mode, or scripts/run_e2e_backend.py for offline demo)
PYTHONPATH=backend .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

# 3. Start Frontend
cd frontend && npm run dev
```

## Shot List & Interaction Sequence
1. **Sign In (`/login`):** Authenticate as analyst/admin (`HttpOnly` cookie + CSRF token).
2. **Overview Dashboard (`/`):** Show active connections, recent investigations, and system readiness.
3. **Data Sources (`/data-sources`):** Upload synthetic NovaLab CSV, import into `datapilot_data`, and inspect discovered schema/columns.
4. **Documents (`/documents`):** Upload synthetic `.txt` / `.pdf` operational note, inspect chunking & embedding status.
5. **Investigations (`/investigations`):** Submit combined question (e.g., `"What is the daily revenue trend and why did reactor yield drop?"`).
6. **Investigation Detail (`/investigations/[id]`):**
   - **Timeline / Plan:** Show `Question -> Plan -> Query/Retrieve -> Analyze -> Verify -> Explain` steps.
   - **SQL & Data:** Inspect generated read-only SQL and bounded result table.
   - **Visualization:** Show auto-selected Recharts chart + methodology note.
   - **Documents & Citations:** Show retrieved chunk passage and citation IDs.
   - **Evidence & Verification ("Why do you believe this?" drawer):** Show `VerificationRun` status, limitations, and uncertainty (observational data does not prove causation).
7. **History & Export (`/history`):** Reopen past investigation and export report.
8. **Admin / Automation (`/admin`, `/automation`):** Show RBAC user management and n8n monitor/execution console.
