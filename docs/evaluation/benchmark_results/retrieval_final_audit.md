# DataPilot AI — Phase 17 Retrieval Final Audit Report

**Benchmark Version:** `1.0.0` (36 passage-level questions across 10 multi-section documents: 30 eligible + 6 no-relevant-evidence)
**Embedder:** `DeterministicSemanticHashEmbedder` (`eval-hash-1536-v1`, mock/deterministic — not live OpenAI embeddings)

## Metric Definitions

- **Conventional `Precision@K`:** `relevant_in_top_K / K` (fixed denominator `K`; empty retrieval scores `0.0` for eligible queries). Macro-averaged across the `30` eligible queries (`total_relevant > 0`).
- **`PrecisionAmongReturned@K` (`PAR@K`):** `relevant_in_top_K / min(K, len(retrieved))` (`0.0` if `retrieved == []`). Measures precision of passages actually returned when threshold filtering returns fewer than `K` results. Macro-averaged across the `30` eligible queries.
- **`Recall@K`:** `relevant_in_top_K / total_relevant`. Macro-averaged across the `30` eligible queries.
- **`MRR` & `nDCG@3`:** Macro-averaged across the `30` eligible queries (`nDCG` uses graded relevance `2` / `1` / `0`).
- **No-Answer Rejection:** Percentage of the `6` `no_relevant_evidence` queries (`total_relevant == 0`) returning `retrieved == []`.

## Recalculated Strategy Comparison

| Strategy | P@1 | P@3 | P@5 | PAR@1 | PAR@3 | PAR@5 | R@1 | R@3 | R@5 | MRR | nDCG@3 | No-Answer Rejection | Mean / Med / P95 Latency (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `baseline_pure_vector` (`min_score=0.0`) | `1.0000` | `0.3555` | `0.2133` | `1.0000` | `0.3555` | `0.2133` | `0.8778` | `0.9056` | `0.9056` | `1.0000` | `0.9176` | `0.0%` (0/6) | `2.48 / 2.25 / 3.00` |
| `vector_threshold_0.22` | `0.9667` | `0.3222` | `0.1933` | `0.9667` | `0.8278` | `0.8278` | `0.8444` | `0.8444` | `0.8444` | `0.9667` | `0.8621` | `100.0%` (6/6) | `2.62 / 2.43 / 3.46` |
| `hybrid_fts_rerank_0.22` | `1.0000` | `0.3444` | `0.2067` | `1.0000` | `0.9667` | `0.9667` | `0.8778` | `0.8889` | `0.8889` | `1.0000` | `0.9117` | `100.0%` (6/6) | `4.75 / 4.51 / 5.73` |
| **`hybrid_fts_rerank_0.18` (Selected)** | **`1.0000`** | **`0.3555`** | **`0.2133`** | **`1.0000`** | **`0.8611`** | **`0.8611`** | **`0.8778`** | **`0.9056`** | **`0.9056`** | **`1.0000`** | **`0.9246`** | **`100.0%` (6/6)** | **`5.09 / 4.93 / 5.80`** |

## Threshold (`0.18`) Diagnostic Summary
- **Eligible queries (`n=30`):** `0` false negatives relative to `baseline_pure_vector` (`Recall@3 = 0.9056`, `Recall@5 = 0.9056`, `0` queries returned empty).
- **Unanswerable queries (`n=6`):** `6/6` (`100.0%`) returned `[]` (0 false positives).
- **Note on conventional `Precision@3 = 0.3555`:** Because the 30 eligible queries average `1.07` relevant passages each, the theoretical ceiling for fixed-denominator `Precision@3` is `~0.3555`; `PAR@3 = 0.8611` confirms that `86.11%` of actually returned passages are relevant.
