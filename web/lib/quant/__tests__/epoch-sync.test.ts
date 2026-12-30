import { describe, expect, it, vi } from "vitest";
import {
  createEpochSync,
  getBrush,
  type EpochSource,
  type FrameScheduler,
} from "@/lib/quant/epoch-sync";
import {
  createEpochSync as legacyCreateEpochSync,
  getBrush as legacyGetBrush,
} from "@/components/pair-trading/shared/epoch-sync";
import {
  EpochSyncProvider,
  subscribeCursor,
  useEpochSync,
  type CursorHandle,
} from "@/components/quant/EpochSyncProvider";
import {
  EpochSyncProvider as LegacyEpochSyncProvider,
  subscribeCursor as legacySubscribeCursor,
  useEpochSync as legacyUseEpochSync,
} from "@/components/pair-trading/shared/EpochSyncProvider";
import { ReadoutStrip, useReadout } from "@/components/quant/ReadoutStrip";
import {
  ReadoutStrip as LegacyReadoutStrip,
  useReadout as legacyUseReadout,
} from "@/components/pair-trading/shared/ReadoutStrip";

function fakeFrames() {
  const queue = new Map<number, () => void>();
  let id = 0;
  const frames: FrameScheduler = {
    request: (cb) => {
      queue.set(++id, cb);
      return id;
    },
    cancel: (n) => {
      queue.delete(n);
    },
  };
  const tick = () => {
    const cbs = [...queue.values()];
    queue.clear();
    cbs.forEach((cb) => cb());
  };
  return { frames, tick, pending: () => queue.size };
}

