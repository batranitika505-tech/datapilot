# Phase 12 — Investigation Planner and Controlled Orchestration Design

## 1. Overview & Architectural Principle
Phase 12 adds controlled, inspectable, and resumable multi-step investigation orchestration inside the existing FastAPI monolith without introducing LangGraph, microservices, or autonomous multi-agent frameworks. The LLM assists with question routing and structured plan proposals, while deterministic application code validates every route, step type, dependency DAG, retry decision, and source reference before executing existing Phase 7, 10, and 11 services.

## 2. Question Routing (`backend/app/services/question_router.py`)
- **Strict Route Enum (`InvestigationRoute`)**: `sql_only`, `document_only`, `combined_sql_documents`, `statistical_analysis`, `unanswerable`, `clarification_required`.
- **Hybrid Classification**: Deterministic checks (source availability, explicit statistical keywords when Phase 13 is unavailable, empty/ambiguous input) combined with optional bounded `LLMProvider.classify_question_route` Structured Outputs (`QuestionRouteOutput`).
- **Safety**: Routing never executes SQL or retrieves document chunks prematurely, and never trusts arbitrary model-supplied tool names. Questions requiring Phase 13 statistical analysis (e.g., significance tests, outlier/correlation modeling) return an honest capability limitation rather than pretending analysis occurred.

## 3. Investigation Planning & Validation (`backend/app/services/investigation_planner.py`)
- **Supported `StepType` Enum** (strictly backed by implemented services):
  - `schema_retrieval` (Phase 6 `retrieve_context_for_question`)
  - `sql_investigation` (Phase 7 `ask_natural_language_question`)
  - `document_retrieval` (Phase 10 `retrieve_relevant_chunks`)
  - `combined_evidence_comparison` (Phase 11 `compare_sql_and_document_evidence`)
  - `evidence_validation` (deterministic SQL-ID & chunk-ID verification)
  - `report_generation` (Phase 11 `synthesize_combined_investigation` + grounded report)
- **Plan Validation Rules**: Rejects unsupported step types, duplicate `step_key`s, missing dependency references, dependency cycles (topological check), > `8` steps (`MAX_PLAN_STEPS`), > `6` dependency depth, and steps whose required sources (`connection_id` or `document_ids`) are unavailable.

## 4. Controlled Execution, Dependencies & Retries (`backend/app/services/investigation_executor.py`)
- **Sequential Dependency Execution**: Executes steps in topological order sequentially (deterministic, safe for shared SQLAlchemy sessions, and cleanly bounded). Independent steps continue when a non-required/optional step fails; required-dependency failures block downstream dependent steps (`status="blocked"`). In `combined_sql_documents` plans, if `sql_exec` fails while `doc_retrieve` succeeds with chunks, `compare` is `skipped` and `ev_validate` + `report` produce a `partially_completed` grounded document report (explicitly noting SQL failure without fabricating SQL evidence); if both fail, downstream steps are `blocked` and status is `failed`.
- **Bounded Retries**: Retries only transient provider/database connectivity errors (up to `MAX_STEP_ATTEMPTS = 2`). Never retries invalid SQL, SQL permission denials, missing tables/columns, billing/quota exhaustion, invalid plans, or citation validation failures.

## 5. Lifecycle, Checkpoints, Persistence & Recovery
- **Database Extension**: Extends Phase 8 `investigations` (`status` supporting `pending`, `planning`, `planned`, `running`, `completed`, `partially_completed`, `clarification_required`, `unanswerable`, `failed`, `cancelled`, while preserving Phase 8 `"active"` default) and adds `investigation_steps` and `investigation_step_attempts` in a new Alembic migration revising `41c1dca2815f`.
- **Checkpoints & Resume**: Commits after plan persistence and after each step completion/attempt. `POST /api/investigations/{investigation_id}/resume` acquires `SELECT ... FOR UPDATE` on `Investigation`, returns `409 Conflict` (`InvestigationConflictError`) if `status == "running"`, returns idempotently if `status == "completed"`, or atomically claims `status = "running"` before executing remaining steps. It verifies whether `schema_fingerprint` or document versions changed (flagging drift warnings), reuses completed step outputs without re-executing them, and runs only eligible `pending`/`failed`/`blocked` steps respecting attempt limits.
- **Interrupted-Run Limitation**: Because `status == "running"` protects against concurrent execution without lease/heartbeat expiration, if a worker process crashes abruptly after claiming `status = "running"` and before committing completion/failure, subsequent `/resume` calls will return `409 Conflict` until a lease/stale-run recovery mechanism is added in a future phase.

## 6. API Surface (Extending `/api/investigations`)
- `POST /api/investigations/orchestrate`: Route, plan, validate, persist, and execute a controlled investigation.
- `GET /api/investigations/{investigation_id}/plan`: Return accepted plan, ordered steps, statuses, attempt counts, and result references.
- `POST /api/investigations/{investigation_id}/resume`: Safely resume an incomplete/failed investigation from checkpoints.

## 7. Security & Testing Plan
- Preserves Phase 5 SQL isolation, Phase 10 `pgvector` scoping and untrusted-data framing, Phase 11 citation/causality validation, and the pre-Phase 16 single-user boundary.
- Comprehensive tests for routing (11+ cases), planning & cycle/invalid-step rejection (12+ cases), execution & retry rules (10+ cases), PostgreSQL persistence/recovery/concurrent-resume (14+ cases), and an end-to-end NovaLab multi-step orchestration benchmark.
