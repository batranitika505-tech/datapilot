from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from app.services.analysis_validation import (
    AnalysisValidationError,
    require_columns,
    sanitize_json_value,
)

FORECAST_MIN_OBSERVATIONS = 6
FORECAST_MAX_OBSERVATIONS = 10000
FORECAST_MAX_HORIZON = 24
FORECAST_METHODS = ("naive", "moving_average", "exponential_smoothing")


def _parse_time_index(series: pd.Series, col_name: str) -> pd.Series:
    if pd.api.types.is_datetime64_any_dtype(series):
        parsed = pd.to_datetime(series, errors="coerce")
    elif pd.api.types.is_numeric_dtype(series):
        parsed = pd.to_numeric(series, errors="coerce")
    else:
        parsed = pd.to_datetime(series, errors="coerce")
        if parsed.isna().any():
            num_try = pd.to_numeric(series, errors="coerce")
            if not num_try.isna().any():
                parsed = num_try

    if parsed.isna().any():
        raise AnalysisValidationError(
            "invalid_time_column",
            f"Time column '{col_name}' contains unparseable or missing timestamps.",
        )
    if parsed.duplicated().any():
        raise AnalysisValidationError(
            "duplicate_timestamps",
            f"Time column '{col_name}' contains duplicate timestamps.",
        )
    return parsed


def _forecast_values(
    train: np.ndarray,
    *,
    method: str,
    horizon: int,
    window: int,
    alpha: float,
) -> list[float]:
    if method == "naive":
        last_val = float(train[-1])
        return [last_val] * horizon
    if method == "moving_average":
        k = min(window, len(train))
        avg_val = float(np.mean(train[-k:]))
        return [avg_val] * horizon
    if method == "exponential_smoothing":
        level = float(train[0])
        for v in train[1:]:
            level = alpha * float(v) + (1.0 - alpha) * level
        return [level] * horizon
    raise AnalysisValidationError("invalid_parameter", f"Unsupported forecasting method '{method}'.")


def _eval_errors(actual: np.ndarray, predicted: np.ndarray) -> dict[str, float | None]:
    err = actual - predicted
    mae = float(np.mean(np.abs(err)))
    rmse = float(np.sqrt(np.mean(err**2)))
    denom_sum = float(np.sum(np.abs(actual)))
    wape = float(np.sum(np.abs(err)) / denom_sum) if denom_sum > 0 else None
    mape = (
        float(np.mean(np.abs(err / actual)) * 100.0)
        if np.all(actual != 0)
        else None
    )
    return {
        "mae": round(mae, 6),
        "rmse": round(rmse, 6),
        "wape": round(wape, 6) if wape is not None else None,
        "mape_pct": round(mape, 4) if mape is not None else None,
    }


