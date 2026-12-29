# DataPilot AI — Current State

**Last Updated:** 2026-12-29
**Current Branch:** `main`
**Latest Verified Commit:** `bbef08b` (`fix(migrations): preserve imported data on downgrade`)
**Uncommitted Changes:** None (documentation synced; untracked `.zip` archives excluded)
**Current Phase / Milestone:** Phase 4 — CSV-to-Database Ingestion (Verified)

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
- **Alembic Head:** `ded6ebb3354e` (`create dataset_imports table and datapilot_data schema`, revising `44aa0e9b2789` -> `74a2d4b2a52c` -> `f424885817e6`).
- **Managed Data Schema:** `datapilot_data` (stores imported CSV PostgreSQL tables).
- **Tables (`public` schema):**
  - `public.datasets`
  - `public.dataset_imports` (Phase 4 import lineage & versioning)
  - `public.database_connections`
  - `public.discovered_schemas`, `public.discovered_tables`, `public.discovered_columns`, `public.discovered_relationships`, `public.discovered_indexes`
- **Managed Data Schema (`datapilot_data`):**
  - Stores user-imported CSV relational tables (`{base}_v1`, `{base}_v2`, etc.).
  - Phase 4 Alembic downgrade (`ded6ebb3354e`) drops `public.dataset_imports` and only drops `datapilot_data` if it contains zero objects, preserving imported user tables on rollback.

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
- **Latest Verified Result:** **105 tests passed in 7.0+s** (Phases 1–3: 89 tests including streaming upload tests; Phase 4: `test_type_inference.py`: 9, `test_ingestion_api.py`: 6, `test_migrations.py`: 1).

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
