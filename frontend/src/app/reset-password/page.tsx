"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";
import { KeyRound, ShieldCheck } from "lucide-react";
import { resetPassword } from "@/lib/api/auth";
import { ApiClientError } from "@/lib/api/client";

export default function ResetPasswordPage() {
  const [token, setToken] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccess(null);
    setSubmitting(true);
    try {
      const res = await resetPassword({ token, new_password: newPassword });
      setSuccess(res.message);
      setToken("");
      setNewPassword("");
    } catch (err) {
      setError(err instanceof ApiClientError ? err.detail : "Password reset failed.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-[#0B1120] px-4 py-12 text-slate-100">
      <div className="w-full max-w-md rounded-xl border border-slate-800 bg-slate-900/90 p-8 shadow-2xl">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-cyan-600/20 text-cyan-400 ring-1 ring-cyan-500/40">
            <ShieldCheck className="h-5 w-5" aria-hidden="true" />
          </div>
          <div>
            <h1 className="text-lg font-semibold text-white">Reset Password</h1>
            <p className="text-xs text-slate-400">
              Use a single-use reset token issued by your administrator
            </p>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="mt-6 space-y-4">
          {error ? (
            <div
              role="alert"
              className="rounded-md border border-rose-500/40 bg-rose-950/50 px-3 py-2 text-xs text-rose-200"
            >
              {error}
            </div>
          ) : null}
          {success ? (
            <div
              role="status"
              className="rounded-md border border-emerald-500/40 bg-emerald-950/50 px-3 py-2 text-xs text-emerald-200"
            >
              {success}
            </div>
          ) : null}

          <div>
            <label htmlFor="reset-token" className="block text-xs font-medium text-slate-300">
              Single-use reset token
            </label>
            <input
              id="reset-token"
              type="text"
              required
              value={token}
              onChange={(e) => setToken(e.target.value)}
              className="mt-1.5 w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-cyan-500 focus:outline-none"
              placeholder="Paste admin-issued reset token"
            />
          </div>

          <div>
            <label htmlFor="reset-password" className="block text-xs font-medium text-slate-300">
              New password (10+ characters, letters &amp; digits)
            </label>
            <input
              id="reset-password"
              type="password"
              required
              minLength={10}
              autoComplete="new-password"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              className="mt-1.5 w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-cyan-500 focus:outline-none"
              placeholder="Enter new strong password"
            />
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="flex w-full items-center justify-center gap-2 rounded-md bg-cyan-600 px-4 py-2 text-sm font-semibold text-white transition-colors hover:bg-cyan-500 disabled:cursor-not-allowed disabled:opacity-60"
          >
            <KeyRound className="h-4 w-4" aria-hidden="true" />
            <span>{submitting ? "Resetting..." : "Reset Password"}</span>
          </button>
        </form>

        <div className="mt-6 border-t border-slate-800 pt-4 text-center text-xs text-slate-400">
          <Link href="/login" className="text-cyan-400 hover:text-cyan-300">
            Back to Sign In
          </Link>
        </div>
      </div>
    </div>
  );
}
