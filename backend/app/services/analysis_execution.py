import logging
import uuid
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.analysis_run import AnalysisRun
from app.models.investigation import Investigation
from app.models.query_execution import QueryExecution
from app.schemas.analysis import AnalysisRunRequest, AnalysisRunResponse, AnalysisToolName
from app.services.advanced_analysis import run_anomaly_detection, run_linear_regression
from app.services.forecasting_analysis import run_forecasting_analysis
from app.services.analysis_data import load_analysis_dataframe
from app.services.analysis_registry import UnsupportedAnalysisToolError, get_approved_tool
from app.services.analysis_validation import (
    AnalysisValidationError,
    enforce_result_size_limit,
    sanitize_json_value,
)
from app.services.statistical_analysis import (
    run_correlation_analysis,
    run_descriptive_statistics,
    run_distribution_analysis,
    run_group_comparison,
    run_missing_value_analysis,
    run_outlier_detection,
    run_trend_analysis,
)

logger = logging.getLogger(__name__)


class AnalysisServiceError(Exception):
    """Base exception for analysis persistence or lookup errors."""

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
        self.message = message


class AnalysisNotFoundError(AnalysisServiceError):
    """Raised when a requested analysis run does not exist."""


def _to_response(record: AnalysisRun) -> AnalysisRunResponse:
    return AnalysisRunResponse(
        analysis_id=record.id,
        investigation_id=record.investigation_id,
        query_execution_id=record.query_execution_id,
        connection_id=record.connection_id,
        tool_name=record.tool_name,
        analysis_type=record.analysis_type,
        method=record.method,
        input_columns=list(record.input_columns_json or []),
        parameters=dict(record.parameters_json or {}),
        random_seed=record.random_seed,
        sample_size=record.sample_size,
        missing_value_policy=record.missing_value_policy,
        status=record.status,  # type: ignore[arg-type]
        result=record.result_json,
        limitations=list(record.limitations_json or []),
        error_category=record.error_category,
        error_message=record.error_message,
        created_at=record.created_at,
    )


