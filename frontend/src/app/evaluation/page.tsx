"use client";

import { useEffect, useState } from "react";
import {
  compareEvaluationRuns,
  listEvaluationReports,
  type BaselineComparison,
  type EvaluationRunSummary,
  type EvaluationStatusBadge,
} from "@/lib/api/evaluation";

function badgeLabel(badge: EvaluationStatusBadge) {
  switch (badge) {
    case "live_passed":
      return { text: "Live Passed", cls: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30" };
    case "live_quota_interrupted":
      return { text: "Live Quota-Interrupted", cls: "bg-amber-500/15 text-amber-300 border-amber-500/30" };
    case "live_failed":
      return { text: "Live Failed", cls: "bg-rose-500/15 text-rose-300 border-rose-500/30" };
    case "mock_deterministic":
      return { text: "Mock Deterministic", cls: "bg-slate-500/15 text-slate-300 border-slate-500/30" };
  }
}

function fmtPct(pct: number | null | undefined): string {
  return pct === null || pct === undefined ? "—" : `${pct.toFixed(1)}%`;
}

export default function EvaluationPage() {
  const [runs, setRuns] = useState<EvaluationRunSummary[]>([]);
  const [selectedId, setSelectedId] = useState<string>("");
  const [baselineId, setBaselineId] = useState<string>("");
  const [compareId, setCompareId] = useState<string>("");
  const [comparison, setComparison] = useState<BaselineComparison | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [compareError, setCompareError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    listEvaluationReports()
      .then((res) => {
        if (!active) return;
        setRuns(res.reports);
        if (res.reports.length > 0) {
          setSelectedId(res.reports[0].report.run_id);
          setCompareId(res.reports[0].report.run_id);
          setBaselineId(res.reports[res.reports.length > 1 ? 1 : 0].report.run_id);
        }
      })
      .catch((err) => {
        if (!active) return;
        setError(err instanceof Error ? err.message : "Failed to load evaluation reports.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const selected = runs.find((r) => r.report.run_id === selectedId) ?? runs[0] ?? null;

  async function handleCompare() {
    if (!baselineId || !compareId) return;
    setCompareError(null);
    try {
      const res = await compareEvaluationRuns(baselineId, compareId);
      setComparison(res);
    } catch (err) {
      setCompareError(err instanceof Error ? err.message : "Comparison failed.");
    }
  }

  return (
    <div className="space-y-6">
      <header className="flex flex-col gap-2 md:flex-row md:items-end md:justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-100">
            Evaluation &amp; Benchmark Reliability
          </h1>
          <p className="text-sm text-slate-400">
            Inspect persisted live Gemini and deterministic mock benchmark runs, SQL/AST/RAG metrics, quota-blocked cases, and run-to-run comparisons.
          </p>
        </div>
        <div className="rounded-lg border border-slate-800 bg-slate-900/70 px-3 py-2 text-xs text-slate-300">
          Historical Live Baseline: <span className="font-mono text-emerald-300">eval_03688d9f1028</span> (28/30 · 93.33%)
        </div>
      </header>

      {loading && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-6 text-sm text-slate-400">
          Loading evaluation reports...
        </div>
      )}

      {error && (
        <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-950/30 p-4 text-sm text-rose-200">
          {error}
        </div>
      )}

      {!loading && !error && runs.length === 0 && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-6 text-sm text-slate-400">
          No persisted benchmark reports were found in <code>docs/evaluation/benchmark_results/</code>.
        </div>
      )}

      {runs.length > 0 && selected && (
        <>
          <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
            <h2 className="mb-3 text-sm font-medium text-slate-200">Persisted Benchmark Runs ({runs.length})</h2>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs text-slate-300">
                <thead className="border-b border-slate-800 text-slate-400">
                  <tr>
                    <th className="py-2 pr-3">Run ID</th>
                    <th className="py-2 pr-3">Classification</th>
                    <th className="py-2 pr-3">Provider / Model</th>
                    <th className="py-2 pr-3">Pass / Fail / Uneval</th>
                    <th className="py-2 pr-3">Completion</th>
                    <th className="py-2 pr-3">Mean Latency</th>
                    <th className="py-2">Cost (USD)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {runs.map((item) => {
                    const r = item.report;
                    const badge = badgeLabel(item.status_badge);
                    const isActive = r.run_id === selected.report.run_id;
                    return (
                      <tr
                        key={r.run_id}
                        onClick={() => setSelectedId(r.run_id)}
                        className={`cursor-pointer transition-colors ${isActive ? "bg-indigo-500/10" : "hover:bg-slate-800/40"}`}
                      >
                        <td className="py-2 pr-3 font-mono text-slate-100">{r.run_id}</td>
                        <td className="py-2 pr-3">
                          <span className={`inline-flex rounded-full border px-2 py-0.5 text-[11px] font-medium ${badge.cls}`}>
                            {badge.text}
                          </span>
                        </td>
                        <td className="py-2 pr-3">
                          {r.provider} / {r.model ?? "—"}
                        </td>
                        <td className="py-2 pr-3 font-mono">
                          {r.passed_cases} / {r.failed_cases} / {r.unevaluable_cases}
                        </td>
                        <td className="py-2 pr-3">{fmtPct(r.investigation_completion_rate.percentage)}</td>
                        <td className="py-2 pr-3">{r.latency.mean_ms.toFixed(1)} ms</td>
                        <td className="py-2 font-mono">
                          {r.token_usage.estimated_cost_usd !== null ? `$${r.token_usage.estimated_cost_usd.toFixed(5)}` : "—"}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>

          <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
              <div className="text-xs text-slate-400">SQL Execution / Tolerance / AST</div>
              <div className="mt-1 text-lg font-semibold text-slate-100">
                {fmtPct(selected.report.sql_execution_success.percentage)} · {fmtPct(selected.report.sql_tolerance_match.percentage)} · {fmtPct(selected.report.ast_structural_match.percentage)}
              </div>
              <div className="mt-1 text-xs text-slate-400">
                Exact SQL: {fmtPct(selected.report.sql_exact_match.percentage)}
              </div>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
              <div className="text-xs text-slate-400">RAG Precision@K / Recall@K / MRR</div>
              <div className="mt-1 text-lg font-semibold text-slate-100">
                {selected.report.retrieval_precision_at_k?.toFixed(2) ?? "—"} · {selected.report.retrieval_recall_at_k?.toFixed(2) ?? "—"} · {selected.report.retrieval_mrr?.toFixed(2) ?? "—"}
              </div>
              <div className="mt-1 text-xs text-slate-400">
                Citations: {fmtPct(selected.report.citation_validity_rate.percentage)} · Faithfulness: {fmtPct(selected.report.deterministic_faithfulness_rate.percentage)}
              </div>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
              <div className="text-xs text-slate-400">Charts &amp; Security Rejection</div>
              <div className="mt-1 text-lg font-semibold text-slate-100">
                {fmtPct(selected.report.chart_correctness_rate.percentage)} · {fmtPct(selected.report.security_rejection_rate.percentage)}
              </div>
              <div className="mt-1 text-xs text-slate-400">
                Version: {selected.report.benchmark_version} ({selected.report.commit_sha})
              </div>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
              <div className="text-xs text-slate-400">Latency &amp; Token Usage</div>
              <div className="mt-1 text-lg font-semibold text-slate-100">
                p95 {selected.report.latency.p95_ms?.toFixed(0) ?? "—"} ms
              </div>
              <div className="mt-1 text-xs text-slate-400">
                Tokens: {selected.report.token_usage.total_tokens.toLocaleString()}
              </div>
            </div>
          </section>

          {Object.keys(selected.report.failure_breakdown).length > 0 && (
            <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
              <h2 className="mb-2 text-sm font-medium text-slate-200">Failure &amp; Provider Error Breakdown</h2>
              <div className="flex flex-wrap gap-2">
                {Object.entries(selected.report.failure_breakdown).map(([cat, count]) => (
                  <span
                    key={cat}
                    className="rounded-md border border-slate-700 bg-slate-800/70 px-2.5 py-1 text-xs text-slate-200"
                  >
                    {cat}: <span className="font-mono font-semibold">{count}</span>
                  </span>
                ))}
              </div>
            </section>
          )}

          <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3">
            <h2 className="text-sm font-medium text-slate-200">Compare Benchmark Runs</h2>
            <div className="flex flex-wrap items-center gap-3">
              <select
                aria-label="Baseline run"
                value={baselineId}
                onChange={(e) => setBaselineId(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-100"
              >
                {runs.map((r) => (
                  <option key={r.report.run_id} value={r.report.run_id}>
                    {r.report.run_id} ({r.report.mode})
                  </option>
                ))}
              </select>
              <span className="text-xs text-slate-400">vs</span>
              <select
                aria-label="Target run"
                value={compareId}
                onChange={(e) => setCompareId(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-100"
              >
                {runs.map((r) => (
                  <option key={r.report.run_id} value={r.report.run_id}>
                    {r.report.run_id} ({r.report.mode})
                  </option>
                ))}
              </select>
              <button
                type="button"
                onClick={handleCompare}
                className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500"
              >
                Compare Runs
              </button>
            </div>
            {compareError && <p className="text-xs text-rose-300">{compareError}</p>}
            {comparison && (
              <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3 text-xs text-slate-300 space-y-1">
                <p className="text-slate-200">{comparison.summary_note}</p>
                <p>
                  Improved: <span className="font-mono text-emerald-300">{comparison.improved_cases.length}</span> ·
                  Regressed: <span className="font-mono text-rose-300">{comparison.regressed_cases.length}</span> ·
                  Unchanged Passed: <span className="font-mono">{comparison.unchanged_passed.length}</span> ·
                  Unchanged Failed: <span className="font-mono">{comparison.unchanged_failed.length}</span>
                </p>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
