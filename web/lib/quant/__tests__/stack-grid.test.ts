import { describe, expect, it } from "vitest";
import {
  buildGridSlotsSec,
  chooseGridStepSec,
  createGridCoordinateMapper,
  GRID_ORIGIN_SEC,
} from "@/lib/quant/stack/grid";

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

describe("stack/grid (R1 grid step & C3 coordinate mapping)", () => {
  it("resolves Claude's R1 counterexample: 1440px, 6466d daily decimated to 5d buckets -> 2d step (no collisions)", () => {
    const dayMs = 86_400_000;
    const fromMs = Date.UTC(2009, 0, 1);
    const toMs = fromMs + 6466 * dayMs;
    const sMinMs = 2.5 * dayMs; // bucket_ms / 2 for 5-day Min-Max buckets
    const gSec = chooseGridStepSec(sMinMs, fromMs, toMs, 1440);
    expect(gSec).toBe(2 * 86_400); // 2 days, NOT 3 days
    const slots = buildGridSlotsSec(fromMs, toMs, gSec);
    expect(slots.length).toBeLessThanOrEqual(4 * 1440);
    expect((slots[0] - GRID_ORIGIN_SEC) % gSec).toBe(0);
  });

  it("picks nice steps <= s_min and >= g_raw, falls back to floor(s_min), and only uses ceil(g_raw) when s_min < g_raw", () => {
    // s_min = 4h, g_raw < 4h -> 14400s
    expect(chooseGridStepSec(4 * 3_600_000, 0, 30 * 86_400_000, 1440)).toBe(14_400);
    // s_min = 15m (900s), no nice step <= 900s -> floor(s_min) = 900s
    expect(chooseGridStepSec(900_000, 0, 10 * 86_400_000, 1440)).toBe(900);
    // s_min = 60s < g_raw (e.g. caller disabled decimation over 1 year at 1000px: g_raw ~= 7895s) -> ceil(g_raw)
    const from = Date.UTC(2025, 0, 1);
    const to = Date.UTC(2026, 0, 1);
    const expected = Math.ceil((to - from) / (4 * 1000 - 1) / 1000);
    expect(chooseGridStepSec(60_000, from, to, 1000)).toBe(expected);
  });

  it("guards null logical coordinates and dx === 0 (C3, never NaN or 0)", () => {
    const nullMapper = createGridCoordinateMapper(GRID_ORIGIN_SEC, 3600, () => null);
    expect(nullMapper.timeToX(Date.UTC(2026, 0, 1))).toBeNull();
    expect(nullMapper.xToTime(200)).toBeNull();

    const zeroDxMapper = createGridCoordinateMapper(GRID_ORIGIN_SEC, 3600, () => 42);
    expect(zeroDxMapper.timeToX(Date.UTC(2026, 0, 1))).toBeNull();
    expect(zeroDxMapper.xToTime(42)).toBeNull();
  });

  it("maps 500 seeded times (off-grid, 10y before first bar, 1y after last bar) within 1 px across 3 zoom levels", () => {
    const rand = mulberry32(20261230);
    const firstSlotSec = Math.floor(Date.UTC(2020, 0, 1) / 1000);
    const stepSec = 3600;
    const lastBarMs = Date.UTC(2026, 11, 30);
    const tenYearsBeforeMs = Date.UTC(2010, 0, 1);
    const oneYearAfterMs = Date.UTC(2027, 11, 30);

    const zooms = [
      { x0: 120, dx: 0.25 },
      { x0: -4000, dx: 4.5 },
      { x0: 50, dx: 18.0 },
    ];

    for (const { x0, dx } of zooms) {
      const mapper = createGridCoordinateMapper(firstSlotSec, stepSec, (logical) => x0 + logical * dx);
      for (let i = 0; i < 500; i++) {
        // Mix off-grid interior, 10y before first bar, and 1y after last bar (extend_right)
        const mode = i % 3;
        const tMs =
          mode === 0
            ? tenYearsBeforeMs + Math.floor(rand() * (firstSlotSec * 1000 - tenYearsBeforeMs))
            : mode === 1
              ? firstSlotSec * 1000 + Math.floor(rand() * (lastBarMs - firstSlotSec * 1000))
              : lastBarMs + Math.floor(rand() * (oneYearAfterMs - lastBarMs));

        const x = mapper.timeToX(tMs);
        expect(x).not.toBeNull();
        const backMs = mapper.xToTime(x!);
        expect(backMs).not.toBeNull();
        const backX = mapper.timeToX(backMs!);
        expect(Math.abs(backX! - x!)).toBeLessThan(1e-6);
        expect(Math.abs(backMs! - tMs)).toBeLessThan(1); // sub-millisecond exactness
      }
    }
  });
});
