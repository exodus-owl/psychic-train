"use client";

/**
 * Main client workspace for `/btc-war-room` (Step F, F-3 PR 5).
 * - Timeline view (default): Price + RSI 14 + Context (one series at a time) inside SyncedStack,
 *   with interactive DrawingLayer, log/linear toggle (`l` key), 1d/1w switch, optional plain lines,
 *   read-only user markers, and NotesDrawer.
 * - Cycles beside each other view: CycleCompareChart.
 * - `<FreshnessStrip />` sits below the chart stack (0 px layout shift).
 */

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { ChartStatus } from "@/components/chart/ChartStatus";
import { SyncedStack } from "@/components/quant/SyncedStack";
import { FreshnessStrip } from "@/components/screener/FreshnessStrip";
import { CycleCompareChart } from "@/components/war-room/CycleCompareChart";
import { DrawingLayer, PHONE_MAX_WIDTH_PX, type DrawingApiClient } from "@/components/war-room/DrawingLayer";
import { NotesDrawer, type NotesApiClient } from "@/components/war-room/NotesDrawer";
import type { Timeframe } from "@/lib/api/observations";
import {
  fetchWarRoomConfig,
  fetchWarRoomCycles,
  fetchWarRoomFlows,
  type ContextSeriesOption,
  type FlowSeriesName,
  type WarRoomConfigResponse,
  type WarRoomFlowsResponse,
} from "@/lib/api/war-room";
import {
  fetchCatalogQuery,
  type CatalogQuery,
  type CatalogQueryResponse,
  type PaneAnswer,
  type SeriesAnswer,
} from "@/lib/quant/catalog-client";
import { isUnfinishedWeekBar } from "@/lib/quant/stack/response";
import type { PaneDef, ScaleMode, SeriesDef } from "@/lib/quant/stack/types";

type WarRoomView = "timeline" | "cycles";
type OverlayKey = "ema20" | "ema50" | "ch20" | "ch60" | "atr22";

const DAY_MS = 86_400_000;
const FLOW_SERIES_PREFIX = "war-room-flow:";
const OHLC_TRANSFORM_OPS = new Set(["channel_mid", "high_close_atr_offset"]);
const DEFAULT_FROM_MS = Date.UTC(2015, 0, 1);

const OVERLAY_OPTIONS: ReadonlyArray<{ key: OverlayKey; label: string; ariaLabel: string }> = [
  { key: "ema20", label: "EMA 20", ariaLabel: "Toggle 20-bar average line" },
  { key: "ema50", label: "EMA 50", ariaLabel: "Toggle 50-bar average line" },
  { key: "ch20", label: "20-bar mid", ariaLabel: "Toggle middle of 20-bar price range" },
  { key: "ch60", label: "60-bar mid", ariaLabel: "Toggle middle of 60-bar price range" },
  { key: "atr22", label: "22-bar high − 3×ATR", ariaLabel: "Toggle 22-bar high close minus 3 times ATR" },
];

export interface WarRoomProps {
  fetchConfig?: typeof fetchWarRoomConfig;
  fetchCycles?: typeof fetchWarRoomCycles;
  fetchFlows?: typeof fetchWarRoomFlows;
  catalogQueryFetcher?: (q: CatalogQuery, signal: AbortSignal) => Promise<CatalogQueryResponse>;
  drawingApi?: Partial<DrawingApiClient>;
  notesApi?: Partial<NotesApiClient>;
  loadCharts?: () => Promise<typeof import("lightweight-charts")>;
}

function isTextInputFocused(target: EventTarget | null): boolean {
  const isField = (el: EventTarget | null) =>
    el instanceof HTMLElement &&
    (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable);
  return isField(target) || (typeof document !== "undefined" && isField(document.activeElement));
}

function useIsPhone(): boolean {
  const [isPhone, setIsPhone] = useState(() => (typeof window !== "undefined" ? window.innerWidth < PHONE_MAX_WIDTH_PX : false));
  useEffect(() => {
    if (typeof window === "undefined") return;
    const sync = () => setIsPhone(window.innerWidth < PHONE_MAX_WIDTH_PX);
    sync();
    window.addEventListener("resize", sync);
    const mq = typeof window.matchMedia === "function" ? window.matchMedia(`(max-width: ${PHONE_MAX_WIDTH_PX - 0.02}px)`) : null;
    mq?.addEventListener?.("change", sync);
    return () => {
      window.removeEventListener("resize", sync);
      mq?.removeEventListener?.("change", sync);
    };
  }, []);
  return isPhone;
}

