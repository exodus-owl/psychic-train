import fs from "node:fs";
import path from "node:path";
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "./test-base";
import { API_BASE_URL } from "./fixture-config";
import { CATALOG_DOMAINS } from "../components/quant/SeriesPicker";
import budget from "./budgets/workbench.json";

const COMMITTED_OPENAPI = JSON.parse(
  fs.readFileSync(path.resolve(__dirname, "../lib/quant/__tests__/catalog-openapi.json"), "utf8"),
) as { live_schema_names: string[]; components: { schemas: Record<string, unknown> } };

test.describe("Workbench page (Step 3 PR 4)", () => {
  test("live /openapi.json matches every committed catalog schema strictly (S3-G2, R1-8)", async ({ request }) => {
    const res = await request.get(`${API_BASE_URL}/openapi.json`);
    expect(res.ok()).toBe(true);
    const live = await res.json();
    expect(live.paths["/api/catalog/series"]).toBeDefined();
    expect(live.paths["/api/catalog/query"]).toBeDefined();
    expect(live.paths["/api/catalog/jobs/{job_id}"]).toBeDefined();
    expect(COMMITTED_OPENAPI.live_schema_names.length).toBeGreaterThan(0);
    for (const schemaName of COMMITTED_OPENAPI.live_schema_names) {
      expect(
        live.components.schemas[schemaName],
        `Schema ${schemaName} missing or drifted from catalog-openapi.json`,
      ).toEqual(COMMITTED_OPENAPI.components.schemas[schemaName]);
    }
  });

  test("every domain option in SeriesPicker is accepted by GET /api/catalog/series (R1-2)", async ({ request }) => {
    for (const domain of CATALOG_DOMAINS) {
      const res = await request.get(`${API_BASE_URL}/api/catalog/series?domain=${encodeURIComponent(domain)}&limit=1`);
      expect(res.status(), `domain ${domain} should be accepted`).toBe(200);
    }
  });

  test("renders header, FreshnessStrip, attribution, OHLC add, as-of refusal, URL round-trip, layout shift, and axe", async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on("pageerror", (e) => pageErrors.push(e.message));

    // The freshness answer waits until the page is measured, so that what it does to the page is always seen (0 px layout shift)
    let letItCome = () => {};
    const measured = new Promise<void>((r) => (letItCome = r));
    await page.route("**/api/freshness/summary", async (route) => {
      await measured;
      await route.continue();
    });
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/workbench");

    await expect(page.getByTestId("workbench-page")).toBeVisible();
    const initialTop = (await page.locator(budget.main_surface_selector).boundingBox())!.y;

    await expect(page.getByTestId("freshness-strip")).toBeVisible();
    await expect(page.getByTestId("workbench-subtitle")).toContainText(
      "Research workspace: data and transforms, no signals.",
    );
    await expect(page.getByTestId("workbench-attribution")).toContainText("TradingView Lightweight Charts");

    const strip = page.getByTestId("freshness-strip");
    const stripBefore = (await strip.boundingBox())!.height;
    letItCome();
    await expect.poll(async () => (await strip.boundingBox())!.height).toBeGreaterThan(stripBefore);
    const settledTop = (await page.locator(budget.main_surface_selector).boundingBox())!.y;
    expect(Math.abs(settledTop - initialTop)).toBeLessThanOrEqual(budget.max_layout_shift_px);

    await expect(page.getByTestId("quant-stack-canvas")).toBeVisible();
    // Check first-screen top budget and no horizontal overflow at 1440, 1024, and 375 px
    for (const [vw, maxTop] of [
      [1440, budget.max_first_screen_top_px["1440"]],
      [1024, budget.max_first_screen_top_px["1024"]],
      [375, budget.max_first_screen_top_px["375"]],
    ] as const) {
      await page.setViewportSize({ width: vw, height: 900 });
      const box = await page.locator(budget.main_surface_selector).boundingBox();
      expect(box, `stack container box at ${vw}px`).not.toBeNull();
      expect(box!.y, `first-screen top at ${vw}px`).toBeLessThanOrEqual(maxTop);
      // A chart that has not followed the narrower window yet is as wide as it was: that may never make the page wider
      const overflow = await page.evaluate(() => {
        const late = document.createElement("div");
        late.style.cssText = "width: 2000px; height: 1px";
        document.querySelector('[data-testid="quant-stack-canvas"]')!.append(late);
        const root = document.documentElement;
        const seen = { scrollWidth: root.scrollWidth, clientWidth: root.clientWidth };
        late.remove();
        return seen;
      });
      expect(overflow.scrollWidth, `no horizontal overflow at ${vw}px`).toBeLessThanOrEqual(
        overflow.clientWidth,
      );
    }

    await page.setViewportSize({ width: 1440, height: 900 });

    // Open series picker, search for daily close with OHLC group, add OHLC and verify 200 + kind="ohlc" (R1-1, R2-4)
    await page.getByTestId("workbench-toggle-picker").click();
    await expect(page.getByTestId("series-picker")).toBeVisible();
    await page.getByTestId("picker-search").fill(":1d:close");
    const ohlcBtn = page.locator('[data-testid^="picker-add-ohlc-"]').first();
    await expect(ohlcBtn).toBeVisible();
    const ohlcQueryPromise = page.waitForResponse((res) => {
      if (!res.url().includes("/api/catalog/query") || res.request().method() !== "POST") {
        return false;
      }
      const body = res.request().postDataJSON() as {
        panes?: Array<{ series?: Array<{ kind?: string }> }>;
      } | null;
      return Boolean(body?.panes?.some((p) => p.series?.some((s) => s.kind === "ohlc")));
    });
    await ohlcBtn.click();
    const ohlcRes = await ohlcQueryPromise;
    expect(ohlcRes.status()).toBe(200);
    const ohlcBody = ohlcRes.request().postDataJSON() as {
      panes: Array<{ series: Array<{ kind: string; series_id: string | null; ohlc_group: string | null }> }>;
    };
    const ohlcSeries = ohlcBody.panes.flatMap((p) => p.series).filter((s) => s.kind === "ohlc");
    expect(ohlcSeries.length).toBeGreaterThanOrEqual(1);
    expect(ohlcSeries.every((s) => s.series_id === null && typeof s.ohlc_group === "string")).toBe(true);
    await expect(page.getByTestId("quant-stack-fetch-error")).toHaveCount(0);

    // URL round-trip: reload with explicit panes + from + to + asof + mutable series refusal
    await page.route("**/api/catalog/series*", async (route) => {
      const url = new URL(route.request().url());
      if (url.searchParams.get("ids")?.includes("mutable:test:1d:val")) {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            generated_at: "2026-12-31T00:00:00Z",
            series: [
              {
                series_id: "mutable:test:1d:val",
                domain: "regime",
                display_name: "Mutable Test Series",
                unit: "USD",
                cadence: "1d",
                native_step_ms: 86_400_000,
                default_scale: "linear",
                vintage_class: "mutable_warning",
                causal_availability_rule: "not_causal_mutable",
                first_event_ms: 1735689600000,
                last_event_ms: 1767225600000,
                dataset_id: "test",
                freshness: { state: "current", reasons: [], as_of: "2026-12-30T00:00:00Z", reason: "ok", source: "cache" },
                source_kind: "cache",
                ohlc_group: null,
              },
            ],
            next_cursor: null,
            missing: ["nonexistent:series:1d:value"],
            problems: {},
          }),
        });
        return;
      }
      await route.continue();
    });
    await page.route("**/api/catalog/query", async (route) => {
      const body = route.request().postDataJSON() as { as_of_ms: number | null; panes: Array<{ pane_id: string }> };
      if (body.panes.some((p) => p.pane_id === "pane-mut")) {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            generated_at: "2026-12-31T00:00:00Z",
            request_sha256: "mut-refused",
            as_of_mode: body.as_of_ms ? "as_of" : "latest",
            as_of_ms: body.as_of_ms,
            ingest_cutoff: null,
            markers: [],
            problems: {},
            panes: [
              {
                pane_id: "pane-mut",
                series: [
                  {
                    ref_id: "s-mut",
                    series_id: "mutable:test:1d:val",
                    ohlc_group: null,
                    kind: "line",
                    cadence: "1d",
                    native_step_ms: 86_400_000,
                    state: "refused_mutable",
                    job_id: null,
                    timestamps_ms: [],
                    values: [],
                    ohlc: null,
                    gap_flags: [],
                    as_of_dates: [],
                    transform_chain: [],
                    causal: false,
                    badge: null,
                    decimation: null,
                    extras: null,
                    anchor_ms: null,
                    chart_health: { state: "warning", reasons: ["mutable"], as_of: "2026-12-30T00:00:00Z", reason: "mutable", source: "cache" },
                  },
                ],
              },
            ],
          }),
        });
        return;
      }
      await route.continue();
    });

    const roundTripPanes = [
      {
        paneId: "pane-mut",
        stretch: 2,
        scale: "log",
        series: [
          { refId: "s-mut", kind: "line", seriesId: "mutable:test:1d:val" },
          { refId: "s-miss", kind: "line", seriesId: "nonexistent:series:1d:value" },
        ],
      },
    ];
    const encoded = Buffer.from(JSON.stringify(roundTripPanes))
      .toString("base64")
      .replace(/\+/g, "-")
      .replace(/\//g, "_")
      .replace(/=+$/, "");
    await page.goto(`/workbench?panes=${encoded}&from=1735689600000&to=1767225600000&asof=1751328000000`);
    await expect(page.getByTestId("workbench-missing-notice")).toContainText("nonexistent:series:1d:value");
    await expect(page.getByTestId("quant-series-state-s-mut")).toContainText("Not recorded as known on that date.");
    await expect(page.getByTestId("wb-stretch-pane-mut")).toHaveValue("2");
    await expect(page.getByTestId("wb-scale-pane-mut")).toHaveValue("log");
    await expect(page.getByTestId("workbench-asof-input")).toHaveValue("2025-07-01T00:00");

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
