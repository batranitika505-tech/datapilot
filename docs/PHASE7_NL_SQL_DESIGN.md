# Phase 7 — Natural Language to SQL Design

## 1. Objective & Pipeline

Phase 7 enables users to ask natural-language analytical questions (`POST /api/nl-sql/ask`) and receive answers grounded in real PostgreSQL query results, using Phase 6 semantic context and Phase 5 read-only SQL execution.

```text
User Question
  -> Pydantic Request Validation
  -> Question Understanding (OpenAI Structured Output + Deterministic Relative Date Resolution)
  -> Phase 6 Context Retrieval (bounded tables, columns, join paths, metrics, terms, rules, ambiguities)
  -> Context & Ambiguity Assessment (clarification_required / unanswerable short-circuit)
  -> OpenAI SQL Generation (Structured Output: PostgreSQL SQL with $1, $2 placeholders + parameters)
  -> Generated SQL Reference Validation (pglast AST table/column/schema/join checks)
  -> Phase 5 AST Security & Parameter Validation (validate_read_only_sql + ParamRef bounds)
  -> Phase 5 Restricted Read-Only Execution (psycopg ServerCursor + %s protocol binding)
  -> Bounded Correction Loop (up to NL_SQL_MAX_CORRECTION_ATTEMPTS on recoverable SQL errors)
  -> Result-Grounded Explanation (OpenAI Structured Output using only returned rows/metadata)
  -> Persisted NaturalLanguageQuery + Structured API Response
```

---

## 2. LLM Provider Abstraction & OpenAI Integration

- **Adapter:** `backend/app/llm/base.py` defines `LLMProvider` (`interpret_question`, `generate_sql`, `explain_results`).
- **OpenAI Implementation:** `backend/app/llm/openai_provider.py` uses `openai==3.76.1` (`OpenAI.responses.parse` with Pydantic `text_format` Structured Outputs).
- **Resilience & Usage:** Configurable `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_TIMEOUT_SECONDS`, `OPENAI_MAX_RETRIES`, `OPENAI_MAX_OUTPUT_TOKENS`; handles refusals, incomplete responses, timeouts, rate limits, auth failures, and network errors; extracts `input_tokens`, `output_tokens`, `total_tokens`, and `latency_ms` without inventing missing counts.

---

## 3. Deterministic Date Resolution & Ambiguity Handling

- Relative date expressions (e.g., `"last month"`, `"this month"`, `"last quarter"`, `"last 7 days"`) are resolved deterministically in application code using an injectable UTC clock (`now_fn`) into half-open intervals `[start_date, end_date)`.
- Ambiguous metrics/tables (e.g., duplicate table names across schemas from Phase 6 `ambiguities`, or undefined metrics) return `status="clarification_required"` with `clarification_question`.
- Missing tables/columns or unsupported questions return `status="unanswerable"` without inventing identifiers.

---

## 4. Parameterized SQL Execution (Phase 5 Extension)

- Generated SQL uses PostgreSQL `$1, $2, ...` positional placeholders paired with a bounded `parameters` list (`int | float | bool | str | None`, max 50 params, max 16 KB JSON).
- `validate_read_only_sql()` validates the AST via `pglast` (`ParamRef` nodes), verifying `1 <= number <= len(parameters)`.
- `query_execution.py` converts only verified `ParamRef` AST byte offsets to `%s` and binds `exec_params` via `psycopg.ServerCursor.execute(exec_sql, exec_params)`, preserving manual parameterless SQL execution compatibility.

---

## 5. Persistence & Security

- **ORM Model:** `NaturalLanguageQuery` (`natural_language_queries` table) tracks question, interpretation, provider/model, token usage, latency, `status` (`completed` | `clarification_required` | `unanswerable` | `failed`), generated SQL, safe parameter metadata, `query_execution_id` FK (`SET NULL`), correction attempts, schema fingerprint, and explanation.
- **Prompt Injection Defense:** Database comments, table/column names, and semantic descriptions are wrapped in explicit `<untrusted_database_context>` delimiters and treated strictly as data; security is enforced independently by `pglast` AST validation, schema reference validation, and PostgreSQL read-only roles.
