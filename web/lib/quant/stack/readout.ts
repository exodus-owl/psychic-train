/**
 * Anti-lookahead readout lookup and formatting on unsnapped server arrays
 * (Step 3 PR 2, S3-G3).
 */

import { formatNumber } from "@/lib/format";
import { isUnfinishedWeekBar } from "@/lib/quant/stack/response";

/**
 * Exact binary search on ascending `timestampsMs`:
 * returns the greatest index `i` with `timestampsMs[i] <= cursorMs`, or `null` if none exists.
 * Never returns a point after `cursorMs` and never interpolates.
 */
export function lastAtOrBefore(timestampsMs: readonly number[], cursorMs: number): number | null {
  let lo = 0;
  let hi = timestampsMs.length - 1;
  let best = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >>> 1;
    if (timestampsMs[mid] <= cursorMs) {
      best = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  return best === -1 ? null : best;
}

function pad2(n: number): string {
  return n < 10 ? `0${n}` : String(n);
}

/** Fixed UTC timestamp format: `"YYYY-MM-DD HH:MM UTC"`. */
export function formatUtcTimestamp(ms: number): string {
  const d = new Date(ms);
  return `${d.getUTCFullYear()}-${pad2(d.getUTCMonth() + 1)}-${pad2(d.getUTCDate())} ${pad2(d.getUTCHours())}:${pad2(d.getUTCMinutes())} UTC`;
}

function formatStaleAge(ageMs: number): string {
  const mins = Math.floor(ageMs / 60_000);
  if (mins < 60) return `${mins}m old`;
  const hours = Math.floor(ageMs / 3_600_000);
  if (hours < 48) return `${hours}h old`;
  const days = Math.floor(ageMs / 86_400_000);
  return `${days}d old`;
}

export interface ReadoutInput {
  timestampsMs: readonly number[];
  values: readonly (number | null)[];
  asOfDates?: readonly (string | null)[];
  unit?: string;
  nativeStepMs: number | null;
  cadence?: string;
  cursorMs: number;
  referenceMs: number;
}

export interface ReadoutEntry {
  index: number | null;
  valueText: string;
  timestampUtc: string | null;
  asOfText: string | null;
  staleText: string | null;
  unfinishedWeek: boolean;
  note: string | null;
}

function formatReadoutNumber(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "No data";
  if (value !== 0 && Math.abs(value) < 1) {
    return new Intl.NumberFormat("en-US", { maximumSignificantDigits: 4 }).format(value);
  }
  return formatNumber(value, { maxDecimals: 4, fallback: "No data" });
}

export function formatReadoutEntry(input: ReadoutInput): ReadoutEntry {
  const idx = lastAtOrBefore(input.timestampsMs, input.cursorMs);
  if (idx === null) {
    return {
      index: null,
      valueText: "No data",
      timestampUtc: null,
      asOfText: null,
      staleText: null,
      unfinishedWeek: false,
      note: null,
    };
  }

  const ts = input.timestampsMs[idx];
  const rawVal = input.values[idx];
  const formattedNum = formatReadoutNumber(rawVal);
  const valueText =
    formattedNum === "No data" || !input.unit ? formattedNum : `${formattedNum} ${input.unit}`;

  const rawAsOf = input.asOfDates?.[idx] ?? null;
  let asOfText: string | null = null;
  if (rawAsOf) {
    const parsed = Date.parse(rawAsOf);
    asOfText = Number.isFinite(parsed) ? `known ${formatUtcTimestamp(parsed)}` : `known ${rawAsOf}`;
  }

  const ageMs = input.cursorMs - ts;
  const staleText =
    input.nativeStepMs !== null && input.nativeStepMs > 0 && ageMs > 2 * input.nativeStepMs
      ? formatStaleAge(ageMs)
      : null;

  const unfinishedWeek =
    input.cadence === "1w" && idx === input.timestampsMs.length - 1 && isUnfinishedWeekBar(ts, input.referenceMs);

  return {
    index: idx,
    valueText,
    timestampUtc: formatUtcTimestamp(ts),
    asOfText,
    staleText,
    unfinishedWeek,
    note: unfinishedWeek ? "unfinished week" : null,
  };
}
