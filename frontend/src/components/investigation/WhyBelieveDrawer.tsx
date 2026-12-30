"use client";

import { useEffect, useState } from "react";
import { AlertTriangle, FileText, X } from "lucide-react";
import { ErrorState, LoadingState } from "@/components/ui/StateViews";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { getFindingEvidence, getFindingVerification } from "@/lib/api/verification";
import type {
  FindingEvidenceLinkResponse,
  FindingResponse,
  VerificationRunResponse,
} from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";

export function WhyBelieveDrawer({
  finding,
  onClose,
}: {
  finding: FindingResponse | null;
  onClose: () => void;
}) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [evidenceLinks, setEvidenceLinks] = useState<FindingEvidenceLinkResponse[]>([]);
  const [runs, setRuns] = useState<VerificationRunResponse[]>([]);

  useEffect(() => {
    if (!finding) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    Promise.all([getFindingEvidence(finding.id), getFindingVerification(finding.id)])
      .then(([ev, vr]) => {
        if (!cancelled) {
          setEvidenceLinks(ev);
          setRuns(vr);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Failed to load evidence traceability.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [finding]);

  if (!finding) return null;

  const latestRun = runs[runs.length - 1] ?? null;

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div className="fixed inset-0 bg-slate-950/50" onClick={onClose} aria-hidden="true" />
      <aside
        role="dialog"
        aria-label="Evidence and Verification Traceability"
        className="relative z-10 flex h-full w-full max-w-2xl flex-col bg-white shadow-2xl"
      >
        <div className="flex items-center justify-between border-b border-slate-200 bg-[#0B1120] px-5 py-4 text-white">
          <div>
            <h2 className="text-sm font-semibold">Why do you believe this?</h2>
            <p className="text-xs text-slate-300">
              Evidence provenance, claim decomposition &amp; deterministic verification
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close traceability drawer"
            className="rounded p-1 text-slate-300 hover:bg-slate-800 hover:text-white"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="flex-1 space-y-5 overflow-y-auto p-5">
          <div className="rounded-lg border border-slate-200 bg-slate-50 p-4">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-semibold text-slate-700 uppercase">Finding Claim</span>
              <StatusBadge status={finding.verification_status} />
            </div>
            <p className="mt-2 text-sm font-medium text-slate-900">{finding.finding_text}</p>
          </div>

          {loading ? <LoadingState label="Loading evidence and verification runs…" /> : null}
          {error ? <ErrorState message={error} /> : null}

          {!loading && !error ? (
            <>
              {/* Decomposed Claims */}
              {latestRun && latestRun.decomposed_claims.length > 0 ? (
                <section className="space-y-2">
                  <h3 className="text-xs font-semibold text-slate-800 uppercase">
                    Claim Decomposition ({latestRun.decomposed_claims.length})
                  </h3>
                  <div className="space-y-2">
                    {latestRun.decomposed_claims.map((dc, idx) => (
                      <div key={idx} className="rounded-md border border-slate-200 bg-white p-3 text-xs">
                        <div className="flex items-center justify-between gap-2">
                          <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-slate-700">
                            {dc.claim_kind}
                          </span>
                          <StatusBadge status={dc.status} />
                        </div>
                        <p className="mt-1.5 font-medium text-slate-900">{dc.claim_text}</p>
                        <p className="mt-1 text-slate-600">{dc.reason}</p>
                      </div>
                    ))}
                  </div>
                </section>
              ) : null}

              {/* Linked Evidence */}
              <section className="space-y-2">
                <h3 className="text-xs font-semibold text-slate-800 uppercase">
                  Supporting Evidence ({evidenceLinks.length})
                </h3>
                {evidenceLinks.length === 0 ? (
                  <p className="text-xs text-slate-500">No evidence records linked to this finding.</p>
                ) : (
                  <div className="space-y-2">
                    {evidenceLinks.map((lnk) => (
                      <div
                        key={lnk.evidence.id}
                        className="rounded-md border border-slate-200 bg-white p-3 text-xs"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-1.5 font-mono font-semibold text-slate-800">
                            <FileText className="h-3.5 w-3.5 text-cyan-700" aria-hidden="true" />
                            <span>{lnk.evidence.source_reference}</span>
                          </div>
                          <div className="flex items-center gap-1.5">
                            <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600">
                              {lnk.evidence.evidence_type}
                            </span>
                            {lnk.evidence.is_stale ? (
                              <StatusBadge status="partially_supported" labelOverride="Stale Source" />
                            ) : null}
                          </div>
                        </div>
                        <div className="mt-1.5 flex flex-wrap gap-3 text-[11px] text-slate-500">
                          {lnk.evidence.source_version !== null ? (
                            <span>Version: v{lnk.evidence.source_version}</span>
                          ) : null}
                          {lnk.evidence.schema_fingerprint ? (
                            <span className="font-mono">
                              Fingerprint: {lnk.evidence.schema_fingerprint.slice(0, 12)}
                            </span>
                          ) : null}
                          {lnk.evidence.source_timestamp ? (
                            <span>Captured: {formatDateTime(lnk.evidence.source_timestamp)}</span>
                          ) : null}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </section>

              {/* Deterministic Checks */}
              {latestRun && latestRun.deterministic_checks.length > 0 ? (
                <section className="space-y-2">
                  <h3 className="text-xs font-semibold text-slate-800 uppercase">
                    Deterministic Verification Checks
                  </h3>
                  <div className="space-y-2">
                    {latestRun.deterministic_checks.map((chk, idx) => (
                      <div key={idx} className="rounded-md border border-slate-200 bg-white p-3 text-xs">
                        <div className="flex items-center justify-between">
                          <span className="font-mono font-semibold text-slate-800">
                            {chk.check_type}
                          </span>
                          <StatusBadge status={chk.status} />
                        </div>
                        <p className="mt-1 text-slate-700">{chk.detail}</p>
                        {chk.issue_codes.length > 0 ? (
                          <div className="mt-1.5 flex flex-wrap gap-1">
                            {chk.issue_codes.map((ic) => (
                              <span
                                key={ic}
                                className="rounded bg-amber-50 px-1.5 py-0.5 font-mono text-[10px] text-amber-800"
                              >
                                {ic}
                              </span>
                            ))}
                          </div>
                        ) : null}
                      </div>
                    ))}
                  </div>
                </section>
              ) : null}

              {/* Limitations & Advisory Semantic Check */}
              {latestRun && latestRun.limitations.length > 0 ? (
                <div className="rounded-md border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
                  <div className="flex items-start gap-2">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" aria-hidden="true" />
                    <div>
                      <div className="font-semibold">Verification Limitations</div>
                      <ul className="mt-1 list-disc pl-4">
                        {latestRun.limitations.map((lim, i) => (
                          <li key={i}>{lim}</li>
                        ))}
                      </ul>
                    </div>
                  </div>
                </div>
              ) : null}
            </>
          ) : null}
        </div>
      </aside>
    </div>
  );
}
