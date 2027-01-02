"use client";

/**
 * Cycles beside each other chart for `/btc-war-room` (Step F, F-3 PR 5, §2.2).
 * Plots normalized cycle multiples (close / start_close) on a log y-axis against days since cycle start.
 * Gaps stay blank; heading is fixed; no button creates a card.
 */

import React, { useEffect, useMemo, useState } from "react";
import { ChartStatus } from "@/components/chart/ChartStatus";
import { fetchWarRoomCycles, type CycleCurve, type WarRoomCyclesResponse } from "@/lib/api/war-room";
import { resolveChartTheme, subscribeChartTheme, type ChartTheme } from "@/lib/chart-theme";

export const CYCLES_HEADING = "3 cycles: context for the eye, cannot be tested";

type LayoutMode = "shared" | "small";

export interface CycleCompareChartProps {
  /** Optional preloaded cycles payload (otherwise fetched from `/api/war-room/cycles`). */
  data?: WarRoomCyclesResponse | null;
  /** Optional fetcher override for tests. */
  fetchCycles?: typeof fetchWarRoomCycles;
}

interface PlotBounds {
  maxDay: number;
  minLog: number;
  maxLog: number;
  yTicks: number[];
  xTicks: number[];
}

const LOG_CANDIDATE_TICKS = [0.1, 0.2, 0.3, 0.5, 0.75, 1, 1.5, 2, 3, 5, 10, 20, 30, 50, 100, 150];

function computeBounds(curves: readonly CycleCurve[]): PlotBounds {
  let maxDay = 30;
  let minMult = 0.8;
  let maxMult = 2.0;
  let sawValue = false;

  for (const c of curves) {
    if (!c.available) continue;
    for (const pt of c.points) {
      if (pt.day_offset > maxDay) maxDay = pt.day_offset;
      if (typeof pt.multiple === "number" && Number.isFinite(pt.multiple) && pt.multiple > 0) {
        if (!sawValue) {
          minMult = pt.multiple;
          maxMult = pt.multiple;
          sawValue = true;
        } else {
          if (pt.multiple < minMult) minMult = pt.multiple;
          if (pt.multiple > maxMult) maxMult = pt.multiple;
        }
      }
    }
  }

  // Always include 1x reference line and small log margin.
  minMult = Math.min(minMult, 0.9);
  maxMult = Math.max(maxMult, 1.15);
  const rawMinLog = Math.log(minMult);
  const rawMaxLog = Math.log(maxMult);
  const pad = Math.max(0.12, (rawMaxLog - rawMinLog) * 0.08);
  const minLog = rawMinLog - pad;
  const maxLog = rawMaxLog + pad;

  const yTicks = LOG_CANDIDATE_TICKS.filter((t) => {
    const lt = Math.log(t);
    return lt >= minLog && lt <= maxLog;
  });
  if (!yTicks.includes(1) && 0 >= minLog && 0 <= maxLog) yTicks.push(1);
  yTicks.sort((a, b) => a - b);

  const step = maxDay <= 180 ? 30 : maxDay <= 400 ? 60 : maxDay <= 800 ? 150 : 200;
  const xTicks: number[] = [];
  for (let d = 0; d <= maxDay; d += step) xTicks.push(d);
  if (xTicks[xTicks.length - 1] < maxDay - step * 0.35) xTicks.push(maxDay);

  return { maxDay, minLog, maxLog, yTicks, xTicks };
}

/** Build disconnected SVG polyline segments so null gaps stay blank (never zero-filled or bridged). */
export function buildCyclePathSegments(
  curve: CycleCurve,
  mapX: (day: number) => number,
  mapY: (mult: number) => number,
): string {
  const parts: string[] = [];
  let inSegment = false;
  for (const pt of curve.points) {
    if (pt.multiple === null || !Number.isFinite(pt.multiple) || pt.multiple <= 0) {
      inSegment = false;
      continue;
    }
    const x = mapX(pt.day_offset).toFixed(1);
    const y = mapY(pt.multiple).toFixed(1);
    parts.push(inSegment ? `L${x},${y}` : `M${x},${y}`);
    inSegment = true;
  }
  return parts.join(" ");
}

function formatMultiple(v: number | null): string {
  if (v === null || !Number.isFinite(v)) return "—";
  return `${v >= 10 ? v.toFixed(1) : v.toFixed(2)}x`;
}

function formatUsd(v: number | null): string {
  if (v === null || !Number.isFinite(v)) return "—";
  return `$${Math.round(v).toLocaleString("en-US")}`;
}

interface SinglePlotProps {
  curves: readonly CycleCurve[];
  colorById: Readonly<Record<string, string>>;
  theme: ChartTheme;
  width: number;
  height: number;
  title?: string;
  testId: string;
}

