/**
 * Transforms `CatalogQueryResponse` into linear-grid plot series for Lightweight Charts v5
 * (Step 3 PR 2, S3-G2, R1, C1, C9).
 */

import type { CatalogQueryResponse, SeriesAnswer } from "@/lib/quant/catalog-client";
import type { ChartHealth } from "@/lib/types/screener";
import { buildGridSlotsSec, chooseGridStepSec, snapToGridSec } from "@/lib/quant/stack/grid";

export const TRANSPARENT_COLOR = "rgba(0,0,0,0)";
const WEEK_MS = 7 * 86_400_000;

export interface LinePlotPoint {
  time: number; // integer UTC seconds
  value: number;
  color?: string;
  lineColor?: string;
  topColor?: string;
  bottomColor?: string;
}

export interface LonePoint {
  time: number; // integer UTC seconds
  value: number;
}

export interface OhlcPlotBar {
  time: number; // integer UTC seconds
  open: number;
  high: number;
  low: number;
  close: number;
}

export interface PreparedLineSeries {
  kind: "line";
  refId: string;
  state: SeriesAnswer["state"];
  lineType: "with_steps";
  crosshairMarkerBackgroundColor: string;
  points: LinePlotPoint[];
  lonePoints: LonePoint[];
  isUnfinishedWeek: boolean;
}

export interface PreparedOhlcSeries {
  kind: "ohlc";
  refId: string;
  state: SeriesAnswer["state"];
  bars: OhlcPlotBar[];
  isUnfinishedWeek: boolean;
}

export type PreparedSeries = PreparedLineSeries | PreparedOhlcSeries;

export interface PreparedPane {
  paneId: string;
  health: ChartHealth;
  series: PreparedSeries[];
}

export interface StackPlotData {
  gridStepSec: number;
  gridTimesSec: number[]; // single invisible grid series (C9)
  panes: PreparedPane[];
}

export interface PreparePlotOptions {
  fromMs: number;
  toMs: number;
  viewportPx: number;
  seriesColors: Readonly<Record<string, string>>;
  areaSeries?: ReadonlySet<string>;
}

/**
 * A trailing Monday-00:00-UTC `1w` bar is unfinished iff `ts_ms + 7d > referenceMs`.
 */
export function isUnfinishedWeekBar(tsMs: number, referenceMs: number): boolean {
  return tsMs + WEEK_MS > referenceMs;
}

const HEALTH_RANK: Readonly<Record<ChartHealth["state"], number>> = {
  current: 0,
  warning: 1,
  unavailable: 2,
};

export function computePaneHealth(series: readonly SeriesAnswer[]): ChartHealth {
  if (series.length === 0) {
    return { state: "unavailable", reasons: ["no_series"] };
  }
  let worst = series[0].chart_health;
  for (let i = 1; i < series.length; i++) {
    const candidate = series[i].chart_health;
    if ((HEALTH_RANK[candidate.state] ?? 2) > (HEALTH_RANK[worst.state] ?? 2)) {
      worst = candidate;
    }
  }
  return worst;
}

function minDrawnStepMs(response: CatalogQueryResponse, fallbackSpanMs: number): number {
  let minStep = Number.POSITIVE_INFINITY;
  for (const pane of response.panes) {
    for (const s of pane.series) {
      if (s.decimation && s.decimation.method !== "none" && s.decimation.bucket_ms && s.decimation.bucket_ms > 0) {
        minStep = Math.min(minStep, s.decimation.bucket_ms / 2);
      } else if (s.native_step_ms && s.native_step_ms > 0) {
        minStep = Math.min(minStep, s.native_step_ms);
      } else if (s.timestamps_ms.length >= 2) {
        for (let i = 1; i < s.timestamps_ms.length; i++) {
          const d = s.timestamps_ms[i] - s.timestamps_ms[i - 1];
          if (d > 0) minStep = Math.min(minStep, d);
        }
      }
    }
  }
  return Number.isFinite(minStep) ? minStep : Math.max(1_000, fallbackSpanMs);
}

