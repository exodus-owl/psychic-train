import { describe, expect, it } from "vitest";
import {
  formatReadoutEntry,
  formatUtcTimestamp,
  lastAtOrBefore,
} from "@/lib/quant/stack/readout";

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

describe("stack/readout (S3-G3 anti-lookahead)", () => {
  it("never looks ahead across 500 seeded random irregular-cadence cases", () => {
    const rand = mulberry32(998877);
    for (let trial = 0; trial < 500; trial++) {
      const len = 1 + Math.floor(rand() * 40);
      const timestamps: number[] = [];
      let t = Date.UTC(2025, 0, 1);
      for (let i = 0; i < len; i++) {
        t += (1 + Math.floor(rand() * 100)) * 60_000;
        timestamps.push(t);
      }

      // Probe before first, on exact point, halfway between points, 1ms before next point, after last
      const probes = [
        timestamps[0] - 1,
        timestamps[0],
        timestamps[len - 1] + 500_000,
        timestamps[Math.floor(rand() * len)] + 1,
        timestamps[Math.max(0, Math.floor(rand() * len))] - 1,
      ];

      for (const cursor of probes) {
        const idx = lastAtOrBefore(timestamps, cursor);
        if (cursor < timestamps[0]) {
          expect(idx).toBeNull();
        } else {
          expect(idx).not.toBeNull();
          expect(timestamps[idx!]).toBeLessThanOrEqual(cursor);
          if (idx! + 1 < len) {
            expect(timestamps[idx! + 1]).toBeGreaterThan(cursor);
          }
        }
      }
    }
  });

  it("formats value, unit, UTC timestamp, as_of_date, unfinished-week note, and staleness phrase", () => {
    const hour = 3_600_000;
    const t0 = Date.UTC(2026, 11, 28, 0, 0); // Monday
    const t1 = t0 + hour;

    expect(formatUtcTimestamp(t0)).toBe("2026-12-28 00:00 UTC");

    // Stale cursor (4h after t1 on 1h series: 4h > 2 * 1h)
    const entry = formatReadoutEntry({
      timestampsMs: [t0, t1],
      values: [95_123.456, 96_500.5],
      asOfDates: ["2026-12-28T00:01:00Z", "2026-12-28T01:01:00Z"],
      unit: "USD",
      nativeStepMs: hour,
      cadence: "1h",
      cursorMs: t1 + 4 * hour,
      referenceMs: t1 + 5 * hour,
    });
    expect(entry.index).toBe(1);
    expect(entry.valueText).toBe("96,500.5 USD");
    expect(entry.timestampUtc).toBe("2026-12-28 01:00 UTC");
    expect(entry.asOfText).toBe("known 2026-12-28 01:01 UTC");
    expect(entry.staleText).toBe("4h old");
    expect(entry.unfinishedWeek).toBe(false);

    // Unfinished weekly bar
    const weekly = formatReadoutEntry({
      timestampsMs: [t0],
      values: [96_500],
      asOfDates: [null],
      unit: "USD",
      nativeStepMs: 7 * 24 * hour,
      cadence: "1w",
      cursorMs: t0 + 2 * 24 * hour,
      referenceMs: t0 + 2 * 24 * hour,
    });
    expect(weekly.unfinishedWeek).toBe(true);
    expect(weekly.note).toBe("unfinished week");
    expect(weekly.staleText).toBeNull();

    // Cursor before first point
    const before = formatReadoutEntry({
      timestampsMs: [t0],
      values: [96_500],
      asOfDates: [null],
      unit: "USD",
      nativeStepMs: hour,
      cadence: "1h",
      cursorMs: t0 - 1,
      referenceMs: t0 + hour,
    });
    expect(before.index).toBeNull();
    expect(before.valueText).toBe("No data");
  });

  it("formats sub-1 values with 4 significant digits so funding rates never collapse to 0 (F4)", () => {
    const t0 = Date.UTC(2026, 11, 28, 0, 0);
    const fmt = (v: number) =>
      formatReadoutEntry({
        timestampsMs: [t0],
        values: [v],
        unit: "fraction",
        nativeStepMs: 3_600_000,
        cursorMs: t0,
        referenceMs: t0,
      }).valueText;

    expect(fmt(0.0000125)).toBe("0.0000125 fraction");
    expect(fmt(-0.00003)).toBe("-0.00003 fraction");
    expect(fmt(0)).toBe("0 fraction");
    expect(fmt(65432.1)).toBe("65,432.1 fraction");
  });
});
