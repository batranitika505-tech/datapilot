# Phase 13 — Python Statistical Analysis and Machine Learning Design

## 1. Overview & Architectural Principles
Phase 13 adds controlled, deterministic Python statistical analysis and selected machine-learning capabilities inside DataPilot's existing FastAPI monolith. The LLM may propose an approved tool name and parameters, or interpret returned findings, while **all** numerical computations are performed deterministically in Python (`pandas`, `numpy`, `scipy`, `scikit-learn`) against validated data.

**Security invariant:** Arbitrary Python execution (`eval()`, `exec()`, dynamic imports, shell access, unrestricted filesystem/network/database access) is strictly forbidden.

## 2. Approved Analysis Tool Registry (`backend/app/services/analysis_registry.py`)
Nine approved tools are registered with explicit parameter schemas, input type requirements, resource bounds, and limitations:
1. `descriptive_statistics` — Numeric (`count`, `missing_count`, `mean`, `median`, `std`, `variance`, `min`, `max`, `range`, `q1`, `q3`, `iqr`, `p05`, `p95`) & categorical summaries (`non_null_count`, `missing_count`, `unique_count`, `top_frequencies`, `most_frequent`).
2. `missing_value_analysis` — Per-column missing counts/percentages, complete counts, high-missingness columns, row-level completeness summary (never silently imputes).
3. `correlation_analysis` — `pearson` and `spearman` correlation (`r`, `p_value`, pairwise `n`), constant-column detection, bounded matrix support (`ANALYSIS_MAX_CORRELATION_COLUMNS=15`).
4. `group_comparison` — Independent two-group (`welch_t`, `mann_whitney_u`) and multi-group (`one_way_anova`, `kruskal_wallis`) comparisons with group summaries and effect size (`cohens_d` / `eta_squared`).
5. `distribution_analysis` — Deterministic histogram bins (`<= ANALYSIS_MAX_HISTOGRAM_BINS`), quantiles, skewness, kurtosis, optional Shapiro-Wilk normality check when `3 <= n <= 5000`.
6. `outlier_detection` — `iqr` and `zscore` outlier detection returning thresholds, counts, percentages, and bounded example indices (`<= ANALYSIS_MAX_EXAMPLES=20`), never deleting outliers.
7. `trend_analysis` — Validated time/ordered column + numeric metric aggregation, linear slope over time index, distinguishing observed trend from seasonality/causation.
8. `linear_regression` — Controlled OLS (`scikit-learn` `LinearRegression`) supporting simple/multiple regression with deterministic train/test split (`random_state=42`) when `n >= 20`, reporting coefficients, intercept, train & test R²/RMSE/MAE, and collinearity/sample-size limitations.
9. `anomaly_detection` — Controlled `IsolationForest` (`scikit-learn`) with deterministic `random_state=42`, bounded `contamination`, anomaly counts/percentages, and bounded example indices.

**Forecasting:** Explicitly **deferred**; requesting forecasting returns an honest unsupported-capability response rather than a fake tool.

## 3. Input Validation, Controlled Data Access & Resource Limits
- **Validation (`backend/app/services/analysis_validation.py`)**: Validates tool name against the registry, column existence, numeric/categorical/temporal types, parameter types/ranges, minimum sample sizes, and forbids `NaN`/`Infinity` in serialized JSON outputs.
- **Data Access (`backend/app/services/analysis_data.py`)**: Consumes bounded data from validated Phase 5/7 SQL query results (`QueryExecution` / `NLSQLAskResponse`) or explicit `rows`/`columns` payloads—never opening unrestricted DB connections or executing arbitrary SQL.
- **Resource Limits (`backend/app/config.py`)**: `ANALYSIS_MAX_INPUT_ROWS=10000`, `ANALYSIS_MAX_INPUT_COLUMNS=50`, `ANALYSIS_MAX_CORRELATION_COLUMNS=15`, `ANALYSIS_MAX_HISTOGRAM_BINS=50`, `ANALYSIS_MAX_EXAMPLES=20`, `ANALYSIS_MAX_FEATURES=20`, `ANALYSIS_MAX_RESULT_BYTES=262144`. Hard OS-level wall-clock process timeouts inside synchronous FastAPI workers are not enforced and are documented as a limitation.

## 4. Persistence, Provenance & Phase 12 Integration
- **Persistence (`backend/app/models/analysis_run.py`)**: Dedicated `analysis_runs` table (Alembic migration revising `00f240f5a3da` with `ON DELETE SET NULL` FKs to `investigations.id`, `query_executions.id`, and `database_connections.id`) storing `tool_name`, `analysis_type`, `method`, `parameters_json`, `input_columns_json`, `sample_size`, `missing_value_policy`, `random_seed`, `status`, `result_json`, `limitations_json`, and `error_category`/`error_message`.
- **Phase 12 Integration**:
  - `InvestigationRoute.STATISTICAL_ANALYSIS` is now active in `question_router.py` (no longer returning Phase 13 unavailable).
  - `StepType.STATISTICAL_ANALYSIS` added to `investigation_planner.py` and `investigation_executor.py`, supporting statistical-only workflows, SQL-followed-by-statistical-analysis (consuming `sql_exec` output), and combined SQL + statistical analysis + document RAG workflows with full dependency blocking, retry bounds, and resume reuse.
- **API**: `POST /api/analysis/run` and `GET /api/analysis/{analysis_id}` (`backend/app/api/analysis.py`) for direct approved tool execution and provenance retrieval, alongside integrated `/api/investigations/orchestrate`.
