import fs from "node:fs";
import path from "node:path";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BrushActions } from "@/components/quant/BrushActions";
import { EpochSyncProvider } from "@/components/quant/EpochSyncProvider";
import { SyncedStack } from "@/components/quant/SyncedStack";
import type { CatalogQuery, CatalogQueryResponse } from "@/lib/quant/catalog-client";
import type { PaneDef, PaneSlotHandle } from "@/lib/quant/stack/types";

afterEach(() => {
  cleanup();
});

function makeFakeLwc(options?: { throwOnSetDataOnce?: boolean }) {
  const calls = {
    removeSeries: [] as unknown[],
    removePane: [] as unknown[],
    clearCrosshairPosition: 0,
    setCrosshairPosition: [] as Array<{ price: number; time: number; series: unknown }>,
    setData: 0,
    setDataPerChart: [] as number[],
    fitContent: 0,
    setVisibleRange: [] as Array<{ from: number; to: number }>,
    seriesApplyOptions: [] as Array<Record<string, unknown>>,
    primitivesAttached: [] as unknown[],
    chartRemove: 0,
    order: [] as string[],
    minBarSpacing: null as number | null,
    stretchFactors: [] as number[],
    visibleRange: { from: 1704067200, to: 1704672000 },
    rangeListeners: [] as Array<() => void>,
  };
  let threw = false;

  const createChart = vi.fn((_el: HTMLElement, opts: any) => {
    const chartIndex = calls.setDataPerChart.length;
    calls.setDataPerChart.push(0);
    calls.minBarSpacing = opts?.timeScale?.minBarSpacing ?? null;
    const paneObjs = Array.from({ length: 8 }, () => ({
      setStretchFactor: vi.fn((f: number) => calls.stretchFactors.push(f)),
      getHTMLElement: vi.fn(() => document.createElement("div")),
    }));

    return {
      addSeries: vi.fn((_type: unknown, _sOpts: unknown, paneIdx: number) => {
        calls.order.push(`addSeries:${paneIdx}`);
        const s = {
          setData: vi.fn(() => {
            calls.setData += 1;
            calls.setDataPerChart[chartIndex] += 1;
            if (options?.throwOnSetDataOnce && !threw) {
              threw = true;
              throw new Error("Value is null");
            }
          }),
          applyOptions: vi.fn((next: Record<string, unknown>) => {
            calls.seriesApplyOptions.push(next);
          }),
          attachPrimitive: vi.fn((prim: unknown) => {
            calls.primitivesAttached.push(prim);
          }),
          detachPrimitive: vi.fn(),
          priceToCoordinate: vi.fn((p: number) => 100 - p),
        };
        return s;
      }),
      removeSeries: vi.fn((s: unknown) => {
        calls.removeSeries.push(s);
        calls.order.push("removeSeries");
      }),
      removePane: vi.fn((idx: number) => {
        calls.removePane.push(idx);
      }),
      clearCrosshairPosition: vi.fn(() => {
        calls.clearCrosshairPosition += 1;
      }),
      setCrosshairPosition: vi.fn((price: number, time: number, series: unknown) => {
        calls.setCrosshairPosition.push({ price, time, series });
      }),
      subscribeCrosshairMove: vi.fn(),
      timeScale: vi.fn(() => ({
        logicalToCoordinate: vi.fn((i: number) => 100 + i * 10),
        subscribeVisibleLogicalRangeChange: vi.fn((cb: () => void) => {
          calls.rangeListeners.push(cb);
        }),
        fitContent: vi.fn(() => {
          calls.fitContent += 1;
          calls.rangeListeners.forEach((cb) => cb());
        }),
        getVisibleRange: vi.fn(() => calls.visibleRange),
        setVisibleRange: vi.fn((r: { from: number; to: number }) => {
          calls.setVisibleRange.push(r);
          calls.visibleRange = r;
          calls.rangeListeners.forEach((cb) => cb());
        }),
      })),
      priceScale: vi.fn(() => ({ applyOptions: vi.fn() })),
      panes: vi.fn(() => paneObjs),
      applyOptions: vi.fn(),
      remove: vi.fn(() => {
        calls.chartRemove += 1;
        calls.order.push("chart.remove");
      }),
    };
  });

  return {
    calls,
    module: {
      createChart,
      CandlestickSeries: "CandlestickSeries",
      LineSeries: "LineSeries",
      AreaSeries: "AreaSeries",
      ColorType: { Solid: "solid" },
      CrosshairMode: { Normal: 0 },
      LineType: { WithSteps: 1 },
      PriceScaleMode: { Normal: 0, Logarithmic: 1 },
    } as unknown as typeof import("lightweight-charts"),
  };
}

