from dataclasses import asdict
from datetime import datetime
import json
import logging
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.config import settings
from app.llm import (
    LLMProvider,
    LLMProviderError,
    LLMUsage,
    GeminiProvider,
    QuestionInterpretationOutput,
)
from app.models.investigation import Investigation
from app.models.natural_language_query import NaturalLanguageQuery
from app.schemas.context import ContextRetrieveRequest, ContextRetrieveResponse
from app.schemas.nl_sql import (
    NLSQLAskRequest,
    NLSQLAskResponse,
    NLSQLContextSummary,
    NLSQLInterpretationSummary,
    NLSQLTokenUsage,
)
from app.schemas.query import QueryColumnMetadata
from app.services.chart_selection import build_visualization
from app.services.connection import get_connection
from app.services.context_retrieval import retrieve_context_for_question
from app.services.generated_sql_validation import (
    GeneratedSQLValidationError,
    validate_generated_sql_against_schema,
)
from app.services.query_execution import (
    QueryConfigurationError,
    QueryExecutionError,
    QueryPermissionError,
    QueryTimeoutError,
    execute_query,
)
from app.services.question_understanding import (
    ResolvedDateRange,
    interpret_user_question,
)
from app.services.sql_validation import SQLValidationError

logger = logging.getLogger(__name__)

_NON_RETRYABLE_SQL_CATEGORIES = frozenset(
    {
        "blocked_function",
        "unsupported_sql",
        "multiple_statements",
        "sql_too_long",
        "empty_sql",
    }
)


class NLSQLServiceError(Exception):
    """Base exception for NL-to-SQL service errors."""

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
        self.message = message


class NLSQLValidationError(NLSQLServiceError):
    """Raised on invalid NL-to-SQL request inputs."""


class NLSQLConfigurationError(NLSQLServiceError):
    """Raised when the LLM provider or execution environment is misconfigured."""


def get_llm_provider() -> LLMProvider:
    """Return the configured LLM provider instance."""
    return GeminiProvider()


class _UsageAccumulator:
    def __init__(self) -> None:
        self.provider: str | None = None
        self.model: str | None = None
        self.input_tokens = 0
        self.output_tokens = 0
        self.total_tokens = 0
        self.latency_ms = 0

    def add(self, usage: LLMUsage | None) -> None:
        if usage is None:
            return
        self.provider = usage.provider or self.provider
        self.model = usage.model or self.model
        self.input_tokens += usage.input_tokens or 0
        self.output_tokens += usage.output_tokens or 0
        self.total_tokens += usage.total_tokens or 0
        self.latency_ms += usage.latency_ms or 0

    def to_schema(self) -> NLSQLTokenUsage:
        return NLSQLTokenUsage(
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            total_tokens=self.total_tokens,
            latency_ms=self.latency_ms,
        )

    def to_dict(self) -> dict[str, int]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "latency_ms": self.latency_ms,
        }


def _build_compact_context_summary_text(
    ctx: ContextRetrieveResponse,
    *,
    has_document_scope: bool = False,
) -> str:
    table_names = [t.full_name for t in ctx.tables[:15]]
    table_columns = {
        t.full_name: [c.column_name for c in t.columns[:25]]
        for t in ctx.tables[:15]
    }
    metric_names = [m.name for m in ctx.metrics[:10]]
    term_names = [t.term for t in ctx.terms[:10]]
    ambig_msgs = [a.message for a in ctx.ambiguities[:5]]
    payload: dict[str, Any] = {
        "schemas": ctx.relevant_schemas,
        "tables": table_names,
        "table_columns": table_columns,
        "metrics": metric_names,
        "terms": term_names,
        "ambiguities": ambig_msgs,
    }
    if has_document_scope:
        payload["document_scope_available"] = True
    return json.dumps(payload)


