"use client";

/**
 * Synchronized N-pane Lightweight Charts v5 stack (Step 3 PR 3).
 *
 * Implements:
 * - Dynamic `import("lightweight-charts")` inside `useEffect` (code-split off routes without a stack, S3-G8).
 * - Single invisible regular-grid series (C9), `minBarSpacing: 0.05` (C4), `attributionLogo: true`, live Paper/Dusk theme.
 * - Bug guards: never calls `removePane` (C2, removes via `removeSeries` alone), runs `paneSlots` disposers
 *   before `chart.remove()` (C6), clears crosshair before every `setData()` (#2232), wraps `setData()` in
 *   `try/catch` with single rebuild + `"could not be drawn"` fallback (C5), never calls `priceScale.setVisibleRange` (C8).
 * - Zero-React-render rAF crosshair readout (`ReadoutStrip`), keyboard stepping with `aria-live="polite"`,
 *   Shift+drag brush selection (`BrushActions`), markers & lone-point primitives, and F-3 `paneSlots` handle.
 */

import React, { Component, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChartStatus } from "@/components/chart/ChartStatus";
import { BrushActions } from "@/components/quant/BrushActions";
import { useEpochSync } from "@/components/quant/EpochSyncProvider";
import { ReadoutStrip, useReadout, type ReadoutSlot } from "@/components/quant/ReadoutStrip";
import { resolveChartTheme, subscribeChartTheme, type ChartTheme } from "@/lib/chart-theme";
import {
  CatalogClientError,
  createQueryCoordinator,
  mapCatalogErrorMessage,
  type QueryCoordinator,
  type CatalogMarker,
  type CatalogQuery,
  type CatalogQueryResponse,
  type CatalogScope,
  type SeriesAnswer,
} from "@/lib/quant/catalog-client";
import { getBrush, type EpochSource } from "@/lib/quant/epoch-sync";
import { createGridCoordinateMapper } from "@/lib/quant/stack/grid";
import { partitionMarkers } from "@/lib/quant/stack/markers";
import { formatReadoutEntry, formatUtcTimestamp } from "@/lib/quant/stack/readout";
import { buildCatalogQuery, shouldRefetch, type LoadedCoverage } from "@/lib/quant/stack/request";
import { buildStackPlotData, type LonePoint, type PreparedSeries, type StackPlotData } from "@/lib/quant/stack/response";
import type { DrawingLayerSlot, PaneDef, PaneSlotHandle, ScaleMode } from "@/lib/quant/stack/types";
import type { ChartHealth } from "@/lib/types/screener";

export const MAX_PANES = 8;
export const MAX_SERIES_PER_PANE = 6;
export const MAX_TOTAL_SERIES = 24;
export const MIN_PANE_HEIGHT_PX = 30;
const RANGE_DEBOUNCE_MS = 250;
const MIN_EPOCH_MS = Date.UTC(2009, 0, 1);
let nextStackSeq = 0;

export const SERIES_STATE_TEXT: Readonly<Record<string, string>> = {
  empty: "No data in this range.",
  unavailable: "Data currently unavailable.",
  refused_mutable: "Not recorded as known on that date.",
  queued: "Calculation in progress.",
  failed: "Calculation could not be completed.",
};

export interface SyncedStackProps {
  /** Pane definitions; memoize with `useMemo` so parent re-renders do not trigger redundant catalog queries. */
  panes: readonly PaneDef[];
  fromMs: number;
  toMs: number;
  scope?: CatalogScope;
  asOfMs?: number | null;
  height?: number;
  paneSlots?: Readonly<Record<string, DrawingLayerSlot>>;
  openInWorkbenchHref?: string;
  /** Optional callback fired after 250ms debounce when user zooms/pans or clicks Zoom to selection. */
  onVisibleRangeChange?: (fromMs: number, toMs: number) => void;
  /** Increment to force re-fitting to `[fromMs, toMs]` (e.g. preset range button after a zoom). */
  rangeResetSeq?: number;
  /** Optional test seam for injecting a custom lightweight-charts loader. */
  loadCharts?: () => Promise<typeof import("lightweight-charts")>;
  /** Optional test seam for injecting catalog query fetcher. */
  queryFetcher?: (q: CatalogQuery, signal: AbortSignal) => Promise<CatalogQueryResponse>;
  /** Optional test seam for route probing in BrushActions. */
  probeRoute?: (href: string) => Promise<boolean>;
}

interface PaneRuntime {
  paneId: string;
  seriesHandles: Map<string, unknown>;
  primarySeries: unknown;
  primitives: Array<{ series: unknown; primitive: unknown }>;
  slotDisposer: (() => void) | null;
  viewListeners: Set<() => void>;
}

interface ErrorBoundaryState {
  hasError: boolean;
}

class StackErrorBoundary extends Component<{ children: React.ReactNode }, ErrorBoundaryState> {
  state: ErrorBoundaryState = { hasError: false };
  static getDerivedStateFromError(): ErrorBoundaryState {
    return { hasError: true };
  }
  render() {
    if (this.state.hasError) {
      return (
        <div className="quant-stack__error" data-testid="quant-stack-error" role="alert">
          The chart stack could not be drawn.
        </div>
      );
    }
    return this.props.children;
  }
}

export function validateStackLimits(panes: readonly PaneDef[]): string | null {
  if (panes.length > MAX_PANES) {
    return `Too many panes (${panes.length}); at most ${MAX_PANES} panes are supported.`;
  }
  let total = 0;
  for (const pane of panes) {
    if (pane.series.length > MAX_SERIES_PER_PANE) {
      return `Pane "${pane.paneId}" has too many series (${pane.series.length}); at most ${MAX_SERIES_PER_PANE} per pane.`;
    }
    total += pane.series.length;
  }
  if (total > MAX_TOTAL_SERIES) {
    return `Too many series across the stack (${total}); at most ${MAX_TOTAL_SERIES} total.`;
  }
  return null;
}

interface ResponseEnvelope {
  readonly data: CatalogQueryResponse;
  readonly fromMs: number;
  readonly toMs: number;
  readonly fitMode: "fit" | "preserve";
}

/** Runs an imperative chart or disposer call, ignoring errors only from a chart already being torn down. */
function ignoreDisposed(fn: () => void): void {
  try {
    fn();
  } catch {
    // Chart or disposer already torn down.
  }
}

/**
 * Returns true iff `nextOrder` can be reached from `prevOrder` by removing panes and/or appending
 * new panes strictly at the end (no reordering and no insertion before/between existing panes, F4).
 */
