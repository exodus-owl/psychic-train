import type { PerpPaneLine } from "./island-loader";

export type PerpRangePreset = "3m" | "6m" | "1y" | "2y" | "all";
const PRESET_DAYS: Record<Exclude<PerpRangePreset, "all">, number> = {
  "3m": 90, "6m": 180, "1y": 365, "2y": 730,
};
const VALUE_FORMAT = new Intl.NumberFormat("en-US", { maximumSignificantDigits: 8 });

/** Trailing daily observations, inclusive; the default year is 365 grid days. */
export function perpPresetWindow(length: number, preset: PerpRangePreset): { from: number; to: number } {
  return {
    from: preset === "all" ? 0 : Math.max(0, length - PRESET_DAYS[preset]),
    to: Math.max(0, length - 1),
  };
}

/** API units are displayed separately: never silently turn a ratio into percent. */
export function formatPerpValue(value: number | null | undefined): string {
  return typeof value === "number" && Number.isFinite(value) ? VALUE_FORMAT.format(value) : "no data";
}

const COMPACT_AXIS = new Intl.NumberFormat("en-US", { notation: "compact", maximumSignificantDigits: 2 });
const COMPACT_WIDE_AXIS = new Intl.NumberFormat("en-US", { notation: "compact", maximumSignificantDigits: 4 });

/** Decimal places for funding/rv10 y-axis ticks so adjacent ticks never collide when zoomed in. */
export function perpAxisDecimals(id: string, narrow: boolean, step: number): number {
  const base = id === "funding" ? (narrow ? 2 : 3) : 0;
  const stepPct = Math.abs(step) * 100;
  if (!(stepPct > 0) || !Number.isFinite(stepPct)) return base;
  return Math.max(base, Math.ceil(-Math.log10(stepPct)));
}

/** Format a perp pane y-axis tick value using the pane's unit and current tick spacing. */
export function formatPerpAxisTick(value: number, id: string, narrow: boolean, step: number): string {
  if (id === "funding" || id === "rv10") {
    const decimals = perpAxisDecimals(id, narrow, step);
    const pct = value * 100;
    const factor = 10 ** decimals;
    const rounded = Math.round(pct * factor) / factor;
    return `${(rounded === 0 ? 0 : pct).toFixed(decimals)}%`;
  }
  if (value !== 0 && Math.abs(value) < 0.001) {
    return value.toExponential(narrow ? 1 : 3).replace("e+", "e");
  }
  return (narrow ? COMPACT_AXIS : COMPACT_WIDE_AXIS).format(value);
}

/** Missing flags, not null/awaiting/not-started days, define the gap attribute. */
export function perpGapDates(gridDates: readonly string[], lines: readonly PerpPaneLine[]): string[] {
  return gridDates.filter((_, index) => lines.some(line => line.missing[index]));
}
