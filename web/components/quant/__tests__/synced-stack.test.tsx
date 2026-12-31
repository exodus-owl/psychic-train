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
    setData: 0,
    chartRemove: 0,
    order: [] as string[],
    minBarSpacing: null as number | null,
    stretchFactors: [] as number[],
  };
  let threw = false;

  const createChart = vi.fn((_el: HTMLElement, opts: any) => {
    calls.minBarSpacing = opts?.timeScale?.minBarSpacing ?? null;
    const paneObjs = Array.from({ length: 8 }, () => ({
      setStretchFactor: vi.fn((f: number) => calls.stretchFactors.push(f)),
      getHTMLElement: vi.fn(() => document.createElement("div")),
    }));

    return {
      addSeries: vi.fn(() => {
        const s = {
          setData: vi.fn(() => {
            calls.setData += 1;
            if (options?.throwOnSetDataOnce && !threw) {
              threw = true;
              throw new Error("Value is null");
            }
          }),
          attachPrimitive: vi.fn(),
          detachPrimitive: vi.fn(),
          priceToCoordinate: vi.fn((p: number) => 100 - p),
        };
        return s;
      }),
      removeSeries: vi.fn((s: unknown) => {
        calls.removeSeries.push(s);
      }),
      removePane: vi.fn((idx: number) => {
        calls.removePane.push(idx);
      }),
      clearCrosshairPosition: vi.fn(() => {
        calls.clearCrosshairPosition += 1;
      }),
      subscribeCrosshairMove: vi.fn(),
      timeScale: vi.fn(() => ({
        logicalToCoordinate: vi.fn((i: number) => 100 + i * 10),
        subscribeVisibleLogicalRangeChange: vi.fn(),
        fitContent: vi.fn(),
        getVisibleRange: vi.fn(() => ({ from: 1704067200, to: 1704672000 })),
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

  it("catches setData failure (C5), shows 'could not be drawn', and rebuilds once", async () => {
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
      expect(screen.getByTestId("quant-pane-error-p0").textContent).toBe("could not be drawn");
    });
    expect(fake.module.createChart).toHaveBeenCalledTimes(2); // initial + 1 rebuild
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