function isPureRemovalOrAppend(prevOrder: readonly string[], nextOrder: readonly string[]): boolean {
  if (prevOrder.length === 0) return true;
  const prevIndex = new Map<string, number>();
  prevOrder.forEach((id, idx) => prevIndex.set(id, idx));
  let lastIdx = -1;
  let sawNew = false;
  for (const id of nextOrder) {
    const idx = prevIndex.get(id);
    if (idx === undefined) {
      sawNew = true;
    } else {
      if (sawNew || idx <= lastIdx) return false;
      lastIdx = idx;
    }
  }
  return true;
}

function seriesThemeOptions(kind: "line" | "ohlc", area: boolean | undefined, color: string, theme: ChartTheme): Record<string, unknown> {
  if (kind === "ohlc") {
    return {
      upColor: theme.series[2],
      downColor: theme.series[7],
      borderUpColor: theme.series[2],
      borderDownColor: theme.series[7],
      wickUpColor: theme.series[2],
      wickDownColor: theme.series[7],
    };
  }
  if (area) {
    return { lineColor: color, crosshairMarkerBackgroundColor: color };
  }
  return { color, crosshairMarkerBackgroundColor: color };
}

function makeOverlayPrimitive(
  getLonePoints: () => readonly LonePoint[],
  getMarkers: () => readonly CatalogMarker[],
  getBrushPx: () => readonly [number, number] | null,
  getTimeToX: () => (ms: number) => number | null,
  getSeries: () => { priceToCoordinate: (p: number) => number | null } | null,
  getTheme: () => ChartTheme,
  getSeriesColor: () => string,
) {
  return {
    paneViews() {
      return [
        {
          renderer() {
            return {
              draw(target: { useMediaCoordinateSpace: (fn: (arg: { context: CanvasRenderingContext2D; mediaSize: { width: number; height: number } }) => void) => void }) {
                target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
                  const theme = getTheme();
                  const timeToX = getTimeToX();
                  ctx.save();

                  // Brush shading across the pane
                  const brushPx = getBrushPx();
                  if (brushPx) {
                    const x1 = Math.min(brushPx[0], brushPx[1]);
                    const x2 = Math.max(brushPx[0], brushPx[1]);
                    ctx.fillStyle = theme.palette === "dusk" ? "rgba(109, 179, 242, 0.14)" : "rgba(36, 99, 160, 0.12)";
                    ctx.fillRect(x1, 0, Math.max(1, x2 - x1), mediaSize.height);
                  }

                  // Vertical dashed markers (labels belong in readout, never on canvas)
                  const markers = getMarkers();
                  if (markers.length > 0) {
                    ctx.strokeStyle = theme.marker;
                    ctx.lineWidth = 1;
                    ctx.setLineDash([4, 4]);
                    for (const m of markers) {
                      const x = timeToX(m.timestamp_ms);
                      if (x === null || x < 0 || x > mediaSize.width) continue;
                      ctx.beginPath();
                      ctx.moveTo(x, 0);
                      ctx.lineTo(x, mediaSize.height);
                      ctx.stroke();
                    }
                    ctx.setLineDash([]);
                  }

                  // Lone points (C1): draw dots where a series point has no adjacent connected point
                  const s = getSeries();
                  const lone = getLonePoints();
                  if (s && lone.length > 0) {
                    ctx.fillStyle = getSeriesColor();
                    for (const pt of lone) {
                      const x = timeToX(pt.time * 1000);
                      const y = s.priceToCoordinate(pt.value);
                      if (x === null || y === null) continue;
                      ctx.beginPath();
                      ctx.arc(x, y, 3, 0, Math.PI * 2);
                      ctx.fill();
                    }
                  }

                  ctx.restore();
                });
              },
            };
          },
        },
      ];
    },
  };
}

function defaultLoadCharts(): Promise<typeof import("lightweight-charts")> {
  return import("lightweight-charts");
}

