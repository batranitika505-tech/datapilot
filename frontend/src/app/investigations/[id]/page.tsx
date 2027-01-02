"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, ArrowLeft, Download, FileText } from "lucide-react";
import { ResultsTable } from "@/components/data/ResultsTable";
import { SQLViewer } from "@/components/data/SQLViewer";
import { StatisticalAnalysisPanel } from "@/components/data/StatisticalAnalysisPanel";
import { VisualizationPanel } from "@/components/data/VisualizationPanel";
import { FindingCard } from "@/components/investigation/FindingCard";
import { InvestigationTimeline } from "@/components/investigation/InvestigationTimeline";
import { VerificationPanel } from "@/components/investigation/VerificationPanel";
import { WhyBelieveDrawer } from "@/components/investigation/WhyBelieveDrawer";
import { PageHeader } from "@/components/layout/PageHeader";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/StateViews";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { getAnalysisRun } from "@/lib/api/analysis";
import {
  getCombinedInvestigation,
  getInvestigationDetail,
  getInvestigationPlan,
  resumeInvestigation,
} from "@/lib/api/investigations";
import { getQueryDetail } from "@/lib/api/queries";
import { getInvestigationVerification, verifyInvestigation } from "@/lib/api/verification";
import type {
  AnalysisRunResponse,
  CombinedInvestigationResponse,
  FindingResponse,
  InvestigationDetailResponse,
  InvestigationPlanResponse,
  InvestigationVerificationResponse,
  QueryExecutionResponse,
} from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";

type WorkspaceTab =
  | "findings"
  | "sql"
  | "data"
  | "visualizations"
  | "analysis"
  | "evidence"
  | "verification";

const TABS: Array<{ id: WorkspaceTab; label: string }> = [
  { id: "findings", label: "Findings" },
  { id: "sql", label: "SQL" },
  { id: "data", label: "Data" },
  { id: "visualizations", label: "Visualizations" },
  { id: "analysis", label: "Analysis" },
  { id: "evidence", label: "Evidence" },
  { id: "verification", label: "Verification" },
];

