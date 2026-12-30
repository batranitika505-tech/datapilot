"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import {
  ArrowRight,
  Compass,
  Database,
  FileText,
  FileSpreadsheet,
  Plus,
} from "lucide-react";
import { PageHeader } from "@/components/layout/PageHeader";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/StateViews";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { listConnections } from "@/lib/api/connections";
import { listDatasets } from "@/lib/api/datasets";
import { listDocuments } from "@/lib/api/documents";
import { listInvestigations } from "@/lib/api/investigations";
import { listQueryHistory } from "@/lib/api/queries";
import { getHealthDb } from "@/lib/api/system";
import type {
  ConnectionResponse,
  DatasetSummary,
  DocumentResponse,
  HealthResponse,
  InvestigationResponse,
  QueryHistoryItem,
} from "@/lib/api/types";
import { formatDateTime, formatDurationMs, truncateText } from "@/lib/format";

export default function OverviewPage() {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [connections, setConnections] = useState<ConnectionResponse[]>([]);
  const [datasets, setDatasets] = useState<DatasetSummary[]>([]);
  const [documents, setDocuments] = useState<DocumentResponse[]>([]);
  const [investigations, setInvestigations] = useState<InvestigationResponse[]>([]);
  const [queries, setQueries] = useState<QueryHistoryItem[]>([]);

  const loadOverview = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [h, conns, dsets, docs, invs, qhist] = await Promise.all([
        getHealthDb(),
        listConnections(),
        listDatasets(),
        listDocuments(20, 0),
        listInvestigations(10, 0),
        listQueryHistory({ limit: 8, offset: 0 }),
      ]);
      setHealth(h);
      setConnections(conns);
      setDatasets(dsets);
      setDocuments(docs.items);
      setInvestigations(invs.items);
      setQueries(qhist.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load workspace overview.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  return (
    <div>
      <PageHeader
        title="Workspace Overview"
        description="Real-time inventory of connected PostgreSQL sources, ingested datasets, indexed documents, and recent investigations."
        actions={
          <>
            <Link
              href="/data-sources"
              className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              <Database className="h-3.5 w-3.5" aria-hidden="true" />
              Connect Database / CSV
            </Link>
            <Link
              href="/documents"
              className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              <FileText className="h-3.5 w-3.5" aria-hidden="true" />
              Upload Document
            </Link>
            <Link
              href="/investigations"
              className="inline-flex items-center gap-1.5 rounded-md bg-[#0B1120] px-3.5 py-2 text-xs font-medium text-white hover:bg-slate-800"
            >
              <Plus className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />
              Start Investigation
            </Link>
          </>
        }
      />

      {loading ? <LoadingState label="Loading workspace inventory from backend…" /> : null}
      {!loading && error ? <ErrorState message={error} onRetry={loadOverview} /> : null}

      {!loading && !error ? (
        <div className="space-y-6">
          {/* Real Inventory Summary */}
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <div className="rounded-lg border border-slate-200 bg-white p-4">
              <div className="flex items-center justify-between text-xs font-medium text-slate-500">
                <span>PostgreSQL Connections</span>
                <Database className="h-4 w-4 text-cyan-600" aria-hidden="true" />
              </div>
              <div className="mt-2 text-2xl font-semibold text-slate-900">{connections.length}</div>
              <div className="mt-1 text-xs text-slate-500">
                Backend DB: <span className="font-medium text-slate-700">{health?.status ?? "unknown"}</span>
              </div>
            </div>

            <div className="rounded-lg border border-slate-200 bg-white p-4">
              <div className="flex items-center justify-between text-xs font-medium text-slate-500">
                <span>CSV Datasets</span>
                <FileSpreadsheet className="h-4 w-4 text-violet-600" aria-hidden="true" />
              </div>
              <div className="mt-2 text-2xl font-semibold text-slate-900">{datasets.length}</div>
              <div className="mt-1 text-xs text-slate-500">Uploaded &amp; profiled datasets</div>
            </div>

            <div className="rounded-lg border border-slate-200 bg-white p-4">
              <div className="flex items-center justify-between text-xs font-medium text-slate-500">
                <span>Indexed Documents</span>
                <FileText className="h-4 w-4 text-cyan-600" aria-hidden="true" />
              </div>
              <div className="mt-2 text-2xl font-semibold text-slate-900">{documents.length}</div>
              <div className="mt-1 text-xs text-slate-500">
                {documents.filter((d) => d.status === "ready").length} ready for pgvector RAG
              </div>
            </div>

            <div className="rounded-lg border border-slate-200 bg-white p-4">
              <div className="flex items-center justify-between text-xs font-medium text-slate-500">
                <span>Investigations</span>
                <Compass className="h-4 w-4 text-violet-600" aria-hidden="true" />
              </div>
              <div className="mt-2 text-2xl font-semibold text-slate-900">
                {investigations.length}
              </div>
              <div className="mt-1 text-xs text-slate-500">
                {queries.length} recent SQL executions listed
              </div>
            </div>
          </div>

          <div className="grid gap-6 lg:grid-cols-3">
            {/* Recent Investigations */}
            <section className="rounded-lg border border-slate-200 bg-white lg:col-span-2">
              <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
                <h2 className="text-sm font-semibold text-slate-900">Recent Investigations</h2>
                <Link
                  href="/investigations"
                  className="inline-flex items-center gap-1 text-xs font-medium text-cyan-700 hover:text-cyan-800"
                >
                  View all
                  <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                </Link>
              </div>
              {investigations.length === 0 ? (
                <div className="p-5">
                  <EmptyState
                    title="No investigations yet"
                    description="Connect a PostgreSQL database or upload documents, then start your first evidence-driven investigation."
                    action={
                      <Link
                        href="/investigations"
                        className="inline-flex items-center gap-1.5 rounded-md bg-[#0B1120] px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
                      >
                        Start Investigation
                      </Link>
                    }
                  />
                </div>
              ) : (
                <ul className="divide-y divide-slate-100">
                  {investigations.map((inv) => (
                    <li key={inv.id} className="px-5 py-3.5 hover:bg-slate-50/70">
                      <Link href={`/investigations/${inv.id}`} className="block">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="text-sm font-medium text-slate-900">
                            {truncateText(inv.original_question || inv.title, 110)}
                          </span>
                          <StatusBadge status={inv.status} />
                        </div>
                        <div className="mt-1 flex flex-wrap items-center gap-3 text-xs text-slate-500">
                          <span>Created {formatDateTime(inv.created_at)}</span>
                          <span>{inv.query_count} linked queries</span>
                          {inv.connection_id ? (
                            <span className="font-mono text-[11px]">
                              Conn: {inv.connection_id.slice(0, 8)}
                            </span>
                          ) : null}
                        </div>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            {/* Connections & Recent SQL Activity */}
            <div className="space-y-6">
              <section className="rounded-lg border border-slate-200 bg-white">
                <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3">
                  <h2 className="text-sm font-semibold text-slate-900">Database Connections</h2>
                  <Link
                    href="/data-sources"
                    className="text-xs font-medium text-cyan-700 hover:text-cyan-800"
                  >
                    Manage
                  </Link>
                </div>
                {connections.length === 0 ? (
                  <p className="px-4 py-6 text-xs text-slate-500">
                    No external PostgreSQL connections registered yet.
                  </p>
                ) : (
                  <ul className="divide-y divide-slate-100">
                    {connections.slice(0, 5).map((conn) => (
                      <li key={conn.id} className="flex items-center justify-between px-4 py-2.5">
                        <div className="min-w-0">
                          <div className="truncate text-xs font-medium text-slate-900">
                            {conn.name}
                          </div>
                          <div className="truncate font-mono text-[11px] text-slate-500">
                            {conn.host}:{conn.port}/{conn.database_name}
                          </div>
                        </div>
                        <StatusBadge status={conn.status} />
                      </li>
                    ))}
                  </ul>
                )}
              </section>

              <section className="rounded-lg border border-slate-200 bg-white">
                <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3">
                  <h2 className="text-sm font-semibold text-slate-900">Recent Query History</h2>
                  <Link
                    href="/history"
                    className="text-xs font-medium text-cyan-700 hover:text-cyan-800"
                  >
                    History
                  </Link>
                </div>
                {queries.length === 0 ? (
                  <p className="px-4 py-6 text-xs text-slate-500">No SQL executions recorded yet.</p>
                ) : (
                  <ul className="divide-y divide-slate-100">
                    {queries.slice(0, 5).map((q) => (
                      <li key={q.id} className="px-4 py-2.5">
                        <div className="flex items-center justify-between gap-2">
                          <span className="truncate font-mono text-[11px] text-slate-800">
                            {truncateText(q.sql_text, 56)}
                          </span>
                          <StatusBadge status={q.status} />
                        </div>
                        <div className="mt-1 text-[11px] text-slate-500">
                          {q.row_count} rows &middot; {formatDurationMs(q.duration_ms)}
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
