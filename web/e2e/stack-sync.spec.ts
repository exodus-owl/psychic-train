import { expect, test } from "./test-base";

const DAY_MS = 86_400_000;
const BASE_MS = Date.UTC(2026, 0, 5, 0, 0, 0);

function makeSixPaneFixture(fromMs: number, toMs: number, n = 120) {
  const step = Math.max(900_000, Math.floor((toMs - fromMs) / n));
  const ts = Array.from({ length: n }, (_, i) => fromMs + i * step);
  const gapFlags = ts.map((_, i) => i === Math.floor(n / 2));
  const asOfDates = ts.map((t) => new Date(t).toISOString().slice(0, 10));
  const health = { state: "current", reasons: [], as_of: "2026-12-30T00:00:00Z", reason: "ok", source: "lake" };

  return {
    generated_at: "2026-12-31T00:00:00Z",
    request_sha256: `fixture-6pane-${fromMs}-${toMs}-${n}`,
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
              open: ts.map((_, i) => 90_000 + i * 10),
              high: ts.map((_, i) => 90_300 + i * 10),
              low: ts.map((_, i) => 89_800 + i * 10),
              close: ts.map((_, i) => 90_100 + i * 10),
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
            values: ts.map((_, i) => (i === Math.floor(n / 2) ? null : 100 + idx * 10 + (i % 7))),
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

function encodeSixPanes(): string {
  const panes = [
    { paneId: "p1", stretch: 2, series: [{ refId: "btc_ohlc", kind: "ohlc", ohlcGroup: "ohlcv:hl:BTC:15m" }] },
    ...["p2", "p3", "p4", "p5", "p6"].map((paneId) => ({
      paneId,
      stretch: 1,
      series: [{ refId: `s_${paneId}`, kind: "line", seriesId: `fixture:domain:${paneId}:1d:value` }],
    })),
  ];
  return Buffer.from(JSON.stringify(panes))
    .toString("base64")
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

test.describe("SyncedStack E2E (S3-G4, S3-G8, S3-G9)", () => {
  test("6-pane stack syncs readout, 1-bucket pan sends 0 requests, zoom refetches once, and rapid wheel debounces", async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on("pageerror", (e) => pageErrors.push(e.message));

    const queries: Array<{ from_ms: number; to_ms: number }> = [];
    await page.route("**/api/catalog/series*", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          generated_at: "2026-12-31T00:00:00Z",
          series: [
            {
              series_id: "extra:series:1d:val",
              domain: "regime",
              display_name: "Extra Added Series",
              unit: "USD",
              cadence: "1d",
              native_step_ms: DAY_MS,
              default_scale: "linear",
              vintage_class: "immutable_snapshot",
              causal_availability_rule: "as_of_knowledge_ts",
              first_event_ms: BASE_MS,
              last_event_ms: BASE_MS + 120 * DAY_MS,
              dataset_id: "extra",
              freshness: { state: "current", reasons: [], as_of: "2026-12-30T00:00:00Z", reason: "ok", source: "lake" },
              source_kind: "lake",
              ohlc_group: null,
            },
          ],
          next_cursor: null,
          missing: [],
          problems: {},
        }),
      });
    });
    await page.route("**/api/catalog/query", async (route) => {
      const body = route.request().postDataJSON() as { from_ms: number; to_ms: number };
      queries.push({ from_ms: body.from_ms, to_ms: body.to_ms });
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(makeSixPaneFixture(body.from_ms, body.to_ms, 120)),
      });
    });

    const fromMs = BASE_MS;
    const toMs = BASE_MS + 120 * DAY_MS;

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(`/workbench?panes=${encodeSixPanes()}&from=${fromMs}&to=${toMs}`);
    await expect(page.getByTestId("quant-synced-stack")).toBeVisible();
    await expect(page.locator('[data-testid="quant-stack-canvas"] canvas').first()).toBeVisible();
    expect(queries.length).toBeGreaterThanOrEqual(1);

    const canvasBox = (await page.getByTestId("quant-stack-canvas").boundingBox())!;

    // Hover over chart -> readout shows formatted BTC price (90,xxx) from fixture; pointerleave clears it
    await page.mouse.move(canvasBox.x + canvasBox.width * 0.3, canvasBox.y + 60);
    await page.waitForTimeout(80);
    const readoutText = (await page.getByTestId("quant-readout-strip").textContent()) ?? "";
    expect(readoutText).toMatch(/90,\d{3}/);

    await page.mouse.move(2, 2);
    await page.waitForTimeout(80);
    await expect(page.getByTestId("quant-readout-strip")).toContainText("Move pointer");

    // 1-bucket pan inside loaded range -> 0 new requests (S3-G4)
    const beforeTinyPan = queries.length;
    await page.mouse.move(canvasBox.x + canvasBox.width * 0.5, canvasBox.y + 80);
    await page.mouse.down();
    await page.mouse.move(canvasBox.x + canvasBox.width * 0.5 + 8, canvasBox.y + 80, { steps: 3 });
    await page.mouse.up();
    await page.waitForTimeout(400);
    expect(queries.length - beforeTinyPan).toBe(0);

    // 20 rapid wheel zoom-in steps with pointer resting on candle -> <= 2 answered requests and 0 errors (S3-G4)
    const beforeWheel = queries.length;
    await page.mouse.move(canvasBox.x + canvasBox.width * 0.5, canvasBox.y + 60);
    for (let i = 0; i < 20; i += 1) {
      await page.mouse.wheel(0, -120);
    }
    await page.waitForTimeout(500);
    const wheelQueries = queries.length - beforeWheel;
    expect(wheelQueries).toBeGreaterThanOrEqual(1);
    expect(wheelQueries).toBeLessThanOrEqual(2);
    await expect(page.locator('[data-testid="quant-stack-canvas"] canvas').first()).toBeVisible();

    // R2-1 / R3-1: after a zoom, adding a series from the picker MUST send a query containing its series_id
    await page.getByTestId("workbench-toggle-picker").click();
    await expect(page.getByTestId("picker-add-line-extra:series:1d:val")).toBeVisible();
    const addSeriesPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/catalog/query") &&
        res.request().method() === "POST" &&
        JSON.stringify(res.request().postDataJSON()).includes("extra:series:1d:val"),
    );
    await page.getByTestId("picker-add-line-extra:series:1d:val").click();
    expect((await addSeriesPromise).status()).toBe(200);
    await page.getByTestId("workbench-toggle-picker").click();

    // R2-1: after a zoom, setting "As known on" MUST send a fresh query with as_of_ms
    const asOfPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/api/catalog/query") &&
        res.request().method() === "POST" &&
        (res.request().postDataJSON() as { as_of_ms?: number | null }).as_of_ms !== null,
    );
    await page.getByTestId("workbench-asof-input").fill("2026-03-01T00:00");
    const asOfRes = await asOfPromise;
    expect(asOfRes.status()).toBe(200);

    // R2-2 / R3-1: pressing 180d and then zooming narrows the URL window below half of 180d and stays narrowed
    await page.getByTestId("wb-range-180d").click();
    await page.waitForTimeout(400);
    await page.mouse.move(canvasBox.x + canvasBox.width * 0.5, canvasBox.y + 60);
    for (let i = 0; i < 15; i += 1) {
      await page.mouse.wheel(0, -120);
    }
    await page.waitForTimeout(500);
    const spanAfterZoom = () => {
      const u = new URL(page.url());
      return Number(u.searchParams.get("to")) - Number(u.searchParams.get("from"));
    };
    const half180d = 90 * DAY_MS;
    expect(spanAfterZoom()).toBeLessThan(half180d);
    await page.waitForTimeout(500);
    expect(spanAfterZoom()).toBeLessThan(half180d);

    expect(pageErrors).toEqual([]);
  });

  test("S3-G9 perf probe: 6 panes x 3,200 points draw latency, readout p95, and 0 React re-renders", async ({ page }) => {
    const pageErrors: string[] = [];
    page.on("pageerror", (e) => pageErrors.push(e.message));

    let responseServedAt = 0;
    await page.route("**/api/catalog/series*", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          generated_at: "2026-12-31T00:00:00Z",
          series: [
            {
              series_id: "extra:series:1d:val",
              domain: "regime",
              display_name: "Extra Added Series",
              unit: "USD",
              cadence: "1d",
              native_step_ms: DAY_MS,
              default_scale: "linear",
              vintage_class: "immutable_snapshot",
              causal_availability_rule: "as_of_knowledge_ts",
              first_event_ms: BASE_MS,
              last_event_ms: BASE_MS + 120 * DAY_MS,
              dataset_id: "extra",
              freshness: { state: "current", reasons: [], as_of: "2026-12-30T00:00:00Z", reason: "ok", source: "lake" },
              source_kind: "lake",
              ohlc_group: null,
            },
          ],
          next_cursor: null,
          missing: [],
          problems: {},
        }),
      });
    });
    await page.route("**/api/catalog/query", async (route) => {
      const body = route.request().postDataJSON() as { from_ms: number; to_ms: number };
      responseServedAt = Date.now();
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(makeSixPaneFixture(body.from_ms, body.to_ms, 3200)),
      });
    });

    await page.setViewportSize({ width: 1600, height: 960 });
    await page.goto(`/workbench?panes=${encodeSixPanes()}&from=${BASE_MS}&to=${BASE_MS + 120 * DAY_MS}`);
    await expect(page.locator('[data-testid="quant-stack-canvas"] canvas').first()).toBeVisible();
    await page.evaluate(() => new Promise<void>((r) => requestAnimationFrame(() => r())));
    const firstDrawMs = Date.now() - responseServedAt;
    // Target <= 150ms locally; 1500ms CI guard catches any 10x regression on shared runners (R2-3)
    expect(firstDrawMs).toBeLessThanOrEqual(1500);

    // Wait past the 250ms range-change debounce so initial mount settles before sweeping pointer
    await page.waitForTimeout(400);

    const stack = page.getByTestId("quant-synced-stack");
    const rendersBefore = Number(await stack.getAttribute("data-render-count"));
    const canvasBox = (await page.getByTestId("quant-stack-canvas").boundingBox())!;

    // Measure pointermove -> readout DOM mutation strictly inside the page (S3-G9, R7)
    await page.evaluate(() => {
      const container = document.querySelector('[data-testid="quant-stack-canvas"]');
      const readout = document.querySelector('[data-testid="quant-readout-strip"]');
      if (!container || !readout) {
        throw new Error("Missing quant-stack-canvas or quant-readout-strip");
      }
      let moveTs: number | null = null;
      let resolveNext: ((dt: number) => void) | null = null;
      const onPointerMove = () => {
        moveTs = performance.now();
      };
      container.addEventListener("pointermove", onPointerMove, { capture: true });
      const observer = new MutationObserver(() => {
        if (moveTs !== null && resolveNext !== null) {
          const dt = performance.now() - moveTs;
          moveTs = null;
          const fn = resolveNext;
          resolveNext = null;
          fn(dt);
        }
      });
      observer.observe(readout, { characterData: true, subtree: true, childList: true });
      (window as unknown as Record<string, unknown>).__s3g9Probe = {
        arm: () =>
          new Promise<number>((resolve, reject) => {
            const timer = window.setTimeout(() => {
              resolveNext = null;
              reject(new Error("Timed out waiting for quant-readout-strip mutation after pointermove"));
            }, 5000);
            resolveNext = (dt: number) => {
              window.clearTimeout(timer);
              resolve(dt);
            };
          }),
        stop: () => {
          observer.disconnect();
          container.removeEventListener("pointermove", onPointerMove, { capture: true });
        },
      };
    });

    const latencies: number[] = [];
    const totalMoves = 60;
    try {
      for (let i = 0; i < totalMoves; i += 1) {
        const dtPromise = page.evaluate(() => {
          const probe = (window as unknown as { __s3g9Probe: { arm: () => Promise<number> } }).__s3g9Probe;
          return probe.arm();
        });
        await page.mouse.move(
          canvasBox.x + canvasBox.width * (0.12 + (i / (totalMoves - 1)) * 0.76),
          canvasBox.y + 60,
        );
        latencies.push(await dtPromise);
      }
    } finally {
      await page.evaluate(() => {
        const probe = (window as unknown as { __s3g9Probe?: { stop: () => void } }).__s3g9Probe;
        probe?.stop();
      });
    }

    latencies.sort((a, b) => a - b);
    const p50 = latencies[29];
    const p95 = latencies[56]; // 57th of 60 sorted (95th percentile)
    const maxLat = latencies[latencies.length - 1];
    console.log(
      `S3-G9 metrics: firstDrawMs=${firstDrawMs} p50=${p50.toFixed(2)}ms p95=${p95.toFixed(2)}ms max=${maxLat.toFixed(2)}ms (n=${latencies.length})`,
    );
    test.info().annotations.push(
      { type: "s3-g9-first-draw-ms", description: String(firstDrawMs) },
      { type: "s3-g9-pointer-p50-ms", description: p50.toFixed(2) },
      { type: "s3-g9-pointer-p95-ms", description: p95.toFixed(2) },
    );
    // In-page pointermove -> readout ceiling: <= 3x measured CI p95 (35.00 ms on 0b377135), never above 160 ms
    expect(p95).toBeLessThanOrEqual(105);

    const rendersAfter = Number(await stack.getAttribute("data-render-count"));
    expect(rendersAfter).toBe(rendersBefore);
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
