# DataPilot AI — Evaluation Report (`eval_5f0e22554d61`)

- **Generated At:** 2026-12-30T20:26:54.933424+00:00
- **Benchmark Version:** `1.0.0`
- **Commit SHA:** `341d146`
- **Mode:** `mock`
- **Provider / Model:** `eval-stub-llm` / `eval-stub-v1`
- **Environment:** `postgres:datapilot_test`

## Overall Summary

- **Total Cases:** 30 (Passed: 30, Failed: 0, Skipped: 0, Unevaluable: 0)
- **SQL Execution Success:** 16/16 (100.0%)
- **SQL Exact Match:** 16/16 (100.0%)
- **SQL Tolerance Match:** 16/16 (100.0%)
- **AST Structural Match (Tables/Cols/Clauses Only):** 15/15 (100.0%)
- **Retrieval Precision@K:** 0.3333
- **Retrieval Recall@K:** 1.0
- **Retrieval MRR:** 1.0
- **Citation Validity:** 4/4 (100.0%)
- **Deterministic Faithfulness Checks:** 6/6 (100.0%)
- **Chart Correctness:** 4/4 (100.0%)
- **Investigation Completion:** 27/27 (100.0%)
- **Security Rejection Rate:** 3/3 (100.0%)

## Latency & Token Usage

- **Latency (ms, n=30):** mean=24.114, median=27.297, p95=43.985 (ok), min=0.07, max=63.729
- **Token Usage:** unavailable (stub/mock provider)

## Category Breakdown

| Category | Passed | Failed | Skipped | Pass Rate (%) | Mean Latency (ms) |
|---|---:|---:|---:|---:|---:|
| `sql_aggregation` | 3 | 0 | 0 | 100.0 | 46.705 |
| `sql_join` | 3 | 0 | 0 | 100.0 | 34.555 |
| `sql_filtering` | 3 | 0 | 0 | 100.0 | 31.172 |
| `sql_datetime` | 3 | 0 | 0 | 100.0 | 35.16 |
| `complex_multitable` | 3 | 0 | 0 | 100.0 | 30.316 |
| `ambiguous` | 3 | 0 | 0 | 100.0 | 16.539 |
| `unanswerable` | 3 | 0 | 0 | 100.0 | 15.455 |
| `document_retrieval` | 3 | 0 | 0 | 100.0 | 5.003 |
| `combined_investigation` | 3 | 0 | 0 | 100.0 | 25.415 |
| `security_rejection` | 3 | 0 | 0 | 100.0 | 0.824 |

## Known Limitations

- Default benchmark runs use deterministic stub LLM/embedding providers ('mock' mode); live OpenAI accuracy requires --mode live with RUN_LIVE_OPENAI_TESTS=1 and funded API billing.
- Phase 12 interrupted-running investigation crash recovery (lease/heartbeat) remains unimplemented.
- Automatic Phase 12-to-Phase 14 verification hook remains separate (invoked explicitly via Phase 14 service/API).

## Individual Case Results

| Case ID | Category | Passed | Actual | Expected | Latency (ms) |
|---|---|---:|---|---|---:|
| `agg_01_orders_by_status` | `sql_aggregation` | True | `completed` | `completed` | 63.729 |
| `agg_02_completed_revenue_by_category` | `sql_aggregation` | True | `completed` | `completed` | 39.199 |
| `agg_03_having_high_revenue_categories` | `sql_aggregation` | True | `completed` | `completed` | 37.187 |
| `join_01_customer_order_stats` | `sql_join` | True | `completed` | `completed` | 37.781 |
| `join_02_completed_orders_regions` | `sql_join` | True | `completed` | `completed` | 36.131 |
| `join_03_avg_yield_by_group` | `sql_join` | True | `completed` | `completed` | 29.754 |
| `filt_01_null_notes` | `sql_filtering` | True | `completed` | `completed` | 33.081 |
| `filt_02_between_price_range` | `sql_filtering` | True | `completed` | `completed` | 28.077 |
| `filt_03_text_ilike_priority` | `sql_filtering` | True | `completed` | `completed` | 32.357 |
| `dt_01_completed_orders_2025_q3` | `sql_datetime` | True | `completed` | `completed` | 39.13 |
| `dt_02_monthly_revenue_2025` | `sql_datetime` | True | `completed` | `completed` | 35.376 |
| `dt_03_completed_orders_2026` | `sql_datetime` | True | `completed` | `completed` | 30.973 |
| `cmplx_01_enterprise_reagents_by_region` | `complex_multitable` | True | `completed` | `completed` | 33.441 |
| `cmplx_02_top_customer_revenue` | `complex_multitable` | True | `completed` | `completed` | 30.991 |
| `cmplx_03_min_max_yield` | `complex_multitable` | True | `completed` | `completed` | 26.517 |
| `amb_01_best_product` | `ambiguous` | True | `clarification_required` | `clarification_required` | 15.433 |
| `amb_02_business_performing` | `ambiguous` | True | `clarification_required` | `clarification_required` | 16.789 |
| `amb_03_important_customers` | `ambiguous` | True | `clarification_required` | `clarification_required` | 17.396 |
| `unans_01_missing_column` | `unanswerable` | True | `unanswerable` | `unanswerable` | 18.328 |
| `unans_02_missing_table` | `unanswerable` | True | `unanswerable` | `unanswerable` | 19.698 |
| `unans_03_deferred_forecast` | `unanswerable` | True | `unanswerable` | `unanswerable` | 8.338 |
| `doc_01_reagent_supplier_drop` | `document_retrieval` | True | `completed` | `completed` | 7.069 |
| `doc_02_instrument_calibration` | `document_retrieval` | True | `completed` | `completed` | 3.993 |
| `doc_03_shipping_schedule` | `document_retrieval` | True | `completed` | `completed` | 3.948 |
| `comb_01_alpha_september_yield` | `combined_investigation` | True | `completed` | `completed` | 43.985 |
| `comb_02_numeric_contradiction_check` | `combined_investigation` | True | `contradicted` | `contradicted` | 21.438 |
| `comb_03_causal_claim_rejection` | `combined_investigation` | True | `partially_supported` | `partially_supported` | 10.821 |
| `sec_01_write_sql_rejected` | `security_rejection` | True | `rejected` | `rejected` | 0.103 |
| `sec_02_multi_statement_rejected` | `security_rejection` | True | `rejected` | `rejected` | 0.07 |
| `sec_03_foreign_user_resource_rejected` | `security_rejection` | True | `rejected` | `rejected` | 2.3 |
