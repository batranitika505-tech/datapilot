"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { ArrowRight, Compass, Database, FileText, Play } from "lucide-react";
import { PageHeader } from "@/components/layout/PageHeader";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/StateViews";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { listConnections } from "@/lib/api/connections";
import { listDocuments } from "@/lib/api/documents";
import { listInvestigations, orchestrateInvestigation } from "@/lib/api/investigations";
import type {
  ConnectionResponse,
  DocumentResponse,
  InvestigationResponse,
} from "@/lib/api/types";
import { formatDateTime, truncateText } from "@/lib/format";

const EXAMPLE_QUESTIONS = [
  "Which products generated the highest revenue?",
  "Why did monthly revenue decline?",
  "Are there unusual transaction patterns?",
  "Do the uploaded documents explain the changes observed in the database?",
  "Is there a statistically significant difference between groups?",
];

export default function InvestigationsPage() {
  const router = useRouter();
  const [question, setQuestion] = useState("");
  const [title, setTitle] = useState("");
  const [connectionId, setConnectionId] = useState<string>("");
  const [selectedDocIds, setSelectedDocIds] = useState<string[]>([]);
  const [connections, setConnections] = useState<ConnectionResponse[]>([]);
  const [documents, setDocuments] = useState<DocumentResponse[]>([]);
  const [investigations, setInvestigations] = useState<InvestigationResponse[]>([]);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [conns, docs, invs] = await Promise.all([
        listConnections(),
        listDocuments(50, 0),
        listInvestigations(50, 0),
      ]);
      setConnections(conns);
      setDocuments(docs.items.filter((d) => d.status === "ready"));
      setInvestigations(invs.items);
      if (conns.length > 0 && !connectionId) {
        setConnectionId(conns[0].id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load investigations.");
    } finally {
      setLoading(false);
    }
  }, [connectionId]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const toggleDoc = (docId: string) => {
    setSelectedDocIds((prev) =>
      prev.includes(docId) ? prev.filter((id) => id !== docId) : [...prev, docId]
    );
  };

  const handleStart = async (e: FormEvent) => {
    e.preventDefault();
    if (!question.trim()) return;
    setSubmitting(true);
    setError(null);
    try {
      const res = await orchestrateInvestigation({
        question: question.trim(),
        title: title.trim() || null,
        connection_id: connectionId || null,
        document_ids: selectedDocIds.length > 0 ? selectedDocIds : null,
      });
      router.push(`/investigations/${res.investigation_id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start investigation.");
      setSubmitting(false);
    }
  };

  return (
    <div>
      <PageHeader
        title="Investigations"
        description="Ask a natural-language question across PostgreSQL databases and indexed documents, inspect the execution plan, and verify findings."
      />

      {error ? (
        <div className="mb-5">
          <ErrorState message={error} onRetry={loadData} />
        </div>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-12">
        {/* New Investigation Form */}
        <section className="rounded-lg border border-slate-200 bg-white p-5 lg:col-span-5">
          <div className="flex items-center gap-2 border-b border-slate-100 pb-3">
            <Compass className="h-4 w-4 text-cyan-700" aria-hidden="true" />
            <h2 className="text-sm font-semibold text-slate-900">Start New Investigation</h2>
          </div>

          <form onSubmit={handleStart} className="mt-4 space-y-4">
            <label className="block text-xs">
              <span className="font-semibold text-slate-700">Investigation Question *</span>
              <textarea
                rows={4}
                required
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                placeholder="Ask an analytical question about your connected database or uploaded documents…"
                className="mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-xs leading-relaxed focus:border-cyan-600 focus:outline-none"
              />
            </label>

            <div>
              <div className="text-[11px] font-medium text-slate-500">
                Illustrative question examples:
              </div>
              <div className="mt-1.5 flex flex-wrap gap-1.5">
                {EXAMPLE_QUESTIONS.map((ex) => (
                  <button
                    key={ex}
                    type="button"
                    onClick={() => setQuestion(ex)}
                    className="rounded border border-slate-200 bg-slate-50 px-2 py-1 text-left text-[11px] text-slate-700 hover:bg-slate-100"
                  >
                    {ex}
                  </button>
                ))}
              </div>
            </div>

            <label className="block text-xs">
              <span className="font-semibold text-slate-700">Title (optional)</span>
              <input
                type="text"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="Short label for history"
                className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-xs focus:border-cyan-600 focus:outline-none"
              />
            </label>

            <label className="block text-xs">
              <span className="flex items-center gap-1.5 font-semibold text-slate-700">
                <Database className="h-3.5 w-3.5 text-cyan-700" aria-hidden="true" />
                PostgreSQL Data Source
              </span>
              <select
                value={connectionId}
                onChange={(e) => setConnectionId(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-2 text-xs focus:border-cyan-600 focus:outline-none"
              >
                <option value="">None (Document-only investigation)</option>
                {connections.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name} ({c.database_name})
                  </option>
                ))}
              </select>
            </label>

            <div className="text-xs">
              <div className="flex items-center gap-1.5 font-semibold text-slate-700">
                <FileText className="h-3.5 w-3.5 text-violet-700" aria-hidden="true" />
                Indexed Documents ({documents.length} ready)
              </div>
              {documents.length === 0 ? (
                <p className="mt-1 text-[11px] text-slate-500">
                  No ready documents uploaded. Upload PDF/TXT files in Documents to enable combined
                  SQL + document investigations.
                </p>
              ) : (
                <div className="mt-1.5 max-h-40 space-y-1 overflow-auto rounded-md border border-slate-200 p-2">
                  {documents.map((doc) => (
                    <label
                      key={doc.id}
                      className="flex cursor-pointer items-center gap-2 rounded px-1.5 py-1 hover:bg-slate-50"
                    >
                      <input
                        type="checkbox"
                        checked={selectedDocIds.includes(doc.id)}
                        onChange={() => toggleDoc(doc.id)}
                      />
                      <span className="truncate text-xs text-slate-800">
                        {doc.original_filename} (v{doc.version})
                      </span>
                    </label>
                  ))}
                </div>
              )}
            </div>

            <button
              type="submit"
              disabled={submitting || !question.trim()}
              className="inline-flex w-full items-center justify-center gap-2 rounded-md bg-[#0B1120] px-4 py-2.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />
              {submitting ? "Running Orchestration…" : "Start Investigation"}
            </button>
          </form>
        </section>

        {/* Investigation History List */}
        <section className="space-y-3 lg:col-span-7">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-900">
              Investigation History ({investigations.length})
            </h2>
          </div>

          {loading ? <LoadingState label="Loading investigation history…" /> : null}
          {!loading && investigations.length === 0 ? (
            <EmptyState
              title="No investigations recorded yet"
              description="Submit an investigation question on the left to generate a validated plan, execute queries/documents, and inspect traceable findings."
            />
          ) : null}

          {!loading && investigations.length > 0 ? (
            <div className="space-y-2.5">
              {investigations.map((inv) => (
                <Link
                  key={inv.id}
                  href={`/investigations/${inv.id}`}
                  className="block rounded-lg border border-slate-200 bg-white p-4 transition-colors hover:border-cyan-400"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0 flex-1">
                      <div className="text-sm font-semibold text-slate-900">
                        {truncateText(inv.original_question || inv.title, 120)}
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-3 text-xs text-slate-500">
                        <span>Created {formatDateTime(inv.created_at)}</span>
                        <span>{inv.query_count} linked queries</span>
                        <span className="font-mono text-[11px]">ID: {inv.id.slice(0, 8)}</span>
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      <StatusBadge status={inv.status} />
                      <ArrowRight className="h-4 w-4 text-slate-400" aria-hidden="true" />
                    </div>
                  </div>
                </Link>
              ))}
            </div>
          ) : null}
        </section>
      </div>
    </div>
  );
}
