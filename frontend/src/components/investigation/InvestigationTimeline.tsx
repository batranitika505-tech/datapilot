"use client";

import { AlertTriangle, GitBranch, Play } from "lucide-react";
import { StatusBadge } from "@/components/ui/StatusBadge";
import type { InvestigationStepResponse } from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";

export function InvestigationTimeline({
  route,
  status,
  schemaFingerprint,
  steps,
  resuming,
  onResume,
}: {
  route?: string | null;
  status: string;
  schemaFingerprint?: string | null;
  steps: InvestigationStepResponse[];
  resuming?: boolean;
  onResume?: () => void;
}) {
  const canResume = status === "failed" || status === "partially_completed";
  const completedCount = steps.filter((s) => s.status === "completed").length;

  return (
    <div className="space-y-4 rounded-lg border border-slate-200 bg-white p-4">
      <div className="flex items-start justify-between gap-2 border-b border-slate-100 pb-3">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">Investigation Plan</h2>
          <p className="mt-0.5 text-xs text-slate-500">
            {steps.length > 0
              ? `${completedCount} of ${steps.length} steps completed`
              : "No orchestration steps recorded"}
            {route ? ` · Route: ${route.replace(/_/g, " ")}` : ""}
          </p>
        </div>
        <StatusBadge status={status} />
      </div>

      {schemaFingerprint ? (
        <div className="rounded border border-slate-200 bg-slate-50 px-2.5 py-1.5 font-mono text-[11px] text-slate-600">
          Schema fingerprint: {schemaFingerprint.slice(0, 16)}…
        </div>
      ) : null}

      {status === "running" ? (
        <div className="flex items-start gap-2 rounded border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-600" aria-hidden="true" />
          <span>
            Investigation is currently marked running. Concurrent resume requests are rejected
            with 409 Conflict.
          </span>
        </div>
      ) : null}

      {canResume && onResume ? (
        <button
          type="button"
          disabled={resuming}
          onClick={onResume}
          className="inline-flex w-full items-center justify-center gap-1.5 rounded-md bg-cyan-700 px-3 py-2 text-xs font-medium text-white hover:bg-cyan-800 disabled:opacity-50"
        >
          <Play className="h-3.5 w-3.5" aria-hidden="true" />
          {resuming ? "Resuming investigation…" : "Resume Investigation"}
        </button>
      ) : null}

      {steps.length > 0 ? (
        <ol className="space-y-2.5">
          {steps.map((step) => (
            <li
              key={step.id}
              className="rounded-md border border-slate-200 bg-slate-50/60 p-2.5 text-xs"
            >
              <div className="flex items-start justify-between gap-2">
                <div className="font-medium text-slate-900">
                  {step.sequence_order}. {step.description}
                </div>
                <StatusBadge status={step.status} />
              </div>
              <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
                <span className="font-mono">{step.step_type}</span>
                <span>&middot; attempts: {step.attempt_count}</span>
                {step.depends_on.length > 0 ? (
                  <span className="inline-flex items-center gap-0.5">
                    <GitBranch className="h-3 w-3" aria-hidden="true" />
                    deps: {step.depends_on.join(", ")}
                  </span>
                ) : null}
              </div>
              {step.error_message ? (
                <div className="mt-1.5 rounded border border-rose-200 bg-rose-50 px-2 py-1 text-[11px] text-rose-800">
                  {step.error_message}
                </div>
              ) : null}
              {step.completed_at ? (
                <div className="mt-1 text-[10px] text-slate-400">
                  Completed {formatDateTime(step.completed_at)}
                </div>
              ) : null}
            </li>
          ))}
        </ol>
      ) : null}
    </div>
  );
}
