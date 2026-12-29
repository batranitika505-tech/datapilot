# DataPilot AI — CSV-to-Database Ingestion Design (Milestone 4.1)

This document defines the design for Phase 4 CSV-to-PostgreSQL ingestion, covering relational mapping, type inference, schema preview, error handling, bulk loading, transactionality, and data lineage.

---

## 1. Destination Database & Managed Schema

- **Destination Database**: DataPilot's internal PostgreSQL database (`backend/app/database.py`).
- **External Phase 3 Connections**: Strictly read-only; Phase 4 never writes imported CSV data to external connected databases.
- **Managed Schema**: `datapilot_data`.
  - Application metadata (`datasets`, `dataset_imports`, `database_connections`, `discovered_*`) remains in `public`.
  - Imported user tables are created exclusively inside `datapilot_data`.
  - CSV filenames and headers cannot specify or override the destination schema.
  - Application tables cannot be overwritten by imports.

---

## 2. CSV-to-Table & Column Mapping

### 2.1 Table Naming & Conflict Rules
- **Default Table Base Name**: Derived deterministically from `dataset.filename`:
  1. Strip `.csv` suffix and lowercase.
  2. Replace any sequence of characters outside `[a-z0-9_]` with `_`.
  3. Collapse consecutive underscores and strip leading/trailing `_`.
  4. If empty or starting with a digit, prefix with `t_`.
  5. Truncate base name to 52 bytes so a `_v{N}` suffix fits within PostgreSQL's 63-byte identifier limit (`NAMEDATALEN - 1`).
- **Default Versioned Table Name**: `{base_name}_v{version}` (e.g., `employees_v1`, `employees_v2`).
- **User-Specified Table Name**: Optional `table_name` override is normalized and validated through the same identifier rules.
- **No Accidental Overwrites**: If a target table already exists in `datapilot_data`, the import fails safely with `409 Conflict` rather than dropping or overwriting existing data.

### 2.2 Column Normalization Rules
- Lowercase, strip surrounding whitespace, replace non-`[a-z0-9_]` characters with `_`, collapse underscores, and strip leading/trailing `_`.
- Empty normalized header falls back to `col_{ordinal_position}`.
- Leading digit is prefixed with `c_`.
- Strict SQL reserved keywords (e.g., `select`, `order`, `user`, `group`, `table`, `where`, `from`, `join`, `limit`, `offset`, `primary`, `key`, `default`, `null`, `true`, `false`, `date`, `timestamp`) are suffixed with `_col` for query ergonomics.
- Duplicate normalized names within the same CSV receive `_2`, `_3`, etc., while staying within PostgreSQL's 63-byte identifier limit.
- Original CSV header → normalized PostgreSQL column name mapping is preserved in `DatasetImport.column_mapping`.
- All SQL DDL and `COPY` statements use `psycopg.sql.Identifier` / `sqlalchemy.sql.quoted_name`—never raw string interpolation.

---

## 3. Column Type Inference

Inference streams the entire CSV row-by-row in bounded memory (`csv.reader`) so large files are evaluated across all rows without loading the full dataset into memory.

| CSV Values | Inferred PostgreSQL Type | Rules & Safeguards |
|---|---|---|
| `true`, `false` (case-insensitive) | `BOOLEAN` | Numeric `0`/`1` is inferred as `INTEGER`, not `BOOLEAN`, to avoid losing numeric semantics. |
| Signed 32-bit integers (`-2147483648` to `2147483647`) | `INTEGER` | Leading-zero tokens like `"00123"` are **preserved as `TEXT`**. |
| Signed 64-bit integers | `BIGINT` | Leading-zero tokens like `"00123"` are **preserved as `TEXT`**. |
| Decimal numbers (e.g. `12.50`, `-99.75`) | `NUMERIC` | Leading-zero integer parts like `"001.5"` are preserved as `TEXT`; `NUMERIC` preserves exact decimal precision. |
| Standard UUID strings | `UUID` | Validated via `uuid.UUID`. |
| ISO dates (`YYYY-MM-DD`) | `DATE` | Distinct from timestamps. |
| ISO datetimes without timezone | `TIMESTAMP` | E.g. `2026-11-18T10:30:00`. |
| ISO datetimes with `Z` or `±HH:MM` | `TIMESTAMPTZ` | Timezone-aware timestamps preserved. |
| Mixed, ambiguous, or all-NULL columns | `TEXT` | Safe non-destructive fallback. |

- **Supported User Overrides**: `TEXT`, `INTEGER`, `BIGINT`, `NUMERIC`, `DOUBLE PRECISION`, `BOOLEAN`, `DATE`, `TIMESTAMP`, `TIMESTAMPTZ`, `UUID`. Overrides are validated before table creation.

---

## 4. Schema Preview

`POST /api/datasets/{dataset_id}/import/preview` returns:
- `dataset_id`, `destination_schema` (`"datapilot_data"`), `proposed_table_name`, `next_version`
- Per-column: `original_name`, `normalized_name`, `ordinal_position`, `inferred_type`, `nullable`, `sample_values` (up to 5 non-null samples), `warnings`, `name_transformed`
- Supports optional overrides in the preview request so users can validate custom names/types before execution.

---

## 5. Missing, Malformed Values & Upload Limits

- **Null Handling**: Empty fields (`""`) and whitespace-only fields are treated as SQL `NULL` during inference and `COPY` (`NULL ''`).
- **Strict CSV Parsing & Atomic Failure Policy**: Both inference and `COPY` ingestion use `csv.reader(f, strict=True)`. Malformed rows (wrong column count, unclosed quoted fields, invalid quote placement, encoding errors, or values incompatible with confirmed types) fail the import atomically (`400 Bad Request` for CSV format errors). No partial rows or partial tables are committed.
- **Disk-Backed Upload Streaming**: `POST /api/datasets/upload` streams chunks directly to a temporary file on disk without accumulating the full file in memory, enforcing `Settings.MAX_UPLOAD_SIZE_BYTES` (default `10 MB`, configurable via `.env`) while receiving data, and atomically promotes the validated file via `os.replace`.

---

## 6. Bulk Loading, Transactionality & Validation

- **PostgreSQL `COPY FROM STDIN`**: Uses `psycopg` `cursor.copy(...)` to stream rows in bounded memory directly into `datapilot_data."<table>"`.
- **Atomic DDL + Data + Validation**:
  1. Lock the parent `Dataset` row (`SELECT ... FOR UPDATE`) to serialize concurrent imports for the same dataset.
  2. Inside the transaction: `CREATE TABLE`, `COPY FROM STDIN`, verify `COUNT(*)` equals `source_row_count`, verify destination column count and PostgreSQL types in `pg_catalog`, and persist `DatasetImport` (`status="succeeded"`).
  3. On any failure: `db.rollback()` reverts DDL and data atomically, and a separate transaction records `DatasetImport` (`status="failed"`, sanitized `failure_category` and `failure_message`).
- **Source File Preservation**: Original uploaded CSV files are never modified or deleted during or after import.
