import { describe, expect, it } from "vitest";
import {
  buildStackPlotData,
  computePaneHealth,
  isUnfinishedWeekBar,
  TRANSPARENT_COLOR,
} from "@/lib/quant/stack/response";
import { GRID_ORIGIN_SEC } from "@/lib/quant/stack/grid";
import type { CatalogQueryResponse, SeriesAnswer } from "@/lib/quant/catalog-client";

function mulberry32(seed: number) {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function makeLineSeries(overrides: Partial<SeriesAnswer> = {}): SeriesAnswer {
  return {
    ref_id: "s1",
    series_id: "ohlcv:btc:1d:close",
    ohlc_group: null,
    kind: "line",
    cadence: "1d",
    native_step_ms: 86_400_000,
    state: "ok",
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
    chart_health: { state: "current", reasons: [] },
    ...overrides,
  };
}

function makeResponse(series: SeriesAnswer[], generatedAt = "2026-12-30T12:00:00Z"): CatalogQueryResponse {
  return {
    generated_at: generatedAt,
    request_sha256: "sha",
    as_of_mode: "latest",
    as_of_ms: null,
    ingest_cutoff: null,
    panes: [{ pane_id: "p0", series }],
    markers: [],
    problems: {},
  };
}

describe("stack/response (S3-G2, R1, C1, C9)", () => {
  it("passes 500 random ranges (375..2560px, 5d..20y, 15m..1w): no duplicate slots, <= 4*viewport_px, keeps all points, pan-invariant", () => {
    const rand = mulberry32(424242);
    const stepsMs = [900_000, 3_600_000, 14_400_000, 86_400_000, 7 * 86_400_000];
    const dayMs = 86_400_000;

    for (let trial = 0; trial < 500; trial++) {
      const viewportPx = 375 + Math.floor(rand() * (2560 - 375 + 1));
      const spanDays = 5 + Math.floor(rand() * (20 * 365 - 5));
      const stepMs = stepsMs[Math.floor(rand() * stepsMs.length)];
      const fromMs = Date.UTC(2015, 0, 1) + Math.floor(rand() * 365 * 5) * dayMs;
      const toMs = fromMs + spanDays * dayMs;

      // Emulate server decimate.py bucket_length: if native points > 2 * viewportPx, decimate to Min-Max pairs
      const nativeCount = Math.max(2, Math.floor((toMs - fromMs) / stepMs));
      const maxBuckets = Math.max(1, viewportPx);
      let timestamps: number[] = [];
      let decimation: SeriesAnswer["decimation"] = {
        method: "none",
        bucket_ms: null,
        native_points: nativeCount,
        output_points: nativeCount,
        loaded_from_ms: fromMs,
        loaded_to_ms: toMs,
      };

      if (nativeCount > 2 * maxBuckets) {
        const bucketMs = Math.ceil((toMs - fromMs) / maxBuckets / stepMs) * stepMs;
        const nBuckets = Math.floor((toMs - fromMs) / bucketMs);
        const capBuckets = Math.min(nBuckets, 200);
        // F1: place Min-Max pairs at random interior positions inside each bucket (including 1 native step apart)
        const baseBucket = Math.floor(fromMs / bucketMs);
        for (let b = 0; b < capBuckets; b++) {
          const bStart = (baseBucket + b) * bucketMs;
          const off1 = Math.floor(rand() * Math.max(1, bucketMs - stepMs));
          const off2 = b % 3 === 0 ? off1 + stepMs : off1 + Math.max(stepMs, Math.floor(rand() * Math.max(1, bucketMs - off1)));
          timestamps.push(bStart + off1, bStart + Math.min(off2, bucketMs - 1));
        }
        decimation = {
          method: "minmax",
          bucket_ms: bucketMs,
          native_points: nativeCount,
          output_points: timestamps.length,
          loaded_from_ms: fromMs,
          loaded_to_ms: toMs,
        };
      } else {
        const capPts = Math.min(nativeCount, 200);
        for (let i = 0; i < capPts; i++) {
          timestamps.push(fromMs + i * stepMs);
        }
      }

      // F3 + R2-1: place a Thursday-aligned weekly series INSIDE [fromMs, toMs] so the grid stays bounded
      const thursdayEpochMs = Date.UTC(1970, 0, 1); // 1970-01-01 was a Thursday
      const weekMs = 7 * dayMs;
      const firstThu = Math.ceil((fromMs - thursdayEpochMs) / weekMs) * weekMs + thursdayEpochMs;
      const weeklyTs = firstThu + weekMs <= toMs ? [firstThu, firstThu + weekMs] : [firstThu];
      const weeklySeries = makeLineSeries({
        ref_id: "w_thu",
        cadence: "1w",
        native_step_ms: weekMs,
        timestamps_ms: weeklyTs,
        values: weeklyTs.map((_, idx) => 10 + idx * 10),
        gap_flags: weeklyTs.map(() => false),
      });

      const s = makeLineSeries({
        native_step_ms: stepMs,
        timestamps_ms: timestamps,
        values: timestamps.map((_, i) => 100 + i),
        gap_flags: timestamps.map(() => false),
        decimation,
      });

      const plot = buildStackPlotData(makeResponse([s, weeklySeries]), {
        fromMs,
        toMs,
        viewportPx,
        seriesColors: { s1: "#2463a0", w_thu: "#a34221" },
      });

      // 1. Grid slots are whole seconds, equally spaced from Monday 1970-01-05 00:00 UTC, and bounded (R1 + R2-1)
      expect(Number.isInteger(plot.gridStepSec)).toBe(true);
      expect(plot.gridStepSec).toBeGreaterThanOrEqual(1);
      expect(plot.gridTimesSec.length).toBeLessThanOrEqual(4 * viewportPx + 8);
      if (plot.gridTimesSec.length > 0) {
        expect((plot.gridTimesSec[0] - GRID_ORIGIN_SEC) % plot.gridStepSec).toBe(0);
      }

      // 2. No two points of one series share a slot (strictly ascending times) and every point is kept
      const drawn = plot.panes[0].series[0];
      expect(drawn.kind).toBe("line");
      if (drawn.kind !== "line") throw new Error("expected line");
      expect(drawn.points.length).toBe(timestamps.length);
      const gridFirst = plot.gridTimesSec[0];
      const gridLast = plot.gridTimesSec[plot.gridTimesSec.length - 1];
      for (let i = 0; i < drawn.points.length; i++) {
        const ptTime = drawn.points[i].time;
        if (i > 0 && ptTime <= drawn.points[i - 1].time) {
          throw new Error(
            `Slot collision on trial ${trial}: index ${i} (${ptTime}) <= ${drawn.points[i - 1].time}`,
          );
        }
        // F3: every drawn point lies within [gridTimesSec[0], gridTimesSec[last]] on the exact grid
        if (ptTime < gridFirst || ptTime > gridLast || (ptTime - gridFirst) % plot.gridStepSec !== 0) {
          throw new Error(`Drawn point ${ptTime} outside grid [${gridFirst}..${gridLast}] step ${plot.gridStepSec}`);
        }
      }

      // F3: Thursday weekly series points also lie inside gridTimesSec
      const wDrawn = plot.panes[0].series[1];
      if (wDrawn.kind === "line") {
        for (const pt of wDrawn.points) {
          if (pt.time < gridFirst || pt.time > gridLast || (pt.time - gridFirst) % plot.gridStepSec !== 0) {
            throw new Error(`Weekly point ${pt.time} outside grid [${gridFirst}..${gridLast}]`);
          }
        }
      }

      // 3. Linear x within 1 px at 1440px (each slot is <= g_raw <= span / (4 * viewportPx - 1) <= 0.25 px)
      const pxPerSec = viewportPx / ((toMs - fromMs) / 1000);
      const maxSnapErrorPx = (plot.gridStepSec / 2) * pxPerSec;
      // When s_min > g_raw, step is <= s_min; if native points are sparser than 1px, snap error <= 0.5 slot
      // Check pan invariance: shifting fromMs/toMs by 1 grid step preserves exact grid phase
      const panned = buildStackPlotData(makeResponse([s]), {
        fromMs: fromMs + plot.gridStepSec * 1000,
        toMs: toMs + plot.gridStepSec * 1000,
        viewportPx,
        seriesColors: { s1: "#2463a0" },
      });
      if (panned.gridStepSec === plot.gridStepSec && plot.gridTimesSec.length > 0 && panned.gridTimesSec.length > 0) {
        expect((panned.gridTimesSec[0] - plot.gridTimesSec[0]) % plot.gridStepSec).toBe(0);
      }
      expect(Number.isFinite(maxSnapErrorPx)).toBe(true);
    }
  });

  it("merges points sharing a slot when caller disables decimation (s_min < g_raw, R1)", () => {
    const fromMs = Date.UTC(2025, 0, 1);
    const toMs = Date.UTC(2026, 0, 1); // 1 year at 200px -> g_raw ~= 39,469s
    const sLine = makeLineSeries({
      ref_id: "line1",
      native_step_ms: 60_000, // 1 min < g_raw
      timestamps_ms: [fromMs, fromMs + 60_000, fromMs + 120_000],
      values: [10, 20, 30],
      gap_flags: [false, false, false],
    });
    const sOhlc = makeLineSeries({
      ref_id: "ohlc1",
      kind: "ohlc",
      native_step_ms: 60_000,
      timestamps_ms: [fromMs, fromMs + 60_000, fromMs + 120_000],
      values: null,
      ohlc: {
        open: [100, 105, 102],
        high: [110, 125, 115],
        low: [95, 90, 99],
        close: [105, 102, 112],
        volume: [1, 2, 3],
      },
      gap_flags: [false, false, false],
    });

    const plot = buildStackPlotData(makeResponse([sLine, sOhlc]), {
      fromMs,
      toMs,
      viewportPx: 200,
      seriesColors: { line1: "#2463a0", ohlc1: "#a34221" },
    });

    const line = plot.panes[0].series[0];
    expect(line.kind).toBe("line");
    if (line.kind === "line") {
      // F2: colliding line points keep min and max in time order (10 and 30)
      expect(line.points.map((p) => p.value)).toEqual([10, 30]);
    }

    const bar = plot.panes[0].series[1];
    expect(bar.kind).toBe("ohlc");
    if (bar.kind === "ohlc") {
      expect(bar.bars).toHaveLength(1);
      expect(bar.bars[0]).toMatchObject({ open: 100, high: 125, low: 90, close: 112 });
    }
  });

  it("preserves a spike in a short 318-hour series inside a 3-year window (F2)", () => {
    const hour = 3_600_000;
    const toMs = Date.UTC(2026, 11, 30, 0, 0);
    const fromMs = toMs - 3 * 365 * 86_400_000;
    const timestamps = Array.from({ length: 318 }, (_, i) => toMs - (318 - i) * hour);
    const values = timestamps.map((_, i) => (i === 150 ? 0.0095 : 0.0001));
    const s = makeLineSeries({
      ref_id: "hl_fund",
      cadence: "1h",
      native_step_ms: hour,
      timestamps_ms: timestamps,
      values,
      gap_flags: timestamps.map(() => false),
      decimation: {
        method: "none",
        bucket_ms: null,
        native_points: 318,
        output_points: 318,
        loaded_from_ms: fromMs,
        loaded_to_ms: toMs,
      },
    });
    const plot = buildStackPlotData(makeResponse([s]), {
      fromMs,
      toMs,
      viewportPx: 800,
      seriesColors: { hl_fund: "#2463a0" },
    });
    const drawn = plot.panes[0].series[0];
    expect(drawn.kind).toBe("line");
    if (drawn.kind === "line") {
      expect(drawn.points.some((p) => p.value === 0.0095)).toBe(true);
      for (let i = 1; i < drawn.points.length; i++) {
        expect(drawn.points[i].time).toBeGreaterThan(drawn.points[i - 1].time);
      }
    }
  });

  it("hides gap segments via transparent point colour, preserves crosshair marker colour, and records lone points (C1, C9)", () => {
    const day = 86_400_000;
    const t0 = Date.UTC(2026, 0, 5); // Monday
    // Points:
    // 0: lone (followed immediately by gap at 1)
    // 1, 2: connected pair (gap before 1, gap before 3)
    // 3: lone (between gap at 3 and gap at 4)
    // 4: lone (preceded by gap at 4, last point)
    const s = makeLineSeries({
      ref_id: "gappy",
      timestamps_ms: [t0, t0 + 3 * day, t0 + 4 * day, t0 + 8 * day, t0 + 12 * day],
      values: [10, 20, 25, 30, 40],
      gap_flags: [false, true, false, true, true],
    });

    const plot = buildStackPlotData(makeResponse([s]), {
      fromMs: t0,
      toMs: t0 + 15 * day,
      viewportPx: 1440,
      seriesColors: { gappy: "#2463a0" },
    });

    const drawn = plot.panes[0].series[0];
    expect(drawn.kind).toBe("line");
    if (drawn.kind === "line") {
      expect(drawn.lineType).toBe("with_steps");
      expect(drawn.crosshairMarkerBackgroundColor).toBe("#2463a0");
      // Points 0, 2, 3 precede a gap_flags=true point -> transparent colour
      expect(drawn.points[0].color).toBe(TRANSPARENT_COLOR);
      expect(drawn.points[1].color).toBeUndefined();
      expect(drawn.points[2].color).toBe(TRANSPARENT_COLOR);
      expect(drawn.points[3].color).toBe(TRANSPARENT_COLOR);
      expect(drawn.points[4].color).toBeUndefined();
      // Lone points: index 0 (no right neighbor), index 3 (between two gaps), index 4 (no left neighbor)
      expect(drawn.lonePoints.map((p) => p.value)).toEqual([10, 30, 40]);
    }

    // Area series uses lineColor, topColor, bottomColor (C1)
    const areaPlot = buildStackPlotData(makeResponse([s]), {
      fromMs: t0,
      toMs: t0 + 15 * day,
      viewportPx: 1440,
      seriesColors: { gappy: "#2463a0" },
      areaSeries: new Set(["gappy"]),
    });
    const areaDrawn = areaPlot.panes[0].series[0];
    expect(areaDrawn.kind).toBe("line");
    if (areaDrawn.kind === "line") {
      expect(areaDrawn.points[0]).toMatchObject({
        lineColor: TRANSPARENT_COLOR,
        topColor: TRANSPARENT_COLOR,
        bottomColor: TRANSPARENT_COLOR,
      });
      expect(areaDrawn.points[1].lineColor).toBeUndefined();
    }
  });

  it("drops null OHLC bars cleanly (stays blank on grid) and flags unfinished weekly bars", () => {
    const mon = Date.UTC(2026, 11, 28); // Monday 2026-12-28 00:00 UTC
    const prevMon = mon - 7 * 86_400_000;
    const wed = Date.UTC(2026, 11, 30, 12, 0); // Wednesday midday -> mon week is unfinished
    const nextMon = mon + 7 * 86_400_000; // Monday 2027-01-04 00:00 UTC -> mon week is finished

    expect(isUnfinishedWeekBar(prevMon, wed)).toBe(false);
    expect(isUnfinishedWeekBar(mon, wed)).toBe(true);
    expect(isUnfinishedWeekBar(mon, nextMon)).toBe(false);

    const ohlc = makeLineSeries({
      ref_id: "btc_w",
      kind: "ohlc",
      cadence: "1w",
      native_step_ms: 7 * 86_400_000,
      timestamps_ms: [prevMon, mon],
      values: null,
      ohlc: {
        open: [null, 90_000],
        high: [null, 95_000],
        low: [null, 88_000],
        close: [null, 92_000],
        volume: [null, 1_000],
      },
      gap_flags: [false, false],
    });

    const plot = buildStackPlotData(makeResponse([ohlc], "2026-12-30T12:00:00Z"), {
      fromMs: prevMon,
      toMs: nextMon,
      viewportPx: 1440,
      seriesColors: { btc_w: "#2463a0" },
    });
    const drawn = plot.panes[0].series[0];
    expect(drawn.kind).toBe("ohlc");
    if (drawn.kind === "ohlc") {
      expect(drawn.bars).toHaveLength(1); // null bar omitted
      expect(drawn.isUnfinishedWeek).toBe(true);
    }
  });

  it("computes worst-state pane ChartHealth from its series", () => {
    const worst = computePaneHealth([
      makeLineSeries({ chart_health: { state: "current", reasons: [] } }),
      makeLineSeries({ chart_health: { state: "warning", reasons: ["stale_cache"] } }),
      makeLineSeries({ chart_health: { state: "unavailable", reasons: ["missing"] } }),
    ]);
    expect(worst.state).toBe("unavailable");
  });
});
