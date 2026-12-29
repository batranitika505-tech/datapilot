# Phase 9 — Automatic Visualizations Design

## 1. Objective & Core Principle

Automatically convert actual PostgreSQL query results (`columns`, `rows`, `row_count`, `truncated`) into appropriate, deterministic, and traceable visualizations (`line`, `bar`, `scatter`, `histogram`, or `table` fallback) without executing separate SQL queries, inventing data, or requiring an LLM call.

---

## 2. Architecture & Module Separation

```text
QueryExecution / NLSQLAskResponse (columns + rows + query_execution_id)
  -> result_interpretation.py  (column classification + chartability assessment)
  -> chart_selection.py        (deterministic selection, compatibility validation, data prep, pattern explanation)
  -> schemas/visualization.py  (Pydantic VisualizationResponse contract)
  -> api/queries.py & services/nl_sql.py (attach visualization alongside preserved result table)
```

No database migration is introduced in Phase 9: visualizations are computed deterministically from the actual returned `columns` and `rows` (or stored bounded snapshots on `GET /api/queries/{query_id}`), preserving exact traceability to `query_execution_id`.

---

## 3. Result Interpretation (`backend/app/services/result_interpretation.py`)

Classifies each column using PostgreSQL `data_type` metadata first, with conservative value inspection when needed:
1. **Numeric**: `int2`, `int4`, `int8`, `float4`, `float8`, `numeric`, `decimal`, `real`, `double precision`, `smallint`, `integer`, `bigint` (handles `None`, finite `int`/`float` excluding `bool`, `Decimal`-encoded numeric strings when `data_type` is `numeric`/`decimal`, and rejects/excludes `NaN`/`Inf`).
2. **Temporal (`date` / `timestamp`)**: `date`, `timestamp`, `timestamptz`, `timestamp without time zone`, `timestamp with time zone` (or strict ISO-8601 date/datetime strings when `data_type` is unknown). Preserves timezone representation without silent reinterpretation.
3. **Identifier / High-Cardinality Exclusion**: `uuid` columns, `*_id` / `id` columns with all-unique values, or long free-text columns (`avg_len > 60` with high uniqueness) are flagged `is_identifier=True` / `is_free_text=True` and excluded from categorical bar-chart grouping.
4. **Categorical**: Non-numeric, non-temporal, non-identifier, non-free-text columns with manageable distinct cardinality.

---

## 4. Deterministic Chart Selection & Priority (`backend/app/services/chart_selection.py`)

1. **Empty (`row_count == 0`)** → `status="empty"`, `chart_type=None`, table fallback with explanation.
2. **Single-row (`row_count == 1`)** → `status="not_applicable"`, `chart_type="table"` (avoids misleading trend/scatter/histogram charts from 1 row).
3. **Line Chart**: At least 1 temporal column + >= 1 numeric column + >= 2 distinct chronological points. Chronologically sorted by parsed date/timestamp; null dates excluded and disclosed.
4. **Bar Chart**: At least 1 suitable categorical grouping column + >= 1 numeric measurement column + >= 2 rows. Preserves SQL result ordering (no arbitrary alphabetical re-sorting). If categories exceed `MAX_BAR_CATEGORIES` (20), applies top-20 display limit on the chart only, discloses `"Top 20 categories shown in chart; full result preserved in table"`, and keeps `rows` intact. Null categories are labeled `"(null)"` explicitly (never converted to 0).
5. **Scatter Plot**: >= 2 non-identifier numeric columns + >= 3 valid `(x, y)` pairs (and no dominant categorical/temporal grouping). Preserves row index mapping; excludes non-finite/null pairs explicitly. Enforces `MAX_CHART_POINTS` (500) with explicit disclosure. Does not claim correlation or statistical significance.
6. **Histogram**: 1 suitable numeric observation column + >= 5 finite numeric values with non-zero variance (or >= 3 values if distinct > 1). Uses Sturges/Freedman-Diaconis-bounded binning (`5..15` bins), covers `[min, max]`, handles negative and decimal values, and avoids calling grouped totals/averages `"raw observation distributions"` when column names/SQL indicate aggregation (`SUM`, `AVG`, `COUNT`, `total_`, `avg_`).
7. **Fallback**: Otherwise `status="not_applicable"`, `chart_type="table"` with a clear reason.

---

## 5. Compatibility Validation & Safe Fallbacks

Before returning `status="available"`, `validate_chart_compatibility()` verifies:
- Referenced X/Y columns exist in `columns`.
- Y-axis values are finite numbers (no `NaN`/`Inf`).
- Chart `data` is non-empty and matches `MAX_CHART_POINTS` / `MAX_BAR_CATEGORIES` / `MAX_CHART_SERIES` (3) / `MAX_CHART_PAYLOAD_BYTES` (128 KB).
- On validation or unexpected preparation error, returns `status="unavailable"` or `"not_applicable"` with table fallback **without** altering the SQL execution status.

---

## 6. Pattern Explanation & Methodology

Every available chart includes:
- **`methodology`**: `selection_reason`, `transformation`, `null_handling`, `point_limit_applied`, `source_query_execution_id`.
- **`pattern_summary`**: Deterministic observations computed strictly from the plotted data (e.g., min/max, highest/lowest category, chronological start-to-end change, observation count, bin range) without claiming causation, correlation, or statistical significance.

---

## 7. Security, Performance & Limits

- Zero SQL execution or database access inside visualization services.
- Never logs or exposes credentials or SQL parameters.
- Bounded memory/CPU: `MAX_CHART_POINTS = 500`, `MAX_BAR_CATEGORIES = 20`, `MAX_HISTOGRAM_BINS = 15`, `MAX_CHART_SERIES = 3`, `MAX_CHART_PAYLOAD_BYTES = 131072` (128 KB).
- Distinguishes Phase 5 `truncated` (query result limit) from chart-level `point_limit_applied` / category reduction / histogram binning.

---

## 8. Known Limitations & Deferred Functionality

- **Frontend rendering**: Recharts/Next.js UI rendering is deferred to Phase 15; Phase 9 provides the Recharts-compatible backend contract.
- **Statistical significance / ML**: Correlation coefficients, regression lines, and anomaly detection are deferred to Phase 13.
- **Historical charts on pruned/truncated snapshots**: When a historical `QueryExecution` had `rows` truncated by Phase 5 limits, any reconstructed chart reflects the bounded stored snapshot and discloses `truncated=True`.
