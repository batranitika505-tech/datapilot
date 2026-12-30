import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  HelpCircle,
  Loader2,
  MinusCircle,
  ShieldAlert,
  XCircle,
} from "lucide-react";

type BadgeTone = "emerald" | "amber" | "rose" | "cyan" | "violet" | "slate";

const TONE_CLASSES: Record<BadgeTone, string> = {
  emerald: "bg-emerald-50 text-emerald-800 border-emerald-200",
  amber: "bg-amber-50 text-amber-800 border-amber-200",
  rose: "bg-rose-50 text-rose-800 border-rose-200",
  cyan: "bg-cyan-50 text-cyan-800 border-cyan-200",
  violet: "bg-violet-50 text-violet-800 border-violet-200",
  slate: "bg-slate-100 text-slate-700 border-slate-200",
};

const STATUS_META: Record<string, { label: string; tone: BadgeTone; icon: typeof CheckCircle2 }> = {
  completed: { label: "Completed", tone: "emerald", icon: CheckCircle2 },
  ready: { label: "Ready", tone: "emerald", icon: CheckCircle2 },
  connected: { label: "Connected", tone: "emerald", icon: CheckCircle2 },
  supported: { label: "Verified / Supported", tone: "emerald", icon: CheckCircle2 },
  partially_completed: { label: "Partially Completed", tone: "amber", icon: AlertTriangle },
  partially_supported: { label: "Partially Supported", tone: "amber", icon: AlertTriangle },
  partial: { label: "Partial", tone: "amber", icon: AlertTriangle },
  running: { label: "Running", tone: "cyan", icon: Loader2 },
  pending: { label: "Pending", tone: "slate", icon: Clock },
  active: { label: "Active", tone: "cyan", icon: Clock },
  skipped: { label: "Skipped", tone: "slate", icon: MinusCircle },
  blocked: { label: "Blocked", tone: "amber", icon: ShieldAlert },
  failed: { label: "Failed", tone: "rose", icon: XCircle },
  error: { label: "Error", tone: "rose", icon: XCircle },
  contradicted: { label: "Contradicted", tone: "rose", icon: XCircle },
  unsupported: { label: "Unsupported", tone: "rose", icon: ShieldAlert },
  unverifiable: { label: "Unverifiable", tone: "slate", icon: HelpCircle },
  not_applicable: { label: "Not Applicable", tone: "slate", icon: MinusCircle },
  awaiting_verification: { label: "Awaiting Verification", tone: "violet", icon: HelpCircle },
  needs_clarification: { label: "Needs Clarification", tone: "amber", icon: HelpCircle },
};

export function StatusBadge({
  status,
  labelOverride,
}: {
  status: string;
  labelOverride?: string;
}) {
  const key = status.toLowerCase();
  const meta = STATUS_META[key] ?? {
    label: status.replace(/_/g, " "),
    tone: "slate" as BadgeTone,
    icon: HelpCircle,
  };
  const Icon = meta.icon;
  const spin = key === "running" ? "animate-spin" : "";

  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-xs font-medium whitespace-nowrap ${TONE_CLASSES[meta.tone]}`}
    >
      <Icon className={`h-3.5 w-3.5 shrink-0 ${spin}`} aria-hidden="true" />
      <span>{labelOverride ?? meta.label}</span>
    </span>
  );
}
