# DataPilot AI — 36-Question Retrieval Benchmark (Improved Hybrid + Rerank + Threshold)

- **Strategy:** `hybrid_fts_rerank_0.18`
- **Total Cases:** 36 (Eligible: 30, No-Relevant-Evidence: 6)
- **Precision@1 / @3 / @5:** 1.0 / 0.8611 / 0.8611
- **Recall@1 / @3 / @5:** 0.8778 / 0.9056 / 0.9056
- **MRR:** 1.0
- **nDCG@3 / @5:** 0.9246 / 0.9246
- **No-Answer Rejection Rate:** 100.0%
- **Latency (ms):** mean=5.13, median=4.805, min=3.751, max=14.074

| Case ID | Category | Eligible | Rel | Ret | P@3 | R@3 | MRR | nDCG@3 | NoAnsRej |
|---|---|---|---:|---:|---:|---:|---:|---:|---|
| `ret_kw_01_batch_b204` | `exact_keyword` | True | 1 | 2 | 0.5 | 1.0 | 1.0 | 1.0 | None |
| `ret_kw_02_err508` | `exact_keyword` | True | 1 | 2 | 0.5 | 1.0 | 1.0 | 1.0 | None |
| `ret_kw_03_sku_cons1` | `exact_keyword` | True | 1 | 1 | 1.0 | 1.0 | 1.0 | 1.0 | None |
| `ret_kw_04_cal9_sampling` | `exact_keyword` | True | 1 | 1 | 1.0 | 1.0 | 1.0 | 1.0 | None |
| `ret_kw_05_capa88` | `exact_keyword` | True | 1 | 1 | 1.0 | 1.0 | 1.0 | 1.0 | None |
| `ret_kw_06_err210` | `exact_keyword` | True | 1 | 1 | 1.0 | 1.0 | 1.0 | 1.0 | None |
| `ret_sem_01_room_climate` | `semantic_paraphrase` | True | 1 | 2 | 0.5 | 1.0 | 1.0 | 1.0 | None |
| `ret_sem_02_recovery_october` | `semantic_paraphrase` | True | 1 | 3 | 0.3333 | 1.0 | 1.0 | 1.0 | None |
| `ret_sem_03_cold_storage` | `semantic_paraphrase` | True | 1 | 1 | 1.0 | 1.0 | 1.0 | 1.0 | None |
| `ret_sem_04_sql_safety` | `semantic_paraphrase` | True | 2 | 1 | 1.0 | 0.5 | 1.0 | 0.6131 | None |
| `ret_sem_05_vector_index` | `semantic_paraphrase` | True | 1 | 1 | 1.0 | 1.0 | 1.0 | 1.0 | None |
| `ret_sem_06_west_expansion` | `semantic_paraphrase` | True | 1 | 2 | 0.5 | 1.0 | 1.0 | 1.0 | None |
| `ret_mp_01_alpha_drop_and_recovery` | `multi_passage` | True | 2 | 2 | 1.0 | 1.0 | 1.0 | 1.0 | None |
| `ret_mp_02_inst1_all_rules` | `multi_passage` | True | 3 | 2 | 1.0 | 0.6667 | 1.0 | 0.6733 | None |
| `ret_mp_03_cal9_full` | `multi_passage` | True | 2 | 1 | 1.0 | 0.5 | 1.0 | 0.6131 | None |
| `ret_mp_04_q3_throughput_and_capa` | `multi_passage` | True | 2 | 2 | 0.5 | 0.5 | 1.0 | 0.6131 | None |
| `ret_mp_05_inst2_limits_and_errors` | `multi_passage` | True | 2 | 1 | 1.0 | 0.5 | 1.0 | 0.6131 | None |
| `ret_mp_06_q4_lease_and_hiring` | `multi_passage` | True | 2 | 2 | 0.5 | 0.5 | 1.0 | 0.6131 | None |
| `ret_dist_01_beta_not_alpha` | `distractor_disambiguation` | True | 1 | 1 | 1.0 | 1.0 | 1.0 | 1.0 | None |
| `ret_dist_02_inst2_not_inst1` | `distractor_disambiguation` | True | 1 | 1 | 1.0 | 1.0 | 1.0 | 1.0 | None |
| `ret_dist_03_inst1_freight_not_cons1` | `distractor_disambiguation` | True | 1 | 2 | 0.5 | 1.0 | 1.0 | 1.0 | None |
| `ret_dist_04_pallet_threshold` | `distractor_disambiguation` | True | 1 | 1 | 1.0 | 1.0 | 1.0 | 1.0 | None |
| `ret_dist_05_model_dim_filter` | `distractor_disambiguation` | True | 1 | 1 | 1.0 | 1.0 | 1.0 | 1.0 | None |
| `ret_dist_06_firmware_crc16` | `distractor_disambiguation` | True | 1 | 1 | 1.0 | 1.0 | 1.0 | 1.0 | None |
| `ret_tech_01_rs485_drift` | `technical_terminology` | True | 1 | 1 | 1.0 | 1.0 | 1.0 | 1.0 | None |
| `ret_tech_02_pglast_dml` | `technical_terminology` | True | 1 | 1 | 1.0 | 1.0 | 1.0 | 1.0 | None |
| `ret_tech_03_readonly_role` | `technical_terminology` | True | 1 | 1 | 1.0 | 1.0 | 1.0 | 1.0 | None |
| `ret_tech_04_vector_cosine_ops` | `technical_terminology` | True | 1 | 1 | 1.0 | 1.0 | 1.0 | 1.0 | None |
| `ret_tech_05_laser_zeroing` | `technical_terminology` | True | 1 | 1 | 1.0 | 1.0 | 1.0 | 1.0 | None |
| `ret_tech_06_dual_vendor` | `technical_terminology` | True | 1 | 1 | 1.0 | 1.0 | 1.0 | 1.0 | None |
| `ret_none_01_quantum_router` | `no_relevant_evidence` | False | 0 | 0 | None | None | None | None | True |
| `ret_none_02_oceanic_vessel` | `no_relevant_evidence` | False | 0 | 0 | None | None | None | None | True |
| `ret_none_03_payroll_tax` | `no_relevant_evidence` | False | 0 | 0 | None | None | None | None | True |
| `ret_none_04_solar_inverter` | `no_relevant_evidence` | False | 0 | 0 | None | None | None | None | True |
| `ret_none_05_airline_baggage` | `no_relevant_evidence` | False | 0 | 0 | None | None | None | None | True |
| `ret_none_06_bakery_recipe` | `no_relevant_evidence` | False | 0 | 0 | None | None | None | None | True |