function CycleLogSvg({ curves, colorById, theme, width, height, title, testId }: SinglePlotProps) {
  const padL = 52;
  const padR = 16;
  const padT = title ? 22 : 12;
  const padB = 28;
  const plotW = Math.max(10, width - padL - padR);
  const plotH = Math.max(10, height - padT - padB);

  const bounds = useMemo(() => computeBounds(curves), [curves]);
  const mapX = (day: number) => padL + (day / Math.max(1, bounds.maxDay)) * plotW;
  const mapY = (mult: number) => {
    const frac = (Math.log(mult) - bounds.minLog) / Math.max(1e-6, bounds.maxLog - bounds.minLog);
    return padT + (1 - frac) * plotH;
  };
  const yOne = mapY(1);

  return (
    <svg
      className="wr-cycles-svg"
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label={title ? `${title}, log price multiple against days since start` : "Bitcoin cycles compared on log price multiple against days since start"}
      data-testid={testId}
    >
      <rect x={0} y={0} width={width} height={height} fill={theme.bg} />
      {title && (
        <text x={padL} y={14} fill={theme.ink1} fontSize={12} fontWeight={600}>
          {title}
        </text>
      )}

      {/* Horizontal log grid lines */}
      {bounds.yTicks.map((tick) => {
        const y = mapY(tick);
        return (
          <g key={`y-${tick}`}>
            <line
              x1={padL}
              x2={padL + plotW}
              y1={y}
              y2={y}
              stroke={tick === 1 ? theme.axis : theme.grid}
              strokeDasharray={tick === 1 ? "4 3" : undefined}
              strokeWidth={1}
            />
            <text x={padL - 6} y={y + 3} textAnchor="end" fill={theme.ink3} fontSize={10}>
              {tick >= 1 ? `${tick}x` : `${tick}x`}
            </text>
          </g>
        );
      })}

      {/* Vertical day ticks */}
      {bounds.xTicks.map((day) => {
        const x = mapX(day);
        return (
          <g key={`x-${day}`}>
            <line x1={x} x2={x} y1={padT} y2={padT + plotH} stroke={theme.grid} strokeWidth={1} />
            <text x={x} y={height - 8} textAnchor="middle" fill={theme.ink3} fontSize={10}>
              {day}d
            </text>
          </g>
        );
      })}

      {/* Reference 1x baseline label when visible */}
      {yOne >= padT && yOne <= padT + plotH && (
        <text x={padL + plotW - 2} y={yOne - 3} textAnchor="end" fill={theme.ink3} fontSize={10}>
          Start (1x)
        </text>
      )}

      {/* Cycle curves */}
      {curves.map((curve) => {
        if (!curve.available) return null;
        const d = buildCyclePathSegments(curve, mapX, mapY);
        if (!d) return null;
        return (
          <path
            key={curve.id}
            d={d}
            fill="none"
            stroke={colorById[curve.id] ?? theme.series[0]}
            strokeWidth={2}
            strokeLinejoin="round"
            data-testid={`wr-cycle-path-${curve.id}`}
          />
        );
      })}

      {/* Plot border */}
      <rect x={padL} y={padT} width={plotW} height={plotH} fill="none" stroke={theme.axis} strokeWidth={1} />
    </svg>
  );
}

