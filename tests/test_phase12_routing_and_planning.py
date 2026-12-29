from pathlib import Path
import sys
import unittest
import uuid

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.llm import LLMProvider, LLMResult, LLMUsage, QuestionRouteOutput
from app.schemas.orchestration import (
    InvestigationPlanSpec,
    InvestigationRoute,
    PlannedStepSpec,
    RouteDecision,
    StepType,
)
from app.services.investigation_planner import (
    MAX_PLAN_STEPS,
    PlanValidationError,
    build_investigation_plan,
    validate_investigation_plan,
)
from app.services.question_router import route_investigation_question


class _StubRouterLLM(LLMProvider):
    provider_name = "stub-router"

    def __init__(self, route: str, reason: str = "LLM classification"):
        self._route = route
        self._reason = reason

    def _usage(self):
        return LLMUsage(provider="stub-router", model="gpt-4o-mini", input_tokens=5, output_tokens=5, total_tokens=10, latency_ms=1)

    def interpret_question(self, **kwargs):
        raise NotImplementedError

    def generate_sql(self, **kwargs):
        raise NotImplementedError

    def explain_results(self, **kwargs):
        raise NotImplementedError

    def classify_question_route(self, *, question: str, has_database: bool, has_documents: bool):
        return LLMResult(
            parsed=QuestionRouteOutput(route=self._route, reason=self._reason),
            usage=self._usage(),
        )


