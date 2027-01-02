# DataPilot AI — Evaluation Report

## 1. Benchmark Design & Ground-Truth Isolation
- **Benchmark Suite:** 30 cases across 10 categories (`sql_aggregation`, `sql_join`, `sql_filtering`, `sql_datetime`, `complex_multitable`, `ambiguous`, `unanswerable`, `document_retrieval`, `combined_investigation`, `security_rejection`) in `backend/app/evaluation/benchmark_registry.py`.
- **Ground-Truth Approach:** Independent Python fixtures (`backend/app/evaluation/fixtures.py`) compute expected SQL results, AST structural expectations, chart metadata, retrieval passage expectations, and security rejections without exposing answer keys to prompts or retrieval.
- **Quota Classification:** `billing_quota_exceeded` and `rate_limited` errors are classified as `evaluable=False` (`unevaluable_cases`) so infrastructure/quota outages are never counted as model-quality failures.

---

## 2. Historical Valid Live Baseline (Preserved)
- **Evaluation ID:** `eval_03688d9f1028`
- **Score:** **28 / 30 (93.33%)**
- **Provider / Model:** Google Gemini (`gemini-3.5-flash-lite` + `gemini-embedding-2`, 1536d)

---

## 3. 2027-01-02 Live Benchmark Attempt (`eval_dcac574dfeb7`)
- **Report Artifacts:** `docs/evaluation/benchmark_results/live_stage3_run1.json` & `.md`
- **Status:** **INCOMPLETE / QUOTA-INTERRUPTED** (4 cases hit `billing_quota_exceeded` mid-run; Run 2 and Run 3 **BLOCKED** pending billed quota).
- **Targeted Live Stability (`2027-01-02`):**
  - `filt_03_text_ilike_priority`: `4/4` evaluable passed (`#1–#4`); `#5` hit `billing_quota_exceeded` (`STOPPED_ON_QUOTA`).
  - `comb_01_alpha_september_yield`: `3/10` passed (`#6`, `#8`, `#9` `completed`); `6` degraded to `partial` during transient `provider_error`; `1` (`#10`) `completed` mismatch.
  - `join_01_customer_order_stats` root cause: `ast_assessment.overall_match=True`, `sql_comparison.reason="Shape mismatch: got 3x5, expected 3x4"` (1 extra column projected).
- **Observed Results (`eval_dcac574dfeb7`):**
  - **Total Cases:** 30 (`Passed: 24`, `Failed: 2`, `Skipped: 0`, `Unevaluable: 4`)
  - **Model/Provider Failures:** `join_01_customer_order_stats` (`accuracy_mismatch`), `join_02_completed_orders_regions` (`provider_error`: Gemini 503)
  - **Unevaluable (Quota):** `filt_03_text_ilike_priority`, `dt_01_completed_orders_2025_q3`, `dt_02_monthly_revenue_2025`, `dt_03_completed_orders_2026` (`billing_quota_exceeded`)
  - **SQL Execution Success:** 11/12 (91.67%) | **SQL Tolerance Match:** 10/11 (90.91%) | **AST Match:** 10/11 (90.91%)
  - **Retrieval Recall@K / MRR:** 1.0 / 1.0 | **Citation Validity:** 4/4 (100%) | **Faithfulness:** 6/6 (100%) | **Security Rejection:** 3/3 (100%)
  - **Mean Latency:** 1993.23 ms (`p95=6103.11 ms`)

---

## 4. Offline Deterministic Mock Baselines
- `docs/evaluation/benchmark_results/baseline_mock.json` and `baseline_mock_v2.json` remain preserved for deterministic offline CI regression.