export function CycleCompareChart({ data: preloaded, fetchCycles = fetchWarRoomCycles }: CycleCompareChartProps) {
  const [data, setData] = useState<WarRoomCyclesResponse | null>(preloaded ?? null);
  const [loading, setLoading] = useState<boolean>(preloaded == null);
  const [error, setError] = useState<string | null>(null);
  const [layoutMode, setLayoutMode] = useState<LayoutMode>("shared");
  const [hiddenIds, setHiddenIds] = useState<ReadonlySet<string>>(() => new Set());
  const [theme, setTheme] = useState<ChartTheme>(() => resolveChartTheme());

  useEffect(() => subscribeChartTheme(setTheme), []);

  useEffect(() => {
    if (preloaded !== undefined) {
      setData(preloaded);
      setLoading(false);
      return;
    }
    const ctrl = new AbortController();
    setLoading(true);
    setError(null);
    void fetchCycles({ signal: ctrl.signal })
      .then((res) => {
        if (ctrl.signal.aborted) return;
        setData(res);
        setLoading(false);
      })
      .catch((err) => {
        if (ctrl.signal.aborted) return;
        setError(err instanceof Error ? err.message : "Could not load cycle data.");
        setLoading(false);
      });
    return () => ctrl.abort();
  }, [preloaded, fetchCycles]);

  const cycles = data?.cycles ?? [];
  const colorById = useMemo(() => {
    const map: Record<string, string> = {};
    cycles.forEach((c, idx) => {
      map[c.id] = theme.series[idx % theme.series.length];
    });
    return map;
  }, [cycles, theme]);

  const visibleCurves = useMemo(
    () => cycles.filter((c) => !hiddenIds.has(c.id)),
    [cycles, hiddenIds],
  );

  const toggleCycle = (id: string) => {
    setHiddenIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const headingText = data?.heading || CYCLES_HEADING;
  const anyAvailable = visibleCurves.some((c) => c.available);

  return (
    <section className="wr-cycles" aria-label="Cycles beside each other" data-testid="wr-cycles-section">
      <div className="wr-cycles__head">
        <div className="wr-cycles__title-group">
          <h2 className="wr-cycles__heading" data-testid="wr-cycles-heading">
            {headingText}
          </h2>
          <ChartStatus
            health={data?.chart_health ?? null}
            source={data?.price_source.exchange ?? null}
            reason={data?.price_source.unavailable_reason ?? error ?? null}
            testId="wr-cycles-chart-status"
          />
        </div>

        <div className="wr-cycles__controls" role="group" aria-label="Cycle chart layout">
          <button
            type="button"
            className="wr-btn"
            aria-label="Show all cycles in one chart"
            aria-pressed={layoutMode === "shared"}
            data-testid="wr-cycles-layout-shared"
            onClick={() => setLayoutMode("shared")}
          >
            One chart
          </button>
          <button
            type="button"
            className="wr-btn"
            aria-label="Show four small charts, one per cycle"
            aria-pressed={layoutMode === "small"}
            data-testid="wr-cycles-layout-small"
            onClick={() => setLayoutMode("small")}
          >
            Four small charts
          </button>
        </div>
      </div>

      <p className="wr-cycles__meta" data-testid="wr-cycles-meta">
        <span>Days since start on the bottom axis; price multiple on a log side axis.</span>
        {data?.price_source.exchange && (
          <span>
            {" "}Source: <strong>{data.price_source.exchange}</strong>
            {data.price_source.is_fallback ? " (single-source fallback)" : ""}.
          </span>
        )}
      </p>

      {/* Legend & per-cycle visibility / summary */}
      <div className="wr-cycles__legend" data-testid="wr-cycles-legend">
        {cycles.map((c) => {
          const isHidden = hiddenIds.has(c.id);
          const lastValid = [...c.points].reverse().find((p) => p.multiple !== null) ?? null;
          return (
            <button
              key={c.id}
              type="button"
              className={`wr-cycles__chip${isHidden ? " wr-cycles__chip--muted" : ""}`}
              aria-label={`Toggle ${c.label}`}
              aria-pressed={!isHidden}
              data-testid={`wr-cycle-toggle-${c.id}`}
              onClick={() => toggleCycle(c.id)}
            >
              <span
                className="wr-cycles__swatch"
                style={{ backgroundColor: colorById[c.id] }}
                aria-hidden="true"
              />
              <span className="wr-cycles__chip-label">{c.label}</span>
              <span className="wr-cycles__chip-stat">
                {c.available
                  ? `${c.observed_days}d · ${formatMultiple(lastValid?.multiple ?? null)} (start ${formatUsd(c.start_close)})`
                  : c.unavailable_reason ?? "Not available"}
              </span>
            </button>
          );
        })}
      </div>

      {/* Fixed-height plot body to guarantee 0 px layout shift while loading */}
      <div className="wr-cycles__body" data-testid="wr-cycles-body">
        {loading ? (
          <div className="wr-cycles__empty" data-testid="wr-cycles-loading">
            Loading cycles…
          </div>
        ) : error ? (
          <div className="wr-cycles__empty" role="alert" data-testid="wr-cycles-error">
            {error}
          </div>
        ) : !data?.price_source.available ? (
          <div className="wr-cycles__empty" role="status" data-testid="wr-cycles-unavailable">
            {data?.price_source.unavailable_reason ?? "No Bitcoin daily price data stored yet."}
          </div>
        ) : !anyAvailable ? (
          <div className="wr-cycles__empty" data-testid="wr-cycles-none-visible">
            No cycle curves available for the current selection.
          </div>
        ) : layoutMode === "shared" ? (
          <CycleLogSvg
            curves={visibleCurves}
            colorById={colorById}
            theme={theme}
            width={920}
            height={380}
            testId="wr-cycles-svg-shared"
          />
        ) : (
          <div className="wr-cycles__grid" data-testid="wr-cycles-grid">
            {cycles.map((curve) => (
              <div key={curve.id} className="wr-cycles__cell" data-testid={`wr-cycle-cell-${curve.id}`}>
                {curve.available ? (
                  <CycleLogSvg
                    curves={[curve]}
                    colorById={colorById}
                    theme={theme}
                    width={440}
                    height={185}
                    title={`${curve.label} (${curve.start_date} – ${curve.end_date ?? "today"})`}
                    testId={`wr-cycles-svg-${curve.id}`}
                  />
                ) : (
                  <div className="wr-cycles__cell-empty">
                    <strong>{curve.label}</strong>
                    <span>{curve.unavailable_reason ?? "Not available"}</span>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