export default function InvestigationWorkspacePage() {
  const params = useParams<{ id: string }>();
  const investigationId = params?.id;

  const [tab, setTab] = useState<WorkspaceTab>("findings");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [detail, setDetail] = useState<InvestigationDetailResponse | null>(null);
  const [plan, setPlan] = useState<InvestigationPlanResponse | null>(null);
  const [primaryQuery, setPrimaryQuery] = useState<QueryExecutionResponse | null>(null);
  const [combined, setCombined] = useState<CombinedInvestigationResponse | null>(null);
  const [analysis, setAnalysis] = useState<AnalysisRunResponse | null>(null);
  const [verification, setVerification] = useState<InvestigationVerificationResponse | null>(null);
  const [verifying, setVerifying] = useState(false);
  const [verifyError, setVerifyError] = useState<string | null>(null);
  const [resuming, setResuming] = useState(false);
  const [resumeError, setResumeError] = useState<string | null>(null);
  const [resumeDriftWarnings, setResumeDriftWarnings] = useState<string[]>([]);
  const [whyFinding, setWhyFinding] = useState<FindingResponse | null>(null);

  const loadWorkspace = useCallback(async () => {
    if (!investigationId) return;
    setLoading(true);
    setError(null);
    try {
      const [det, pln, ver] = await Promise.all([
        getInvestigationDetail(investigationId),
        getInvestigationPlan(investigationId).catch(() => null),
        getInvestigationVerification(investigationId).catch(() => null),
      ]);
      setDetail(det);
      setPlan(pln);
      setVerification(ver);

      const latestQuery = det.queries[det.queries.length - 1] ?? null;
      if (latestQuery) {
        const qd = await getQueryDetail(latestQuery.id).catch(() => null);
        setPrimaryQuery(qd);
      } else {
        setPrimaryQuery(null);
      }

      // Inspect step result references for combined_id or analysis_id
      const steps = pln?.steps ?? [];
      const combineStep = steps.find((s) => s.result_ref_json?.combined_id);
      const analysisStep = steps.find((s) => s.result_ref_json?.analysis_id);

      if (combineStep?.result_ref_json?.combined_id) {
        const cid = String(combineStep.result_ref_json.combined_id);
        setCombined(await getCombinedInvestigation(cid).catch(() => null));
      } else {
        setCombined(null);
      }

      if (analysisStep?.result_ref_json?.analysis_id) {
        const aid = String(analysisStep.result_ref_json.analysis_id);
        setAnalysis(await getAnalysisRun(aid).catch(() => null));
      } else {
        setAnalysis(null);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load investigation workspace.");
    } finally {
      setLoading(false);
    }
  }, [investigationId]);

  useEffect(() => {
    void loadWorkspace();
  }, [loadWorkspace]);

  const handleResume = async () => {
    if (!investigationId) return;
    setResuming(true);
    setResumeError(null);
    try {
      const resumed = await resumeInvestigation(investigationId);
      setResumeDriftWarnings(resumed.source_drift_warnings ?? []);
      await loadWorkspace();
    } catch (err) {
      setResumeError(err instanceof Error ? err.message : "Failed to resume investigation.");
    } finally {
      setResuming(false);
    }
  };

  const handleRunVerification = async (includeSemantic: boolean) => {
    if (!investigationId) return;
    setVerifying(true);
    setVerifyError(null);
    try {
      const res = await verifyInvestigation(investigationId, {
        include_semantic_verification: includeSemantic,
      });
      setVerification(res);
    } catch (err) {
      setVerifyError(err instanceof Error ? err.message : "Verification failed.");
    } finally {
      setVerifying(false);
    }
  };

  const handleExportReport = () => {
    if (!detail) return;
    const payload = {
      exported_at: new Date().toISOString(),
      investigation_id: detail.id,
      title: detail.title,
      original_question: detail.original_question,
      status: detail.status,
      verification_status:
        verification && verification.findings.length > 0
          ? verification.overall_status
          : "awaiting_verification",
      summary: combined?.summary || plan?.summary || null,
      sql: primaryQuery?.executed_sql || primaryQuery?.sql_text || null,
      columns: primaryQuery?.columns ?? [],
      rows: primaryQuery?.rows ?? [],
      visualization: primaryQuery?.visualization ?? combined?.visualization ?? null,
      citations: combined?.document_evidence ?? [],
      cited_chunk_ids: Array.from(
        new Set([...(combined?.cited_chunk_ids ?? []), ...(plan?.cited_chunk_ids ?? [])])
      ),
      findings: verification?.findings ?? [],
      verification: verification ?? null,
      limitations: Array.from(
        new Set([...(combined?.limitations ?? []), ...(plan?.limitations ?? [])])
      ),
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `datapilot-investigation-${detail.id.slice(0, 8)}.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  };

  if (loading) return <LoadingState label="Loading investigation workspace…" />;
  if (error || !detail) {
    return <ErrorState message={error ?? "Investigation not found."} onRetry={loadWorkspace} />;
  }

  const verificationStatus =
    verification && verification.findings.length > 0
      ? verification.overall_status
      : "awaiting_verification";

  const activeSql = primaryQuery?.executed_sql || primaryQuery?.sql_text;
  const activeViz = primaryQuery?.visualization ?? combined?.visualization ?? null;
  const effectiveSummary = combined?.summary || plan?.summary || null;
  const effectiveLimitations = Array.from(
    new Set([...(combined?.limitations ?? []), ...(plan?.limitations ?? [])])
  );
  const effectiveDriftWarnings = Array.from(
    new Set([...(plan?.source_drift_warnings ?? []), ...resumeDriftWarnings])
  );
  const clarificationQuestions = Array.from(
    new Set([...(combined?.clarification_questions ?? []), ...(plan?.clarification_questions ?? [])])
  );
  const citedChunkIds = Array.from(
    new Set([...(combined?.cited_chunk_ids ?? []), ...(plan?.cited_chunk_ids ?? [])])
  );

  return (
    <div>
      <div className="mb-3">
        <Link
          href="/investigations"
          className="inline-flex items-center gap-1 text-xs font-medium text-slate-600 hover:text-slate-900"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          Back to Investigations
        </Link>
      </div>

      <PageHeader
        title={detail.original_question || detail.title}
        description={`Investigation ${detail.id} · Created ${formatDateTime(detail.created_at)}`}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge status={detail.status} />
            <StatusBadge status={verificationStatus} />
            <button
              type="button"
              onClick={handleExportReport}
              className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              Export Report
            </button>
          </div>
        }
      />

      {resumeError ? (
        <div className="mb-4">
          <ErrorState title="Resume failed" message={resumeError} />
        </div>
      ) : null}

      {effectiveDriftWarnings.length > 0 ? (
        <div
          role="status"
          className="mb-4 flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-900"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" aria-hidden="true" />
          <div>
            <div className="font-semibold">Source Drift Detected</div>
            <ul className="mt-1 list-disc pl-4">
              {effectiveDriftWarnings.map((w, idx) => (
                <li key={idx}>{w}</li>
              ))}
            </ul>
          </div>
        </div>
      ) : null}

      {clarificationQuestions.length > 0 || detail.status === "clarification_required" ? (
        <div
          role="status"
          className="mb-4 rounded-lg border border-amber-300 bg-amber-50 p-4 text-xs text-amber-950"
        >
          <div className="font-semibold">Clarification Required Before Execution</div>
          {clarificationQuestions.length > 0 ? (
            <ul className="mt-1.5 list-disc space-y-1 pl-4">
              {clarificationQuestions.map((q, idx) => (
                <li key={idx}>{q}</li>
              ))}
            </ul>
          ) : (
            <p className="mt-1">
              The router requested clarification for this question before executing SQL or document
              steps.
            </p>
          )}
        </div>
      ) : null}

      {(detail.status === "unanswerable" || detail.status === "failed") && plan?.error_message ? (
        <div className="mb-4">
          <ErrorState title={`Investigation ${detail.status}`} message={plan.error_message} />
        </div>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-12">
        {/* Main Investigation Area */}
        <div className="min-w-0 space-y-5 lg:col-span-8">
          <div className="flex flex-wrap gap-1 border-b border-slate-200">
            {TABS.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setTab(t.id)}
                className={`border-b-2 px-3.5 py-2 text-xs font-semibold transition-colors ${
                  tab === t.id
                    ? "border-cyan-700 text-cyan-800"
                    : "border-transparent text-slate-600 hover:text-slate-900"
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>

          {tab === "findings" ? (
            <div className="space-y-4">
              {effectiveSummary || effectiveLimitations.length > 0 ? (
                <div className="rounded-lg border border-slate-200 bg-white p-4">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-slate-700 uppercase">
                      Investigation Synthesis
                    </span>
                    {detail.status === "partially_completed" ? (
                      <StatusBadge status="partially_completed" />
                    ) : null}
                  </div>
                  {effectiveSummary ? (
                    <p className="mt-2 text-sm leading-relaxed text-slate-900">
                      {effectiveSummary}
                    </p>
                  ) : null}
                  {effectiveLimitations.length > 0 ? (
                    <div className="mt-3 flex items-start gap-2 rounded border border-amber-200 bg-amber-50 p-2.5 text-xs text-amber-900">
                      <AlertTriangle
                        className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-600"
                        aria-hidden="true"
                      />
                      <span>{effectiveLimitations.join(" ")}</span>
                    </div>
                  ) : null}
                </div>
              ) : null}

              {verification && verification.findings.length > 0 ? (
                <div className="space-y-3">
                  {verification.findings.map((f) => (
                    <FindingCard key={f.id} finding={f} onInspectWhy={setWhyFinding} />
                  ))}
                </div>
              ) : detail.status === "clarification_required" || detail.status === "unanswerable" ? null : (
                <EmptyState
                  title="No verified findings recorded yet"
                  description="Phase 14 verification is run explicitly via the Verification tab. Inspect SQL, Data, Charts, or Evidence, or open Verification to check claims."
                  action={
                    <button
                      type="button"
                      onClick={() => setTab("verification")}
                      className="rounded-md bg-[#0B1120] px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
                    >
                      Go to Verification
                    </button>
                  }
                />
              )}
            </div>
          ) : null}

          {tab === "sql" ? (
            activeSql && primaryQuery ? (
              <SQLViewer
                sql={activeSql}
                status={primaryQuery.status}
                queryExecutionId={primaryQuery.id}
                durationMs={primaryQuery.duration_ms}
                rowCount={primaryQuery.row_count}
                truncated={primaryQuery.truncated}
                title="Executed SQL for Investigation"
              />
            ) : (
              <EmptyState
                title="No SQL executed"
                description="This investigation did not execute a SQL query (for example, a document-only or failed route)."
              />
            )
          ) : null}

          {tab === "data" ? (
            primaryQuery ? (
              <ResultsTable
                columns={primaryQuery.columns}
                rows={primaryQuery.rows}
                rowCount={primaryQuery.row_count}
                truncated={primaryQuery.truncated}
              />
            ) : (
              <EmptyState
                title="No tabular data available"
                description="No SQL result snapshot is attached to this investigation."
              />
            )
          ) : null}

          {tab === "visualizations" ? <VisualizationPanel visualization={activeViz} /> : null}

          {tab === "analysis" ? (
            analysis ? (
              <StatisticalAnalysisPanel analysis={analysis} />
            ) : (
              <EmptyState
                title="No statistical analysis run"
                description="This investigation did not execute a Phase 13 statistical or ML analysis step. You can run standalone analysis from the Analysis page."
              />
            )
          ) : null}

          {tab === "evidence" ? (
            <div className="space-y-4">
              {combined?.document_evidence && combined.document_evidence.length > 0 ? (
                <div className="space-y-2.5 rounded-lg border border-slate-200 bg-white p-4">
                  <h3 className="text-xs font-semibold text-slate-800 uppercase">
                    Retrieved Document Passages ({combined.document_evidence.length})
                  </h3>
                  {combined.document_evidence.map((c) => (
                    <div
                      key={c.chunk_id}
                      className="rounded border border-slate-200 bg-slate-50 p-3 text-xs"
                    >
                      <div className="flex items-center gap-2 font-mono text-[11px] font-semibold text-slate-700">
                        <FileText className="h-3.5 w-3.5 text-cyan-700" aria-hidden="true" />
                        <span>
                          {c.filename} v{c.document_version} &middot; chunk #{c.chunk_index}
                          {c.page_start ? ` · p.${c.page_start}` : ""}
                        </span>
                      </div>
                      <p className="mt-1.5 whitespace-pre-wrap text-slate-800">{c.passage}</p>
                    </div>
                  ))}
                </div>
              ) : null}

              {!combined?.document_evidence?.length && citedChunkIds.length > 0 ? (
                <div className="space-y-2 rounded-lg border border-slate-200 bg-white p-4">
                  <h3 className="text-xs font-semibold text-slate-800 uppercase">
                    Cited Document Chunks ({citedChunkIds.length})
                  </h3>
                  {citedChunkIds.map((cid) => (
                    <div
                      key={cid}
                      className="rounded border border-slate-200 bg-slate-50 px-3 py-2 font-mono text-xs text-slate-800"
                    >
                      chunk:{cid}
                    </div>
                  ))}
                </div>
              ) : null}

              {verification && verification.evidence_records.length > 0 ? (
                <div className="space-y-2 rounded-lg border border-slate-200 bg-white p-4">
                  <h3 className="text-xs font-semibold text-slate-800 uppercase">
                    Persisted Phase 14 Evidence Records ({verification.evidence_records.length})
                  </h3>
                  {verification.evidence_records.map((ev) => (
                    <div
                      key={ev.id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-200 bg-slate-50 px-3 py-2 text-xs"
                    >
                      <span className="font-mono text-slate-800">{ev.source_reference}</span>
                      <div className="flex items-center gap-2">
                        <span className="rounded bg-slate-200/70 px-1.5 py-0.5 text-[10px] text-slate-700">
                          {ev.evidence_type}
                        </span>
                        {ev.is_stale ? (
                          <StatusBadge status="partially_supported" labelOverride="Stale" />
                        ) : null}
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                !combined?.document_evidence?.length &&
                !citedChunkIds.length && (
                  <EmptyState
                    title="No evidence records inspected yet"
                    description="Run Phase 14 verification or inspect a combined investigation with document citations."
                  />
                )
              )}
            </div>
          ) : null}

          {tab === "verification" ? (
            <VerificationPanel
              verification={verification}
              verifying={verifying}
              error={verifyError}
              onRunVerification={handleRunVerification}
              onInspectWhy={setWhyFinding}
            />
          ) : null}
        </div>

        {/* Context Side Panel */}
        <aside className="space-y-4 lg:col-span-4">
          <InvestigationTimeline
            route={plan?.route}
            status={detail.status}
            schemaFingerprint={plan?.schema_fingerprint ?? primaryQuery?.schema_fingerprint}
            steps={plan?.steps ?? []}
            resuming={resuming}
            onResume={handleResume}
          />
        </aside>
      </div>

      <WhyBelieveDrawer finding={whyFinding} onClose={() => setWhyFinding(null)} />
    </div>
  );
}
