import { expect, test, type Page } from "@playwright/test";

function uniqueEmail(): string {
  const suffix = `${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
  return `e2e_${suffix}@example.com`;
}

async function registerAndLandHome(page: Page, email: string, password: string) {
  await page.goto("/register");
  await page.fill("#reg-name", "E2E Analyst");
  await page.fill("#reg-email", email);
  await page.fill("#reg-password", password);
  await page.getByRole("button", { name: /create account/i }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByText(/DataPilot/i).first()).toBeVisible();
}

test.describe("DataPilot AI End-to-End Journeys", () => {
  test("Journey A & F: Auth registration, login error handling, sign-out, and CSRF protection", async ({
    page,
  }) => {
    // Unauthenticated access to root should redirect to /login
    await page.goto("/");
    await expect(page).toHaveURL(/\/login/);

    const email = uniqueEmail();
    const password = "E2E-Strong-Password-123!";
    await registerAndLandHome(page, email, password);

    // Mutating API request without CSRF header should be rejected (403)
    const csrfBlockedStatus = await page.evaluate(async () => {
      const resp = await fetch("/api/auth/logout", { method: "POST" });
      return resp.status;
    });
    expect(csrfBlockedStatus).toBe(403);

    // Sign out via UI button
    await page.getByRole("button", { name: /sign out/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // Invalid password shows error alert
    await page.fill("#login-email", email);
    await page.fill("#login-password", "WrongPassword999!");
    await page.getByRole("button", { name: /sign in/i }).click();
    await expect(page.getByRole("alert")).toBeVisible();

    // Valid password succeeds
    await page.fill("#login-password", password);
    await page.getByRole("button", { name: /sign in/i }).click();
    await expect(page).toHaveURL(/\/$/);
  });

  test("Journey B, C, D, E: Data Sources CSV upload, Documents/RAG, Investigations, and Analysis Forecasting", async ({
    page,
  }) => {
    const email = uniqueEmail();
    const password = "E2E-Strong-Password-123!";
    await registerAndLandHome(page, email, password);

    // Journey B: Data Sources - switch to CSV Datasets tab, upload CSV, import to PostgreSQL & register connection
    await page.goto("/data-sources");
    await expect(page.getByRole("heading", { name: "Data Sources" })).toBeVisible();
    await page.getByRole("button", { name: /CSV Datasets/i }).click();

    const csvName = `e2e_metrics_${Date.now()}.csv`;
    const csvInput = page.locator('input[type="file"][accept*=".csv"]').first();
    await csvInput.setInputFiles({
      name: csvName,
      mimeType: "text/csv",
      buffer: Buffer.from("day,revenue\n2026-01-01,100\n2026-01-02,125\n2026-01-03,140\n"),
    });
    await expect(page.getByText(csvName).first()).toBeVisible();

    // Import into datapilot_data on datapilot_test
    await page.getByRole("button", { name: /Import to PostgreSQL/i }).click();
    await expect(page.getByText(/Imported 3 rows into datapilot_data\./i)).toBeVisible({ timeout: 15_000 });

    // Also test CSV dataset deletion with confirmation using a separate disposable CSV
    await csvInput.setInputFiles({
      name: "e2e_delete_me.csv",
      mimeType: "text/csv",
      buffer: Buffer.from("k,v\na,1\n"),
    });
    await expect(page.getByText("e2e_delete_me.csv").first()).toBeVisible();
    await page.getByRole("button", { name: /Delete e2e_delete_me\.csv/i }).click();
    await page.getByRole("button", { name: /Confirm delete e2e_delete_me\.csv/i }).click();
    await expect(page.getByText(/Deleted dataset e2e_delete_me\.csv/i)).toBeVisible();

    // Register PostgreSQL connection to datapilot_test so Investigation executes real SQL + Chart
    const dbUrl = new URL(
      (process.env.TEST_DATABASE_URL || "postgresql+psycopg://postgres:postgres123@localhost:5432/datapilot_test").replace(
        "postgresql+psycopg://",
        "postgresql://"
      )
    );
    const connResp = await page.evaluate(
      async ({ host, port, database_name, username, password }) => {
        const csrf = document.cookie.match(/datapilot_csrf=([^;]+)/)?.[1] || "";
        const r = await fetch("/api/connections/", {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
          body: JSON.stringify({
            name: "E2E Test DB",
            host,
            port,
            database_name,
            username,
            password,
            execution_username: username,
            execution_password: password,
          }),
        });
        if (!r.ok) return r.status;
        const created = await r.json();
        const ref = await fetch(`/api/connections/${created.id}/refresh`, {
          method: "POST",
          headers: { "X-CSRF-Token": csrf },
        });
        return ref.status;
      },
      {
        host: dbUrl.hostname || "localhost",
        port: Number(dbUrl.port || 5432),
        database_name: dbUrl.pathname.replace(/^\//, "") || "datapilot_test",
        username: decodeURIComponent(dbUrl.username || "postgres"),
        password: decodeURIComponent(dbUrl.password || "postgres123"),
      }
    );
    expect([200, 201]).toContain(connResp);

    // Journey C: Documents & RAG - upload TXT document & ask grounded question
    await page.goto("/documents");
    await expect(page.getByRole("heading", { name: /Document/i }).first()).toBeVisible();
    const docInput = page.locator('input[type="file"]').first();
    await docInput.setInputFiles({
      name: "e2e_ops_note.txt",
      mimeType: "text/plain",
      buffer: Buffer.from(
        "NovaLab reactor yield dropped in Q4 due to sensor calibration drift on Line B.\n",
      ),
    });
    await expect(page.getByText("e2e_ops_note.txt").first()).toBeVisible();

    const ragInput = page.locator('input[placeholder*="Ask"], textarea[placeholder*="Ask"]').first();
    if (await ragInput.isVisible()) {
      await ragInput.fill("Why did reactor yield drop?");
      await page.getByRole("button", { name: /ask/i }).first().click();
      await expect(
        page.getByText(/Deterministic E2E RAG answer grounded in uploaded document evidence/i),
      ).toBeVisible();
    }

    // Journey D: Investigations submission, detail view (SQL, Data, Charts, Evidence, Verification, Export) & History
    await page.goto("/investigations");
    await expect(page.getByRole("heading", { name: /Investigations/i }).first()).toBeVisible();
    const invTextarea = page.locator("textarea").first();
    await expect(invTextarea).toBeVisible();
    await invTextarea.fill("What is the daily revenue trend and why did reactor yield drop?");
    const startBtn = page.getByRole("button", { name: /start|run|investigate/i }).first();
    await expect(startBtn).toBeEnabled();
    await startBtn.click();
    await page.waitForURL(/\/investigations\/[0-9a-f-]+/i, { timeout: 20_000 });
    await expect(page.getByText(/What is the daily revenue trend/i).first()).toBeVisible();

    // A. Generated SQL tab
    await page.getByRole("button", { name: "SQL", exact: true }).click();
    await expect(page.getByText(/SELECT day, revenue FROM datapilot_data\./i)).toBeVisible({ timeout: 10_000 });

    // B. Result Table (Data tab)
    await page.getByRole("button", { name: "Data", exact: true }).click();
    await expect(page.getByText("2026-01-01").first()).toBeVisible();
    await expect(page.getByText("140").first()).toBeVisible();

    // C. Chart Rendering (Visualizations tab)
    await page.getByRole("button", { name: "Visualizations", exact: true }).click();
    await expect(page.locator(".recharts-wrapper").first()).toBeVisible({ timeout: 10_000 });

    // D. Citations & Evidence tab
    await page.getByRole("button", { name: "Evidence", exact: true }).click();
    await expect(page.getByText("e2e_ops_note.txt").first()).toBeVisible();

    // E. Verification tab
    await page.getByRole("button", { name: "Verification", exact: true }).click();
    const runVerifyBtn = page.getByRole("button", { name: /Verify/i }).first();
    if (await runVerifyBtn.isVisible()) {
      await runVerifyBtn.click();
    }

    // F. Export Report download & JSON validation
    const [download] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("button", { name: /Export Report/i }).click(),
    ]);
    const downloadPath = await download.path();
    expect(downloadPath).toBeTruthy();
    const fs = await import("node:fs");
    const exported = JSON.parse(fs.readFileSync(downloadPath!, "utf-8"));
    expect(exported.original_question).toContain("What is the daily revenue trend");
    expect(exported.sql).toContain("SELECT day, revenue FROM datapilot_data.");
    expect(Array.isArray(exported.rows)).toBe(true);
    expect(exported.rows.length).toBe(3);

    // G. Lifecycle: reload detail, visit history, back/forward navigation
    await page.reload();
    await expect(page.getByText(/What is the daily revenue trend/i).first()).toBeVisible();
    await page.goto("/history");
    await expect(page.getByRole("heading", { name: /History/i }).first()).toBeVisible();
    await page.goBack();
    await expect(page).toHaveURL(/\/investigations\/[0-9a-f-]+/i);
    await page.goForward();
    await expect(page).toHaveURL(/\/history/);

    // Non-admin user visiting /admin sees role restriction
    await page.goto("/admin");
    await expect(page.getByText(/Administrator role is required/i)).toBeVisible();

    // Clean up uploaded document via UI Delete button
    await page.goto("/documents");
    const delDocBtn = page.getByRole("button", { name: /Delete e2e_ops_note\.txt/i });
    if (await delDocBtn.isVisible()) {
      await delDocBtn.click();
      await expect(page.getByText("e2e_ops_note.txt")).toHaveCount(0);
    }

    // Journey E: Statistical Analysis & Forecasting tool availability
    await page.goto("/analysis");
    await expect(page.getByText(/Approved Statistical \/ ML Tool/i)).toBeVisible();
    await expect(page.locator('option[value="forecasting"]')).toHaveCount(1);

    // Evaluation Dashboard: persisted benchmark runs & comparison
    await page.goto("/evaluation");
    await expect(page.getByRole("heading", { name: /Evaluation & Benchmark Reliability/i })).toBeVisible();
    await expect(page.getByText(/eval_03688d9f1028/i)).toBeVisible();
    await page.getByRole("button", { name: /Compare Runs/i }).click();
    await expect(page.getByText(/Improved:/i)).toBeVisible();
  });

  test("Journey H: Cross-user isolation in UI", async ({ page }) => {
    const emailA = uniqueEmail();
    const emailB = uniqueEmail();
    const pw = "E2E-Strong-Password-123!";
    await registerAndLandHome(page, emailA, pw);
    await page.goto("/documents");
    const docInput = page.locator('input[type="file"]').first();
    await docInput.setInputFiles({
      name: "e2e_private_a.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("Confidential User A protocol note.\n"),
    });
    await expect(page.getByText("e2e_private_a.txt").first()).toBeVisible();
    await page.getByRole("button", { name: /sign out/i }).click();
    await expect(page).toHaveURL(/\/login/);

    await registerAndLandHome(page, emailB, pw);
    await page.goto("/documents");
    await expect(page.getByText("e2e_private_a.txt")).toHaveCount(0);
  });

  test("Journey G: Responsive viewports (Desktop 1280x800, Tablet 768x1024, Mobile 390x844)", async ({
    page,
  }) => {
    const email = uniqueEmail();
    const password = "E2E-Strong-Password-123!";
    await registerAndLandHome(page, email, password);

    const viewports = [
      { name: "desktop", width: 1280, height: 800 },
      { name: "tablet", width: 768, height: 1024 },
      { name: "mobile", width: 390, height: 844 },
    ];

    for (const vp of viewports) {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      for (const route of ["/", "/data-sources", "/documents", "/analysis"]) {
        await page.goto(route);
        await page.waitForLoadState("networkidle");
        const overflow = await page.evaluate(() => {
          return document.documentElement.scrollWidth > window.innerWidth + 2;
        });
        expect(overflow, `Horizontal overflow on ${route} at ${vp.name}`).toBe(false);
      }
    }
  });
});
