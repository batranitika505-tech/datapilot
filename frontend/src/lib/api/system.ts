import { apiFetch } from "./client";
import type { HealthResponse } from "./types";

export function getHealthDb(): Promise<HealthResponse> {
  return apiFetch<HealthResponse>("/health/db");
}
