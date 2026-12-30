# DataPilot AI — Architecture

This document distinguishes **Implemented Architecture** (Phases 1–9) from **Planned / Deferred Architecture** (Phase 10 and beyond).

---

## 1. High-Level Architecture (Implemented vs. Planned)

```mermaid
flowchart TB
    Client["API Client / Swagger UI"] --> FastAPI["FastAPI App (create_app, lifespan, global 500 handler)"]
    FastAPI --> SystemAPI["System Router (/, /health/db)"]
    FastAPI --> DatasetsAPI["Datasets Router (/api/datasets/*)"]
    FastAPI --> ConnectionsAPI["Connections Router (/api/connections/*)"]
    FastAPI --> QueriesAPI["Queries Router (/api/queries/*)"]

    QueriesAPI --> SqlVal["SQL Validation Service (pglast AST)"]
    QueriesAPI --> QueryExec["Query Execution Service & QueryEnginePool"]
    QueryExec -- "datapilot_query_reader (Read-Only + Timeout)" --> ManagedSchema
    QueryExec -- "execution_username/password (Read-Only + Timeout)" --> ExtDB
    QueryExec -- "QueryExecution History" --> AppDB

    DatasetsAPI --> DatasetSvc["Dataset Service (CSV parse, profile, 'xb' storage)"]
    DatasetsAPI --> IngestionSvc["Ingestion Service (Type Inference + COPY FROM STDIN)"]
    DatasetSvc --> AppDB[("DataPilot Application PostgreSQL DB (public)")]
    IngestionSvc -- "Atomic DDL + COPY" --> ManagedSchema[("datapilot_data Managed Schema")]
    IngestionSvc --> AppDB

    ConnectionsAPI --> ConnSvc["Connection Service & Fernet Crypto"]
    ConnectionsAPI --> MetaSvc["Schema Metadata & Fingerprint Service"]
    ConnSvc --> ConnMgr["ConnectionManager (Isolated Bounded Engines)"]
    MetaSvc --> ConnMgr
    MetaSvc --> SchemaDisc["Schema Discovery Service (pg_catalog, Read-Only)"]
    SchemaDisc -- "Read-Only Catalog Queries" --> ExtDB[("External Analytical PostgreSQL DBs")]
    MetaSvc -- "Normalized Metadata & Fingerprints" --> AppDB

    FastAPI --> ContextAPI["Context & Semantic Routers (/api/connections/*/context, /semantic)"]
    ContextAPI --> ContextSvc["Schema Context, Join-Path & Retrieval Services"]
    ContextAPI --> SemanticSvc["Semantic Metadata & Refresh Reconciliation"]
    ContextSvc --> AppDB
    SemanticSvc --> AppDB

    FastAPI --> NLSQLAPI["NL-to-SQL Router (/api/nl-sql/ask)"]
    NLSQLAPI --> NLSQLSvc["NL-to-SQL Orchestrator (Question Understanding, Schema Grounding, Retries)"]
    NLSQLSvc --> LLM["LLMProvider / OpenAIProvider (Structured Outputs)"]
    NLSQLSvc --> ContextSvc
    NLSQLSvc --> SqlVal
    NLSQLSvc --> QueryExec
    NLSQLSvc -- "NaturalLanguageQuery History" --> AppDB

    FastAPI --> InvAPI["Investigations Router (/api/investigations/*)"]
    InvAPI --> InvSvc["Investigation Service (Lightweight Grouping)"]
    InvSvc --> AppDB
    QueriesAPI --> RerunSvc["Rerun & Provenance Capture (Parent/Child Links, Fingerprints, Dataset Versions)"]
    RerunSvc --> SqlVal
    RerunSvc --> QueryExec

    QueriesAPI --> VizSvc["Visualization Engine (result_interpretation + chart_selection, Deterministic)"]
    NLSQLSvc --> VizSvc

    FastAPI --> DocsAPI["Documents & RAG Routers (/api/documents, /api/rag/ask)"]
    DocsAPI --> DocIngest["Document Ingestion (Storage, Extraction, Chunking, Embeddings)"]
    DocsAPI --> RAGSvc["RAG Service (pgvector Scoped Retrieval & Grounded Answers)"]
    DocIngest --> AppDB
    RAGSvc --> AppDB
    RAGSvc --> LLM

    InvAPI --> CombinedSvc["Combined Investigation (SQL + RAG + Evidence Comparison + Synthesis)"]
    CombinedSvc --> NLSQLSvc
    CombinedSvc --> RAGSvc
    CombinedSvc --> AppDB

    InvAPI --> OrchSvc["Investigation Router, DAG Planner & Checkpointed Executor (Phase 12)"]
    OrchSvc --> NLSQLSvc
    OrchSvc --> RAGSvc
    OrchSvc --> CombinedSvc
    OrchSvc --> AnalysisSvc["Approved Python Statistical & ML Registry (Phase 13)"]
    OrchSvc --> AppDB
    AnalysisSvc --> AppDB

    FastAPI -. "Future Phase 14+" .-> Investigation["Verification Engine, Frontend & Auth (Planned)"]
```