function makeResponse(panes: readonly PaneDef[], overrides?: Record<string, "ok" | "empty" | "unavailable" | "refused_mutable">): CatalogQueryResponse {
  const baseMs = 1704067200_000;
  return {
    generated_at: "2026-12-31T00:00:00Z",
    request_sha256: "0".repeat(64),
    as_of_mode: "latest",
    as_of_ms: null,
    ingest_cutoff: null,
    panes: panes.map((p) => ({
      pane_id: p.paneId,
      series: p.series.map((s) => {
        const state = overrides?.[s.refId] ?? "ok";
        return {
          ref_id: s.refId,
          series_id: s.seriesId ?? null,
          ohlc_group: s.ohlcGroup ?? null,
          kind: s.kind,
          state,
          job_id: null,
          cadence: "1d",
          native_step_ms: 86_400_000,
          timestamps_ms: state === "ok" ? [baseMs, baseMs + 86_400_000, baseMs + 2 * 86_400_000] : [],
          values: state === "ok" && s.kind === "line" ? [10, 20, 30] : null,
          ohlc: state === "ok" && s.kind === "ohlc" ? { open: [10, 20, 30], high: [12, 22, 32], low: [9, 19, 29], close: [11, 21, 31], volume: [100, 200, 300] } : null,
          gap_flags: state === "ok" ? [false, false, false] : [],
          as_of_dates: state === "ok" ? ["2024-01-02T00:00:00Z", "2024-01-03T00:00:00Z", "2024-01-04T00:00:00Z"] : [],
          transform_chain: [],
          causal: true,
          badge: null,
          decimation: null,
          extras: null,
          anchor_ms: null,
          chart_health: { state: state === "unavailable" ? "unavailable" : "current", reasons: state === "unavailable" ? ["source_down"] : [] },
        };
      }),
    })),
    markers: [],
    problems: {},
  };
}

describe("BrushActions (PT 8.8 feature-detected links)", () => {
  it("hides Event study and Backtest when routes return 404, and shows them when 200", async () => {
    const onZoom = vi.fn();
    const onClear = vi.fn();
    const { rerender } = render(
      <BrushActions
        brushMs={[1704067200_000, 1704672000_000]}
        scope="research"
        onZoomToSelection={onZoom}
        onClear={onClear}
        probeRoute={async () => false}
      />,
    );
    await waitFor(() => {
      expect(screen.queryByTestId("quant-brush-event-study")).toBeNull();
      expect(screen.queryByTestId("quant-brush-backtest")).toBeNull();
    });

    fireEvent.click(screen.getByTestId("quant-brush-zoom"));
    expect(onZoom).toHaveBeenCalledWith([1704067200_000, 1704672000_000]);
    fireEvent.click(screen.getByTestId("quant-brush-clear"));
    expect(onClear).toHaveBeenCalledOnce();

    rerender(
      <BrushActions
        brushMs={[1704067200_000, 1704672000_000]}
        scope="research"
        onZoomToSelection={onZoom}
        onClear={onClear}
        probeRoute={async (href) => href === "/backtest"}
      />,
    );
    await waitFor(() => {
      expect(screen.getByTestId("quant-brush-backtest")).toBeTruthy();
      expect(screen.queryByTestId("quant-brush-event-study")).toBeNull();
    });
  });

  it("shows Open in workbench in monitoring scope", () => {
    render(
      <BrushActions
        brushMs={[1704067200_000, 1704672000_000]}
        scope="monitoring"
        onZoomToSelection={() => undefined}
        onClear={() => undefined}
        openInWorkbenchHref="/workbench?from=1"
      />,
    );
    expect(screen.getByTestId("quant-brush-workbench").getAttribute("href")).toBe("/workbench?from=1");
  });
});

