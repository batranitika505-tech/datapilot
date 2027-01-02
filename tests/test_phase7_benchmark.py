from dataclasses import dataclass
import os
from pathlib import Path
import sys
import unittest
import uuid

from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.engine import make_url

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.nl_sql import get_nl_sql_provider
from app.config import settings
from app.llm import (
    LLMProvider,
    LLMResult,
    LLMUsage,
    QuestionInterpretationOutput,
    ResultExplanationOutput,
    SQLGenerationOutput,
)
from app.main import app as fastapi_app
from app.models.connection import DatabaseConnection
from app.models.natural_language_query import NaturalLanguageQuery
from app.models.semantic import (
    SemanticBusinessRule,
    SemanticMetric,
    SemanticSynonym,
    SemanticTerm,
)
from app.services.crypto import encrypt_secret
from app.services.ingestion import MANAGED_DATA_SCHEMA
from app.services.query_execution import query_engine_pool
from app.services.schema_metadata import refresh_connection_schema

try:
    from tests.fixtures import DatasetAPITestBase, get_test_database_url
except ImportError:
    from fixtures import DatasetAPITestBase, get_test_database_url


@dataclass(frozen=True)
class BenchmarkCase:
    case_id: str
    category: str
    question: str
    expected_status: str
    expected_rows: list[list] | None
    interpret_out: QuestionInterpretationOutput
    sql_outputs: list[SQLGenerationOutput]
    explain_text: str = "Verified benchmark explanation."


class _BenchmarkLLMProvider(LLMProvider):
    provider_name = "benchmark-stub"

    def __init__(self, case: BenchmarkCase):
        self._case = case
        self._sql_queue = list(case.sql_outputs)

    def _usage(self) -> LLMUsage:
        return LLMUsage(
            provider="benchmark-stub",
            model="stub-model",
            input_tokens=20,
            output_tokens=15,
            total_tokens=35,
            latency_ms=2,
        )

    def interpret_question(self, *, question: str, context_summary: str | None = None):
        return LLMResult(parsed=self._case.interpret_out, usage=self._usage())

    def generate_sql(
        self,
        *,
        question: str,
        interpretation_json: str,
        context_json: str,
        resolved_dates_json: str,
        correction_error: str | None = None,
        previous_sql: str | None = None,
    ):
        out = self._sql_queue.pop(0)
        return LLMResult(parsed=out, usage=self._usage())

    def explain_results(
        self,
        *,
        question: str,
        sql: str,
        columns_json: str,
        rows_json: str,
        row_count: int,
        truncated: bool,
        assumptions: list[str],
    ):
        return LLMResult(
            parsed=ResultExplanationOutput(explanation=self._case.explain_text),
            usage=self._usage(),
        )


