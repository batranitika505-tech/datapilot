from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

from app.config import settings
from app.services.analysis_validation import (
    AnalysisValidationError,
    coerce_numeric_series,
    require_columns,
    sanitize_json_value,
)


def run_descriptive_statistics(df: pd.DataFrame, parameters: dict[str, Any]) -> tuple[str, list[str], int, str, dict[str, Any], list[str]]:
    cols = parameters.get("columns") or list(df.columns)
    require_columns(df, cols)
    limitations: list[str] = []
    summaries: list[dict[str, Any]] = []

    for col in cols:
        raw = df[col]
        total_n = int(len(raw))
        missing_n = int(raw.isna().sum())
        non_null = raw.dropna()

        # Check if numeric (excluding booleans)
        is_bool = not non_null.empty and all(isinstance(v, (bool, np.bool_)) for v in non_null)
        numeric_s = pd.to_numeric(raw, errors="coerce") if not is_bool else pd.Series(dtype=float)
        numeric_non_null = numeric_s.dropna() if not is_bool else pd.Series(dtype=float)

        if not is_bool and len(numeric_non_null) > 0 and len(numeric_non_null) == len(non_null):
            n = int(len(numeric_non_null))
            vmin = float(numeric_non_null.min())
            vmax = float(numeric_non_null.max())
            q1 = float(numeric_non_null.quantile(0.25))
            med = float(numeric_non_null.median())
            q3 = float(numeric_non_null.quantile(0.75))
            std_val = float(numeric_non_null.std(ddof=1)) if n > 1 else None
            var_val = float(numeric_non_null.var(ddof=1)) if n > 1 else None
            if n == 1:
                limitations.append(f"Column '{col}' has n=1; sample std/variance are undefined.")
            elif vmin == vmax:
                limitations.append(f"Column '{col}' is constant (value={vmin}).")
            summaries.append(
                {
                    "column": col,
                    "kind": "numeric",
                    "count": n,
                    "missing_count": missing_n,
                    "mean": float(numeric_non_null.mean()),
                    "median": med,
                    "std": std_val,
                    "variance": var_val,
                    "min": vmin,
                    "max": vmax,
                    "range": vmax - vmin,
                    "q1": q1,
                    "q3": q3,
                    "iqr": q3 - q1,
                    "p05": float(numeric_non_null.quantile(0.05)),
                    "p95": float(numeric_non_null.quantile(0.95)),
                }
            )
        else:
            n = int(len(non_null))
            vc = non_null.astype(str).value_counts()
            top_freqs = [
                {"value": str(k), "count": int(v)}
                for k, v in vc.head(10).items()
            ]
            summaries.append(
                {
                    "column": col,
                    "kind": "categorical",
                    "non_null_count": n,
                    "missing_count": missing_n,
                    "unique_count": int(non_null.nunique()),
                    "most_frequent": top_freqs[0]["value"] if top_freqs else None,
                    "top_frequencies": top_freqs,
                }
            )

    return (
        "summary_statistics",
        cols,
        int(len(df)),
        "complete_case_per_column",
        sanitize_json_value({"columns": summaries, "row_count": int(len(df))}),
        limitations,
    )


