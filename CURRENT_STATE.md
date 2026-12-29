# DataPilot AI — Current State

**Last Updated:** 2026-12-29
**Current Branch:** `main`
**Latest Verified Commit:** `09d153d` (`docs: add backend setup and API documentation`)
**Uncommitted Changes:** Phase 3 implementation, migrations, tests, and tracker documentation (plus `datapilot.zip` untracked in root)
**Current Phase / Milestone:** Phase 3 — Database Connection and Management (Completed & Verified)

---

## 1. Project Overview

DataPilot AI is an evidence-driven AI data investigation platform built as a synchronous FastAPI monolith backed by PostgreSQL, SQLAlchemy 2.0, and Alembic. Phases 1, 2, and 3 are complete. DataPilot now supports both CSV dataset ingestion/profiling and secure external PostgreSQL connection management, Fernet credential encryption, catalog-based schema discovery, normalized metadata storage, deterministic fingerprinting, and inspection APIs.

---

## 2. Current Architecture & Backend Structure

```text
backend/app/
├── api/
│   ├── __init__.py       # api_router aggregating system, datasets, and connections routers
│   ├── connections.py    # /api/connections/* endpoints
│   ├── datasets.py       # /api/datasets/* endpoints
│   └── system.py         # / and /health/db endpoints
├── models/
│   ├── __init__.py       # Exports Dataset, DatabaseConnection, Discovered* models
│   ├── connection.py     # DatabaseConnection ORM model ('database_connections' table)
│   ├── dataset.py        # Dataset ORM model ('datasets' table)
│   └── schema_metadata.py# DiscoveredSchema, DiscoveredTable, DiscoveredColumn, DiscoveredRelationship, DiscoveredIndex
├── schemas/
│   ├── __init__.py       # Exports Dataset and Connection/Schema Pydantic schemas
│   ├── connection.py     # Request/response schemas for connections & discovered metadata
│   └── dataset.py        # DatasetSummary, DatasetDetail
├── services/
│   ├── __init__.py       # Re-exports dataset, connection, crypto, and metadata services
│   ├── connection.py     # Connection CRUD, credential rotation, deletion, connectivity testing
│   ├── connection_manager.py # Isolated external engine lifecycle, URL builder, timeouts, error classifier
│   ├── crypto.py         # Fernet authenticated encryption/decryption (DATAPILOT_ENCRYPTION_KEY)
│   ├── dataset.py        # CSV parsing, profiling, exclusive 'xb' file write, DB CRUD
│   ├── schema_discovery.py # PostgreSQL catalog-based discovery (read-only)
│   └── schema_metadata.py  # SHA-256 fingerprinting, schema diffing, atomic refresh, metadata queries
├── config.py             # Pydantic BaseSettings (DB, pool, DATAPILOT_ENCRYPTION_KEY)
├── database.py           # Application SQLAlchemy engine, SessionLocal, Base, get_db()
├── datasets.py           # Backward-compatible re-export shim
├── main.py               # create_app(), lifespan (engine + external engine disposal), global 500 handler
└── profiling.py          # DataFrame statistical profiling
```

---

## 3. Existing Application Database Design & Migrations

- **Database Engine:** PostgreSQL 18.4 via `postgresql+psycopg` (`SQLAlchemy==2.1.8`).
- **Alembic Head:** `44aa0e9b2789` (`create schema metadata tables`, revising `74a2d4b2a52c` -> `f424885817e6`).
- **Tables:**
  - `datasets`
  - `database_connections`
  - `discovered_schemas` (`ON DELETE CASCADE` from `database_connections`)
  - `discovered_tables` (`ON DELETE CASCADE` from `discovered_schemas` & `database_connections`)
  - `discovered_columns` (`ON DELETE CASCADE` from `discovered_tables`)
  - `discovered_relationships` (`ON DELETE CASCADE` from `database_connections` & `discovered_tables`)
  - `discovered_indexes` (`ON DELETE CASCADE` from `discovered_tables`)

---

## 4. Implemented API Endpoints

### System & Datasets
- `GET /`, `GET /health/db`
- `POST /api/datasets/inspect`, `POST /api/datasets/upload`, `GET /api/datasets/`, `GET /api/datasets/{dataset_id}`

### External Database Connections & Schema Inspection
- `POST /api/connections` — Register PostgreSQL connection (`201` / `409` / `422` / `500`)
- `GET /api/connections` — List registered connections (`200`)
- `GET /api/connections/{connection_id}` — Get connection metadata (`200` / `404` / `422`)
- `PATCH /api/connections/{connection_id}` — Update settings or rotate password (`200` / `404` / `409` / `422`)
- `DELETE /api/connections/{connection_id}` — Delete connection, secret, engine, and metadata (`204` / `404`)
- `POST /api/connections/{connection_id}/test` — Test connectivity safely (`200` / `404`)
- `GET /api/connections/{connection_id}/schemas` — List stored schemas (`200` / `404`)
- `GET /api/connections/{connection_id}/tables` — List stored tables/views (`200` / `404`)
- `GET /api/connections/{connection_id}/tables/{table}` — Inspect table columns, PK/FK, indexes (`200` / `404` / `409`)
- `POST /api/connections/{connection_id}/refresh` — Refresh schema metadata & compute diff/fingerprint (`200` / `404` / `502` / `503`)

---

## 5. Test Suite & Latest Verified Results

- **Command:**
  ```bash
  TEST_DATABASE_URL="postgresql+psycopg://postgres:<password>@localhost:5432/datapilot_test" \
  PYTHONPATH=backend .venv/bin/python -m unittest discover -s tests -v
  ```
- **Latest Verified Result:** **87 tests passed in 3.005s** (`test_config.py`: 7, `test_database_lifecycle.py`: 5, `test_dataset_service.py`: 17, `test_datasets_api.py`: 22, `test_profiling.py`: 5, `test_system_api.py`: 5, `test_connection_architecture.py`: 10, `test_schema_discovery.py`: 4, `test_schema_metadata.py`: 10, `test_connections_api.py`: 2).

---

## 6. Known Limitations

- Only PostgreSQL external connections (`db_type="postgresql"`) are supported in Phase 3.
- `DATAPILOT_ENCRYPTION_KEY` must be configured in `.env` / environment before registering or decrypting external connections.
- Rotating `DATAPILOT_ENCRYPTION_KEY` requires re-entering stored connection passwords (single active Fernet key).
- Schema refresh replaces the latest normalized snapshot in-place and returns the diff at refresh time rather than retaining historical snapshot rows.

---

## 7. Exact Next Steps

1. Review the uncommitted Phase 3 changes and commit them when ready.
2. Begin planning Phase 4 (NL-to-SQL / controlled query execution & analysis) on top of this verified connection and schema metadata foundation.