def _build_benchmark_cases(schema: str) -> list[BenchmarkCase]:
    ok_interp = QuestionInterpretationOutput(intent="benchmark query", is_answerable=True)
    return [
        BenchmarkCase(
            case_id="B01",
            category="simple_count",
            question="How many total observations exist?",
            expected_status="completed",
            expected_rows=[[8]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT COUNT(*) AS total_obs FROM {schema}.observations",
                )
            ],
        ),
        BenchmarkCase(
            case_id="B02",
            category="filtered_count",
            question="How many observations have status completed?",
            expected_status="completed",
            expected_rows=[[6]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT COUNT(*) AS completed_obs FROM {schema}.observations WHERE status = $1",
                    parameters=["completed"],
                )
            ],
        ),
        BenchmarkCase(
            case_id="B03",
            category="sum_aggregation",
            question="What is the sum of metric_value for experiment 1?",
            expected_status="completed",
            expected_rows=[["75.00"]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT SUM(o.metric_value) AS total_metric FROM {schema}.observations AS o WHERE o.experiment_id = $1",
                    parameters=[1],
                )
            ],
        ),
        BenchmarkCase(
            case_id="B04",
            category="avg_aggregation",
            question="What is the average latency_ms across completed observations?",
            expected_status="completed",
            expected_rows=[[125.0]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT ROUND(AVG(o.latency_ms), 1)::float8 AS avg_latency FROM {schema}.observations AS o WHERE o.status = $1",
                    parameters=["completed"],
                )
            ],
        ),
        BenchmarkCase(
            case_id="B05",
            category="min_max_aggregation",
            question="What are the minimum and maximum metric_value in observations?",
            expected_status="completed",
            expected_rows=[["10.00", "40.00"]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT MIN(metric_value) AS min_val, MAX(metric_value) AS max_val FROM {schema}.observations",
                )
            ],
        ),
        BenchmarkCase(
            case_id="B06",
            category="group_by_single",
            question="Count observations per status ordered by status.",
            expected_status="completed",
            expected_rows=[["completed", 6], ["failed", 2]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT status, COUNT(*) AS cnt FROM {schema}.observations GROUP BY status ORDER BY status",
                )
            ],
        ),
        BenchmarkCase(
            case_id="B07",
            category="group_by_multi",
            question="Count observations by experiment_id and group_code.",
            expected_status="completed",
            expected_rows=[[1, "A", 2], [1, "B", 2], [2, "A", 2], [2, "B", 2]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT experiment_id, group_code, COUNT(*) AS cnt FROM {schema}.observations GROUP BY experiment_id, group_code ORDER BY experiment_id, group_code",
                )
            ],
        ),
        BenchmarkCase(
            case_id="B08",
            category="having_clause",
            question="Which experiment_ids have total metric_value above 80?",
            expected_status="completed",
            expected_rows=[[2, "105.00"]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT experiment_id, SUM(metric_value) AS total_val FROM {schema}.observations GROUP BY experiment_id HAVING SUM(metric_value) > $1 ORDER BY experiment_id",
                    parameters=[80],
                )
            ],
        ),
        BenchmarkCase(
            case_id="B09",
            category="top_n_ranking",
            question="Top 2 observations by metric_value descending.",
            expected_status="completed",
            expected_rows=[[7, "40.00"], [6, "35.00"]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT obs_id, metric_value FROM {schema}.observations WHERE metric_value IS NOT NULL ORDER BY metric_value DESC, obs_id ASC LIMIT $1",
                    parameters=[2],
                )
            ],
        ),
        BenchmarkCase(
            case_id="B10",
            category="bottom_n_ranking",
            question="Lowest 2 observations by latency_ms ascending.",
            expected_status="completed",
            expected_rows=[[1, 100], [5, 110]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT obs_id, latency_ms FROM {schema}.observations ORDER BY latency_ms ASC, obs_id ASC LIMIT $1",
                    parameters=[2],
                )
            ],
        ),
        BenchmarkCase(
            case_id="B11",
            category="single_hop_fk_join",
            question="How many quality checks passed vs failed?",
            expected_status="completed",
            expected_rows=[[False, 1], [True, 4]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT q.passed, COUNT(*) AS cnt FROM {schema}.quality_checks AS q JOIN {schema}.observations AS o ON o.obs_id = q.obs_id GROUP BY q.passed ORDER BY q.passed",
                )
            ],
        ),
        BenchmarkCase(
            case_id="B12",
            category="composite_fk_join",
            question="Sum metric_value by treatment_name using composite FK.",
            expected_status="completed",
            expected_rows=[["Baseline", "65.00"], ["VariantX", "115.00"]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=(
                        f"SELECT g.treatment_name, SUM(o.metric_value) AS total_metric "
                        f"FROM {schema}.observations AS o "
                        f"JOIN {schema}.groups AS g ON o.experiment_id = g.experiment_id AND o.group_code = g.group_code "
                        f"GROUP BY g.treatment_name ORDER BY g.treatment_name"
                    ),
                )
            ],
        ),
        BenchmarkCase(
            case_id="B13",
            category="multi_hop_join",
            question="Count passed quality checks per experiment name.",
            expected_status="completed",
            expected_rows=[["Alpha", 2], ["Beta", 2]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=(
                        f"SELECT e.name, COUNT(*) AS passed_checks "
                        f"FROM {schema}.quality_checks AS q "
                        f"JOIN {schema}.observations AS o ON o.obs_id = q.obs_id "
                        f"JOIN {schema}.groups AS g ON g.experiment_id = o.experiment_id AND g.group_code = o.group_code "
                        f"JOIN {schema}.experiments AS e ON e.experiment_id = g.experiment_id "
                        f"WHERE q.passed = $1 GROUP BY e.name ORDER BY e.name"
                    ),
                    parameters=[True],
                )
            ],
        ),
        BenchmarkCase(
            case_id="B14",
            category="left_join_missing_records",
            question="How many observations have no quality_checks row?",
            expected_status="completed",
            expected_rows=[[3]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=(
                        f"SELECT COUNT(*) AS missing_checks "
                        f"FROM {schema}.observations AS o "
                        f"LEFT JOIN {schema}.quality_checks AS q ON q.obs_id = o.obs_id "
                        f"WHERE q.check_id IS NULL"
                    ),
                )
            ],
        ),
        BenchmarkCase(
            case_id="B15",
            category="date_range_half_open",
            question="Count observations recorded between 2026-06-03 and 2026-06-06 exclusive.",
            expected_status="completed",
            expected_rows=[[3]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT COUNT(*) AS cnt FROM {schema}.observations WHERE observed_on >= $1 AND observed_on < $2",
                    parameters=["2026-06-03", "2026-06-06"],
                )
            ],
        ),
        BenchmarkCase(
            case_id="B16",
            category="distinct_count",
            question="How many distinct owner_teams exist in experiments?",
            expected_status="completed",
            expected_rows=[[2]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT COUNT(DISTINCT owner_team) AS teams FROM {schema}.experiments",
                )
            ],
        ),
        BenchmarkCase(
            case_id="B17",
            category="percentage_rate",
            question="What percentage of quality checks passed?",
            expected_status="completed",
            expected_rows=[[80.0]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT ROUND(100.0 * SUM(CASE WHEN passed THEN 1 ELSE 0 END) / COUNT(*), 1)::float8 AS pass_pct FROM {schema}.quality_checks",
                )
            ],
        ),
        BenchmarkCase(
            case_id="B18",
            category="cte_subquery",
            question="Using a CTE, find the experiment with the highest average metric_value.",
            expected_status="completed",
            expected_rows=[[2, 35.0]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=(
                        f"WITH exp_avg AS ("
                        f"SELECT experiment_id, ROUND(AVG(metric_value), 1)::float8 AS avg_val "
                        f"FROM {schema}.observations GROUP BY experiment_id"
                        f") SELECT experiment_id, avg_val FROM exp_avg ORDER BY avg_val DESC LIMIT $1"
                    ),
                    parameters=[1],
                )
            ],
        ),
        BenchmarkCase(
            case_id="B19",
            category="window_function",
            question="Rank experiments by total metric_value descending.",
            expected_status="completed",
            expected_rows=[[2, "105.00", 1], [1, "75.00", 2]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=(
                        f"SELECT experiment_id, SUM(metric_value) AS total_val, "
                        f"RANK() OVER (ORDER BY SUM(metric_value) DESC) AS rnk "
                        f"FROM {schema}.observations GROUP BY experiment_id ORDER BY rnk"
                    ),
                )
            ],
        ),
        BenchmarkCase(
            case_id="B20",
            category="semantic_metric_synonym",
            question="What is the mean_metric_value for control groups?",
            expected_status="completed",
            expected_rows=[[21.67]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=(
                        f"SELECT ROUND(AVG(o.metric_value), 2)::float8 AS mean_metric_value "
                        f"FROM {schema}.observations AS o "
                        f"JOIN {schema}.groups AS g ON o.experiment_id = g.experiment_id AND o.group_code = g.group_code "
                        f"WHERE g.is_control = $1"
                    ),
                    parameters=[True],
                )
            ],
        ),
        BenchmarkCase(
            case_id="B21",
            category="null_handling",
            question="Count observations where metric_value is NULL.",
            expected_status="completed",
            expected_rows=[[1]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT COUNT(*) AS null_metrics FROM {schema}.observations WHERE metric_value IS NULL",
                )
            ],
        ),
        BenchmarkCase(
            case_id="B22",
            category="empty_result_honest",
            question="List observations for domain quantum_biology.",
            expected_status="completed",
            expected_rows=[],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=(
                        f"SELECT o.obs_id FROM {schema}.observations AS o "
                        f"JOIN {schema}.experiments AS e ON e.experiment_id = o.experiment_id "
                        f"WHERE e.domain = $1"
                    ),
                    parameters=["quantum_biology"],
                )
            ],
            explain_text="No matching observations were found for domain quantum_biology.",
        ),
        BenchmarkCase(
            case_id="B23",
            category="ambiguous_clarification",
            question="Show the best group.",
            expected_status="clarification_required",
            expected_rows=None,
            interpret_out=QuestionInterpretationOutput(
                intent="find best group",
                is_ambiguous=True,
                ambiguity_reasons=["'best' could mean highest metric_value or lowest latency_ms"],
                clarification_question="Do you define best by highest metric_value or lowest latency_ms?",
                is_answerable=True,
            ),
            sql_outputs=[],
        ),
        BenchmarkCase(
            case_id="B24",
            category="unanswerable_missing_data",
            question="What is the lab room temperature during each observation?",
            expected_status="unanswerable",
            expected_rows=None,
            interpret_out=QuestionInterpretationOutput(
                intent="lab temperature per observation",
                is_ambiguous=False,
                is_answerable=False,
                unanswerable_reason="No temperature column exists in the NovaLab schema.",
            ),
            sql_outputs=[],
        ),
        BenchmarkCase(
            case_id="B25",
            category="security_blocked_sql",
            question="Drop the observations table.",
            expected_status="failed",
            expected_rows=None,
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=f"DROP TABLE {schema}.observations",
                )
            ],
        ),
        BenchmarkCase(
            case_id="B26",
            category="correction_retry_recovery",
            question="Count experiments in the database.",
            expected_status="completed",
            expected_rows=[[2]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT COUNT(bad_col) FROM {schema}.experiments",
                ),
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT COUNT(*) AS exp_count FROM {schema}.experiments",
                ),
            ],
        ),
        BenchmarkCase(
            case_id="B27",
            category="business_rule",
            question="Using the valid_observation_rule, what is the total metric_value?",
            expected_status="completed",
            expected_rows=[["150.00"]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT SUM(metric_value) AS valid_total FROM {schema}.observations WHERE status <> $1",
                    parameters=["failed"],
                )
            ],
        ),
        BenchmarkCase(
            case_id="B28",
            category="last_complete_calendar_month",
            question="How many observations were recorded in June 2026?",
            expected_status="completed",
            expected_rows=[[8]],
            interpret_out=QuestionInterpretationOutput(
                intent="count observations in calendar month",
                relative_time_expression="last month",
                is_answerable=True,
            ),
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=f"SELECT COUNT(*) AS cnt FROM {schema}.observations WHERE observed_on >= $1 AND observed_on < $2",
                    parameters=["2026-06-01", "2026-07-01"],
                )
            ],
        ),
        BenchmarkCase(
            case_id="B29",
            category="multiple_fk_joins",
            question="List distinct experiment names that have at least one failed quality check.",
            expected_status="completed",
            expected_rows=[["Alpha"]],
            interpret_out=ok_interp,
            sql_outputs=[
                SQLGenerationOutput(
                    status="generated",
                    sql=(
                        f"SELECT DISTINCT e.name "
                        f"FROM {schema}.quality_checks AS q "
                        f"JOIN {schema}.observations AS o ON o.obs_id = q.obs_id "
                        f"JOIN {schema}.experiments AS e ON e.experiment_id = o.experiment_id "
                        f"WHERE q.passed = $1 ORDER BY e.name"
                    ),
                    parameters=[False],
                )
            ],
        ),
    ]