function prepareLineSeries(
  s: SeriesAnswer,
  gridStepSec: number,
  color: string,
  isArea: boolean,
  referenceMs: number,
): PreparedLineSeries {
  const ts = s.timestamps_ms;
  const vals = s.values ?? [];
  const gaps = s.gap_flags;

  // Collect valid points snapped to grid slots; if multiple points land on the same slot (s_min < g_raw), keep last (R1)
  interface RawPt {
    time: number;
    value: number;
    gapBefore: boolean;
  }
  const merged: RawPt[] = [];
  for (let i = 0; i < ts.length; i++) {
    const v = vals[i];
    if (v === null || v === undefined || !Number.isFinite(v)) continue;
    const slotSec = snapToGridSec(ts[i], gridStepSec);
    const gapBefore = Boolean(gaps[i]);
    const prev = merged[merged.length - 1];
    if (prev && prev.time === slotSec) {
      prev.value = v;
      prev.gapBefore = prev.gapBefore || gapBefore;
    } else {
      merged.push({ time: slotSec, value: v, gapBefore });
    }
  }

  // Apply C1 gap transparency on the last point before each gap, and detect lone points (including endpoints beside gaps)
  const points: LinePlotPoint[] = new Array(merged.length);
  const lonePoints: LonePoint[] = [];
  for (let i = 0; i < merged.length; i++) {
    const cur = merged[i];
    const hasLeft = i > 0 && !cur.gapBefore;
    const hasRight = i + 1 < merged.length && !merged[i + 1].gapBefore;
    const hideOutgoing = i + 1 < merged.length && merged[i + 1].gapBefore;

    const pt: LinePlotPoint = { time: cur.time, value: cur.value };
    if (hideOutgoing) {
      if (isArea) {
        pt.lineColor = TRANSPARENT_COLOR;
        pt.topColor = TRANSPARENT_COLOR;
        pt.bottomColor = TRANSPARENT_COLOR;
      } else {
        pt.color = TRANSPARENT_COLOR;
      }
    }
    points[i] = pt;

    if (!hasLeft && !hasRight) {
      lonePoints.push({ time: cur.time, value: cur.value });
    }
  }

  const lastTs = ts.length > 0 ? ts[ts.length - 1] : null;
  const unfinished = s.cadence === "1w" && lastTs !== null && isUnfinishedWeekBar(lastTs, referenceMs);

  return {
    kind: "line",
    refId: s.ref_id,
    state: s.state,
    lineType: "with_steps",
    crosshairMarkerBackgroundColor: color,
    points,
    lonePoints,
    isUnfinishedWeek: unfinished,
  };
}

function prepareOhlcSeries(
  s: SeriesAnswer,
  gridStepSec: number,
  referenceMs: number,
): PreparedOhlcSeries {
  const ts = s.timestamps_ms;
  const ohlc = s.ohlc;
  const bars: OhlcPlotBar[] = [];

  if (ohlc) {
    for (let i = 0; i < ts.length; i++) {
      const o = ohlc.open[i];
      const h = ohlc.high[i];
      const l = ohlc.low[i];
      const c = ohlc.close[i];
      if (
        o === null || o === undefined || !Number.isFinite(o) ||
        h === null || h === undefined || !Number.isFinite(h) ||
        l === null || l === undefined || !Number.isFinite(l) ||
        c === null || c === undefined || !Number.isFinite(c)
      ) {
        continue; // null OHLC bar stays blank on the grid
      }
      const slotSec = snapToGridSec(ts[i], gridStepSec);
      const prev = bars[bars.length - 1];
      if (prev && prev.time === slotSec) {
        // R1 merge rule when s_min < g_raw: first open, highest high, lowest low, last close
        prev.high = Math.max(prev.high, h);
        prev.low = Math.min(prev.low, l);
        prev.close = c;
      } else {
        bars.push({ time: slotSec, open: o, high: h, low: l, close: c });
      }
    }
  }

  const lastTs = ts.length > 0 ? ts[ts.length - 1] : null;
  const unfinished = s.cadence === "1w" && lastTs !== null && isUnfinishedWeekBar(lastTs, referenceMs);

  return {
    kind: "ohlc",
    refId: s.ref_id,
    state: s.state,
    bars,
    isUnfinishedWeek: unfinished,
  };
}

export function buildStackPlotData(
  response: CatalogQueryResponse,
  options: PreparePlotOptions,
): StackPlotData {
  const sMinMs = minDrawnStepMs(response, options.toMs - options.fromMs);
  const gridStepSec = chooseGridStepSec(sMinMs, options.fromMs, options.toMs, options.viewportPx);
  const gridTimesSec = buildGridSlotsSec(options.fromMs, options.toMs, gridStepSec);
  const generatedMs = Date.parse(response.generated_at);
  const referenceMs = response.as_of_ms ?? (Number.isFinite(generatedMs) ? generatedMs : options.toMs);

  const panes: PreparedPane[] = response.panes.map((pane) => ({
    paneId: pane.pane_id,
    health: computePaneHealth(pane.series),
    series: pane.series.map((s) =>
      s.kind === "ohlc"
        ? prepareOhlcSeries(s, gridStepSec, referenceMs)
        : prepareLineSeries(
            s,
            gridStepSec,
            options.seriesColors[s.ref_id] ?? "#2463a0",
            options.areaSeries?.has(s.ref_id) ?? false,
            referenceMs,
          ),
    ),
  }));

  return { gridStepSec, gridTimesSec, panes };
}
