"use client";

import { useState } from "react";
import { Check, Copy, Database } from "lucide-react";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { formatDurationMs } from "@/lib/format";

const SQL_KEYWORDS = new Set([
  "SELECT",
  "FROM",
  "WHERE",
  "JOIN",
  "INNER",
  "LEFT",
  "RIGHT",
  "FULL",
  "OUTER",
  "ON",
  "GROUP",
  "BY",
  "ORDER",
  "HAVING",
  "LIMIT",
  "OFFSET",
  "WITH",
  "AS",
  "AND",
  "OR",
  "NOT",
  "IN",
  "IS",
  "NULL",
  "COUNT",
  "SUM",
  "AVG",
  "MIN",
  "MAX",
  "DISTINCT",
  "CASE",
  "WHEN",
  "THEN",
  "ELSE",
  "END",
  "ASC",
  "DESC",
  "UNION",
  "ALL",
  "BETWEEN",
  "LIKE",
  "ILIKE",
  "CAST",
  "COALESCE",
]);

function renderHighlightedSql(sql: string) {
  const tokenRegex = /('(?:[^']|'')*'|--[^\n]*|\b[A-Za-z_][A-Za-z0-9_]*\b|\b\d+(?:\.\d+)?\b)/g;
  const parts: Array<{ text: string; kind: "kw" | "str" | "num" | "cmt" | "plain" }> = [];
  let lastIndex = 0;

  for (const match of sql.matchAll(tokenRegex)) {
    const idx = match.index ?? 0;
    if (idx > lastIndex) {
      parts.push({ text: sql.slice(lastIndex, idx), kind: "plain" });
    }
    const val = match[0];
    if (val.startsWith("--")) {
      parts.push({ text: val, kind: "cmt" });
    } else if (val.startsWith("'")) {
      parts.push({ text: val, kind: "str" });
    } else if (/^\d/.test(val)) {
      parts.push({ text: val, kind: "num" });
    } else if (SQL_KEYWORDS.has(val.toUpperCase())) {
      parts.push({ text: val, kind: "kw" });
    } else {
      parts.push({ text: val, kind: "plain" });
    }
    lastIndex = idx + val.length;
  }
  if (lastIndex < sql.length) {
    parts.push({ text: sql.slice(lastIndex), kind: "plain" });
  }

  return parts.map((p, i) => {
    if (p.kind === "kw") return <span key={i} className="font-semibold text-cyan-300">{p.text}</span>;
    if (p.kind === "str") return <span key={i} className="text-emerald-300">{p.text}</span>;
    if (p.kind === "num") return <span key={i} className="text-violet-300">{p.text}</span>;
    if (p.kind === "cmt") return <span key={i} className="italic text-slate-400">{p.text}</span>;
    return <span key={i}>{p.text}</span>;
  });
}

export function SQLViewer({
  sql,
  status,
  queryExecutionId,
  durationMs,
  rowCount,
  truncated,
  title = "Executed SQL",
}: {
  sql: string;
  status?: string;
  queryExecutionId?: string | null;
  durationMs?: number | null;
  rowCount?: number | null;
  truncated?: boolean;
  title?: string;
}) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(sql);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard may be unavailable in restricted contexts
    }
  };

  return (
    <div className="overflow-hidden rounded-lg border border-slate-200 bg-white">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-slate-50 px-4 py-2.5">
        <div className="flex flex-wrap items-center gap-2.5">
          <Database className="h-4 w-4 text-slate-500" aria-hidden="true" />
          <span className="text-xs font-semibold text-slate-800">{title}</span>
          {status ? <StatusBadge status={status} /> : null}
          {truncated ? <StatusBadge status="partially_supported" labelOverride="Truncated" /> : null}
        </div>
        <div className="flex flex-wrap items-center gap-3 text-xs text-slate-500">
          {rowCount !== null && rowCount !== undefined ? <span>{rowCount} rows</span> : null}
          {durationMs !== null && durationMs !== undefined ? (
            <span>{formatDurationMs(durationMs)}</span>
          ) : null}
          {queryExecutionId ? (
            <span className="font-mono text-[11px] text-slate-500" title={queryExecutionId}>
              ID: {queryExecutionId.slice(0, 8)}
            </span>
          ) : null}
          <button
            type="button"
            onClick={handleCopy}
            className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-100"
          >
            {copied ? (
              <>
                <Check className="h-3 w-3 text-emerald-600" aria-hidden="true" />
                Copied
              </>
            ) : (
              <>
                <Copy className="h-3 w-3" aria-hidden="true" />
                Copy SQL
              </>
            )}
          </button>
        </div>
      </div>
      <pre className="max-h-96 overflow-auto bg-[#0B1120] p-4 font-mono text-xs leading-relaxed text-slate-100">
        <code>{renderHighlightedSql(sql)}</code>
      </pre>
    </div>
  );
}