def _serialize_context_for_sql_prompt(ctx: ContextRetrieveResponse) -> str:
    payload = {
        "schemas": ctx.relevant_schemas,
        "tables": [
            {
                "full_name": t.full_name,
                "table_type": t.table_type,
                "primary_key_columns": t.primary_key_columns,
                "business_description": t.business_description or t.db_comment,
                "synonyms": t.synonyms,
                "columns": [
                    {
                        "column_name": c.column_name,
                        "data_type": c.data_type,
                        "is_nullable": c.is_nullable,
                        "is_primary_key": c.is_primary_key,
                        "is_foreign_key": c.is_foreign_key,
                        "business_description": c.business_description or c.db_comment,
                        "unit_or_format": c.unit_or_format,
                        "synonyms": c.synonyms,
                    }
                    for c in t.columns
                ],
            }
            for t in ctx.tables
        ],
        "relationships": [
            {
                "source": f"{r.source_schema}.{r.source_table}",
                "source_columns": r.source_columns,
                "target": f"{r.target_schema}.{r.target_table}",
                "target_columns": r.target_columns,
            }
            for r in ctx.relationships
        ],
        "join_paths": [
            {
                "source_table": jp.source_table,
                "target_table": jp.target_table,
                "hops": [
                    {
                        "source_table": h.source_table,
                        "target_table": h.target_table,
                        "source_columns": h.source_columns,
                        "target_columns": h.target_columns,
                    }
                    for h in jp.relationships
                ],
            }
            for jp in ctx.join_paths
        ],
        "metrics": [
            {
                "name": m.name,
                "expression": m.expression,
                "description": m.description,
                "result_data_type": m.result_data_type,
                "calculation_notes": m.calculation_notes,
            }
            for m in ctx.metrics
        ],
        "terms": [
            {
                "term": t.term,
                "definition": t.definition,
                "calculation_notes": t.calculation_notes,
            }
            for t in ctx.terms
        ],
        "business_rules": [
            {
                "name": b.name,
                "rule_type": b.rule_type,
                "description": b.description,
            }
            for b in ctx.business_rules
        ],
        "ambiguities": [a.model_dump() for a in ctx.ambiguities],
    }
    return json.dumps(payload, default=str)


def _build_context_summary_schema(ctx: ContextRetrieveResponse) -> NLSQLContextSummary:
    return NLSQLContextSummary(
        relevant_schemas=ctx.relevant_schemas,
        selected_tables=[t.full_name for t in ctx.tables],
        join_paths_used=[f"{jp.source_table} -> {jp.target_table}" for jp in ctx.join_paths],
        metrics_used=[m.name for m in ctx.metrics],
        terms_used=[t.term for t in ctx.terms],
        ambiguities=ctx.ambiguities,
        truncated=ctx.truncated,
    )


def _build_interpretation_summary(
    interp: QuestionInterpretationOutput,
    resolved_dates: ResolvedDateRange | None,
) -> NLSQLInterpretationSummary:
    return NLSQLInterpretationSummary(
        intent=interp.intent,
        normalized_question=interp.intent,
        requires_clarification=interp.is_ambiguous,
        is_answerable=interp.is_answerable,
        requested_metrics=[interp.metric] if interp.metric else [],
        requested_dimensions=list(interp.dimensions),
        time_range_expression=interp.relative_time_expression,
        resolved_date_range=asdict(resolved_dates) if resolved_dates else None,
    )


