"use client";

import { useCallback, useEffect, useState } from "react";
import { PageHeader } from "@/components/layout/PageHeader";
import { ConnectionManagerPanel } from "@/components/sources/ConnectionManagerPanel";
import { DatasetManagerPanel } from "@/components/sources/DatasetManagerPanel";
import { SchemaBrowser } from "@/components/sources/SchemaBrowser";
import { ErrorState, LoadingState } from "@/components/ui/StateViews";
import { listConnections } from "@/lib/api/connections";
import { listDatasets } from "@/lib/api/datasets";
import type { ConnectionResponse, DatasetSummary } from "@/lib/api/types";

export default function DataSourcesPage() {
  const [tab, setTab] = useState<"postgres" | "datasets">("postgres");
  const [connections, setConnections] = useState<ConnectionResponse[]>([]);
  const [datasets, setDatasets] = useState<DatasetSummary[]>([]);
  const [selectedConnId, setSelectedConnId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadAll = useCallback(async (silent = false) => {
    if (!silent) {
      setLoading(true);
    }
    setError(null);
    try {
      const [conns, dsets] = await Promise.all([listConnections(), listDatasets()]);
      setConnections(conns);
      setDatasets(dsets);
      setSelectedConnId((prev) => {
        if (prev && conns.some((c) => c.id === prev)) return prev;
        return conns[0]?.id ?? null;
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load data sources.");
    } finally {
      if (!silent) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  return (
    <div>
      <PageHeader
        title="Data Sources"
        description="Manage encrypted PostgreSQL connections, explore discovered schemas and relationships, and ingest CSV datasets."
      />

      <div className="mb-5 flex gap-2 border-b border-slate-200">
        <button
          type="button"
          onClick={() => setTab("postgres")}
          className={`border-b-2 px-4 py-2 text-xs font-semibold transition-colors ${
            tab === "postgres"
              ? "border-cyan-700 text-cyan-800"
              : "border-transparent text-slate-600 hover:text-slate-900"
          }`}
        >
          PostgreSQL Connections &amp; Schema ({connections.length})
        </button>
        <button
          type="button"
          onClick={() => setTab("datasets")}
          className={`border-b-2 px-4 py-2 text-xs font-semibold transition-colors ${
            tab === "datasets"
              ? "border-cyan-700 text-cyan-800"
              : "border-transparent text-slate-600 hover:text-slate-900"
          }`}
        >
          CSV Datasets &amp; Ingestion ({datasets.length})
        </button>
      </div>

      {loading ? <LoadingState label="Loading data sources…" /> : null}
      {!loading && error ? <ErrorState message={error} onRetry={loadAll} /> : null}

      {!loading && !error ? (
        tab === "postgres" ? (
          <div className="grid gap-6 lg:grid-cols-12">
            <div className="lg:col-span-4">
              <ConnectionManagerPanel
                connections={connections}
                selectedConnectionId={selectedConnId}
                onSelectConnection={setSelectedConnId}
                onConnectionsChanged={() => loadAll(true)}
              />
            </div>
            <div className="lg:col-span-8">
              <SchemaBrowser connectionId={selectedConnId} />
            </div>
          </div>
        ) : (
          <DatasetManagerPanel datasets={datasets} onDatasetsChanged={() => loadAll(true)} />
        )
      ) : null}
    </div>
  );
}
