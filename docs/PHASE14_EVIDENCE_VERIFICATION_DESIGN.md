# DataPilot AI — Phase 14 Design: Evidence and Verification Engine

**Status:** Implemented & Tested (Mocked LLM + PostgreSQL 18.4 / `pgvector` v0.8.1; Live OpenAI Pending Billing)
**Alembic Revision:** `bdc913b09f65` (head, downgrades cleanly to `4e2cc39ce92c`)
**ADR:** `ADR-020` in `DECISIONS.md`

---

## 1. Purpose & Design Principles

Phase 14 turns DataPilot AI from an investigation executor into a **verifiable evidence system**:

- Every investigation finding can be decomposed into atomic claims and checked against actual database results (`QueryExecution`), visualization payloads, retrieved `DocumentChunk` records, and Phase 13 `AnalysisRun` outputs.
- **Deterministic checks always govern final status:** the LLM (`verify_claim_semantics`) is strictly advisory and can never override a deterministic failure (`sql_failed`, `zero_row_claim_unsupported`, `numeric_mismatch`, `statistical_mismatch`, `visualization_mismatch`, `invalid_chunk_citation`, `out_of_scope_evidence`).
- **Investigation isolation:** evidence records and citations are scoped strictly to the target `investigation_id`. Out-of-scope `QueryExecution`, `AnalysisRun`, or `DocumentChunk` references are flagged as `out_of_scope_evidence` and downgraded to `unsupported`.
- **Single-user / local-dev boundary:** multi-user ownership and RBAC remain deferred to Phase 16.

---

## 2. Database Schema (`bdc913b09f65`)

Created in `backend/app/models/evidence_verification.py`:

1. **`findings` (`Finding`)**
   - Linked to `investigations.id` (`ON DELETE CASCADE`) and optionally `combined_investigations.id` (`ON DELETE SET NULL`).
   - Stores `finding_type`, `statement`, `confidence`, `verification_status`, `support_summary`, `issues_json`, `decomposed_claims_json`.
2. **`evidence_records` (`EvidenceRecord`)**
   - Normalized evidence items scoped to `investigation_id` (`ON DELETE CASCADE`) with optional nullable FKs (`ON DELETE SET NULL`) to `query_executions.id`, `analysis_runs.id`, `documents.id`, and `document_chunks.id`.
   - Stores `evidence_type` (`sql_query`, `sql_result`, `visualization`, `document_chunk`, `statistical_analysis`), `source_reference`, `excerpt`, and `metadata_json`.
3. **`finding_evidence` (`FindingEvidence`)**
   - Many-to-many link between `findings.id` (`ON DELETE CASCADE`) and `evidence_records.id` (`ON DELETE CASCADE`) with `role` (`primary`, `supporting`, `contradicting`) and `unique(finding_id, evidence_id)`.
4. **`verification_runs` (`VerificationRun`)**
   - Persists overall `status` (`verified`, `partially_verified`, `unsupported`, `contradicted`, `failed`), `checks_performed_json`, `issues_json`, `summary`, `llm_used`, and `model_name`.

---

## 3. Deterministic Verification (`backend/app/services/evidence_verification.py`)

- `verify_sql_execution(execution)`: checks `status == "completed"`, non-empty rows for substantive claims (`zero_row_claim_unsupported` when `row_count == 0` unless explicitly stating zero/no records), and `truncated` disclosure (`truncated_result_warning`).
- `verify_numeric_claim(claim_text, claimed_values, actual_rows, actual_columns, tolerance=0.01)`: extracts numbers/percentages/currencies from claim text or explicit assertions and checks exact/relative tolerance against actual SQL result cells (`numeric_mismatch`).
- `verify_visualization_evidence(visualization, execution)`: verifies `source_query_execution_id` matches `execution.id` and chart series/values match actual SQL rows (`visualization_mismatch`).
- `verify_document_citation(chunk_id, excerpt, allowed_chunks_by_id, quoted_text)`: ensures `chunk_id` exists in the investigation's retrieved `DocumentChunk` scope (`invalid_chunk_citation` / `out_of_scope_evidence`) and checks substring/quote alignment.
- `verify_statistical_evidence(analysis_run, claim_text, claimed_metrics)`: ensures `analysis_run.status == "completed"`, rejects causality claims (`"caused by"`, `"proves that"`, `"drives"`) from observational correlation/regression unless supported, and verifies numerical metrics (`correlation`, `p_value`, `r_squared`, `mean`, etc.) within tolerance (`statistical_mismatch`).

---

## 4. Claim Decomposition, Semantic Advisory Check & APIs

- **Claim Decomposition (`backend/app/services/claim_verification.py`)**: `decompose_finding_into_claims()` deterministically splits statements into atomic claims tagged by type (`numeric`, `causal`, `trend`, `comparison`, `document`, `general`) with extracted numbers.
- **Advisory LLM Semantics (`backend/app/llm/openai_provider.py`, `backend/app/llm/prompts/claim_verification.py`)**: optional `LLMProvider.verify_claim_semantics()` returning `ClaimSemanticOutput` (`verdict`, `confidence`, `issues`, `reasoning`). If `verify_claim_semantics` raises `LLMProviderError` or `include_llm_semantic_check=False`, deterministic verification still completes cleanly with `llm_used=False`.
- **API Endpoints**:
  - `POST /api/investigations/{investigation_id}/verify`
  - `GET /api/investigations/{investigation_id}/verification`
  - `GET /api/findings/{finding_id}`
  - `GET /api/findings/{finding_id}/evidence`
  - `GET /api/findings/{finding_id}/verification`

---

## 5. Remaining Limitations & Deferred Work

1. **Automatic Phase 12-to-14 Orchestration Integration (Remaining Work):** Phase 14's `verify_investigation_findings` workflow is available through its dedicated verification API (`/api/investigations/{id}/verify` and `/api/findings/*`). Phase 12's `investigation_executor.py` does not yet automatically invoke Phase 14 verification; its `EVIDENCE_VALIDATION` step continues to perform lightweight evidence-ID-set validation.
2. **Live OpenAI Semantic Verification (Unverified):** Mocked semantic-verification tests, hallucinated-ID filtering, and `LLMProviderError` fallback handling passed. Actual live OpenAI execution of `verify_claim_semantics` remains unverified due to API billing exhaustion.
3. **Multi-User Isolation & RBAC (Deferred):** Ownership and RBAC enforcement remain deferred to Phase 16.
