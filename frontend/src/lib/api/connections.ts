import { apiFetch } from "./client";
import type {
  ConnectionCreate,
  ConnectionResponse,
  ConnectionTestResponse,
  DiscoveredTableDetail,
  DiscoveredTableSummary,
  RelationshipContextItem,
  SchemaRefreshResponse,
  SchemaSummaryItem,
} from "./types";

export function listConnections(): Promise<ConnectionResponse[]> {
  return apiFetch<ConnectionResponse[]>("/api/connections");
}

export function createConnection(payload: ConnectionCreate): Promise<ConnectionResponse> {
  return apiFetch<ConnectionResponse>("/api/connections", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function deleteConnection(connectionId: string): Promise<void> {
  return apiFetch<void>(`/api/connections/${connectionId}`, {
    method: "DELETE",
  });
}

export function testConnection(connectionId: string): Promise<ConnectionTestResponse> {
  return apiFetch<ConnectionTestResponse>(`/api/connections/${connectionId}/test`, {
    method: "POST",
  });
}

export function refreshConnectionSchema(connectionId: string): Promise<SchemaRefreshResponse> {
  return apiFetch<SchemaRefreshResponse>(`/api/connections/${connectionId}/refresh`, {
    method: "POST",
  });
}

export function listConnectionSchemas(connectionId: string): Promise<SchemaSummaryItem[]> {
  return apiFetch<SchemaSummaryItem[]>(`/api/connections/${connectionId}/schemas`);
}

export function listConnectionTables(
  connectionId: string,
  schemaName?: string
): Promise<DiscoveredTableSummary[]> {
  const qs = schemaName ? `?schema_name=${encodeURIComponent(schemaName)}` : "";
  return apiFetch<DiscoveredTableSummary[]>(`/api/connections/${connectionId}/tables${qs}`);
}

export function getTableDetail(
  connectionId: string,
  table: string,
  schemaName?: string
): Promise<DiscoveredTableDetail> {
  const qs = schemaName ? `?schema_name=${encodeURIComponent(schemaName)}` : "";
  return apiFetch<DiscoveredTableDetail>(
    `/api/connections/${connectionId}/tables/${encodeURIComponent(table)}${qs}`
  );
}

export function listContextRelationships(
  connectionId: string
): Promise<RelationshipContextItem[]> {
  return apiFetch<RelationshipContextItem[]>(
    `/api/connections/${connectionId}/context/relationships`
  );
}
