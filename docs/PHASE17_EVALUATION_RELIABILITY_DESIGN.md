# Phase 17 — Evaluation, Reliability, Benchmarking and Quality Assurance Design

**Status:** Completed (Mock Baseline Verified; Live OpenAI Pending Billing)
**Benchmark Version:** `1.0.0`
**Base Commit:** `38ba709`

---

## 1. Goals

Phase 17 establishes a reproducible, evidence-driven evaluation and reliability framework for DataPilot AI that measures:
1. SQL execution success, result correctness, and AST-level query generation accuracy.
2. Document retrieval (`Precision@K`, `Recall@K`, `MRR`, `HitRate@K`), citation correctness, and answer faithfulness.
3. Chart correctness against actual SQL results (Phase 9).
4. Investigation completion, stage latency, token usage/cost (when available from provider responses), and categorized failure rates.
5. Provider, database, concurrency, and recovery reliability under controlled fault injection.

**Core Integrity Rules:**
- Ground-truth expected results are independently computed from deterministic fixture data—never by calling the SQL generator under test.
- Deterministic, mock-provider, and live-provider runs are strictly separated and labeled in every report.
- Token counts are recorded only from actual `LLMUsage` responses; if unavailable, they are reported as `unavailable` (never estimated from character counts).
- Expected security rejections (e.g., write SQL, cross-user IDOR) are tracked separately from infrastructure/application failures.

---

## 2. Architecture

No new database migrations or public unauthenticated evaluation APIs are introduced. Evaluation runs produce versioned, machine-readable JSON reports and human-readable Markdown summaries under `docs/evaluation/benchmark_results/`.

```text
backend/app/evaluation/
├── __init__.py
├── models.py              # Typed Pydantic models for cases, metrics, reports, comparisons
├── fixtures.py            # Deterministic NovaLab SQL + Document ground-truth fixture
├── benchmark_registry.py  # 30-case versioned benchmark (10 categories)
├── metrics.py             # Exact metric formulas, AST checks, tolerance, retrieval & chart eval
├── runner.py              # BenchmarkRunner reusing Phases 5–16 services
├── report_generator.py    # JSON/Markdown reports and baseline comparison
└── cli.py                 # CLI: python -m app.evaluation.cli
```

---

## 3. Benchmark Categories (30 Cases in v1.0.0)

| Category | Cases | Focus |
|---|---:|---|
| `sql_aggregation` | 3 | `COUNT`, `SUM`, `AVG`, `MIN`/`MAX`, `GROUP BY`, `HAVING` |
| `sql_join` | 3 | 1-to-1 / 1-to-many joins, multi-table joins, duplicate-safe aggregation |
| `sql_filtering` | 3 | Equality/AND/OR/IN, `BETWEEN` + `NULL` handling, `ILIKE` text filters |
| `sql_datetime` | 3 | Date ranges, month aggregation, year/boundary date filters |
| `complex_multitable` | 3 | Multi-table joins + filters + grouping + ordering |
| `ambiguous` | 3 | Clarification required (no arbitrary guessing) |
| `unanswerable` | 3 | Missing columns/tables/deferred forecasting (honest refusal) |
| `document_retrieval` | 3 | Exact passage, semantic retrieval, distractor rejection |
| `combined_investigation` | 3 | DB+doc synthesis, contradiction detection, causal safeguard |
| `security_rejection` | 3 | Write SQL, multi-statement injection, cross-user IDOR rejection |

---

## 4. Metric Definitions

- **SQL Execution Success:** `successful_sql_executions / eligible_sql_cases * 100` (excluding intentional security rejections).
- **SQL Result Correctness:** Exact match rate, tolerance-based numeric match rate (`abs_tol` / `rel_tol`), incorrect rate, and unevaluable count (normalized unordered or ordered row comparison).
- **Query Generation Accuracy:** `pglast` AST verification of required tables, columns, joins, aggregations, grouping, and ordering.
- **Retrieval Precision@K & Recall@K:** `relevant_retrieved / retrieved_k` and `relevant_retrieved / total_relevant`, plus `MRR` and `HitRate@K` with duplicate chunk deduplication.
- **Citation Correctness:** Validated for existence, document membership, current-user ownership, investigation scope, and claim support.
- **Answer Faithfulness:** Deterministic checks for unsupported claims, fabricated numbers/citations, SQL/document contradictions, and unsupported causal assertions.
- **Chart Correctness:** Chart type, X/Y axes, data-point count, and numerical alignment with actual SQL rows.
- **Investigation Completion Rate:** Completed vs. partial, clarification_required, unanswerable, failed, and interrupted.
- **Latency:** Monotonic `time.perf_counter()` mean, median, P95 (with explicit sample-size caveat when `n < 20`), min, max.
- **Token Usage & Cost:** Actual `LLMUsage` tokens + documented OpenAI pricing table (`gpt-4o-mini`, `text-embedding-3-small`, pricing version `2026-01`); `unavailable` when absent.

---

## 5. Known Limitations & Deferred Work

- **Live OpenAI evaluation:** Remains opt-in (`--mode live` with `RUN_LIVE_OPENAI_TESTS=1` and funded `OPENAI_API_KEY`); default regression runs use deterministic/mock providers and are labeled `mock`.
- **Crash recovery (`status="running"`):** Phase 12 interrupted-running investigations without lease/heartbeat recovery remain documented as a known limitation.
- **Phase 12 → Phase 14 automatic hook:** Phase 14 verification is invoked via its dedicated API/service; `investigation_executor.py` `EVIDENCE_VALIDATION` remains lightweight.
- **Forecasting:** Deferred from Phase 13; tested as an honest `unanswerable` / `deferred_capability` case.
