"use client";

import { AlertTriangle } from "lucide-react";
import { EmptyState } from "@/components/ui/StateViews";
import type { QueryColumnMetadata } from "@/lib/api/types";
import { formatNumber } from "@/lib/format";

function isNumericType(dataType: string | null | undefined): boolean {
  if (!dataType) return false;
  const dt = dataType.toLowerCase();
  return (
    dt.includes("int") ||
    dt.includes("float") ||
    dt.includes("double") ||
    dt.includes("numeric") ||
    dt.includes("decimal") ||
    dt.includes("real")
  );
}

export function ResultsTable({
  columns,
  rows,
  rowCount,
  truncated,
  sourceLabel = "Actual database result",
  maxDisplayRows = 200,
}: {
  columns: QueryColumnMetadata[];
  rows: unknown[][];
  rowCount?: number;
  truncated?: boolean;
  sourceLabel?: string;
  maxDisplayRows?: number;
}) {
  if (!columns.length) {
    return (
      <EmptyState
        title="No tabular columns returned"
        description="This execution did not return structured result columns."
      />
    );
  }

  if (!rows.length) {
    return (
      <EmptyState
        title="0 rows returned"
        description="The query executed successfully against the database and matched 0 rows."
      />
    );
  }

  const displayed = rows.slice(0, maxDisplayRows);
  const clippedInUi = rows.length > maxDisplayRows;

  return (
    <div className="overflow-hidden rounded-lg border border-slate-200 bg-white">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-slate-50 px-4 py-2 text-xs text-slate-600">
        <span className="font-medium text-slate-700">{sourceLabel}</span>
        <span>
          Showing {displayed.length} of {rowCount ?? rows.length} row(s)
        </span>
      </div>

      {truncated || clippedInUi ? (
        <div className="flex items-center gap-2 border-b border-amber-200 bg-amber-50 px-4 py-2 text-xs text-amber-900">
          <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-600" aria-hidden="true" />
          <span>
            {truncated
              ? "Backend row or payload limit reached; stored result snapshot is bounded."
              : `Display capped at ${maxDisplayRows} rows in the browser table.`}
          </span>
        </div>
      ) : null}

      <div className="max-h-[420px] overflow-auto">
        <table className="min-w-full border-collapse text-left text-xs">
          <thead className="sticky top-0 z-10 border-b border-slate-200 bg-slate-100 text-slate-700">
            <tr>
              {columns.map((col) => {
                const num = isNumericType(col.data_type);
                return (
                  <th
                    key={col.name}
                    scope="col"
                    className={`px-3.5 py-2.5 font-semibold whitespace-nowrap ${
                      num ? "text-right" : "text-left"
                    }`}
                  >
                    <div>{col.name}</div>
                    {col.data_type ? (
                      <div className="font-mono text-[10px] font-normal text-slate-500">
                        {col.data_type}
                      </div>
                    ) : null}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {displayed.map((row, rIdx) => (
              <tr key={rIdx} className="hover:bg-slate-50/80">
                {columns.map((col, cIdx) => {
                  const val = row[cIdx];
                  const isNull = val === null || val === undefined;
                  const num = isNumericType(col.data_type) || typeof val === "number";
                  return (
                    <td
                      key={`${rIdx}-${col.name}`}
                      className={`px-3.5 py-2 whitespace-nowrap ${
                        num ? "text-right font-mono tabular-nums" : "text-left"
                      } ${isNull ? "italic text-slate-400" : "text-slate-800"}`}
                    >
                      {formatNumber(val)}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
