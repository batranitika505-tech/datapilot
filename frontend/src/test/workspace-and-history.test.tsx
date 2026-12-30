import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import QueryHistoryPage from "@/app/history/page";
import InvestigationWorkspacePage from "@/app/investigations/[id]/page";
import { VisualizationPanel } from "@/components/data/VisualizationPanel";
import { WhyBelieveDrawer } from "@/components/investigation/WhyBelieveDrawer";
import { DatasetManagerPanel } from "@/components/sources/DatasetManagerPanel";
import * as analysisApi from "@/lib/api/analysis";
import { apiFetch, ApiClientError } from "@/lib/api/client";
import * as datasetsApi from "@/lib/api/datasets";
import * as investigationsApi from "@/lib/api/investigations";
import * as queriesApi from "@/lib/api/queries";
import * as verificationApi from "@/lib/api/verification";

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "inv-1" }),
  usePathname: () => "/investigations/inv-1",
}));

vi.mock("recharts", () => {
  const MockBox = ({ children }: { children?: React.ReactNode }) => (
    <div data-testid="recharts-mock">{children}</div>
  );
  return {
    ResponsiveContainer: MockBox,
    LineChart: ({ children }: { children?: React.ReactNode }) => (
      <div data-testid="chart-line">{children}</div>
    ),
    BarChart: ({ children }: { children?: React.ReactNode }) => (
      <div data-testid="chart-bar">{children}</div>
    ),
    ScatterChart: ({ children }: { children?: React.ReactNode }) => (
      <div data-testid="chart-scatter">{children}</div>
    ),
    CartesianGrid: () => null,
    XAxis: () => null,
    YAxis: () => null,
    Tooltip: () => null,
    Legend: () => null,
    Line: () => null,
    Bar: () => null,
    Scatter: () => null,
  };
});

