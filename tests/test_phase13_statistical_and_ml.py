from pathlib import Path
import sys
import unittest

import pandas as pd

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.advanced_analysis import run_anomaly_detection, run_linear_regression
from app.services.analysis_registry import UnsupportedAnalysisToolError, get_approved_tool
from app.services.analysis_validation import AnalysisValidationError, enforce_result_size_limit, validate_dataframe_bounds
from app.services.statistical_analysis import (
    run_correlation_analysis,
    run_descriptive_statistics,
    run_distribution_analysis,
    run_group_comparison,
    run_missing_value_analysis,
    run_outlier_detection,
    run_trend_analysis,
)


class TestPhase13CoreStatistics(unittest.TestCase):
    def test_descriptive_statistics_and_edge_cases(self):
        df = pd.DataFrame(
            {
                "val": [0.0, 10.0, 20.0, None, -5.0, 100.0],
                "const": [7.0, 7.0, 7.0, 7.0, 7.0, 7.0],
                "single": [42.0, None, None, None, None, None],
                "grp": ["A", "A", "B", "B", "A", None],
            }
        )
        method, cols, n, _, res, lims = run_descriptive_statistics(df, {})
        self.assertEqual(method, "summary_statistics")
        self.assertEqual(n, 6)
        by_col = {c["column"]: c for c in res["columns"]}
        self.assertEqual(by_col["val"]["count"], 5)
        self.assertEqual(by_col["val"]["missing_count"], 1)
        self.assertAlmostEqual(by_col["val"]["mean"], 25.0)
        self.assertAlmostEqual(by_col["val"]["median"], 10.0)
        self.assertEqual(by_col["const"]["std"], 0.0)
        self.assertIsNone(by_col["single"]["std"])
        self.assertEqual(by_col["grp"]["kind"], "categorical")
        self.assertEqual(by_col["grp"]["most_frequent"], "A")
        self.assertTrue(any("constant" in l for l in lims))
        self.assertTrue(any("n=1" in l for l in lims))

    def test_missing_value_analysis(self):
        df = pd.DataFrame({"a": [0, 1, None, 2], "b": [None, None, None, None], "c": [1, 2, 3, 4]})
        _, _, n, policy, res, _ = run_missing_value_analysis(df, {"high_missing_threshold_pct": 50.0})
        self.assertEqual(n, 4)
        self.assertEqual(policy, "no_imputation")
        self.assertEqual(res["complete_rows"], 0)
        self.assertEqual(res["high_missing_columns"], ["b"])
        by_c = {c["column"]: c for c in res["columns"]}
        self.assertEqual(by_c["a"]["missing_count"], 1)
        self.assertEqual(by_c["c"]["missing_count"], 0)

    def test_correlation_analysis(self):
        df = pd.DataFrame(
            {
                "x": [1.0, 2.0, 3.0, 4.0, 5.0],
                "pos": [2.0, 4.0, 6.0, 8.0, 10.0],
                "neg": [10.0, 8.0, 6.0, 4.0, 2.0],
                "const": [1.0, 1.0, 1.0, 1.0, 1.0],
                "label": ["a", "b", "c", "d", "e"],
            }
        )
        _, _, _, _, pearson_res, lims = run_correlation_analysis(
            df, {"columns": ["x", "pos", "neg", "const"], "method": "pearson"}
        )
        self.assertAlmostEqual(pearson_res["matrix"]["x"]["pos"], 1.0, places=6)
        self.assertAlmostEqual(pearson_res["matrix"]["x"]["neg"], -1.0, places=6)
        self.assertIsNone(pearson_res["matrix"]["x"]["const"])
        self.assertTrue(any("constant" in l for l in lims))

        _, _, _, _, spearman_res, _ = run_correlation_analysis(
            df, {"columns": ["x", "pos"], "method": "spearman"}
        )
        self.assertAlmostEqual(spearman_res["matrix"]["x"]["pos"], 1.0, places=6)

        with self.assertRaises(AnalysisValidationError):
            run_correlation_analysis(df, {"columns": ["x", "label"]})

    def test_group_comparisons(self):
        df2 = pd.DataFrame(
            {
                "grp": ["A"] * 6 + ["B"] * 6,
                "score": [90, 92, 91, 89, 93, 90, 70, 72, 71, 69, 73, 70],
            }
        )
        m2, _, _, _, res2, _ = run_group_comparison(df2, {"group_column": "grp", "value_column": "score", "method": "welch_t"})
        self.assertEqual(m2, "welch_t")
        self.assertLess(res2["p_value"], 0.001)
        self.assertIsNotNone(res2["effect_size"])

        df3 = pd.DataFrame(
            {
                "grp": ["A", "A", "A", "B", "B", "B", "C", "C", "C"],
                "score": [90, 91, 92, 80, 81, 82, 70, 71, 72],
            }
        )
        m3, _, _, _, res3, _ = run_group_comparison(df3, {"group_column": "grp", "value_column": "score", "method": "one_way_anova"})
        self.assertEqual(m3, "one_way_anova")
        self.assertLess(res3["p_value"], 0.001)
        self.assertEqual(res3["effect_metric"], "eta_squared")

    def test_distribution_and_outliers(self):
        df = pd.DataFrame({"x": [10.0, 11.0, 10.5, 11.5, 10.2, 10.8, 11.1, 100.0]})
        _, _, _, _, dist_res, _ = run_distribution_analysis(df, {"column": "x", "bins": 4})
        self.assertEqual(len(dist_res["histogram_bins"]), 4)
        self.assertGreater(dist_res["skewness"], 1.0)

        _, _, _, _, out_iqr, _ = run_outlier_detection(df, {"column": "x", "method": "iqr"})
        self.assertEqual(out_iqr["outlier_count"], 1)
        self.assertEqual(out_iqr["example_values"], [100.0])

        _, _, _, _, out_z, _ = run_outlier_detection(df, {"column": "x", "method": "zscore", "threshold": 2.0})
        self.assertEqual(out_z["outlier_count"], 1)

    def test_trend_analysis(self):
        df = pd.DataFrame(
            {
                "dt": ["2025-01-01", "2025-02-01", "2025-02-01", "2025-03-01", "2025-04-01"],
                "score": [95.0, 90.0, 86.0, 82.0, 75.0],
            }
        )
        _, _, _, _, res, lims = run_trend_analysis(df, {"time_column": "dt", "value_column": "score", "aggregation": "mean"})
        self.assertEqual(res["direction"], "decreasing")
        self.assertLess(res["slope_per_step"], 0.0)
        self.assertTrue(any("Duplicate timestamps" in l for l in lims))


