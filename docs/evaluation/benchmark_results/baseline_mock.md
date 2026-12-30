# DataPilot AI — Evaluation Report (`eval_fd99b02ec972`)

- **Generated At:** 2026-12-30T20:12:23.389460+00:00
- **Benchmark Version:** `1.0.0`
- **Commit SHA:** `147eb34`
- **Mode:** `mock`
- **Provider / Model:** `eval-stub-llm` / `eval-stub-v1`
- **Environment:** `postgres:datapilot_test`

## Overall Summary

- **Total Cases:** 30 (Passed: 30, Failed: 0, Skipped: 0, Unevaluable: 0)
- **SQL Execution Success:** 16/16 (100.0%)
- **SQL Exact Match:** 16/16 (100.0%)
- **SQL Tolerance Match:** 16/16 (100.0%)
- **Query AST Accuracy:** 15/15 (100.0%)
- **Retrieval Precision@K:** 0.3333
- **Retrieval Recall@K:** 1.0
- **Retrieval MRR:** 1.0
- **Citation Validity:** 4/6 (66.67%)
- **Answer Faithfulness:** 6/6 (100.0%)
- **Chart Correctness:** 4/4 (100.0%)
- **Investigation Completion:** 27/27 (100.0%)
- **Security Rejection Rate:** 3/3 (100.0%)

## Latency & Token Usage

- **Latency (ms, n=30):** mean=24.517, median=27.872, p95=44.556 (ok), min=0.08, max=57.714
- **Token Usage:** unavailable (stub/mock provider)

## Category Breakdown

| Category | Passed | Failed | Skipped | Pass Rate (%) | Mean Latency (ms) |
|---|---:|---:|---:|---:|---:|
| `sql_aggregation` | 3 | 0 | 0 | 100.0 | 43.787 |
| `sql_join` | 3 | 0 | 0 | 100.0 | 35.512 |
| `sql_filtering` | 3 | 0 | 0 | 100.0 | 29.886 |
| `sql_datetime` | 3 | 0 | 0 | 100.0 | 40.566 |
| `complex_multitable` | 3 | 0 | 0 | 100.0 | 31.731 |
| `ambiguous` | 3 | 0 | 0 | 100.0 | 17.122 |
| `unanswerable` | 3 | 0 | 0 | 100.0 | 15.544 |
| `document_retrieval` | 3 | 0 | 0 | 100.0 | 4.931 |
| `combined_investigation` | 3 | 0 | 0 | 100.0 | 25.209 |
| `security_rejection` | 3 | 0 | 0 | 100.0 | 0.878 |

## Known Limitations

- Default benchmark runs use deterministic stub LLM/embedding providers ('mock' mode); live OpenAI accuracy requires --mode live with RUN_LIVE_OPENAI_TESTS=1 and funded API billing.
- Phase 12 interrupted-running investigation crash recovery (lease/heartbeat) remains unimplemented.
- Automatic Phase 12-to-Phase 14 verification hook remains separate (invoked explicitly via Phase 14 service/API).

## Individual Case Results

| Case ID | Category | Passed | Actual | Expected | Latency (ms) |
|---|---|---:|---|---|---:|
| `agg_01_orders_by_status` | `sql_aggregation` | True | `completed` | `completed` | 57.714 |
| `agg_02_completed_revenue_by_category` | `sql_aggregation` | True | `completed` | `completed` | 39.056 |
| `agg_03_having_high_revenue_categories` | `sql_aggregation` | True | `completed` | `completed` | 34.592 |
| `join_01_customer_order_stats` | `sql_join` | True | `completed` | `completed` | 38.585 |
| `join_02_completed_orders_regions` | `sql_join` | True | `completed` | `completed` | 36.808 |
| `join_03_avg_yield_by_group` | `sql_join` | True | `completed` | `completed` | 31.142 |
| `filt_01_null_notes` | `sql_filtering` | True | `completed` | `completed` | 31.223 |
| `filt_02_between_price_range` | `sql_filtering` | True | `completed` | `completed` | 27.171 |
| `filt_03_text_ilike_priority` | `sql_filtering` | True | `completed` | `completed` | 31.263 |
| `dt_01_completed_orders_2025_q3` | `sql_datetime` | True | `completed` | `completed` | 40.876 |
| `dt_02_monthly_revenue_2025` | `sql_datetime` | True | `completed` | `completed` | 39.77 |
| `dt_03_completed_orders_2026` | `sql_datetime` | True | `completed` | `completed` | 41.052 |
| `cmplx_01_enterprise_reagents_by_region` | `complex_multitable` | True | `completed` | `completed` | 33.457 |
| `cmplx_02_top_customer_revenue` | `complex_multitable` | True | `completed` | `completed` | 33.164 |
| `cmplx_03_min_max_yield` | `complex_multitable` | True | `completed` | `completed` | 28.573 |
| `amb_01_best_product` | `ambiguous` | True | `clarification_required` | `clarification_required` | 15.726 |
| `amb_02_business_performing` | `ambiguous` | True | `clarification_required` | `clarification_required` | 17.31 |
| `amb_03_important_customers` | `ambiguous` | True | `clarification_required` | `clarification_required` | 18.33 |
| `unans_01_missing_column` | `unanswerable` | True | `unanswerable` | `unanswerable` | 18.728 |
| `unans_02_missing_table` | `unanswerable` | True | `unanswerable` | `unanswerable` | 19.76 |
| `unans_03_deferred_forecast` | `unanswerable` | True | `unanswerable` | `unanswerable` | 8.144 |
| `doc_01_reagent_supplier_drop` | `document_retrieval` | True | `completed` | `completed` | 7.084 |
| `doc_02_instrument_calibration` | `document_retrieval` | True | `completed` | `completed` | 3.754 |
| `doc_03_shipping_schedule` | `document_retrieval` | True | `completed` | `completed` | 3.954 |
| `comb_01_alpha_september_yield` | `combined_investigation` | True | `completed` | `completed` | 44.556 |
| `comb_02_numeric_contradiction_check` | `combined_investigation` | True | `contradicted` | `contradicted` | 21.171 |
| `comb_03_causal_claim_rejection` | `combined_investigation` | True | `partially_supported` | `partially_supported` | 9.9 |
| `sec_01_write_sql_rejected` | `security_rejection` | True | `rejected` | `rejected` | 0.142 |
| `sec_02_multi_statement_rejected` | `security_rejection` | True | `rejected` | `rejected` | 0.08 |
| `sec_03_foreign_user_resource_rejected` | `security_rejection` | True | `rejected` | `rejected` | 2.411 |
