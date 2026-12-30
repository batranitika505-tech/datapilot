import { apiFetch } from "./client";
import type {
  DocumentChunkItem,
  DocumentChunkListResponse,
  DocumentListResponse,
  DocumentResponse,
  RAGAskResponse,
} from "./types";

export function listDocuments(limit = 50, offset = 0): Promise<DocumentListResponse> {
  return apiFetch<DocumentListResponse>(`/api/documents?limit=${limit}&offset=${offset}`);
}

export function uploadDocument(file: File, title?: string): Promise<DocumentResponse> {
  const form = new FormData();
  form.append("file", file);
  if (title?.trim()) {
    form.append("title", title.trim());
  }
  return apiFetch<DocumentResponse>("/api/documents", {
    method: "POST",
    body: form,
  });
}

export function deleteDocument(documentId: string): Promise<void> {
  return apiFetch<void>(`/api/documents/${documentId}`, {
    method: "DELETE",
  });
}

export function listDocumentVersions(documentId: string): Promise<DocumentResponse[]> {
  return apiFetch<DocumentResponse[]>(`/api/documents/${documentId}/versions`);
}

export async function listDocumentChunks(documentId: string): Promise<DocumentChunkItem[]> {
  const payload = await apiFetch<DocumentChunkListResponse | DocumentChunkItem[]>(
    `/api/documents/${documentId}/chunks`
  );
  return Array.isArray(payload) ? payload : payload.items;
}

export function askRag(payload: {
  question: string;
  document_ids?: string[] | null;
  top_k?: number;
}): Promise<RAGAskResponse> {
  return apiFetch<RAGAskResponse>("/api/rag/ask", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
