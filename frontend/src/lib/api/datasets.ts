import { apiFetch } from "./client";
import type {
  DatasetDetail,
  DatasetImportResponse,
  DatasetSummary,
  ImportPreviewResponse,
} from "./types";

export function listDatasets(): Promise<DatasetSummary[]> {
  return apiFetch<DatasetSummary[]>("/api/datasets/");
}

export function getDataset(datasetId: string): Promise<DatasetDetail> {
  return apiFetch<DatasetDetail>(`/api/datasets/${datasetId}`);
}

export function uploadDataset(file: File): Promise<DatasetDetail> {
  const form = new FormData();
  form.append("file", file);
  return apiFetch<DatasetDetail>("/api/datasets/upload", {
    method: "POST",
    body: form,
  });
}

export function previewDatasetImport(
  datasetId: string,
  tableName?: string
): Promise<ImportPreviewResponse> {
  return apiFetch<ImportPreviewResponse>(`/api/datasets/${datasetId}/import/preview`, {
    method: "POST",
    body: JSON.stringify(tableName ? { table_name: tableName } : {}),
  });
}

export function executeDatasetImport(
  datasetId: string,
  tableName?: string
): Promise<DatasetImportResponse> {
  return apiFetch<DatasetImportResponse>(`/api/datasets/${datasetId}/import`, {
    method: "POST",
    body: JSON.stringify(tableName ? { table_name: tableName } : {}),
  });
}

export function listDatasetImports(datasetId: string): Promise<DatasetImportResponse[]> {
  return apiFetch<DatasetImportResponse[]>(`/api/datasets/${datasetId}/imports`);
}

export function deleteDataset(datasetId: string): Promise<void> {
  return apiFetch<void>(`/api/datasets/${datasetId}`, {
    method: "DELETE",
  });
}
