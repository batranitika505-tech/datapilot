"use client";

import { useCallback, useEffect, useState } from "react";
import { Clock, RotateCw } from "lucide-react";
import { ResultsTable } from "@/components/data/ResultsTable";
import { SQLViewer } from "@/components/data/SQLViewer";
import { VisualizationPanel } from "@/components/data/VisualizationPanel";
import { PageHeader } from "@/components/layout/PageHeader";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/StateViews";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { getQueryDetail, listQueryHistory, rerunQuery, type SQLParamScalar } from "@/lib/api/queries";
import type { QueryExecutionResponse, QueryHistoryItem } from "@/lib/api/types";
import { formatDateTime, formatDurationMs, truncateText } from "@/lib/format";

export default function QueryHistoryPage() {
  const [items, setItems] = useState<QueryHistoryItem[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [sourceFilter, setSourceFilter] = useState<string>("");
  const [selected, setSelected] = useState<QueryExecutionResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [rerunning, setRerunning] = useState(false);
  const [rerunParamsText, setRerunParamsText] = useState("[]");
  const [rerunParamError, setRerunParamError] = useState<string | null>(null);
  const [rerunSuccess, setRerunSuccess] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadHistory = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await listQueryHistory({
        status: statusFilter || undefined,
        query_source: sourceFilter || undefined,
        limit: 50,
        offset: 0,
      });
      setItems(res.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load query history.");
    } finally {
      setLoading(false);
    }
  }, [statusFilter, sourceFilter]);

  useEffect(() => {
    void loadHistory();
  }, [loadHistory]);

  const handleOpenQuery = async (queryId: string) => {
    setDetailLoading(true);
    setError(null);
    setRerunParamError(null);
    setRerunSuccess(null);
    setRerunParamsText("[]");
    try {
      const detail = await getQueryDetail(queryId);
      setSelected(detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load query detail.");
    } finally {
      setDetailLoading(false);
    }
  };

  const handleRerun = async () => {
    if (!selected || rerunning) return;
    setError(null);
    setRerunParamError(null);
    setRerunSuccess(null);

    let parsedParams: SQLParamScalar[] | undefined;
    if (selected.rerun_eligibility?.requires_parameters) {
      const raw = rerunParamsText.trim();
      if (!raw) {
        setRerunParamError("Parameters JSON array is required for this query.");
        return;
      }
      let parsed: unknown;
      try {
        parsed = JSON.parse(raw);
      } catch {
        setRerunParamError("Parameters must be valid JSON (e.g. [\"Q1\", 100]).");
        return;
      }
      if (!Array.isArray(parsed) || parsed.length === 0) {
        setRerunParamError("Provide a non-empty JSON array of scalar parameters.");
        return;
      }
      const validScalars = parsed.every(
        (v) => v === null || typeof v === "string" || typeof v === "number" || typeof v === "boolean"
      );
      if (!validScalars) {
        setRerunParamError("Each parameter must be a string, number, boolean, or null.");
        return;
      }
      parsedParams = parsed as SQLParamScalar[];
    }

    setRerunning(true);
    try {
      const child = await rerunQuery(
        selected.id,
        parsedParams ? { parameters: parsedParams } : undefined
      );
      setSelected(child);
      setRerunSuccess(`Rerun completed as execution ${child.id.slice(0, 8)} (${child.row_count} rows).`);
      await loadHistory();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Safe rerun failed.");
    } finally {
      setRerunning(false);
    }
  };

  return (
    <div>
      <PageHeader
        title="Query History & Provenance"
        description="Reopen historical SQL executions without mutating past records, inspect schema fingerprints and snapshots, and trigger safe revalidated reruns."
      />

      {error ? (
        <div className="mb-4">
          <ErrorState message={error} onRetry={loadHistory} />
        </div>
      ) : null}

      <div className="mb-4 flex flex-wrap gap-3">
        <select
          aria-label="Filter by status"
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs"
        >
          <option value="">All statuses</option>
          <option value="completed">Completed</option>
          <option value="failed">Failed</option>
        </select>

        <select
          aria-label="Filter by source"
          value={sourceFilter}
          onChange={(e) => setSourceFilter(e.target.value)}
          className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs"
        >
          <option value="">All sources</option>
          <option value="nl_sql">NL-to-SQL</option>
          <option value="manual">Manual SQL</option>
        </select>
      </div>

      {loading ? <LoadingState label="Loading query history…" /> : null}

      {!loading ? (
        <div className="grid gap-6 lg:grid-cols-12">
          <div className="space-y-2 lg:col-span-5">
            {items.length === 0 ? (
              <EmptyState
                title="No query executions match"
                description="Execute a query or run an investigation to record immutable SQL provenance."
              />
            ) : (
              items.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => handleOpenQuery(item.id)}
                  className={`block w-full rounded-lg border p-3.5 text-left transition-colors ${
                    selected?.id === item.id
                      ? "border-cyan-500 bg-cyan-50/30"
                      : "border-slate-200 bg-white hover:border-slate-300"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-slate-500">
                      <Clock className="h-3 w-3" aria-hidden="true" />
                      {formatDateTime(item.created_at)}
                    </span>
                    <StatusBadge status={item.status} />
                  </div>
                  <div className="mt-1.5 font-mono text-xs text-slate-900">
                    {truncateText(item.sql_text, 90)}
                  </div>
                  <div className="mt-1 text-[11px] text-slate-500">
                    {item.row_count} rows &middot; {formatDurationMs(item.duration_ms)} &middot;{" "}
                    {item.query_source}
                  </div>
                </button>
              ))
            )}
          </div>

          <div className="space-y-4 lg:col-span-7">
            {detailLoading ? <LoadingState label="Loading historical snapshot…" /> : null}
            {!detailLoading && !selected ? (
              <EmptyState
                title="Select a query execution"
                description="Inspect stored SQL, result snapshots, schema fingerprints, and rerun eligibility."
              />
            ) : null}

            {!detailLoading && selected ? (
              <div className="space-y-4">
                <div className="rounded-lg border border-slate-200 bg-white p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h2 className="text-sm font-semibold text-slate-900">
                        Execution Provenance
                      </h2>
                      <p className="font-mono text-[11px] text-slate-500">
                        ID: {selected.id}
                        {selected.parent_execution_id
                          ? ` · Rerun of ${selected.parent_execution_id.slice(0, 8)}`
                          : ""}
                      </p>
                    </div>
                    {selected.rerun_eligibility?.eligible ? (
                      <button
                        type="button"
                        disabled={rerunning}
                        onClick={handleRerun}
                        className="inline-flex items-center gap-1.5 rounded-md bg-[#0B1120] px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                      >
                        <RotateCw
                          className={`h-3.5 w-3.5 text-cyan-400 ${rerunning ? "animate-spin" : ""}`}
                          aria-hidden="true"
                        />
                        {rerunning ? "Re-running…" : "Safe Rerun"}
                      </button>
                    ) : (
                      <span className="text-xs text-amber-800">
                        {selected.rerun_eligibility?.reason || "Rerun unavailable"}
                      </span>
                    )}
                  </div>

                  {selected.rerun_eligibility?.requires_parameters ? (
                    <div className="mt-3 rounded-md border border-slate-200 bg-slate-50 p-3">
                      <label className="block text-xs">
                        <span className="font-semibold text-slate-800">
                          SQL Parameters Required (JSON array of {selected.parameter_count || "N"} scalar
                          value{selected.parameter_count === 1 ? "" : "s"})
                        </span>
                        <input
                          type="text"
                          value={rerunParamsText}
                          onChange={(e) => {
                            setRerunParamsText(e.target.value);
                            setRerunParamError(null);
                          }}
                          placeholder='e.g. ["Q1", 100]'
                          className="mt-1.5 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs focus:border-cyan-600 focus:outline-none"
                        />
                      </label>
                      {rerunParamError ? (
                        <p role="alert" className="mt-1.5 text-xs text-rose-700">
                          {rerunParamError}
                        </p>
                      ) : null}
                    </div>
                  ) : null}

                  {rerunSuccess ? (
                    <div
                      role="status"
                      className="mt-3 rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900"
                    >
                      {rerunSuccess}
                    </div>
                  ) : null}

                  <div className="mt-3 grid gap-2 text-xs text-slate-600 sm:grid-cols-2">
                    <div>
                      <span className="font-medium text-slate-800">Schema Fingerprint:</span>{" "}
                      <span className="font-mono">
                        {selected.schema_fingerprint ?? "Not recorded"}
                      </span>
                    </div>
                    <div>
                      <span className="font-medium text-slate-800">Target:</span>{" "}
                      {selected.target_type}
                    </div>
                  </div>
                  {selected.schema_snapshot_note ? (
                    <p className="mt-2 text-[11px] text-slate-500">
                      {selected.schema_snapshot_note}
                    </p>
                  ) : null}
                </div>

                <SQLViewer
                  sql={selected.executed_sql || selected.sql_text}
                  status={selected.status}
                  queryExecutionId={selected.id}
                  durationMs={selected.duration_ms}
                  rowCount={selected.row_count}
                  truncated={selected.truncated}
                  title="Historical SQL"
                />

                <ResultsTable
                  columns={selected.columns}
                  rows={selected.rows}
                  rowCount={selected.row_count}
                  truncated={selected.truncated}
                  sourceLabel="Stored historical result snapshot"
                />

                <VisualizationPanel visualization={selected.visualization} />
              </div>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}
