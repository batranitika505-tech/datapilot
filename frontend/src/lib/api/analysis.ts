import { apiFetch } from "./client";
import type { AnalysisRunRequest, AnalysisRunResponse } from "./types";

export function runAnalysis(payload: AnalysisRunRequest): Promise<AnalysisRunResponse> {
  return apiFetch<AnalysisRunResponse>("/api/analysis/run", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function getAnalysisRun(analysisId: string): Promise<AnalysisRunResponse> {
  return apiFetch<AnalysisRunResponse>(`/api/analysis/${analysisId}`);
}
