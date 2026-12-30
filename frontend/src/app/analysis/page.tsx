"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { BarChart3, Play } from "lucide-react";
import { StatisticalAnalysisPanel } from "@/components/data/StatisticalAnalysisPanel";
import { PageHeader } from "@/components/layout/PageHeader";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/StateViews";
import { runAnalysis } from "@/lib/api/analysis";
import { listQueryHistory } from "@/lib/api/queries";
import type {
  AnalysisRunResponse,
  AnalysisToolName,
  QueryHistoryItem,
} from "@/lib/api/types";
import { truncateText } from "@/lib/format";

const APPROVED_TOOLS: Array<{ value: AnalysisToolName; label: string }> = [
  { value: "descriptive_statistics", label: "Descriptive Statistics" },
  { value: "missing_value_analysis", label: "Missing Value Analysis" },
  { value: "correlation_analysis", label: "Correlation Analysis (Pearson / Spearman)" },
  { value: "group_comparison", label: "Group Comparison (Welch / Mann-Whitney / ANOVA / Kruskal)" },
  { value: "distribution_analysis", label: "Distribution Analysis" },
  { value: "outlier_detection", label: "Outlier Detection (IQR / Z-score)" },
  { value: "trend_analysis", label: "Linear Trend Analysis" },
  { value: "linear_regression", label: "OLS Linear Regression" },
  { value: "anomaly_detection", label: "Isolation Forest Anomaly Detection" },
  { value: "forecasting", label: "Time-Series Forecasting (Naive / Moving Avg / Exponential Smoothing)" },
];

export default function AnalysisPage() {
  const [queries, setQueries] = useState<QueryHistoryItem[]>([]);
  const [queryId, setQueryId] = useState("");
  const [toolName, setToolName] = useState<AnalysisToolName>("descriptive_statistics");
  const [paramsJson, setParamsJson] = useState("{}");
  const [result, setResult] = useState<AnalysisRunResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadQueries = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const hist = await listQueryHistory({ status: "completed", limit: 30, offset: 0 });
      const withRows = hist.items.filter((q) => q.row_count > 0);
      setQueries(withRows);
      if (withRows.length > 0 && !queryId) {
        setQueryId(withRows[0].id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load completed queries.");
    } finally {
      setLoading(false);
    }
  }, [queryId]);

  useEffect(() => {
    void loadQueries();
  }, [loadQueries]);

  const handleRun = async (e: FormEvent) => {
    e.preventDefault();
    if (!queryId) return;
    setRunning(true);
    setError(null);
    try {
      let parsedParams: Record<string, unknown> = {};
      if (paramsJson.trim()) {
        parsedParams = JSON.parse(paramsJson) as Record<string, unknown>;
      }
      const res = await runAnalysis({
        tool_name: toolName,
        query_execution_id: queryId,
        parameters: parsedParams,
      });
      setResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Statistical analysis failed.");
    } finally {
      setRunning(false);
    }
  };

  return (
    <div>
      <PageHeader
        title="Statistical & ML Analysis"
        description="Execute approved deterministic Python, SciPy, scikit-learn, and local forecasting tools over bounded SQL query results."
      />

      {error ? (
        <div className="mb-4">
          <ErrorState message={error} onRetry={loadQueries} />
        </div>
      ) : null}

      {loading ? <LoadingState label="Loading completed query results…" /> : null}

      {!loading ? (
        <div className="grid gap-6 lg:grid-cols-12">
          <form
            onSubmit={handleRun}
            className="space-y-4 rounded-lg border border-slate-200 bg-white p-5 lg:col-span-5"
          >
            <div className="flex items-center gap-2 border-b border-slate-100 pb-3">
              <BarChart3 className="h-4 w-4 text-violet-700" aria-hidden="true" />
              <h2 className="text-sm font-semibold text-slate-900">Run Approved Analysis</h2>
            </div>

            <label className="block text-xs">
              <span className="font-semibold text-slate-700">Source Query Execution *</span>
              <select
                required
                value={queryId}
                onChange={(e) => setQueryId(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-2 text-xs focus:border-cyan-600 focus:outline-none"
              >
                {queries.length === 0 ? (
                  <option value="">No completed queries with rows</option>
                ) : null}
                {queries.map((q) => (
                  <option key={q.id} value={q.id}>
                    {q.row_count} rows — {truncateText(q.sql_text, 60)}
                  </option>
                ))}
              </select>
            </label>

            <label className="block text-xs">
              <span className="font-semibold text-slate-700">Approved Statistical / ML Tool *</span>
              <select
                value={toolName}
                onChange={(e) => setToolName(e.target.value as AnalysisToolName)}
                className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-2 text-xs focus:border-cyan-600 focus:outline-none"
              >
                {APPROVED_TOOLS.map((t) => (
                  <option key={t.value} value={t.value}>
                    {t.label}
                  </option>
                ))}
              </select>
            </label>

            <label className="block text-xs">
              <span className="font-semibold text-slate-700">Parameters (JSON)</span>
              <textarea
                rows={4}
                value={paramsJson}
                onChange={(e) => setParamsJson(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 px-3 py-2 font-mono text-xs focus:border-cyan-600 focus:outline-none"
              />
            </label>

            <button
              type="submit"
              disabled={running || !queryId}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-md bg-[#0B1120] px-4 py-2 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />
              {running ? "Running Analysis…" : "Run Statistical Analysis"}
            </button>
          </form>

          <div className="lg:col-span-7">
            {result ? (
              <StatisticalAnalysisPanel analysis={result} />
            ) : (
              <EmptyState
                title="No analysis run yet"
                description="Select a completed QueryExecution and one of the 9 approved statistical or ML tools to inspect reproducible outputs and limitations."
              />
            )}
          </div>
        </div>
      ) : null}
    </div>
  );
}
