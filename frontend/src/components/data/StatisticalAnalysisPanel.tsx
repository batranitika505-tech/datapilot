import { AlertTriangle, BarChart3 } from "lucide-react";
import { StatusBadge } from "@/components/ui/StatusBadge";
import type { AnalysisRunResponse } from "@/lib/api/types";
import { formatDateTime, formatNumber } from "@/lib/format";

export function StatisticalAnalysisPanel({ analysis }: { analysis: AnalysisRunResponse }) {
  const resultEntries = Object.entries(analysis.result ?? {});

  return (
    <div className="space-y-4 rounded-lg border border-slate-200 bg-white p-5">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-3">
        <div className="flex items-start gap-2.5">
          <div className="rounded-md bg-violet-50 p-2 text-violet-700">
            <BarChart3 className="h-4 w-4" aria-hidden="true" />
          </div>
          <div>
            <h3 className="text-sm font-semibold text-slate-900">
              {analysis.tool_name.replace(/_/g, " ")}
            </h3>
            <p className="mt-0.5 text-xs text-slate-600">
              Method: <span className="font-mono font-medium text-slate-800">{analysis.method}</span>{" "}
              &middot; Sample size: <span className="font-mono font-medium">{analysis.sample_size}</span>{" "}
              &middot; Missing values: <span className="font-mono">{analysis.missing_value_policy}</span>
            </p>
          </div>
        </div>
        <StatusBadge status={analysis.status} />
      </div>

      {analysis.error_message ? (
        <div className="rounded-md border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800">
          {analysis.error_message}
        </div>
      ) : null}

      {analysis.input_columns.length > 0 ? (
        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          <span className="font-medium text-slate-600">Input columns:</span>
          {analysis.input_columns.map((col) => (
            <span
              key={col}
              className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-[11px] text-slate-800"
            >
              {col}
            </span>
          ))}
        </div>
      ) : null}

      {resultEntries.length > 0 ? (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {resultEntries.map(([key, value]) => (
            <div key={key} className="rounded-md border border-slate-200 bg-slate-50/70 p-3">
              <div className="text-[11px] font-medium text-slate-500 uppercase">
                {key.replace(/_/g, " ")}
              </div>
              <div className="mt-1 font-mono text-xs break-words text-slate-900">
                {typeof value === "object" && value !== null
                  ? JSON.stringify(value, null, 2)
                  : formatNumber(value)}
              </div>
            </div>
          ))}
        </div>
      ) : null}

      <div className="rounded-md border border-amber-200 bg-amber-50/70 px-3.5 py-2.5 text-xs text-amber-900">
        <div className="flex items-start gap-2">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-600" aria-hidden="true" />
          <div>
            <span className="font-semibold">Analytical Discipline:</span> Statistical associations,
            correlations, and detected anomalies do not by themselves establish causation.
            {analysis.limitations.length > 0 ? ` ${analysis.limitations.join(" ")}` : ""}
          </div>
        </div>
      </div>

      <div className="flex flex-wrap gap-4 text-[11px] text-slate-500">
        <span className="font-mono">Analysis ID: {analysis.analysis_id}</span>
        {analysis.random_seed !== null ? (
          <span className="font-mono">Seed: {analysis.random_seed}</span>
        ) : null}
        <span>Created: {formatDateTime(analysis.created_at)}</span>
      </div>
    </div>
  );
}
