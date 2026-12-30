import re
from uuid import UUID

from app.llm import LLMProvider, LLMProviderError
from app.schemas.orchestration import InvestigationRoute, RouteDecision

_STATISTICAL_PATTERNS = re.compile(
    r"\b(p-value|p value|t-test|anova|chi-square|regression|correlation|statistically significant|standard deviation|z-score|outlier|outliers|unusual observations|anomaly|anomalies|distribution|skewness|kurtosis|missingness|missing values|trend)\b",
    re.IGNORECASE,
)
_FORECAST_PATTERNS = re.compile(r"\b(forecast|forecasting|predict future)\b", re.IGNORECASE)
_AMBIGUOUS_PATTERNS = re.compile(
    r"^\s*(why did it (?:change|drop|decrease|increase)\??|explain it\??|what happened\??)\s*$",
    re.IGNORECASE,
)
_DOC_KEYWORDS = re.compile(
    r"\b(notes|note|document|documents|pdf|report|procedure|protocol|limitation|limitations|paper|manual|policy|explain|why)\b",
    re.IGNORECASE,
)
_SQL_KEYWORDS = re.compile(
    r"\b(average|avg|sum|count|total|monthly|revenue|score|scores|group|table|rows|customers|spent|decline|decrease|increase|trend)\b",
    re.IGNORECASE,
)


def route_investigation_question(
    *,
    question: str,
    connection_id: UUID | None,
    document_ids: list[UUID] | None,
    statistical_tool_available: bool = True,
    llm_provider: LLMProvider | None = None,
) -> RouteDecision:
    """
    Classify an investigation question into a strict InvestigationRoute enum
    without executing SQL or document retrieval prematurely.
    """
    has_db = connection_id is not None
    has_docs = document_ids is None or len(document_ids) > 0

    if not has_db and not has_docs:
        return RouteDecision(
            route=InvestigationRoute.UNANSWERABLE,
            reason="Neither a database connection nor permitted documents were provided.",
        )

    if _AMBIGUOUS_PATTERNS.match(question):
        return RouteDecision(
            route=InvestigationRoute.CLARIFICATION_REQUIRED,
            reason="Question lacks an explicit metric, entity, or document target.",
            clarification_questions=[
                "Which metric, group, time period, or document would you like investigated?"
            ],
        )

    if _FORECAST_PATTERNS.search(question):
        if not statistical_tool_available:
            return RouteDecision(
                route=InvestigationRoute.STATISTICAL_ANALYSIS,
                reason="Question requests time-series forecasting.",
                capability_limitation="Statistical forecasting is not available in this environment.",
            )
        if not has_db:
            return RouteDecision(
                route=InvestigationRoute.UNANSWERABLE,
                reason="Time-series forecasting requires a structured database connection.",
            )
        return RouteDecision(
            route=InvestigationRoute.STATISTICAL_ANALYSIS,
            reason="Question requests controlled local time-series forecasting.",
            requires_sql=True,
            requires_documents=bool(has_docs and _DOC_KEYWORDS.search(question)),
        )

    if _STATISTICAL_PATTERNS.search(question):
        if not statistical_tool_available:
            return RouteDecision(
                route=InvestigationRoute.STATISTICAL_ANALYSIS,
                reason="Question requests statistical modeling or significance testing.",
                capability_limitation=(
                    "Statistical Python analysis (Phase 13) is not yet available in this environment."
                ),
            )
        if not has_db:
            return RouteDecision(
                route=InvestigationRoute.UNANSWERABLE,
                reason="Statistical analysis requires a structured database connection.",
            )
        wants_doc = bool(_DOC_KEYWORDS.search(question))
        return RouteDecision(
            route=InvestigationRoute.STATISTICAL_ANALYSIS,
            reason="Question requests statistical analysis or ML modeling using approved Python tools.",
            requires_sql=True,
            requires_documents=bool(has_docs and wants_doc),
        )

    # Optional LLM classification validated strictly against InvestigationRoute
    if llm_provider is not None:
        try:
            res = llm_provider.classify_question_route(
                question=question,
                has_database=has_db,
                has_documents=has_docs,
            )
            raw_route = res.parsed.route.strip()
            try:
                parsed_route = InvestigationRoute(raw_route)
            except ValueError:
                return RouteDecision(
                    route=InvestigationRoute.UNANSWERABLE,
                    reason=f"Model returned unsupported route '{raw_route}', which was rejected.",
                )

            if parsed_route == InvestigationRoute.SQL_ONLY and not has_db:
                return RouteDecision(
                    route=InvestigationRoute.UNANSWERABLE,
                    reason="SQL route selected, but no database connection is available.",
                )
            if parsed_route == InvestigationRoute.DOCUMENT_ONLY and not has_docs:
                return RouteDecision(
                    route=InvestigationRoute.UNANSWERABLE,
                    reason="Document route selected, but no permitted documents are available.",
                )
            if parsed_route == InvestigationRoute.COMBINED_SQL_DOCUMENTS and not (has_db and has_docs):
                if has_db:
                    return RouteDecision(
                        route=InvestigationRoute.SQL_ONLY,
                        reason="Downgraded from combined to SQL-only because no documents are permitted.",
                        requires_sql=True,
                    )
                if has_docs:
                    return RouteDecision(
                        route=InvestigationRoute.DOCUMENT_ONLY,
                        reason="Downgraded from combined to document-only because no database connection is available.",
                        requires_documents=True,
                    )
                return RouteDecision(
                    route=InvestigationRoute.UNANSWERABLE,
                    reason="No database or document source is available.",
                )
            if parsed_route == InvestigationRoute.CLARIFICATION_REQUIRED:
                q_clar = res.parsed.clarification_question or "Please clarify the metric or scope."
                return RouteDecision(
                    route=InvestigationRoute.CLARIFICATION_REQUIRED,
                    reason=res.parsed.reason,
                    clarification_questions=[q_clar],
                )
            return RouteDecision(
                route=parsed_route,
                reason=res.parsed.reason,
                requires_sql=parsed_route in (InvestigationRoute.SQL_ONLY, InvestigationRoute.COMBINED_SQL_DOCUMENTS),
                requires_documents=parsed_route in (InvestigationRoute.DOCUMENT_ONLY, InvestigationRoute.COMBINED_SQL_DOCUMENTS),
            )
        except (LLMProviderError, NotImplementedError):
            pass

    # Deterministic routing fallback
    wants_doc = bool(_DOC_KEYWORDS.search(question))
    wants_sql = bool(_SQL_KEYWORDS.search(question))

    if has_db and has_docs and (wants_doc and wants_sql or " and " in question.lower()):
        return RouteDecision(
            route=InvestigationRoute.COMBINED_SQL_DOCUMENTS,
            reason="Question involves both structured database metrics and unstructured document evidence.",
            requires_sql=True,
            requires_documents=True,
        )
    if has_docs and (wants_doc or not has_db):
        return RouteDecision(
            route=InvestigationRoute.DOCUMENT_ONLY,
            reason="Question targets document contents or no database connection is selected.",
            requires_documents=True,
        )
    if has_db:
        return RouteDecision(
            route=InvestigationRoute.SQL_ONLY,
            reason="Question targets structured database calculations.",
            requires_sql=True,
        )
    return RouteDecision(
        route=InvestigationRoute.UNANSWERABLE,
        reason="No applicable source scope is available for this question.",
    )
