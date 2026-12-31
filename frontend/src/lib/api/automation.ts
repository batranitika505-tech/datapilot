import { apiFetch } from "./client";

export interface AutomationCredential {
  id: string;
  owner_id: string;
  name: string;
  key_prefix: string;
  scopes_json: string[];
  is_active: boolean;
  expires_at: string | null;
  revoked_at: string | null;
  last_used_at: string | null;
  last_used_ip: string | null;
  created_at: string;
}

export interface AutomationCredentialCreated {
  credential: AutomationCredential;
  plaintext_token: string;
}

export interface MetricMonitor {
  id: string;
  owner_id: string;
  connection_id: string;
  name: string;
  metric_name: string;
  schema_name: string;
  table_name: string;
  value_column: string;
  time_column: string | null;
  aggregation: string;
  window_days: number;
  baseline_days: number;
  comparison_method: string;
  threshold_value: number;
  direction: string;
  min_samples: number;
  question_template: string;
  schedule_cron: string;
  timezone: string;
  notification_webhook_url: string | null;
  is_enabled: boolean;
  last_run_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface AutomationExecution {
  id: string;
  owner_id: string;
  credential_id: string | null;
  monitor_id: string | null;
  workflow_name: string;
  n8n_execution_id: string | null;
  trigger_type: string;
  idempotency_key: string | null;
  correlation_id: string;
  status: string;
  anomaly_detected: boolean | null;
  observed_value: number | null;
  baseline_value: number | null;
  threshold_value: number | null;
  investigation_id: string | null;
  document_id: string | null;
  notification_status: string;
  error_category: string | null;
  error_message: string | null;
  retry_count: number;
  started_at: string;
  completed_at: string | null;
  duration_ms: number | null;
}

export interface AutomationExecutionListResponse {
  items: AutomationExecution[];
  total: number;
  limit: number;
  offset: number;
}

export function listAutomationCredentials() {
  return apiFetch<AutomationCredential[]>("/api/automation/credentials");
}

export function createAutomationCredential(payload: {
  name: string;
  scopes: string[];
  expires_in_days: number;
}) {
  return apiFetch<AutomationCredentialCreated>("/api/automation/credentials", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function revokeAutomationCredential(id: string) {
  return apiFetch<AutomationCredential>(`/api/automation/credentials/${id}/revoke`, {
    method: "POST",
  });
}

export function listMetricMonitors() {
  return apiFetch<MetricMonitor[]>("/api/automation/monitors");
}

export function updateMetricMonitor(id: string, payload: { is_enabled?: boolean }) {
  return apiFetch<MetricMonitor>(`/api/automation/monitors/${id}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function listAutomationExecutions(limit = 25, offset = 0) {
  return apiFetch<AutomationExecutionListResponse>(
    `/api/automation/executions?limit=${limit}&offset=${offset}`,
  );
}
