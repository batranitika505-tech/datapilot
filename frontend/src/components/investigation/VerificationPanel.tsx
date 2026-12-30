"use client";

import { useState } from "react";
import { ShieldCheck } from "lucide-react";
import { FindingCard } from "@/components/investigation/FindingCard";
import { EmptyState, ErrorState } from "@/components/ui/StateViews";
import { StatusBadge } from "@/components/ui/StatusBadge";
import type {
  FindingResponse,
  InvestigationVerificationResponse,
} from "@/lib/api/types";

export function VerificationPanel({
  verification,
  verifying,
  error,
  onRunVerification,
  onInspectWhy,
}: {
  verification: InvestigationVerificationResponse | null;
  verifying: boolean;
  error: string | null;
  onRunVerification: (includeSemantic: boolean) => Promise<void>;
  onInspectWhy: (finding: FindingResponse) => void;
}) {
  const [includeSemantic, setIncludeSemantic] = useState(false);

  const hasRun = Boolean(verification && verification.findings.length > 0);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white p-4">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-sm font-semibold text-slate-900">
              Phase 14 Evidence &amp; Verification Engine
            </h2>
            <StatusBadge
              status={hasRun && verification ? verification.overall_status : "awaiting_verification"}
            />
          </div>
          <p className="mt-1 text-xs text-slate-600">
            Phase 14 verification is triggered explicitly and runs deterministic SQL, numerical,
            document citation, visualization, and statistical checks.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-1.5 text-xs text-slate-700">
            <input
              type="checkbox"
              checked={includeSemantic}
              onChange={(e) => setIncludeSemantic(e.target.checked)}
              className="rounded border-slate-300"
            />
            <span>Include advisory LLM semantic check</span>
          </label>
          <button
            type="button"
            disabled={verifying}
            onClick={() => onRunVerification(includeSemantic)}
            className="inline-flex items-center gap-1.5 rounded-md bg-[#0B1120] px-3.5 py-2 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            <ShieldCheck className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />
            {verifying ? "Verifying…" : hasRun ? "Re-run Verification" : "Verify Investigation"}
          </button>
        </div>
      </div>

      {error ? <ErrorState title="Verification request failed" message={error} /> : null}

      {!hasRun ? (
        <EmptyState
          title="Verification not yet requested"
          description="Completing an investigation does not automatically verify its claims. Click 'Verify Investigation' to run deterministic checks and inspect evidence traceability."
        />
      ) : (
        <div className="space-y-3">
          {verification?.limitations && verification.limitations.length > 0 ? (
            <div className="rounded-md border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900">
              {verification.limitations.join(" ")}
            </div>
          ) : null}
          {verification?.findings.map((f) => (
            <FindingCard key={f.id} finding={f} onInspectWhy={onInspectWhy} />
          ))}
        </div>
      )}
    </div>
  );
}