class TestPhase12RoutingAndPlanning(unittest.TestCase):
    def test_11_routing_scenarios(self):
        cid = uuid.uuid4()
        did = uuid.uuid4()

        # 1. SQL-only
        r1 = route_investigation_question(
            question="Calculate the average score by group",
            connection_id=cid,
            document_ids=[],
        )
        self.assertEqual(r1.route, InvestigationRoute.SQL_ONLY)

        # 2. Document-only
        r2 = route_investigation_question(
            question="What limitations are mentioned in the PDF report?",
            connection_id=None,
            document_ids=[did],
        )
        self.assertEqual(r2.route, InvestigationRoute.DOCUMENT_ONLY)

        # 3. Combined SQL + documents
        r3 = route_investigation_question(
            question="Why did the average score decrease, and do the notes explain it?",
            connection_id=cid,
            document_ids=[did],
        )
        self.assertEqual(r3.route, InvestigationRoute.COMBINED_SQL_DOCUMENTS)

        # 4. Statistical-analysis when tool available
        r4 = route_investigation_question(
            question="Test whether group differences are statistically significant",
            connection_id=cid,
            document_ids=[],
            statistical_tool_available=True,
        )
        self.assertEqual(r4.route, InvestigationRoute.STATISTICAL_ANALYSIS)
        self.assertIsNone(r4.capability_limitation)

        # 5. Statistical-analysis when tool unavailable
        r5 = route_investigation_question(
            question="Calculate correlation and p-value across groups",
            connection_id=cid,
            document_ids=[],
            statistical_tool_available=False,
        )
        self.assertEqual(r5.route, InvestigationRoute.STATISTICAL_ANALYSIS)
        self.assertIn("Phase 13", r5.capability_limitation or "")

        # 6. Unanswerable (no sources)
        r6 = route_investigation_question(
            question="Show monthly revenue",
            connection_id=None,
            document_ids=[],
        )
        self.assertEqual(r6.route, InvestigationRoute.UNANSWERABLE)

        # 7. Ambiguous
        r7 = route_investigation_question(
            question="Why did it decrease?",
            connection_id=cid,
            document_ids=[did],
        )
        self.assertEqual(r7.route, InvestigationRoute.CLARIFICATION_REQUIRED)
        self.assertTrue(len(r7.clarification_questions) >= 1)

        # 8. Invalid model route rejected
        r8 = route_investigation_question(
            question="Show monthly revenue",
            connection_id=cid,
            document_ids=[did],
            llm_provider=_StubRouterLLM("arbitrary_shell_exec"),
        )
        self.assertEqual(r8.route, InvestigationRoute.UNANSWERABLE)

        # 9. Missing DB scope when model says sql_only
        r9 = route_investigation_question(
            question="Show monthly revenue",
            connection_id=None,
            document_ids=[did],
            llm_provider=_StubRouterLLM("sql_only"),
        )
        self.assertEqual(r9.route, InvestigationRoute.UNANSWERABLE)

        # 10. Missing doc scope when model says document_only
        r10 = route_investigation_question(
            question="Summarize PDF",
            connection_id=cid,
            document_ids=[],
            llm_provider=_StubRouterLLM("document_only"),
        )
        self.assertEqual(r10.route, InvestigationRoute.UNANSWERABLE)

        # 11. Combined downgraded to sql_only when documents unavailable
        r11 = route_investigation_question(
            question="Compare scores and notes",
            connection_id=cid,
            document_ids=[],
            llm_provider=_StubRouterLLM("combined_sql_documents"),
        )
        self.assertEqual(r11.route, InvestigationRoute.SQL_ONLY)

    def test_12_planning_and_validation_scenarios(self):
        cid = uuid.uuid4()
        did = uuid.uuid4()

        # 1. Valid simple SQL plan
        p_sql = build_investigation_plan(
            route_decision=RouteDecision(route=InvestigationRoute.SQL_ONLY, reason="sql"),
            connection_id=cid,
            document_ids=[],
        )
        self.assertEqual(len(p_sql.steps), 3)

        # 2. Valid multi-step combined plan (with no usable date column note)
        p_comb = build_investigation_plan(
            route_decision=RouteDecision(route=InvestigationRoute.COMBINED_SQL_DOCUMENTS, reason="combined"),
            connection_id=cid,
            document_ids=[did],
            has_date_column=False,
        )
        self.assertEqual(len(p_comb.steps), 6)
        self.assertTrue(any("date column" in n for n in p_comb.notes))

        # 3. Missing dependency
        with self.assertRaises(PlanValidationError) as ctx_dep:
            validate_investigation_plan(
                InvestigationPlanSpec(
                    route=InvestigationRoute.SQL_ONLY,
                    steps=[
                        PlannedStepSpec(
                            step_key="s1",
                            step_type=StepType.SQL_INVESTIGATION.value,
                            sequence_order=1,
                            description="sql",
                            depends_on=["nonexistent"],
                        )
                    ],
                ),
                has_database=True,
                has_documents=False,
            )
        self.assertEqual(ctx_dep.exception.category, "missing_dependency")

        # 4. Circular dependency
        with self.assertRaises(PlanValidationError) as ctx_cyc:
            validate_investigation_plan(
                InvestigationPlanSpec(
                    route=InvestigationRoute.SQL_ONLY,
                    steps=[
                        PlannedStepSpec(
                            step_key="a",
                            step_type=StepType.SCHEMA_RETRIEVAL.value,
                            sequence_order=1,
                            description="a",
                            depends_on=["b"],
                        ),
                        PlannedStepSpec(
                            step_key="b",
                            step_type=StepType.SQL_INVESTIGATION.value,
                            sequence_order=2,
                            description="b",
                            depends_on=["a"],
                        ),
                    ],
                ),
                has_database=True,
                has_documents=False,
            )
        self.assertEqual(ctx_cyc.exception.category, "circular_dependency")

        # 5. Unsupported step type
        with self.assertRaises(PlanValidationError) as ctx_type:
            validate_investigation_plan(
                InvestigationPlanSpec(
                    route=InvestigationRoute.SQL_ONLY,
                    steps=[
                        PlannedStepSpec(
                            step_key="s1",
                            step_type="run_arbitrary_python",
                            sequence_order=1,
                            description="bad",
                        )
                    ],
                ),
                has_database=True,
                has_documents=False,
            )
        self.assertEqual(ctx_type.exception.category, "unsupported_step_type")

        # 6. Too many steps
        many_steps = [
            PlannedStepSpec(
                step_key=f"s{i}",
                step_type=StepType.SCHEMA_RETRIEVAL.value,
                sequence_order=i + 1,
                description=f"step {i}",
            )
            for i in range(MAX_PLAN_STEPS + 1)
        ]
        with self.assertRaises(PlanValidationError) as ctx_many:
            validate_investigation_plan(
                InvestigationPlanSpec(route=InvestigationRoute.SQL_ONLY, steps=many_steps),
                has_database=True,
                has_documents=False,
            )
        self.assertEqual(ctx_many.exception.category, "too_many_steps")

        # 7 & 8. Missing DB / Doc sources
        with self.assertRaises(PlanValidationError):
            validate_investigation_plan(
                InvestigationPlanSpec(
                    route=InvestigationRoute.SQL_ONLY,
                    steps=[
                        PlannedStepSpec(
                            step_key="s1",
                            step_type=StepType.SQL_INVESTIGATION.value,
                            sequence_order=1,
                            description="sql",
                        )
                    ],
                ),
                has_database=False,
                has_documents=True,
            )

        with self.assertRaises(PlanValidationError):
            validate_investigation_plan(
                InvestigationPlanSpec(
                    route=InvestigationRoute.DOCUMENT_ONLY,
                    steps=[
                        PlannedStepSpec(
                            step_key="d1",
                            step_type=StepType.DOCUMENT_RETRIEVAL.value,
                            sequence_order=1,
                            description="doc",
                        )
                    ],
                ),
                has_database=True,
                has_documents=False,
            )

        # 9. Duplicate step keys
        with self.assertRaises(PlanValidationError) as ctx_dup:
            validate_investigation_plan(
                InvestigationPlanSpec(
                    route=InvestigationRoute.SQL_ONLY,
                    steps=[
                        PlannedStepSpec(
                            step_key="dup",
                            step_type=StepType.SCHEMA_RETRIEVAL.value,
                            sequence_order=1,
                            description="1",
                        ),
                        PlannedStepSpec(
                            step_key="dup",
                            step_type=StepType.SQL_INVESTIGATION.value,
                            sequence_order=2,
                            description="2",
                        ),
                    ],
                ),
                has_database=True,
                has_documents=False,
            )
        self.assertEqual(ctx_dup.exception.category, "duplicate_step_key")


if __name__ == "__main__":
    unittest.main()
