from collections import deque
from uuid import UUID

from app.schemas.orchestration import (
    InvestigationPlanSpec,
    InvestigationRoute,
    PlannedStepSpec,
    RouteDecision,
    StepType,
)

MAX_PLAN_STEPS = 8
MAX_DEPENDENCY_DEPTH = 6


class PlanValidationError(Exception):
    """Raised when a proposed investigation plan violates structural or security rules."""

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
        self.message = message


def validate_investigation_plan(
    plan: InvestigationPlanSpec,
    *,
    has_database: bool,
    has_documents: bool,
) -> InvestigationPlanSpec:
    """
    Validate step types, unique step_keys, dependency existence, acyclic DAG,
    max step count, max dependency depth, and source availability.
    """
    if len(plan.steps) > MAX_PLAN_STEPS:
        raise PlanValidationError(
            "too_many_steps",
            f"Plan contains {len(plan.steps)} steps; maximum allowed is {MAX_PLAN_STEPS}.",
        )

    valid_step_types = {st.value for st in StepType}
    by_key: dict[str, PlannedStepSpec] = {}
    for step in plan.steps:
        if step.step_type not in valid_step_types:
            raise PlanValidationError(
                "unsupported_step_type",
                f"Step '{step.step_key}' uses unsupported step_type '{step.step_type}'.",
            )
        if step.step_key in by_key:
            raise PlanValidationError(
                "duplicate_step_key",
                f"Duplicate step_key '{step.step_key}' in investigation plan.",
            )
        if step.step_type in (
            StepType.SCHEMA_RETRIEVAL.value,
            StepType.SQL_INVESTIGATION.value,
            StepType.STATISTICAL_ANALYSIS.value,
        ) and not has_database:
            raise PlanValidationError(
                "missing_database_source",
                f"Step '{step.step_key}' requires a database connection, but none is available.",
            )
        if step.step_type == StepType.DOCUMENT_RETRIEVAL.value and not has_documents:
            raise PlanValidationError(
                "missing_document_source",
                f"Step '{step.step_key}' requires permitted documents, but none are available.",
            )
        if step.step_type == StepType.COMBINED_EVIDENCE_COMPARISON.value and not (has_database and has_documents):
            raise PlanValidationError(
                "missing_combined_sources",
                f"Step '{step.step_key}' requires both database and document sources.",
            )
        by_key[step.step_key] = step

    # Check missing dependencies and compute topological order + depth
    in_degree: dict[str, int] = {k: 0 for k in by_key}
    dependents: dict[str, list[str]] = {k: [] for k in by_key}
    for step in plan.steps:
        for dep in step.depends_on:
            if dep not in by_key:
                raise PlanValidationError(
                    "missing_dependency",
                    f"Step '{step.step_key}' depends on unknown step '{dep}'.",
                )
            if dep == step.step_key:
                raise PlanValidationError(
                    "circular_dependency",
                    f"Step '{step.step_key}' cannot depend on itself.",
                )
            in_degree[step.step_key] += 1
            dependents[dep].append(step.step_key)

    queue = deque([k for k, deg in in_degree.items() if deg == 0])
    depth: dict[str, int] = {k: 1 for k in queue}
    visited = 0

    while queue:
        curr = queue.popleft()
        visited += 1
        if depth[curr] > MAX_DEPENDENCY_DEPTH:
            raise PlanValidationError(
                "dependency_depth_exceeded",
                f"Plan dependency depth exceeds maximum ({MAX_DEPENDENCY_DEPTH}).",
            )
        for nxt in dependents[curr]:
            depth[nxt] = max(depth.get(nxt, 1), depth[curr] + 1)
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                queue.append(nxt)

    if visited != len(by_key):
        raise PlanValidationError(
            "circular_dependency",
            "Investigation plan contains a dependency cycle.",
        )

    return plan


