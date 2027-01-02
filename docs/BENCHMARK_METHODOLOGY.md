# DataPilot AI — Benchmark Methodology

- **Versioned 30-Case Suite (`backend/app/evaluation/`):** Covers 10 categories (`sql_aggregation`, `sql_join`, `sql_filtering`, `sql_datetime`, `complex_multitable`, `ambiguous`, `unanswerable`, `document_retrieval`, `combined_investigation`, `security_rejection`).
- **Ground-Truth Isolation:** Expected SQL, AST specs, chart expectations, and passage expectations live in Python fixtures (`fixtures.py`) and are never exposed to prompts or retrieval.
- **Metrics:**
  - SQL Execution Success, Exact Match, Tolerance Match (`math.isclose` + midnight ISO normalization), AST Structural Match (`pglast`).
  - Retrieval `Precision@K`, `Recall@K`, `MRR`, Citation Validity, Deterministic Faithfulness, Chart Correctness, Security Rejection Rate, Mean/p95 Latency, Token Usage, and Estimated Cost.
- **Quota & Infrastructure Isolation:** `billing_quota_exceeded` and `rate_limited` errors set `evaluable=False` (`unevaluable_cases`) so provider outages are tracked transparently in `failure_breakdown` without distorting model-quality pass rates.
- **Historical & Current Baselines:** Preserves `eval_03688d9f1028` (`28/30`, `93.33%`) alongside `eval_dcac574dfeb7` (`24` passed, `2` failed, `4` quota-blocked) and offline `baseline_mock_v2.json`.
