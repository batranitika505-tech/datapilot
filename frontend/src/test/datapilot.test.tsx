import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ResultsTable } from "@/components/data/ResultsTable";
import { SQLViewer } from "@/components/data/SQLViewer";
import { StatisticalAnalysisPanel } from "@/components/data/StatisticalAnalysisPanel";
import { VisualizationPanel } from "@/components/data/VisualizationPanel";
import { FindingCard } from "@/components/investigation/FindingCard";
import { InvestigationTimeline } from "@/components/investigation/InvestigationTimeline";
import { VerificationPanel } from "@/components/investigation/VerificationPanel";
import { AuthProvider } from "@/components/auth/AuthProvider";
import { ApplicationShell } from "@/components/layout/ApplicationShell";
import { ConnectionManagerPanel } from "@/components/sources/ConnectionManagerPanel";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { apiFetch, ApiClientError } from "@/lib/api/client";
import * as connectionsApi from "@/lib/api/connections";

vi.mock("next/navigation", () => ({
  usePathname: () => "/investigations",
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
}));

describe("DataPilot Frontend Components & Workflows", () => {
  it("renders primary navigation and authenticated user role in ApplicationShell", () => {
    render(
      <AuthProvider
        skipInitialFetch
        initialUser={{
          id: "u1",
          email: "analyst@datapilot.local",
          display_name: "Analyst One",
          role: "analyst",
          is_active: true,
          created_at: "2026-12-30T00:00:00Z",
        }}
      >
        <ApplicationShell>
          <div>Workspace Child</div>
        </ApplicationShell>
      </AuthProvider>
    );
    expect(screen.getByText("Overview")).toBeInTheDocument();
    expect(screen.getByText("Investigations")).toBeInTheDocument();
    expect(screen.getByText("Data Sources")).toBeInTheDocument();
    expect(screen.getByText("Documents")).toBeInTheDocument();
    expect(screen.getByText("Query History")).toBeInTheDocument();
    expect(screen.getByText("Analysis")).toBeInTheDocument();
    expect(screen.getByText("Analyst One")).toBeInTheDocument();
    expect(screen.getByText("Sign Out")).toBeInTheDocument();
  });

  it("renders explicit StatusBadge labels without relying solely on color", () => {
    render(
      <div>
        <StatusBadge status="awaiting_verification" />
        <StatusBadge status="partially_supported" />
        <StatusBadge status="contradicted" />
        <StatusBadge status="supported" />
      </div>
    );
    expect(screen.getByText("Awaiting Verification")).toBeInTheDocument();
    expect(screen.getByText("Partially Supported")).toBeInTheDocument();
    expect(screen.getByText("Contradicted")).toBeInTheDocument();
    expect(screen.getByText("Verified / Supported")).toBeInTheDocument();
  });

  it("renders SQLViewer with metadata and ResultsTable with NULL and truncation handling", () => {
    render(
      <div>
        <SQLViewer
          sql="SELECT region, revenue FROM sales LIMIT 10"
          status="completed"
          rowCount={2}
          durationMs={42}
          truncated={true}
          queryExecutionId="12345678-1234-1234-1234-1234567890ab"
        />
        <ResultsTable
          columns={[
            { name: "region", data_type: "text" },
            { name: "revenue", data_type: "double precision" },
          ]}
          rows={[
            ["North", 12500.5],
            [null, 0],
          ]}
          rowCount={2}
          truncated={true}
        />
      </div>
    );
    expect(screen.getByText("Copy SQL")).toBeInTheDocument();
    expect(screen.getByText("42 ms")).toBeInTheDocument();
    expect(screen.getByText("NULL")).toBeInTheDocument();
    expect(screen.getByText("12,500.5")).toBeInTheDocument();
    expect(screen.getByText(/Backend row or payload limit reached/i)).toBeInTheDocument();
  });

  it("renders honest VisualizationPanel fallback and StatisticalAnalysisPanel warnings", () => {
    render(
      <div>
        <VisualizationPanel
          visualization={{
            status: "not_applicable",
            chart_type: "table",
            title: "Single Scalar Result",
            description: null,
            x_axis: null,
            y_axis: null,
            series: [],
            data: [],
            methodology: {
              selection_reason: "Single row scalar output is best viewed as a table.",
              transformation: "none",
              null_handling: "preserved",
              point_limit_applied: false,
              category_limit_applied: false,
              source_query_execution_id: "qe-1",
            },
            pattern_summary: null,
            limitations: [],
            fallback_reason: "Single row scalar output is best viewed as a table.",
          }}
        />
        <StatisticalAnalysisPanel
          analysis={{
            analysis_id: "an-1",
            investigation_id: "inv-1",
            query_execution_id: "qe-1",
            connection_id: "conn-1",
            tool_name: "correlation_analysis",
            analysis_type: "correlation",
            method: "pearson",
            input_columns: ["spend", "revenue"],
            parameters: { method: "pearson" },
            random_seed: null,
            sample_size: 120,
            missing_value_policy: "pairwise_deletion",
            status: "completed",
            result: { correlation: 0.72, p_value: 0.001 },
            limitations: [],
            error_category: null,
            error_message: null,
            created_at: "2026-12-30T10:00:00Z",
          }}
        />
      </div>
    );
    expect(screen.getByText(/Single row scalar output is best viewed as a table/i)).toBeInTheDocument();
    expect(screen.getByText(/do not by themselves establish causation/i)).toBeInTheDocument();
    expect(screen.getByText("0.72")).toBeInTheDocument();
  });

  it("renders InvestigationTimeline resume button only for resumable states and triggers VerificationPanel", async () => {
    const onResume = vi.fn();
    const onVerify = vi.fn().mockResolvedValue(undefined);
    const onInspectWhy = vi.fn();

    render(
      <div>
        <InvestigationTimeline
          route="combined_sql_documents"
          status="partially_completed"
          schemaFingerprint="abc1234567890def"
          steps={[
            {
              id: "s1",
              step_key: "sql_exec",
              step_type: "sql_investigation",
              sequence_order: 1,
              description: "Run SQL",
              depends_on: [],
              required: true,
              status: "completed",
              attempt_count: 1,
              result_ref_json: null,
              error_category: null,
              error_message: null,
              started_at: null,
              completed_at: null,
              attempts: [],
            },
          ]}
          onResume={onResume}
        />
        <VerificationPanel
          verification={null}
          verifying={false}
          error={null}
          onRunVerification={onVerify}
          onInspectWhy={onInspectWhy}
        />
        <FindingCard
          finding={{
            id: "f-1",
            investigation_id: "inv-1",
            finding_text: "Q2 revenue increased by 18%.",
            finding_type: "numerical",
            original_content: "Q2 revenue increased by 18%.",
            generation_method: "explicit_input",
            confidence: 0.9,
            verification_status: "supported",
            provenance_json: null,
            created_at: "2026-12-30T10:00:00Z",
          }}
          onInspectWhy={onInspectWhy}
        />
      </div>
    );

    fireEvent.click(screen.getByText("Resume Investigation"));
    expect(onResume).toHaveBeenCalledTimes(1);

    expect(screen.getByText("Awaiting Verification")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Verify Investigation"));
    await waitFor(() => expect(onVerify).toHaveBeenCalledWith(false));

    fireEvent.click(screen.getByText("Why do you believe this?"));
    expect(onInspectWhy).toHaveBeenCalledTimes(1);
  });

  it("clears connection passwords after submission and normalizes API errors", async () => {
    const createSpy = vi.spyOn(connectionsApi, "createConnection").mockResolvedValue({
      id: "c-1",
      name: "NovaLab",
      db_type: "postgresql",
      host: "localhost",
      port: 5432,
      database_name: "novalab",
      username: "readonly",
      execution_username: null,
      ssl_mode: null,
      status: "pending",
      last_tested_at: null,
      last_error_category: null,
      last_refreshed_at: null,
      schema_fingerprint: null,
      created_at: "2026-12-30T10:00:00Z",
      updated_at: "2026-12-30T10:00:00Z",
    });

    const onChanged = vi.fn().mockResolvedValue(undefined);
    const onSelect = vi.fn();

    render(
      <ConnectionManagerPanel
        connections={[]}
        selectedConnectionId={null}
        onSelectConnection={onSelect}
        onConnectionsChanged={onChanged}
      />
    );

    fireEvent.click(screen.getByText("Add Connection"));
    fireEvent.change(screen.getByPlaceholderText("e.g. NovaLab Analytics"), {
      target: { value: "NovaLab" },
    });
    fireEvent.change(screen.getByPlaceholderText("e.g. novalab"), {
      target: { value: "novalab" },
    });
    const usernameInput = screen.getByLabelText("Inspection Username *");
    const passwordInput = screen.getByLabelText("Inspection Password *") as HTMLInputElement;
    fireEvent.change(usernameInput, { target: { value: "readonly" } });
    fireEvent.change(passwordInput, { target: { value: "super-secret" } });

    fireEvent.click(screen.getByText("Save Connection"));
    await waitFor(() => expect(createSpy).toHaveBeenCalledTimes(1));
    await waitFor(() => {
      expect(screen.queryByLabelText("Inspection Password *")).not.toBeInTheDocument();
    });

    // Verify centralized ApiClientError parsing
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: "Connection not found" }), {
          status: 404,
          headers: { "content-type": "application/json" },
        })
      )
    );
    await expect(apiFetch("/api/connections/missing")).rejects.toThrow(ApiClientError);
    vi.unstubAllGlobals();
  });
});