describe("quant epoch-sync (S3-G1)", () => {
  it("keeps Pair Trading re-exports identical to the new quant modules", () => {
    expect(legacyCreateEpochSync).toBe(createEpochSync);
    expect(legacyGetBrush).toBe(getBrush);
    expect(LegacyEpochSyncProvider).toBe(EpochSyncProvider);
    expect(legacyUseEpochSync).toBe(useEpochSync);
    expect(legacySubscribeCursor).toBe(subscribeCursor);
    expect(LegacyReadoutStrip).toBe(ReadoutStrip);
    expect(legacyUseReadout).toBe(useReadout);
  });

  it("omits brushMs until set, returns null via getBrush, and enforces integer UTC ms", () => {
    const f = fakeFrames();
    const bus = createEpochSync({}, f.frames);
    expect("brushMs" in bus.get()).toBe(false);
    expect(getBrush(bus.get())).toBeNull();

    expect(() => bus.set({ brushMs: [1.5, 2_000] })).toThrow(RangeError);
    expect(() => bus.set({ brushMs: [1_000, Number.NaN] })).toThrow(RangeError);
    expect(() => bus.set({ brushMs: [0, 1e20] })).toThrow(RangeError);
    expect(() => createEpochSync({ brushMs: [0.1, 2_000] })).toThrow(RangeError);

    const start = Date.UTC(2026, 0, 1);
    const end = Date.UTC(2026, 0, 10);
    bus.set({ brushMs: [start, end] });
    expect(bus.get().brushMs).toEqual([start, end]);
    expect(getBrush(bus.get())).toEqual([start, end]);

    bus.set({ brushMs: null });
    expect(bus.get().brushMs).toBeNull();
    expect(getBrush(bus.get())).toBeNull();
  });

  it("passes source as a 2nd argument only when provided", () => {
    const f = fakeFrames();
    const bus = createEpochSync({}, f.frames);
    const seen = vi.fn();
    bus.subscribe(seen);

    bus.set({ cursorMs: 1_000 });
    f.tick();
    expect(seen).toHaveBeenCalledTimes(1);
    expect(seen.mock.calls[0]).toHaveLength(1);
    expect(seen.mock.calls[0][0]).toEqual({
      rangeMs: null,
      cursorMs: 1_000,
      anchorMs: null,
      asofMs: null,
    });

    bus.set({ cursorMs: 2_000 }, "pointer");
    f.tick();
    expect(seen).toHaveBeenCalledTimes(2);
    expect(seen.mock.calls[1]).toEqual([
      { rangeMs: null, cursorMs: 2_000, anchorMs: null, asofMs: null },
      "pointer",
    ]);
  });

  it("echo guard terminates feedback loops after 1 flush when an island publishes its own cursor", () => {
    const f = fakeFrames();
    const bus = createEpochSync({}, f.frames);

    const islandASetCursor = vi.fn((ms: number | null) => {
      // Simulate an island whose setCursor would echo back onto the bus if called
      bus.set({ cursorMs: ms }, "island:a");
    });
    const islandBSetCursor = vi.fn((ms: number | null) => {
      bus.set({ cursorMs: ms }, "island:b");
    });

    const handleA = { current: Object.assign(() => {}, { setCursor: islandASetCursor }) as CursorHandle };
    const handleB = { current: Object.assign(() => {}, { setCursor: islandBSetCursor }) as CursorHandle };

    const offA = subscribeCursor(bus, handleA, "island:a");
    const offB = subscribeCursor(bus, handleB, "island:b");

    // Island A moves cursor -> only Island B receives it; B's echo does not re-trigger A or B
    bus.set({ cursorMs: 5_000 }, "island:a" satisfies EpochSource);
    let flushes = 0;
    while (f.pending() > 0 && flushes < 10) {
      flushes += 1;
      f.tick();
    }

    expect(islandASetCursor).not.toHaveBeenCalled();
    expect(islandBSetCursor).toHaveBeenCalledTimes(1);
    expect(islandBSetCursor).toHaveBeenCalledWith(5_000);
    // At most 2 ticks (A's flush -> B echoes -> B's flush is ignored by both because cursorMs unchanged / selfSource)
    expect(flushes).toBeLessThanOrEqual(2);
    expect(f.pending()).toBe(0);

    offA();
    offB();
  });

  it("delivers cursor updates when two different sources or an unsourced caller act in the same frame (F1)", () => {
    const f = fakeFrames();
    const bus = createEpochSync({}, f.frames);

    const setA = vi.fn();
    const setB = vi.fn();
    const offA = subscribeCursor(bus, { current: Object.assign(() => {}, { setCursor: setA }) }, "island:a");
    const offB = subscribeCursor(bus, { current: Object.assign(() => {}, { setCursor: setB }) }, "island:b");

    // Example 1: island:a sets cursor, island:b sets anchor in the same frame -> island:b must still receive 5000
    bus.set({ cursorMs: 5_000 }, "island:a");
    bus.set({ anchorMs: 1 }, "island:b");
    f.tick();
    expect(setB).toHaveBeenCalledTimes(1);
    expect(setB).toHaveBeenCalledWith(5_000);

    // Example 2: island:a sets 1000, then unsourced caller sets 2000 in the same frame -> island:a must receive 2000
    setA.mockClear();
    bus.set({ cursorMs: 1_000 }, "island:a");
    bus.set({ cursorMs: 2_000 });
    f.tick();
    expect(setA).toHaveBeenCalledTimes(1);
    expect(setA).toHaveBeenCalledWith(2_000);

    offA();
    offB();
  });

  it("terminates after at most 2 flushes when two echoing islands set in the same frame", () => {
    const f = fakeFrames();
    const bus = createEpochSync({}, f.frames);

    const setA = vi.fn((ms: number | null) => {
      bus.set({ cursorMs: ms }, "island:a");
    });
    const setB = vi.fn((ms: number | null) => {
      bus.set({ cursorMs: ms }, "island:b");
    });

    const offA = subscribeCursor(bus, { current: Object.assign(() => {}, { setCursor: setA }) }, "island:a");
    const offB = subscribeCursor(bus, { current: Object.assign(() => {}, { setCursor: setB }) }, "island:b");

    bus.set({ cursorMs: 7_000 }, "island:a");
    bus.set({ anchorMs: 2 }, "island:b");
    let flushes = 0;
    while (f.pending() > 0 && flushes < 10) {
      flushes += 1;
      f.tick();
    }

    expect(flushes).toBeLessThanOrEqual(2);
    expect(f.pending()).toBe(0);
    expect(setB).toHaveBeenCalledWith(7_000);

    offA();
    offB();
  });
});