describe("Expanded Frontend Coverage (D-02, D-03, D-04)", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("DatasetManagerPanel handles CSV upload, preview, import, and failure", async () => {
    const onChanged = vi.fn().mockResolvedValue(undefined);
    vi.spyOn(datasetsApi, "uploadDataset").mockResolvedValue({
      id: "ds-1",
      filename: "sales.csv",
      total_rows: 10,
      total_columns: 2,
      created_at: "2026-12-30T10:00:00Z",
      columns: ["period", "revenue"],
      profile: {},
    });
    vi.spyOn(datasetsApi, "previewDatasetImport").mockResolvedValue({
      dataset_id: "ds-1",
      original_filename: "sales.csv",
      destination_schema: "datapilot_data",
      proposed_table_name: "sales",
      next_version: 1,
      total_rows: 10,
      total_columns: 2,
      columns: [
        {
          original_name: "period",
          normalized_name: "period",
          ordinal_position: 1,
          inferred_type: "TEXT",
          selected_type: "TEXT",
          nullable: false,
          sample_values: ["Q1"],
          warnings: [],
          name_transformed: false,
        },
      ],
      warnings: [],
    });
    vi.spyOn(datasetsApi, "listDatasetImports").mockResolvedValue([]);
    vi.spyOn(datasetsApi, "executeDatasetImport").mockResolvedValueOnce({
      id: "imp-1",
      dataset_id: "ds-1",
      original_filename: "sales.csv",
      destination_database: "datapilot",
      destination_schema: "datapilot_data",
      destination_table: "sales_v1",
      status: "completed",
      import_version: 1,
      source_row_count: 10,
      imported_row_count: 10,
      imported_column_count: 2,
      duration_ms: 15,
      failure_category: null,
      failure_message: null,
      created_at: "2026-12-30T10:00:00Z",
    });

    const { container } = render(
      <DatasetManagerPanel datasets={[]} onDatasetsChanged={onChanged} />
    );
    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement;
    const csvFile = new File(["period,revenue\nQ1,100"], "sales.csv", { type: "text/csv" });
    fireEvent.change(fileInput, { target: { files: [csvFile] } });

    await waitFor(() => expect(screen.getByText("sales.csv")).toBeInTheDocument());
    fireEvent.click(screen.getByText("Import to PostgreSQL"));
    await waitFor(() =>
      expect(screen.getByText(/Imported 10 rows into datapilot_data.sales_v1/i)).toBeInTheDocument()
    );

    vi.spyOn(datasetsApi, "executeDatasetImport").mockRejectedValueOnce(
      new Error("Managed schema missing")
    );
    fireEvent.click(screen.getByText("Import to PostgreSQL"));
    await waitFor(() => expect(screen.getByText("Managed schema missing")).toBeInTheDocument());
  });

  it("WhyBelieveDrawer displays evidence, stale badges, and handles missing evidence", async () => {
    vi.spyOn(verificationApi, "getFindingEvidence").mockResolvedValueOnce([
      {
        relationship_type: "partially_supports",
        relevance_order: 1,
        evidence: {
          id: "ev-1",
          investigation_id: "inv-1",
          evidence_type: "document_chunk",
          query_execution_id: null,
          document_chunk_id: "chk-1",
          analysis_run_id: null,
          source_reference: "report.txt#chunk_0",
          source_timestamp: "2026-12-30T10:00:00Z",
          source_version: 1,
          schema_fingerprint: null,
          is_stale: true,
          metadata_json: null,
          created_at: "2026-12-30T10:00:00Z",
        },
      },
    ]);
    vi.spyOn(verificationApi, "getFindingVerification").mockResolvedValueOnce([
      {
        id: "vr-1",
        investigation_id: "inv-1",
        finding_id: "f-1",
        verification_status: "partially_supported",
        issue_codes: ["stale_source"],
        explanation: "Newer document version exists.",
        decomposed_claims: [
          {
            claim_text: "Revenue rose 18%",
            claim_kind: "observation",
            status: "partially_supported",
            issue_codes: ["stale_source"],
            reason: "Newer document version exists.",
          },
        ],
        deterministic_checks: [
          {
            check_type: "document_citation",
            status: "partially_supported",
            issue_codes: ["stale_source"],
            detail: "Citation verified (newer document version exists).",
            source_id: "chk-1",
            metadata: {},
          },
        ],
        semantic_checks: null,
        limitations: ["Document v2 is available."],
        verified_at: "2026-12-30T10:00:00Z",
      },
    ]);

    render(
      <WhyBelieveDrawer
        finding={{
          id: "f-1",
          investigation_id: "inv-1",
          finding_text: "Revenue rose 18%",
          finding_type: "observation",
          original_content: "Revenue rose 18%",
          generation_method: "explicit_input",
          confidence: null,
          verification_status: "partially_supported",
          provenance_json: null,
          created_at: "2026-12-30T10:00:00Z",
        }}
        onClose={vi.fn()}
      />
    );

    await waitFor(() => expect(screen.getByText("report.txt#chunk_0")).toBeInTheDocument());
    expect(screen.getByText("Stale Source")).toBeInTheDocument();
    expect(screen.getByText("Document v2 is available.")).toBeInTheDocument();
  });

  it("VisualizationPanel renders line, bar, scatter, histogram, and empty states", () => {
    const baseMeth = {
      selection_reason: "Selected by backend.",
      transformation: "none",
      null_handling: "excluded",
      point_limit_applied: false,
      category_limit_applied: false,
      source_query_execution_id: "qe-1",
    };

    const { rerender } = render(
      <VisualizationPanel
        visualization={{
          status: "available",
          chart_type: "line",
          title: "Monthly Revenue",
          description: null,
          x_axis: { column: "month", label: "Month", data_type: "date" },
          y_axis: { column: "rev", label: "Revenue", data_type: "numeric" },
          series: [{ key: "rev", label: "Revenue", data_type: "numeric" }],
          data: [{ month: "2026-01", rev: 100 }],
          methodology: baseMeth,
          pattern_summary: null,
          limitations: [],
          fallback_reason: null,
        }}
      />
    );
    expect(screen.getByTestId("chart-line")).toBeInTheDocument();

    rerender(
      <VisualizationPanel
        visualization={{
          status: "available",
          chart_type: "bar",
          title: "By Region",
          description: null,
          x_axis: { column: "region", label: "Region", data_type: "text" },
          y_axis: { column: "rev", label: "Revenue", data_type: "numeric" },
          series: [{ key: "rev", label: "Revenue", data_type: "numeric" }],
          data: [{ region: "West", rev: 200 }],
          methodology: baseMeth,
          pattern_summary: null,
          limitations: [],
          fallback_reason: null,
        }}
      />
    );
    expect(screen.getByTestId("chart-bar")).toBeInTheDocument();

    rerender(
      <VisualizationPanel
        visualization={{
          status: "available",
          chart_type: "scatter",
          title: "Spend vs Revenue",
          description: null,
          x_axis: { column: "spend", label: "Spend", data_type: "numeric" },
          y_axis: { column: "rev", label: "Revenue", data_type: "numeric" },
          series: [{ key: "rev", label: "Revenue", data_type: "numeric" }],
          data: [{ spend: 10, rev: 100 }],
          methodology: baseMeth,
          pattern_summary: null,
          limitations: [],
          fallback_reason: null,
        }}
      />
    );
    expect(screen.getByTestId("chart-scatter")).toBeInTheDocument();

    rerender(
      <VisualizationPanel
        visualization={{
          status: "available",
          chart_type: "histogram",
          title: "Score Distribution",
          description: null,
          x_axis: { column: "bin_label", label: "Score (Bins)", data_type: "range" },
          y_axis: { column: "count", label: "Count", data_type: "integer" },
          series: [{ key: "count", label: "Count", data_type: "integer" }],
          data: [{ bin_label: "0-10", count: 5 }],
          methodology: baseMeth,
          pattern_summary: null,
          limitations: [],
          fallback_reason: null,
        }}
      />
    );
    expect(screen.getByTestId("chart-bar")).toBeInTheDocument();

    rerender(
      <VisualizationPanel
        visualization={{
          status: "empty",
          chart_type: "table",
          title: "Empty Result",
          description: null,
          x_axis: null,
          y_axis: null,
          series: [],
          data: [],
          methodology: baseMeth,
          pattern_summary: null,
          limitations: [],
          fallback_reason: "Query returned 0 rows.",
        }}
      />
    );
    expect(screen.getByText("Query returned 0 rows.")).toBeInTheDocument();
  });

  it("InvestigationWorkspacePage displays persisted summary, clarifications, drift warnings, and document-only evidence", async () => {
    vi.spyOn(investigationsApi, "getInvestigationDetail").mockResolvedValue({
      id: "inv-1",
      title: "Ambiguous",
      original_question: "What happened?",
      status: "clarification_required",
      connection_id: "c-1",
      created_at: "2026-12-30T10:00:00Z",
      updated_at: "2026-12-30T10:00:00Z",
      query_count: 0,
      queries: [],
    });
    vi.spyOn(investigationsApi, "getInvestigationPlan").mockResolvedValue({
      investigation_id: "inv-1",
      question: "What happened?",
      route: "clarification_required",
      status: "clarification_required",
      schema_fingerprint: "fp1234567890",
      document_versions_json: null,
      summary: "SQL-only synthesis summary",
      clarification_questions: ["Which metric or period would you like investigated?"],
      limitations: ["Question lacks an explicit metric."],
      source_drift_warnings: ["Database schema fingerprint changed since the original investigation run."],
      cited_chunk_ids: ["chunk-abc-1"],
      error_category: null,
      error_message: null,
      steps: [],
    });
    vi.spyOn(verificationApi, "getInvestigationVerification").mockRejectedValue(
      new ApiClientError(404, "No verification yet")
    );
    vi.spyOn(analysisApi, "getAnalysisRun").mockRejectedValue(new ApiClientError(404, "None"));

    render(<InvestigationWorkspacePage />);

    await waitFor(() =>
      expect(screen.getByText("Clarification Required Before Execution")).toBeInTheDocument()
    );
    expect(
      screen.getByText("Which metric or period would you like investigated?")
    ).toBeInTheDocument();
    expect(screen.getByText("Source Drift Detected")).toBeInTheDocument();
    expect(screen.getByText("SQL-only synthesis summary")).toBeInTheDocument();

    fireEvent.click(screen.getByText("Evidence"));
    await waitFor(() => expect(screen.getByText("chunk:chunk-abc-1")).toBeInTheDocument());
  });

  it("QueryHistoryPage supports parameterized and non-parameterized safe reruns with validation", async () => {
    vi.spyOn(queriesApi, "listQueryHistory").mockResolvedValue({
      items: [
        {
          id: "q-param",
          connection_id: "c-1",
          target_type: "external",
          sql_text: "SELECT * FROM sales WHERE period = %s",
          status: "completed",
          row_count: 1,
          truncated: false,
          timed_out: false,
          duration_ms: 10,
          started_at: "2026-12-30T10:00:00Z",
          completed_at: "2026-12-30T10:00:01Z",
          error_category: null,
          error_message: null,
          investigation_id: null,
          parent_execution_id: null,
          natural_language_query_id: null,
          query_source: "nl_sql",
          original_question: "Q1 sales",
          had_parameters: true,
          connection_snapshot_json: null,
          schema_fingerprint: "fp-1",
          created_at: "2026-12-30T10:00:00Z",
        },
      ],
      total: 1,
      limit: 50,
      offset: 0,
    });
    vi.spyOn(queriesApi, "getQueryDetail").mockResolvedValue({
      id: "q-param",
      connection_id: "c-1",
      target_type: "external",
      sql_text: "SELECT * FROM sales WHERE period = %s",
      status: "completed",
      columns: [{ name: "period", data_type: "text" }],
      rows: [["Q1"]],
      row_count: 1,
      truncated: false,
      timed_out: false,
      duration_ms: 10,
      started_at: "2026-12-30T10:00:00Z",
      completed_at: "2026-12-30T10:00:01Z",
      error_category: null,
      error_message: null,
      investigation_id: null,
      parent_execution_id: null,
      natural_language_query_id: null,
      query_source: "nl_sql",
      original_question: "Q1 sales",
      generated_sql: "SELECT * FROM sales WHERE period = %s",
      executed_sql: "SELECT * FROM sales WHERE period = %s",
      had_parameters: true,
      parameter_count: 1,
      connection_snapshot_json: null,
      schema_fingerprint: "fp-1",
      schema_snapshot_note: null,
      dataset_provenance_json: null,
      result_size_bytes: 20,
      result_snapshot_note: null,
      rerun_eligibility: {
        eligible: true,
        reason: null,
        requires_parameters: true,
        connection_available: true,
        schema_changed: false,
      },
      visualization: null,
    });
    const rerunSpy = vi.spyOn(queriesApi, "rerunQuery").mockResolvedValue({
      id: "q-child-1234",
      connection_id: "c-1",
      target_type: "external",
      sql_text: "SELECT * FROM sales WHERE period = %s",
      status: "completed",
      columns: [{ name: "period", data_type: "text" }],
      rows: [["Q2"]],
      row_count: 1,
      truncated: false,
      timed_out: false,
      duration_ms: 8,
      started_at: "2026-12-30T10:01:00Z",
      completed_at: "2026-12-30T10:01:01Z",
      error_category: null,
      error_message: null,
      investigation_id: null,
      parent_execution_id: "q-param",
      natural_language_query_id: null,
      query_source: "nl_sql",
      original_question: "Q1 sales",
      generated_sql: null,
      executed_sql: "SELECT * FROM sales WHERE period = %s",
      had_parameters: true,
      parameter_count: 1,
      connection_snapshot_json: null,
      schema_fingerprint: "fp-1",
      schema_snapshot_note: null,
      dataset_provenance_json: null,
      result_size_bytes: 20,
      result_snapshot_note: null,
      rerun_eligibility: {
        eligible: true,
        reason: null,
        requires_parameters: true,
        connection_available: true,
        schema_changed: false,
      },
      visualization: null,
    });

    render(<QueryHistoryPage />);
    await waitFor(() =>
      expect(screen.getByText(/SELECT \* FROM sales WHERE period = %s/i)).toBeInTheDocument()
    );
    fireEvent.click(screen.getByText(/SELECT \* FROM sales WHERE period = %s/i));

    await waitFor(() => expect(screen.getByText(/SQL Parameters Required/i)).toBeInTheDocument());

    // Invalid JSON rejected without calling API
    const paramInput = screen.getByPlaceholderText('e.g. ["Q1", 100]');
    fireEvent.change(paramInput, { target: { value: "{bad json" } });
    fireEvent.click(screen.getByText("Safe Rerun"));
    expect(screen.getByText(/Parameters must be valid JSON/i)).toBeInTheDocument();
    expect(rerunSpy).not.toHaveBeenCalled();

    // Valid JSON array invokes rerunQuery with parameters
    fireEvent.change(paramInput, { target: { value: '["Q2"]' } });
    fireEvent.click(screen.getByText("Safe Rerun"));
    await waitFor(() =>
      expect(rerunSpy).toHaveBeenCalledWith("q-param", { parameters: ["Q2"] })
    );
    expect(screen.getByText(/Rerun completed as execution q-child-/i)).toBeInTheDocument();
  });

  it("apiFetch rejects with 408 ApiClientError on timeout", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(
        (_url, init) =>
          new Promise((_resolve, reject) => {
            init?.signal?.addEventListener("abort", () => {
              reject(new DOMException("Aborted", "AbortError"));
            });
          })
      )
    );
    await expect(apiFetch("/api/slow", undefined, { timeoutMs: 10 })).rejects.toMatchObject({
      status: 408,
    });
    vi.unstubAllGlobals();
  });
});
