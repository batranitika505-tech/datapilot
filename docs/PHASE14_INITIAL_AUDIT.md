# Phase 14 — Initial Evidence & Verification Repository Audit

## A. Existing Relevant Functionality
- **SQL & Provenance (Phases 5, 7, 8):** `QueryExecution` (`public.query_executions`) stores `sql_text`, `status`, `columns`, `rows`, `row_count`, `truncated`, `schema_fingerprint`, `connection_id`, `investigation_id`, and `created_at`. `NaturalLanguageQuery` (`public.natural_language_queries`) links questions to `query_execution_id`.
- **Visualizations (Phase 9):** `chart_selection.py` builds deterministic `VisualizationResponse` (`chart_type`, `x_column`, `y_columns`, `data`, `source_query_execution_id`) directly from returned SQL rows.
- **Documents & RAG (Phase 10):** `Document` (`public.documents`), `DocumentChunk` (`public.document_chunks`), `retrieve_relevant_chunks`, and `rag_service.py` preserve `document_id`, `version`, `chunk_id`, `page_start`/`page_end`, and validate cited `chunk_id`s against retrieved chunks.
- **Combined Investigation (Phase 11):** `CombinedInvestigation` (`public.combined_investigations`), `evidence_comparison.py`, and `combined_investigation.py` compare SQL vs. document evidence deterministically and strip fabricated `query_execution_id` / `chunk_id` references.
- **Orchestration & Statistical Analysis (Phases 12–13):** `Investigation`, `InvestigationStep`, `InvestigationStepAttempt`, and `AnalysisRun` (`public.analysis_runs`) persist step provenance, tool parameters, sample sizes, missing-value policies, and bounded numerical outputs.

## B. Existing Models and Relationships
- `Investigation` (`id`, `connection_id`, `route`, `schema_fingerprint`, `document_versions_json`, `report_payload_json`).
- `QueryExecution` (`investigation_id` `SET NULL`, `connection_id` `SET NULL`), `AnalysisRun` (`investigation_id` `SET NULL`, `query_execution_id` `SET NULL`, `connection_id` `SET NULL`), `CombinedInvestigation` (`investigation_id` `SET NULL`, `query_execution_id` `SET NULL`), `DocumentChunk` (`document_id` `CASCADE`).

## C–G. Existing Provenance & Validation Capabilities
- **Evidence Provenance & Citations:** Phase 10/11/12 validate `cited_chunk_ids` against retrieved chunks and `cited_query_execution_ids` against executed SQL IDs, and force `causation_established=False` for observational overlap.
- **SQL / Statistical / Visualization Provenance:** `QueryExecution` stores exact rows/columns/fingerprint; `AnalysisRun` stores exact `tool_name`, `method`, `parameters_json`, `sample_size`, `result_json`; `VisualizationResponse` carries `source_query_execution_id`.
- **Gap:** No persistent `Finding` / `EvidenceRecord` / `FindingEvidence` / `VerificationRun` graph exists to verify individual claims, numerical calculations, chart-to-SQL consistency, statistical-claim accuracy, claim decomposition, or cross-source contradictions independently.

## H. Missing Functionality
1. Persistent `Finding`, `EvidenceRecord`, `FindingEvidence`, and `VerificationRun` models + Alembic migration.
2. Deterministic verification engine (`evidence_verification.py`) checking SQL executions, numerical claims (exact, tolerance, percentage change, zero-denominator/missing-baseline checks), Phase 9 chart values/axes, document chunk provenance/versions, and `AnalysisRun` methods/sample-sizes/values.
3. Claim decomposition & semantic verification (`claim_verification.py`) separating observations from explanations, flagging causal wording (`caused`, `led to`, `because of`, etc.) on observational data, detecting cross-source contradictions, and representing explicit uncertainty statuses (`supported`, `partially_supported`, `unsupported`, `contradicted`, `unverifiable`, `not_applicable`) with structured issue codes.
4. Verification APIs (`/api/investigations/{id}/verify`, `/verification`, `/api/findings/{id}`, `/evidence`, `/verification`) and Phase 12 executor integration.

## I–J. Reuse & Architectural Risks
- **Reuse:** `QueryExecution`, `DocumentChunk`, `AnalysisRun`, `VisualizationResponse`, `Investigation`, `compare_sql_and_document_evidence`, and `OpenAIProvider`.
- **Risks:** Avoiding duplicate raw dataset copies in evidence records; preventing cross-investigation evidence leakage; ensuring semantic LLM verification cannot override deterministic failures or fabricate IDs; maintaining Phase 12 idempotent resume & concurrency protection.

## K–L. Proposed Design & Test Gaps
- **Design:** Add `findings`, `evidence_records`, `finding_evidence`, and `verification_runs` tables (Alembic migration revising `4e2cc39ce92c`), deterministic `evidence_verification.py`, `claim_verification.py` (with `LLMProvider.verify_claim_semantics`), `/api/investigations/{id}/verify` + `/api/findings/{id}` endpoints, and Phase 12 integration.
- **Test Gaps:** Storage/FK/cross-investigation tests, SQL/numeric/chart/doc/statistical deterministic verification tests, claim decomposition & causal/contradiction tests, security/prompt-injection tests, and orchestration/resume verification tests.
