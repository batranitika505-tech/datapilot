from dataclasses import dataclass

from app.schemas.analysis import AnalysisToolName


class UnsupportedAnalysisToolError(Exception):
    """Raised when an unapproved, unknown, or deferred analysis tool is requested."""

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
        self.message = message


@dataclass(frozen=True)
class AnalysisToolSpec:
    name: AnalysisToolName
    analysis_type: str
    description: str
    accepted_parameters: tuple[str, ...]
    required_inputs: tuple[str, ...]
    supported_data_types: tuple[str, ...]
    limitations: tuple[str, ...]


APPROVED_ANALYSIS_TOOLS: dict[str, AnalysisToolSpec] = {
    AnalysisToolName.DESCRIPTIVE_STATISTICS.value: AnalysisToolSpec(
        name=AnalysisToolName.DESCRIPTIVE_STATISTICS,
        analysis_type="descriptive_statistics",
        description="Compute numeric summary statistics (mean, median, std, quartiles, IQR) and categorical frequencies.",
        accepted_parameters=("columns",),
        required_inputs=("dataset_rows",),
        supported_data_types=("numeric", "categorical"),
        limitations=("Descriptive summaries do not test hypotheses or establish causation.",),
    ),
    AnalysisToolName.MISSING_VALUE_ANALYSIS.value: AnalysisToolSpec(
        name=AnalysisToolName.MISSING_VALUE_ANALYSIS,
        analysis_type="missing_value_analysis",
        description="Quantify per-column missing counts, percentages, high-missingness columns, and row completeness.",
        accepted_parameters=("columns", "high_missing_threshold_pct"),
        required_inputs=("dataset_rows",),
        supported_data_types=("numeric", "categorical", "temporal"),
        limitations=("Missing values are reported without automatic imputation.",),
    ),
    AnalysisToolName.CORRELATION_ANALYSIS.value: AnalysisToolSpec(
        name=AnalysisToolName.CORRELATION_ANALYSIS,
        analysis_type="correlation",
        description="Compute Pearson or Spearman correlation coefficients, p-values, and bounded correlation matrices.",
        accepted_parameters=("columns", "method"),
        required_inputs=("two_or_more_numeric_columns",),
        supported_data_types=("numeric",),
        limitations=("Correlation measures association under pairwise deletion and does not establish causation.",),
    ),
    AnalysisToolName.GROUP_COMPARISON.value: AnalysisToolSpec(
        name=AnalysisToolName.GROUP_COMPARISON,
        analysis_type="group_comparison",
        description="Compare numeric outcomes across independent groups using Welch's t-test, Mann-Whitney U, ANOVA, or Kruskal-Wallis.",
        accepted_parameters=("group_column", "value_column", "method"),
        required_inputs=("group_column", "numeric_value_column"),
        supported_data_types=("categorical", "numeric"),
        limitations=(
            "Assumes independent groups; statistical significance does not imply practical importance or causation.",
        ),
    ),
    AnalysisToolName.DISTRIBUTION_ANALYSIS.value: AnalysisToolSpec(
        name=AnalysisToolName.DISTRIBUTION_ANALYSIS,
        analysis_type="distribution_analysis",
        description="Compute deterministic histogram bins, quantiles, skewness, kurtosis, and optional Shapiro-Wilk check.",
        accepted_parameters=("column", "bins"),
        required_inputs=("numeric_column",),
        supported_data_types=("numeric",),
        limitations=("Normality tests are sensitive to sample size and are not definitive proof of distribution.",),
    ),
    AnalysisToolName.OUTLIER_DETECTION.value: AnalysisToolSpec(
        name=AnalysisToolName.OUTLIER_DETECTION,
        analysis_type="outlier_detection",
        description="Identify unusual observations using IQR or Z-score thresholds without modifying source data.",
        accepted_parameters=("column", "method", "threshold"),
        required_inputs=("numeric_column",),
        supported_data_types=("numeric",),
        limitations=("Statistical outliers are unusual observations and are not automatically data errors or fraud.",),
    ),
    AnalysisToolName.TREND_ANALYSIS.value: AnalysisToolSpec(
        name=AnalysisToolName.TREND_ANALYSIS,
        analysis_type="trend_analysis",
        description="Aggregate a numeric metric over a validated time/ordered column and compute linear trend slope.",
        accepted_parameters=("time_column", "value_column", "aggregation"),
        required_inputs=("time_or_ordered_column", "numeric_value_column"),
        supported_data_types=("temporal", "numeric"),
        limitations=("Observed linear slope does not detect seasonality, forecast future values, or establish causation.",),
    ),
    AnalysisToolName.LINEAR_REGRESSION.value: AnalysisToolSpec(
        name=AnalysisToolName.LINEAR_REGRESSION,
        analysis_type="linear_regression",
        description="Fit controlled OLS simple/multiple linear regression with deterministic train/test split when n >= 20.",
        accepted_parameters=("target_column", "feature_columns", "test_size", "random_seed"),
        required_inputs=("numeric_target_column", "numeric_feature_columns"),
        supported_data_types=("numeric",),
        limitations=("Linear regression captures linear association only and does not prove causal effect.",),
    ),
    AnalysisToolName.ANOMALY_DETECTION.value: AnalysisToolSpec(
        name=AnalysisToolName.ANOMALY_DETECTION,
        analysis_type="anomaly_detection",
        description="Detect multivariate anomalies using deterministic Isolation Forest.",
        accepted_parameters=("feature_columns", "contamination", "random_seed"),
        required_inputs=("numeric_feature_columns",),
        supported_data_types=("numeric",),
        limitations=("Anomalies are unusual observations under Isolation Forest parameters, not confirmed faults or fraud.",),
    ),
    AnalysisToolName.FORECASTING.value: AnalysisToolSpec(
        name=AnalysisToolName.FORECASTING,
        analysis_type="forecasting",
        description="Controlled local time-series forecasting (naive, moving_average, exponential_smoothing) with chronological train/test validation.",
        accepted_parameters=("time_column", "target_column", "horizon", "method", "window", "alpha"),
        required_inputs=("time_column", "numeric_target_column"),
        supported_data_types=("temporal", "numeric"),
        limitations=(
            "Forecasts are statistical estimates based on historical observations and are not guaranteed future outcomes.",
        ),
    ),
}


def get_approved_tool(tool_name: str) -> AnalysisToolSpec:
    cleaned = tool_name.strip().lower()
    spec = APPROVED_ANALYSIS_TOOLS.get(cleaned)
    if spec is None:
        raise UnsupportedAnalysisToolError(
            "unknown_tool",
            f"Analysis tool '{tool_name}' is not in the approved analysis registry.",
        )
    return spec
