"use client";

import Link from "next/link";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { KeyRound, Plus, Power, RefreshCw, ShieldOff, Workflow } from "lucide-react";
import { PageHeader } from "@/components/layout/PageHeader";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/StateViews";
import { StatusBadge } from "@/components/ui/StatusBadge";
import {
  createAutomationCredential,
  listAutomationCredentials,
  listAutomationExecutions,
  listMetricMonitors,
  revokeAutomationCredential,
  updateMetricMonitor,
  type AutomationCredential,
  type AutomationExecution,
  type MetricMonitor,
} from "@/lib/api/automation";
import { formatDateTime } from "@/lib/format";

const DEFAULT_SCOPES = [
  "automation:execute",
  "investigations:create",
  "investigations:read",
  "reports:read",
  "documents:create",
  "documents:read",
];

export default function AutomationPage() {
  const [credentials, setCredentials] = useState<AutomationCredential[]>([]);
  const [monitors, setMonitors] = useState<MetricMonitor[]>([]);
  const [executions, setExecutions] = useState<AutomationExecution[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [credName, setCredName] = useState("");
  const [creatingCred, setCreatingCred] = useState(false);
  const [newTokenBanner, setNewTokenBanner] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [creds, mons, execs] = await Promise.all([
        listAutomationCredentials(),
        listMetricMonitors(),
        listAutomationExecutions(25, 0),
      ]);
      setCredentials(creds);
      setMonitors(mons);
      setExecutions(execs.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load automation data.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleCreateCredential = async (e: FormEvent) => {
    e.preventDefault();
    if (!credName.trim()) return;
    setCreatingCred(true);
    setError(null);
    try {
      const created = await createAutomationCredential({
        name: credName.trim(),
        scopes: DEFAULT_SCOPES,
        expires_in_days: 90,
      });
      setNewTokenBanner(created.plaintext_token);
      setCredName("");
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create credential.");
    } finally {
      setCreatingCred(false);
    }
  };

  const handleRevoke = async (id: string) => {
    try {
      await revokeAutomationCredential(id);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to revoke credential.");
    }
  };

  const handleToggleMonitor = async (m: MetricMonitor) => {
    try {
      await updateMetricMonitor(m.id, { is_enabled: !m.is_enabled });
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update monitor.");
    }
  };

  return (
    <div>
      <PageHeader
        title="n8n Automation & Scheduled Monitors"
        description="Manage scoped machine credentials, scheduled metric monitors, and traceable n8n automation executions. Workflow orchestration runs in n8n while DataPilot enforces ownership, SQL safety, and verification."
        actions={
          <button
            type="button"
            onClick={() => void loadAll()}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            Refresh
          </button>
        }
      />

      {error ? <ErrorState message={error} onRetry={() => void loadAll()} /> : null}

      {newTokenBanner ? (
        <div className="mb-5 rounded-lg border border-amber-300 bg-amber-50 p-4 text-xs text-amber-950">
          <div className="font-semibold">
            Copy your new n8n Automation Token now — it will not be shown again:
          </div>
          <code className="mt-1.5 block break-all rounded bg-white px-3 py-2 font-mono text-xs text-slate-900 ring-1 ring-amber-200">
            {newTokenBanner}
          </code>
          <button
            type="button"
            onClick={() => setNewTokenBanner(null)}
            className="mt-2 text-xs font-medium text-amber-900 underline"
          >
            Dismiss
          </button>
        </div>
      ) : null}

      {loading ? (
        <LoadingState message="Loading automation credentials, monitors, and execution history..." />
      ) : (
        <div className="space-y-6">
          {/* Machine Credentials */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
              <div className="flex items-center gap-2">
                <KeyRound className="h-4 w-4 text-cyan-700" aria-hidden="true" />
                <h2 className="text-sm font-semibold text-slate-900">
                  Machine Integration Credentials ({credentials.length})
                </h2>
              </div>
              <form onSubmit={handleCreateCredential} className="flex items-center gap-2">
                <input
                  type="text"
                  value={credName}
                  onChange={(e) => setCredName(e.target.value)}
                  placeholder="e.g. n8n-local-scheduler"
                  className="rounded-md border border-slate-300 px-2.5 py-1.5 text-xs focus:border-cyan-600 focus:outline-none"
                />
                <button
                  type="submit"
                  disabled={creatingCred || !credName.trim()}
                  className="inline-flex items-center gap-1 rounded-md bg-[#0B1120] px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                >
                  <Plus className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />
                  Issue Token
                </button>
              </form>
            </div>

            {credentials.length === 0 ? (
              <div className="mt-4">
                <EmptyState
                  title="No automation credentials"
                  description="Issue a scoped machine token to authenticate n8n workflows against DataPilot."
                />
              </div>
            ) : (
              <div className="mt-3 overflow-x-auto">
                <table className="min-w-full text-left text-xs">
                  <thead className="border-b border-slate-200 text-slate-500">
                    <tr>
                      <th className="py-2 pr-4 font-medium">Name</th>
                      <th className="py-2 pr-4 font-medium">Prefix</th>
                      <th className="py-2 pr-4 font-medium">Scopes</th>
                      <th className="py-2 pr-4 font-medium">Status</th>
                      <th className="py-2 pr-4 font-medium">Last Used</th>
                      <th className="py-2 text-right font-medium">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {credentials.map((c) => (
                      <tr key={c.id}>
                        <td className="py-2.5 pr-4 font-medium text-slate-900">{c.name}</td>
                        <td className="py-2.5 pr-4 font-mono text-slate-600">{c.key_prefix}…</td>
                        <td className="py-2.5 pr-4 text-slate-600">{c.scopes_json.join(", ")}</td>
                        <td className="py-2.5 pr-4">
                          <StatusBadge status={c.is_active && !c.revoked_at ? "ready" : "failed"} />
                        </td>
                        <td className="py-2.5 pr-4 text-slate-500">
                          {c.last_used_at ? formatDateTime(c.last_used_at) : "Never"}
                        </td>
                        <td className="py-2.5 text-right">
                          {c.is_active && !c.revoked_at ? (
                            <button
                              type="button"
                              onClick={() => void handleRevoke(c.id)}
                              className="inline-flex items-center gap-1 rounded border border-rose-200 bg-rose-50 px-2 py-1 text-[11px] font-medium text-rose-700 hover:bg-rose-100"
                            >
                              <ShieldOff className="h-3 w-3" aria-hidden="true" />
                              Revoke
                            </button>
                          ) : (
                            <span className="text-slate-400">Revoked</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* Metric Monitors */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <div className="flex items-center gap-2 border-b border-slate-100 pb-3">
              <Workflow className="h-4 w-4 text-cyan-700" aria-hidden="true" />
              <h2 className="text-sm font-semibold text-slate-900">
                Scheduled Metric Monitors ({monitors.length})
              </h2>
            </div>

            {monitors.length === 0 ? (
              <div className="mt-4">
                <EmptyState
                  title="No metric monitors configured"
                  description="Create approved metric monitors via /api/automation/monitors to let n8n run scheduled checks."
                />
              </div>
            ) : (
              <div className="mt-3 overflow-x-auto">
                <table className="min-w-full text-left text-xs">
                  <thead className="border-b border-slate-200 text-slate-500">
                    <tr>
                      <th className="py-2 pr-4 font-medium">Monitor</th>
                      <th className="py-2 pr-4 font-medium">Target</th>
                      <th className="py-2 pr-4 font-medium">Rule</th>
                      <th className="py-2 pr-4 font-medium">Schedule</th>
                      <th className="py-2 pr-4 font-medium">Status</th>
                      <th className="py-2 text-right font-medium">Toggle</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {monitors.map((m) => (
                      <tr key={m.id}>
                        <td className="py-2.5 pr-4 font-medium text-slate-900">{m.name}</td>
                        <td className="py-2.5 pr-4 font-mono text-slate-600">
                          {m.schema_name}.{m.table_name}.{m.value_column}
                        </td>
                        <td className="py-2.5 pr-4 text-slate-600">
                          {m.aggregation}({m.comparison_method}: {m.threshold_value})
                        </td>
                        <td className="py-2.5 pr-4 font-mono text-slate-500">
                          {m.schedule_cron} ({m.timezone})
                        </td>
                        <td className="py-2.5 pr-4">
                          <StatusBadge status={m.is_enabled ? "completed" : "blocked"} />
                        </td>
                        <td className="py-2.5 text-right">
                          <button
                            type="button"
                            onClick={() => void handleToggleMonitor(m)}
                            className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50"
                          >
                            <Power className="h-3 w-3" aria-hidden="true" />
                            {m.is_enabled ? "Disable" : "Enable"}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* Execution History */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <h2 className="border-b border-slate-100 pb-3 text-sm font-semibold text-slate-900">
              Recent Automation Executions ({executions.length})
            </h2>

            {executions.length === 0 ? (
              <div className="mt-4">
                <EmptyState
                  title="No automation executions yet"
                  description="Executions triggered by n8n schedules or webhooks will appear here with correlation IDs and linked investigations."
                />
              </div>
            ) : (
              <div className="mt-3 overflow-x-auto">
                <table className="min-w-full text-left text-xs">
                  <thead className="border-b border-slate-200 text-slate-500">
                    <tr>
                      <th className="py-2 pr-4 font-medium">Workflow</th>
                      <th className="py-2 pr-4 font-medium">Status</th>
                      <th className="py-2 pr-4 font-medium">Observed / Threshold</th>
                      <th className="py-2 pr-4 font-medium">Investigation</th>
                      <th className="py-2 pr-4 font-medium">Notification</th>
                      <th className="py-2 pr-4 font-medium">Started</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {executions.map((ex) => (
                      <tr key={ex.id}>
                        <td className="py-2.5 pr-4">
                          <div className="font-medium text-slate-900">{ex.workflow_name}</div>
                          <div className="font-mono text-[11px] text-slate-400">
                            {ex.correlation_id}
                          </div>
                        </td>
                        <td className="py-2.5 pr-4">
                          <StatusBadge status={ex.status} />
                          {ex.error_message ? (
                            <div className="mt-1 max-w-xs truncate text-[11px] text-rose-600">
                              {ex.error_message}
                            </div>
                          ) : null}
                        </td>
                        <td className="py-2.5 pr-4 font-mono text-slate-600">
                          {ex.observed_value !== null ? ex.observed_value : "—"} /{" "}
                          {ex.threshold_value !== null ? ex.threshold_value : "—"}
                        </td>
                        <td className="py-2.5 pr-4">
                          {ex.investigation_id ? (
                            <Link
                              href={`/investigations/${ex.investigation_id}`}
                              className="font-medium text-cyan-700 hover:underline"
                            >
                              View Investigation
                            </Link>
                          ) : (
                            <span className="text-slate-400">—</span>
                          )}
                        </td>
                        <td className="py-2.5 pr-4">
                          <StatusBadge status={ex.notification_status} />
                        </td>
                        <td className="py-2.5 pr-4 text-slate-500">
                          {formatDateTime(ex.started_at)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      )}
    </div>
  );
}
