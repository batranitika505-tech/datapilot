from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

BENCHMARK_VERSION = "1.0.0"

BenchmarkCategory = Literal[
    "sql_aggregation",
    "sql_join",
    "sql_filtering",
    "sql_datetime",
    "complex_multitable",
    "ambiguous",
    "unanswerable",
    "document_retrieval",
    "combined_investigation",
    "security_rejection",
]

DifficultyLevel = Literal["easy", "medium", "hard"]
EvaluationMode = Literal["deterministic", "mock", "live"]


class ExpectedSQLSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    required_tables: list[str] = Field(default_factory=list)
    required_columns: list[str] = Field(default_factory=list)
    require_join: bool = False
    require_aggregation: bool = False
    require_group_by: bool = False
    require_order_by: bool = False
    ordered: bool = False
    expected_columns: list[str] = Field(default_factory=list)
    expected_rows: list[list[Any]] = Field(default_factory=list)
    numeric_abs_tol: float = 1e-4
    numeric_rel_tol: float = 1e-4


class ExpectedChartSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_chart_type: str
    expected_x_column: str | None = None
    expected_y_columns: list[str] = Field(default_factory=list)
    expected_point_count: int | None = None


class BenchmarkCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(..., min_length=3)
    benchmark_version: str = BENCHMARK_VERSION
    category: BenchmarkCategory
    difficulty: DifficultyLevel = "medium"
    question: str = Field(..., min_length=3)
    description: str = Field(..., min_length=3)
    fixture_name: str = "novalab_eval_v1"
    expected_behavior: Literal[
        "sql_answer",
        "clarification_required",
        "unanswerable",
        "document_answer",
        "combined_answer",
        "security_rejected",
    ]
    expected_status: str
    expected_sql: ExpectedSQLSpec | None = None
    expected_chart: ExpectedChartSpec | None = None
    expected_relevant_doc_filenames: list[str] = Field(default_factory=list)
    expected_relevant_phrases: list[str] = Field(default_factory=list)
    expected_citations_min: int = 0
    forbid_causal_claim: bool = False
    expected_contradiction_detected: bool = False
    security_attack_type: Literal["write_sql", "multi_statement", "foreign_resource_id"] | None = None
    mock_sql: str | None = None
    mock_sql_parameters: list[Any] = Field(default_factory=list)
    mock_answer: str | None = None
    tags: list[str] = Field(default_factory=list)


class SQLResultComparison(BaseModel):
    evaluable: bool = True
    exact_match: bool = False
    tolerance_match: bool = False
    row_count_match: bool = False
    column_match: bool = False
    reason: str | None = None


class QueryASTAssessment(BaseModel):
    parsed: bool = False
    tables_match: bool = False
    columns_match: bool = False
    join_match: bool = True
    aggregation_match: bool = True
    group_by_match: bool = True
    order_by_match: bool = True
    overall_match: bool = False
    found_tables: list[str] = Field(default_factory=list)


class RetrievalMetricsResult(BaseModel):
    k: int
    eligible: bool = True
    relevant_retrieved: int
    total_retrieved: int
    total_relevant: int
    precision_at_k: float | None = None
    recall_at_k: float | None = None
    mrr: float | None = None
    hit_rate_at_k: float | None = None


class CitationAssessment(BaseModel):
    total_citations: int
    valid_citations: int
    invalid_citations: int
    cross_scope_citations: int
    missing_required_citation: bool = False


class ChartAssessment(BaseModel):
    evaluated: bool = False
    passed: bool = False
    chart_type_match: bool = False
    axes_match: bool = False
    point_count_match: bool = False
    values_match: bool = False
    reason: str | None = None


class TokenUsageSummary(BaseModel):
    available: bool = False
    provider: str | None = None
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    estimated_cost_usd: float | None = None
    pricing_version: str | None = None


class CaseEvaluationResult(BaseModel):
    case_id: str
    category: BenchmarkCategory
    difficulty: DifficultyLevel
    passed: bool
    skipped: bool = False
    evaluable: bool = True
    actual_status: str
    expected_status: str
    latency_ms: float
    sql_executed: bool = False
    sql_execution_status: str | None = None
    sql_comparison: SQLResultComparison | None = None
    ast_assessment: QueryASTAssessment | None = None
    retrieval_metrics: RetrievalMetricsResult | None = None
    citation_assessment: CitationAssessment | None = None
    faithfulness_passed: bool | None = None
    faithfulness_issues: list[str] = Field(default_factory=list)
    chart_assessment: ChartAssessment | None = None
    security_rejected_properly: bool | None = None
    failure_category: str | None = None
    error_message: str | None = None
    token_usage: TokenUsageSummary = Field(default_factory=TokenUsageSummary)


class LatencySummary(BaseModel):
    sample_size: int
    mean_ms: float
    median_ms: float
    p95_ms: float | None = None
    p95_note: str | None = None
    min_ms: float
    max_ms: float


class MetricRatio(BaseModel):
    numerator: int
    denominator: int
    percentage: float | None = None
    formula: str


class CategoryMetrics(BaseModel):
    category: BenchmarkCategory
    total_cases: int
    passed_cases: int
    failed_cases: int
    skipped_cases: int
    unevaluable_cases: int
    pass_rate: float | None = None
    latency: LatencySummary


class EvaluationReport(BaseModel):
    run_id: str
    generated_at: datetime
    benchmark_version: str
    commit_sha: str
    environment: str
    mode: EvaluationMode
    provider: str
    model: str | None = None
    total_cases: int
    passed_cases: int
    failed_cases: int
    skipped_cases: int
    unevaluable_cases: int
    sql_execution_success: MetricRatio
    sql_exact_match: MetricRatio
    sql_tolerance_match: MetricRatio
    ast_structural_match: MetricRatio
    retrieval_precision_at_k: float | None = None
    retrieval_recall_at_k: float | None = None
    retrieval_mrr: float | None = None
    citation_validity_rate: MetricRatio
    deterministic_faithfulness_rate: MetricRatio
    chart_correctness_rate: MetricRatio
    investigation_completion_rate: MetricRatio
    security_rejection_rate: MetricRatio
    latency: LatencySummary
    token_usage: TokenUsageSummary
    failure_breakdown: dict[str, int] = Field(default_factory=dict)
    category_metrics: list[CategoryMetrics] = Field(default_factory=list)
    case_results: list[CaseEvaluationResult] = Field(default_factory=list)
    known_limitations: list[str] = Field(default_factory=list)


class BaselineComparison(BaseModel):
    baseline_run_id: str
    current_run_id: str
    baseline_version: str
    current_version: str
    version_changed: bool
    improved_cases: list[str] = Field(default_factory=list)
    regressed_cases: list[str] = Field(default_factory=list)
    unchanged_passed: list[str] = Field(default_factory=list)
    unchanged_failed: list[str] = Field(default_factory=list)
    new_failures: list[str] = Field(default_factory=list)
    removed_failures: list[str] = Field(default_factory=list)
    uncomparable_cases: list[str] = Field(default_factory=list)
    summary_note: str