def run_missing_value_analysis(df: pd.DataFrame, parameters: dict[str, Any]) -> tuple[str, list[str], int, str, dict[str, Any], list[str]]:
    cols = parameters.get("columns") or list(df.columns)
    require_columns(df, cols)
    threshold_pct = float(parameters.get("high_missing_threshold_pct", 20.0))
    if threshold_pct < 0 or threshold_pct > 100:
        raise AnalysisValidationError("invalid_parameter", "high_missing_threshold_pct must be between 0 and 100.")

    n_rows = int(len(df))
    col_stats: list[dict[str, Any]] = []
    high_missing_cols: list[str] = []

    for col in cols:
        miss = int(df[col].isna().sum())
        complete = n_rows - miss
        pct = round((miss / n_rows) * 100.0, 4) if n_rows > 0 else 0.0
        if pct >= threshold_pct and miss > 0:
            high_missing_cols.append(col)
        col_stats.append(
            {
                "column": col,
                "missing_count": miss,
                "complete_count": complete,
                "missing_pct": pct,
            }
        )

    sub = df[cols]
    complete_rows = int((~sub.isna().any(axis=1)).sum()) if n_rows > 0 else 0
    rows_with_missing = n_rows - complete_rows
    total_cells = n_rows * len(cols)
    total_missing_cells = int(sub.isna().sum().sum()) if n_rows > 0 else 0

    return (
        "missingness_audit",
        cols,
        n_rows,
        "no_imputation",
        sanitize_json_value(
            {
                "row_count": n_rows,
                "complete_rows": complete_rows,
                "rows_with_missing": rows_with_missing,
                "overall_missing_pct": round((total_missing_cells / total_cells) * 100.0, 4) if total_cells > 0 else 0.0,
                "high_missing_threshold_pct": threshold_pct,
                "high_missing_columns": high_missing_cols,
                "columns": col_stats,
            }
        ),
        ["Missing values are reported without automatic imputation; zero values are treated as non-missing."],
    )


def run_correlation_analysis(df: pd.DataFrame, parameters: dict[str, Any]) -> tuple[str, list[str], int, str, dict[str, Any], list[str]]:
    cols = parameters.get("columns") or []
    require_columns(df, cols)
    if len(cols) < 2:
        raise AnalysisValidationError("insufficient_columns", "Correlation requires at least 2 numeric columns.")
    if len(cols) > settings.ANALYSIS_MAX_CORRELATION_COLUMNS:
        raise AnalysisValidationError(
            "too_many_columns",
            f"Correlation supports at most {settings.ANALYSIS_MAX_CORRELATION_COLUMNS} columns.",
        )

    method = str(parameters.get("method", "pearson")).strip().lower()
    if method not in ("pearson", "spearman"):
        raise AnalysisValidationError("invalid_method", "Correlation method must be 'pearson' or 'spearman'.")

    num_df = pd.DataFrame({c: coerce_numeric_series(df, c) for c in cols})
    limitations: list[str] = ["Correlation measures statistical association only and does not establish causation."]
    pairs: list[dict[str, Any]] = []
    matrix: dict[str, dict[str, float | None]] = {c: {} for c in cols}

    for i, c1 in enumerate(cols):
        matrix[c1][c1] = 1.0 if num_df[c1].dropna().nunique() > 1 else None
        for j in range(i + 1, len(cols)):
            c2 = cols[j]
            pair_df = num_df[[c1, c2]].dropna()
            n_pair = int(len(pair_df))
            if n_pair < 3:
                r_val, p_val = None, None
                limitations.append(f"Pair ({c1}, {c2}) has insufficient non-null observations (n={n_pair}).")
            elif pair_df[c1].nunique() < 2 or pair_df[c2].nunique() < 2:
                r_val, p_val = None, None
                limitations.append(f"Pair ({c1}, {c2}) contains a constant variable; correlation is undefined.")
            else:
                if method == "pearson":
                    res = stats.pearsonr(pair_df[c1].to_numpy(), pair_df[c2].to_numpy())
                    r_val, p_val = float(res.statistic), float(res.pvalue)
                else:
                    res = stats.spearmanr(pair_df[c1].to_numpy(), pair_df[c2].to_numpy())
                    r_val, p_val = float(res.statistic), float(res.pvalue)
            matrix[c1][c2] = r_val
            matrix[c2][c1] = r_val
            pairs.append(
                {
                    "column_a": c1,
                    "column_b": c2,
                    "n": n_pair,
                    "correlation": r_val,
                    "p_value": p_val,
                }
            )

    return (
        method,
        cols,
        int(len(num_df)),
        "pairwise_deletion",
        sanitize_json_value({"method": method, "pairs": pairs, "matrix": matrix}),
        list(dict.fromkeys(limitations)),
    )


