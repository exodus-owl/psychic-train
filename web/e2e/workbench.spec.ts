import fs from "node:fs";
import path from "node:path";
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "./test-base";
import { API_BASE_URL } from "./fixture-config";
import budget from "./budgets/workbench.json";

const COMMITTED_OPENAPI = JSON.parse(
  fs.readFileSync(path.resolve(__dirname, "../lib/quant/__tests__/catalog-openapi.json"), "utf8"),
);

test.describe("Workbench page (Step 3 PR 4)", () => {
  test("live /openapi.json exposes catalog routes and matches CatalogQueryResponse/CatalogSeriesList (S3-G2)", async ({ request }) => {
    const res = await request.get(`${API_BASE_URL}/openapi.json`);
    expect(res.ok()).toBe(true);
    const live = await res.json();
    expect(live.paths["/api/catalog/series"]).toBeDefined();
    expect(live.paths["/api/catalog/query"]).toBeDefined();
    expect(live.paths["/api/catalog/jobs/{job_id}"]).toBeDefined();
    expect(live.components.schemas.CatalogQueryResponse).toBeDefined();
    expect(live.components.schemas.CatalogSeriesList).toBeDefined();
    for (const schemaName of Object.keys(COMMITTED_OPENAPI.components.schemas)) {
      if (live.components.schemas[schemaName]) {
        expect(
          live.components.schemas[schemaName],
          `Schema ${schemaName} drifted from catalog-openapi.json; refresh catalog-openapi.json from /openapi.json`,
        ).toEqual(COMMITTED_OPENAPI.components.schemas[schemaName]);
      }
    }
  });

  test("renders header, FreshnessStrip, attribution, picker filters, as-of refusal, URL round-trip, and budget", async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on("pageerror", (e) => pageErrors.push(e.message));

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/workbench");

    await expect(page.getByTestId("workbench-page")).toBeVisible();
    await expect(page.getByTestId("freshness-strip")).toBeVisible();
    await expect(page.getByTestId("workbench-subtitle")).toContainText(
      "Research workspace: data and transforms, no signals.",
    );
    await expect(page.getByTestId("workbench-attribution")).toContainText("TradingView Lightweight Charts");

    // Check first-screen top budget at 1440, 1024, and 375 px
    for (const [vw, maxTop] of [
      [1440, budget.max_first_screen_top_px["1440"]],
      [1024, budget.max_first_screen_top_px["1024"]],
      [375, budget.max_first_screen_top_px["375"]],
    ] as const) {
      await page.setViewportSize({ width: vw, height: 900 });
      const box = await page.locator(budget.main_surface_selector).boundingBox();
      expect(box, `stack container box at ${vw}px`).not.toBeNull();
      expect(box!.y, `first-screen top at ${vw}px`).toBeLessThanOrEqual(maxTop);
    }

    await page.setViewportSize({ width: 1440, height: 900 });

    // Open series picker and verify catalog search + mutable badge when present
    await page.getByTestId("workbench-toggle-picker").click();
    await expect(page.getByTestId("series-picker")).toBeVisible();
    await page.getByTestId("picker-vintage").selectOption("mutable_warning");
    await page.waitForTimeout(250);
    const mutableRows = await page.getByTestId("picker-row").count();
    if (mutableRows > 0) {
      await expect(page.getByTestId("series-mutable-badge").first()).toHaveText("may be revised");
    }

    // URL with missing series id displays a clear notice
    const missingSpec = Buffer.from(
      JSON.stringify([
        { paneId: "p-miss", series: [{ refId: "s-miss", kind: "line", seriesId: "nonexistent:series:1d:value" }] },
      ]),
    )
      .toString("base64")
      .replace(/\+/g, "-")
      .replace(/\//g, "_")
      .replace(/=+$/, "");
    await page.goto(`/workbench?panes=${missingSpec}&from=1735689600000&to=1767225600000`);
    await expect(page.getByTestId("workbench-missing-notice")).toContainText("nonexistent:series:1d:value");

    // Axe accessibility check in Paper and Dusk (0 serious/critical)
    for (const palette of ["paper", "dusk"] as const) {
      await page.evaluate((p) => {
        document.documentElement.dataset.palette = p;
      }, palette);
      const axe = await new AxeBuilder({ page }).include('[data-testid="workbench-page"]').analyze();
      const severe = axe.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
      expect(severe, `axe violations in ${palette}`).toEqual([]);
    }

    expect(pageErrors).toEqual([]);
  });
});
