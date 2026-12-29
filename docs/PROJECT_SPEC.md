# DataPilot AI — Project Specification

## 1. Product Purpose

DataPilot AI is an evidence-driven AI data investigation platform designed around the workflow:

**Question → Plan → Query and retrieve → Analyze → Verify → Explain**

DataPilot investigates actual structured data and documents and surfaces verifiable evidence behind its findings rather than generating ungrounded answers.

---

## 2. Architecture & Technology Direction

- **Backend Monolith**: Python 3.13, FastAPI, synchronous SQLAlchemy 2.0, PostgreSQL (`psycopg` v3), Alembic, Pydantic v2 / Pydantic Settings, and `cryptography` (Fernet).
- **Database-First Foundation**:
  1. **Internal Application Database**: Persists uploaded dataset metadata, registered external connection definitions (with encrypted credentials), and normalized discovered schema metadata.
  2. **External Analytical Databases**: User-registered PostgreSQL databases inspected in read-only mode to build accurate structural metadata for future query planning.
- **Future Frontend & AI Stack (Not Yet Implemented)**: Next.js, React, TypeScript, Tailwind CSS, Recharts, controlled LLM orchestration, and `pgvector`-backed document RAG.

---

## 3. Implemented Capabilities (Phases 1–3)

### Phase 1 & 2 — CSV Data Foundation & Backend Reliability
- In-memory CSV inspection and statistical profiling (`POST /api/datasets/inspect`).
- Validated CSV upload with exclusive file creation (`open("xb")`), external path hardening, and compensating rollback cleanup (`POST /api/datasets/upload`).
- Dataset listing (`GET /api/datasets/`) and detail retrieval (`GET /api/datasets/{dataset_id}`).
- Modular router/service architecture, connection pool lifecycle management, and global sanitized JSON error handling.

### Phase 3 — External Database Connection & Schema Management
- **Connection Management**: Register, list, inspect, update/rotate credentials, test connectivity, and delete external PostgreSQL connections (`/api/connections/*`).
- **Credential Security**: Passwords encrypted at rest with Fernet (`DATAPILOT_ENCRYPTION_KEY`) and never exposed in API responses, model representations, or logs.
- **Read-Only Catalog Discovery**: Discovers user schemas, tables, views, materialized views, PostgreSQL column types (including arrays, enums, `jsonb`, `uuid`, `timestamptz`, `numeric`), composite primary/foreign keys with exact column ordering, indexes (column vs. expression), and comments.
- **Metadata Persistence & Fingerprinting**: Stores normalized metadata in DataPilot's internal database, computes deterministic SHA-256 schema fingerprints, detects structural diffs on refresh, and preserves metadata for inaccessible schemas during partial discovery.

### Phase 4 — CSV-to-Database Ingestion
- Streaming CSV type inference (`BOOLEAN`, `INTEGER`, `BIGINT`, `NUMERIC`, `UUID`, `DATE`, `TIMESTAMP`, `TIMESTAMPTZ`, `TEXT`) with leading-zero preservation and safe SQL identifier normalization.
- Schema preview (`POST /api/datasets/{dataset_id}/import/preview`) with user type/name overrides.
- Atomic PostgreSQL `COPY FROM STDIN` ingestion into the dedicated `datapilot_data` schema (`POST /api/datasets/{dataset_id}/import`) with post-import row/column/type verification.
- Versioned imports (`{base}_v1`, `{base}_v2`), `DatasetImport` lineage history/detail APIs, and source CSV preservation.

---

## 4. Security & Non-Functional Requirements

- **Strict DB Isolation**: External database engines are never shared with DataPilot's internal SQLAlchemy engine; test fixtures enforce `_test` database isolation.
- **Read-Only Inspection**: External inspection engines enforce `default_transaction_read_only=on` and `SET TRANSACTION READ ONLY`.
- **Safe Error Reporting**: Driver exceptions are classified into safe categories without leaking credentials, hostnames, SQL, or stack traces.
- **Current Limitation**: Authentication and user-level authorization are not yet implemented; Phase 3 endpoints must not be exposed publicly without an authenticating gateway.

---

## 5. Future Phases (Out of Scope for Phase 3)

- **Phase 4+**: Natural-language-to-SQL generation, controlled read-only analytical query execution, Python-based data analysis, document RAG with `pgvector`, evidence verification, and frontend UI.
