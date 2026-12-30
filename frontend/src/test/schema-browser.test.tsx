import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { SchemaBrowser } from "@/components/sources/SchemaBrowser";
import * as connectionsApi from "@/lib/api/connections";

describe("SchemaBrowser Contract & Rendering (D-01)", () => {
  it("renders table metadata without undefined cols and loads column details", async () => {
    vi.spyOn(connectionsApi, "listConnectionSchemas").mockResolvedValue([
      { schema_name: "public", is_accessible: true, description: null, table_count: 1 },
    ]);
    vi.spyOn(connectionsApi, "listConnectionTables").mockResolvedValue([
      {
        id: "t-1",
        schema_name: "public",
        table_name: "orders",
        table_type: "BASE TABLE",
        owner: "postgres",
        estimated_rows: 1200,
        primary_key_columns: ["id"],
        description: null,
        discovered_at: "2026-12-30T10:00:00Z",
      },
    ]);
    vi.spyOn(connectionsApi, "listContextRelationships").mockResolvedValue([]);
    vi.spyOn(connectionsApi, "getTableDetail").mockResolvedValue({
      id: "t-1",
      schema_name: "public",
      table_name: "orders",
      table_type: "BASE TABLE",
      owner: "postgres",
      estimated_rows: 1200,
      primary_key_columns: ["id"],
      description: null,
      discovered_at: "2026-12-30T10:00:00Z",
      columns: [
        {
          id: "c-1",
          column_name: "id",
          ordinal_position: 1,
          data_type: "integer",
          udt_name: "int4",
          is_nullable: false,
          default_expression: null,
          is_primary_key: true,
          is_foreign_key: false,
          description: null,
        },
        {
          id: "c-2",
          column_name: "total",
          ordinal_position: 2,
          data_type: "numeric",
          udt_name: "numeric",
          is_nullable: true,
          default_expression: null,
          is_primary_key: false,
          is_foreign_key: false,
          description: null,
        },
      ],
      indexes: [],
      outgoing_relationships: [],
    });

    render(<SchemaBrowser connectionId="conn-1" />);

    await waitFor(() => expect(screen.getByText("orders")).toBeInTheDocument());
    expect(screen.queryByText(/undefined/i)).not.toBeInTheDocument();
    expect(screen.getByText("BASE TABLE")).toBeInTheDocument();

    fireEvent.click(screen.getByText("orders"));
    await waitFor(() => expect(screen.getByText("public.orders")).toBeInTheDocument());
    expect(screen.getByText(/2 columns/i)).toBeInTheDocument();
    expect(screen.getByText("total")).toBeInTheDocument();
  });

  it("renders empty state when connection has no discovered schemas and error state on failure", async () => {
    vi.spyOn(connectionsApi, "listConnectionSchemas").mockResolvedValue([]);
    vi.spyOn(connectionsApi, "listConnectionTables").mockResolvedValue([]);
    vi.spyOn(connectionsApi, "listContextRelationships").mockResolvedValue([]);

    const { rerender } = render(<SchemaBrowser connectionId="conn-empty" />);
    await waitFor(() =>
      expect(screen.getByText("No schemas discovered yet")).toBeInTheDocument()
    );

    vi.spyOn(connectionsApi, "listConnectionSchemas").mockRejectedValue(
      new Error("Connection unreachable")
    );
    rerender(<SchemaBrowser connectionId="conn-err" />);
    await waitFor(() => expect(screen.getByText("Connection unreachable")).toBeInTheDocument());
  });
});
