"use client";

import { HelpCircle } from "lucide-react";
import { StatusBadge } from "@/components/ui/StatusBadge";
import type { FindingResponse } from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";

export function FindingCard({
  finding,
  onInspectWhy,
}: {
  finding: FindingResponse;
  onInspectWhy: (finding: FindingResponse) => void;
}) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-700 uppercase">
            {finding.finding_type.replace(/_/g, " ")}
          </span>
          <StatusBadge status={finding.verification_status} />
        </div>
        <button
          type="button"
          onClick={() => onInspectWhy(finding)}
          className="inline-flex items-center gap-1.5 rounded-md border border-cyan-300 bg-cyan-50 px-2.5 py-1 text-xs font-medium text-cyan-900 hover:bg-cyan-100"
        >
          <HelpCircle className="h-3.5 w-3.5 text-cyan-700" aria-hidden="true" />
          Why do you believe this?
        </button>
      </div>

      <p className="mt-2.5 text-sm leading-relaxed text-slate-900">{finding.finding_text}</p>

      <div className="mt-3 flex flex-wrap items-center gap-3 text-[11px] text-slate-500">
        <span>Method: {finding.generation_method.replace(/_/g, " ")}</span>
        <span>Recorded {formatDateTime(finding.created_at)}</span>
        <span className="font-mono">ID: {finding.id.slice(0, 8)}</span>
      </div>
    </div>
  );
}
