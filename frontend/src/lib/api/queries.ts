import { apiFetch } from "./client";
import type {
  NLSQLAskResponse,
  QueryExecutionResponse,
  QueryHistoryResponse,
} from "./types";

export type SQLParamScalar = string | number | boolean | null;

export function executeQuery(payload: {
  connection_id?: string | null;
  investigation_id?: string | null;
  sql: string;
  parameters?: SQLParamScalar[] | null;
}): Promise<QueryExecutionResponse> {
  return apiFetch<QueryExecutionResponse>("/api/queries/execute", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function listQueryHistory(params?: {
  connection_id?: string;
  investigation_id?: string;
  status?: string;
  query_source?: string;
  limit?: number;
  offset?: number;
}): Promise<QueryHistoryResponse> {
  const sp = new URLSearchParams();
  if (params?.connection_id) sp.set("connection_id", params.connection_id);
  if (params?.investigation_id) sp.set("investigation_id", params.investigation_id);
  if (params?.status) sp.set("status", params.status);
  if (params?.query_source) sp.set("query_source", params.query_source);
  if (params?.limit !== undefined) sp.set("limit", String(params.limit));
  if (params?.offset !== undefined) sp.set("offset", String(params.offset));
  const qs = sp.toString();
  return apiFetch<QueryHistoryResponse>(`/api/queries/history${qs ? `?${qs}` : ""}`);
}

export function getQueryDetail(queryId: string): Promise<QueryExecutionResponse> {
  return apiFetch<QueryExecutionResponse>(`/api/queries/${queryId}`);
}

export function rerunQuery(
  queryId: string,
  payload?: { parameters?: SQLParamScalar[] | null; investigation_id?: string | null }
): Promise<QueryExecutionResponse> {
  return apiFetch<QueryExecutionResponse>(`/api/queries/${queryId}/rerun`, {
    method: "POST",
    body: JSON.stringify(payload ?? {}),
  });
}

export function askNlSql(payload: {
  connection_id: string;
  question: string;
  investigation_id?: string | null;
  include_explanation?: boolean;
  max_rows?: number;
}): Promise<NLSQLAskResponse> {
  return apiFetch<NLSQLAskResponse>("/api/nl-sql/ask", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