def run_forecasting_analysis(
    df: pd.DataFrame, params: dict[str, Any]
) -> tuple[str, list[str], int, str, dict[str, Any], list[str]]:
    time_col = params.get("time_column")
    target_col = params.get("target_column")
    if not isinstance(time_col, str) or not time_col.strip():
        raise AnalysisValidationError("missing_parameter", "time_column is required for forecasting.")
    if not isinstance(target_col, str) or not target_col.strip():
        raise AnalysisValidationError("missing_parameter", "target_column is required for forecasting.")
    require_columns(df, [time_col, target_col])

    method = str(params.get("method", "exponential_smoothing")).strip().lower()
    if method not in FORECAST_METHODS:
        raise AnalysisValidationError(
            "invalid_parameter",
            f"method must be one of {FORECAST_METHODS}.",
        )

    raw_horizon = params.get("horizon", 3)
    if isinstance(raw_horizon, bool) or not isinstance(raw_horizon, int):
        raise AnalysisValidationError("invalid_parameter", "horizon must be an integer.")
    if raw_horizon < 1 or raw_horizon > FORECAST_MAX_HORIZON:
        raise AnalysisValidationError(
            "invalid_parameter",
            f"horizon must be between 1 and {FORECAST_MAX_HORIZON}.",
        )

    raw_window = params.get("window", 3)
    if isinstance(raw_window, bool) or not isinstance(raw_window, int) or raw_window < 2 or raw_window > 12:
        raise AnalysisValidationError("invalid_parameter", "window must be an integer between 2 and 12.")

    raw_alpha = params.get("alpha", 0.4)
    if isinstance(raw_alpha, bool) or not isinstance(raw_alpha, (int, float)) or not (0.05 <= float(raw_alpha) <= 0.95):
        raise AnalysisValidationError("invalid_parameter", "alpha must be between 0.05 and 0.95.")
    alpha = float(raw_alpha)

    sub = df[[time_col, target_col]].copy()
    sub["_parsed_time"] = _parse_time_index(sub[time_col], time_col)
    sub["_target_num"] = pd.to_numeric(sub[target_col], errors="coerce")

    # Reject non-finite values explicitly before dropping
    raw_num = sub["_target_num"].to_numpy(dtype=float)
    if np.isinf(raw_num).any():
        raise AnalysisValidationError(
            "non_finite_values",
            f"Target column '{target_col}' contains infinite values.",
        )

    dropped_missing = int(sub["_target_num"].isna().sum())
    sub = sub.dropna(subset=["_target_num"]).sort_values("_parsed_time", ascending=True).reset_index(drop=True)

    n = len(sub)
    if n < FORECAST_MIN_OBSERVATIONS:
        raise AnalysisValidationError(
            "insufficient_data",
            f"Forecasting requires at least {FORECAST_MIN_OBSERVATIONS} valid observations (got {n}).",
        )
    if n > FORECAST_MAX_OBSERVATIONS:
        raise AnalysisValidationError(
            "too_many_rows",
            f"Forecasting input exceeds maximum {FORECAST_MAX_OBSERVATIONS} observations.",
        )

    y = sub["_target_num"].to_numpy(dtype=float)
    if not np.isfinite(y).all():
        raise AnalysisValidationError("non_finite_values", "Target series contains non-finite values.")

    # Chronological train/test split (never random for time-series)
    test_len = max(1, min(raw_horizon, n // 4)) if n >= 8 else 1
    train_y = y[:-test_len]
    test_y = y[-test_len:]

    val_preds = np.array(
        _forecast_values(train_y, method=method, horizon=test_len, window=raw_window, alpha=alpha),
        dtype=float,
    )
    naive_preds = np.array(
        _forecast_values(train_y, method="naive", horizon=test_len, window=raw_window, alpha=alpha),
        dtype=float,
    )

    model_metrics = _eval_errors(test_y, val_preds)
    naive_metrics = _eval_errors(test_y, naive_preds)
    beats_naive = (model_metrics["rmse"] or 0.0) <= (naive_metrics["rmse"] or 0.0)

    future_forecasts = _forecast_values(y, method=method, horizon=raw_horizon, window=raw_window, alpha=alpha)
    forecast_points = [
        {"step": idx + 1, "forecast": round(val, 6)}
        for idx, val in enumerate(future_forecasts)
    ]

    result = sanitize_json_value(
        {
            "time_column": time_col,
            "target_column": target_col,
            "method": method,
            "horizon": raw_horizon,
            "observations": n,
            "train_size": int(len(train_y)),
            "test_size": int(len(test_y)),
            "validation_metrics": model_metrics,
            "naive_baseline_metrics": naive_metrics,
            "beats_naive_baseline": bool(beats_naive),
            "forecasts": forecast_points,
        }
    )

    lims = [
        "Forecasts are statistical estimates based on historical observations and are not guaranteed future outcomes.",
        f"Chronological validation split used {len(train_y)} training and {len(test_y)} holdout observations.",
    ]
    if dropped_missing > 0:
        lims.append(f"Dropped {dropped_missing} row(s) with missing target values.")

    return (
        method,
        [time_col, target_col],
        n,
        "drop_missing_target",
        result,
        lims,
    )