def run_group_comparison(df: pd.DataFrame, parameters: dict[str, Any]) -> tuple[str, list[str], int, str, dict[str, Any], list[str]]:
    group_col = parameters.get("group_column")
    value_col = parameters.get("value_column")
    if not group_col or not value_col:
        raise AnalysisValidationError("missing_parameters", "group_column and value_column are required.")
    require_columns(df, [group_col, value_col])

    val_s = coerce_numeric_series(df, value_col)
    work = pd.DataFrame({"group": df[group_col], "value": val_s}).dropna()
    if work.empty:
        raise AnalysisValidationError("insufficient_data", "No complete (group, value) observations remain.")

    groups_dict = {str(k): grp["value"].to_numpy(dtype=float) for k, grp in work.groupby("group")}
    if len(groups_dict) < 2:
        raise AnalysisValidationError("insufficient_groups", "Group comparison requires at least 2 non-empty groups.")

    method = str(parameters.get("method", "auto")).strip().lower()
    n_groups = len(groups_dict)
    if method == "auto":
        method = "welch_t" if n_groups == 2 else "kruskal_wallis"

    if n_groups == 2 and method not in ("welch_t", "mann_whitney_u"):
        raise AnalysisValidationError("invalid_method", "Two-group comparison supports 'welch_t' or 'mann_whitney_u'.")
    if n_groups > 2 and method not in ("one_way_anova", "kruskal_wallis"):
        raise AnalysisValidationError("invalid_method", "Multi-group comparison supports 'one_way_anova' or 'kruskal_wallis'.")

    arrays = list(groups_dict.values())
    if any(len(a) < 2 for a in arrays):
        raise AnalysisValidationError("insufficient_samples", "Each group must contain at least 2 non-null observations.")

    group_summaries = [
        {
            "group": name,
            "n": int(len(arr)),
            "mean": float(np.mean(arr)),
            "median": float(np.median(arr)),
            "std": float(np.std(arr, ddof=1)) if len(arr) > 1 else None,
        }
        for name, arr in groups_dict.items()
    ]

    limitations = [
        "Assumes independent groups; statistical significance does not imply practical importance or causation.",
        "Non-significant results do not prove absence of difference.",
    ]
    effect_size: float | None = None
    effect_metric: str | None = None

    if all(np.std(a) == 0 for a in arrays) and len({float(a[0]) for a in arrays}) == 1:
        stat_val, p_val = None, None
        limitations.append("All groups have identical constant values; test statistic is undefined.")
    elif method == "welch_t":
        res = stats.ttest_ind(arrays[0], arrays[1], equal_var=False)
        stat_val, p_val = float(res.statistic), float(res.pvalue)
        pooled = np.sqrt((np.var(arrays[0], ddof=1) + np.var(arrays[1], ddof=1)) / 2.0)
        if pooled > 0:
            effect_size = float((np.mean(arrays[0]) - np.mean(arrays[1])) / pooled)
            effect_metric = "cohens_d"
    elif method == "mann_whitney_u":
        res = stats.mannwhitneyu(arrays[0], arrays[1], alternative="two-sided")
        stat_val, p_val = float(res.statistic), float(res.pvalue)
    elif method == "one_way_anova":
        res = stats.f_oneway(*arrays)
        stat_val, p_val = float(res.statistic), float(res.pvalue)
        grand_mean = float(np.mean(np.concatenate(arrays)))
        ss_between = sum(len(a) * (float(np.mean(a)) - grand_mean) ** 2 for a in arrays)
        ss_total = sum(float(np.sum((a - grand_mean) ** 2)) for a in arrays)
        if ss_total > 0:
            effect_size = float(ss_between / ss_total)
            effect_metric = "eta_squared"
    else:  # kruskal_wallis
        res = stats.kruskal(*arrays)
        stat_val, p_val = float(res.statistic), float(res.pvalue)

    return (
        method,
        [group_col, value_col],
        int(len(work)),
        "listwise_deletion",
        sanitize_json_value(
            {
                "method": method,
                "statistic": stat_val,
                "p_value": p_val,
                "effect_size": effect_size,
                "effect_metric": effect_metric,
                "groups": group_summaries,
            }
        ),
        limitations,
    )


