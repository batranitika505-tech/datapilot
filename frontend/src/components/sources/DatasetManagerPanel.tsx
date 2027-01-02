"use client";

import { useState, type ChangeEvent } from "react";
import { DatabaseZap, FileSpreadsheet, Trash2, Upload } from "lucide-react";
import { EmptyState, ErrorState } from "@/components/ui/StateViews";
import { StatusBadge } from "@/components/ui/StatusBadge";
import {
  deleteDataset,
  executeDatasetImport,
  listDatasetImports,
  previewDatasetImport,
  uploadDataset,
} from "@/lib/api/datasets";
import type {
  DatasetImportResponse,
  DatasetSummary,
  ImportPreviewResponse,
} from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";

export function DatasetManagerPanel({
  datasets,
  onDatasetsChanged,
}: {
  datasets: DatasetSummary[];
  onDatasetsChanged: () => Promise<void>;
}) {
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [preview, setPreview] = useState<ImportPreviewResponse | null>(null);
  const [imports, setImports] = useState<DatasetImportResponse[]>([]);
  const [importing, setImporting] = useState(false);
  const [importSuccess, setImportSuccess] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [deleteSuccess, setDeleteSuccess] = useState<string | null>(null);

  const handleFileUpload = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    setError(null);
    setImportSuccess(null);
    try {
      const created = await uploadDataset(file);
      await onDatasetsChanged();
      await handleInspectDataset(created.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "CSV upload failed.");
    } finally {
      setUploading(false);
      e.target.value = "";
    }
  };

  const handleInspectDataset = async (datasetId: string) => {
    setSelectedId(datasetId);
    setError(null);
    setImportSuccess(null);
    try {
      const [prev, hist] = await Promise.all([
        previewDatasetImport(datasetId),
        listDatasetImports(datasetId),
      ]);
      setPreview(prev);
      setImports(hist);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to preview dataset import.");
    }
  };

  const handleImportToPostgres = async () => {
    if (!selectedId) return;
    setImporting(true);
    setError(null);
    setImportSuccess(null);
    try {
      const imp = await executeDatasetImport(selectedId, preview?.proposed_table_name);
      setImportSuccess(
        `Imported ${imp.imported_row_count ?? 0} rows into ${imp.destination_schema}.${imp.destination_table} (v${imp.import_version}).`
      );
      const hist = await listDatasetImports(selectedId);
      setImports(hist);
    } catch (err) {
      setError(err instanceof Error ? err.message : "CSV ingestion failed.");
    } finally {
      setImporting(false);
    }
  };

  const handleDeleteDataset = async (ds: DatasetSummary) => {
    setDeletingId(ds.id);
    setError(null);
    setDeleteSuccess(null);
    try {
      await deleteDataset(ds.id);
      if (selectedId === ds.id) {
        setSelectedId(null);
        setPreview(null);
        setImports([]);
      }
      setConfirmDeleteId(null);
      setDeleteSuccess(`Deleted dataset ${ds.filename}.`);
      await onDatasetsChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete dataset.");
    } finally {
      setDeletingId(null);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white p-4">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">Upload CSV Dataset</h2>
          <p className="text-xs text-slate-500">
            Supports .csv files up to 10 MB. Uploaded datasets can be ingested into the managed{" "}
            <code className="font-mono">datapilot_data</code> PostgreSQL schema.
          </p>
        </div>
        <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-md bg-[#0B1120] px-3.5 py-2 text-xs font-medium text-white hover:bg-slate-800">
          <Upload className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />
          <span>{uploading ? "Uploading…" : "Select CSV File"}</span>
          <input
            type="file"
            accept=".csv,text/csv"
            disabled={uploading}
            onChange={handleFileUpload}
            className="sr-only"
          />
        </label>
      </div>

      {error ? <ErrorState message={error} /> : null}
      {deleteSuccess ? (
        <div className="rounded-md border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-xs text-emerald-900">
          {deleteSuccess}
        </div>
      ) : null}
      {importSuccess ? (
        <div className="rounded-md border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-xs text-emerald-900">
          {importSuccess}
        </div>
      ) : null}

      <div className="grid gap-4 lg:grid-cols-12">
        <div className="space-y-2 lg:col-span-5">
          {datasets.length === 0 ? (
            <EmptyState
              title="No CSV datasets uploaded"
              description="Upload a CSV file to profile its columns and ingest it as a queryable PostgreSQL table."
            />
          ) : (
            datasets.map((ds) => (
              <div
                key={ds.id}
                className={`flex w-full items-center justify-between gap-2 rounded-lg border p-3.5 transition-colors ${
                  selectedId === ds.id
                    ? "border-cyan-500 bg-cyan-50/30"
                    : "border-slate-200 bg-white hover:border-slate-300"
                }`}
              >
                <button
                  type="button"
                  onClick={() => handleInspectDataset(ds.id)}
                  className="min-w-0 flex-1 text-left"
                >
                  <div className="flex items-center gap-2">
                    <FileSpreadsheet className="h-4 w-4 shrink-0 text-violet-600" aria-hidden="true" />
                    <span className="truncate text-sm font-medium text-slate-900">
                      {ds.filename}
                    </span>
                  </div>
                  <div className="mt-1 text-xs text-slate-500">
                    {ds.total_rows.toLocaleString()} rows &middot; {ds.total_columns} columns &middot;{" "}
                    {formatDateTime(ds.created_at)}
                  </div>
                </button>
                {confirmDeleteId === ds.id ? (
                  <div className="flex shrink-0 items-center gap-1.5">
                    <button
                      type="button"
                      disabled={deletingId === ds.id}
                      onClick={() => handleDeleteDataset(ds)}
                      aria-label={`Confirm delete ${ds.filename}`}
                      className="rounded bg-rose-600 px-2 py-1 text-[11px] font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
                    >
                      {deletingId === ds.id ? "Deleting…" : "Confirm"}
                    </button>
                    <button
                      type="button"
                      disabled={deletingId === ds.id}
                      onClick={() => setConfirmDeleteId(null)}
                      className="rounded border border-slate-200 px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-50"
                    >
                      Cancel
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={() => setConfirmDeleteId(ds.id)}
                    aria-label={`Delete ${ds.filename}`}
                    className="shrink-0 rounded p-1.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                  >
                    <Trash2 className="h-4 w-4" aria-hidden="true" />
                  </button>
                )}
              </div>
            ))
          )}
        </div>

        <div className="lg:col-span-7">
          {!preview ? (
            <EmptyState
              title="Select a dataset to inspect"
              description="Preview inferred PostgreSQL column types and ingest the dataset into datapilot_data."
            />
          ) : (
            <div className="space-y-4 rounded-lg border border-slate-200 bg-white p-4">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
                <div>
                  <h3 className="text-sm font-semibold text-slate-900">
                    {preview.original_filename}
                  </h3>
                  <p className="font-mono text-xs text-slate-500">
                    Target: {preview.destination_schema}.{preview.proposed_table_name} (next v
                    {preview.next_version})
                  </p>
                </div>
                <button
                  type="button"
                  disabled={importing}
                  onClick={handleImportToPostgres}
                  className="inline-flex items-center gap-1.5 rounded-md bg-cyan-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-cyan-800 disabled:opacity-50"
                >
                  <DatabaseZap className="h-3.5 w-3.5" aria-hidden="true" />
                  {importing ? "Importing…" : "Import to PostgreSQL"}
                </button>
              </div>

              <div className="max-h-64 overflow-auto">
                <table className="min-w-full border-collapse text-left text-xs">
                  <thead className="border-b border-slate-200 bg-slate-50 text-slate-600">
                    <tr>
                      <th className="px-3 py-2 font-semibold">Original Column</th>
                      <th className="px-3 py-2 font-semibold">Normalized Name</th>
                      <th className="px-3 py-2 font-semibold">Inferred Type</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {preview.columns.map((c) => (
                      <tr key={c.ordinal_position}>
                        <td className="px-3 py-1.5 text-slate-700">{c.original_name}</td>
                        <td className="px-3 py-1.5 font-mono text-slate-900">{c.normalized_name}</td>
                        <td className="px-3 py-1.5 font-mono text-cyan-800">{c.selected_type}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {imports.length > 0 ? (
                <div className="border-t border-slate-100 pt-3">
                  <h4 className="mb-2 text-xs font-semibold text-slate-800">
                    Import Lineage ({imports.length})
                  </h4>
                  <div className="space-y-1.5">
                    {imports.map((imp) => (
                      <div
                        key={imp.id}
                        className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-100 bg-slate-50 px-3 py-2 text-xs"
                      >
                        <span className="font-mono text-[11px] text-slate-800">
                          {imp.destination_schema}.{imp.destination_table} (v{imp.import_version})
                        </span>
                        <div className="flex items-center gap-2">
                          <span className="text-slate-500">
                            {imp.imported_row_count ?? 0} rows
                          </span>
                          <StatusBadge status={imp.status} />
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              ) : null}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
