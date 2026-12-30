import { apiFetch } from "./client";
import type {
  CombinedInvestigationResponse,
  InvestigationDetailResponse,
  InvestigationListResponse,
  InvestigationPlanResponse,
  OrchestrateInvestigationRequest,
  OrchestratedInvestigationResponse,
} from "./types";

export function listInvestigations(limit = 50, offset = 0): Promise<InvestigationListResponse> {
  return apiFetch<InvestigationListResponse>(
    `/api/investigations?limit=${limit}&offset=${offset}`
  );
}

export function getInvestigationDetail(
  investigationId: string
): Promise<InvestigationDetailResponse> {
  return apiFetch<InvestigationDetailResponse>(`/api/investigations/${investigationId}`);
}

export function getInvestigationPlan(
  investigationId: string
): Promise<InvestigationPlanResponse> {
  return apiFetch<InvestigationPlanResponse>(`/api/investigations/${investigationId}/plan`);
}

export function orchestrateInvestigation(
  payload: OrchestrateInvestigationRequest
): Promise<OrchestratedInvestigationResponse> {
  return apiFetch<OrchestratedInvestigationResponse>("/api/investigations/orchestrate", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function resumeInvestigation(
  investigationId: string
): Promise<OrchestratedInvestigationResponse> {
  return apiFetch<OrchestratedInvestigationResponse>(
    `/api/investigations/${investigationId}/resume`,
    { method: "POST" }
  );
}

export function getCombinedInvestigation(
  combinedId: string
): Promise<CombinedInvestigationResponse> {
  return apiFetch<CombinedInvestigationResponse>(`/api/investigations/combined/${combinedId}`);
}