def execute_analysis_run(
    db: Session,
    *,
    request: AnalysisRunRequest,
    owner_id: uuid.UUID | None = None,
) -> AnalysisRunResponse:
    """
    Validate an approved analysis tool, prepare bounded data, execute deterministic
    statistical/ML computation, enforce output limits, and persist provenance.
    """
    if request.investigation_id is not None:
        inv = db.get(Investigation, request.investigation_id)
        if inv is None or (owner_id is not None and inv.owner_id != owner_id):
            raise AnalysisNotFoundError("investigation_not_found", "Referenced investigation was not found.")

    if request.query_execution_id is not None:
        qe = db.get(QueryExecution, request.query_execution_id)
        if qe is None or (owner_id is not None and qe.owner_id != owner_id):
            raise AnalysisNotFoundError("query_not_found", "Referenced query execution was not found.")

    try:
        spec = get_approved_tool(request.tool_name)
    except UnsupportedAnalysisToolError as exc:
        rec = AnalysisRun(
            owner_id=owner_id,
            investigation_id=request.investigation_id,
            query_execution_id=request.query_execution_id,
            tool_name=request.tool_name,
            analysis_type="unsupported",
            method="none",
            input_columns_json=list(request.columns),
            parameters_json=sanitize_json_value(request.parameters),
            sample_size=0,
            missing_value_policy="none",
            status="unsupported",
            limitations_json=[exc.message],
            error_category=exc.category,
            error_message=exc.message,
        )
        db.add(rec)
        db.commit()
        db.refresh(rec)
        return _to_response(rec)

    try:
        prepared = load_analysis_dataframe(
            db,
            query_execution_id=request.query_execution_id,
            columns=request.columns,
            rows=request.rows,
        )
    except AnalysisValidationError as exc:
        rec = AnalysisRun(
            investigation_id=request.investigation_id,
            query_execution_id=request.query_execution_id,
            tool_name=spec.name.value,
            analysis_type=spec.analysis_type,
            method="none",
            input_columns_json=list(request.columns),
            parameters_json=sanitize_json_value(request.parameters),
            sample_size=0,
            missing_value_policy="none",
            status="failed",
            limitations_json=list(spec.limitations),
            error_category=exc.category,
            error_message=exc.message,
        )
        db.add(rec)
        db.commit()
        db.refresh(rec)
        return _to_response(rec)

    df = prepared.df
    params = dict(request.parameters)
    random_seed: int | None = None

    try:
        tname = spec.name
        if tname == AnalysisToolName.DESCRIPTIVE_STATISTICS:
            method, cols, n, policy, result_dict, lims = run_descriptive_statistics(df, params)
        elif tname == AnalysisToolName.MISSING_VALUE_ANALYSIS:
            method, cols, n, policy, result_dict, lims = run_missing_value_analysis(df, params)
        elif tname == AnalysisToolName.CORRELATION_ANALYSIS:
            method, cols, n, policy, result_dict, lims = run_correlation_analysis(df, params)
        elif tname == AnalysisToolName.GROUP_COMPARISON:
            method, cols, n, policy, result_dict, lims = run_group_comparison(df, params)
        elif tname == AnalysisToolName.DISTRIBUTION_ANALYSIS:
            method, cols, n, policy, result_dict, lims = run_distribution_analysis(df, params)
        elif tname == AnalysisToolName.OUTLIER_DETECTION:
            method, cols, n, policy, result_dict, lims = run_outlier_detection(df, params)
        elif tname == AnalysisToolName.TREND_ANALYSIS:
            method, cols, n, policy, result_dict, lims = run_trend_analysis(df, params)
        elif tname == AnalysisToolName.LINEAR_REGRESSION:
            method, cols, n, policy, result_dict, lims, random_seed = run_linear_regression(df, params)
        elif tname == AnalysisToolName.ANOMALY_DETECTION:
            method, cols, n, policy, result_dict, lims, random_seed = run_anomaly_detection(df, params)
        elif tname == AnalysisToolName.FORECASTING:
            method, cols, n, policy, result_dict, lims = run_forecasting_analysis(df, params)
        else:  # pragma: no cover
            raise UnsupportedAnalysisToolError("unknown_tool", f"Unsupported tool '{tname}'.")

        bounded_result = enforce_result_size_limit(result_dict)
        all_lims = list(dict.fromkeys([*prepared.limitations, *lims]))

        rec = AnalysisRun(
            investigation_id=request.investigation_id,
            query_execution_id=prepared.query_execution_id,
            connection_id=prepared.connection_id,
            tool_name=spec.name.value,
            analysis_type=spec.analysis_type,
            method=method,
            input_columns_json=cols,
            parameters_json=sanitize_json_value(params),
            random_seed=random_seed,
            sample_size=n,
            missing_value_policy=policy,
            status="completed",
            result_json=bounded_result,
            limitations_json=all_lims,
        )
    except AnalysisValidationError as exc:
        rec = AnalysisRun(
            investigation_id=request.investigation_id,
            query_execution_id=prepared.query_execution_id,
            connection_id=prepared.connection_id,
            tool_name=spec.name.value,
            analysis_type=spec.analysis_type,
            method="none",
            input_columns_json=list(request.columns),
            parameters_json=sanitize_json_value(params),
            sample_size=int(len(df)),
            missing_value_policy="none",
            status="failed",
            limitations_json=list(dict.fromkeys([*prepared.limitations, *spec.limitations])),
            error_category=exc.category,
            error_message=exc.message,
        )

    try:
        rec.owner_id = owner_id
        db.add(rec)
        db.commit()
        db.refresh(rec)
        return _to_response(rec)
    except SQLAlchemyError as exc:
        db.rollback()
        raise AnalysisServiceError("database_error", "Failed to persist analysis run.") from exc


def get_analysis_run(
    db: Session, analysis_id: uuid.UUID, *, owner_id: uuid.UUID | None = None
) -> AnalysisRunResponse:
    rec = db.get(AnalysisRun, analysis_id)
    if rec is None or (owner_id is not None and rec.owner_id != owner_id):
        raise AnalysisNotFoundError("not_found", "Analysis run not found.")
    return _to_response(rec)
