import { apiFetch } from "./client";
import type {
  FindingEvidenceLinkResponse,
  FindingResponse,
  InvestigationVerificationResponse,
  VerificationRunResponse,
  VerifyInvestigationRequest,
} from "./types";

export function verifyInvestigation(
  investigationId: string,
  payload?: VerifyInvestigationRequest
): Promise<InvestigationVerificationResponse> {
  return apiFetch<InvestigationVerificationResponse>(
    `/api/investigations/${investigationId}/verify`,
    {
      method: "POST",
      body: JSON.stringify(payload ?? {}),
    }
  );
}

export function getInvestigationVerification(
  investigationId: string
): Promise<InvestigationVerificationResponse> {
  return apiFetch<InvestigationVerificationResponse>(
    `/api/investigations/${investigationId}/verification`
  );
}

export function getFinding(findingId: string): Promise<FindingResponse> {
  return apiFetch<FindingResponse>(`/api/findings/${findingId}`);
}

export function getFindingEvidence(findingId: string): Promise<FindingEvidenceLinkResponse[]> {
  return apiFetch<FindingEvidenceLinkResponse[]>(`/api/findings/${findingId}/evidence`);
}

export function getFindingVerification(findingId: string): Promise<VerificationRunResponse[]> {
  return apiFetch<VerificationRunResponse[]>(`/api/findings/${findingId}/verification`);
}