---

## 2. Dual-Database Separation (Implemented)

1. **DataPilot Application Database (`backend/app/database.py`)**:
   - Dedicated synchronous SQLAlchemy `engine`, `SessionLocal`, and `get_db()` dependency.
   - Disposed on shutdown via FastAPI `lifespan`.
   - Stores DataPilot-owned records: `datasets`, `database_connections` (with Fernet-encrypted passwords), `discovered_schemas`, `discovered_tables`, `discovered_columns`, `discovered_relationships`, and `discovered_indexes`.
2. **External Analytical Databases (`backend/app/services/connection_manager.py`)**:
   - User-registered PostgreSQL databases inspected for schema discovery.
   - Isolated engines created per connection via `URL.create("postgresql+psycopg", ...)` with `connect_timeout`, bounded pool (`pool_size=2`, `max_overflow=3`), and `default_transaction_read_only=on`.
   - Never shared with or used to replace the application database engine.
   - Automatically invalidated and disposed on credential rotation, setting changes, connection deletion, or application shutdown.

---

## 3. Implemented Backend Components (Phases 1–6)

- **API Layer (`backend/app/api/`)**: Thin FastAPI routers (`system.py`, `datasets.py`, `connections.py`) handling HTTP request validation, dependency injection, and mapping domain exceptions to HTTP status codes.
- **Credential Protection (`backend/app/services/crypto.py`)**: Authenticated Fernet encryption-at-rest keyed by `DATAPILOT_ENCRYPTION_KEY`. Passwords are never stored in plaintext, logged, or serialized in API responses.
- **Schema Discovery (`backend/app/services/schema_discovery.py`)**: Read-only (`SET TRANSACTION READ ONLY`) PostgreSQL catalog queries (`pg_namespace`, `pg_class`, `pg_attribute`, `pg_type`, `pg_attrdef`, `pg_constraint`, `pg_index`, `pg_am`, `pg_description`) with `has_schema_privilege` checks for graceful partial discovery and `reltuples` estimated row counts.
- **Metadata Persistence & Fingerprinting (`backend/app/services/schema_metadata.py`)**:
  - Normalized ORM models linked with `ON DELETE CASCADE`.
  - Deterministic SHA-256 `schema_fingerprint` excluding timestamps and volatile `estimated_rows`.
  - Structured `SchemaDiff` detecting added/removed/modified tables, `table_type` changes, column changes (including `ordinal_position`, types, nullability, defaults, PK/FK flags), index changes, and relationship changes (including composite FK column ordering).
  - Atomic transactional refresh that updates accessible schemas, preserves prior metadata for inaccessible schemas (`is_accessible=False`), and removes schemas confirmed absent.
