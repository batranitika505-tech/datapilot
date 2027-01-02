import { apiFetch } from "@/lib/api/client";

export interface MetricRatio {
  numerator: number;
  denominator: number;
  percentage: number | null;
  formula: string;
}

export interface LatencySummary {
  sample_size: number;
  mean_ms: number;
  median_ms: number;
  p95_ms: number | null;
  p95_note: string | null;
  min_ms: number;
  max_ms: number;
}

export interface TokenUsageSummary {
  available: boolean;
  provider: string | null;
  model: string | null;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  estimated_cost_usd: number | null;
}

export interface CategoryMetrics {
  category: string;
  total_cases: number;
  passed_cases: number;
  failed_cases: number;
  skipped_cases: number;
  unevaluable_cases: number;
  pass_rate: number | null;
  latency: LatencySummary;
}

export interface CaseEvaluationResult {
  case_id: string;
  category: string;
  difficulty: string;
  passed: boolean;
  skipped: boolean;
  evaluable: boolean;
  actual_status: string;
  expected_status: string;
  latency_ms: number;
  failure_category: string | null;
  error_message: string | null;
}

export interface EvaluationReport {
  run_id: string;
  generated_at: string;
  benchmark_version: string;
  commit_sha: string;
  environment: string;
  mode: "mock" | "live";
  provider: string;
  model: string | null;
  total_cases: number;
  passed_cases: number;
  failed_cases: number;
  skipped_cases: number;
  unevaluable_cases: number;
  sql_execution_success: MetricRatio;
  sql_exact_match: MetricRatio;
  sql_tolerance_match: MetricRatio;
  ast_structural_match: MetricRatio;
  retrieval_precision_at_k: number | null;
  retrieval_recall_at_k: number | null;
  retrieval_mrr: number | null;
  citation_validity_rate: MetricRatio;
  deterministic_faithfulness_rate: MetricRatio;
  chart_correctness_rate: MetricRatio;
  investigation_completion_rate: MetricRatio;
  security_rejection_rate: MetricRatio;
  latency: LatencySummary;
  token_usage: TokenUsageSummary;
  failure_breakdown: Record<string, number>;
  category_metrics: CategoryMetrics[];
  case_results: CaseEvaluationResult[];
  known_limitations: string[];
}

export type EvaluationStatusBadge =
  | "live_passed"
  | "live_quota_interrupted"
  | "live_failed"
  | "mock_deterministic";

export interface EvaluationRunSummary {
  filename: string;
  status_badge: EvaluationStatusBadge;
  report: EvaluationReport;
}

export interface BaselineComparison {
  baseline_run_id: string;
  current_run_id: string;
  baseline_version: string;
  current_version: string;
  version_changed: boolean;
  improved_cases: string[];
  regressed_cases: string[];
  unchanged_passed: string[];
  unchanged_failed: string[];
  new_failures: string[];
  removed_failures: string[];
  uncomparable_cases: string[];
  summary_note: string;
}

export function listEvaluationReports() {
  return apiFetch<{ reports: EvaluationRunSummary[] }>("/api/evaluation/reports");
}

export function compareEvaluationRuns(baselineId: string, currentId: string) {
  const params = new URLSearchParams({ baseline_id: baselineId, current_id: currentId });
  return apiFetch<BaselineComparison>(`/api/evaluation/compare?${params.toString()}`);
}
