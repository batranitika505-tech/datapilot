"use client";

import { useCallback, useEffect, useState } from "react";
import { Eye, GitFork, KeyRound, Table2 } from "lucide-react";
import { ResultsTable } from "@/components/data/ResultsTable";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/StateViews";
import {
  getTableDetail,
  listConnectionSchemas,
  listConnectionTables,
  listContextRelationships,
} from "@/lib/api/connections";
import { executeQuery } from "@/lib/api/queries";
import type {
  DiscoveredTableDetail,
  DiscoveredTableSummary,
  QueryExecutionResponse,
  RelationshipContextItem,
  SchemaSummaryItem,
} from "@/lib/api/types";

function quoteIdent(ident: string): string {
  return `"${ident.replace(/"/g, '""')}"`;
}

export function SchemaBrowser({ connectionId }: { connectionId: string | null }) {
  const [schemas, setSchemas] = useState<SchemaSummaryItem[]>([]);
  const [tables, setTables] = useState<DiscoveredTableSummary[]>([]);
  const [relationships, setRelationships] = useState<RelationshipContextItem[]>([]);
  const [selectedSchema, setSelectedSchema] = useState<string>("");
  const [selectedTable, setSelectedTable] = useState<DiscoveredTableSummary | null>(null);
  const [tableDetail, setTableDetail] = useState<DiscoveredTableDetail | null>(null);
  const [previewResult, setPreviewResult] = useState<QueryExecutionResponse | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadSchemaData = useCallback(async () => {
    if (!connectionId) return;
    setLoading(true);
    setError(null);
    setSelectedTable(null);
    setTableDetail(null);
    setPreviewResult(null);
    try {
      const [sList, tList, rList] = await Promise.all([
        listConnectionSchemas(connectionId),
        listConnectionTables(connectionId),
        listContextRelationships(connectionId).catch(() => []),
      ]);
      setSchemas(sList);
      setTables(tList);
      setRelationships(rList);
      if (sList.length > 0) {
        setSelectedSchema(sList[0].schema_name);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load schema metadata.");
    } finally {
      setLoading(false);
    }
  }, [connectionId]);

  useEffect(() => {
    void loadSchemaData();
  }, [loadSchemaData]);

  const handleSelectTable = async (tbl: DiscoveredTableSummary) => {
    if (!connectionId) return;
    setSelectedTable(tbl);
    setPreviewResult(null);
    setPreviewError(null);
    try {
      const detail = await getTableDetail(connectionId, tbl.table_name, tbl.schema_name);
      setTableDetail(detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to inspect table.");
    }
  };

  const handlePreviewRows = async () => {
    if (!connectionId || !selectedTable) return;
    setPreviewLoading(true);
    setPreviewError(null);
    try {
      const sql = `SELECT * FROM ${quoteIdent(selectedTable.schema_name)}.${quoteIdent(
        selectedTable.table_name
      )} LIMIT 25`;
      const res = await executeQuery({
        connection_id: connectionId,
        sql,
      });
      setPreviewResult(res);
    } catch (err) {
      setPreviewError(
        err instanceof Error
          ? err.message
          : "Safe table preview failed. Ensure read-only execution credentials are configured."
      );
    } finally {
      setPreviewLoading(false);
    }
  };

  if (!connectionId) {
    return (
      <EmptyState
        title="Select a PostgreSQL connection"
        description="Choose a connection on the left and refresh its schema to browse schemas, tables, columns, and relationships."
      />
    );
  }

  if (loading) return <LoadingState label="Loading discovered schemas and tables…" />;
  if (error) return <ErrorState message={error} onRetry={loadSchemaData} />;

  const visibleTables = selectedSchema
    ? tables.filter((t) => t.schema_name === selectedSchema)
    : tables;

  return (
    <div className="space-y-5">
      {schemas.length === 0 ? (
        <EmptyState
          title="No schemas discovered yet"
          description="Click 'Refresh Schema' on the selected connection to discover PostgreSQL tables and relationships."
        />
      ) : (
        <div className="grid gap-4 lg:grid-cols-12">
          {/* Schema & Table List */}
          <div className="space-y-3 rounded-lg border border-slate-200 bg-white p-3.5 lg:col-span-4">
            <label className="block text-xs">
              <span className="font-semibold text-slate-700">Schema</span>
              <select
                value={selectedSchema}
                onChange={(e) => setSelectedSchema(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs focus:border-cyan-600 focus:outline-none"
              >
                <option value="">All schemas ({tables.length} tables)</option>
                {schemas.map((s) => (
                  <option key={s.schema_name} value={s.schema_name}>
                    {s.schema_name} ({s.table_count})
                  </option>
                ))}
              </select>
            </label>

            <div className="max-h-96 space-y-1 overflow-auto">
              {visibleTables.map((tbl) => {
                const active =
                  selectedTable?.schema_name === tbl.schema_name &&
                  selectedTable?.table_name === tbl.table_name;
                return (
                  <button
                    key={tbl.id}
                    type="button"
                    onClick={() => handleSelectTable(tbl)}
                    className={`flex w-full items-center justify-between rounded-md px-2.5 py-2 text-left text-xs ${
                      active
                        ? "bg-cyan-50 font-semibold text-cyan-900 ring-1 ring-cyan-200"
                        : "text-slate-700 hover:bg-slate-100"
                    }`}
                  >
                    <span className="flex items-center gap-2 truncate">
                      <Table2 className="h-3.5 w-3.5 shrink-0 text-slate-400" aria-hidden="true" />
                      <span className="truncate">{tbl.table_name}</span>
                    </span>
                    <span className="ml-2 shrink-0 text-[10px] uppercase text-slate-400">
                      {tbl.table_type}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Table Inspector */}
          <div className="space-y-4 lg:col-span-8">
            {!tableDetail ? (
              <EmptyState
                title="Select a table to inspect"
                description="View column types, nullability, primary/foreign keys, relationships, and run a safe 25-row preview."
              />
            ) : (
              <div className="space-y-4 rounded-lg border border-slate-200 bg-white p-4">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
                  <div>
                    <h3 className="font-mono text-sm font-semibold text-slate-900">
                      {tableDetail.schema_name}.{tableDetail.table_name}
                    </h3>
                    <p className="text-xs text-slate-500">
                      Type: {tableDetail.table_type} &middot; {tableDetail.columns.length} columns
                      {tableDetail.estimated_rows !== null
                        ? ` · Est. rows: ${tableDetail.estimated_rows.toLocaleString()}`
                        : ""}
                    </p>
                  </div>
                  <button
                    type="button"
                    disabled={previewLoading}
                    onClick={handlePreviewRows}
                    className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                  >
                    <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                    {previewLoading ? "Running preview…" : "Preview 25 Rows"}
                  </button>
                </div>

                {/* Columns Table */}
                <div className="overflow-x-auto">
                  <table className="min-w-full border-collapse text-left text-xs">
                    <thead className="border-b border-slate-200 bg-slate-50 text-slate-600">
                      <tr>
                        <th className="px-3 py-2 font-semibold">Column</th>
                        <th className="px-3 py-2 font-semibold">Type</th>
                        <th className="px-3 py-2 font-semibold">Nullable</th>
                        <th className="px-3 py-2 font-semibold">Keys</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {tableDetail.columns.map((col) => (
                        <tr key={col.id}>
                          <td className="px-3 py-1.5 font-mono font-medium text-slate-900">
                            {col.column_name}
                          </td>
                          <td className="px-3 py-1.5 font-mono text-slate-600">{col.data_type}</td>
                          <td className="px-3 py-1.5 text-slate-600">
                            {col.is_nullable ? "YES" : "NO"}
                          </td>
                          <td className="px-3 py-1.5">
                            <div className="flex gap-1">
                              {col.is_primary_key ? (
                                <span className="inline-flex items-center gap-0.5 rounded bg-cyan-50 px-1.5 py-0.5 text-[10px] font-semibold text-cyan-800">
                                  <KeyRound className="h-2.5 w-2.5" aria-hidden="true" />
                                  PK
                                </span>
                              ) : null}
                              {col.is_foreign_key ? (
                                <span className="inline-flex items-center gap-0.5 rounded bg-violet-50 px-1.5 py-0.5 text-[10px] font-semibold text-violet-800">
                                  <GitFork className="h-2.5 w-2.5" aria-hidden="true" />
                                  FK
                                </span>
                              ) : null}
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {previewError ? <ErrorState title="Preview unavailable" message={previewError} /> : null}
                {previewResult ? (
                  <ResultsTable
                    columns={previewResult.columns}
                    rows={previewResult.rows}
                    rowCount={previewResult.row_count}
                    truncated={previewResult.truncated}
                    sourceLabel="Safe limited preview (LIMIT 25 via /api/queries/execute)"
                  />
                ) : null}
              </div>
            )}

            {/* Foreign-Key Relationships */}
            {relationships.length > 0 ? (
              <div className="rounded-lg border border-slate-200 bg-white p-4">
                <h4 className="mb-2.5 flex items-center gap-1.5 text-xs font-semibold text-slate-800">
                  <GitFork className="h-3.5 w-3.5 text-violet-600" aria-hidden="true" />
                  Discovered Foreign-Key Relationships ({relationships.length})
                </h4>
                <div className="max-h-56 space-y-1.5 overflow-auto text-xs">
                  {relationships.map((rel) => (
                    <div
                      key={rel.constraint_name}
                      className="flex flex-wrap items-center gap-2 rounded border border-slate-100 bg-slate-50 px-3 py-1.5 font-mono text-[11px]"
                    >
                      <span className="text-slate-900">
                        {rel.source_schema}.{rel.source_table}({rel.source_columns.join(", ")})
                      </span>
                      <span className="text-cyan-700">&rarr;</span>
                      <span className="text-slate-900">
                        {rel.target_schema}.{rel.target_table}({rel.target_columns.join(", ")})
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            ) : null}
          </div>
        </div>
      )}
    </div>
  );
}