def build_investigation_plan(
    *,
    route_decision: RouteDecision,
    connection_id: UUID | None,
    document_ids: list[UUID] | None,
    has_date_column: bool = True,
) -> InvestigationPlanSpec:
    """Construct and validate a deterministic multi-step plan for the chosen route."""
    has_db = connection_id is not None
    has_docs = document_ids is None or len(document_ids) > 0
    steps: list[PlannedStepSpec] = []
    notes: list[str] = []

    if route_decision.route == InvestigationRoute.SQL_ONLY:
        steps = [
            PlannedStepSpec(
                step_key="schema_ctx",
                step_type=StepType.SCHEMA_RETRIEVAL.value,
                sequence_order=1,
                description="Retrieve relevant schema and semantic context.",
            ),
            PlannedStepSpec(
                step_key="sql_exec",
                step_type=StepType.SQL_INVESTIGATION.value,
                sequence_order=2,
                description="Generate, validate, and execute restricted SQL query.",
                depends_on=["schema_ctx"],
            ),
            PlannedStepSpec(
                step_key="report",
                step_type=StepType.REPORT_GENERATION.value,
                sequence_order=3,
                description="Produce grounded SQL investigation summary.",
                depends_on=["sql_exec"],
            ),
        ]
    elif route_decision.route == InvestigationRoute.DOCUMENT_ONLY:
        steps = [
            PlannedStepSpec(
                step_key="doc_retrieve",
                step_type=StepType.DOCUMENT_RETRIEVAL.value,
                sequence_order=1,
                description="Retrieve relevant document chunks via pgvector.",
            ),
            PlannedStepSpec(
                step_key="ev_validate",
                step_type=StepType.EVIDENCE_VALIDATION.value,
                sequence_order=2,
                description="Validate retrieved chunk references and provenance.",
                depends_on=["doc_retrieve"],
            ),
            PlannedStepSpec(
                step_key="report",
                step_type=StepType.REPORT_GENERATION.value,
                sequence_order=3,
                description="Produce grounded document RAG answer with citations.",
                depends_on=["ev_validate"],
            ),
        ]
    elif route_decision.route == InvestigationRoute.COMBINED_SQL_DOCUMENTS:
        if not has_date_column:
            notes.append("No usable date column detected; temporal alignment may remain unknown.")
        steps = [
            PlannedStepSpec(
                step_key="schema_ctx",
                step_type=StepType.SCHEMA_RETRIEVAL.value,
                sequence_order=1,
                description="Retrieve relevant database schema and semantic context.",
            ),
            PlannedStepSpec(
                step_key="sql_exec",
                step_type=StepType.SQL_INVESTIGATION.value,
                sequence_order=2,
                description="Generate, validate, and execute restricted SQL query.",
                depends_on=["schema_ctx"],
                required=True,
            ),
            PlannedStepSpec(
                step_key="doc_retrieve",
                step_type=StepType.DOCUMENT_RETRIEVAL.value,
                sequence_order=3,
                description="Retrieve relevant document passages via pgvector.",
                depends_on=[],
                required=False,
            ),
            PlannedStepSpec(
                step_key="compare",
                step_type=StepType.COMBINED_EVIDENCE_COMPARISON.value,
                sequence_order=4,
                description="Deterministically compare SQL findings and document passages.",
                depends_on=["sql_exec", "doc_retrieve"],
                required=False,
            ),
            PlannedStepSpec(
                step_key="ev_validate",
                step_type=StepType.EVIDENCE_VALIDATION.value,
                sequence_order=5,
                description="Validate SQL execution IDs and document chunk citations.",
                depends_on=["sql_exec", "doc_retrieve"],
            ),
            PlannedStepSpec(
                step_key="report",
                step_type=StepType.REPORT_GENERATION.value,
                sequence_order=6,
                description="Synthesize grounded combined report with explicit uncertainty.",
                depends_on=["ev_validate"],
            ),
        ]
    elif route_decision.route == InvestigationRoute.STATISTICAL_ANALYSIS:
        steps = [
            PlannedStepSpec(
                step_key="schema_ctx",
                step_type=StepType.SCHEMA_RETRIEVAL.value,
                sequence_order=1,
                description="Retrieve relevant schema and semantic context.",
            ),
            PlannedStepSpec(
                step_key="sql_exec",
                step_type=StepType.SQL_INVESTIGATION.value,
                sequence_order=2,
                description="Retrieve bounded validated dataset via Phase 7/5 SQL.",
                depends_on=["schema_ctx"],
                required=True,
            ),
            PlannedStepSpec(
                step_key="stat_analysis",
                step_type=StepType.STATISTICAL_ANALYSIS.value,
                sequence_order=3,
                description="Run approved Python statistical/ML tool on SQL output.",
                depends_on=["sql_exec"],
                required=True,
            ),
        ]
        if route_decision.requires_documents and has_docs:
            steps.append(
                PlannedStepSpec(
                    step_key="doc_retrieve",
                    step_type=StepType.DOCUMENT_RETRIEVAL.value,
                    sequence_order=4,
                    description="Retrieve supporting document passages via pgvector.",
                    depends_on=[],
                    required=False,
                )
            )
            steps.append(
                PlannedStepSpec(
                    step_key="report",
                    step_type=StepType.REPORT_GENERATION.value,
                    sequence_order=5,
                    description="Synthesize grounded statistical and document report.",
                    depends_on=["stat_analysis", "doc_retrieve"],
                )
            )
        else:
            steps.append(
                PlannedStepSpec(
                    step_key="report",
                    step_type=StepType.REPORT_GENERATION.value,
                    sequence_order=4,
                    description="Produce grounded statistical analysis report.",
                    depends_on=["stat_analysis"],
                )
            )

    plan = InvestigationPlanSpec(route=route_decision.route, steps=steps, notes=notes)
    return validate_investigation_plan(plan, has_database=has_db, has_documents=has_docs)