def run_distribution_analysis(df: pd.DataFrame, parameters: dict[str, Any]) -> tuple[str, list[str], int, str, dict[str, Any], list[str]]:
    col = parameters.get("column")
    if not col:
        raise AnalysisValidationError("missing_parameters", "column is required for distribution analysis.")
    s = coerce_numeric_series(df, col).dropna()
    if s.empty:
        raise AnalysisValidationError("insufficient_data", f"Column '{col}' has no non-null numeric values.")

    bins = int(parameters.get("bins", 10))
    if bins < 2 or bins > settings.ANALYSIS_MAX_HISTOGRAM_BINS:
        raise AnalysisValidationError(
            "invalid_parameter",
            f"bins must be between 2 and {settings.ANALYSIS_MAX_HISTOGRAM_BINS}.",
        )

    arr = s.to_numpy(dtype=float)
    n = int(len(arr))
    limitations: list[str] = []
    if np.min(arr) == np.max(arr):
        hist_bins = [{"bin_start": float(arr[0]), "bin_end": float(arr[0]), "count": n}]
        skew_val, kurt_val = None, None
        limitations.append("Column is constant; skewness and kurtosis are undefined.")
    else:
        counts, edges = np.histogram(arr, bins=bins)
        hist_bins = [
            {"bin_start": float(edges[i]), "bin_end": float(edges[i + 1]), "count": int(counts[i])}
            for i in range(len(counts))
        ]
        skew_val = float(stats.skew(arr, bias=False)) if n >= 3 else None
        kurt_val = float(stats.kurtosis(arr, bias=False)) if n >= 4 else None

    shapiro_p: float | None = None
    if 3 <= n <= 5000 and np.min(arr) != np.max(arr):
        _, sp_p = stats.shapiro(arr)
        shapiro_p = float(sp_p)
        limitations.append("Shapiro-Wilk p-value is sensitive to sample size and is not definitive proof of normality.")

    return (
        "histogram_and_moments",
        [col],
        n,
        "drop_missing",
        sanitize_json_value(
            {
                "column": col,
                "sample_size": n,
                "quantiles": {
                    "min": float(np.min(arr)),
                    "q1": float(np.quantile(arr, 0.25)),
                    "median": float(np.median(arr)),
                    "q3": float(np.quantile(arr, 0.75)),
                    "max": float(np.max(arr)),
                },
                "skewness": skew_val,
                "kurtosis": kurt_val,
                "shapiro_p_value": shapiro_p,
                "histogram_bins": hist_bins,
            }
        ),
        limitations,
    )


def run_outlier_detection(df: pd.DataFrame, parameters: dict[str, Any]) -> tuple[str, list[str], int, str, dict[str, Any], list[str]]:
    col = parameters.get("column")
    if not col:
        raise AnalysisValidationError("missing_parameters", "column is required for outlier detection.")
    method = str(parameters.get("method", "iqr")).strip().lower()
    if method not in ("iqr", "zscore"):
        raise AnalysisValidationError("invalid_method", "Outlier detection method must be 'iqr' or 'zscore'.")

    s = coerce_numeric_series(df, col).dropna()
    n = int(len(s))
    if n < 3:
        raise AnalysisValidationError("insufficient_samples", "Outlier detection requires at least 3 non-null numeric observations.")

    limitations = ["Statistical outliers are unusual observations and are not automatically errors or fraud."]
    if s.nunique() < 2:
        return (
            method,
            [col],
            n,
            "drop_missing",
            sanitize_json_value(
                {
                    "method": method,
                    "outlier_count": 0,
                    "outlier_pct": 0.0,
                    "example_indices": [],
                    "example_values": [],
                }
            ),
            limitations + ["Column is constant; no outliers detected."],
        )

    if method == "iqr":
        k = float(parameters.get("threshold", 1.5))
        if k <= 0:
            raise AnalysisValidationError("invalid_parameter", "IQR multiplier threshold must be positive.")
        q1 = float(s.quantile(0.25))
        q3 = float(s.quantile(0.75))
        iqr = q3 - q1
        lower = q1 - k * iqr
        upper = q3 + k * iqr
        mask = (s < lower) | (s > upper)
        bounds = {"lower_bound": lower, "upper_bound": upper, "multiplier": k}
    else:
        z_thresh = float(parameters.get("threshold", 3.0))
        if z_thresh <= 0:
            raise AnalysisValidationError("invalid_parameter", "Z-score threshold must be positive.")
        mean_v = float(s.mean())
        std_v = float(s.std(ddof=1))
        z_scores = (s - mean_v).abs() / std_v
        mask = z_scores > z_thresh
        bounds = {"mean": mean_v, "std": std_v, "z_threshold": z_thresh}
        limitations.append("Z-score outlier detection assumes approximate symmetry and can be distorted by extreme values.")

    flagged = s[mask]
    out_count = int(len(flagged))
    max_ex = settings.ANALYSIS_MAX_EXAMPLES
    return (
        method,
        [col],
        n,
        "drop_missing",
        sanitize_json_value(
            {
                "method": method,
                "bounds": bounds,
                "outlier_count": out_count,
                "outlier_pct": round((out_count / n) * 100.0, 4),
                "example_indices": [int(i) for i in flagged.index[:max_ex]],
                "example_values": [float(v) for v in flagged.values[:max_ex]],
            }
        ),
        limitations,
    )