def _persist_nl_query(
    db: Session,
    *,
    connection_id: Any,
    question: str,
    status: str,
    interpretation: QuestionInterpretationOutput | None = None,
    resolved_dates: ResolvedDateRange | None = None,
    context_summary: NLSQLContextSummary | None = None,
    generated_sql: str | None = None,
    initial_generated_sql: str | None = None,
    schema_fingerprint: str | None = None,
    investigation_id: Any | None = None,
    sql_parameters: list[Any] | None = None,
    sql_explanation: str | None = None,
    answer_summary: str | None = None,
    confidence: str | None = None,
    clarification_questions: list[str] | None = None,
    retry_count: int = 0,
    query_execution_id: Any | None = None,
    usage: _UsageAccumulator,
    error_category: str | None = None,
    error_message: str | None = None,
    owner_id: Any | None = None,
) -> NaturalLanguageQuery:
    interp_dict: dict[str, Any] | None = None
    if interpretation is not None:
        interp_dict = interpretation.model_dump()
        if resolved_dates is not None:
            interp_dict["resolved_date_range"] = asdict(resolved_dates)

    record = NaturalLanguageQuery(
        owner_id=owner_id,
        connection_id=connection_id,
        question=question,
        normalized_question=interpretation.intent if interpretation else None,
        status=status,
        intent=interpretation.intent if interpretation else None,
        interpretation_json=interp_dict,
        context_summary_json=context_summary.model_dump() if context_summary else None,
        generated_sql=generated_sql,
        initial_generated_sql=initial_generated_sql,
        schema_fingerprint=schema_fingerprint,
        investigation_id=investigation_id,
        sql_parameters_json=sql_parameters,
        sql_explanation=sql_explanation,
        answer_summary=answer_summary,
        confidence=confidence,
        clarification_questions=clarification_questions or [],
        retry_count=retry_count,
        query_execution_id=query_execution_id,
        llm_provider=usage.provider,
        llm_model=usage.model,
        token_usage_json=usage.to_dict(),
        error_category=error_category,
        error_message=error_message,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def ask_natural_language_question(
    db: Session,
    *,
    request: NLSQLAskRequest,
    provider: LLMProvider | None = None,
    now_fn: Callable[[], datetime] | None = None,
    owner_id: Any | None = None,
) -> NLSQLAskResponse:
    if len(request.question) > settings.NL_SQL_MAX_QUESTION_LENGTH:
        raise NLSQLValidationError(
            "question_too_long",
            f"Question exceeds maximum allowed length of {settings.NL_SQL_MAX_QUESTION_LENGTH} characters.",
        )

    # 1. Verify connection (404 if not) and optional investigation (400 if not)
    conn_model = get_connection(db, request.connection_id, owner_id=owner_id)
    schema_fp = conn_model.schema_fingerprint
    if request.investigation_id is not None:
        inv = db.get(Investigation, request.investigation_id)
        if inv is None or (owner_id is not None and inv.owner_id != owner_id):
            raise NLSQLValidationError("invalid_investigation", "Investigation not found.")

    usage = _UsageAccumulator()

    # 2. Retrieve Phase 6 relevant database context
    context_resp = retrieve_context_for_question(
        db,
        request.connection_id,
        ContextRetrieveRequest(
            question=request.question,
            max_tables=request.max_tables,
            max_columns=request.max_columns,
        ),
    )
    context_summary = _build_context_summary_schema(context_resp)

    if not context_resp.tables:
        reason = "No discovered schema tables are available for this connection. Refresh schema metadata first."
        record = _persist_nl_query(
            db,
            connection_id=request.connection_id,
            owner_id=owner_id,
            question=request.question,
            status="unanswerable",
            context_summary=context_summary,
            answer_summary=reason,
            usage=usage,
            error_category="no_schema_context",
            error_message=reason,
        )
        return NLSQLAskResponse(
            nl_query_id=record.id,
            connection_id=request.connection_id,
            owner_id=owner_id,
            question=request.question,
            status="unanswerable",
            context_summary=context_summary,
            answer_summary=reason,
            token_usage=usage.to_schema(),
            error_category="no_schema_context",
            error_message=reason,
        )

    try:
        active_provider = provider or get_llm_provider()
    except LLMProviderError as exc:
        raise NLSQLConfigurationError(exc.category, exc.message) from exc

    # 3. Question understanding & deterministic date resolution
    try:
        interpretation, resolved_dates, interp_usage = interpret_user_question(
            active_provider,
            question=request.question,
            context_summary=_build_compact_context_summary_text(
                context_resp,
                has_document_scope=request.has_document_scope,
            ),
            now_fn=now_fn,
        )
        usage.add(interp_usage)
    except LLMProviderError as exc:
        record = _persist_nl_query(
            db,
            connection_id=request.connection_id,
            owner_id=owner_id,
            question=request.question,
            status="failed",
            context_summary=context_summary,
            usage=usage,
            error_category=exc.category,
            error_message=exc.message,
        )
        return NLSQLAskResponse(
            nl_query_id=record.id,
            connection_id=request.connection_id,
            owner_id=owner_id,
            question=request.question,
            status="failed",
            context_summary=context_summary,
            llm_provider=usage.provider,
            llm_model=usage.model,
            token_usage=usage.to_schema(),
            error_category=exc.category,
            error_message=exc.message,
        )

    interp_summary = _build_interpretation_summary(interpretation, resolved_dates)

    if interpretation.is_ambiguous:
        clarifications: list[str] = []
        if interpretation.clarification_question:
            clarifications.append(interpretation.clarification_question)
        for reason in interpretation.ambiguity_reasons:
            if reason and reason not in clarifications:
                clarifications.append(reason)
        if not clarifications:
            clarifications.append("Please clarify the metric, entity, or time range for your question.")

        record = _persist_nl_query(
            db,
            connection_id=request.connection_id,
            owner_id=owner_id,
            question=request.question,
            status="clarification_required",
            interpretation=interpretation,
            resolved_dates=resolved_dates,
            context_summary=context_summary,
            clarification_questions=clarifications,
            usage=usage,
        )
        return NLSQLAskResponse(
            nl_query_id=record.id,
            connection_id=request.connection_id,
            owner_id=owner_id,
            question=request.question,
            status="clarification_required",
            interpretation=interp_summary,
            context_summary=context_summary,
            clarification_questions=clarifications,
            llm_provider=usage.provider,
            llm_model=usage.model,
            token_usage=usage.to_schema(),
        )

    if not interpretation.is_answerable:
        reason = interpretation.unanswerable_reason or (
            "This question cannot be answered from the available database schema."
        )
        record = _persist_nl_query(
            db,
            connection_id=request.connection_id,
            owner_id=owner_id,
            question=request.question,
            status="unanswerable",
            interpretation=interpretation,
            resolved_dates=resolved_dates,
            context_summary=context_summary,
            answer_summary=reason,
            usage=usage,
        )
        return NLSQLAskResponse(
            nl_query_id=record.id,
            connection_id=request.connection_id,
            owner_id=owner_id,
            question=request.question,
            status="unanswerable",
            interpretation=interp_summary,
            context_summary=context_summary,
            answer_summary=reason,
            llm_provider=usage.provider,
            llm_model=usage.model,
            token_usage=usage.to_schema(),
        )

    # 4. SQL Generation -> Validation -> Parameterized Execution -> Bounded Correction Retries
    max_retries = (
        request.max_correction_attempts
        if request.max_correction_attempts is not None
        else settings.NL_SQL_MAX_CORRECTION_ATTEMPTS
    )
    interpretation_json = interpretation.model_dump_json()
    context_json = _serialize_context_for_sql_prompt(context_resp)
    resolved_dates_payload: dict[str, Any] | None = asdict(resolved_dates) if resolved_dates else None
    if request.has_document_scope:
        if resolved_dates_payload is None:
            resolved_dates_payload = {"document_scope_available": True}
        else:
            resolved_dates_payload["document_scope_available"] = True
    resolved_dates_json = json.dumps(resolved_dates_payload)

    correction_error: str | None = None
    previous_sql: str | None = None
    retry_count = 0
    initial_generated_sql: str | None = None
    last_sql: str | None = None
    last_params: list[Any] | None = None
    last_assumptions: list[str] = []
    validated_gen = None
    exec_record = None
    last_failed_exec_id = None
    final_error_category: str | None = None
    final_error_message: str | None = None

    for attempt in range(max_retries + 1):
        try:
            gen_res = active_provider.generate_sql(
                question=request.question,
                interpretation_json=interpretation_json,
                context_json=context_json,
                resolved_dates_json=resolved_dates_json,
                correction_error=correction_error,
                previous_sql=previous_sql,
            )
            usage.add(gen_res.usage)
        except LLMProviderError as exc:
            final_error_category = exc.category
            final_error_message = exc.message
            break

        sql_out = gen_res.parsed
        last_assumptions = list(sql_out.assumptions)

        if sql_out.status == "clarification_required":
            clarifications = (
                [sql_out.clarification_question]
                if sql_out.clarification_question
                else ["Please clarify your question."]
            )
            record = _persist_nl_query(
                db,
                connection_id=request.connection_id,
            owner_id=owner_id,
                question=request.question,
                status="clarification_required",
                interpretation=interpretation,
                resolved_dates=resolved_dates,
                context_summary=context_summary,
                clarification_questions=clarifications,
                retry_count=retry_count,
                usage=usage,
            )
            return NLSQLAskResponse(
                nl_query_id=record.id,
                connection_id=request.connection_id,
            owner_id=owner_id,
                question=request.question,
                status="clarification_required",
                interpretation=interp_summary,
                context_summary=context_summary,
                clarification_questions=clarifications,
                retry_count=retry_count,
                llm_provider=usage.provider,
                llm_model=usage.model,
                token_usage=usage.to_schema(),
            )

        if sql_out.status == "unanswerable" or not sql_out.sql:
            reason = sql_out.unanswerable_reason or (
                "This question cannot be answered from the available schema context."
            )
            record = _persist_nl_query(
                db,
                connection_id=request.connection_id,
            owner_id=owner_id,
                question=request.question,
                status="unanswerable",
                interpretation=interpretation,
                resolved_dates=resolved_dates,
                context_summary=context_summary,
                answer_summary=reason,
                retry_count=retry_count,
                usage=usage,
            )
            return NLSQLAskResponse(
                nl_query_id=record.id,
                connection_id=request.connection_id,
            owner_id=owner_id,
                question=request.question,
                status="unanswerable",
                interpretation=interp_summary,
                context_summary=context_summary,
                answer_summary=reason,
                retry_count=retry_count,
                llm_provider=usage.provider,
                llm_model=usage.model,
                token_usage=usage.to_schema(),
            )

        last_sql = sql_out.sql
        if initial_generated_sql is None:
            initial_generated_sql = sql_out.sql
        last_params = list(sql_out.parameters)

        # Structural + Schema-grounded validation
        try:
            validated_gen = validate_generated_sql_against_schema(
                db,
                request.connection_id,
                sql_out.sql,
                parameters=sql_out.parameters,
            )
            last_sql = validated_gen.validated_sql.sql
        except SQLValidationError as exc:
            if exc.category in _NON_RETRYABLE_SQL_CATEGORIES:
                final_error_category = exc.category
                final_error_message = exc.message
                break
            final_error_category = exc.category
            final_error_message = exc.message
            if attempt < max_retries:
                correction_error = exc.message
                previous_sql = sql_out.sql
                retry_count += 1
                continue
            break
        except GeneratedSQLValidationError as exc:
            final_error_category = exc.category
            final_error_message = exc.message
            if attempt < max_retries:
                correction_error = exc.message
                previous_sql = sql_out.sql
                retry_count += 1
                continue
            break

        # Restricted PostgreSQL execution via Phase 5
        try:
            exec_record = execute_query(
                db,
                sql_text=validated_gen.validated_sql.sql,
                connection_id=request.connection_id,
            owner_id=owner_id,
                parameters=sql_out.parameters,
                investigation_id=request.investigation_id,
                query_source="nl_sql",
                original_question=request.question,
                generated_sql=initial_generated_sql,
            )
            final_error_category = None
            final_error_message = None
            if (
                request.has_document_scope
                and attempt == 0
                and attempt < max_retries
                and exec_record.row_count == 0
                and len(validated_gen.referenced_tables) >= 2
                and any(isinstance(p, str) for p in sql_out.parameters)
            ):
                correction_error = (
                    "The previous query executed cleanly but returned 0 rows. "
                    "Verify whether a string filter (such as a group, category, or entity name) "
                    "was placed on a joined table instead of a text/group column on the primary metric table, "
                    "and ensure the named subject/entity column is projected in SELECT."
                )
                previous_sql = validated_gen.validated_sql.sql
                retry_count += 1
                continue
            break
        except (QueryPermissionError, QueryTimeoutError, QueryConfigurationError) as exc:
            last_failed_exec_id = getattr(exc, "execution_id", None)
            final_error_category = exc.category
            final_error_message = exc.message
            break
        except QueryExecutionError as exc:
            last_failed_exec_id = getattr(exc, "execution_id", None)
            final_error_category = exc.category
            final_error_message = exc.message
            if exc.category == "sql_execution_error" and attempt < max_retries:
                correction_error = exc.message
                previous_sql = validated_gen.validated_sql.sql
                retry_count += 1
                continue
            break

    if exec_record is None:
        record = _persist_nl_query(
            db,
            connection_id=request.connection_id,
            owner_id=owner_id,
            question=request.question,
            status="failed",
            interpretation=interpretation,
            resolved_dates=resolved_dates,
            context_summary=context_summary,
            generated_sql=last_sql,
            initial_generated_sql=initial_generated_sql,
            schema_fingerprint=schema_fp,
            investigation_id=request.investigation_id,
            query_execution_id=last_failed_exec_id,
            sql_parameters=last_params,
            retry_count=retry_count,
            usage=usage,
            error_category=final_error_category or "nl_sql_failed",
            error_message=final_error_message or "Failed to generate and execute a valid SQL query.",
        )
        return NLSQLAskResponse(
            nl_query_id=record.id,
            connection_id=request.connection_id,
            owner_id=owner_id,
            investigation_id=request.investigation_id,
            question=request.question,
            status="failed",
            interpretation=interp_summary,
            context_summary=context_summary,
            generated_sql=last_sql,
            sql_parameters=last_params,
            retry_count=retry_count,
            llm_provider=usage.provider,
            llm_model=usage.model,
            token_usage=usage.to_schema(),
            error_category=record.error_category,
            error_message=record.error_message,
        )

    # 5. Grounded Answer Explanation
    rows_for_response = exec_record.rows
    if request.max_rows is not None and len(rows_for_response) > request.max_rows:
        rows_for_response = rows_for_response[: request.max_rows]
        truncated_flag = True
    else:
        truncated_flag = bool(exec_record.truncated)

    answer_summary: str | None = None
    sql_explanation: str | None = None
    assumptions_out: list[str] = list(last_assumptions)
    limitations_out: list[str] = []
    if request.include_explanation:
        try:
            explain_res = active_provider.explain_results(
                question=request.question,
                sql=last_sql or exec_record.sql_text,
                columns_json=json.dumps(exec_record.columns, default=str),
                rows_json=json.dumps(rows_for_response[:50], default=str),
                row_count=len(rows_for_response),
                truncated=truncated_flag,
                assumptions=last_assumptions,
            )
            usage.add(explain_res.usage)
            answer_summary = explain_res.parsed.explanation
            if explain_res.parsed.assumptions:
                assumptions_out = list(explain_res.parsed.assumptions)
                sql_explanation = "; ".join(explain_res.parsed.assumptions)
            if explain_res.parsed.limitations:
                limitations_out = list(explain_res.parsed.limitations)
        except LLMProviderError:
            answer_summary = (
                f"Query executed and returned {len(rows_for_response)} row(s), "
                "but explanation generation failed."
            )
            limitations_out.append("Explanation generation failed; showing verified query results only.")

    if truncated_flag:
        limitations_out.append("Result rows were truncated to the configured maximum row/byte limit.")

    relevant_tables = (
        list(validated_gen.referenced_tables)
        if validated_gen is not None and validated_gen.referenced_tables
        else list(context_summary.selected_tables)
    )
    relevant_columns = (
        list(validated_gen.referenced_columns)
        if validated_gen is not None
        else []
    )

    confidence = (
        "high"
        if retry_count == 0 and not context_resp.ambiguities and not context_resp.truncated
        else "medium"
    )

    record = _persist_nl_query(
        db,
        connection_id=request.connection_id,
        question=request.question,
        status="completed",
        interpretation=interpretation,
        resolved_dates=resolved_dates,
        context_summary=context_summary,
        generated_sql=last_sql or exec_record.sql_text,
        initial_generated_sql=initial_generated_sql,
        schema_fingerprint=schema_fp,
        investigation_id=request.investigation_id,
        sql_parameters=last_params,
        sql_explanation=sql_explanation,
        answer_summary=answer_summary,
        confidence=confidence,
        retry_count=retry_count,
        query_execution_id=exec_record.id,
        usage=usage,
    )
    exec_record.natural_language_query_id = record.id
    db.commit()

    visualization = build_visualization(
        exec_record.columns or [],
        rows_for_response,
        query_execution_id=exec_record.id,
        title_hint=request.question,
        result_truncated=truncated_flag,
    )

    return NLSQLAskResponse(
        nl_query_id=record.id,
        connection_id=request.connection_id,
        investigation_id=request.investigation_id,
        question=request.question,
        status="completed",
        interpretation=interp_summary,
        context_summary=context_summary,
        relevant_tables=relevant_tables,
        relevant_columns=relevant_columns,
        generated_sql=record.generated_sql,
        sql_parameters=last_params,
        sql_explanation=record.sql_explanation,
        answer_summary=record.answer_summary,
        assumptions=assumptions_out,
        limitations=limitations_out,
        confidence=confidence,
        columns=[QueryColumnMetadata.model_validate(c) for c in exec_record.columns],
        rows=rows_for_response,
        row_count=len(rows_for_response),
        truncated=truncated_flag,
        retry_count=retry_count,
        query_execution_id=exec_record.id,
        duration_ms=exec_record.duration_ms,
        llm_provider=usage.provider,
        llm_model=usage.model,
        token_usage=usage.to_schema(),
        visualization=visualization,
    )