function flowSeriesToken(series: FlowSeriesName, windowDays: number): string {
  return `${FLOW_SERIES_PREFIX}${series}:${windowDays}`;
}

function parseFlowSeriesToken(seriesId: string | null | undefined): { series: FlowSeriesName; windowDays: number } | null {
  if (!seriesId || !seriesId.startsWith(FLOW_SERIES_PREFIX)) return null;
  const parts = seriesId.slice(FLOW_SERIES_PREFIX.length).split(":");
  const series = parts[0] as FlowSeriesName;
  const windowDays = Number.parseInt(parts[1] ?? "", 10);
  if ((series !== "etf_flows" && series !== "treasury_bills") || !Number.isFinite(windowDays)) return null;
  return { series, windowDays };
}

function flowResponseToSeriesAnswer(res: WarRoomFlowsResponse, refId: string, fromMs: number, toMs: number): SeriesAnswer {
  const inRange = res.points.filter((p) => p.timestamp_ms >= fromMs && p.timestamp_ms <= toMs);
  return {
    ref_id: refId,
    series_id: res.series_id,
    ohlc_group: null,
    kind: "line",
    cadence: "1d",
    native_step_ms: DAY_MS,
    state: !res.available ? "unavailable" : inRange.length === 0 ? "empty" : "ok",
    job_id: null,
    timestamps_ms: inRange.map((p) => p.timestamp_ms),
    values: inRange.map((p) => p.sum_value),
    ohlc: null,
    gap_flags: inRange.map((p) => p.gap || p.sum_value === null),
    as_of_dates: inRange.map((p) => p.date),
    transform_chain: [],
    causal: true,
    badge: res.badge,
    decimation: null,
    extras: null,
    anchor_ms: null,
    chart_health: res.chart_health,
  };
}

/** Rewrite OHLC-input line indicators (channel_mid, high_close_atr_offset) to valid catalog OHLC requests. */
export function rewriteCatalogQueryForOhlcIndicators(query: CatalogQuery): CatalogQuery {
  return {
    ...query,
    panes: query.panes.map((pane) => ({
      ...pane,
      series: pane.series.map((s) => {
        const firstOp = s.transforms?.[0]?.op;
        if (s.kind === "line" && s.series_id && firstOp && OHLC_TRANSFORM_OPS.has(firstOp)) {
          return {
            ...s,
            kind: "ohlc" as const,
            ohlc_group: s.series_id.replace(/:close$/, ""),
            series_id: null,
          };
        }
        return s;
      }),
    })),
  };
}

