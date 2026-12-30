"use client";

import { useState, type FormEvent } from "react";
import { Database, Play, Plus, RefreshCw, Trash2 } from "lucide-react";
import { StatusBadge } from "@/components/ui/StatusBadge";
import {
  createConnection,
  deleteConnection,
  refreshConnectionSchema,
  testConnection,
} from "@/lib/api/connections";
import type { ConnectionResponse } from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";

export function ConnectionManagerPanel({
  connections,
  selectedConnectionId,
  onSelectConnection,
  onConnectionsChanged,
}: {
  connections: ConnectionResponse[];
  selectedConnectionId: string | null;
  onSelectConnection: (id: string) => void;
  onConnectionsChanged: () => Promise<void>;
}) {
  const [showForm, setShowForm] = useState(false);
  const [name, setName] = useState("");
  const [host, setHost] = useState("localhost");
  const [port, setPort] = useState("5432");
  const [databaseName, setDatabaseName] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [executionUsername, setExecutionUsername] = useState("");
  const [executionPassword, setExecutionPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setFeedback(null);
    try {
      const created = await createConnection({
        name: name.trim(),
        db_type: "postgresql",
        host: host.trim(),
        port: Number(port) || 5432,
        database_name: databaseName.trim(),
        username: username.trim(),
        password,
        execution_username: executionUsername.trim() || null,
        execution_password: executionPassword || null,
      });
      // Clear sensitive password fields immediately after submission
      setPassword("");
      setExecutionPassword("");
      setName("");
      setDatabaseName("");
      setUsername("");
      setExecutionUsername("");
      setShowForm(false);
      setFeedback({ kind: "ok", text: `Connection "${created.name}" saved with encrypted credentials.` });
      await onConnectionsChanged();
      onSelectConnection(created.id);
    } catch (err) {
      setFeedback({
        kind: "err",
        text: err instanceof Error ? err.message : "Failed to save connection.",
      });
    } finally {
      setSubmitting(false);
    }
  };

  const handleTest = async (connId: string) => {
    setBusyId(connId);
    setFeedback(null);
    try {
      const res = await testConnection(connId);
      setFeedback({
        kind: res.success ? "ok" : "err",
        text: res.success
          ? `Connection verified${res.server_version ? ` (${res.server_version})` : ""}.`
          : `${res.message}`,
      });
      await onConnectionsChanged();
    } catch (err) {
      setFeedback({
        kind: "err",
        text: err instanceof Error ? err.message : "Connection test failed.",
      });
    } finally {
      setBusyId(null);
    }
  };

  const handleRefresh = async (connId: string) => {
    setBusyId(connId);
    setFeedback(null);
    try {
      const res = await refreshConnectionSchema(connId);
      setFeedback({
        kind: "ok",
        text: `Schema refreshed: ${res.schemas_count} schemas, ${res.tables_count} tables, ${res.relationships_count} relationships.`,
      });
      await onConnectionsChanged();
      onSelectConnection(connId);
    } catch (err) {
      setFeedback({
        kind: "err",
        text: err instanceof Error ? err.message : "Schema refresh failed.",
      });
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (conn: ConnectionResponse) => {
    setBusyId(conn.id);
    setFeedback(null);
    try {
      await deleteConnection(conn.id);
      setFeedback({ kind: "ok", text: `Connection "${conn.name}" deleted.` });
      await onConnectionsChanged();
    } catch (err) {
      setFeedback({
        kind: "err",
        text: err instanceof Error ? err.message : "Failed to delete connection.",
      });
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold text-slate-900">PostgreSQL Connections</h2>
        <button
          type="button"
          onClick={() => setShowForm((v) => !v)}
          className="inline-flex items-center gap-1.5 rounded-md bg-[#0B1120] px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
        >
          <Plus className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />
          {showForm ? "Cancel" : "Add Connection"}
        </button>
      </div>

      {feedback ? (
        <div
          role={feedback.kind === "err" ? "alert" : "status"}
          className={`rounded-md border px-3.5 py-2.5 text-xs ${
            feedback.kind === "ok"
              ? "border-emerald-200 bg-emerald-50 text-emerald-900"
              : "border-rose-200 bg-rose-50 text-rose-900"
          }`}
        >
          {feedback.text}
        </div>
      ) : null}

      {showForm ? (
        <form
          onSubmit={handleCreate}
          className="space-y-3 rounded-lg border border-slate-200 bg-white p-4"
        >
          <div className="text-xs font-semibold text-slate-800">
            New PostgreSQL Connection (passwords are encrypted at rest by the backend)
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block text-xs">
              <span className="font-medium text-slate-700">Connection Name *</span>
              <input
                type="text"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g. NovaLab Analytics"
                className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-xs focus:border-cyan-600 focus:outline-none"
              />
            </label>
            <label className="block text-xs">
              <span className="font-medium text-slate-700">Database Name *</span>
              <input
                type="text"
                required
                value={databaseName}
                onChange={(e) => setDatabaseName(e.target.value)}
                placeholder="e.g. novalab"
                className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-xs focus:border-cyan-600 focus:outline-none"
              />
            </label>
            <label className="block text-xs">
              <span className="font-medium text-slate-700">Host *</span>
              <input
                type="text"
                required
                value={host}
                onChange={(e) => setHost(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-xs focus:border-cyan-600 focus:outline-none"
              />
            </label>
            <label className="block text-xs">
              <span className="font-medium text-slate-700">Port *</span>
              <input
                type="number"
                required
                value={port}
                onChange={(e) => setPort(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-xs focus:border-cyan-600 focus:outline-none"
              />
            </label>
            <label className="block text-xs">
              <span className="font-medium text-slate-700">Inspection Username *</span>
              <input
                type="text"
                required
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-xs focus:border-cyan-600 focus:outline-none"
              />
            </label>
            <label className="block text-xs">
              <span className="font-medium text-slate-700">Inspection Password *</span>
              <input
                type="password"
                required
                autoComplete="new-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-xs focus:border-cyan-600 focus:outline-none"
              />
            </label>
            <label className="block text-xs">
              <span className="font-medium text-slate-700">Read-Only Query Role (optional)</span>
              <input
                type="text"
                value={executionUsername}
                onChange={(e) => setExecutionUsername(e.target.value)}
                placeholder="e.g. datapilot_query_reader"
                className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-xs focus:border-cyan-600 focus:outline-none"
              />
            </label>
            <label className="block text-xs">
              <span className="font-medium text-slate-700">Query Role Password (optional)</span>
              <input
                type="password"
                autoComplete="new-password"
                value={executionPassword}
                onChange={(e) => setExecutionPassword(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-xs focus:border-cyan-600 focus:outline-none"
              />
            </label>
          </div>
          <div className="flex justify-end gap-2 pt-1">
            <button
              type="submit"
              disabled={submitting}
              className="rounded-md bg-cyan-700 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-cyan-800 disabled:opacity-50"
            >
              {submitting ? "Saving…" : "Save Connection"}
            </button>
          </div>
        </form>
      ) : null}

      <div className="space-y-2.5">
        {connections.map((conn) => {
          const selected = conn.id === selectedConnectionId;
          const busy = busyId === conn.id;
          return (
            <div
              key={conn.id}
              className={`rounded-lg border p-3.5 transition-colors ${
                selected
                  ? "border-cyan-500 bg-cyan-50/30"
                  : "border-slate-200 bg-white hover:border-slate-300"
              }`}
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <button
                  type="button"
                  onClick={() => onSelectConnection(conn.id)}
                  className="text-left"
                >
                  <div className="flex items-center gap-2">
                    <Database className="h-4 w-4 text-cyan-700" aria-hidden="true" />
                    <span className="text-sm font-semibold text-slate-900">{conn.name}</span>
                  </div>
                  <div className="mt-0.5 font-mono text-[11px] text-slate-500">
                    {conn.host}:{conn.port}/{conn.database_name} (user: {conn.username})
                  </div>
                </button>
                <StatusBadge status={conn.status} />
              </div>

              <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-2.5 text-[11px] text-slate-500">
                <span>
                  {conn.last_refreshed_at
                    ? `Refreshed ${formatDateTime(conn.last_refreshed_at)}`
                    : "Schema not refreshed yet"}
                </span>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => handleTest(conn.id)}
                    className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                  >
                    <Play className="h-3 w-3" aria-hidden="true" />
                    Test
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => handleRefresh(conn.id)}
                    className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                  >
                    <RefreshCw className={`h-3 w-3 ${busy ? "animate-spin" : ""}`} aria-hidden="true" />
                    Refresh Schema
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => handleDelete(conn)}
                    className="inline-flex items-center gap-1 rounded border border-rose-200 bg-white px-2 py-1 text-[11px] font-medium text-rose-700 hover:bg-rose-50 disabled:opacity-50"
                    aria-label={`Delete ${conn.name}`}
                  >
                    <Trash2 className="h-3 w-3" aria-hidden="true" />
                  </button>
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
