"use client";

import { useCallback, useEffect, useState } from "react";
import { KeyRound, ShieldAlert, Users } from "lucide-react";
import { useAuth } from "@/components/auth/AuthProvider";
import {
  adminClaimLegacy,
  adminCreateResetToken,
  adminListAuditLogs,
  adminListUsers,
  adminUpdateUser,
} from "@/lib/api/auth";
import { ApiClientError } from "@/lib/api/client";
import type {
  SecurityAuditLogResponse,
  UserProfileResponse,
  UserRole,
} from "@/lib/api/types";

export default function AdminSecurityPage() {
  const { user } = useAuth();
  const [users, setUsers] = useState<UserProfileResponse[]>([]);
  const [logs, setLogs] = useState<SecurityAuditLogResponse[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [issuedToken, setIssuedToken] = useState<{ email: string; token: string } | null>(null);

  const loadData = useCallback(async () => {
    try {
      const [u, l] = await Promise.all([adminListUsers(), adminListAuditLogs(50)]);
      setUsers(u);
      setLogs(l);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.detail : "Failed to load admin data.");
    }
  }, []);

  useEffect(() => {
    if (user?.role === "admin") {
      void loadData();
    }
  }, [loadData, user?.role]);

  if (user?.role !== "admin") {
    return (
      <div className="rounded-lg border border-amber-200 bg-amber-50 p-6 text-sm text-amber-900">
        Administrator role is required to access security management.
      </div>
    );
  }

  const handleRoleChange = async (userId: string, role: UserRole) => {
    try {
      await adminUpdateUser(userId, { role });
      setNotice("Updated user role.");
      await loadData();
    } catch (err) {
      setError(err instanceof ApiClientError ? err.detail : "Failed to update role.");
    }
  };

  const handleToggleActive = async (target: UserProfileResponse) => {
    try {
      await adminUpdateUser(target.id, { is_active: !target.is_active });
      setNotice(`${target.is_active ? "Disabled" : "Enabled"} ${target.email}.`);
      await loadData();
    } catch (err) {
      setError(err instanceof ApiClientError ? err.detail : "Failed to update user status.");
    }
  };

  const handleIssueResetToken = async (target: UserProfileResponse) => {
    try {
      const res = await adminCreateResetToken(target.id);
      setIssuedToken({ email: target.email, token: res.reset_token });
      setNotice(`Issued single-use reset token for ${target.email}.`);
      await loadData();
    } catch (err) {
      setError(err instanceof ApiClientError ? err.detail : "Failed to issue reset token.");
    }
  };

  const handleClaimLegacy = async () => {
    try {
      const res = await adminClaimLegacy();
      setNotice(`Claimed ${res.total_claimed} legacy unowned records.`);
      await loadData();
    } catch (err) {
      setError(err instanceof ApiClientError ? err.detail : "Failed to claim legacy records.");
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Admin Security Console</h1>
          <p className="text-sm text-slate-600">
            Manage users, RBAC roles, password reset tokens, legacy record ownership, and audit logs.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void handleClaimLegacy()}
          className="rounded-md bg-slate-900 px-3.5 py-2 text-xs font-semibold text-white hover:bg-slate-800"
        >
          Claim Legacy Unowned Records
        </button>
      </div>

      {error ? (
        <div className="rounded-md border border-rose-200 bg-rose-50 px-4 py-2.5 text-sm text-rose-800">
          {error}
        </div>
      ) : null}
      {notice ? (
        <div className="rounded-md border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-sm text-emerald-800">
          {notice}
        </div>
      ) : null}
      {issuedToken ? (
        <div className="rounded-md border border-cyan-200 bg-cyan-50 p-4 text-xs text-cyan-950">
          <div className="font-semibold">
            Single-use reset token for {issuedToken.email} (deliver out-of-band):
          </div>
          <code className="mt-1 block break-all rounded bg-white px-2 py-1 font-mono text-xs">
            {issuedToken.token}
          </code>
        </div>
      ) : null}

      <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
          <Users className="h-4 w-4 text-cyan-600" aria-hidden="true" />
          <span>Users &amp; Roles</span>
        </div>
        <div className="mt-4 overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 text-slate-500 uppercase">
              <tr>
                <th className="py-2 pr-4">Email</th>
                <th className="py-2 pr-4">Role</th>
                <th className="py-2 pr-4">Status</th>
                <th className="py-2 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {users.map((u) => {
                const isSelf = u.id === user.id;
                const selfLockoutHint =
                  "You cannot change your own administrator role or deactivate your own account.";
                return (
                  <tr key={u.id}>
                    <td className="py-2.5 pr-4 font-medium text-slate-900">
                      <span>{u.email}</span>
                      {isSelf ? (
                        <span className="ml-2 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-600">
                          You
                        </span>
                      ) : null}
                      {isSelf ? (
                        <p className="mt-0.5 text-[11px] font-normal text-slate-500">
                          {selfLockoutHint}
                        </p>
                      ) : null}
                    </td>
                    <td className="py-2.5 pr-4">
                      <select
                        aria-label={`Role for ${u.email}`}
                        value={u.role}
                        disabled={isSelf}
                        title={isSelf ? selfLockoutHint : undefined}
                        onChange={(e) => void handleRoleChange(u.id, e.target.value as UserRole)}
                        className="rounded border border-slate-300 bg-white px-2 py-1 text-xs disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-500"
                      >
                        <option value="admin">admin</option>
                        <option value="analyst">analyst</option>
                        <option value="viewer">viewer</option>
                      </select>
                    </td>
                    <td className="py-2.5 pr-4">
                      <span
                        className={`rounded px-2 py-0.5 font-medium ${
                          u.is_active
                            ? "bg-emerald-100 text-emerald-800"
                            : "bg-slate-200 text-slate-700"
                        }`}
                      >
                        {u.is_active ? "active" : "disabled"}
                      </span>
                    </td>
                    <td className="py-2.5 text-right space-x-2">
                      <button
                        type="button"
                        onClick={() => void handleIssueResetToken(u)}
                        className="inline-flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50"
                      >
                        <KeyRound className="h-3 w-3" aria-hidden="true" />
                        <span>Reset Token</span>
                      </button>
                      <button
                        type="button"
                        disabled={isSelf && u.is_active}
                        title={isSelf && u.is_active ? selfLockoutHint : undefined}
                        onClick={() => void handleToggleActive(u)}
                        className="rounded border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-400"
                      >
                        {u.is_active ? "Disable" : "Enable"}
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
          <ShieldAlert className="h-4 w-4 text-cyan-600" aria-hidden="true" />
          <span>Recent Security Audit Logs</span>
        </div>
        <div className="mt-4 overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 text-slate-500 uppercase">
              <tr>
                <th className="py-2 pr-4">Event</th>
                <th className="py-2 pr-4">Success</th>
                <th className="py-2 pr-4">Detail</th>
                <th className="py-2">Timestamp</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {logs.map((log) => (
                <tr key={log.id}>
                  <td className="py-2 pr-4 font-mono text-slate-800">{log.event_type}</td>
                  <td className="py-2 pr-4">{log.success ? "yes" : "no"}</td>
                  <td className="py-2 pr-4 text-slate-600">{log.detail ?? "—"}</td>
                  <td className="py-2 text-slate-500">
                    {new Date(log.created_at).toLocaleString()}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