export function WarRoom({
  fetchConfig = fetchWarRoomConfig,
  fetchCycles = fetchWarRoomCycles,
  fetchFlows = fetchWarRoomFlows,
  catalogQueryFetcher,
  drawingApi,
  notesApi,
  loadCharts,
}: WarRoomProps) {
  const isPhone = useIsPhone();
  const [view, setView] = useState<WarRoomView>("timeline");
  const [config, setConfig] = useState<WarRoomConfigResponse | null>(null);
  const [configError, setConfigError] = useState<string | null>(null);
  const [timeframe, setTimeframe] = useState<Timeframe>("1d");
  const [priceScale, setPriceScale] = useState<ScaleMode>("log");
  const [overlays, setOverlays] = useState<Readonly<Record<OverlayKey, boolean>>>({
    ema20: false,
    ema50: false,
    ch20: false,
    ch60: false,
    atr22: false,
  });
  const [selectedContextId, setSelectedContextId] = useState<string>("");
  const [mvrvShareMode, setMvrvShareMode] = useState<boolean>(false);
  const [phoneShowContext, setPhoneShowContext] = useState<boolean>(false);
  const [notesOpen, setNotesOpen] = useState<boolean>(false);
  const [markersOpen, setMarkersOpen] = useState<boolean>(false);
  const [activeStudy, setActiveStudy] = useState<string>("bullrun-2022-2025");
  const [unfinishedWeek, setUnfinishedWeek] = useState<boolean>(false);
  const [liveFlowMeta, setLiveFlowMeta] = useState<WarRoomFlowsResponse | null>(null);
  const [flowError, setFlowError] = useState<string | null>(null);
  const [drawingsDirty, setDrawingsDirty] = useState<boolean>(false);
  const [notesDirty, setNotesDirty] = useState<boolean>(false);

  const [fromMs, setFromMs] = useState<number>(DEFAULT_FROM_MS);
  const [toMs, setToMs] = useState<number>(() => Math.floor(Date.now() / DAY_MS) * DAY_MS + DAY_MS);
  const [rangeResetSeq, setRangeResetSeq] = useState<number>(0);

  const fetchFlowsRef = useRef(fetchFlows);
  fetchFlowsRef.current = fetchFlows;
  const catalogFetcherRef = useRef(catalogQueryFetcher);
  catalogFetcherRef.current = catalogQueryFetcher;
  const timeframeRef = useRef(timeframe);
  timeframeRef.current = timeframe;
  const viewRef = useRef(view);
  viewRef.current = view;

  useEffect(() => {
    const ctrl = new AbortController();
    void fetchConfig({ signal: ctrl.signal })
      .then((res) => {
        if (ctrl.signal.aborted) return;
        setConfig(res);
        setConfigError(null);
        const startDate = res.price_source.display_from_date ?? res.price_source.first_date;
        if (startDate) {
          const parsed = Date.parse(`${startDate}T00:00:00Z`);
          if (Number.isFinite(parsed)) {
            setFromMs(parsed);
            setRangeResetSeq((n) => n + 1);
          }
        }
        const firstAvailable = res.context_series.find((c) => c.available) ?? res.context_series[0];
        if (firstAvailable) setSelectedContextId((prev) => prev || firstAvailable.id);
      })
      .catch((err) => {
        if (ctrl.signal.aborted) return;
        setConfigError(err instanceof Error ? err.message : "Could not load BTC War Room settings.");
      });
    return () => ctrl.abort();
  }, [fetchConfig]);

  // Keyboard shortcut `l` toggles log / linear price scale (D10).
  useEffect(() => {
    if (typeof window === "undefined") return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (viewRef.current !== "timeline" || e.metaKey || e.ctrlKey || e.altKey || isTextInputFocused(e.target)) return;
      if (e.key === "l" || e.key === "L") {
        e.preventDefault();
        setPriceScale((s) => (s === "log" ? "linear" : "log"));
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  // Browser leave confirmation only while something on the page is unsaved or still saving.
  const hasUnsavedWork = drawingsDirty || notesDirty;
  useEffect(() => {
    if (!hasUnsavedWork || typeof window === "undefined") return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [hasUnsavedWork]);

  const priceSource = config?.price_source ?? null;
  const weeklySupported = Boolean(priceSource?.ohlc_group_1w);
  const effectiveTimeframe: Timeframe = timeframe === "1w" && weeklySupported ? "1w" : "1d";
  const activeOhlcGroup =
    effectiveTimeframe === "1w" ? (priceSource?.ohlc_group_1w ?? null) : (priceSource?.ohlc_group_1d ?? null);

  const selectedContext: ContextSeriesOption | null = useMemo(() => {
    if (!config || config.context_series.length === 0) return null;
    return config.context_series.find((c) => c.id === selectedContextId) ?? config.context_series[0];
  }, [config, selectedContextId]);

  const showContextPane = !isPhone || phoneShowContext;
  const contextHasPlot = Boolean(
    showContextPane &&
      selectedContext &&
      selectedContext.available &&
      selectedContext.data_source !== "unavailable",
  );

  // Clear stale flow metadata whenever the user switches away from a flow series.
  useEffect(() => {
    if (selectedContext?.data_source !== "war_room_flows") {
      setLiveFlowMeta(null);
      setFlowError(null);
    }
  }, [selectedContext]);

  const paneDefs = useMemo<PaneDef[]>(() => {
    if (!activeOhlcGroup) return [];
    const closeId = `${activeOhlcGroup}:close`;
    const priceSeries: SeriesDef[] = [
      {
        refId: "btc_price",
        kind: "ohlc",
        ohlcGroup: activeOhlcGroup,
        label: `BTC (${priceSource?.exchange ?? "Price"})`,
        unit: "USD",
      },
    ];
    if (overlays.ema20) {
      priceSeries.push({ refId: "ema_20", kind: "line", seriesId: closeId, label: "EMA 20", unit: "USD", transforms: [{ op: "ema", w: 20 }] });
    }
    if (overlays.ema50) {
      priceSeries.push({ refId: "ema_50", kind: "line", seriesId: closeId, label: "EMA 50", unit: "USD", transforms: [{ op: "ema", w: 50 }] });
    }
    if (overlays.ch20) {
      priceSeries.push({ refId: "ch_mid_20", kind: "line", seriesId: closeId, label: "20-bar mid", unit: "USD", transforms: [{ op: "channel_mid", w: 20 }] });
    }
    if (overlays.ch60) {
      priceSeries.push({ refId: "ch_mid_60", kind: "line", seriesId: closeId, label: "60-bar mid", unit: "USD", transforms: [{ op: "channel_mid", w: 60 }] });
    }
    if (overlays.atr22) {
      priceSeries.push({
        refId: "atr_22",
        kind: "line",
        seriesId: closeId,
        label: "22-bar high − 3×ATR",
        unit: "USD",
        transforms: [{ op: "high_close_atr_offset", w: 22, mult: 3 }],
      });
    }

    const panes: PaneDef[] = [
      { paneId: "price", stretch: 3, scaleMode: priceScale, series: priceSeries },
      {
        paneId: "rsi14",
        stretch: 1.2,
        scaleMode: "linear",
        series: [
          {
            refId: "btc_rsi14",
            kind: "line",
            seriesId: closeId,
            label: "RSI 14",
            unit: "",
            transforms: [{ op: "rsi", w: 14 }],
          },
        ],
      },
    ];

    if (contextHasPlot && selectedContext) {
      if (selectedContext.data_source === "war_room_flows" && selectedContext.flow_series && selectedContext.window_reported_days) {
        panes.push({
          paneId: "context",
          stretch: 1.3,
          scaleMode: "linear",
          series: [
            {
              refId: `ctx_${selectedContext.id}`,
              kind: "line",
              seriesId: flowSeriesToken(selectedContext.flow_series, selectedContext.window_reported_days),
              label: selectedContext.label,
              unit: selectedContext.unit,
            },
          ],
        });
      } else if (selectedContext.data_source === "catalog" && selectedContext.series_id) {
        const ctxSeries: SeriesDef[] = [];
        if (selectedContext.id === "mvrv" && mvrvShareMode && selectedContext.companion_transform === "expanding_share_below") {
          ctxSeries.push({
            refId: "ctx_mvrv_share",
            kind: "line",
            seriesId: selectedContext.series_id,
            label: "MVRV share of earlier days below (%)",
            unit: "%",
            transforms: [{ op: "expanding_share_below", m: 365 }],
          });
        } else {
          ctxSeries.push({
            refId: `ctx_${selectedContext.id}`,
            kind: "line",
            seriesId: selectedContext.series_id,
            label: selectedContext.label,
            unit: selectedContext.unit,
          });
          if (selectedContext.companion_series_id) {
            ctxSeries.push({
              refId: `ctx_${selectedContext.id}_companion`,
              kind: "line",
              seriesId: selectedContext.companion_series_id,
              label: "3-month VIX (VXVCLS)",
              unit: selectedContext.unit,
            });
          }
        }
        panes.push({ paneId: "context", stretch: 1.3, scaleMode: "linear", series: ctxSeries });
      }
    }

    return panes;
  }, [activeOhlcGroup, contextHasPlot, mvrvShareMode, overlays, priceScale, priceSource?.exchange, selectedContext]);

  /** Routes non-flow series to `/api/catalog/query` (`scope="monitoring"`) and flow series to `/api/war-room/flows`. */
  const stackQueryFetcher = useCallback(async (query: CatalogQuery, signal: AbortSignal): Promise<CatalogQueryResponse> => {
    const flowRequests: Array<{ paneId: string; refId: string; series: FlowSeriesName; windowDays: number }> = [];
    const catalogPanes = [];

    for (const pane of query.panes) {
      const firstFlow = pane.series.length === 1 ? parseFlowSeriesToken(pane.series[0].series_id) : null;
      if (firstFlow) {
        flowRequests.push({ paneId: pane.pane_id, refId: pane.series[0].ref_id, ...firstFlow });
      } else {
        catalogPanes.push(pane);
      }
    }

    const catalogQuery = rewriteCatalogQueryForOhlcIndicators({
      ...query,
      scope: "monitoring",
      panes: catalogPanes,
    });

    const runCatalog = (q: CatalogQuery) =>
      catalogFetcherRef.current
        ? catalogFetcherRef.current(q, signal)
        : fetchCatalogQuery(q, { signal });

    const [catalogRes, flowResults] = await Promise.all([
      runCatalog(catalogQuery),
      Promise.all(
        flowRequests.map(async (req) => {
          try {
            const res = await fetchFlowsRef.current(req.series, req.windowDays, { signal });
            setLiveFlowMeta(res);
            setFlowError(null);
            return {
              pane_id: req.paneId,
              series: [flowResponseToSeriesAnswer(res, req.refId, query.from_ms, query.to_ms)],
            } as PaneAnswer;
          } catch (err) {
            if (typeof err === "object" && err !== null && "name" in err && (err as { name?: unknown }).name === "AbortError") {
              throw err;
            }
            const msg = err instanceof Error ? err.message : "Could not load flow data.";
            setFlowError(msg);
            return {
              pane_id: req.paneId,
              series: [
                {
                  ref_id: req.refId,
                  series_id: null,
                  ohlc_group: null,
                  kind: "line",
                  cadence: "1d",
                  native_step_ms: DAY_MS,
                  state: "unavailable",
                  job_id: null,
                  timestamps_ms: [],
                  values: [],
                  ohlc: null,
                  gap_flags: [],
                  as_of_dates: [],
                  transform_chain: [],
                  causal: true,
                  badge: null,
                  decimation: null,
                  extras: null,
                  anchor_ms: null,
                  chart_health: { state: "unavailable", reasons: ["flow_fetch_failed"] },
                },
              ],
            } as PaneAnswer;
          }
        }),
      ),
    ]);

    // Check unfinished week from the price series timestamps (F-G5).
    const pricePane = catalogRes.panes.find((p) => p.pane_id === "price");
    const priceSeries = pricePane?.series[0];
    if (timeframeRef.current === "1w" && priceSeries && priceSeries.timestamps_ms.length > 0) {
      const lastTs = priceSeries.timestamps_ms[priceSeries.timestamps_ms.length - 1];
      setUnfinishedWeek(isUnfinishedWeekBar(lastTs, Date.now()));
    } else {
      setUnfinishedWeek(false);
    }

    if (flowResults.length === 0) return catalogRes;
    const byPane = new Map<string, PaneAnswer>();
    for (const p of catalogRes.panes) byPane.set(p.pane_id, p);
    for (const p of flowResults) byPane.set(p.pane_id, p);
    return {
      ...catalogRes,
      panes: query.panes.map((p) => byPane.get(p.pane_id)).filter((p): p is PaneAnswer => p !== undefined),
    };
  }, []);

  const handleVisibleRangeChange = useCallback((nextFrom: number, nextTo: number) => {
    if (nextFrom < nextTo) {
      setFromMs(nextFrom);
      setToMs(nextTo);
    }
  }, []);

  const chartMaxDateSeen = priceSource?.last_date ?? new Date().toISOString().slice(0, 10);
  const stackHeight = isPhone ? (contextHasPlot ? 500 : 380) : 560;

  const activeContextBadge =
    selectedContext?.data_source === "war_room_flows" && liveFlowMeta
      ? liveFlowMeta.badge ?? selectedContext.badge
      : selectedContext?.badge ?? null;
  const activeContextNote =
    selectedContext?.data_source === "war_room_flows" && liveFlowMeta
      ? liveFlowMeta.note ?? selectedContext.note
      : selectedContext?.note ?? null;
  const activeContextUnavailable =
    selectedContext?.data_source === "war_room_flows" && liveFlowMeta && !liveFlowMeta.available
      ? liveFlowMeta.unavailable_reason
      : selectedContext?.unavailable_reason ?? flowError;

  return (
    <div className="wr-page" data-testid="war-room-page">
      <header className="wr-header">
        <div className="wr-header__left">
          <h1 className="wr-header__title">BTC War Room</h1>
          <span className="wr-header__question" data-testid="war-room-question">
            {config?.question ?? "What did Bitcoin look like at this point in earlier cycles?"}
          </span>
        </div>

        <div className="wr-header__actions">
          <div className="wr-segmented" role="group" aria-label="War room view">
            <button
              type="button"
              className="wr-btn"
              aria-label="Timeline view"
              aria-pressed={view === "timeline"}
              data-testid="wr-view-timeline"
              onClick={() => setView("timeline")}
            >
              Timeline
            </button>
            <button
              type="button"
              className="wr-btn"
              aria-label="Cycles beside each other view"
              aria-pressed={view === "cycles"}
              data-testid="wr-view-cycles"
              onClick={() => setView("cycles")}
            >
              Cycles beside each other
            </button>
          </div>

          <button
            type="button"
            className="wr-btn wr-btn--primary"
            aria-label="Open your notes drawer"
            aria-expanded={notesOpen}
            data-testid="wr-open-notes"
            onClick={() => setNotesOpen(true)}
          >
            Notes
          </button>
        </div>
      </header>

      {configError && (
        <div className="wr-notice wr-notice--warn" role="alert" data-testid="wr-config-error">
          {configError}
        </div>
      )}

      <div className="wr-timeline-panel" hidden={view !== "timeline"} data-testid="wr-timeline-panel">
        <div className="wr-controls" data-testid="wr-timeline-controls">
          <div className="wr-controls__group" role="group" aria-label="Timeframe">
            <button
              type="button"
              className="wr-btn"
              aria-label="Daily bars"
              aria-pressed={effectiveTimeframe === "1d"}
              data-testid="wr-tf-1d"
              onClick={() => setTimeframe("1d")}
            >
              Daily
            </button>
            <button
              type="button"
              className="wr-btn"
              aria-label="Weekly bars starting Monday 00:00 UTC"
              aria-pressed={effectiveTimeframe === "1w"}
              disabled={config !== null && !weeklySupported}
              title={weeklySupported ? "Monday 00:00 UTC weekly bars" : "Weekly bars are not available for this fallback source"}
              data-testid="wr-tf-1w"
              onClick={() => setTimeframe("1w")}
            >
              Weekly
            </button>
          </div>

          <div className="wr-controls__group" role="group" aria-label="Price scale">
            <button
              type="button"
              className="wr-btn"
              aria-label="Toggle log or linear price scale (press L)"
              aria-pressed={priceScale === "log"}
              data-testid="wr-scale-toggle"
              onClick={() => setPriceScale((s) => (s === "log" ? "linear" : "log"))}
            >
              Scale: {priceScale === "log" ? "Log" : "Linear"} (L)
            </button>
          </div>

          <div className="wr-controls__group" role="group" aria-label="Optional reference lines">
            {OVERLAY_OPTIONS.map((opt) => (
              <button
                key={opt.key}
                type="button"
                className="wr-btn"
                aria-label={opt.ariaLabel}
                aria-pressed={overlays[opt.key]}
                data-testid={`wr-overlay-${opt.key}`}
                onClick={() => setOverlays((prev) => ({ ...prev, [opt.key]: !prev[opt.key] }))}
              >
                {opt.label}
              </button>
            ))}
          </div>

          <div className="wr-controls__meta" data-testid="wr-source-meta">
            {priceSource?.available ? (
              <span data-testid="wr-exchange-label">
                Exchange: <strong>{priceSource.exchange}</strong>
                {priceSource.first_date ? ` (${priceSource.display_from_date ?? priceSource.first_date} – ${priceSource.last_date ?? "today"})` : ""}
                {priceSource.is_fallback ? " · one exchange" : ""}
              </span>
            ) : config === null && !configError ? (
              <span data-testid="wr-exchange-loading">Exchange: loading…</span>
            ) : priceSource?.unavailable_reason ? (
              <span data-testid="wr-exchange-unavailable">{priceSource.unavailable_reason}</span>
            ) : null}
            {effectiveTimeframe === "1w" && unfinishedWeek && (
              <span className="wr-badge wr-badge--warn" data-testid="wr-unfinished-week">
                Unfinished week (Monday 00:00 UTC)
              </span>
            )}
          </div>
        </div>

        {/* Main synchronized chart stack (mounted inside DrawingLayer from frame 1 -> 0 px shift) */}
        <div className="wr-stack-shell" data-testid="war-room-stack-shell">
          <DrawingLayer
            study={activeStudy}
            onStudyChange={setActiveStudy}
            instrument={priceSource?.instrument ?? "BTC"}
            sourceId={priceSource?.source_id ?? "kraken-spot-history"}
            chartMaxDateSeen={chartMaxDateSeen}
            timeframe={effectiveTimeframe}
            pricePaneId="price"
            rsiPaneId="rsi14"
            active={view === "timeline" && !notesOpen}
            onDirtyChange={setDrawingsDirty}
            api={drawingApi}
          >
              {({ paneSlots }) =>
                config === null ? (
                  <div className="wr-stack-loading" style={{ height: `${stackHeight}px` }} data-testid="wr-stack-loading">
                    <div data-testid="quant-pane-status-price">
                      <ChartStatus health={{ state: "warning", reasons: ["loading"] }} reason="Loading Bitcoin chart" />
                    </div>
                    <span>Loading Bitcoin chart…</span>
                  </div>
                ) : !priceSource?.available ? (
                  <div className="wr-stack-loading" style={{ height: `${stackHeight}px` }} role="status" data-testid="wr-price-unavailable">
                    <div data-testid="quant-pane-status-price">
                      <ChartStatus
                        health={priceSource?.chart_health ?? null}
                        source={priceSource?.dataset_id ?? "lake_kraken_history"}
                        reason={priceSource?.unavailable_reason ?? "No Bitcoin price data stored yet."}
                      />
                    </div>
                    <span>{priceSource?.unavailable_reason ?? "No Bitcoin price data stored yet."}</span>
                  </div>
                ) : (
                  <div className="wr-stack-wrap" style={{ minHeight: `${stackHeight}px` }} data-testid="wr-stack-wrap">
                    <SyncedStack
                      panes={paneDefs}
                      fromMs={fromMs}
                      toMs={toMs}
                      scope="monitoring"
                      height={stackHeight}
                      paneSlots={paneSlots}
                      rangeResetSeq={rangeResetSeq}
                      onVisibleRangeChange={handleVisibleRangeChange}
                      queryFetcher={stackQueryFetcher}
                      loadCharts={loadCharts}
                    />
                  </div>
                )
              }
            </DrawingLayer>

            {/* Context bar sits below the chart stack so badges, notes, and options never shift the chart */}
            <div className="wr-context-bar" data-testid="wr-context-bar">
              {isPhone && !phoneShowContext ? (
                <button
                  type="button"
                  className="wr-btn"
                  aria-label="Show context chart"
                  data-testid="wr-phone-show-context"
                  onClick={() => setPhoneShowContext(true)}
                >
                  Show context chart
                </button>
              ) : (
                <>
                  <label className="wr-context-bar__select">
                    <span>Context chart</span>
                    <select
                      className="wr-select"
                      aria-label="Choose context series for pane 3"
                      data-testid="wr-context-select"
                      value={selectedContext?.id ?? ""}
                      onChange={(e) => {
                        setSelectedContextId(e.target.value);
                        setMvrvShareMode(false);
                      }}
                    >
                      {(config?.context_series ?? []).map((opt) => (
                        <option key={opt.id} value={opt.id}>
                          {opt.label}{opt.available ? "" : " (not available)"}
                        </option>
                      ))}
                    </select>
                  </label>

                  {selectedContext?.id === "mvrv" && selectedContext.available && (
                    <label className="wr-check">
                      <input
                        type="checkbox"
                        aria-label="Show MVRV place among all earlier values"
                        data-testid="wr-mvrv-share-toggle"
                        checked={mvrvShareMode}
                        onChange={(e) => setMvrvShareMode(e.target.checked)}
                      />
                      <span>Place among earlier values (%)</span>
                    </label>
                  )}

                  {selectedContext?.mutable_warning && activeContextBadge && (
                    <span className="wr-badge wr-badge--warn" data-testid="wr-bitview-badge">
                      {activeContextBadge}
                    </span>
                  )}

                  {selectedContext?.data_source === "war_room_flows" && activeContextBadge && (
                    <span className="wr-badge wr-badge--warn" data-testid="wr-flow-provisional-badge">
                      {activeContextBadge}
                      {selectedContext.latest_issuers_reported_count != null
                        ? ` (${selectedContext.latest_issuers_reported_count} issuers on latest day)`
                        : ""}
                    </span>
                  )}

                  {activeContextNote && (
                    <span className="wr-context-bar__note" data-testid="wr-context-note">
                      {activeContextNote}
                    </span>
                  )}

                  {config && config.user_markers.length > 0 && (
                    <button
                      type="button"
                      className="wr-btn"
                      aria-label="Show saved date markers read-only"
                      aria-expanded={markersOpen}
                      data-testid="wr-readonly-markers-toggle"
                      onClick={() => setMarkersOpen((v) => !v)}
                    >
                      Saved date markers ({config.user_markers.length})
                    </button>
                  )}

                  <span className="wr-context-bar__links">
                    <Link href="/bitcoin-context">Bitcoin Context</Link>
                    {" · "}
                    <Link href="/regime">Regime</Link>
                  </span>

                  {isPhone && (
                    <button
                      type="button"
                      className="wr-btn"
                      aria-label="Hide context chart"
                      data-testid="wr-phone-hide-context"
                      onClick={() => setPhoneShowContext(false)}
                    >
                      Hide context
                    </button>
                  )}
                </>
              )}
            </div>

            {markersOpen && config && config.user_markers.length > 0 && (
              <div className="wr-markers-bar" role="region" aria-label="Saved date markers (read-only)" data-testid="wr-readonly-markers">
                <span className="wr-markers-bar__label">Existing date markers (read-only):</span>
                {config.user_markers.map((m) => (
                  <span key={m.id} className="wr-tag" data-owner-note="true">
                    {m.timestamp.slice(0, 10)}: {m.label}
                  </span>
                ))}
              </div>
            )}

            {/* Honest API reason whenever the chosen Pane 3 context series is unavailable */}
            {showContextPane && selectedContext && (!selectedContext.available || activeContextUnavailable) && (
              <div className="wr-context-unavailable" role="status" data-testid="wr-context-unavailable">
                <ChartStatus
                  health={selectedContext.chart_health}
                  source={selectedContext.dataset_id}
                  reason={activeContextUnavailable ?? "Not available"}
                  testId="wr-context-unavailable-status"
                />
                <span>
                  <strong>{selectedContext.label}:</strong> {activeContextUnavailable}
                </span>
              </div>
            )}
        </div>
      </div>

      {view === "cycles" && (
        <div className="wr-stack-shell" data-testid="war-room-cycles-shell">
          <CycleCompareChart fetchCycles={fetchCycles} />
        </div>
      )}

      {/* Below the stack: never pushes the chart down when freshness data arrives (0 px shift) */}
      <FreshnessStrip />

      <footer className="wr-footer" data-testid="war-room-footer">
        <span>
          Charts powered by{" "}
          <a href="https://www.tradingview.com/" target="_blank" rel="noreferrer">
            TradingView Lightweight Charts
          </a>
        </span>
        <a href="/licenses/lightweight-charts-LICENSE.txt" target="_blank" rel="noreferrer">
          Apache-2.0 License
        </a>
        <a href="/licenses/lightweight-charts-NOTICE.txt" target="_blank" rel="noreferrer">
          NOTICE
        </a>
      </footer>

      <NotesDrawer
        open={notesOpen}
        onClose={() => setNotesOpen(false)}
        study={activeStudy}
        chartMaxDateSeen={chartMaxDateSeen}
        onDirtyChange={setNotesDirty}
        api={notesApi}
      />
    </div>
  );
}