def run_trend_analysis(df: pd.DataFrame, parameters: dict[str, Any]) -> tuple[str, list[str], int, str, dict[str, Any], list[str]]:
    time_col = parameters.get("time_column")
    value_col = parameters.get("value_column")
    if not time_col or not value_col:
        raise AnalysisValidationError("missing_parameters", "time_column and value_column are required.")
    require_columns(df, [time_col, value_col])

    agg = str(parameters.get("aggregation", "mean")).strip().lower()
    if agg not in ("mean", "sum", "median", "count"):
        raise AnalysisValidationError("invalid_parameter", "aggregation must be 'mean', 'sum', 'median', or 'count'.")

    val_s = coerce_numeric_series(df, value_col)
    parsed_time = pd.to_datetime(df[time_col], errors="coerce")
    if int(parsed_time.dropna().shape[0]) == 0:
        raise AnalysisValidationError("invalid_column_type", f"Column '{time_col}' could not be parsed as dates/timestamps.")

    work = pd.DataFrame({"time": parsed_time, "value": val_s}).dropna()
    if len(work) < 2:
        raise AnalysisValidationError("insufficient_samples", "Trend analysis requires at least 2 valid (time, value) observations.")

    has_dups = bool(work["time"].duplicated().any())
    grouped = work.groupby("time", as_index=False)["value"].agg(agg).sort_values("time")
    if len(grouped) < 2:
        raise AnalysisValidationError("insufficient_samples", "Trend analysis requires at least 2 distinct time points.")

    x_idx = np.arange(len(grouped), dtype=float)
    y_vals = grouped["value"].to_numpy(dtype=float)
    reg = stats.linregress(x_idx, y_vals)
    slope = float(reg.slope)
    direction = "increasing" if slope > 1e-12 else ("decreasing" if slope < -1e-12 else "flat")

    limitations = [
        "Observed linear slope reflects sequential time-point ordering and does not detect seasonality or forecast future values.",
        "Observed trend does not establish causation.",
    ]
    if has_dups:
        limitations.append(f"Duplicate timestamps were aggregated using '{agg}'.")

    max_pts = min(100, settings.ANALYSIS_MAX_INPUT_ROWS)
    series = [
        {"time": row["time"].isoformat(), "value": float(row["value"])}
        for _, row in grouped.head(max_pts).iterrows()
    ]

    return (
        f"linear_trend_{agg}",
        [time_col, value_col],
        int(len(work)),
        "drop_missing",
        sanitize_json_value(
            {
                "aggregation": agg,
                "distinct_time_points": int(len(grouped)),
                "direction": direction,
                "slope_per_step": slope,
                "r_squared": float(reg.rvalue ** 2),
                "p_value": float(reg.pvalue),
                "series": series,
            }
        ),
        limitations,
    )