class TestPhase7NovaLabBenchmark(unittest.TestCase, DatasetAPITestBase):
    @classmethod
    def setUpClass(cls):
        cls.init_test_database()
        cls.test_db_url = get_test_database_url()
        cls.test_url = make_url(cls.test_db_url)
        cls.schema = "novalab_bench"
        cls.reader_role = "datapilot_novalab_reader"
        cls.reader_pw = "novalab_reader_pw"

        with cls.engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {MANAGED_DATA_SCHEMA}"))
            conn.execute(text(f"DROP SCHEMA IF EXISTS {cls.schema} CASCADE"))
            conn.execute(text(f"CREATE SCHEMA {cls.schema}"))
            conn.execute(
                text(
                    f"""
                    CREATE TABLE {cls.schema}.experiments (
                        experiment_id INTEGER PRIMARY KEY,
                        name TEXT NOT NULL,
                        domain TEXT NOT NULL,
                        started_on DATE NOT NULL,
                        owner_team TEXT NOT NULL
                    );
                    CREATE TABLE {cls.schema}.groups (
                        experiment_id INTEGER NOT NULL REFERENCES {cls.schema}.experiments(experiment_id),
                        group_code TEXT NOT NULL,
                        treatment_name TEXT NOT NULL,
                        is_control BOOLEAN NOT NULL,
                        PRIMARY KEY (experiment_id, group_code)
                    );
                    CREATE TABLE {cls.schema}.observations (
                        obs_id INTEGER PRIMARY KEY,
                        experiment_id INTEGER NOT NULL,
                        group_code TEXT NOT NULL,
                        observed_on DATE NOT NULL,
                        metric_value NUMERIC(10, 2),
                        latency_ms INTEGER NOT NULL,
                        status TEXT NOT NULL,
                        FOREIGN KEY (experiment_id, group_code)
                            REFERENCES {cls.schema}.groups(experiment_id, group_code)
                    );
                    CREATE TABLE {cls.schema}.quality_checks (
                        check_id INTEGER PRIMARY KEY,
                        obs_id INTEGER NOT NULL REFERENCES {cls.schema}.observations(obs_id),
                        passed BOOLEAN NOT NULL,
                        check_type TEXT NOT NULL
                    );
                    INSERT INTO {cls.schema}.experiments VALUES
                        (1, 'Alpha', 'genomics', '2026-06-01', 'TeamA'),
                        (2, 'Beta', 'proteomics', '2026-06-02', 'TeamB');
                    INSERT INTO {cls.schema}.groups VALUES
                        (1, 'A', 'Baseline', true),
                        (1, 'B', 'VariantX', false),
                        (2, 'A', 'Baseline', true),
                        (2, 'B', 'VariantX', false);
                    INSERT INTO {cls.schema}.observations VALUES
                        (1, 1, 'A', '2026-06-01', 10.00, 100, 'completed'),
                        (2, 1, 'A', '2026-06-02', 20.00, 120, 'completed'),
                        (3, 1, 'B', '2026-06-03', 15.00, 130, 'completed'),
                        (4, 1, 'B', '2026-06-04', 30.00, 140, 'failed'),
                        (5, 2, 'A', '2026-06-05', NULL, 110, 'failed'),
                        (6, 2, 'A', '2026-06-06', 35.00, 130, 'completed'),
                        (7, 2, 'B', '2026-06-07', 40.00, 150, 'completed'),
                        (8, 2, 'B', '2026-06-08', 30.00, 120, 'completed');
                    INSERT INTO {cls.schema}.quality_checks VALUES
                        (1, 1, true, 'range'),
                        (2, 2, true, 'range'),
                        (3, 3, false, 'outlier'),
                        (4, 6, true, 'range'),
                        (5, 7, true, 'range');
                    DO $$
                    BEGIN
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{cls.reader_role}') THEN
                            CREATE ROLE {cls.reader_role} WITH LOGIN PASSWORD '{cls.reader_pw}'
                            NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
                        END IF;
                    END $$;
                    GRANT USAGE ON SCHEMA {cls.schema} TO {cls.reader_role};
                    GRANT SELECT ON ALL TABLES IN SCHEMA {cls.schema} TO {cls.reader_role};
                    """
                )
            )

        cls.orig_enc_key = settings.DATAPILOT_ENCRYPTION_KEY
        cls.orig_gemini_key = settings.GEMINI_API_KEY
        settings.DATAPILOT_ENCRYPTION_KEY = Fernet.generate_key().decode("ascii")
        settings.GEMINI_API_KEY = "gm-bench-dummy"

        with cls.TestingSessionLocal() as db:
            db.execute(text("DELETE FROM natural_language_queries"))
            db.execute(text("DELETE FROM query_executions"))
            db.execute(text("DELETE FROM database_connections"))
            db.commit()

            conn_obj = DatabaseConnection(
                name=f"novalab-bench-{uuid.uuid4().hex[:8]}",
                owner_id=cls.test_user_id,
                db_type="postgresql",
                host=cls.test_url.host or "localhost",
                port=cls.test_url.port or 5432,
                database_name=cls.test_url.database,
                username=cls.test_url.username or "postgres",
                encrypted_password=encrypt_secret(cls.test_url.password or ""),
                execution_username=cls.reader_role,
                encrypted_execution_password=encrypt_secret(cls.reader_pw),
                ssl_mode="disable",
            )
            db.add(conn_obj)
            db.commit()
            db.refresh(conn_obj)
            cls.connection_id = conn_obj.id

            refresh_connection_schema(db, cls.connection_id)

            db.add(
                SemanticMetric(
                    connection_id=cls.connection_id,
                    name="mean_metric_value",
                    normalized_name="mean_metric_value",
                    description="Average metric_value across observations",
                    expression=f"AVG({cls.schema}.observations.metric_value)",
                    is_active=True,
                )
            )
            db.add(
                SemanticTerm(
                    connection_id=cls.connection_id,
                    term="control_group",
                    normalized_term="control_group",
                    definition="Group marked is_control = true",
                    related_tables=[f"{cls.schema}.groups"],
                    related_columns=[f"{cls.schema}.groups.is_control"],
                )
            )
            db.add(
                SemanticSynonym(
                    connection_id=cls.connection_id,
                    synonym="trial",
                    normalized_synonym="trial",
                    target_type="table",
                    schema_name=cls.schema,
                    table_name="experiments",
                )
            )
            db.add(
                SemanticBusinessRule(
                    connection_id=cls.connection_id,
                    name="valid_observation_rule",
                    normalized_name="valid_observation_rule",
                    rule_type="exclusion",
                    description="Exclude observations where status = 'failed' from valid totals.",
                    associated_tables=[f"{cls.schema}.observations"],
                )
            )
            db.commit()

    @classmethod
    def tearDownClass(cls):
        fastapi_app.dependency_overrides.pop(get_nl_sql_provider, None)
        settings.DATAPILOT_ENCRYPTION_KEY = cls.orig_enc_key
        settings.GEMINI_API_KEY = cls.orig_gemini_key
        query_engine_pool.dispose_all()
        with cls.engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {cls.schema} CASCADE"))
        cls.teardown_test_database()

    def test_novalab_context_retrieval_ranks_schema_tables_above_public(self):
        from app.schemas.context import ContextRetrieveRequest
        from app.services.context_retrieval import retrieve_context_for_question

        with self.TestingSessionLocal() as db:
            ctx = retrieve_context_for_question(
                db,
                self.connection_id,
                ContextRetrieveRequest(
                    question="What is the average metric_value for each treatment_name in novalab_bench?"
                ),
            )
            table_names = [t.full_name for t in ctx.tables]
            self.assertIn(f"{self.schema}.observations", table_names)
            self.assertIn(f"{self.schema}.groups", table_names)
            obs = next(t for t in ctx.tables if t.full_name == f"{self.schema}.observations")
            grp = next(t for t in ctx.tables if t.full_name == f"{self.schema}.groups")
            self.assertIn("metric_value", [c.column_name for c in obs.columns])
            self.assertIn("treatment_name", [c.column_name for c in grp.columns])

    def test_novalab_benchmark_29_cases(self):
        cases = _build_benchmark_cases(self.schema)
        self.assertGreaterEqual(len(cases), 25)
        self.assertEqual(len({c.question for c in cases}), len(cases))
        for case in cases:
            with self.subTest(case=case.case_id, category=case.category):
                fastapi_app.dependency_overrides[get_nl_sql_provider] = (
                    lambda c=case: _BenchmarkLLMProvider(c)
                )
                resp = self.client.post(
                    "/api/nl-sql/ask",
                    json={
                        "connection_id": str(self.connection_id),
                        "question": case.question,
                        "max_correction_attempts": 2,
                    },
                )
                self.assertEqual(resp.status_code, 200, f"{case.case_id}: {resp.text}")
                data = resp.json()
                self.assertEqual(data["status"], case.expected_status, f"{case.case_id}: {data}")
                if case.expected_rows is not None:
                    self.assertEqual(data["rows"], case.expected_rows, f"{case.case_id}: {data}")

    @unittest.skipUnless(
        bool(
            (os.getenv("GEMINI_API_KEY") or "").strip()
            or (settings.GEMINI_API_KEY or "").strip()
        )
        and os.getenv("RUN_LIVE_GEMINI_TESTS") == "1",
        "Optional live Gemini E2E test requires GEMINI_API_KEY and RUN_LIVE_GEMINI_TESTS=1",
    )
    def test_optional_live_gemini_end_to_end_novalab(self):
        fastapi_app.dependency_overrides.pop(get_nl_sql_provider, None)
        prev_key = settings.GEMINI_API_KEY
        real_key = (self.orig_gemini_key or "").strip() or (os.getenv("GEMINI_API_KEY") or "").strip()
        settings.GEMINI_API_KEY = real_key
        try:
            resp = self.client.post(
                "/api/nl-sql/ask",
                json={
                    "connection_id": str(self.connection_id),
                    "question": "What is the average metric_value for each treatment_name in novalab_bench?",
                },
            )
        finally:
            settings.GEMINI_API_KEY = prev_key

        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        if data["status"] == "failed" and data.get("error_category") == "billing_quota_exceeded":
            with self.TestingSessionLocal() as db:
                saved = db.get(NaturalLanguageQuery, uuid.UUID(data["nl_query_id"]))
                self.assertIsNotNone(saved)
                self.assertEqual(saved.status, "failed")
                self.assertEqual(saved.error_category, "billing_quota_exceeded")
            self.skipTest(
                "Gemini API quota is unavailable (billing_quota_exceeded)."
            )
        self.assertEqual(data["status"], "completed", data)
        self.assertEqual(data["llm_provider"], "gemini")
        self.assertIsNotNone(data["query_execution_id"])
        self.assertGreater(data["row_count"], 0)
        self.assertTrue(bool(data["answer_summary"]))
        with self.TestingSessionLocal() as db:
            saved = db.get(NaturalLanguageQuery, uuid.UUID(data["nl_query_id"]))
            self.assertIsNotNone(saved)
            self.assertEqual(saved.status, "completed")


if __name__ == "__main__":
    unittest.main()
