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

    // Journey B: Data Sources - switch to CSV Datasets tab & upload CSV
    await page.goto("/data-sources");
    await expect(page.getByRole("heading", { name: "Data Sources" })).toBeVisible();
    await page.getByRole("button", { name: /CSV Datasets/i }).click();

    const csvInput = page.locator('input[type="file"][accept*=".csv"]').first();
    await csvInput.setInputFiles({
      name: "e2e_metrics.csv",
      mimeType: "text/csv",
      buffer: Buffer.from("day,revenue\n2026-01-01,100\n2026-01-02,125\n2026-01-03,140\n"),
    });
    await expect(page.getByText("e2e_metrics.csv").first()).toBeVisible();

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

    // Journey D: Investigations & History
    await page.goto("/investigations");
    await expect(page.getByRole("heading", { name: /Investigations/i }).first()).toBeVisible();
    await page.goto("/history");
    await expect(page.getByRole("heading", { name: /History/i }).first()).toBeVisible();

    // Journey E: Statistical Analysis & Forecasting tool availability
    await page.goto("/analysis");
    await expect(page.getByText(/Approved Statistical \/ ML Tool/i)).toBeVisible();
    await expect(page.locator('option[value="forecasting"]')).toHaveCount(1);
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
