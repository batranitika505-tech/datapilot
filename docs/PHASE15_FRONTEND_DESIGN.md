# DataPilot AI — Phase 15 Design: Complete Frontend Architecture & Plan

**Status:** Implemented, Audited & Accepted (Next.js 15 + React 19 + TypeScript + Tailwind CSS + Recharts; Vitest `14/14` + ESLint + Live FastAPI/PostgreSQL Integration Verified; Live OpenAI Pending Billing)
**Backend Baseline:** Commit `dd774e4` (Phases 1–14 + D-02 `GET /plan` report persistence, Alembic `bdc913b09f65`)

---

## 1. Repository & API Audit Findings

1. **Existing Frontend State:** `frontend/` exists at the repository root as an empty directory. Node.js `v24.19.0` and npm `11.17.0` are available.
2. **Backend CORS & Proxying:** `backend/app/main.py` does not configure `CORSMiddleware`. To integrate cleanly with the existing backend without modifying backend security/CORS configuration, the Next.js app will proxy `/api/:path*` and `/health/:path*` to `process.env.BACKEND_URL || "http://127.0.0.1:8000"` via `next.config.ts` `rewrites`, while still honoring `NEXT_PUBLIC_API_BASE_URL` when explicitly configured.
3. **OpenAPI Contract Summary (108 Schemas):**
   - **System:** `GET /`, `GET /health/db`
   - **Datasets (Phases 1, 4):** `POST /api/datasets/inspect`, `POST /api/datasets/upload`, `GET /api/datasets/`, `GET /api/datasets/{dataset_id}`, `POST /api/datasets/{dataset_id}/import/preview`, `POST /api/datasets/{dataset_id}/import`, `GET /api/datasets/{dataset_id}/imports`, `GET /api/datasets/{dataset_id}/imports/{import_id}`
   - **Connections & Schema Discovery (Phases 3, 6):** `GET/POST /api/connections`, `GET/PATCH/DELETE /api/connections/{id}`, `POST /api/connections/{id}/test`, `POST /api/connections/{id}/refresh`, `GET /api/connections/{id}/schemas`, `GET /api/connections/{id}/tables`, `GET /api/connections/{id}/tables/{table}`, `GET /api/connections/{id}/context`, `GET /api/connections/{id}/context/tables/{schema}/{table}`, `GET /api/connections/{id}/context/relationships`, `GET /api/connections/{id}/context/join-path`
   - **SQL Execution & History (Phases 5, 8, 9):** `POST /api/queries/execute`, `GET /api/queries/history`, `GET /api/queries/{query_id}`, `POST /api/queries/{query_id}/rerun`
   - **NL-to-SQL (Phase 7):** `POST /api/nl-sql/ask`
   - **Documents & RAG (Phase 10):** `POST/GET /api/documents`, `GET/DELETE /api/documents/{id}`, `GET /api/documents/{id}/versions`, `GET /api/documents/{id}/chunks`, `POST /api/documents/{id}/ask`, `POST /api/rag/ask`
   - **Investigations & Orchestration (Phases 8, 11, 12):** `GET/POST /api/investigations`, `GET /api/investigations/{id}`, `GET /api/investigations/{id}/queries`, `POST /api/investigations/orchestrate`, `GET /api/investigations/{id}/plan`, `POST /api/investigations/{id}/resume`, `POST /api/investigations/combined`, `GET /api/investigations/combined/{combined_id}`
   - **Statistical Analysis (Phase 13):** `POST /api/analysis/run`, `GET /api/analysis/{analysis_id}` (9 approved tools; forecasting deferred)
   - **Evidence & Verification (Phase 14):** `POST /api/investigations/{id}/verify`, `GET /api/investigations/{id}/verification`, `GET /api/findings/{id}`, `GET /api/findings/{id}/evidence`, `GET /api/findings/{id}/verification`

---

## 2. Technology Stack & Folder Structure

- **Framework:** Next.js 15 (App Router) + React 19 + strict TypeScript
- **Styling:** Tailwind CSS v4 with explicit DataPilot design tokens (dark-navy navigation `#0B1120`, neutral analytical workspace `#F8FAFC`/`#FFFFFF`, restrained cyan `#0891B2` and violet `#6D28D9` accents)
- **Visualization:** `recharts` (line, bar, scatter, histogram — strictly data-driven from backend `VisualizationResponse`)
- **Icons:** `lucide-react`
- **Testing:** Vitest + `@testing-library/react` + `@testing-library/jest-dom` + `jsdom`

```text
frontend/
├── .env.example
├── next.config.ts
├── package.json
├── tsconfig.json
├── vitest.config.ts
└── src/
    ├── app/
    │   ├── layout.tsx                  # Persistent ApplicationShell (Sidebar + TopBar)
    │   ├── page.tsx                    # Overview dashboard
    │   ├── investigations/
    │   │   ├── page.tsx                # Investigation launcher + list
    │   │   └── [id]/page.tsx           # Centerpiece Investigation Workspace
    │   ├── data-sources/page.tsx       # PostgreSQL connections, Schema Explorer, CSV datasets
    │   ├── documents/page.tsx          # PDF/TXT upload, chunks, versions, RAG Q&A
    │   ├── history/page.tsx            # Query history, provenance, safe reruns
    │   └── analysis/page.tsx           # Statistical & ML runner (9 approved tools)
    ├── components/
    │   ├── layout/                     # ApplicationShell, Sidebar, PageHeader
    │   ├── ui/                         # StatusBadge, EmptyState, ErrorState, LoadingState, Tabs
    │   ├── data/                       # SQLViewer, ResultsTable, VisualizationPanel, StatisticalAnalysisPanel
    │   ├── investigation/              # InvestigationTimeline, FindingCard, EvidencePanel, VerificationPanel, WhyBelieveDrawer
    │   └── sources/                    # ConnectionManagerPanel, SchemaBrowser, DatasetManagerPanel
    └── lib/
        ├── api/                        # client.ts, types.ts, system.ts, connections.ts, datasets.ts, documents.ts, queries.ts, investigations.ts, analysis.ts, verification.ts
        └── format.ts                   # Safe number, date, byte, and duration formatting
```

---

## 3. Core Product & Security Guarantees

1. **Honest Statuses:** Never mark an investigation "Verified" merely because orchestration completed. Phase 14 verification is explicitly requested via `POST /api/investigations/{id}/verify` and displays exact backend statuses (`supported`, `partially_supported`, `contradicted`, `unverifiable`, `unsupported`, `not_applicable`).
2. **"Why Do You Believe This?" Inspector:** Every finding links directly to a dedicated traceability drawer showing the decomposed claims, linked `EvidenceRecord`s, SQL/statistical provenance, document page citations, deterministic checks, advisory semantic checks, and limitations.
3. **Credential & Content Safety:** Passwords are never stored in `localStorage`, `sessionStorage`, URLs, or logs, and are cleared from form state after submission. Document passages are rendered as plain text (never `dangerouslySetInnerHTML`).
4. **No Unsupported Capabilities:** Forecasting, DOCX/XLSX/OCR, arbitrary SQL editing outside approved endpoints, and authentication/RBAC (Phase 16) are never simulated or advertised as live.
