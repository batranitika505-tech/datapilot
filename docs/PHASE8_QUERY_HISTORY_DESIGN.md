# Phase 8 — Query History and Reproducibility Design

## 1. Objective

Make every DataPilot AI database investigation traceable, auditable, and safely repeatable without breaking Phases 1–7 or prematurely introducing Phase 12 orchestration or Phase 16 authentication.

---

## 2. Data Model & Historical Integrity

### 2.1 `Investigation` (`public.investigations`)
Lightweight grouping entity for related manual and NL-to-SQL queries:
- `id` (UUID PK), `title` (`String(255)`), `original_question` (`Text`, nullable), `status` (`"active" | "completed" | "archived"`, default `"active"`), `connection_id` (`UUID`, `FK database_connections.id ON DELETE SET NULL`), `created_at`, `updated_at` (timezone-aware UTC).

### 2.2 `QueryExecution` (`public.query_executions`) Extensions
Preserves historical execution details immutably:
- `investigation_id` (`FK investigations.id ON DELETE SET NULL`, indexed)
- `parent_execution_id` (`FK query_executions.id ON DELETE SET NULL`, indexed) — links reruns to their origin without mutating the original row.
- `natural_language_query_id` (`FK natural_language_queries.id ON DELETE SET NULL`, indexed)
- `query_source` (`"manual" | "nl_sql" | "rerun"`)
- `original_question` (`Text`, nullable — preserved for NL-to-SQL and reruns; `None` for manual SQL)
- `generated_sql` (`Text`, nullable — initial generated SQL before bounded corrections)
- `executed_sql` (`Text`, nullable — final SQL submitted for execution; `sql_text` preserved for backward compatibility)
- `had_parameters` (`Boolean`), `parameter_count` (`Integer`) — parameter values are never stored in `query_executions` to prevent sensitive data persistence.
- `connection_snapshot_json` (`JSON`, nullable) — `{connection_id, name, db_type, database_name, target_type}` with zero credentials or URLs.
- `schema_fingerprint` (`String(64)`, nullable) — captured from `DatabaseConnection.schema_fingerprint` at execution time.
- `schema_snapshot_note` (`Text`, nullable) — explicit note that `schema_fingerprint` identifies the discovered schema version at execution time, not full historical DDL reconstruction.
- `dataset_provenance_json` (`JSON`, nullable) — list of `{dataset_id, import_id, destination_schema, destination_table, import_version}` resolved from `datapilot_data` `RangeVar` references against succeeded `DatasetImport` rows.
- `result_size_bytes` (`Integer`, nullable) — serialized JSON size of the bounded stored snapshot.

### 2.3 `NaturalLanguageQuery` (`public.natural_language_queries`) Extensions
- `investigation_id` (`FK investigations.id ON DELETE SET NULL`, indexed)
- `initial_generated_sql` (`Text`, nullable — preserves pre-correction SQL alongside final `generated_sql`)
- `schema_fingerprint` (`String(64)`, nullable)
- `connection_id` changed to `nullable=True, ondelete="SET NULL"` so deleting a `DatabaseConnection` never cascade-deletes historical NL-to-SQL records.

---

## 3. Provenance Capture & Limitations

1. **Schema Version Tracking**: Captures `DatabaseConnection.schema_fingerprint` at execution time. Subsequent schema refreshes update `DatabaseConnection.schema_fingerprint` without altering historical `QueryExecution` or `NaturalLanguageQuery` rows. *Limitation:* A fingerprint identifies the exact discovered schema version but does not store a full immutable DDL copy to reconstruct dropped historical tables.
2. **Dataset Version Tracking**: For managed queries (`datapilot_data`), `pglast` AST `RangeVar` table names are matched against `DatasetImport` (`status = 'succeeded'`) to record `dataset_id`, `import_id`, `destination_table`, and `import_version`. *Limitation:* Dynamic SQL or unreferenced tables cannot be statically attributed; external PostgreSQL queries rely on `connection_snapshot_json` and `schema_fingerprint` rather than DataPilot dataset versions.
3. **Result Integrity**: Stored `rows` remain bounded by `QUERY_MAX_ROWS` and `QUERY_MAX_RESULT_BYTES`. When `truncated=True`, `result_snapshot_note` explicitly states that only a bounded snapshot is stored.

---

## 4. Safe Rerun Lifecycle (`POST /api/queries/{query_id}/rerun`)

1. Load original `QueryExecution` (return `404` if missing).
2. Check connection availability: if `original.connection_id` is non-null and the live `DatabaseConnection` no longer exists, reject with `409 Conflict` (`connection_unavailable`).
3. Check parameter requirements: if `original.had_parameters` is `True` and no `parameters` were supplied in the rerun request, reject with `400 Bad Request` (`parameters_required`).
4. Revalidate SQL through Phase 5 `validate_read_only_sql()` and (for external connections with discovered metadata) `validate_generated_sql_against_schema()`.
5. Execute through Phase 5 `execute_query()` with read-only role, `statement_timeout`, and `QUERY_MAX_ROWS` / `QUERY_MAX_RESULT_BYTES`.
6. Persist a **new** `QueryExecution` with `parent_execution_id=original.id`, `query_source="rerun"`, `original_question=original.original_question`, `generated_sql=original.generated_sql`, and current `schema_fingerprint` / `dataset_provenance_json`, leaving the original record completely unchanged.

---

## 5. Authentication & Multi-User Isolation Boundary

DataPilot AI does not yet implement user authentication or RBAC (scheduled for Phase 16). Accordingly:
- Phase 8 does **not** invent fake user IDs or claim cross-user history isolation.
- All endpoints currently operate within a single-user/local-development security boundary.
- `investigations` and `query_executions` are structured so an `owner_id` / `principal_id` column and authorization filter can be added cleanly in Phase 16.

---

## 6. Outstanding Limitations and Deferred Guarantees

| Item | Correct Status |
|---|---|
| Multi-user isolation | Deferred to Phase 16 |
| Historical schema reconstruction | Fingerprint available; full reconstruction unavailable unless snapshots are implemented |
| Live OpenAI verification | Pending API billing credits |