class TestPhase13AdvancedMLAndSecurity(unittest.TestCase):
    def test_linear_regression_and_leakage_protection(self):
        # Deterministic y = 2*x + 5 over 25 rows (triggers train/test split)
        xs = list(range(1, 26))
        ys = [2.0 * x + 5.0 for x in xs]
        df = pd.DataFrame({"x": xs, "y": ys, "const": [1.0] * 25})

        method, _, n, _, res, _, seed = run_linear_regression(
            df, {"target_column": "y", "feature_columns": ["x"], "random_seed": 42}
        )
        self.assertEqual(method, "ols_linear_regression")
        self.assertEqual(n, 25)
        self.assertEqual(seed, 42)
        self.assertAlmostEqual(res["coefficients"]["x"], 2.0, places=5)
        self.assertAlmostEqual(res["intercept"], 5.0, places=5)
        self.assertAlmostEqual(res["metrics"]["test_r_squared"], 1.0, places=5)

        with self.assertRaises(AnalysisValidationError) as leak_ctx:
            run_linear_regression(df, {"target_column": "y", "feature_columns": ["y"]})
        self.assertEqual(leak_ctx.exception.category, "target_leakage")

        with self.assertRaises(AnalysisValidationError) as const_ctx:
            run_linear_regression(df, {"target_column": "y", "feature_columns": ["const"]})
        self.assertEqual(const_ctx.exception.category, "constant_feature")

    def test_anomaly_detection_reproducibility(self):
        normal = [[10.0 + (i % 3) * 0.2, 20.0 + (i % 2) * 0.2] for i in range(25)]
        normal.append([500.0, -500.0])  # Clear planted anomaly at index 25
        df = pd.DataFrame(normal, columns=["temp", "pressure"])
        method, _, n, _, res, _, seed = run_anomaly_detection(
            df, {"feature_columns": ["temp", "pressure"], "contamination": 0.05, "random_seed": 42}
        )
        self.assertEqual(method, "isolation_forest")
        self.assertEqual(n, 26)
        self.assertEqual(seed, 42)
        self.assertIn(25, res["example_indices"])

    def test_registry_bounds_and_forecasting_validation(self):
        from app.services.forecasting_analysis import run_forecasting_analysis

        spec = get_approved_tool("forecasting")
        self.assertEqual(spec.analysis_type, "forecasting")

        with self.assertRaises(UnsupportedAnalysisToolError) as ctx_unk:
            get_approved_tool("exec_python_eval")
        self.assertEqual(ctx_unk.exception.category, "unknown_tool")

        # Forecasting: constant series, linear trend, baseline comparison, and zero leakage
        dates = [f"2025-01-0{i}" for i in range(1, 10)] + ["2025-01-10"]
        const_df = pd.DataFrame({"dt": dates, "y": [50.0] * 10})
        method, cols, n, _, res_const, lims = run_forecasting_analysis(
            const_df, {"time_column": "dt", "target_column": "y", "horizon": 2, "method": "naive"}
        )
        self.assertEqual(method, "naive")
        self.assertEqual(cols, ["dt", "y"])
        self.assertEqual(n, 10)
        self.assertEqual(res_const["validation_metrics"]["mae"], 0.0)
        self.assertEqual(len(res_const["forecasts"]), 2)
        self.assertEqual(res_const["forecasts"][0]["forecast"], 50.0)
        self.assertTrue(any("not guaranteed future outcomes" in l for l in lims))

        # Linear trend + exponential smoothing + moving average
        trend_df = pd.DataFrame({"dt": dates, "y": [10.0 + i * 2.0 for i in range(10)]})
        _, _, _, _, res_es, _ = run_forecasting_analysis(
            trend_df, {"time_column": "dt", "target_column": "y", "horizon": 3, "method": "exponential_smoothing", "alpha": 0.5}
        )
        self.assertEqual(res_es["train_size"] + res_es["test_size"], 10)
        self.assertIn("naive_baseline_metrics", res_es)
        _, _, _, _, res_ma, _ = run_forecasting_analysis(
            trend_df, {"time_column": "dt", "target_column": "y", "horizon": 2, "method": "moving_average", "window": 3}
        )
        self.assertEqual(len(res_ma["forecasts"]), 2)

        # Duplicate timestamps rejected
        dup_df = pd.DataFrame({"dt": ["2025-01-01", "2025-01-01", "2025-01-03", "2025-01-04", "2025-01-05", "2025-01-06"], "y": [1, 2, 3, 4, 5, 6]})
        with self.assertRaises(AnalysisValidationError) as ctx_dup:
            run_forecasting_analysis(dup_df, {"time_column": "dt", "target_column": "y"})
        self.assertEqual(ctx_dup.exception.category, "duplicate_timestamps")

        # Too few observations rejected
        short_df = pd.DataFrame({"dt": ["2025-01-01", "2025-01-02", "2025-01-03"], "y": [1, 2, 3]})
        with self.assertRaises(AnalysisValidationError) as ctx_short:
            run_forecasting_analysis(short_df, {"time_column": "dt", "target_column": "y"})
        self.assertEqual(ctx_short.exception.category, "insufficient_data")

        # Invalid & excessive horizon rejected
        with self.assertRaises(AnalysisValidationError) as ctx_hor:
            run_forecasting_analysis(const_df, {"time_column": "dt", "target_column": "y", "horizon": 50})
        self.assertEqual(ctx_hor.exception.category, "invalid_parameter")

        # Infinite values rejected
        inf_df = pd.DataFrame({"dt": dates, "y": [1.0] * 9 + [float("inf")]})
        with self.assertRaises(AnalysisValidationError) as ctx_inf:
            run_forecasting_analysis(inf_df, {"time_column": "dt", "target_column": "y"})
        self.assertEqual(ctx_inf.exception.category, "non_finite_values")

        # Result size limit enforced
        with self.assertRaises(AnalysisValidationError) as ctx_big:
            enforce_result_size_limit({"blob": "x" * 300000})
        self.assertEqual(ctx_big.exception.category, "result_too_large")

        # Too many columns rejected
        wide_df = pd.DataFrame([[1] * 60], columns=[f"c{i}" for i in range(60)])
        with self.assertRaises(AnalysisValidationError) as ctx_wide:
            validate_dataframe_bounds(wide_df)
        self.assertEqual(ctx_wide.exception.category, "too_many_columns")


if __name__ == "__main__":
    unittest.main()
