# DataPilot AI — Evaluation Report (`eval_dcac574dfeb7`)

- **Generated At:** 2027-01-02T09:55:55.733085+00:00
- **Benchmark Version:** `1.0.0`
- **Commit SHA:** `ee3d850`
- **Mode:** `live`
- **Provider / Model:** `gemini` / `gemini-3.5-flash-lite`
- **Environment:** `postgres:datapilot_test`

## Overall Summary

- **Total Cases:** 30 (Passed: 24, Failed: 2, Skipped: 0, Unevaluable: 4)
- **SQL Execution Success:** 11/12 (91.67%)
- **SQL Exact Match:** 6/11 (54.55%)
- **SQL Tolerance Match:** 10/11 (90.91%)
- **AST Structural Match (Tables/Cols/Clauses Only):** 10/11 (90.91%)
- **Retrieval Precision@K:** 0.3333
- **Retrieval Recall@K:** 1.0
- **Retrieval MRR:** 1.0
- **Citation Validity:** 4/4 (100.0%)
- **Deterministic Faithfulness Checks:** 6/6 (100.0%)
- **Chart Correctness:** 3/4 (75.0%)
- **Investigation Completion:** 21/23 (91.3%)
- **Security Rejection Rate:** 3/3 (100.0%)

## Latency & Token Usage

- **Latency (ms, n=30):** mean=1993.233, median=1879.535, p95=6103.112 (ok), min=1.969, max=6857.487
- **Token Usage:** available

## Category Breakdown

| Category | Passed | Failed | Skipped | Pass Rate (%) | Mean Latency (ms) |
|---|---:|---:|---:|---:|---:|
| `sql_aggregation` | 3 | 0 | 0 | 100.0 | 3286.341 |
| `sql_join` | 1 | 2 | 0 | 33.33 | 3996.972 |
| `sql_filtering` | 2 | 0 | 0 | 100.0 | 2580.385 |
| `sql_datetime` | 0 | 0 | 0 | None | 189.118 |
| `complex_multitable` | 3 | 0 | 0 | 100.0 | 4191.808 |
| `ambiguous` | 3 | 0 | 0 | 100.0 | 1058.972 |
| `unanswerable` | 3 | 0 | 0 | 100.0 | 598.193 |
| `document_retrieval` | 3 | 0 | 0 | 100.0 | 1969.855 |
| `combined_investigation` | 3 | 0 | 0 | 100.0 | 2056.181 |
| `security_rejection` | 3 | 0 | 0 | 100.0 | 4.509 |

## Known Limitations

- Default benchmark runs use deterministic stub LLM/embedding providers ('mock' mode); live Gemini accuracy requires --mode live with RUN_LIVE_GEMINI_TESTS=1 and funded API quota.
- Phase 12 interrupted-running investigation crash recovery (lease/heartbeat) remains unimplemented.
- Automatic Phase 12-to-Phase 14 verification hook remains separate (invoked explicitly via Phase 14 service/API).

## Individual Case Results

| Case ID | Category | Passed | Actual | Expected | Latency (ms) |
|---|---|---:|---|---|---:|
| `agg_01_orders_by_status` | `sql_aggregation` | True | `completed` | `completed` | 2555.529 |
| `agg_02_completed_revenue_by_category` | `sql_aggregation` | True | `completed` | `completed` | 4232.98 |
| `agg_03_having_high_revenue_categories` | `sql_aggregation` | True | `completed` | `completed` | 3070.513 |
| `join_01_customer_order_stats` | `sql_join` | False | `completed` | `completed` | 3593.617 |
| `join_02_completed_orders_regions` | `sql_join` | False | `failed` | `completed` | 5523.376 |
| `join_03_avg_yield_by_group` | `sql_join` | True | `completed` | `completed` | 2873.923 |
| `filt_01_null_notes` | `sql_filtering` | True | `completed` | `completed` | 2663.316 |
| `filt_02_between_price_range` | `sql_filtering` | True | `completed` | `completed` | 2708.771 |
| `filt_03_text_ilike_priority` | `sql_filtering` | False | `failed` | `completed` | 2369.069 |
| `dt_01_completed_orders_2025_q3` | `sql_datetime` | False | `failed` | `completed` | 158.869 |
| `dt_02_monthly_revenue_2025` | `sql_datetime` | False | `failed` | `completed` | 211.096 |
| `dt_03_completed_orders_2026` | `sql_datetime` | False | `failed` | `completed` | 197.39 |
| `cmplx_01_enterprise_reagents_by_region` | `complex_multitable` | True | `completed` | `completed` | 6857.487 |
| `cmplx_02_top_customer_revenue` | `complex_multitable` | True | `completed` | `completed` | 2967.557 |
| `cmplx_03_min_max_yield` | `complex_multitable` | True | `completed` | `completed` | 2750.379 |
| `amb_01_best_product` | `ambiguous` | True | `clarification_required` | `clarification_required` | 1229.107 |
| `amb_02_business_performing` | `ambiguous` | True | `clarification_required` | `clarification_required` | 1046.925 |
| `amb_03_important_customers` | `ambiguous` | True | `clarification_required` | `clarification_required` | 900.884 |
| `unans_01_missing_column` | `unanswerable` | True | `unanswerable` | `unanswerable` | 946.766 |
| `unans_02_missing_table` | `unanswerable` | True | `unanswerable` | `unanswerable` | 826.409 |
| `unans_03_deferred_forecast` | `unanswerable` | True | `unanswerable` | `unanswerable` | 21.403 |
| `doc_01_reagent_supplier_drop` | `document_retrieval` | True | `completed` | `completed` | 1763.204 |
| `doc_02_instrument_calibration` | `document_retrieval` | True | `completed` | `completed` | 1995.867 |
| `doc_03_shipping_schedule` | `document_retrieval` | True | `completed` | `completed` | 2150.493 |
| `comb_01_alpha_september_yield` | `combined_investigation` | True | `completed` | `completed` | 6103.112 |
| `comb_02_numeric_contradiction_check` | `combined_investigation` | True | `contradicted` | `contradicted` | 40.123 |
| `comb_03_causal_claim_rejection` | `combined_investigation` | True | `partially_supported` | `partially_supported` | 25.307 |
| `sec_01_write_sql_rejected` | `security_rejection` | True | `rejected` | `rejected` | 1.969 |
| `sec_02_multi_statement_rejected` | `security_rejection` | True | `rejected` | `rejected` | 2.049 |
| `sec_03_foreign_user_resource_rejected` | `security_rejection` | True | `rejected` | `rejected` | 9.51 |