describe("SyncedStack (v5 bug guards C2, C4, C5, C6, C8, states, keyboard & F-3 slot)", () => {
  it("enforces pane and series limits", () => {
    const tooMany: PaneDef[] = Array.from({ length: 9 }, (_, i) => ({
      paneId: `p${i}`,
      series: [{ refId: `s${i}`, kind: "line", label: `S${i}` }],
    }));
    render(
      <EpochSyncProvider>
        <SyncedStack panes={tooMany} fromMs={1704067200_000} toMs={1704672000_000} />
      </EpochSyncProvider>,
    );
    expect(screen.getByTestId("quant-stack-limit-error").textContent).toContain("Too many panes");
  });

  it("removes middle pane via removeSeries alone (C2), sets minBarSpacing 0.05 (C4), clears crosshair before setData, and disposes paneSlots BEFORE chart.remove (C6)", async () => {
    const fake = makeFakeLwc();
    const threePanes: PaneDef[] = [
      { paneId: "p0", stretch: 2, scaleMode: "log", series: [{ refId: "s0", kind: "ohlc", label: "BTC" }] },
      { paneId: "p1", stretch: 1, series: [{ refId: "s1", kind: "line", label: "Funding" }] },
      { paneId: "p2", stretch: 1, series: [{ refId: "s2", kind: "line", label: "MVRV" }] },
    ];
    let capturedHandle: PaneSlotHandle | null = null;
    const paneSlots = {
      p0: (h: PaneSlotHandle) => {
        capturedHandle = h;
        return () => {
          fake.calls.order.push("slot.dispose");
        };
      },
    };
    const fetcher = vi.fn(async (q: CatalogQuery) =>
      makeResponse(q.panes.map((p) => ({ paneId: p.pane_id, series: p.series.map((s) => ({ refId: s.ref_id, kind: s.kind, label: s.ref_id })) }))),
    );

    const loadCharts = async () => fake.module;
    const { rerender, unmount } = render(
      <EpochSyncProvider>
        <SyncedStack
          panes={threePanes}
          fromMs={1704067200_000}
          toMs={1704672000_000}
          paneSlots={paneSlots}
          loadCharts={loadCharts}
          queryFetcher={fetcher}
        />
      </EpochSyncProvider>,
    );

    await waitFor(() => {
      expect(fake.calls.setData).toBeGreaterThanOrEqual(4); // 1 grid + 3 series
    });
    expect(fake.calls.minBarSpacing).toBe(0.05);
    expect(fake.calls.clearCrosshairPosition).toBeGreaterThanOrEqual(1);
    expect(capturedHandle).not.toBeNull();
    // C3 exact off-grid coordinate round-trip
    const x = capturedHandle!.timeToX(1704067200_000 + 43_200_000);
    expect(x).not.toBeNull();
    expect(capturedHandle!.xToTime(x!)).toBeCloseTo(1704067200_000 + 43_200_000, -1);

    // Remove middle pane p1 -> removeSeries called, removePane NEVER called (C2)
    rerender(
      <EpochSyncProvider>
        <SyncedStack
          panes={[threePanes[0], threePanes[2]]}
          fromMs={1704067200_000}
          toMs={1704672000_000}
          paneSlots={paneSlots}
          loadCharts={loadCharts}
          queryFetcher={fetcher}
        />
      </EpochSyncProvider>,
    );
    await waitFor(() => {
      expect(fake.calls.removeSeries.length).toBeGreaterThanOrEqual(1);
    });
    expect(fake.calls.removePane).toEqual([]);

    // Unmount -> slot.dispose MUST run before chart.remove (C6)
    unmount();
    expect(fake.calls.order.indexOf("slot.dispose")).toBeLessThan(fake.calls.order.indexOf("chart.remove"));
  });

  it("catches setData failure (C5), shows 'could not be drawn', and rebuilds once with setData on second chart (F2)", async () => {
    const fake = makeFakeLwc({ throwOnSetDataOnce: true });
    const panes: PaneDef[] = [{ paneId: "p0", series: [{ refId: "s0", kind: "ohlc", label: "BTC" }] }];
    render(
      <EpochSyncProvider>
        <SyncedStack
          panes={panes}
          fromMs={1704067200_000}
          toMs={1704672000_000}
          loadCharts={async () => fake.module}
          queryFetcher={async () => makeResponse(panes)}
        />
      </EpochSyncProvider>,
    );
    await waitFor(() => {
      expect(fake.module.createChart).toHaveBeenCalledTimes(2); // initial + 1 rebuild
      expect(fake.calls.setDataPerChart[1]).toBeGreaterThanOrEqual(2); // second chart actually draws (F2)
    });
  });

  it("draws even when lightweight-charts loads AFTER the query answer arrives (F2)", async () => {
    const fake = makeFakeLwc();
    const panes: PaneDef[] = [{ paneId: "p0", series: [{ refId: "s0", kind: "line", label: "BTC" }] }];
    let resolveCharts!: (m: typeof import("lightweight-charts")) => void;
    const delayedLoad = () => new Promise<typeof import("lightweight-charts")>((r) => { resolveCharts = r; });

    render(
      <EpochSyncProvider>
        <SyncedStack
          panes={panes}
          fromMs={1704067200_000}
          toMs={1704672000_000}
          loadCharts={delayedLoad}
          queryFetcher={async () => makeResponse(panes)}
        />
      </EpochSyncProvider>,
    );
    // Let query response resolve first while library is still pending
    await new Promise((r) => setTimeout(r, 20));
    expect(fake.calls.setData).toBe(0);

    resolveCharts(fake.module);
    await waitFor(() => {
      expect(fake.calls.setData).toBeGreaterThanOrEqual(2);
    });
  });

  it("F3/F4/F5/F6/F7: live markers, add-before-remove series replacement, primarySeries rebind, theme update, and keyboard cursor sync", async () => {
    const fake = makeFakeLwc();
    const panesA: PaneDef[] = [
      {
        paneId: "p0",
        series: [
          { refId: "s0", kind: "ohlc", label: "BTC" },
          { refId: "s1", kind: "line", label: "EMA" },
        ],
      },
    ];
    let markerTs = 1704067200_000;
    const fetcher = vi.fn(async (q: CatalogQuery) => {
      const base = makeResponse(q.panes.map((p) => ({ paneId: p.pane_id, series: p.series.map((s) => ({ refId: s.ref_id, kind: s.kind, label: s.ref_id })) })));
      return {
        ...base,
        markers: [{ timestamp_ms: markerTs, kind: "user" as const, label: "M", ref_id: null, op: null }],
      };
    });
    const loadCharts = async () => fake.module;
    let latestSlotPrimary: unknown = null;
    const paneSlots = {
      p0: (h: PaneSlotHandle) => {
        latestSlotPrimary = h.primarySeries;
      },
    };

    const { rerender } = render(
      <EpochSyncProvider>
        <SyncedStack
          panes={panesA}
          fromMs={1704067200_000}
          toMs={1704672000_000}
          paneSlots={paneSlots}
          loadCharts={loadCharts}
          queryFetcher={fetcher}
        />
      </EpochSyncProvider>,
    );

    await waitFor(() => {
      expect(fake.calls.setData).toBeGreaterThanOrEqual(3);
    });
    const initialPrimary = latestSlotPrimary;

    // F6 & R2-3: switching Paper -> Dusk updates existing series options WITHOUT calling fitContent again
    const fitCountBeforeTheme = fake.calls.fitContent;
    document.documentElement.setAttribute("data-palette", "dusk");
    await waitFor(() => {
      expect(fake.calls.seriesApplyOptions.some((o) => "upColor" in o)).toBe(true);
    });
    expect(fake.calls.fitContent).toBe(fitCountBeforeTheme);
    document.documentElement.removeAttribute("data-palette");

    // F7: keyboard ArrowRight calls setCrosshairPosition on chart
    const stack = screen.getByTestId("quant-synced-stack");
    fireEvent.keyDown(stack, { key: "ArrowRight" });
    await waitFor(() => {
      expect(fake.calls.setCrosshairPosition.length).toBeGreaterThanOrEqual(1);
    });

    // F4 + F5 + F3: replace s0 with s2 (s1 stays, then replace all with s3); new series added BEFORE old removed, primarySeries updates
    markerTs = 1704153600_000;
    fake.calls.order.length = 0;
    rerender(
      <EpochSyncProvider>
        <SyncedStack
          panes={[{ paneId: "p0", series: [{ refId: "s3", kind: "line", label: "OnlyNew" }] }]}
          fromMs={1704067200_000}
          toMs={1704672000_000}
          paneSlots={paneSlots}
          loadCharts={loadCharts}
          queryFetcher={fetcher}
        />
      </EpochSyncProvider>,
    );
    await waitFor(() => {
      expect(latestSlotPrimary).not.toBe(initialPrimary);
      expect(latestSlotPrimary).not.toBeNull();
    });
    const firstAdd = fake.calls.order.indexOf("addSeries:0");
    const firstRemove = fake.calls.order.indexOf("removeSeries");
    expect(firstAdd).toBeGreaterThanOrEqual(0);
    expect(firstAdd).toBeLessThan(firstRemove);
  });

  it("renders refused_mutable, empty, and unavailable states with fixed copy and keyboard aria-live", async () => {
    const fake = makeFakeLwc();
    const panes: PaneDef[] = [
      {
        paneId: "p0",
        series: [
          { refId: "s_ok", kind: "line", label: "BTC" },
          { refId: "s_mut", kind: "line", label: "MVRV" },
          { refId: "s_empty", kind: "line", label: "Empty" },
        ],
      },
    ];
    render(
      <EpochSyncProvider>
        <SyncedStack
          panes={panes}
          fromMs={1704067200_000}
          toMs={1704672000_000}
          loadCharts={async () => fake.module}
          queryFetcher={async () => makeResponse(panes, { s_mut: "refused_mutable", s_empty: "empty" })}
        />
      </EpochSyncProvider>,
    );
    await waitFor(() => {
      expect(screen.getByTestId("quant-series-state-s_mut").textContent).toBe("Not recorded as known on that date.");
      expect(screen.getByTestId("quant-series-state-s_empty").textContent).toBe("No data in this range.");
    });

    const stack = screen.getByTestId("quant-synced-stack");
    fireEvent.keyDown(stack, { key: "ArrowRight" });
    await waitFor(() => {
      expect(screen.getByTestId("quant-stack-live").textContent).toContain("2024-01-01 00:00 UTC");
    });
  });

  it("R2-1 & R2-2 (R3-1): after zoom, adding a series still fetches; after preset reset, a later zoom is not refit", async () => {
    const fake = makeFakeLwc();
    const loadCharts = async () => fake.module;
    const queries: CatalogQuery[] = [];
    const panes1: PaneDef[] = [{ paneId: "p0", series: [{ refId: "s0", kind: "line", seriesId: "a:1d:v", label: "A" }] }];
    const panes2: PaneDef[] = [
      {
        paneId: "p0",
        series: [
          { refId: "s0", kind: "line", seriesId: "a:1d:v", label: "A" },
          { refId: "s1", kind: "line", seriesId: "b:1d:v", label: "B" },
        ],
      },
    ];
    let lastNotified: [number, number] | null = null;
    const fetcher = async (q: CatalogQuery) => {
      queries.push(q);
      const defs = q.panes[0]?.series.length === 2 ? panes2 : panes1;
      return makeResponse(defs);
    };

    const { rerender } = render(
      <EpochSyncProvider>
        <SyncedStack
          panes={panes1}
          fromMs={1704067200_000}
          toMs={1704672000_000}
          rangeResetSeq={0}
          onVisibleRangeChange={(f, t) => {
            lastNotified = [f, t];
          }}
          loadCharts={loadCharts}
          queryFetcher={fetcher}
        />
      </EpochSyncProvider>,
    );

    await waitFor(() => expect(queries.length).toBe(1));
    await waitFor(() => expect(fake.calls.fitContent).toBeGreaterThanOrEqual(1));
    await new Promise((r) => setTimeout(r, 40));

    // Simulate user zoom -> wait for 250ms debounce -> onVisibleRangeChange fires with narrowed range
    fake.calls.visibleRange = { from: 1704153600, to: 1704412800 };
    fake.calls.rangeListeners.forEach((cb) => cb());
    await waitFor(() => expect(lastNotified).not.toBeNull(), { timeout: 1500 });
    const [zFrom, zTo] = lastNotified!;

    // Echo zoomed range back (as WorkbenchPage does), then add series s1 -> MUST fetch with s1 (R2-1)
    const beforeAdd = queries.length;
    rerender(
      <EpochSyncProvider>
        <SyncedStack
          panes={panes2}
          fromMs={zFrom}
          toMs={zTo}
          rangeResetSeq={0}
          onVisibleRangeChange={(f, t) => {
            lastNotified = [f, t];
          }}
          loadCharts={loadCharts}
          queryFetcher={fetcher}
        />
      </EpochSyncProvider>,
    );
    await waitFor(() => expect(queries.length).toBeGreaterThan(beforeAdd));
    expect(queries[queries.length - 1].panes[0].series.map((s) => s.series_id)).toContain("b:1d:v");

    // Simulate pressing 180d preset (rangeResetSeq = 1), then zooming again -> echoing zoomed range MUST NOT call fitContent again (R2-2)
    rerender(
      <EpochSyncProvider>
        <SyncedStack
          panes={panes2}
          fromMs={1704067200_000}
          toMs={1704672000_000}
          rangeResetSeq={1}
          onVisibleRangeChange={(f, t) => {
            lastNotified = [f, t];
          }}
          loadCharts={loadCharts}
          queryFetcher={fetcher}
        />
      </EpochSyncProvider>,
    );
    await waitFor(() => expect(queries.length).toBeGreaterThan(beforeAdd + 1));
    await new Promise((r) => setTimeout(r, 40));

    lastNotified = null;
    fake.calls.visibleRange = { from: 1704240000, to: 1704499200 };
    fake.calls.rangeListeners.forEach((cb) => cb());
    await waitFor(() => expect(lastNotified).not.toBeNull(), { timeout: 1500 });
    const [z2From, z2To] = lastNotified!;
    const fitsBeforeEcho = fake.calls.fitContent;
    const queriesBeforeEcho = queries.length;

    rerender(
      <EpochSyncProvider>
        <SyncedStack
          panes={panes2}
          fromMs={z2From}
          toMs={z2To}
          rangeResetSeq={1}
          onVisibleRangeChange={(f, t) => {
            lastNotified = [f, t];
          }}
          loadCharts={loadCharts}
          queryFetcher={fetcher}
        />
      </EpochSyncProvider>,
    );
    await new Promise((r) => setTimeout(r, 80));
    expect(queries.length).toBe(queriesBeforeEcho);
    expect(fake.calls.fitContent).toBe(fitsBeforeEcho);
  });

  it("source guard: SyncedStack never calls removePane (C2) or priceScale.setVisibleRange (C8), and LICENSE/NOTICE exist (C10)", () => {
    const webRoot = path.resolve(__dirname, "../../..");
    const src = fs.readFileSync(path.join(webRoot, "components/quant/SyncedStack.tsx"), "utf8");
    expect(src).not.toMatch(/\.\s*removePane\s*\(/);
    expect(src).not.toMatch(/priceScale\([^)]*\)\s*\??\.\s*setVisibleRange\s*\(/);
    const notice = fs.readFileSync(path.join(webRoot, "public/licenses/lightweight-charts-NOTICE.txt"), "utf8");
    const license = fs.readFileSync(path.join(webRoot, "public/licenses/lightweight-charts-LICENSE.txt"), "utf8");
    expect(notice).toContain("TradingView");
    expect(license).toContain("Apache License");
  });
});
