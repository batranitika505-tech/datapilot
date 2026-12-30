import json
import math
from typing import Any

import numpy as np
import pandas as pd

from app.config import settings


class AnalysisValidationError(Exception):
    """Raised when analysis inputs, column types, or resource bounds fail validation."""

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
        self.message = message


def sanitize_json_value(value: Any) -> Any:
    """Recursively convert numpy/pandas scalars and replace NaN/Inf with None for strict JSON."""
    if value is None:
        return None
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        fval = float(value)
        return fval if math.isfinite(fval) else None
    if isinstance(value, dict):
        return {str(k): sanitize_json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitize_json_value(v) for v in value]
    if isinstance(value, pd.Timestamp):
        return None if pd.isna(value) else value.isoformat()
    if pd.isna(value):
        return None
    return value


def enforce_result_size_limit(payload: dict[str, Any]) -> dict[str, Any]:
    clean = sanitize_json_value(payload)
    encoded = json.dumps(clean, allow_nan=False, ensure_ascii=False).encode("utf-8")
    if len(encoded) > settings.ANALYSIS_MAX_RESULT_BYTES:
        raise AnalysisValidationError(
            "result_too_large",
            f"Analysis result ({len(encoded)} bytes) exceeds ANALYSIS_MAX_RESULT_BYTES ({settings.ANALYSIS_MAX_RESULT_BYTES}).",
        )
    return clean


def validate_dataframe_bounds(df: pd.DataFrame) -> None:
    if len(df) > settings.ANALYSIS_MAX_INPUT_ROWS:
        raise AnalysisValidationError(
            "too_many_rows",
            f"Input has {len(df)} rows; maximum allowed for analysis is {settings.ANALYSIS_MAX_INPUT_ROWS}.",
        )
    if len(df.columns) > settings.ANALYSIS_MAX_INPUT_COLUMNS:
        raise AnalysisValidationError(
            "too_many_columns",
            f"Input has {len(df.columns)} columns; maximum allowed for analysis is {settings.ANALYSIS_MAX_INPUT_COLUMNS}.",
        )


def require_columns(df: pd.DataFrame, columns: list[str]) -> list[str]:
    if not columns:
        raise AnalysisValidationError("missing_columns", "At least one column must be specified.")
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise AnalysisValidationError(
            "unknown_column",
            f"Unknown column(s): {', '.join(missing)}.",
        )
    return columns


def coerce_numeric_series(df: pd.DataFrame, col: str) -> pd.Series:
    require_columns(df, [col])
    raw = df[col]
    # Reject boolean columns masquerading as numeric
    non_null = raw.dropna()
    if not non_null.empty and all(isinstance(v, (bool, np.bool_)) for v in non_null):
        raise AnalysisValidationError(
            "invalid_column_type",
            f"Column '{col}' is boolean and cannot be analyzed as continuous numeric.",
        )
    converted = pd.to_numeric(raw, errors="coerce")
    # If non-null values were present, check that at least some converted cleanly and didn't silently coerce text
    orig_non_null_count = int(non_null.shape[0])
    conv_non_null_count = int(converted.dropna().shape[0])
    if orig_non_null_count > 0 and conv_non_null_count == 0:
        raise AnalysisValidationError(
            "invalid_column_type",
            f"Column '{col}' is not numeric.",
        )
    return converted.astype(float)
