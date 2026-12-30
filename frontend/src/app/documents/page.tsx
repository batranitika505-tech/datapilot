"use client";

import { useCallback, useEffect, useState, type ChangeEvent, type FormEvent } from "react";
import { FileText, Search, Trash2, Upload } from "lucide-react";
import { PageHeader } from "@/components/layout/PageHeader";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/StateViews";
import { StatusBadge } from "@/components/ui/StatusBadge";
import {
  askRag,
  deleteDocument,
  listDocumentChunks,
  listDocuments,
  listDocumentVersions,
  uploadDocument,
} from "@/lib/api/documents";
import type { DocumentChunkItem, DocumentResponse, RAGAskResponse } from "@/lib/api/types";
import { formatBytes, formatDateTime } from "@/lib/format";

export default function DocumentsPage() {
  const [documents, setDocuments] = useState<DocumentResponse[]>([]);
  const [selectedDoc, setSelectedDoc] = useState<DocumentResponse | null>(null);
  const [versions, setVersions] = useState<DocumentResponse[]>([]);
  const [chunks, setChunks] = useState<DocumentChunkItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [uploadTitle, setUploadTitle] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [ragQuestion, setRagQuestion] = useState("");
  const [ragLoading, setRagLoading] = useState(false);
  const [ragResult, setRagResult] = useState<RAGAskResponse | null>(null);

  const loadDocs = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await listDocuments(50, 0);
      setDocuments(res.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load documents.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadDocs();
  }, [loadDocs]);

  const handleUpload = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    setError(null);
    try {
      const doc = await uploadDocument(file, uploadTitle.trim() || undefined);
      setUploadTitle("");
      await loadDocs();
      await handleSelectDoc(doc);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Document upload failed.");
    } finally {
      setUploading(false);
      e.target.value = "";
    }
  };

  const handleSelectDoc = async (doc: DocumentResponse) => {
    setSelectedDoc(doc);
    try {
      const [vers, chks] = await Promise.all([
        listDocumentVersions(doc.id),
        listDocumentChunks(doc.id),
      ]);
      setVersions(vers);
      setChunks(chks);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to inspect document details.");
    }
  };

  const handleDelete = async (docId: string) => {
    try {
      await deleteDocument(docId);
      if (selectedDoc?.id === docId) {
        setSelectedDoc(null);
        setVersions([]);
        setChunks([]);
      }
      await loadDocs();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete document.");
    }
  };

  const handleAskRag = async (e: FormEvent) => {
    e.preventDefault();
    if (!ragQuestion.trim()) return;
    setRagLoading(true);
    setError(null);
    try {
      const res = await askRag({
        question: ragQuestion.trim(),
        document_ids: selectedDoc ? [selectedDoc.id] : null,
        top_k: 5,
      });
      setRagResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Document Q&A request failed.");
    } finally {
      setRagLoading(false);
    }
  };

  return (
    <div>
      <PageHeader
        title="Documents & Grounded RAG"
        description="Upload PDF or TXT documents, inspect extracted page-aware chunks, and query indexed passages with citation traceability."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="text"
              aria-label="Optional document title"
              value={uploadTitle}
              onChange={(e) => setUploadTitle(e.target.value)}
              placeholder="Optional document title"
              className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs focus:border-cyan-600 focus:outline-none"
            />
            <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-md bg-[#0B1120] px-3.5 py-2 text-xs font-medium text-white hover:bg-slate-800">
              <Upload className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />
              <span>{uploading ? "Uploading…" : "Upload PDF / TXT"}</span>
              <input
                type="file"
                accept=".pdf,.txt,application/pdf,text/plain"
                disabled={uploading}
                onChange={handleUpload}
                className="sr-only"
              />
            </label>
          </div>
        }
      />

      {loading ? <LoadingState label="Loading indexed documents…" /> : null}
      {error ? <div className="mb-4"><ErrorState message={error} onRetry={loadDocs} /></div> : null}

      {!loading ? (
        <div className="grid gap-6 lg:grid-cols-12">
          {/* Document List */}
          <div className="space-y-2.5 lg:col-span-5">
            {documents.length === 0 ? (
              <EmptyState
                title="No documents uploaded"
                description="Supported formats: PDF and TXT. Scanned image-only PDFs without extractable text are rejected explicitly."
              />
            ) : (
              documents.map((doc) => (
                <div
                  key={doc.id}
                  className={`rounded-lg border p-3.5 transition-colors ${
                    selectedDoc?.id === doc.id
                      ? "border-cyan-500 bg-cyan-50/30"
                      : "border-slate-200 bg-white hover:border-slate-300"
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <button
                      type="button"
                      onClick={() => handleSelectDoc(doc)}
                      className="min-w-0 text-left"
                    >
                      <div className="flex items-center gap-2">
                        <FileText className="h-4 w-4 shrink-0 text-cyan-700" aria-hidden="true" />
                        <span className="truncate text-sm font-semibold text-slate-900">
                          {doc.original_filename}
                        </span>
                        <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-600">
                          v{doc.version}
                        </span>
                      </div>
                      <div className="mt-1 text-xs text-slate-500">
                        {formatBytes(doc.file_size_bytes)} &middot; {doc.chunk_count} chunks
                        {doc.page_count ? ` · ${doc.page_count} pages` : ""}
                      </div>
                    </button>
                    <div className="flex items-center gap-1.5">
                      <StatusBadge status={doc.status} />
                      <button
                        type="button"
                        onClick={() => handleDelete(doc.id)}
                        aria-label={`Delete ${doc.original_filename}`}
                        className="rounded border border-rose-200 p-1 text-rose-700 hover:bg-rose-50"
                      >
                        <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    </div>
                  </div>
                  {doc.error_message ? (
                    <p className="mt-2 text-xs text-rose-700">{doc.error_message}</p>
                  ) : null}
                </div>
              ))
            )}
          </div>

          {/* Inspector & Grounded RAG */}
          <div className="space-y-5 lg:col-span-7">
            <form
              onSubmit={handleAskRag}
              className="space-y-3 rounded-lg border border-slate-200 bg-white p-4"
            >
              <div className="text-xs font-semibold text-slate-800">
                Ask Grounded Document Question{" "}
                {selectedDoc ? `(scoped to ${selectedDoc.original_filename} v${selectedDoc.version})` : "(all ready documents)"}
              </div>
              <div className="flex gap-2">
                <input
                  type="text"
                  value={ragQuestion}
                  onChange={(e) => setRagQuestion(e.target.value)}
                  placeholder="Ask what the uploaded documents state…"
                  className="flex-1 rounded-md border border-slate-300 px-3 py-2 text-xs focus:border-cyan-600 focus:outline-none"
                />
                <button
                  type="submit"
                  disabled={ragLoading || !ragQuestion.trim()}
                  className="inline-flex items-center gap-1.5 rounded-md bg-cyan-700 px-3.5 py-2 text-xs font-medium text-white hover:bg-cyan-800 disabled:opacity-50"
                >
                  <Search className="h-3.5 w-3.5" aria-hidden="true" />
                  {ragLoading ? "Searching…" : "Ask Documents"}
                </button>
              </div>
            </form>

            {ragResult ? (
              <div className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-slate-800">Grounded Answer</span>
                  <StatusBadge status={ragResult.status} />
                </div>
                {ragResult.error_message ? (
                  <p className="text-xs text-rose-700">{ragResult.error_message}</p>
                ) : null}
                {ragResult.answer ? (
                  <p className="text-sm leading-relaxed text-slate-800">{ragResult.answer}</p>
                ) : null}
                {ragResult.limitations.length > 0 ? (
                  <p className="text-xs text-amber-800">{ragResult.limitations.join(" ")}</p>
                ) : null}
                {ragResult.citations.length > 0 ? (
                  <div className="space-y-2 border-t border-slate-100 pt-3">
                    <div className="text-xs font-semibold text-slate-700">
                      Citations ({ragResult.citations.length})
                    </div>
                    {ragResult.citations.map((c) => (
                      <div
                        key={c.chunk_id}
                        className="rounded border border-slate-200 bg-slate-50 p-2.5 text-xs"
                      >
                        <div className="font-mono text-[11px] font-semibold text-slate-700">
                          {c.filename} v{c.document_version} &middot; chunk #{c.chunk_index}
                          {c.page_start ? ` · page ${c.page_start}` : ""} &middot; score{" "}
                          {c.similarity_score.toFixed(3)}
                        </div>
                        <p className="mt-1 whitespace-pre-wrap text-slate-700">{c.passage}</p>
                      </div>
                    ))}
                  </div>
                ) : null}
              </div>
            ) : null}

            {selectedDoc ? (
              <div className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2.5">
                  <div>
                    <h3 className="text-sm font-semibold text-slate-900">
                      {selectedDoc.original_filename} (v{selectedDoc.version})
                    </h3>
                    <p className="text-xs text-slate-500">
                      Uploaded {formatDateTime(selectedDoc.created_at)} &middot;{" "}
                      {versions.length} version(s)
                    </p>
                  </div>
                  <StatusBadge status={selectedDoc.embedding_status} />
                </div>
                <div className="max-h-72 space-y-2 overflow-auto">
                  {chunks.map((ch) => (
                    <div
                      key={ch.id}
                      className="rounded border border-slate-200 bg-slate-50 p-2.5 text-xs"
                    >
                      <div className="font-mono text-[11px] text-slate-500">
                        Chunk #{ch.chunk_index}
                        {ch.page_start ? ` · p.${ch.page_start}` : ""}
                      </div>
                      <p className="mt-1 whitespace-pre-wrap text-slate-800">{ch.content}</p>
                    </div>
                  ))}
                </div>
              </div>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}
