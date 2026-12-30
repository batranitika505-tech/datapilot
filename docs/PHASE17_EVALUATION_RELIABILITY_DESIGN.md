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


---

## 6. Independent Audit Findings & Clarifications (v2)

- **Benchmark Execution Classification:** In `mock` mode, PostgreSQL schema discovery, SQL AST validation (`pglast`), PostgreSQL query execution, `pgvector` cosine retrieval, Phase 9 chart selection, Phase 13 deferred capability rejection, Phase 14 deterministic verification, and Phase 16 `owner_id` isolation execute for real; only the LLM (`_EvalStubLLMProvider`) and embedding generation (`_EvalKeywordEmbedder`) are stubbed.
- **SQL AST Structural Match vs. Semantic Correctness:** `ast_structural_match` verifies `pglast` parseability plus presence of required tables, columns, joins, aggregations, `GROUP BY`, and `ORDER BY`. It does **not** prove semantic SQL equivalence (e.g., wrong `WHERE` constants); semantic correctness is evaluated via independent PostgreSQL result comparison (`sql_exact_match` and `sql_tolerance_match`).
- **Retrieval `Precision@3 = 0.3333` Root Cause:** In the 3-document evaluation corpus, each retrieval query has `1` relevant document (`total_relevant = 1`) and `top_k = 3` returns all `3` documents (`1/3 = 0.3333`, `Recall@3 = 1.0`, `MRR = 1.0`). This reflects `top_k = 3` against `1` relevant document per query rather than a retrieval ranking failure. `compute_retrieval_metrics()` uses `k` as the `Precision@K` denominator and marks queries with `total_relevant == 0` as `eligible=False`.
- **Citation Validity (`4/6` in v1 -> `4/4` in v2):** `baseline_mock` (`eval_fd99b02ec972`) passed all `3` retrieved `document_evidence` items from `comb_01` into `assess_citations` instead of filtering to `comb.cited_chunk_ids`. `baseline_mock_v2` evaluates only `comb.cited_chunk_ids` (`4/4 = 100.0%`), while preserving `baseline_mock.{json,md}` untouched.
- **Deterministic Faithfulness vs. Semantic Judge:** `deterministic_faithfulness_rate` checks non-empty answers, causal-claim safeguards, expected phrases, `allowed_numbers`, citation validity/scope, and verification contradiction flags. It is **not** a general semantic LLM judge.
- **Mock Latency:** Measured `~24.1 ms` mean latency excludes live OpenAI network/inference time and is **not** representative of production or live LLM investigation latency.
- **Concurrent Cleanup Isolation:** `BenchmarkRunner.run()` scopes `finding_evidence` and `document_chunks` deletions to `owner_id IN (:a, :b)`, validates `eval_bench_[0-9a-f]{10}` before `DROP SCHEMA IF EXISTS ... CASCADE`, removes temporary document directories, and disposes engines in `finally`.


---

## 7. Expanded 36-Question Retrieval Evaluation & Hybrid Improvement

- **Corpus & Benchmark (`backend/app/evaluation/retrieval_benchmark.py`):** 10 multi-section documents and 36 passage-level questions (30 eligible across `exact_keyword`, `semantic_paraphrase`, `multi_passage`, `distractor_disambiguation`, `technical_terminology`, plus 6 `no_relevant_evidence` queries) using `DeterministicSemanticHashEmbedder` (zero label leakage; mock-only, not live OpenAI embeddings).
- **Controlled Comparison Results:**
  - `baseline_pure_vector` (`min_score=0.0`): `P@1=1.0000`, `P@3=0.3555`, `P@5=0.2133`, `R@3=0.9056`, `MRR=1.0000`, `nDCG@3=0.9176`, `No-Answer Rejection=0.0%`, `mean_latency=2.55ms`.
  - `vector_threshold_0.22`: `P@3=0.8278`, `R@3=0.8444`, `MRR=0.9667`, `No-Answer Rejection=100.0%`, `mean_latency=2.34ms`.
  - **Selected Strategy (`hybrid_fts_rerank_0.18`):** PostgreSQL `pgvector` cosine similarity + `ts_rank_cd` full-text search (`use_hybrid=True`) + deterministic lexical/code-token reranker (`rerank=True`) + calibrated threshold (`RAG_MIN_RELEVANCE_SCORE=0.18`):
    - `P@1=1.0000`, **`P@3=0.8611`**, `P@5=0.8611`, **`R@3=0.9056`**, `R@5=0.9056`, **`MRR=1.0000`**, `nDCG@3=0.9246`, **`No-Answer Rejection=100.0%`** (6/6), `mean_latency=5.07ms`.
- **Saved Reports:** `docs/evaluation/benchmark_results/retrieval_baseline_36q.json` and `docs/evaluation/benchmark_results/retrieval_improved_36q.{json,md}` (preserving `baseline_mock.*` and `baseline_mock_v2.*` untouched).


---

## 8. Final Retrieval Audit Corrections (v2)

- **Metric Separation (`retrieval_benchmark.py`):** Separated conventional `Precision@K` (`relevant_in_top_K / K`, fixed denominator `K`) from `PrecisionAmongReturned@K` (`relevant_in_top_K / min(K, len(retrieved))`).
- **Dotted Version Tokenization (`document_retrieval.py`):** Updated `_TOKEN_RE` to `[a-z0-9]+(?:[._-][a-z0-9]+)*` so dotted version identifiers like `v1.2` vs `v1.3` are preserved as whole tokens during lexical reranking.
- **Final Audit Report (`docs/evaluation/benchmark_results/retrieval_final_audit.{json,md}`):**
  - `baseline_pure_vector`: `P@3=0.3555`, `PAR@3=0.3555`, `R@3=0.9056`, `MRR=1.0000`, `nDCG@3=0.9176`, `No-Answer Rejection=0.0%` (0/6)
  - `hybrid_fts_rerank_0.18` (Selected): `P@3=0.3555`, `PAR@3=0.8611`, `R@3=0.9056`, `MRR=1.0000`, `nDCG@3=0.9246`, `No-Answer Rejection=100.0%` (6/6), `mean=5.09ms`, `median=4.93ms`, `p95=5.80ms`
  - Preserved all historical files (`baseline_mock.*`, `baseline_mock_v2.*`, `retrieval_baseline_36q.json`, `retrieval_improved_36q.*`).
