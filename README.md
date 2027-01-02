# DataPilot AI - Backend

DataPilot AI is an evidence-driven AI data investigation platform. This backend provides CSV dataset ingestion, statistical profiling, external PostgreSQL database connection management, encrypted credential storage, catalog-based schema discovery, and normalized schema metadata persistence built with FastAPI, SQLAlchemy 2.0, Alembic, and PostgreSQL.

---

## Table of Contents

- [Architecture & Module Organization](#architecture--module-organization)
- [Requirements](#requirements)
- [First-Time Setup](#first-time-setup)
- [Environment Configuration](#environment-configuration)
- [Database Setup & Migrations](#database-setup--migrations)
- [Running the Server](#running-the-server)
- [API Documentation & Endpoints](#api-documentation--endpoints)
  - [System Endpoints](#system-endpoints)
  - [Dataset Endpoints](#dataset-endpoints)
  - [Database Connection & Schema Inspection Endpoints](#database-connection--schema-inspection-endpoints)
  - [SQL Query Execution & History Endpoints](#sql-query-execution--history-endpoints)
  - [Natural Language to SQL Endpoints (Phase 7)](#natural-language-to-sql-endpoints-phase-7)
  - [Query History, Investigations & Reproducibility (Phase 8)](#query-history-investigations--reproducibility-phase-8)
  - [Automatic Visualizations (Phase 9)](#automatic-visualizations-phase-9)
- [Validation, Security & Error Handling](#validation-security--error-handling)
- [Testing & Test Safety](#testing--test-safety)

---

## Architecture & Module Organization

The backend enforces a clean separation of concerns across presentation, domain logic, and persistence layers, as well as strict separation between the **DataPilot Application Database** and **External Analytical PostgreSQL Databases**:

```text
datapilot/
├── alembic/                      # Database migration scripts (Alembic)
│   ├── versions/                 # Revision scripts (datasets, database_connections, schema_metadata)
│   └── env.py                    # Alembic migration environment (reads app.database.engine)
├── alembic.ini                   # Alembic configuration
├── backend/                      # Backend application source
│   ├── app/
│   │   ├── api/                  # API presentation layer (HTTP routes & validation)
│   │   │   ├── __init__.py       # Aggregates system, dataset, & connection routers into api_router
│   │   │   ├── connections.py    # REST endpoints for external DB connections & schema inspection
│   │   │   ├── datasets.py       # REST endpoints for dataset upload, inspect, and retrieval
│   │   │   └── system.py         # System welcome and database health check endpoints
│   │   ├── models/               # SQLAlchemy ORM database models
│   │   │   ├── __init__.py       # Exports all ORM models
│   │   │   ├── connection.py     # DatabaseConnection entity ('database_connections' table)
│   │   │   ├── dataset.py        # Dataset entity ('datasets' table)
│   │   │   └── schema_metadata.py# DiscoveredSchema, Table, Column, Relationship, Index models
│   │   ├── schemas/              # Pydantic validation & response schemas
│   │   │   ├── __init__.py       # Re-exports Dataset & Connection/Schema schemas
│   │   │   ├── connection.py     # Request/response models (never expose passwords)
│   │   │   └── dataset.py        # DatasetSummary and DatasetDetail
│   │   ├── services/             # Business & domain logic layer
│   │   │   ├── __init__.py       # Re-exports service functions & domain exceptions
│   │   │   ├── connection.py     # Connection CRUD, credential rotation, deletion, testing
│   │   │   ├── connection_manager.py # Isolated external engines, timeouts, read-only defaults
│   │   │   ├── crypto.py         # Fernet authenticated encryption-at-rest for DB passwords
│   │   │   ├── dataset.py        # CSV parsing, profiling, exclusive file creation, transactions
│   │   │   ├── schema_discovery.py # PostgreSQL catalog-based schema discovery
│   │   │   └── schema_metadata.py  # SHA-256 fingerprinting, diffing, partial-safe atomic refresh
│   │   ├── config.py             # Application settings validated with Pydantic BaseSettings
│   │   ├── database.py           # Application DB URL construction, engine pool, and session generator
│   │   ├── datasets.py           # Backward-compatible re-export shim for legacy imports
│   │   ├── main.py               # FastAPI application factory (create_app), lifespan, global 500 handler
│   │   └── profiling.py          # Dataframe statistical profiling engine
│   └── requirements.txt          # Production and development dependencies
├── data/                         # Local storage
│   └── uploads/                  # Ingested CSV files stored as {dataset_id}.csv
├── docs/
│   └── PROJECT_SPEC.md           # Project specification
├── tests/                        # Automated test suite
├── .env.example                  # Environment configuration template
└── README.md                     # Backend documentation
```

### Architectural Principles

1. **Dual-Database Separation**: `backend/app/database.py` manages only DataPilot's internal application PostgreSQL database. External analytical PostgreSQL databases are managed separately by `ConnectionManager` (`backend/app/services/connection_manager.py`) with isolated, bounded engines and automatic cache invalidation on credential rotation or deletion.
2. **Read-Only External Inspection**: External inspection engines set `default_transaction_read_only=on` in connection arguments and execute `SET TRANSACTION READ ONLY` during catalog discovery so DataPilot cannot mutate user databases.
3. **Credential Protection**: External database passwords are encrypted at rest using Fernet (`cryptography.fernet.Fernet`) with `DATAPILOT_ENCRYPTION_KEY`. Passwords are never stored in plaintext, logged, or returned in API responses.
4. **Thin Routers & Service Layer**: `backend/app/api/` handles HTTP parsing, status codes, and exception mapping; `backend/app/services/` contains all business logic, storage, and database operations.

---

## Requirements

- Python 3.11+ (Python 3.13 supported)
- PostgreSQL 14+ (verified on PostgreSQL 18.4)
- Virtual environment (`venv`)

---

## First-Time Setup

1. **Create and activate a Python virtual environment**:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

2. **Install project dependencies**:
   ```bash
   pip install -r backend/requirements.txt
   ```

3. **Configure environment settings**:
   ```bash
   cp .env.example .env
   ```
   Edit `.env` with your PostgreSQL database credentials and generate a Fernet encryption key for external connection credentials:
   ```bash
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

4. **Ensure PostgreSQL is running**:
   PostgreSQL must be active, and the configured target database (e.g. `datapilot`) must exist before executing database migrations.

---

## Environment Configuration

Configuration is loaded from environment variables and an optional `.env` file via `pydantic-settings`. Template settings are documented in `.env.example`.

| Variable | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `DATABASE_URL` | `str \| None` | `None` | Optional complete PostgreSQL connection URL (`postgresql+psycopg://...`). **Takes precedence** over discrete `DB_*` variables. |
| `DB_USER` | `str \| None` | `None` | Database user (required if `DATABASE_URL` is omitted). |
| `DB_PASSWORD` | `str \| None` | `None` | Database password (required if `DATABASE_URL` is omitted). |
| `DB_HOST` | `str` | `"localhost"` | Database hostname or IP address. |
| `DB_PORT` | `int` | `5432` | Database port (`1`–`65535`). |
| `DB_NAME` | `str` | `"datapilot"` | Database name. |
| `DB_POOL_SIZE` | `int` | `5` | SQLAlchemy connection pool size (`1`–`100`). |
| `DB_MAX_OVERFLOW` | `int` | `10` | Maximum connection overflow (`0`–`100`). |
| `DB_POOL_TIMEOUT` | `int` | `30` | Pool checkout timeout in seconds (`1`–`300`). |
| `DB_POOL_RECYCLE` | `int` | `1800` | Idle connection recycle seconds (`60`–`86400`). |
| `DATAPILOT_ENCRYPTION_KEY` | `str \| None` | `None` | Fernet base64 encryption key required to encrypt/decrypt external database credentials. |
| `MAX_UPLOAD_SIZE_BYTES` | `int` | `10485760` | Configurable maximum CSV upload size in bytes (`1024`–`524288000`, default 10 MB). |
| `QUERY_EXECUTION_DATABASE_URL` | `str \| None` | `None` | Restricted read-only PostgreSQL URL (`datapilot_query_reader`) for querying `datapilot_data`. |
| `QUERY_MAX_ROWS` | `int` | `1000` | Maximum returned rows per query (`1`–`10000`). |
| `QUERY_MAX_RESULT_BYTES` | `int` | `1048576` | Maximum serialized UTF-8 JSON result payload in bytes (`1024`–`52428800`, default 1 MB). |
| `QUERY_TIMEOUT_SECONDS` | `int` | `10` | Server-enforced PostgreSQL `statement_timeout` in seconds (`1`–`300`). |
| `QUERY_MAX_SQL_LENGTH` | `int` | `20000` | Maximum allowed SQL query text length in characters (`100`–`100000`). |
| `QUERY_CONNECTION_TIMEOUT_SECONDS` | `int` | `5` | TCP/PostgreSQL `connect_timeout` in seconds (`1`–`60`) for query execution engines. |
| `CONTEXT_MAX_TABLES` | `int` | `10` | Maximum tables returned in bounded context retrieval (`1`–`50`). |
| `CONTEXT_MAX_COLUMNS` | `int` | `50` | Maximum columns returned in bounded context retrieval (`1`–`500`). |
| `CONTEXT_MAX_RELATIONSHIPS` | `int` | `20` | Maximum relationships/join paths returned (`1`–`100`). |
| `CONTEXT_MAX_JOIN_DEPTH` | `int` | `3` | Maximum BFS hop depth for join-path discovery (`1`–`6`). |
| `CONTEXT_MAX_RESPONSE_BYTES` | `int` | `262144` | Maximum serialized JSON context retrieval payload in bytes (`4096`–`2097152`). |
| `TEST_DATABASE_URL` | `str \| None` | `None` | **Isolated test database URL**. Required for integration tests; must end with `_test`. |

---

## Database Setup & Migrations

### 1. Create Databases

```sql
CREATE DATABASE datapilot;
CREATE DATABASE datapilot_test;
```

### 2. Run Database Migrations

```bash
# Apply all pending migrations
PYTHONPATH=backend alembic upgrade head

# View current migration revision
PYTHONPATH=backend alembic current

# Verify models match migration head
PYTHONPATH=backend alembic check
```

---

## Running the Server

```bash
PYTHONPATH=backend uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Interactive documentation:
- **Swagger UI**: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)
- **ReDoc**: [http://127.0.0.1:8000/redoc](http://127.0.0.1:8000/redoc)
- **OpenAPI JSON**: [http://127.0.0.1:8000/openapi.json](http://127.0.0.1:8000/openapi.json)

---

## API Documentation & Endpoints

### System Endpoints

- `GET /` — Returns welcome message (`200 OK`).
- `GET /health/db` — Live PostgreSQL `SELECT 1` check (`200 OK` or `503 Service Unavailable`).

### Dataset Endpoints

All dataset endpoints are prefixed with `/api/datasets`:
- `POST /api/datasets/inspect` — In-memory CSV inspection & profiling (`200 OK`). Does not enforce the 255-character filename limit.
- `POST /api/datasets/upload` — Streams chunks directly to a temporary file on disk (no full-file in-memory `bytearray`/`bytes` buffer), enforces `MAX_UPLOAD_SIZE_BYTES` on the fly, profiles from disk, and atomically promotes to `{dataset_id}.csv` with PostgreSQL persistence (`201 Created`). Enforces filename length `<= 255` characters.
- `GET /api/datasets/` — List uploaded datasets ordered by `created_at` descending (`200 OK`).
- `GET /api/datasets/{dataset_id}` — Retrieve dataset details by UUID (`200 OK`, `404 Not Found`, `422 Unprocessable Entity`).
- `POST /api/datasets/{dataset_id}/import/preview` — Stream CSV from disk to infer normalized PostgreSQL column names, types (preserving leading-zero identifiers as `TEXT`), sample values, and proposed versioned table name in `datapilot_data` (`200 OK`, `404 Not Found`, `400 Bad Request`).
- `POST /api/datasets/{dataset_id}/import` — Atomically create `datapilot_data."<table>"`, bulk-load rows via PostgreSQL `COPY FROM STDIN`, verify row/column counts and types, and record `DatasetImport` lineage (`201 Created`, `400 Bad Request`, `404 Not Found`, `409 Conflict`, `500 Internal Server Error`).
- `GET /api/datasets/{dataset_id}/imports` — List import lineage and version history for a dataset (`200 OK`, `404 Not Found`).
- `GET /api/datasets/{dataset_id}/imports/{import_id}` — Retrieve detailed import lineage record (`200 OK`, `404 Not Found`).

See [docs/CSV_INGESTION_DESIGN.md](docs/CSV_INGESTION_DESIGN.md) for full type inference, identifier normalization, conflict, and transactionality rules.

### Database Connection & Schema Inspection Endpoints

All connection endpoints are prefixed with `/api/connections`:

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `POST` | `/api/connections` | Register an external PostgreSQL connection (`201 Created`, `409 Conflict` on duplicate name). Encrypts password with Fernet; never returns passwords. |
| `GET` | `/api/connections` | List registered connections (`200 OK`). |
| `GET` | `/api/connections/{connection_id}` | Get connection metadata (`200 OK`, `404 Not Found`). |
| `PATCH` | `/api/connections/{connection_id}` | Update connection settings or rotate password (`200 OK`). Invalidates cached engine; clears stale metadata if host/port/database changes. |
| `DELETE` | `/api/connections/{connection_id}` | Delete connection, stored secret, cached engine, and cascaded metadata (`204 No Content`). Does not modify the external database. |
| `POST` | `/api/connections/{connection_id}/test` | Execute a safe read-only connectivity check (`200 OK`) returning `success`, `status`, `error_category`, `message`, `tested_at`, and `server_version`. |
| `GET` | `/api/connections/{connection_id}/schemas` | List stored discovered schemas (`200 OK`). |
| `GET` | `/api/connections/{connection_id}/tables` | List stored tables, views, and materialized views (`200 OK`, optional `?schema_name=...`). |
| `GET` | `/api/connections/{connection_id}/tables/{table}` | Inspect stored table columns, PostgreSQL types, PKs, indexes, and FK relationships (`200 OK`, `404 Not Found`, `409 Conflict` if ambiguous without `?schema_name=...`). |
| `POST` | `/api/connections/{connection_id}/refresh` | Run live catalog discovery, compute deterministic SHA-256 fingerprint and structural diff, and persist updates atomically (`200 OK`, `502`/`503` on external DB failure). |

#### Schema Refresh, Partial Discovery & Fingerprinting
- **Partial Discovery Preservation**: If a previously discovered schema becomes inaccessible (`is_accessible=False`), its existing metadata is preserved and marked `is_accessible=False` (`preserved_schemas`), rather than silently deleted. Schemas confirmed absent on the server are cleanly removed (`removed_schemas`).
- **Deterministic Fingerprint & Diff**: Computes a SHA-256 `schema_fingerprint` over canonical sorted schemas, tables, `table_type`, columns (including `ordinal_position`, types, nullability, defaults, PK/FK flags), indexes, and relationships (including composite FK column order), while excluding volatile `estimated_rows` and timestamps.

### SQL Query Execution & History Endpoints

All query endpoints are prefixed with `/api/queries`:

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `POST` | `/api/queries/execute` | Validate SQL with `pglast` AST, execute against `datapilot_data` (`connection_id=null`) or an external connection's dedicated `execution_username`/`execution_password`, enforce read-only + `statement_timeout` + `QUERY_MAX_ROWS` and `QUERY_MAX_RESULT_BYTES` limits, persist bounded `QueryExecution`, and return results (`200`, `400`, `403`, `404`, `422`, `500`, `503`, `504`). |
| `GET` | `/api/queries/history` | List persisted query execution metadata ordered by `created_at` descending (`200`, optional `?connection_id=...&limit=...&offset=...`). |
| `GET` | `/api/queries/{query_id}` | Retrieve full query execution metadata and stored bounded result snapshot (`200`, `404`, `422`). |

Provision the restricted managed-query role before executing queries against `datapilot_data`:
```bash
psql -d datapilot -f scripts/provision_query_role.sql
```
By default, this provisions `datapilot_query_reader`. To provision custom role names safely without editing the script, set the session variables before running it:
```sql
SET datapilot.query_reader_role = 'custom_query_reader';
SET datapilot.managed_schema_owner = 'custom_managed_owner';
SET datapilot.fallback_managed_schema_owner = 'custom_nologin_fallback_owner';
SET datapilot.managed_schema_ingestion_role = 'custom_ingestion_login';
\i scripts/provision_query_role.sql
```

#### Query Role Permission Boundary, Payload Limits & Engine Lifecycle
- **Role Isolation (`datapilot_query_reader` default)**: Provisioned and hardened on re-run with `LOGIN`, `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOINHERIT`, `NOREPLICATION`, and `NOBYPASSRLS`.
- **Managed-Schema Ownership & Ingestion Model (`datapilot_data`)**: `datapilot_data` is administrator-provisioned (via migrations and `scripts/provision_query_role.sql`); `backend/app/services/ingestion.py` does **not** create `datapilot_data` and fails safely (`schema_not_provisioned`) if it is absent. `datapilot_data` is always owned by a single controlled **non-superuser `NOLOGIN` role** (`datapilot_data_owner` by default, or `datapilot.managed_schema_owner`). Existing schema or database owners with `LOGIN` are never silently converted to `NOLOGIN`; instead, `datapilot_data` ownership is transferred to the dedicated `NOLOGIN` owner (and an explicit `LOGIN` override fails provisioning). When `datapilot.managed_schema_ingestion_role` is configured, it must be a distinct non-superuser `LOGIN` role granted `WITH INHERIT FALSE, SET TRUE, ADMIN FALSE` membership in the managed owner—so it does not inherit `CREATE` automatically. During CSV ingestion, the service executes `SET LOCAL ROLE <schema_owner>` inside the transaction before `CREATE TABLE`/`COPY`/`COUNT(*)`, and restores the original role via `RESET ROLE` before persisting `DatasetImport` (or automatically via `db.rollback()` on failure). `CREATE` on `datapilot_data` is revoked from `PUBLIC` and all other non-superuser roles, and unintended memberships in `v_managed_owner` (`pg_auth_members`) are revoked. Global `ALTER DEFAULT PRIVILEGES` revokes `EXECUTE ON FUNCTIONS FROM PUBLIC` and grants `SELECT ON TABLES` for the actual object-creating roles (`v_managed_owner`, plus `current_user` only if superuser; not the ingestion login). *Limitation:* PostgreSQL superusers inherently bypass schema `CREATE` and `SET ROLE` ACL checks; do not use additional superuser roles to create untrusted objects in `datapilot_data`.
- **Database-Wide `PUBLIC` Scope Notice**: Revoking `USAGE`/`CREATE` on `public` and default function `EXECUTE` from `PUBLIC` is database-wide and affects any other non-superuser roles that previously relied on `PUBLIC` for `public` schema access or function execution. The script preserves `USAGE, CREATE ON SCHEMA public` for the actual owners; any additional application roles must be granted explicit `USAGE ON SCHEMA public` or `EXECUTE ON FUNCTION` privileges. Built-in `pg_catalog` analytical functions (`COUNT`, `SUM`, `AVG`, `MIN`, `MAX`, `DATE_TRUNC`, `LOWER`, etc.) remain usable, while dangerous `pg_catalog` functions are blocked by the `pglast` AST validator. External query isolation depends on the user-supplied `execution_username` PostgreSQL role's own privileges.
- **Server-Side Cursor Streaming & Bounded Result Payloads**: Queries stream incrementally using a named Psycopg server-side cursor (`psycopg.ServerCursor`, `dp_q_*`) inside the open read-only transaction, fetching in bounded batches and enforcing both `QUERY_MAX_ROWS` and `QUERY_MAX_RESULT_BYTES` (measured on serialized UTF-8 JSON bytes) before materialization or history persistence. If adding a row (including a single oversized row) would exceed `QUERY_MAX_RESULT_BYTES`, streaming stops immediately and `truncated=true` is returned without storing oversized rows in `public.query_executions`. *Limitation:* A server-side cursor prevents buffering the entire result set, but fetching a single exceptionally large database field still allocates memory for that individual value before the byte limit rejects the row.
- **Concurrency-Safe Engine Pool**: `RestrictedQueryEnginePool` captures the global external epoch (`_external_epoch`) and per-connection generation (`_external_generations`) **before** waiting on the per-connection initialization lock (`_external_init_locks`). If an in-flight or waiting initializer's epoch or generation becomes stale before or after acquiring the lock, it aborts without building or publishing a stale engine (`QueryConfigurationError("stale_execution_credentials")`), disposing any newly built stale engine outside `_lock`.

### Database Context & Semantic Metadata Endpoints (Phase 6)

- **Schema Context & Retrieval (`/api/connections/{connection_id}/context`)**:
  - `GET /context`, `GET /context/tables`, `GET /context/tables/{schema}/{table}`, `GET /context/tables/{schema}/{table}/columns`, `GET /context/relationships`, `GET /context/join-path`
  - `POST /context/retrieve` — Deterministic question-based context retrieval, scoring, join-path discovery, ambiguity detection, and byte-budget enforcement for Phase 7.
- **Semantic Metadata (`/api/connections/{connection_id}/semantic`)**:
  - Table & column descriptions: `PUT`/`GET`/`DELETE` on `/tables/{schema}/{table}` and `/tables/{schema}/{table}/columns/{column}`
  - Synonyms: `POST`/`GET`/`PATCH`/`DELETE` on `/synonyms`
  - Metrics (stored non-executed expressions): `POST`/`GET`/`PATCH`/`DELETE` on `/metrics`
  - Business terms: `POST`/`GET`/`PATCH`/`DELETE` on `/terms`
  - Business rules: `POST`/`GET`/`PATCH`/`DELETE` on `/rules`

### Natural Language to SQL Endpoints (Phase 7)

- `POST /api/nl-sql/ask` — Translates a natural-language question into a parameterized PostgreSQL `SELECT` query using `GeminiProvider` (Google `google-genai` Structured Outputs via `GEMINI_API_KEY`/`GEMINI_MODEL`), Phase 6 context retrieval, deterministic relative date resolution, `pglast` AST + discovered-schema validation, Phase 5 restricted read-only execution (`$N` → `%s` parameter binding), bounded SQL error correction retries (`NL_SQL_MAX_CORRECTION_ATTEMPTS`), grounded result explanation, and `NaturalLanguageQuery` persistence (`200`, `400`, `404`, `422`, `503`). See [docs/PHASE7_NL_SQL_DESIGN.md](docs/PHASE7_NL_SQL_DESIGN.md).

#### Gemini Configuration, Usage & Live Integration Tests
- **Primary AI Provider:** Google Gemini (`google-genai==3.12.0`) is DataPilot's configured LLM and embedding provider (`LLMProvider` → `GeminiProvider`, `EmbeddingProvider` → `GeminiEmbeddingProvider`).
- **Obtain an API key:** Create a key in **Google AI Studio** (`https://aistudio.google.com/apikey`) and set `GEMINI_API_KEY` in your untracked `.env` file (server-side only; never commit it or expose it to frontend `NEXT_PUBLIC_*` variables).
- **Configure models & dimensions:**
  - Text model: `GEMINI_MODEL=gemini-3.5-flash-lite` (`GEMINI_TIMEOUT_SECONDS=30`, `GEMINI_MAX_RETRIES=2`, `GEMINI_MAX_OUTPUT_TOKENS=4000`).
  - Embedding model: `GEMINI_EMBEDDING_MODEL=gemini-embedding-2` with `GEMINI_EMBEDDING_DIMENSIONS=1536` (enforced at startup to match the `pgvector` `Vector(1536)` column, using `RETRIEVAL_DOCUMENT` for chunks and `RETRIEVAL_QUERY` for search).
- **Free-tier vs. Paid-tier limits:** Google AI Studio's free tier enforces strict requests-per-minute (RPM), tokens-per-minute (TPM), and daily quota limits (and may permit prompt logging depending on your Google AI Studio terms), whereas paid-tier billing raises throughput limits and provides data-privacy guarantees. Monitor usage and quota in Google AI Studio; DataPilot records per-call token usage (`LLMUsage`) in `natural_language_queries` and logs `rate_limit` / `billing_quota_exceeded` categories without leaking secrets.
- **Embedding migration:** Retrieval filters strictly by `DocumentChunk.embedding_model == embedder.model_name` and `embedding_dimensions == 1536`, preventing cross-model vector mixing. Because `0` documents/chunks existed at migration time, no re-embedding was required; any legacy non-Gemini chunks would require controlled re-ingestion before querying.
- **Mocked vs. live tests:** Standard `unittest` and `pytest` runs mock `GeminiProvider` and `GeminiEmbeddingProvider` and require no API key. Opt-in live Gemini tests (`RUN_LIVE_GEMINI_TESTS=1`) use synthetic, non-sensitive inputs:
  ```bash
  RUN_LIVE_GEMINI_TESTS=1 PYTHONPATH=backend .venv/bin/python -m unittest tests.test_llm_provider.TestGeminiProvider.test_optional_live_gemini_smoke -v
  RUN_LIVE_GEMINI_TESTS=1 TEST_DATABASE_URL="postgresql+psycopg://postgres:your_password@localhost:5432/datapilot_test" PYTHONPATH=backend .venv/bin/python -m unittest tests.test_phase7_benchmark.TestPhase7NovaLabBenchmark.test_optional_live_gemini_end_to_end_novalab -v
  ```

### Query History, Investigations & Reproducibility (Phase 8)

- **Lightweight History Listing (`GET /api/queries/history`)**: Supports pagination (`limit`, `offset`) and filtering by `connection_id`, `investigation_id`, `status`, `query_source`, `dataset_id`, `start_date`, and `end_date` without loading full `rows`/`columns` JSON snapshots.
- **Reopen Query (`GET /api/queries/{query_id}`)**: Returns `original_question`, `generated_sql` vs `executed_sql`, non-sensitive `connection_snapshot_json`, execution-time `schema_fingerprint`, `dataset_provenance_json` (versioned `datapilot_data` imports), bounded result snapshot metadata (`result_snapshot_note` when truncated), and `rerun_eligibility`.
- **Safe Reruns (`POST /api/queries/{query_id}/rerun`)**: Revalidates stored SQL through `pglast` AST and discovered schema metadata, requires explicit parameter re-submission if `had_parameters=true`, rejects reruns (`409 Conflict`) if the live connection was deleted, executes via Phase 5 restricted roles, and creates a new `QueryExecution` linked via `parent_execution_id` without modifying the original record.
- **Investigations (`/api/investigations`)**: `POST /api/investigations`, `GET /api/investigations`, `GET /api/investigations/{investigation_id}`, and `GET /api/investigations/{investigation_id}/queries` group related manual and NL-to-SQL executions.
- See [docs/PHASE8_QUERY_HISTORY_DESIGN.md](docs/PHASE8_QUERY_HISTORY_DESIGN.md).

### Automatic Visualizations (Phase 9)

- **Deterministic Visualization Engine** (`backend/app/services/result_interpretation.py`, `backend/app/services/chart_selection.py`): Automatically inspects actual returned `columns` and `rows` (no extra SQL or LLM calls) to select and validate `line` (temporal + numeric), `bar` (categorical + numeric, SQL order preserved, top-20 display limit disclosed), `scatter` (2+ numeric columns, max 500 points), `histogram` (single numeric distribution, equal-width binning), or `table` fallback (`empty`, `not_applicable`, `unavailable`).
- **Integrated Responses**: Attached as `visualization` (`VisualizationResponse`) on `POST /api/queries/execute`, `GET /api/queries/{query_id}`, `POST /api/queries/{query_id}/rerun`, and `POST /api/nl-sql/ask`, preserving `source_query_execution_id`, full result tables, methodology, and grounded pattern summaries. See [docs/PHASE9_AUTOMATIC_VISUALIZATIONS_DESIGN.md](docs/PHASE9_AUTOMATIC_VISUALIZATIONS_DESIGN.md).

### Document Ingestion & Grounded RAG (Phase 10)

- **Document Management (`/api/documents`)**:
  - `POST /api/documents` — Streaming upload of `.pdf` and `.txt` files (`DOCUMENT_MAX_UPLOAD_SIZE_BYTES`), SHA-256 deduplication and filename-scoped versioning (`document_group_id`, `version`), page-aware extraction (`pypdf` for PDF, UTF-8/CP1252 for TXT), deterministic chunking (`DOCUMENT_CHUNK_SIZE`, `DOCUMENT_CHUNK_OVERLAP`, `DOCUMENT_MAX_CHUNKS`), and `EmbeddingProvider` (`GEMINI_EMBEDDING_MODEL=gemini-embedding-2`, `GEMINI_EMBEDDING_DIMENSIONS=1536`) persistence into PostgreSQL `pgvector` (`Vector(1536)` with HNSW cosine index).
  - `GET /api/documents`, `GET /api/documents/{document_id}`, `GET /api/documents/{document_id}/versions`, `GET /api/documents/{document_id}/chunks`, `DELETE /api/documents/{document_id}`.
- **Grounded RAG (`/api/rag/ask`, `/api/documents/{document_id}/ask`)**:
  - Scoped `pgvector` cosine similarity search over `status="ready"` documents, prompt-injection isolation (`<document_evidence>` data-only framing), Gemini Structured Outputs (`RAGAnswerOutput`), strict citation validation against retrieved chunks, and explicit `insufficient_evidence` responses when evidence is missing or retrieval fails.
  - See [docs/PHASE10_DOCUMENT_INGESTION_RAG_DESIGN.md](docs/PHASE10_DOCUMENT_INGESTION_RAG_DESIGN.md).

### Combined Database + Document Investigation (Phase 11)

- `POST /api/investigations/combined`, `GET /api/investigations/combined/{combined_id}` — Coordinates Phase 7 NL-to-SQL (`ask_natural_language_question`), Phase 10 `pgvector` document retrieval (`retrieve_relevant_chunks`), deterministic temporal/group/contradiction comparison (`evidence_comparison.py`), bounded LLM synthesis (`CombinedSynthesisOutput`), strict SQL-execution-ID and chunk-ID validation, causality-claim enforcement (`causation_established=False` for observational correlation), and `CombinedInvestigation` persistence (`41c1dca2815f`). See [docs/PHASE11_COMBINED_INVESTIGATION_DESIGN.md](docs/PHASE11_COMBINED_INVESTIGATION_DESIGN.md).

### Controlled Investigation Planner & Orchestration (Phase 12)

- `POST /api/investigations/orchestrate`, `GET /api/investigations/{investigation_id}/plan`, `POST /api/investigations/{investigation_id}/resume` — Classifies questions into strict `InvestigationRoute` values (`sql_only`, `document_only`, `combined_sql_documents`, `statistical_analysis`, `unanswerable`, `clarification_required`), builds and validates bounded step DAGs (`MAX_PLAN_STEPS=8`, cycle & source checks), executes steps sequentially with checkpoints (`investigation_steps`, `investigation_step_attempts`, Alembic `00f240f5a3da`), retries only transient errors (`MAX_STEP_ATTEMPTS=2`), produces `partially_completed` document-only reports when SQL fails in combined orchestration, detects schema/document drift on resume, and serializes concurrent resume requests with `SELECT FOR UPDATE` (`409 Conflict` while `running`; interrupted crashes in `running` remain `409` until lease recovery is added). See [docs/PHASE12_INVESTIGATION_ORCHESTRATION_DESIGN.md](docs/PHASE12_INVESTIGATION_ORCHESTRATION_DESIGN.md).

### Python Statistical Analysis & Machine Learning (Phase 13)

- `POST /api/analysis/run`, `GET /api/analysis/{analysis_id}` — Executes 9 approved deterministic Python/SciPy/scikit-learn tools (`descriptive_statistics`, `missing_value_analysis`, `correlation_analysis`, `group_comparison`, `distribution_analysis`, `outlier_detection`, `trend_analysis`, `linear_regression`, `anomaly_detection`) against bounded `QueryExecution` results or validated payloads (no `eval()`/`exec()`), persists `AnalysisRun` provenance (`4e2cc39ce92c`), integrates with Phase 12 `statistical_analysis` orchestration, and explicitly defers time-series forecasting. See [docs/PHASE13_STATISTICAL_ANALYSIS_DESIGN.md](docs/PHASE13_STATISTICAL_ANALYSIS_DESIGN.md).

### Evidence & Verification Engine (Phase 14)

- `POST /api/investigations/{investigation_id}/verify`, `GET /api/investigations/{investigation_id}/verification`, `GET /api/findings/{finding_id}`, `GET /api/findings/{finding_id}/evidence`, `GET /api/findings/{finding_id}/verification` — Decomposes findings into atomic claims and verifies them deterministically against SQL executions, numeric values, Phase 9 visualizations, scoped `DocumentChunk` citations, and Phase 13 `AnalysisRun` outputs, with optional advisory `LLMProvider.verify_claim_semantics` (deterministic failures always govern final status) and persistent `Finding`/`EvidenceRecord`/`FindingEvidence`/`VerificationRun` records (`bdc913b09f65`). See [docs/PHASE14_EVIDENCE_VERIFICATION_DESIGN.md](docs/PHASE14_EVIDENCE_VERIFICATION_DESIGN.md).

### Web Frontend (Phase 15)

- Located in `frontend/` (Next.js 15, React 19, TypeScript, Tailwind CSS, Recharts).
- Run locally alongside the FastAPI backend (`uvicorn app.main:app --host 127.0.0.1 --port 8000`):
  ```bash
  cd frontend
  npm install
  npm run dev
  ```
- Open `http://127.0.0.1:3000` for Overview (`/`), Investigations (`/investigations`, `/investigations/[id]`), Data Sources (`/data-sources`), Documents (`/documents`), Query History (`/history`), and Statistical Analysis (`/analysis`). See [docs/PHASE15_FRONTEND_DESIGN.md](docs/PHASE15_FRONTEND_DESIGN.md).

### Outstanding Limitations and Deferred Guarantees

| Item | Correct Status | Details |
| :--- | :--- | :--- |
| Multi-user isolation | Implemented in Phase 16 | Enforced via Scrypt + HttpOnly cookie/CSRF + Bearer auth, RBAC (`admin`, `analyst`, `viewer`), and `owner_id` isolation across all top-level resource tables. |
| Historical schema reconstruction | Fingerprint available; full reconstruction unavailable | `QueryExecution.schema_fingerprint` preserves the execution-time schema version across refreshes, but full immutable DDL snapshots are not stored. |
| Interrupted-running investigation recovery | Implemented with TTL lease + sweeper | Active leases block concurrent `resume` with `409 Conflict`; expired leases are recovered via `_claim_investigation_lease` or `recover_stale_running_investigations`, and stalled workers are self-fenced on expiration. |
| Live Gemini verification | Blocked by API billing/quota exhaustion | Active provider migrated from OpenAI to Google Gemini (`google-genai==3.12.0`); mocked provider/embedding/RAG/orchestration suites pass, historical live baseline `eval_03688d9f1028` scored `28/30 (93.33%)`, and repeat live `RUN_LIVE_GEMINI_TESTS=1` verification awaits billed `GEMINI_API_KEY` quota. |

---

## Validation, Security & Error Handling

- **Dataset Validation**: `.csv` extension (`400`), filename `<= 255` chars on upload (`400`), `<= 10 MB` (`413`), non-empty (`400`), valid CSV with `>= 1` column (`400`), valid UUIDs (`422`).
- **File & DB Safety**: Disk-backed chunked upload streaming (`_stream_upload_to_temp_file`) with atomic promotion (`os.replace`), strict CSV parsing (`csv.reader(..., strict=True)`) rejecting malformed quoting, compensating rollback and file unlink on DB failure, safe Alembic downgrade preserving non-empty `datapilot_data` tables, and global `Exception` handler returning sanitized JSON `{"detail": "Internal server error"}` (`500`).
- **Least-Privilege Recommendation**: Supply a dedicated read-only PostgreSQL role for external connections rather than a superuser account.
- **Operational Security & Distributed Rate Limiting**: User authentication, RBAC (`admin`, `analyst`, `viewer`), CSRF protection, and `owner_id` isolation are enforced in Phase 16. Production deployments (`APP_ENV=production` or `RATE_LIMIT_BACKEND=redis`) use atomic Redis Lua sliding-window rate limiting (`REDIS_URL=redis://localhost:6379/0`, fail-closed HTTP `503` when Redis is unavailable, `GET /health/ready`). Start local Redis via `docker compose up -d redis`, verify with `docker compose exec redis redis-cli ping` (`PONG`), and stop with `docker compose stop redis` (see [PHASE16_AUTHENTICATION_AUTHORIZATION_DESIGN.md](docs/PHASE16_AUTHENTICATION_AUTHORIZATION_DESIGN.md)).
  - **Running Redis Rate-Limiting Tests (Isolated):** `tests/fixtures.py` intentionally requires `TEST_DATABASE_URL` in `os.environ` pointing to an isolated database ending in `_test` (never `datapilot`). Run with:
    ```bash
    TEST_DATABASE_URL="postgresql+psycopg://postgres:your_password@localhost:5432/datapilot_test" \
    TEST_REDIS_URL="redis://localhost:6379/15" \
    REDIS_URL="redis://localhost:6379/15" \
    PYTHONPATH=backend .venv/bin/pytest -v tests/test_redis_rate_limiting.py tests/test_phase16_auth_and_isolation.py tests/test_system_api.py
    ```
    Passing `REDIS_URL=redis://localhost:6379/15` ensures tests using `TestClient` (such as `test_phase16_auth_and_isolation.py`) never write rate-limit keys into application Redis DB `0`.
- **n8n Automation Integration (Phase 18)**: Start local n8n (`n8nio/n8n:1.88.0`) via `docker compose up -d redis n8n` after setting `N8N_ENCRYPTION_KEY` in `.env`, import workflows from `n8n/workflows/`, and issue scoped machine credentials at `/automation` (see [PHASE18_N8N_SETUP.md](docs/PHASE18_N8N_SETUP.md)). Current status: **Implementation Complete / Billing-Independent Live Verified (Gemini Provider Migrated; Live `GEMINI_API_KEY` E2E Pending)** — canonical `POST /webhook/datapilot-document-ingest` auth/rejection, automatic Failure Notification (`KC0IkB9V3Ohkd9Ag`), and zero-monitor scheduled polling are live-verified; all three canonical workflows rest inactive (`active=0`) with intact credentials (`11/11` node bindings) and error-workflow assignments.

---

## Authentication, RBAC & Operational Security (Phase 16)

All non-system API endpoints require authentication via either an `HttpOnly` session cookie (`datapilot_session` + `X-CSRF-Token` double-submit on mutating requests) or `Authorization: Bearer <token>`. Roles are `admin`, `analyst`, and `viewer` (`viewer` is read-only; `admin` manages users, roles, password reset tokens, legacy record claiming, and audit logs).

- **Bootstrap the initial admin user:**
  ```bash
  PYTHONPATH=backend .venv/bin/python scripts/bootstrap_admin.py \
    --email admin@example.com --display-name "Admin"
  ```
- **Claim legacy pre-Phase 16 (`owner_id IS NULL`) records:** Sign in as `admin` and invoke `POST /api/auth/admin/claim-legacy` (or click **Claim Legacy Unowned Records** in `/admin`).
- **Backup & Recovery (Manual Procedures — No Automated Backups):** Back up the PostgreSQL database (`pg_dump --format=custom`), `DATAPILOT_ENCRYPTION_KEY` / `.env` application secrets (in a secure vault, never in Git), and `data/uploads/` + `data/documents/` together. Losing `DATAPILOT_ENCRYPTION_KEY` renders all stored external database credentials permanently undecryptable. After restoring (`pg_restore`), run `alembic current`, `alembic upgrade head`, `alembic check`, verify `GET /health/db`, and test sign-in + external connection decryption (`POST /api/connections/{id}/test`). See [PHASE16_AUTHENTICATION_AUTHORIZATION_DESIGN.md](docs/PHASE16_AUTHENTICATION_AUTHORIZATION_DESIGN.md) for full commands.

---

## Testing & Test Safety

Execute tests from the repository root with the virtual environment activated (`source .venv/bin/activate`) and `PYTHONPATH=backend`. Integration tests require `TEST_DATABASE_URL` ending in `_test` and automatically abort if it matches the development database.

```bash
# Full test suite
TEST_DATABASE_URL="postgresql+psycopg://postgres:your_password@localhost:5432/datapilot_test" \
TEST_REDIS_URL="redis://localhost:6379/15" \
REDIS_URL="redis://localhost:6379/15" \
PYTHONPATH=backend python -m unittest discover -s tests -v

# Database-independent unit tests
PYTHONPATH=backend python -m unittest tests/test_config.py -v
PYTHONPATH=backend python -m unittest tests/test_database_lifecycle.py -v
PYTHONPATH=backend python -m unittest tests/test_profiling.py -v
PYTHONPATH=backend python -m unittest tests/test_system_api.py -v

# Unit tests (no DB required)
PYTHONPATH=backend python -m unittest tests/test_sql_validation.py -v

# PostgreSQL integration & acceptance tests (requires test DB)
TEST_DATABASE_URL="postgresql+psycopg://postgres:your_password@localhost:5432/datapilot_test" \
PYTHONPATH=backend python -m unittest tests/test_dataset_service.py -v

TEST_DATABASE_URL="postgresql+psycopg://postgres:your_password@localhost:5432/datapilot_test" \
PYTHONPATH=backend python -m unittest tests/test_datasets_api.py -v

TEST_DATABASE_URL="postgresql+psycopg://postgres:your_password@localhost:5432/datapilot_test" \
PYTHONPATH=backend python -m unittest tests/test_connection_architecture.py -v

TEST_DATABASE_URL="postgresql+psycopg://postgres:your_password@localhost:5432/datapilot_test" \
PYTHONPATH=backend python -m unittest tests/test_schema_discovery.py -v

TEST_DATABASE_URL="postgresql+psycopg://postgres:your_password@localhost:5432/datapilot_test" \
PYTHONPATH=backend python -m unittest tests/test_schema_metadata.py -v

TEST_DATABASE_URL="postgresql+psycopg://postgres:your_password@localhost:5432/datapilot_test" \
PYTHONPATH=backend python -m unittest tests/test_connections_api.py -v

# Phase 4 CSV-to-Database ingestion & type inference tests
PYTHONPATH=backend python -m unittest tests/test_type_inference.py -v

TEST_DATABASE_URL="postgresql+psycopg://postgres:your_password@localhost:5432/datapilot_test" \
PYTHONPATH=backend python -m unittest tests/test_ingestion_api.py -v

TEST_DATABASE_URL="postgresql+psycopg://postgres:your_password@localhost:5432/datapilot_test" \
PYTHONPATH=backend python -m unittest tests/test_migrations.py -v
```

---

## Architecture, Deployment & Portfolio Documentation

- [Architecture Diagram](docs/ARCHITECTURE_DIAGRAM.md)
- [Database Schema Diagram](docs/DATABASE_SCHEMA_DIAGRAM.md)
- [Technical Architecture Explanation](docs/TECHNICAL_ARCHITECTURE_EXPLANATION.md)
- [Local & Staging Setup Guide](docs/SETUP_GUIDE.md)
- [Production Deployment & Operations Runbook](docs/PRODUCTION_DEPLOYMENT_AND_OPERATIONS.md)
- [Evaluation Report](docs/EVALUATION_REPORT.md)
- [Reproducible Demo Script & Shot List](docs/DEMO_SCRIPT.md)
- Tracking & Readiness: [PROJECT_TRACKER.md](PROJECT_TRACKER.md), [CURRENT_STATE.md](CURRENT_STATE.md), [IMPLEMENTATION_LOG.md](IMPLEMENTATION_LOG.md), [TESTING_AND_VALIDATION_REPORT.md](TESTING_AND_VALIDATION_REPORT.md), [KNOWN_ISSUES.md](KNOWN_ISSUES.md), [DEPLOYMENT_READINESS.md](DEPLOYMENT_READINESS.md), [PORTFOLIO_COMPLETION.md](PORTFOLIO_COMPLETION.md)