function SyncedStackInner({
  panes,
  fromMs,
  toMs,
  scope = "monitoring",
  asOfMs = null,
  height,
  paneSlots,
  openInWorkbenchHref,
  onVisibleRangeChange,
  rangeResetSeq = 0,
  loadCharts = defaultLoadCharts,
  queryFetcher,
  probeRoute,
}: SyncedStackProps) {
  const bus = useEpochSync();
  const readout = useReadout();
  const renderCountRef = useRef(0);
  renderCountRef.current += 1;
  const onVisibleRangeChangeRef = useRef(onVisibleRangeChange);
  onVisibleRangeChangeRef.current = onVisibleRangeChange;
  const lastBusRangeRef = useRef<readonly [number, number] | null>(null);
  const lastZoomRangeRef = useRef<readonly [number, number] | null>(null);
  const prevQueryDepsRef = useRef<{
    dataQueryKey: string;
    scope: CatalogScope;
    asOfMs: number | null;
    rangeResetSeq: number;
  } | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartContainerRef = useRef<HTMLDivElement | null>(null);
  const [theme, setTheme] = useState<ChartTheme>(() => resolveChartTheme());
  const themeRef = useRef<ChartTheme>(theme);
  themeRef.current = theme;
  const coordinatorRef = useRef<QueryCoordinator | null>(null);
  if (coordinatorRef.current === null) {
    const fetchImpl: typeof fetch | undefined = queryFetcher
      ? async (_input, init) => {
          const parsed = JSON.parse(String(init?.body ?? "{}")) as CatalogQuery;
          const data = await queryFetcher(parsed, init?.signal as AbortSignal);
          return { ok: true, status: 200, json: async () => data } as unknown as Response;
        }
      : undefined;
    coordinatorRef.current = createQueryCoordinator({ fetchImpl });
  }

  const [responseState, setResponseState] = useState<ResponseEnvelope | null>(null);
  const response = responseState?.data ?? null;
  const [chartReady, setChartReady] = useState(0);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [paneDrawErrors, setPaneDrawErrors] = useState<Readonly<Record<string, string>>>({});
  const [liveAnnouncement, setLiveAnnouncement] = useState<string>("");
  const [brushMs, setBrushMs] = useState<readonly [number, number] | null>(() => (bus ? getBrush(bus.get()) : null));
  const [rebuildCount, setRebuildCount] = useState(0);

  const responseRef = useRef<CatalogQueryResponse | null>(null);
  const plotRef = useRef<StackPlotData | null>(null);
  const loadedRef = useRef<LoadedCoverage | null>(null);
  const brushRef = useRef<readonly [number, number] | null>(brushMs);
  const panesRef = useRef(panes);
  panesRef.current = panes;
  const paneSlotsRef = useRef(paneSlots);
  paneSlotsRef.current = paneSlots;
  const loadChartsRef = useRef(loadCharts);
  loadChartsRef.current = loadCharts;
  const suppressRangeChangeRef = useRef(false);
  const suppressTokenRef = useRef(0);
  const hasFittedRef = useRef(false);
  const fittedEnvelopeRef = useRef<ResponseEnvelope | null>(null);
  const stackSourceRef = useRef<EpochSource | null>(null);
  if (stackSourceRef.current === null) {
    stackSourceRef.current = `island:stack-${++nextStackSeq}`;
  }
  const toMsRef = useRef(toMs);
  toMsRef.current = toMs;
  const lastPaneOrderRef = useRef<string[]>([]);
  const markersByPaneRef = useRef<Record<string, readonly CatalogMarker[]>>({});
  const lonePointsByPaneRef = useRef<Record<string, readonly LonePoint[]>>({});
  const primaryColorByPaneRef = useRef<Record<string, string>>({});

  const limitError = useMemo(() => validateStackLimits(panes), [panes]);
  const effectiveHeight = Math.max(
    height ?? Math.max(360, panes.length * 160),
    Math.max(1, panes.length) * MIN_PANE_HEIGHT_PX,
  );
  const effectiveHeightRef = useRef(effectiveHeight);
  effectiveHeightRef.current = effectiveHeight;
  const gridPaneIdRef = useRef<string | null>(null);

  const seriesColorMap = useMemo(() => {
    const colors: Record<string, string> = {};
    const palette = theme.series;
    let idx = 0;
    for (const p of panes) {
      for (const s of p.series) {
        colors[s.refId] = s.color ?? palette[idx % palette.length];
        idx += 1;
      }
    }
    return colors;
  }, [panes, theme]);
  const seriesColorMapRef = useRef(seriesColorMap);
  seriesColorMapRef.current = seriesColorMap;

  const readoutSlots = useMemo<ReadoutSlot[]>(() => {
    const slots: ReadoutSlot[] = [{ key: "time", label: null }];
    for (const p of panes) {
      for (const s of p.series) {
        slots.push({ key: s.refId, label: s.label });
      }
    }
    return slots;
  }, [panes]);

  const writeReadoutAt = useCallback(
    (cursorMs: number | null, announceKeyboard = false) => {
      const resp = responseRef.current;
      if (cursorMs === null || !resp) {
        readout.write({ time: "Move pointer or press Left/Right" }, false);
        return;
      }
      const generatedMs = Date.parse(resp.generated_at);
      const refMs = resp.as_of_ms ?? (Number.isFinite(generatedMs) ? generatedMs : toMs);
      const values: Record<string, string> = { time: formatUtcTimestamp(cursorMs) };
      const byRef = new Map<string, SeriesAnswer>();
      for (const p of resp.panes) {
        for (const s of p.series) byRef.set(s.ref_id, s);
      }
      const parts: string[] = [values.time];
      for (const p of panesRef.current) {
        for (const sDef of p.series) {
          const ans = byRef.get(sDef.refId);
          if (!ans) {
            values[sDef.refId] = "No data";
            continue;
          }
          if (ans.state !== "ok") {
            values[sDef.refId] = SERIES_STATE_TEXT[ans.state] ?? "Unavailable";
            continue;
          }
          const vals = ans.kind === "ohlc" ? (ans.ohlc?.close ?? []) : (ans.values ?? []);
          const entry = formatReadoutEntry({
            timestampsMs: ans.timestamps_ms,
            values: vals,
            asOfDates: ans.as_of_dates,
            unit: sDef.unit,
            nativeStepMs: ans.native_step_ms,
            cadence: ans.cadence,
            cursorMs,
            referenceMs: refMs,
          });
          const suffix = [entry.asOfText, entry.staleText, entry.note].filter(Boolean).join(" · ");
          values[sDef.refId] = suffix ? `${entry.valueText} (${suffix})` : entry.valueText;
          parts.push(`${sDef.label} ${values[sDef.refId]}`);
        }
      }
      readout.write(values, true);
      if (announceKeyboard) {
        setLiveAnnouncement(parts.join(", "));
      }
    },
    [readout, toMs],
  );

  // Sync brushMs and cursorMs from bus (including keyboard / external stack cursor into chart, F7)
  useEffect(() => {
    if (!bus) return;
    return bus.subscribe((state, source) => {
      const nextBrush = getBrush(state);
      const prevBrush = brushRef.current;
      const brushChanged =
        (nextBrush === null) !== (prevBrush === null) ||
        (nextBrush !== null && prevBrush !== null && (nextBrush[0] !== prevBrush[0] || nextBrush[1] !== prevBrush[1]));
      if (brushChanged) {
        brushRef.current = nextBrush;
        setBrushMs(nextBrush);
      }
      writeReadoutAt(state.cursorMs, false);

      // R1-6: honour rangeMs set on the bus (e.g. BrushActions "Zoom to selection")
      if (state.rangeMs && source !== stackSourceRef.current) {
        const prev = lastBusRangeRef.current;
        if (!prev || prev[0] !== state.rangeMs[0] || prev[1] !== state.rangeMs[1]) {
          lastBusRangeRef.current = state.rangeMs;
          lastZoomRangeRef.current = state.rangeMs;
          onVisibleRangeChangeRef.current?.(state.rangeMs[0], state.rangeMs[1]);
          void runQuery(state.rangeMs[0], state.rangeMs[1], "fit");
        }
      }

      const chart = chartRef.current;
      if (chart && source !== stackSourceRef.current) {
        if (state.cursorMs === null) {
          ignoreDisposed(() => chart.clearCrosshairPosition?.());
        } else {
          const firstPane = panesRef.current[0];
          const primarySeries = firstPane ? runtimesRef.current.get(firstPane.paneId)?.primarySeries : null;
          if (primarySeries && typeof chart.setCrosshairPosition === "function") {
            let price = 0;
            const resp = responseRef.current;
            const ans = resp?.panes.find((p) => p.pane_id === firstPane.paneId)?.series[0];
            if (ans && ans.state === "ok" && ans.timestamps_ms.length > 0) {
              const vals = ans.kind === "ohlc" ? (ans.ohlc?.close ?? []) : (ans.values ?? []);
              for (let i = ans.timestamps_ms.length - 1; i >= 0; i--) {
                if (ans.timestamps_ms[i] <= state.cursorMs && typeof vals[i] === "number" && Number.isFinite(vals[i])) {
                  price = vals[i] as number;
                  break;
                }
              }
            }
            const timeSec = Math.floor(state.cursorMs / 1000);
            ignoreDisposed(() => chart.setCrosshairPosition(price, timeSec, primarySeries));
          }
        }
      }
    });
  }, [bus, writeReadoutAt]);

  // Fetch data from /api/catalog/query
  const runQuery = useCallback(
    async (reqFromMs: number, reqToMs: number, fitMode: "fit" | "preserve" = "fit") => {
      if (limitError || panesRef.current.length === 0) return;
      const width = chartContainerRef.current?.clientWidth || 1200;
      const query = buildCatalogQuery({
        fromMs: reqFromMs,
        toMs: reqToMs,
        viewportPx: width,
        scope,
        asOfMs,
        panes: panesRef.current,
      });
      let data: CatalogQueryResponse | null = null;
      try {
        data = await coordinatorRef.current!.run(query);
      } catch (err) {
        const msg = err instanceof CatalogClientError ? err.userMessage : mapCatalogErrorMessage(null);
        setFetchError(msg);
        return;
      }
      if (!data) return; // aborted or superseded
      setFetchError(null);
      responseRef.current = data;

      let loadedFrom = reqFromMs;
      let loadedTo = reqToMs;
      let hasDecimated = false;
      for (const p of data.panes) {
        for (const s of p.series) {
          if (s.decimation && s.decimation.method !== "none") {
            hasDecimated = true;
            if (typeof s.decimation.loaded_from_ms === "number") loadedFrom = Math.min(loadedFrom, s.decimation.loaded_from_ms);
            if (typeof s.decimation.loaded_to_ms === "number") loadedTo = Math.max(loadedTo, s.decimation.loaded_to_ms);
          }
        }
      }
      loadedRef.current = { loadedFromMs: loadedFrom, loadedToMs: loadedTo, hasDecimatedSeries: hasDecimated };
      setResponseState({ data, fromMs: reqFromMs, toMs: reqToMs, fitMode });
    },
    [asOfMs, limitError, scope],
  );

  // Only refetch when actual data-query fields change (not stretch, scaleMode, or pane order, R1-6).
  const dataQueryKey = useMemo(() => {
    const sortedPanes = [...panes]
      .map((p) => ({
        paneId: p.paneId,
        series: p.series.map((s) => ({
          refId: s.refId,
          kind: s.kind,
          seriesId: s.kind === "line" ? (s.seriesId ?? null) : null,
          ohlcGroup: s.kind === "ohlc" ? (s.ohlcGroup ?? null) : null,
          availability: s.availability ?? "observed",
          transforms: s.transforms ?? [],
          decimation: s.decimation ?? "auto",
        })),
      }))
      .sort((a, b) => a.paneId.localeCompare(b.paneId));
    return JSON.stringify(sortedPanes);
  }, [panes]);

  useEffect(() => {
    const prev = prevQueryDepsRef.current;
    const onlyRangeChanged =
      prev !== null &&
      prev.dataQueryKey === dataQueryKey &&
      prev.scope === scope &&
      prev.asOfMs === asOfMs &&
      prev.rangeResetSeq === rangeResetSeq;
    prevQueryDepsRef.current = { dataQueryKey, scope, asOfMs, rangeResetSeq };

    // R2-1 & R2-2: only skip when NOTHING but fromMs/toMs changed AND it matches our own pan/zoom echo.
    const own = lastZoomRangeRef.current;
    if (onlyRangeChanged && own && own[0] === fromMs && own[1] === toMs && responseRef.current) {
      return;
    }
    lastZoomRangeRef.current = null;
    void runQuery(fromMs, toMs, "fit");
  }, [fromMs, toMs, dataQueryKey, scope, asOfMs, rangeResetSeq, runQuery]);

  // Abort pending query on unmount
  useEffect(() => {
    return () => {
      coordinatorRef.current?.cancel();
    };
  }, []);

  // Chart instance lifecycle & rendering
  const chartRef = useRef<any>(null);
  const lwcRef = useRef<typeof import("lightweight-charts") | null>(null);
  const gridSeriesRef = useRef<any>(null);
  const runtimesRef = useRef<Map<string, PaneRuntime>>(new Map());
  const mapperRef = useRef<{ timeToX: (ms: number) => number | null; xToTime: (px: number) => number | null }>({
    timeToX: () => null,
    xToTime: () => null,
  });
  const rebuildAttemptedRef = useRef(false);

  const notifyAllViewListeners = useCallback(() => {
    for (const rt of runtimesRef.current.values()) {
      for (const cb of rt.viewListeners) cb();
    }
  }, []);

  const disposeAllPaneSlots = useCallback(() => {
    for (const rt of runtimesRef.current.values()) {
      if (rt.slotDisposer) {
        const fn = rt.slotDisposer;
        rt.slotDisposer = null;
        ignoreDisposed(fn);
      }
    }
  }, []);

  // Mount Lightweight Charts dynamically inside useEffect (S3-G8)
  useEffect(() => {
    if (limitError || !chartContainerRef.current) return;
    let alive = true;
    let rafId = 0;
    let debounceTimer: ReturnType<typeof setTimeout> | null = null;
    let unsubTheme: (() => void) | null = null;
    let removePointerLeave: (() => void) | null = null;
    let resizeObserver: ResizeObserver | null = null;

    const hostEl = chartContainerRef.current;

    void loadChartsRef.current().then((LWC) => {
      if (!alive || !hostEl) return;
      lwcRef.current = LWC;
      const theme = resolveChartTheme();
      themeRef.current = theme;

      const chart = LWC.createChart(hostEl, {
        width: hostEl.clientWidth || 1200,
        height: effectiveHeightRef.current,
        layout: {
          background: { type: LWC.ColorType.Solid, color: theme.bg },
          textColor: theme.ink2,
          attributionLogo: true,
        },
        grid: {
          vertLines: { color: theme.grid },
          horzLines: { color: theme.grid },
        },
        crosshair: {
          mode: LWC.CrosshairMode.Normal,
          vertLine: { color: theme.crosshair },
          horzLine: { color: theme.crosshair },
        },
        timeScale: {
          borderColor: theme.axis,
          minBarSpacing: 0.05, // C4: fit all 5,760 slots cleanly
          timeVisible: true,
        },
        rightPriceScale: {
          borderColor: theme.axis,
        },
      });
      chartRef.current = chart;
      hasFittedRef.current = false;
      fittedEnvelopeRef.current = null;
      lastPaneOrderRef.current = [];
      setChartReady((n) => n + 1);

      // Crosshair -> rAF-throttled bus update (R2-2: only real pointer events with sourceEvent, never programmatic echoes)
      let pendingCursor: number | null | undefined = undefined;
      chart.subscribeCrosshairMove((param: any) => {
        if (!param?.sourceEvent) return;
        const ms = typeof param?.time === "number" ? param.time * 1000 : null;
        pendingCursor = ms;
        if (!rafId) {
          rafId = requestAnimationFrame(() => {
            rafId = 0;
            if (pendingCursor !== undefined) {
              bus?.set({ cursorMs: pendingCursor }, stackSourceRef.current ?? "pointer");
              pendingCursor = undefined;
            }
          });
        }
      });

      // Pointer leaving the host container always clears the cursor (even if LWC omits sourceEvent on mouseleave).
      const onHostPointerLeave = () => {
        pendingCursor = null;
        if (!rafId) {
          rafId = requestAnimationFrame(() => {
            rafId = 0;
            if (pendingCursor !== undefined) {
              bus?.set({ cursorMs: pendingCursor }, stackSourceRef.current ?? "pointer");
              pendingCursor = undefined;
            }
          });
        }
      };
      hostEl.addEventListener("pointerleave", onHostPointerLeave);
      hostEl.addEventListener("mouseleave", onHostPointerLeave);
      removePointerLeave = () => {
        hostEl.removeEventListener("pointerleave", onHostPointerLeave);
        hostEl.removeEventListener("mouseleave", onHostPointerLeave);
      };

      // Visible range change -> 250ms debounced conditional refetch using logical range -> time (R2-1)
      chart.timeScale().subscribeVisibleLogicalRangeChange(() => {
        notifyAllViewListeners();
        if (suppressRangeChangeRef.current) return;
        if (debounceTimer) clearTimeout(debounceTimer);
        debounceTimer = setTimeout(() => {
          if (suppressRangeChangeRef.current) return;
          const loaded = loadedRef.current;
          const currentPlot = plotRef.current;
          if (!loaded || !currentPlot) return;
          let visFromMs: number | null = null;
          let visToMs: number | null = null;
          const lr = chart.timeScale().getVisibleLogicalRange?.();
          if (lr && typeof lr.from === "number" && typeof lr.to === "number" && currentPlot.gridTimesSec.length > 0 && currentPlot.gridStepSec > 0) {
            const firstSec = currentPlot.gridTimesSec[0];
            visFromMs = Math.round((firstSec + lr.from * currentPlot.gridStepSec) * 1000);
            visToMs = Math.round((firstSec + lr.to * currentPlot.gridStepSec) * 1000);
          } else {
            const range = chart.timeScale().getVisibleRange?.();
            if (range && typeof range.from === "number" && typeof range.to === "number") {
              visFromMs = range.from * 1000;
              visToMs = range.to * 1000;
            }
          }
          if (visFromMs === null || visToMs === null) return;
          // Compare against the asked/loaded end, not the wall clock, so right-side whitespace never creeps forward.
          const maxEpochMs = Math.max(loaded.loadedToMs, toMsRef.current);
          const clampedFrom = Math.max(MIN_EPOCH_MS, Math.min(maxEpochMs - 60_000, visFromMs));
          const clampedTo = Math.max(clampedFrom + 60_000, Math.min(maxEpochMs, visToMs));
          const vis = { fromMs: clampedFrom, toMs: clampedTo };
          lastZoomRangeRef.current = [vis.fromMs, vis.toMs];
          onVisibleRangeChangeRef.current?.(vis.fromMs, vis.toMs);
          const gridStepMs = currentPlot.gridStepSec > 0 ? currentPlot.gridStepSec * 1000 : 0;
          if (shouldRefetch(vis, { ...loaded, gridStepMs })) {
            void runQuery(vis.fromMs, vis.toMs, "preserve");
          }
        }, RANGE_DEBOUNCE_MS);
      });

      // Live Paper/Dusk theme updates (paper AND ink/series/candles, F6)
      unsubTheme = subscribeChartTheme((next) => {
        themeRef.current = next;
        setTheme(next);
        ignoreDisposed(() => {
          chart.applyOptions({
            layout: { background: { type: LWC.ColorType.Solid, color: next.bg }, textColor: next.ink2 },
            grid: { vertLines: { color: next.grid }, horzLines: { color: next.grid } },
            crosshair: { vertLine: { color: next.crosshair }, horzLine: { color: next.crosshair } },
            timeScale: { borderColor: next.axis },
            rightPriceScale: { borderColor: next.axis },
          });
          let idx = 0;
          for (const p of panesRef.current) {
            const rt = runtimesRef.current.get(p.paneId);
            for (const sDef of p.series) {
              const color = sDef.color ?? next.series[idx % next.series.length];
              if (sDef === p.series[0]) primaryColorByPaneRef.current[p.paneId] = color;
              const h = rt?.seriesHandles.get(sDef.refId) as any;
              h?.applyOptions?.(seriesThemeOptions(sDef.kind, sDef.area, color, next));
              idx += 1;
            }
          }
        });
      });

      if (typeof ResizeObserver !== "undefined") {
        resizeObserver = new ResizeObserver((entries) => {
          const w = entries[0]?.contentRect.width;
          if (w && w > 0 && chartRef.current) {
            ignoreDisposed(() => {
              chartRef.current.applyOptions({ width: Math.floor(w) });
              notifyAllViewListeners();
            });
          }
        });
        resizeObserver.observe(hostEl);
      }
    });

    return () => {
      alive = false;
      if (rafId) cancelAnimationFrame(rafId);
      if (debounceTimer) clearTimeout(debounceTimer);
      unsubTheme?.();
      removePointerLeave?.();
      resizeObserver?.disconnect();
      // C6: MUST run every paneSlots disposer BEFORE chart.remove()
      disposeAllPaneSlots();
      runtimesRef.current.clear();
      gridSeriesRef.current = null;
      gridPaneIdRef.current = null;
      lastPaneOrderRef.current = [];
      if (chartRef.current) {
        const c = chartRef.current;
        chartRef.current = null;
        ignoreDisposed(() => c.remove());
      }
    };
  }, [bus, disposeAllPaneSlots, limitError, notifyAllViewListeners, rebuildCount, runQuery]);

  // Update chart height in-place when pane count or height prop changes (avoids teardown)
  useEffect(() => {
    if (chartRef.current) {
      ignoreDisposed(() => {
        chartRef.current.applyOptions({ height: effectiveHeight });
        notifyAllViewListeners();
      });
    }
  }, [effectiveHeight, notifyAllViewListeners]);

  // Apply response data, panes, scales, markers, and F-3 paneSlots to chart
  useEffect(() => {
    const chart = chartRef.current;
    const LWC = lwcRef.current;
    if (!chart || !LWC || !responseState) return;

    const { data: resp, fromMs: drawFromMs, toMs: drawToMs, fitMode } = responseState;

    // F4: if panes were reordered or a new pane was inserted before/between existing panes,
    // rebuild the chart cleanly so series land in the exact requested pane order.
    const nextPaneOrder = panes.map((p) => p.paneId);
    if (!isPureRemovalOrAppend(lastPaneOrderRef.current, nextPaneOrder)) {
      lastPaneOrderRef.current = [];
      setRebuildCount((c) => c + 1);
      return;
    }

    // Capture current visible time window via logical range BEFORE mutating grid/data (R2-1)
    let prevTimeRangeMs: readonly [number, number] | null = null;
    if (fitMode === "preserve") {
      const oldPlot = plotRef.current;
      const lr = chart.timeScale().getVisibleLogicalRange?.();
      if (oldPlot && lr && typeof lr.from === "number" && typeof lr.to === "number" && oldPlot.gridTimesSec.length > 0 && oldPlot.gridStepSec > 0) {
        const oldFirstSec = oldPlot.gridTimesSec[0];
        prevTimeRangeMs = [
          Math.round((oldFirstSec + lr.from * oldPlot.gridStepSec) * 1000),
          Math.round((oldFirstSec + lr.to * oldPlot.gridStepSec) * 1000),
        ];
      } else {
        const vr = chart.timeScale().getVisibleRange?.();
        if (vr && typeof vr.from === "number" && typeof vr.to === "number") {
          prevTimeRangeMs = [vr.from * 1000, vr.to * 1000];
        }
      }
    }

    const activeColors = seriesColorMapRef.current;
    const areaSet = new Set<string>();
    for (const p of panes) {
      for (const s of p.series) {
        if (s.area) areaSet.add(s.refId);
      }
    }
    const width = chartContainerRef.current?.clientWidth || 1200;
    const plot = buildStackPlotData(resp, {
      fromMs: drawFromMs,
      toMs: drawToMs,
      viewportPx: width,
      seriesColors: activeColors,
      areaSeries: areaSet,
    });
    plotRef.current = plot;

    const firstSlotSec = plot.gridTimesSec[0] ?? Math.floor(drawFromMs / 1000);
    mapperRef.current = createGridCoordinateMapper(
      firstSlotSec,
      plot.gridStepSec,
      (logical) => chart.timeScale().logicalToCoordinate(logical),
    );

    // F3: refresh live refs for markers, lonePoints, and primary series colours before drawing
    const markersByPane = partitionMarkers(resp.markers, resp.panes);
    markersByPaneRef.current = markersByPane;
    const nextLoneByPane: Record<string, readonly LonePoint[]> = {};
    for (const pp of plot.panes) {
      const collected: LonePoint[] = [];
      for (const ps of pp.series) {
        if (ps.kind === "line" && ps.lonePoints.length > 0) {
          collected.push(...ps.lonePoints);
        }
      }
      nextLoneByPane[pp.paneId] = collected;
    }
    lonePointsByPaneRef.current = nextLoneByPane;
    for (const p of panes) {
      const firstRef = p.series[0]?.refId;
      primaryColorByPaneRef.current[p.paneId] =
        (firstRef ? activeColors[firstRef] : undefined) ?? themeRef.current.series[0];
    }

    const nextPaneIds = new Set(nextPaneOrder);
    const drawErrors: Record<string, string> = {};

    suppressRangeChangeRef.current = true;
    const mySuppressToken = ++suppressTokenRef.current;
    try {
      // #2232: clear crosshair BEFORE every setData()
      chart.clearCrosshairPosition?.();

      // C2+C9: if the pane currently holding the invisible grid series is being removed,
      // remove the grid series first so that pane collapses completely when its last series goes.
      if (
        gridSeriesRef.current &&
        gridPaneIdRef.current !== null &&
        !nextPaneIds.has(gridPaneIdRef.current)
      ) {
        chart.removeSeries(gridSeriesRef.current);
        gridSeriesRef.current = null;
        gridPaneIdRef.current = null;
      }

      // C2: remove disappeared panes by detaching primitives and calling removeSeries alone (NEVER removePane!)
      for (const [oldPaneId, rt] of Array.from(runtimesRef.current.entries())) {
        if (nextPaneIds.has(oldPaneId)) continue;
        if (rt.slotDisposer) {
          const fn = rt.slotDisposer;
          rt.slotDisposer = null;
          ignoreDisposed(fn);
        }
        for (const { series, primitive } of rt.primitives) {
          (series as any).detachPrimitive?.(primitive);
        }
        for (const s of rt.seriesHandles.values()) {
          chart.removeSeries(s);
        }
        runtimesRef.current.delete(oldPaneId);
      }

      // C9: single invisible grid series on pane 0
      if (!gridSeriesRef.current && panes.length > 0) {
        gridSeriesRef.current = chart.addSeries(
          LWC.LineSeries,
          { visible: false, lastValueVisible: false, priceLineVisible: false },
          0,
        );
        gridPaneIdRef.current = panes[0].paneId;
      }
      gridSeriesRef.current?.setData(plot.gridTimesSec.map((t) => ({ time: t })));

      // Mount / update each pane
      for (let paneIdx = 0; paneIdx < panes.length; paneIdx++) {
        const paneDef = panes[paneIdx];
        const prepPane = plot.panes.find((pp) => pp.paneId === paneDef.paneId);
        let rt = runtimesRef.current.get(paneDef.paneId);
        if (!rt) {
          rt = {
            paneId: paneDef.paneId,
            seriesHandles: new Map(),
            primarySeries: null,
            primitives: [],
            slotDisposer: null,
            viewListeners: new Set(),
          };
          runtimesRef.current.set(paneDef.paneId, rt);
        }

        // F4: add/update new series FIRST before removing old ones so an existing pane never hits 0 series
        for (const sDef of paneDef.series) {
          const prepSeries: PreparedSeries | undefined = prepPane?.series.find((ps) => ps.refId === sDef.refId);
          const color = activeColors[sDef.refId] ?? themeRef.current.series[0];
          const themeOpts = seriesThemeOptions(sDef.kind, sDef.area, color, themeRef.current);
          let handle: any = rt.seriesHandles.get(sDef.refId);
          if (!handle) {
            if (sDef.kind === "ohlc") {
              handle = chart.addSeries(LWC.CandlestickSeries, { priceScaleId: "right", ...themeOpts }, paneIdx);
            } else if (sDef.area) {
              handle = chart.addSeries(
                LWC.AreaSeries,
                { priceScaleId: "right", lineType: LWC.LineType.WithSteps, ...themeOpts },
                paneIdx,
              );
            } else {
              handle = chart.addSeries(
                LWC.LineSeries,
                { priceScaleId: "right", lineWidth: 2, lineType: LWC.LineType.WithSteps, ...themeOpts },
                paneIdx,
              );
            }
            rt.seriesHandles.set(sDef.refId, handle);
          } else {
            handle.applyOptions?.(themeOpts);
          }

          if (prepSeries) {
            try {
              if (prepSeries.kind === "ohlc") {
                handle.setData(prepSeries.bars);
              } else {
                handle.setData(prepSeries.points);
              }
            } catch {
              // C5: setData threw -> mark pane "could not be drawn" and rebuild once
              drawErrors[paneDef.paneId] = "could not be drawn";
              if (!rebuildAttemptedRef.current) {
                rebuildAttemptedRef.current = true;
                setRebuildCount((c) => c + 1);
              }
            }
          }
        }

        // F4 & F5: now remove stale series; detach any primitive attached to a removed series
        const activeRefIds = new Set(paneDef.series.map((s) => s.refId));
        for (const [oldRef, oldHandle] of Array.from(rt.seriesHandles.entries())) {
          if (!activeRefIds.has(oldRef)) {
            rt.primitives = rt.primitives.filter(({ series, primitive }) => {
              if (series === oldHandle) {
                (series as any).detachPrimitive?.(primitive);
                return false;
              }
              return true;
            });
            if (rt.primarySeries === oldHandle) {
              rt.primarySeries = null;
            }
            chart.removeSeries(oldHandle);
            rt.seriesHandles.delete(oldRef);
          }
        }

        // F5: ensure primarySeries points to the pane's current first series and owns the live overlay primitive
        const desiredPrimary = paneDef.series.length > 0 ? (rt.seriesHandles.get(paneDef.series[0].refId) ?? null) : null;
        if (rt.primarySeries !== desiredPrimary) {
          for (const { series, primitive } of rt.primitives) {
            (series as any).detachPrimitive?.(primitive);
          }
          rt.primitives = [];
          rt.primarySeries = desiredPrimary;
          if (desiredPrimary) {
            const paneIdForPrim = paneDef.paneId;
            const prim = makeOverlayPrimitive(
              () => lonePointsByPaneRef.current[paneIdForPrim] ?? [],
              () => markersByPaneRef.current[paneIdForPrim] ?? [],
              () => {
                const b = brushRef.current;
                if (!b) return null;
                const x1 = mapperRef.current.timeToX(b[0]);
                const x2 = mapperRef.current.timeToX(b[1]);
                return x1 !== null && x2 !== null ? [x1, x2] : null;
              },
              () => mapperRef.current.timeToX,
              () => (runtimesRef.current.get(paneIdForPrim)?.primarySeries as any) ?? null,
              () => themeRef.current,
              () => primaryColorByPaneRef.current[paneIdForPrim] ?? themeRef.current.series[0],
            );
            (desiredPrimary as any).attachPrimitive?.(prim);
            rt.primitives.push({ series: desiredPrimary, primitive: prim });
          }
        }

        // Apply scale mode (NEVER calls priceScale.setVisibleRange, C8)
        const scaleMode: ScaleMode = paneDef.scaleMode ?? "linear";
        chart.priceScale("right", paneIdx)?.applyOptions?.({
          mode: scaleMode === "log" ? LWC.PriceScaleMode.Logarithmic : LWC.PriceScaleMode.Normal,
        });
        const lwcPanes = chart.panes?.() ?? [];
        lwcPanes[paneIdx]?.setStretchFactor?.(paneDef.stretch ?? 1);

        // Wire F-3 drawing-layer slot (C6, C7)
        const slotFn = paneSlotsRef.current?.[paneDef.paneId];
        if (rt.slotDisposer) {
          const fn = rt.slotDisposer;
          rt.slotDisposer = null;
          ignoreDisposed(fn);
        }
        if (slotFn) {
          const slotHandle: PaneSlotHandle = {
            paneId: paneDef.paneId,
            paneIndex: paneIdx,
            paneElement: lwcPanes[paneIdx]?.getHTMLElement?.() ?? null,
            chart,
            primarySeries: rt.primarySeries,
            scaleMode,
            timeframe: resp.panes.find((p) => p.pane_id === paneDef.paneId)?.series[0]?.cadence ?? "1d",
            setInteractive: (interactive: boolean) => {
              ignoreDisposed(() => chart.applyOptions?.({ handleScroll: interactive, handleScale: interactive }));
            },
            timeToX: (ms: number) => mapperRef.current.timeToX(ms),
            xToTime: (px: number) => mapperRef.current.xToTime(px),
            onViewChange: (cb: () => void) => {
              rt!.viewListeners.add(cb);
              return () => {
                rt!.viewListeners.delete(cb);
              };
            },
          };
          const cleanup = slotFn(slotHandle);
          if (typeof cleanup === "function") {
            rt.slotDisposer = cleanup;
          }
        }
      }

      lastPaneOrderRef.current = nextPaneOrder;

      // F1 & R2-1 & R2-3: consume "fit" once per responseState; preserve range via setVisibleLogicalRange on new grid.
      if ((fitMode === "fit" && fittedEnvelopeRef.current !== responseState) || !hasFittedRef.current) {
        chart.timeScale().fitContent?.();
        hasFittedRef.current = true;
        fittedEnvelopeRef.current = responseState;
      } else if (prevTimeRangeMs && plot.gridStepSec > 0) {
        const newFromLogical = (prevTimeRangeMs[0] / 1000 - firstSlotSec) / plot.gridStepSec;
        const newToLogical = (prevTimeRangeMs[1] / 1000 - firstSlotSec) / plot.gridStepSec;
        if (typeof chart.timeScale().setVisibleLogicalRange === "function") {
          chart.timeScale().setVisibleLogicalRange({ from: newFromLogical, to: newToLogical });
        } else {
          chart.timeScale().setVisibleRange?.({
            from: Math.floor(prevTimeRangeMs[0] / 1000),
            to: Math.ceil(prevTimeRangeMs[1] / 1000),
          });
        }
      }
      notifyAllViewListeners();
    } catch {
      for (const p of panes) {
        drawErrors[p.paneId] = "could not be drawn";
      }
      if (!rebuildAttemptedRef.current) {
        rebuildAttemptedRef.current = true;
        setRebuildCount((c) => c + 1);
      }
    } finally {
      // LWC v5 fires subscribeVisibleLogicalRangeChange asynchronously on the next animation frame
      // after setData/setVisibleRange/fitContent; hold suppression through that frame (verified in Chromium).
      if (typeof requestAnimationFrame === "function") {
        requestAnimationFrame(() => {
          if (suppressTokenRef.current === mySuppressToken) {
            suppressRangeChangeRef.current = false;
          }
        });
      } else {
        suppressRangeChangeRef.current = false;
      }
    }

    setPaneDrawErrors(drawErrors);
  }, [chartReady, notifyAllViewListeners, panes, responseState]);

  // Shift+drag brush selection on stack container
  const dragStartMsRef = useRef<number | null>(null);
  const handlePointerDown = useCallback(
    (e: React.PointerEvent<HTMLDivElement>) => {
      if (!e.shiftKey || !chartContainerRef.current) return;
      const rect = chartContainerRef.current.getBoundingClientRect();
      const ms = mapperRef.current.xToTime(e.clientX - rect.left);
      if (ms !== null) {
        dragStartMsRef.current = Math.round(ms);
        chartRef.current?.applyOptions?.({ handleScroll: false, handleScale: false });
      }
    },
    [],
  );

  const handlePointerMove = useCallback(
    (e: React.PointerEvent<HTMLDivElement>) => {
      if (dragStartMsRef.current === null || !chartContainerRef.current) return;
      const rect = chartContainerRef.current.getBoundingClientRect();
      const ms = mapperRef.current.xToTime(e.clientX - rect.left);
      if (ms !== null) {
        bus?.set({ brushMs: [dragStartMsRef.current, Math.round(ms)] }, "pointer");
      }
    },
    [bus],
  );

  const finishBrushDrag = useCallback(() => {
    if (dragStartMsRef.current !== null) {
      dragStartMsRef.current = null;
      chartRef.current?.applyOptions?.({ handleScroll: true, handleScale: true });
    }
  }, []);

  // Keyboard navigation (Left/Right one bar of fastest series by native_step_ms, Home/End to range ends, F7)
  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLDivElement>) => {
      const resp = responseRef.current;
      if (!resp) return;
      let fastest: readonly number[] = [];
      let bestStep = Number.POSITIVE_INFINITY;
      for (const p of resp.panes) {
        for (const s of p.series) {
          if (s.state !== "ok" || s.timestamps_ms.length === 0) continue;
          const step = typeof s.native_step_ms === "number" && s.native_step_ms > 0 ? s.native_step_ms : Number.POSITIVE_INFINITY;
          if (step < bestStep || (step === bestStep && s.timestamps_ms.length > fastest.length)) {
            bestStep = step;
            fastest = s.timestamps_ms;
          }
        }
      }
      if (fastest.length === 0) return;

      const cur = bus ? bus.get().cursorMs : null;
      let nextMs: number | null = null;
      if (e.key === "Home") {
        nextMs = fastest[0];
      } else if (e.key === "End") {
        nextMs = fastest[fastest.length - 1];
      } else if (e.key === "ArrowRight") {
        if (cur === null) {
          nextMs = fastest[0];
        } else {
          const next = fastest.find((t) => t > cur);
          nextMs = next !== undefined ? next : fastest[fastest.length - 1];
        }
      } else if (e.key === "ArrowLeft") {
        if (cur === null) {
          nextMs = fastest[fastest.length - 1];
        } else {
          let prev = fastest[0];
          for (let i = fastest.length - 1; i >= 0; i--) {
            if (fastest[i] < cur) {
              prev = fastest[i];
              break;
            }
          }
          nextMs = prev;
        }
      } else {
        return;
      }

      e.preventDefault();
      bus?.set({ cursorMs: nextMs }, "keyboard");
      writeReadoutAt(nextMs, true);
    },
    [bus, writeReadoutAt],
  );

  if (limitError) {
    return (
      <div className="quant-stack__error" data-testid="quant-stack-limit-error" role="alert">
        {limitError}
      </div>
    );
  }

  return (
    <div
      ref={containerRef}
      className="quant-stack"
      data-testid="quant-synced-stack"
      data-render-count={renderCountRef.current}
      role="application"
      tabIndex={0}
      aria-label="Synchronized chart stack"
      aria-describedby="quant-stack-key-hint"
      onKeyDown={handleKeyDown}
    >
      <p id="quant-stack-key-hint" className="sr-only">
        Use Left and Right arrow keys to step across bars, Home and End to jump to the start or end, and Shift plus drag to select a range.
      </p>
      <div className="sr-only" aria-live="polite" data-testid="quant-stack-live">
        {liveAnnouncement}
      </div>

      <ReadoutStrip readout={readout} slots={readoutSlots} testId="quant-readout-strip" />

      <BrushActions
        brushMs={brushMs}
        scope={scope}
        onZoomToSelection={(range) => {
          bus?.set({ rangeMs: [range[0], range[1]], brushMs: null }, "pointer");
          void runQuery(range[0], range[1], "fit");
        }}
        onClear={() => bus?.set({ brushMs: null }, "pointer")}
        openInWorkbenchHref={openInWorkbenchHref}
        probeRoute={probeRoute}
      />

      {fetchError && (
        <div className="quant-stack__error" data-testid="quant-stack-fetch-error" role="alert">
          {fetchError}
        </div>
      )}

      {/* Per-pane health and state notices */}
      <div className="quant-stack__pane-headers" data-testid="quant-stack-pane-headers">
        {panes.map((paneDef) => {
          const ansPane = response?.panes.find((p) => p.pane_id === paneDef.paneId);
          const health: ChartHealth = ansPane
            ? ansPane.series.reduce<ChartHealth>(
                (worst, s) =>
                  (s.chart_health.state === "unavailable" || (s.chart_health.state === "warning" && worst.state === "current"))
                    ? s.chart_health
                    : worst,
                { state: "current", reasons: [] },
              )
            : { state: "current", reasons: [] };
          const drawErr = paneDrawErrors[paneDef.paneId];
          const nonOkStates = (ansPane?.series ?? []).filter((s) => s.state !== "ok");

          return (
            <div key={paneDef.paneId} className="quant-stack__pane-bar" data-testid={`quant-pane-status-${paneDef.paneId}`}>
              <ChartStatus health={health} />
              {drawErr && (
                <span className="quant-stack__pane-notice" data-testid={`quant-pane-error-${paneDef.paneId}`}>
                  {drawErr}
                </span>
              )}
              {nonOkStates.map((s) => (
                <span key={s.ref_id} className="quant-stack__pane-notice" data-testid={`quant-series-state-${s.ref_id}`}>
                  {SERIES_STATE_TEXT[s.state] ?? "Data currently unavailable."}
                </span>
              ))}
            </div>
          );
        })}
      </div>

      <div
        ref={chartContainerRef}
        className="quant-stack__canvas"
        data-testid="quant-stack-canvas"
        style={{ width: "100%", height: `${effectiveHeight}px` }}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={finishBrushDrag}
        onPointerCancel={finishBrushDrag}
      />
    </div>
  );
}

export function SyncedStack(props: SyncedStackProps) {
  return (
    <StackErrorBoundary>
      <SyncedStackInner {...props} />
    </StackErrorBoundary>
  );
}
