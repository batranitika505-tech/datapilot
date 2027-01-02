import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api/evaluation", () => ({
  listEvaluationReports: vi.fn().mockResolvedValue({
    reports: [
      {
        filename: "live_stage3_run1.json",
        status_badge: "live_quota_interrupted",
        report: {
          run_id: "eval_dcac574dfeb7",
          generated_at: "2027-01-02T09:55:55Z",
          benchmark_version: "1.0.0",
          commit_sha: "ee3d850",
          environment: "postgres:datapilot_test",
          mode: "live",
          provider: "gemini",
          model: "gemini-3.5-flash-lite",
          total_cases: 30,
          passed_cases: 24,
          failed_cases: 2,
          skipped_cases: 0,
          unevaluable_cases: 4,
          sql_execution_success: { numerator: 11, denominator: 12, percentage: 91.67, formula: "x" },
          sql_exact_match: { numerator: 6, denominator: 11, percentage: 54.55, formula: "x" },
          sql_tolerance_match: { numerator: 10, denominator: 11, percentage: 90.91, formula: "x" },
          ast_structural_match: { numerator: 10, denominator: 11, percentage: 90.91, formula: "x" },
          retrieval_precision_at_k: 0.3333,
          retrieval_recall_at_k: 1.0,
          retrieval_mrr: 1.0,
          citation_validity_rate: { numerator: 4, denominator: 4, percentage: 100.0, formula: "x" },
          deterministic_faithfulness_rate: { numerator: 6, denominator: 6, percentage: 100.0, formula: "x" },
          chart_correctness_rate: { numerator: 3, denominator: 4, percentage: 75.0, formula: "x" },
          investigation_completion_rate: { numerator: 21, denominator: 23, percentage: 91.3, formula: "x" },
          security_rejection_rate: { numerator: 3, denominator: 3, percentage: 100.0, formula: "x" },
          latency: { sample_size: 30, mean_ms: 1993.2, median_ms: 1879.5, p95_ms: 6103.1, p95_note: null, min_ms: 1.9, max_ms: 6857.4 },
          token_usage: { available: true, provider: "gemini", model: "gemini-3.5-flash-lite", input_tokens: 1000, output_tokens: 500, total_tokens: 1500, estimated_cost_usd: 0.0003 },
          failure_breakdown: { billing_quota_exceeded: 4 },
          category_metrics: [],
          case_results: [],
          known_limitations: [],
        },
      },
    ],
  }),
  compareEvaluationRuns: vi.fn(),
}));

import EvaluationPage from "@/app/evaluation/page";

describe("EvaluationPage", () => {
  it("renders persisted benchmark runs, quota-interrupted badge, and failure breakdown", async () => {
    render(<EvaluationPage />);
    await waitFor(() => {
      expect(screen.getByText("eval_dcac574dfeb7")).toBeInTheDocument();
    });
    expect(screen.getByText("Live Quota-Interrupted")).toBeInTheDocument();
    expect(screen.getByText(/billing_quota_exceeded/i)).toBeInTheDocument();
  });
});
