import { expect, test } from "./test-base";

const DAY_MS = 86_400_000;
const BASE_MS = Date.UTC(2026, 0, 5, 0, 0, 0);

function makeSixPaneFixture(fromMs: number, toMs: number) {
  const n = 120;
  const step = Math.max(3_600_000, Math.floor((toMs - fromMs) / n));
  const ts = Array.from({ length: n }, (_, i) => fromMs + i * step);
  const gapFlags = ts.map((_, i) => i === 60);
  const asOfDates = ts.map((t) => new Date(t).toISOString().slice(0, 10));
  const health = { state: "current", reasons: [], as_of: "2026-12-30T00:00:00Z", reason: "ok", source: "lake" };

  return {
    generated_at: "2026-12-31T00:00:00Z",
    request_sha256: "fixture-6pane",
    as_of_mode: "latest",
    as_of_ms: null,
    ingest_cutoff: null,
    markers: [],
    problems: {},
    panes: [
      {
        pane_id: "p1",
        series: [
          {
            ref_id: "btc_ohlc",
            series_id: null,
            ohlc_group: "ohlcv:hl:BTC:15m",
            kind: "ohlc",
            cadence: "15m",
            native_step_ms: 900_000,
            state: "ok",
            job_id: null,
            timestamps_ms: ts,
            values: null,
            ohlc: {
              open: ts.map((_, i) => 90_000 + i * 50),
              high: ts.map((_, i) => 90_300 + i * 50),
              low: ts.map((_, i) => 89_800 + i * 50),
              close: ts.map((_, i) => 90_100 + i * 50),
              volume: ts.map(() => 1000),
            },
            gap_flags: gapFlags,
            as_of_dates: asOfDates,
            transform_chain: [],
            causal: true,
            badge: null,
            decimation: {
              method: "ohlc",
              bucket_ms: step,
              native_points: n * 4,
              output_points: n,
              loaded_from_ms: fromMs,
              loaded_to_ms: toMs,
            },
            extras: null,
            anchor_ms: null,
            chart_health: health,
          },
        ],
      },
      ...["p2", "p3", "p4", "p5", "p6"].map((paneId, idx) => ({
        pane_id: paneId,
        series: [
          {
            ref_id: `s_${paneId}`,
            series_id: `fixture:domain:${paneId}:1d:value`,
            ohlc_group: null,
            kind: "line",
            cadence: idx === 0 ? "1h" : idx === 1 ? "1d" : "1w",
            native_step_ms: idx === 0 ? 3_600_000 : idx === 1 ? DAY_MS : 7 * DAY_MS,
            state: "ok",
            job_id: null,
            timestamps_ms: ts,
            values: ts.map((_, i) => (i === 60 ? null : 100 + idx * 10 + Math.sin(i / 6) * 5)),
            ohlc: null,
            gap_flags: gapFlags,
            as_of_dates: asOfDates,
            transform_chain: [],
            causal: true,
            badge: null,
            decimation: {
              method: "none",
              bucket_ms: null,
              native_points: n,
              output_points: n,
              loaded_from_ms: fromMs,
              loaded_to_ms: toMs,
            },
            extras: null,
            anchor_ms: null,
            chart_health: health,
          },
        ],
      })),
    ],
  };
}

test.describe("SyncedStack E2E (S3-G4, S3-G8, S3-G9)", () => {
  test("6-pane stack syncs pointer readout, clears cursor on leave, and debounces rapid wheel", async ({ page }) => {
    const pageErrors: string[] = [];
    page.on("pageerror", (e) => pageErrors.push(e.message));

    let queryCount = 0;
    await page.route("**/api/catalog/series*", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          generated_at: "2026-12-31T00:00:00Z",
          series: [],
          next_cursor: null,
          missing: [],
          problems: {},
        }),
      });
    });
    await page.route("**/api/catalog/query", async (route) => {
      queryCount += 1;
      const body = route.request().postDataJSON() as { from_ms: number; to_ms: number };
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(makeSixPaneFixture(body.from_ms, body.to_ms)),
      });
    });

    const panes = [
      { paneId: "p1", stretch: 2, series: [{ refId: "btc_ohlc", kind: "ohlc", ohlcGroup: "ohlcv:hl:BTC:15m", label: "BTC 15m" }] },
      ...["p2", "p3", "p4", "p5", "p6"].map((paneId) => ({
        paneId,
        stretch: 1,
        series: [{ refId: `s_${paneId}`, kind: "line", seriesId: `fixture:domain:${paneId}:1d:value`, label: paneId.toUpperCase() }],
      })),
    ];
    const encoded = Buffer.from(JSON.stringify(panes))
      .toString("base64")
      .replace(/\+/g, "-")
      .replace(/\//g, "_")
      .replace(/=+$/, "");

    const fromMs = BASE_MS;
    const toMs = BASE_MS + 120 * DAY_MS;

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(`/workbench?panes=${encoded}&from=${fromMs}&to=${toMs}`);
    await expect(page.getByTestId("quant-synced-stack")).toBeVisible();
    await expect(page.locator('[data-testid="quant-stack-canvas"] canvas').first()).toBeVisible();

    const canvasBox = await page.getByTestId("quant-stack-canvas").boundingBox();
    expect(canvasBox).not.toBeNull();

    // Pointer move updates readout; pointer leave clears cursor
    await page.mouse.move(canvasBox!.x + canvasBox!.width * 0.5, canvasBox!.y + 60);
    await page.waitForTimeout(80);
    await expect(page.getByTestId("quant-readout-strip")).not.toContainText("Move pointer");

    await page.mouse.move(2, 2);
    await page.waitForTimeout(80);
    await expect(page.getByTestId("quant-readout-strip")).toContainText("Move pointer");

    // 20 rapid wheel steps yield <= 2 answered requests due to 250ms debounce + abort
    const beforeWheel = queryCount;
    await page.mouse.move(canvasBox!.x + canvasBox!.width * 0.5, canvasBox!.y + 80);
    for (let i = 0; i < 20; i += 1) {
      await page.mouse.wheel(0, -40);
    }
    await page.waitForTimeout(500);
    expect(queryCount - beforeWheel).toBeLessThanOrEqual(2);

    expect(pageErrors).toEqual([]);
  });

  test("non-stack route /system fetches zero lightweight-charts chunks (S3-G8)", async ({ page }) => {
    const lwcRequests: string[] = [];
    page.on("request", (req) => {
      if (req.url().toLowerCase().includes("lightweight-charts")) {
        lwcRequests.push(req.url());
      }
    });
    await page.goto("/system");
    await expect(page.getByTestId("system-status-view")).toBeVisible();
    expect(lwcRequests).toEqual([]);
  });
});
