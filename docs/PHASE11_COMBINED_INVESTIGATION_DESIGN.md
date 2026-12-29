# Phase 11 — Combined Database + Document Investigation Design

## 1. Overview & Architecture Principles
Phase 11 combines DataPilot AI's structured SQL investigation pipeline (Phases 5–9) with its unstructured document RAG pipeline (Phase 10) inside the existing FastAPI monolith. It enables answering multi-source questions (e.g., *"Why did the average experiment score decrease in September, and do the research notes explain the change?"*) using actual executed SQL results, actual retrieved document passages, deterministic evidence comparisons, and grounded synthesis—without introducing microservices, LangChain/LangGraph, or Phase 12 orchestration prematurely.

## 2. Service Boundaries
- **`backend/app/services/combined_investigation.py`**: Coordinates Phase 7 NL-to-SQL (`ask_natural_language_sql`), Phase 10 `pgvector` retrieval (`retrieve_relevant_chunks`), deterministic comparison (`evidence_comparison.py`), bounded LLM synthesis (`LLMProvider.synthesize_combined_investigation`), citation/SQL-reference validation, and persistence.
- **`backend/app/services/evidence_comparison.py`**: Performs deterministic temporal, group/category, and contradiction checks on retrieved SQL results and document passages before any LLM synthesis.
- **Reused Services**: `nl_sql.py` (Phase 7), `query_execution.py` & `sql_validation.py` (Phase 5), `context_retrieval.py` (Phase 6), `chart_selection.py` (Phase 9), `document_retrieval.py` (Phase 10), and `investigation.py` (Phase 8).

## 3. Common Evidence Data Structures
Every evidence item is represented in a typed `EvidenceItem` (`backend/app/schemas/combined_investigation.py`) rather than flattened into an unstructured string:
- `evidence_id: str` (e.g., `sql:<query_execution_id>`, `doc:<chunk_id>`, `viz:<query_execution_id>`)
- `source_type: Literal["sql_result", "document_passage", "visualization"]`
- `source_id: UUID` (`query_execution_id` or `document_id`)
- `source_version: int | None` (`document_version` for documents; `None` for SQL)
- `source_reference: str` (table/schema/fingerprint or `filename#chunk_index (p. X)`)
- `retrieved_at: datetime`
- `metadata: dict[str, Any]`
- `content: dict[str, Any]` (bounded SQL rows/columns or retrieved passage text)
- `limitations: list[str]`

## 4. SQL & RAG Integration
- **SQL Evidence**: When `connection_id` is provided, `combined_investigation.py` invokes `ask_natural_language_sql` (`NLSQLAskRequest`). It never generates or executes SQL outside the Phase 5/7 `pglast` AST + schema-aware validation + restricted read-only execution path, and preserves `query_execution_id`, `nl_query_id`, `generated_sql`, `columns`, `rows`, `row_count`, `truncated`, `schema_fingerprint`, and Phase 9 `visualization`.
- **Document Evidence**: When `document_ids` is non-empty (or when `document_ids=None` and `include_documents=True`), `combined_investigation.py` invokes `retrieve_relevant_chunks` against `status="ready"` documents matching `OPENAI_EMBEDDING_MODEL` and `1536` dimensions. An explicit empty list `document_ids=[]` yields zero chunks and never widens to all documents; `connection_id=None` skips SQL and never queries arbitrary connections.

## 5. Deterministic Evidence Comparison (`evidence_comparison.py`)
Before LLM synthesis, deterministic checks compute:
1. **Temporal Comparison**: Extracts date/month/year markers from SQL result columns/rows and document passages; classifies alignment (`overlapping`, `document_precedes_sql`, `document_follows_sql`, `disjoint`, `unknown`).
2. **Group & Category Comparison**: Matches categorical values in SQL results against document text (`exact_match`, `partial_or_ambiguous`, `unmatched`).
3. **Agreement & Contradiction Detection**: Flags missing/empty SQL vs document evidence, numerical/textual mismatches, and temporal/group misalignments without silently choosing one side.
4. **Observation vs. Hypothesis Enforcement**: Separates verified numerical observations (`sql_result`), documented statements (`document_passage`), possible explanations, and unsupported causal claims.

## 6. Grounded Reporting & Validation
`LLMProvider.synthesize_combined_investigation` receives a bounded structured JSON payload inside `<untrusted_evidence>` delimiters and returns `CombinedSynthesisOutput` (summary, agreements, contradictions, possible_explanations, unsupported_hypotheses, cited_query_execution_ids, cited_chunk_ids, uncertainty, limitations). Application code deterministically strips any `cited_query_execution_id` not equal to the actual executed `query_execution_id` and any `cited_chunk_id` not present in the retrieved chunks, recording a limitation when unverified references are excluded.

## 7. Persistence & API Design
- **Persistence**: Reuses Phase 8 `investigations` (`Investigation`). Adds `combined_investigations` via a new Alembic migration revising `0a273f03d535`, with `ON DELETE SET NULL` foreign keys to `investigations.id`, `database_connections.id`, `query_executions.id`, and `natural_language_queries.id`. Stores `question`, `status`, `sql_status`, `document_status`, `document_scope_json`, `evidence_references_json`, `comparison_json`, `report_json`, `limitations_json`, `error_category`, and `error_message` without duplicating full SQL result sets or raw document files.
- **API Endpoints** (under `/api/investigations` in `backend/app/api/investigations.py`):
  - `POST /api/investigations/combined` — Execute and persist a combined investigation (creating or attaching to an `Investigation` record).
  - `GET /api/investigations/combined/{combined_id}` — Retrieve a persisted combined investigation report, evidence references, and comparison details.

## 8. Failure Handling & Security
- **Independent Source Statuses**: Reports `sql_status` and `document_status` independently alongside overall `status` (`completed`, `partial`, `clarification_required`, `unanswerable`, `failed`). If one source succeeds and the other fails or has no evidence, verified findings from the succeeding source are returned with `status="partial"` and explicit limitations.
- **Security**: Preserves Phase 5 read-only SQL isolation, Phase 10 `pgvector` scoping and untrusted-document delimiters, application-side citation/SQL-ID validation, secret-free persistence, and the pre-Phase 16 single-user boundary.

## 9. Testing Plan
- Unit tests for `evidence_comparison.py` (temporal ordering, group matching, contradiction flags) and invalid citation/SQL-ID filtering.
- PostgreSQL + `pgvector` integration tests and a 20-case NovaLab combined benchmark covering all 20 scenarios in Part 5 (both sources present, partial failures, conflicts, before/after timing, fabricated IDs/pages, unsupported causal claims, prompt injection, and strict scope isolation).
