# Phase 6 — Database Context and Semantic Understanding Design

## 1. Objectives & Boundaries

Phase 6 transforms raw Phase 3 PostgreSQL catalog metadata (`discovered_schemas`, `discovered_tables`, `discovered_columns`, `discovered_relationships`, `discovered_indexes`) into searchable, ranked, schema-versioned context for Phase 7 (NL-to-SQL), without introducing LLM calls, vector databases, or arbitrary SQL execution.

- **Distinction of Truth:**
  1. **Physical Discovery:** PostgreSQL catalog metadata from Phase 3.
  2. **User-Confirmed Semantic Metadata:** Descriptions, synonyms, metrics, terms, and rules explicitly entered or confirmed by users (`source="user_confirmed"`, `is_confirmed=True`).
  3. **System-Inferred Signals:** Deterministic retrieval/ranking hints (never silently promoted to confirmed business definitions or allowed to overwrite user-confirmed metadata).
  4. **Missing Metadata:** Explicitly surfaced via `missing_metadata_warnings`.

---

## 2. Semantic Metadata Data Model

All Phase 6 tables reside in DataPilot's internal PostgreSQL database (`public` schema), scoped by `connection_id` (`ON DELETE CASCADE` to `database_connections.id`), and reference physical objects by `(connection_id, schema_name, table_name[, column_name])` so user definitions survive Phase 3 schema refreshes (which replace `Discovered*` rows):

- `semantic_table_metadata` — table business description, provenance, `previous_description`, `is_stale`, `stale_reason`
- `semantic_column_metadata` — column business description, `semantic_classification`, `unit_or_format`, provenance, `previous_description`, `is_stale`, `stale_reason`
- `semantic_synonyms` — scoped synonyms for `table`, `column`, `metric`, or `term` with `normalized_synonym`
- `semantic_metrics` — metric name, description, non-executed `expression`, `referenced_tables`, `referenced_columns`, `previous_definition`, `is_active`, `is_stale`
- `semantic_terms` — business term, definition, `related_tables`, `related_columns`, `related_metric_ids`, `previous_definition`, `is_active`, `is_stale`
- `semantic_business_rules` — rule name, `rule_type`, description, `associated_tables`, `associated_columns`, `rule_metadata`, `previous_definition`, `is_active`, `is_stale`

---

## 3. Deterministic Retrieval, Ranking & Join-Path Discovery

- **Join-Path Discovery:** Bidirectional BFS over confirmed `DiscoveredRelationship` foreign keys with cycle prevention, composite FK column ordering, configurable `max_depth`, early `max_paths` stopping, preloaded relationship reuse, and shortest-path + lexicographical ranking. Never invents joins from similar column names.
- **Tokenization & Ranking:** Normalizes question tokens (snake_case/camelCase splitting, singularization, stopword removal) and scores tables/columns transparently across: exact identifier match, exact synonym match, business term match, description match, metric/rule relevance, and FK connectivity (including intermediate bridge tables discovered in `join_paths`). Ties break deterministically by `schema_name, table_name`.
- **Ambiguity & Bounds:** Preserves fully qualified `schema.table` names, surfaces duplicate table/column name ambiguities, and strictly enforces `max_tables`, `max_columns`, `max_relationships`, and `CONTEXT_MAX_RESPONSE_BYTES` (trimming tables, secondary lists, and columns if needed) with explicit `truncated` and `truncation_reasons` indicators.

---

## 4. Schema Refresh Reconciliation

Integrated into `refresh_connection_schema()`:
- Valid references remain `is_stale=False`.
- References to removed tables/columns are marked `is_stale=True` with `stale_reason` (never silently deleted).
- Restored objects automatically clear `is_stale=False`.
