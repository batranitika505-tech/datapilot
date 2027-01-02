import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AdminSecurityPage from "@/app/admin/page";
import LoginPage from "@/app/login/page";
import RegisterPage from "@/app/register/page";
import { AuthProvider } from "@/components/auth/AuthProvider";
import { ApplicationShell } from "@/components/layout/ApplicationShell";
import { apiFetch, setCsrfToken, setUnauthorizedHandler } from "@/lib/api/client";
import { listDocumentChunks } from "@/lib/api/documents";

const replaceMock = vi.fn();
let mockPathname = "/investigations";

vi.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
  useRouter: () => ({ replace: replaceMock, push: vi.fn() }),
}));

describe("Phase 16 Frontend Authentication, CSRF & Protected Routes", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    replaceMock.mockReset();
    mockPathname = "/investigations";
    setCsrfToken(null);
    setUnauthorizedHandler(null);
    document.cookie = "datapilot_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";
  });

  it("injects credentials: include and X-CSRF-Token from cookie on mutating requests", async () => {
    document.cookie = "datapilot_csrf=csrf_cookie_123; path=/";
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })
    );
    vi.stubGlobal("fetch", fetchMock);

    await apiFetch("/api/datasets/upload", { method: "POST", body: JSON.stringify({ a: 1 }) });
    const postInit = fetchMock.mock.calls[0][1] as RequestInit;
    expect(postInit.credentials).toBe("include");
    expect(new Headers(postInit.headers).get("X-CSRF-Token")).toBe("csrf_cookie_123");

    await apiFetch("/api/datasets/", { method: "GET" });
    const getInit = fetchMock.mock.calls[1][1] as RequestInit;
    expect(new Headers(getInit.headers).get("X-CSRF-Token")).toBeNull();
  });

  it("triggers unauthorized handler on 401 for protected API calls", async () => {
    const onUnauthorized = vi.fn();
    setUnauthorizedHandler(onUnauthorized);
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: "Not authenticated." }), {
          status: 401,
          headers: { "Content-Type": "application/json" },
        })
      )
    );

    await expect(apiFetch("/api/datasets/")).rejects.toThrow("Not authenticated.");
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
  });

  it("unwraps DocumentChunkListResponse items in listDocumentChunks", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            items: [
              {
                id: "c1",
                chunk_index: 0,
                page_start: 1,
                page_end: 1,
                char_start: 0,
                char_end: 10,
                content: "Chunk text",
                token_count: 2,
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      )
    );
    const chunks = await listDocumentChunks("doc-1");
    expect(chunks).toHaveLength(1);
    expect(chunks[0].content).toBe("Chunk text");
  });

  it("redirects unauthenticated users on protected routes to /login", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: "Not authenticated." }), {
          status: 401,
          headers: { "Content-Type": "application/json" },
        })
      )
    );

    render(
      <AuthProvider>
        <ApplicationShell>
          <div>Secret Workspace</div>
        </ApplicationShell>
      </AuthProvider>
    );

    await waitFor(() => {
      expect(replaceMock).toHaveBeenCalledWith("/login");
    });
    expect(screen.queryByText("Secret Workspace")).not.toBeInTheDocument();
  });

  it("renders LoginPage, submits credentials, and shows error on 401", async () => {
    mockPathname = "/login";
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: "Invalid email or password." }), {
          status: 401,
          headers: { "Content-Type": "application/json" },
        })
      )
    );

    render(
      <AuthProvider skipInitialFetch>
        <LoginPage />
      </AuthProvider>
    );

    fireEvent.change(screen.getByLabelText(/Email address/i), {
      target: { value: "user@datapilot.local" },
    });
    fireEvent.change(screen.getByLabelText(/Password/i), {
      target: { value: "WrongPassword1" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Sign In/i }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("Invalid email or password.");
    });
  });

  it("renders RegisterPage and signs in after registration", async () => {
    mockPathname = "/register";
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: "u1",
            email: "new@datapilot.local",
            display_name: "New User",
            role: "analyst",
            is_active: true,
            created_at: "2026-12-30T00:00:00Z",
          }),
          { status: 201, headers: { "Content-Type": "application/json" } }
        )
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            user: {
              id: "u1",
              email: "new@datapilot.local",
              display_name: "New User",
              role: "analyst",
              is_active: true,
              created_at: "2026-12-30T00:00:00Z",
            },
            csrf_token: "csrf_new",
            expires_at: "2026-12-31T00:00:00Z",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      );
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AuthProvider skipInitialFetch>
        <RegisterPage />
      </AuthProvider>
    );

    fireEvent.change(screen.getByLabelText(/Display name/i), { target: { value: "New User" } });
    fireEvent.change(screen.getByLabelText(/Email address/i), {
      target: { value: "new@datapilot.local" },
    });
    fireEvent.change(screen.getByLabelText(/Password/i), {
      target: { value: "StrongPass123" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Create Account/i }));

    await waitFor(() => {
      expect(replaceMock).toHaveBeenCalledWith("/");
    });
  });

  it("shows Admin Security link only for admin users and signs out cleanly", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AuthProvider
        skipInitialFetch
        initialUser={{
          id: "admin-1",
          email: "admin@datapilot.local",
          display_name: "Admin User",
          role: "admin",
          is_active: true,
          created_at: "2026-12-30T00:00:00Z",
        }}
      >
        <ApplicationShell>
          <div>Admin Workspace</div>
        </ApplicationShell>
      </AuthProvider>
    );

    expect(screen.getByText("Admin Security")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Sign Out/i }));

    await waitFor(() => {
      expect(replaceMock).toHaveBeenCalledWith("/login");
    });
  });

  it("disables self role change and self deactivation in AdminSecurityPage while keeping other users editable", async () => {
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/auth/admin/users")) {
        return Promise.resolve(
          new Response(
            JSON.stringify([
              {
                id: "admin-1",
                email: "admin@datapilot.local",
                display_name: "Admin User",
                role: "admin",
                is_active: true,
                created_at: "2026-12-30T00:00:00Z",
              },
              {
                id: "analyst-2",
                email: "analyst@datapilot.local",
                display_name: "Analyst User",
                role: "analyst",
                is_active: true,
                created_at: "2026-12-30T00:00:00Z",
              },
            ]),
            { status: 200, headers: { "Content-Type": "application/json" } }
          )
        );
      }
      if (url.includes("/api/auth/admin/audit-logs")) {
        return Promise.resolve(
          new Response(JSON.stringify([]), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          })
        );
      }
      return Promise.resolve(new Response(JSON.stringify([]), { status: 200 }));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AuthProvider
        skipInitialFetch
        initialUser={{
          id: "admin-1",
          email: "admin@datapilot.local",
          display_name: "Admin User",
          role: "admin",
          is_active: true,
          created_at: "2026-12-30T00:00:00Z",
        }}
      >
        <AdminSecurityPage />
      </AuthProvider>
    );

    const selfSelect = await screen.findByLabelText("Role for admin@datapilot.local");
    const otherSelect = await screen.findByLabelText("Role for analyst@datapilot.local");
    expect(selfSelect).toBeDisabled();
    expect(otherSelect).not.toBeDisabled();

    const selfRow = selfSelect.closest("tr")!;
    const otherRow = otherSelect.closest("tr")!;
    expect(within(selfRow).getByRole("button", { name: "Disable" })).toBeDisabled();
    expect(within(otherRow).getByRole("button", { name: "Disable" })).not.toBeDisabled();
    expect(
      within(selfRow).getByText(
        "You cannot change your own administrator role or deactivate your own account."
      )
    ).toBeInTheDocument();
  });
});
