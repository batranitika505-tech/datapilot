from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, root_mean_squared_error
from sklearn.model_selection import train_test_split

from app.config import settings
from app.services.analysis_validation import (
    AnalysisValidationError,
    coerce_numeric_series,
    require_columns,
    sanitize_json_value,
)


def run_linear_regression(df: pd.DataFrame, parameters: dict[str, Any]) -> tuple[str, list[str], int, str, dict[str, Any], list[str], int]:
    target_col = parameters.get("target_column")
    feature_cols = parameters.get("feature_columns") or []
    if not target_col or not feature_cols:
        raise AnalysisValidationError("missing_parameters", "target_column and feature_columns are required.")
    if target_col in feature_cols:
        raise AnalysisValidationError("target_leakage", "target_column cannot also appear in feature_columns.")
    if len(feature_cols) > settings.ANALYSIS_MAX_FEATURES:
        raise AnalysisValidationError(
            "too_many_features",
            f"Linear regression supports at most {settings.ANALYSIS_MAX_FEATURES} features.",
        )
    require_columns(df, [target_col, *feature_cols])

    seed = int(parameters.get("random_seed", 42))
    test_size = float(parameters.get("test_size", 0.2))
    if test_size <= 0 or test_size >= 0.8:
        raise AnalysisValidationError("invalid_parameter", "test_size must be in (0, 0.8).")

    work = pd.DataFrame(
        {c: coerce_numeric_series(df, c) for c in [target_col, *feature_cols]}
    ).dropna()
    n = int(len(work))
    if n < len(feature_cols) + 2:
        raise AnalysisValidationError(
            "insufficient_samples",
            f"Linear regression requires at least {len(feature_cols) + 2} complete observations (got {n}).",
        )

    for fc in feature_cols:
        if work[fc].nunique() < 2:
            raise AnalysisValidationError("constant_feature", f"Feature '{fc}' is constant and cannot be used in regression.")

    X = work[feature_cols].to_numpy(dtype=float)
    y = work[target_col].to_numpy(dtype=float)

    limitations = ["Linear regression captures linear association only and does not prove causation."]
    if n >= 20:
        X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=test_size, random_state=seed)
        model = LinearRegression()
        model.fit(X_train, y_train)
        y_pred_train = model.predict(X_train)
        y_pred_test = model.predict(X_test)
        methodology = f"train_test_split (test_size={test_size}, random_state={seed})"
        eval_metrics = {
            "train_n": int(len(y_train)),
            "test_n": int(len(y_test)),
            "train_r_squared": float(model.score(X_train, y_train)),
            "test_r_squared": float(model.score(X_test, y_test)),
            "test_rmse": float(root_mean_squared_error(y_test, y_pred_test)),
            "test_mae": float(mean_absolute_error(y_test, y_pred_test)),
        }
    else:
        model = LinearRegression()
        model.fit(X, y)
        y_pred = model.predict(X)
        methodology = "in_sample_descriptive_fit_only (n < 20)"
        limitations.append("Sample size < 20; in-sample fit metrics do not measure out-of-sample generalization.")
        eval_metrics = {
            "train_n": n,
            "test_n": 0,
            "train_r_squared": float(model.score(X, y)),
            "train_rmse": float(root_mean_squared_error(y, y_pred)),
            "train_mae": float(mean_absolute_error(y, y_pred)),
        }

    coeffs = {fc: float(coef) for fc, coef in zip(feature_cols, model.coef_)}
    return (
        "ols_linear_regression",
        [target_col, *feature_cols],
        n,
        "listwise_deletion",
        sanitize_json_value(
            {
                "model_type": "LinearRegression",
                "target_column": target_col,
                "feature_columns": feature_cols,
                "intercept": float(model.intercept_),
                "coefficients": coeffs,
                "evaluation_methodology": methodology,
                "metrics": eval_metrics,
            }
        ),
        limitations,
        seed,
    )


def run_anomaly_detection(df: pd.DataFrame, parameters: dict[str, Any]) -> tuple[str, list[str], int, str, dict[str, Any], list[str], int]:
    feature_cols = parameters.get("feature_columns") or []
    if not feature_cols:
        raise AnalysisValidationError("missing_parameters", "feature_columns are required for anomaly detection.")
    if len(feature_cols) > settings.ANALYSIS_MAX_FEATURES:
        raise AnalysisValidationError(
            "too_many_features",
            f"Anomaly detection supports at most {settings.ANALYSIS_MAX_FEATURES} features.",
        )
    require_columns(df, feature_cols)

    seed = int(parameters.get("random_seed", 42))
    contamination = float(parameters.get("contamination", 0.1))
    if contamination <= 0 or contamination > 0.5:
        raise AnalysisValidationError("invalid_parameter", "contamination must be in (0, 0.5].")

    work = pd.DataFrame({c: coerce_numeric_series(df, c) for c in feature_cols}).dropna()
    n = int(len(work))
    if n < 5:
        raise AnalysisValidationError("insufficient_samples", "Anomaly detection requires at least 5 complete observations.")

    for fc in feature_cols:
        if work[fc].nunique() < 2:
            raise AnalysisValidationError("constant_feature", f"Feature '{fc}' is constant.")

    model = IsolationForest(contamination=contamination, random_state=seed, n_estimators=100)
    preds = model.fit_predict(work[feature_cols].to_numpy(dtype=float))
    anom_indices = [int(idx) for idx, p in zip(work.index, preds) if p == -1]
    anom_count = len(anom_indices)

    return (
        "isolation_forest",
        feature_cols,
        n,
        "listwise_deletion",
        sanitize_json_value(
            {
                "model_type": "IsolationForest",
                "feature_columns": feature_cols,
                "contamination": contamination,
                "anomaly_count": anom_count,
                "anomaly_pct": round((anom_count / n) * 100.0, 4),
                "example_indices": anom_indices[: settings.ANALYSIS_MAX_EXAMPLES],
            }
        ),
        ["Detected anomalies are unusual observations under Isolation Forest parameters, not confirmed errors or fraud."],
        seed,
    )
