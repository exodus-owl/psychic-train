/**
 * Pure linear draw-grid step selection and coordinate mapping
 * (Step 3 PR 2, R1 grid step word-for-word, C3 coordinate mapping).
 */

/** Monday 1970-01-05 00:00:00 UTC in seconds. */
export const GRID_ORIGIN_SEC = 345_600;

const DAY_SEC = 86_400;
const NICE_SUBDAY_STEPS_SEC: readonly number[] = [
  43_200,
  28_800,
  21_600,
  14_400,
  10_800,
  7_200,
  3_600,
];

/**
 * R1 grid step rule:
 * - `sMinMs`: smallest distance between two drawn points of one series (`native_step_ms`, or `bucket_ms / 2` when decimated).
 * - `g_raw = (to_ms - from_ms) / (4 * viewport_px - 1)`.
 * - `g` is the largest nice step (3600, 7200, 10800, 14400, 21600, 28800, 43200 s, or whole numbers of days)
 *   that is <= `s_min` and >= `g_raw`.
 * - If none exists, `s_min` rounded down to a whole second.
 * - Only when `s_min < g_raw` (caller disabled decimation) does `g_raw` rounded up to a whole second win.
 */
export function chooseGridStepSec(
  sMinMs: number,
  fromMs: number,
  toMs: number,
  viewportPx: number,
): number {
  const spanMs = Math.max(1_000, toMs - fromMs);
  const gRawMs = spanMs / Math.max(1, 4 * viewportPx - 1);

  if (sMinMs < gRawMs) {
    return Math.max(1, Math.ceil(gRawMs / 1000));
  }

  // Try whole numbers of days first (largest integer days <= sMinMs)
  const maxDays = Math.floor(sMinMs / (DAY_SEC * 1000));
  if (maxDays >= 1 && maxDays * DAY_SEC * 1000 >= gRawMs) {
    return maxDays * DAY_SEC;
  }

  // Try nice sub-day steps from largest to smallest
  for (const stepSec of NICE_SUBDAY_STEPS_SEC) {
    const stepMs = stepSec * 1000;
    if (stepMs <= sMinMs && stepMs >= gRawMs) {
      return stepSec;
    }
  }

  // Fallback: s_min rounded down to a whole second
  return Math.max(1, Math.floor(sMinMs / 1000));
}

/** Snap a UTC ms timestamp to the nearest grid slot (in integer UTC seconds) counted from GRID_ORIGIN_SEC. */
export function snapToGridSec(ms: number, stepSec: number): number {
  const idx = Math.round((ms / 1000 - GRID_ORIGIN_SEC) / stepSec);
  return GRID_ORIGIN_SEC + idx * stepSec;
}

/** Build the ordered regular grid slots (in integer UTC seconds) covering [fromMs, toMs] and optional extra snapped bounds. */
export function buildGridSlotsSec(
  fromMs: number,
  toMs: number,
  stepSec: number,
  minSnappedSec?: number,
  maxSnappedSec?: number,
): number[] {
  let firstIdx = Math.ceil((fromMs / 1000 - GRID_ORIGIN_SEC) / stepSec);
  let lastIdx = Math.floor((toMs / 1000 - GRID_ORIGIN_SEC) / stepSec);
  if (minSnappedSec !== undefined) {
    const minIdx = Math.round((minSnappedSec - GRID_ORIGIN_SEC) / stepSec);
    if (minIdx < firstIdx) firstIdx = minIdx;
  }
  if (maxSnappedSec !== undefined) {
    const maxIdx = Math.round((maxSnappedSec - GRID_ORIGIN_SEC) / stepSec);
    if (maxIdx > lastIdx) lastIdx = maxIdx;
  }
  if (lastIdx < firstIdx) return [];
  const count = lastIdx - firstIdx + 1;
  const out = new Array<number>(count);
  for (let i = 0; i < count; i++) {
    out[i] = GRID_ORIGIN_SEC + (firstIdx + i) * stepSec;
  }
  return out;
}

export interface GridCoordinateMapper {
  readonly timeToX: (ms: number) => number | null;
  readonly xToTime: (px: number) => number | null;
}

/**
 * C3 exact linear coordinate mapper:
 * `x0 = logicalToCoordinate(0)`, `dx = logicalToCoordinate(1) - x0`.
 * `x = x0 + index * dx` and `index = (x - x0) / dx`.
 * Returns `null` when `x0` or `x1` is `null` or `dx === 0` (never `NaN`, `Infinity`, or `?? 0`).
 */
export function createGridCoordinateMapper(
  firstSlotSec: number,
  stepSec: number,
  logicalToCoordinate: (logicalIndex: number) => number | null,
): GridCoordinateMapper {
  function readAxis(): { x0: number; dx: number } | null {
    const x0 = logicalToCoordinate(0);
    const x1 = logicalToCoordinate(1);
    if (x0 === null || x1 === null || !Number.isFinite(x0) || !Number.isFinite(x1)) {
      return null;
    }
    const dx = x1 - x0;
    if (!Number.isFinite(dx) || dx === 0) return null;
    return { x0, dx };
  }

  return {
    timeToX(ms: number): number | null {
      const axis = readAxis();
      if (!axis) return null;
      const index = (ms / 1000 - firstSlotSec) / stepSec;
      return axis.x0 + index * axis.dx;
    },
    xToTime(px: number): number | null {
      const axis = readAxis();
      if (!axis) return null;
      const index = (px - axis.x0) / axis.dx;
      return (firstSlotSec + index * stepSec) * 1000;
    },
  };
}
