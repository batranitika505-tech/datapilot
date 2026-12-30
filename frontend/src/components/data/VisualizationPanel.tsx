"use client";

import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { AlertCircle, Info } from "lucide-react";
import { EmptyState } from "@/components/ui/StateViews";
import type { VisualizationResponse } from "@/lib/api/types";
import { formatNumber } from "@/lib/format";

const SERIES_COLORS = ["#0891b2", "#6d28d9", "#059669"];

export function VisualizationPanel({
  visualization,
}: {
  visualization: VisualizationResponse | null | undefined;
}) {
  if (!visualization) {
    return (
      <EmptyState
        title="No visualization metadata"
        description="The backend did not attach visualization metadata to this result."
      />
    );
  }

  if (visualization.status !== "available" || visualization.chart_type === "table" || !visualization.data.length) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-5">
        <div className="flex items-start gap-3">
          <Info className="mt-0.5 h-5 w-5 shrink-0 text-slate-500" aria-hidden="true" />
          <div>
            <h3 className="text-sm font-semibold text-slate-900">
              {visualization.title || "Tabular View Recommended"}
            </h3>
            <p className="mt-1 text-xs leading-relaxed text-slate-600">
              {visualization.fallback_reason ||
                visualization.methodology?.selection_reason ||
                "A chart was not generated because the result shape is better represented as a table."}
            </p>
          </div>
        </div>
      </div>
    );
  }

  const xKey = visualization.x_axis?.column ?? Object.keys(visualization.data[0] ?? {})[0] ?? "x";
  const series =
    visualization.series.length > 0
      ? visualization.series
      : visualization.y_axis
        ? [{ key: visualization.y_axis.column, label: visualization.y_axis.label, data_type: visualization.y_axis.data_type }]
        : [];

  return (
    <div className="space-y-4 rounded-lg border border-slate-200 bg-white p-5">
      <div className="flex flex-col gap-1 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h3 className="text-sm font-semibold text-slate-900">{visualization.title}</h3>
          {visualization.description ? (
            <p className="mt-0.5 text-xs text-slate-600">{visualization.description}</p>
          ) : null}
        </div>
        <span className="inline-flex w-fit rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700 uppercase">
          {visualization.chart_type}
        </span>
      </div>

      {visualization.pattern_summary ? (
        <p className="rounded-md border border-cyan-100 bg-cyan-50/60 px-3 py-2 text-xs text-slate-700">
          {visualization.pattern_summary}
        </p>
      ) : null}

      <div className="h-80 w-full">
        <ResponsiveContainer width="100%" height="100%">
          {visualization.chart_type === "line" ? (
            <LineChart data={visualization.data} margin={{ top: 10, right: 20, left: 10, bottom: 20 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis
                dataKey={xKey}
                tick={{ fontSize: 11, fill: "#475569" }}
                label={
                  visualization.x_axis
                    ? { value: visualization.x_axis.label, position: "insideBottom", offset: -12, fontSize: 11 }
                    : undefined
                }
              />
              <YAxis
                tick={{ fontSize: 11, fill: "#475569" }}
                tickFormatter={(v) => formatNumber(v)}
                label={
                  visualization.y_axis
                    ? { value: visualization.y_axis.label, angle: -90, position: "insideLeft", fontSize: 11 }
                    : undefined
                }
              />
              <Tooltip formatter={(val) => formatNumber(val)} />
              {series.length > 1 ? <Legend /> : null}
              {series.map((s, idx) => (
                <Line
                  key={s.key}
                  type="monotone"
                  dataKey={s.key}
                  name={s.label}
                  stroke={SERIES_COLORS[idx % SERIES_COLORS.length]}
                  strokeWidth={2}
                  dot={{ r: 3 }}
                />
              ))}
            </LineChart>
          ) : visualization.chart_type === "scatter" ? (
            <ScatterChart margin={{ top: 10, right: 20, left: 10, bottom: 20 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis
                type="number"
                dataKey={xKey}
                name={visualization.x_axis?.label ?? xKey}
                tick={{ fontSize: 11, fill: "#475569" }}
                tickFormatter={(v) => formatNumber(v)}
              />
              <YAxis
                type="number"
                dataKey={series[0]?.key ?? "y"}
                name={series[0]?.label ?? "Value"}
                tick={{ fontSize: 11, fill: "#475569" }}
                tickFormatter={(v) => formatNumber(v)}
              />
              <Tooltip cursor={{ strokeDasharray: "3 3" }} formatter={(val) => formatNumber(val)} />
              <Scatter
                name={visualization.title}
                data={visualization.data}
                fill={SERIES_COLORS[0]}
              />
            </ScatterChart>
          ) : (
            <BarChart data={visualization.data} margin={{ top: 10, right: 20, left: 10, bottom: 20 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis
                dataKey={xKey}
                tick={{ fontSize: 11, fill: "#475569" }}
                label={
                  visualization.x_axis
                    ? { value: visualization.x_axis.label, position: "insideBottom", offset: -12, fontSize: 11 }
                    : undefined
                }
              />
              <YAxis
                tick={{ fontSize: 11, fill: "#475569" }}
                tickFormatter={(v) => formatNumber(v)}
                label={
                  visualization.y_axis
                    ? { value: visualization.y_axis.label, angle: -90, position: "insideLeft", fontSize: 11 }
                    : undefined
                }
              />
              <Tooltip formatter={(val) => formatNumber(val)} />
              {series.length > 1 ? <Legend /> : null}
              {series.map((s, idx) => (
                <Bar
                  key={s.key}
                  dataKey={s.key}
                  name={s.label}
                  fill={SERIES_COLORS[idx % SERIES_COLORS.length]}
                  radius={[3, 3, 0, 0]}
                />
              ))}
            </BarChart>
          )}
        </ResponsiveContainer>
      </div>

      {/* Methodology & Provenance */}
      <div className="rounded-md border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs text-slate-600">
        <div className="font-semibold text-slate-800">Visualization Methodology &amp; Provenance</div>
        <div className="mt-1 grid gap-1 sm:grid-cols-2">
          <div>Selection: {visualization.methodology.selection_reason}</div>
          <div>Null handling: {visualization.methodology.null_handling}</div>
          {visualization.methodology.source_query_execution_id ? (
            <div className="font-mono text-[11px]">
              Source Query ID: {visualization.methodology.source_query_execution_id}
            </div>
          ) : null}
        </div>
        {visualization.limitations.length > 0 ? (
          <div className="mt-2 flex items-start gap-1.5 text-amber-800">
            <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{visualization.limitations.join(" ")}</span>
          </div>
        ) : null}
      </div>
    </div>
  );
}
