# DataPilot AI — System Architecture Diagram

```mermaid
flowchart LR
    U["User Browser (Next.js 15 / React 19)"] -->|"HTTPS / Cookie + CSRF / Bearer"| FE["Next.js Frontend (:3000)"]
    FE -->|"REST JSON /api/*"| API["FastAPI Monolith (:8000)"]

    subgraph Backend["FastAPI Modular Monolith (backend/app)"]
        AUTH["Auth, RBAC & Ownership (Scrypt, CSRF, M2M)"]
        ORCH["Phase 12 Orchestrator (Route -> DAG Plan -> Lease/Checkpoint Executor)"]
        SQL["Phase 5/7 NL-to-SQL & pglast AST Validator"]
        RAG["Phase 10 Document Ingestion & Hybrid pgvector+FTS RAG"]
        STAT["Phase 13 Controlled Python Analysis (9 Approved Tools)"]
        VER["Phase 14 Evidence & Claim Verification Engine"]
    end

    API --> AUTH
    AUTH --> ORCH
    ORCH --> SQL
    ORCH --> RAG
    ORCH --> STAT
    ORCH --> VER

    AUTH <-->|"Lua Sliding-Window Rate Limit"| REDIS[("Redis 7 (:6379)")]
    SQL -->|"READ ONLY (datapilot_query_reader)"| PGDATA[("PostgreSQL 18 + pgvector (:5432)\nManaged Schema: datapilot_data")]
    ORCH <-->|"Metadata, Leases, Findings"| PGMETA[("PostgreSQL 18 (:5432)\nSchema: public")]
    RAG <-->|"HNSW Cosine + FTS"| PGMETA
    RAG <-->|"PDF/TXT Files"| STORAGE[("Local Disk Storage\n(data/documents/)")]

    ORCH -->|"Structured Outputs"| GEMINI["Google Gemini API\n(gemini-3.5-flash-lite)"]
    RAG -->|"1536d Embeddings"| GEMINI

    N8N["n8n Automation (:5678)\n(3 Canonical Workflows, Inactive Baseline)"] -->|"Bearer dp_auto_... + Idempotency-Key"| API
    N8N -->|"Sanitized Failure Webhook"| WH["Failure Webhook Receiver (:18080)"]
```