- **Dataset Service (`backend/app/services/dataset.py`)**: Disk-backed CSV streaming, profiling (`profiling.py`), atomic `os.replace` storage, and compensating rollback cleanup.
- **Ingestion Service (`backend/app/services/ingestion.py` & `type_inference.py`)**: Bounded-memory strict CSV type inference, safe identifier normalization, administrator-provisioned `datapilot_data` enforcement (never creates `datapilot_data` at runtime), transaction-local `SET LOCAL ROLE <schema_owner>` + `CREATE TABLE` + `COPY FROM STDIN` (restored via `RESET ROLE` or `db.rollback()`), versioned re-imports, and `DatasetImport` lineage.
- **SQL Query Engine (`backend/app/services/sql_validation.py` & `query_execution.py`)**:
  - `pglast` PostgreSQL AST parser rejecting DDL/DML, data-modifying CTEs, `SELECT INTO`, row locks, multiple statements, and dangerous functions (including schema-qualified calls).
  - Isolated `QueryEnginePool` capturing global `_external_epoch` and per-connection `_external_generations` **before** waiting on `_external_init_locks` so neither in-flight nor waiting stale initializers can publish an obsolete engine across `invalidate_external()` or `dispose_all()`, using `QUERY_EXECUTION_DATABASE_URL` (`datapilot_query_reader` by default, or configurable via `datapilot.query_reader_role`, with `NOBYPASSRLS`, no `public` schema access, single controlled `NOLOGIN` non-superuser `datapilot_data` owner configurable via `datapilot.managed_schema_owner`/`datapilot.fallback_managed_schema_owner` preserving existing `LOGIN` roles, `INHERIT FALSE, SET TRUE` for the ingestion login, `CREATE`/memberships revoked from unauthorized non-superuser roles, no `EXECUTE` on existing/future `public`/`datapilot_data` UDFs via truly global `ALTER DEFAULT PRIVILEGES`, and schema-scoped `SELECT` on `datapilot_data` tables) for managed queries, or dedicated `execution_username`/`encrypted_execution_password` for external connections (never falling back to inspection credentials).
  - Streams via a named Psycopg `ServerCursor` inside an open read-only transaction (`default_transaction_read_only=on`, `SET TRANSACTION READ ONLY`) with server-enforced `statement_timeout`, `QUERY_MAX_ROWS` and `QUERY_MAX_RESULT_BYTES` (UTF-8 JSON byte limit) incremental bounds (noting that one oversized field still allocates memory for that single value), JSON-safe serialization (`Decimal` as string), and bounded `QueryExecution` history persistence.
- **Database Context & Semantic Layer (`backend/app/services/schema_context.py`, `join_path.py`, `semantic_metadata.py`, `context_retrieval.py`)**:
  - Structured schema context merging Phase 3 catalog metadata with persistent Phase 6 semantic metadata (`semantic_table_metadata`, `semantic_column_metadata`, `semantic_synonyms`, `semantic_metrics`, `semantic_terms`, `semantic_business_rules`).
  - Bidirectional BFS join-path discovery over confirmed FKs with composite column ordering and cycle prevention.
  - Deterministic question-based tokenization, weighted scoring, ambiguity detection, missing-metadata warnings, and `CONTEXT_MAX_RESPONSE_BYTES` budget enforcement.
  - Transactional schema refresh reconciliation (`reconcile_semantic_metadata`) marking removed references `is_stale=True` without deleting user definitions.
- **Document Ingestion & Grounded RAG (`backend/app/services/document_storage.py`, `document_extraction.py`, `document_chunking.py`, `embedding_service.py`, `document_ingestion.py`, `document_retrieval.py`, `rag_service.py`)**:
  - Streaming `.pdf` and `.txt` upload with exclusive file creation (`open("xb")`), SHA-256 content hashing, filename-scoped versioning, and compensating rollback cleanup.
  - Page-aware text extraction (`pypdf` for PDF, UTF-8/CP1252 for TXT) and deterministic recursive chunking with bounded overlap and `DOCUMENT_MAX_CHUNKS` enforcement.
  - `EmbeddingProvider` / `OpenAIEmbeddingProvider` generating 1536-dim vectors stored in PostgreSQL `pgvector` (`document_chunks.embedding` with HNSW cosine index).
  - Scoped `pgvector` cosine retrieval over `status="ready"` documents, prompt-injection isolation, Structured Outputs (`RAGAnswerOutput`), and strict citation validation.
- **Error Handling (`backend/app/main.py`)**: Global `Exception` handler logging server-side via `logger.exception` and returning sanitized `{"detail": "Internal server error"}` JSON.

---

## 4. Planned / Deferred Architecture (Future Phases)

- User authentication, authorization, and multi-tenant RBAC (Phase 16 — `investigations`, `query_executions`, and `natural_language_queries` will enforce principal ownership here)
- Python-based statistical/analytical execution layer
- Combined SQL + RAG multi-step investigation orchestration
- Next.js / React / Tailwind / Recharts frontend

---

## 5. Outstanding Limitations and Deferred Guarantees

| Item | Correct Status |
| :--- | :--- |
| Multi-user isolation | Deferred to Phase 16 |
| Historical schema reconstruction | Fingerprint available; full reconstruction unavailable unless snapshots are implemented |
| Live OpenAI verification | Pending API billing credits |
