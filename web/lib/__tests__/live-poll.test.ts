import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FreshnessPoller, LivePoller, POLL_INTERVAL_MS, RETRY_FIRST_FAILURE_MS } from "@/lib/live-poll";
import type { FreshnessSummaryResponse } from "@/lib/types/freshness";
import type { RefreshStatus } from "@/lib/types/refresh";

const SERVER = Date.UTC(2026, 9, 3, 12, 3);

function status(overrides: Partial<RefreshStatus> = {}): RefreshStatus {
  return {
    running: true,
    disabled_reason: null,
    interval_seconds: 900,
    last_tick_started: "2026-10-03T12:00:00Z",
    last_tick_finished: "2026-10-03T12:01:00Z",
    last_tick_ok: 10,
    last_tick_failed: 0,
    next_tick_at: "2026-10-03T12:15:00Z",
    queue_depth: 0,
    backoff_seconds: 0,
    server_time: "2026-10-03T12:03:00Z",
    ...overrides,
  };
}

let visibility: DocumentVisibilityState = "visible";
let monoNow = 0;
const mono = () => monoNow;

function setVisibility(next: DocumentVisibilityState) {
  visibility = next;
  document.dispatchEvent(new Event("visibilitychange"));
}

async function advance(ms: number) {
  monoNow += ms;
  await vi.advanceTimersByTimeAsync(ms);
}

beforeEach(() => {
  vi.useFakeTimers();
  visibility = "visible";
  monoNow = 0;
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => visibility });
});

afterEach(() => {
  vi.useRealTimers();
});

describe("live-poll", () => {
  it("runs the first check at once and the next 60 s after the previous one settles", async () => {
    let release: (() => void) | null = null;
    const fetchStatus = vi.fn(
      () =>
        new Promise<RefreshStatus>((resolve) => {
          release = () => resolve(status());
        }),
    );
    const poller = new LivePoller({ fetchStatus, mono });
    poller.start();
    expect(fetchStatus).toHaveBeenCalledTimes(1);

    // The first answer takes 5 s; the next check is 60 s after THAT.
    await advance(5_000);
    release!();
    await advance(0);
    await advance(POLL_INTERVAL_MS - 1);
    expect(fetchStatus).toHaveBeenCalledTimes(1);
    await advance(1);
    expect(fetchStatus).toHaveBeenCalledTimes(2);
    poller.stop();
  });

  it("never overlaps: a never-resolving check blocks the next until the 10 s abort", async () => {
    const fetchStatus = vi.fn(() => new Promise<RefreshStatus>(() => {}));
    const poller = new LivePoller({ fetchStatus, mono });
    poller.start();
    poller.checkNow();
    await advance(9_999);
    expect(fetchStatus).toHaveBeenCalledTimes(1);
    await advance(1);
    // First failure stays out of "failed" and retries quickly after 5 s.
    expect(poller.getStatus()).toMatchObject({ phase: "waiting", failures: 1 });
    await advance(RETRY_FIRST_FAILURE_MS - 1);
    expect(fetchStatus).toHaveBeenCalledTimes(1);
    await advance(1);
    expect(fetchStatus).toHaveBeenCalledTimes(2);
    // Second consecutive timeout enters "failed" and backs off to 120 s.
    await advance(10_000);
    expect(poller.getStatus()).toMatchObject({ phase: "failed", failures: 2 });
    await advance(119_999);
    expect(fetchStatus).toHaveBeenCalledTimes(2);
    await advance(1);
    expect(fetchStatus).toHaveBeenCalledTimes(3);
    poller.stop();
  });

  it("hidden, also when started hidden: nothing runs for 10 min and a hidden abort changes no snapshot", async () => {
    visibility = "hidden";
    const fetchStatus = vi.fn(async () => status());
    const hiddenStart = new LivePoller({ fetchStatus, mono });
    hiddenStart.start();
    await advance(600_000);
    expect(fetchStatus).not.toHaveBeenCalled();
    hiddenStart.stop();

    visibility = "visible";
    const slow = vi.fn(() => new Promise<RefreshStatus>(() => {}));
    const poller = new LivePoller({ fetchStatus: slow, mono });
    poller.start();
    const before = [poller.getData(), poller.getStatus(), poller.getClock()];
    setVisibility("hidden");
    await advance(600_000);
    expect(slow).toHaveBeenCalledTimes(1);
    expect([poller.getData(), poller.getStatus(), poller.getClock()]).toEqual(before);
    expect(poller.getData()).toBe(before[0]);
    expect(poller.getStatus()).toBe(before[1]);
    expect(poller.getStatus().phase).toBe("waiting");
    poller.stop();
  });

  it("turning visible runs one check at once", async () => {
    const fetchStatus = vi.fn(async () => status());
    const poller = new LivePoller({ fetchStatus, mono });
    poller.start();
    await advance(0);
    setVisibility("hidden");
    await advance(300_000);
    expect(fetchStatus).toHaveBeenCalledTimes(1);
    setVisibility("visible");
    expect(fetchStatus).toHaveBeenCalledTimes(2);
    await advance(0);
    expect(fetchStatus).toHaveBeenCalledTimes(2);
    await advance(POLL_INTERVAL_MS);
    expect(fetchStatus).toHaveBeenCalledTimes(3);
    poller.stop();
  });

  it("waits 5 s after first failure, then 120, 240, 300, 300 s after consecutive failures and 60 s after a success", async () => {
    let fail = true;
    const fetchStatus = vi.fn(async () => {
      if (fail) throw new Error("down");
      return status();
    });
    const poller = new LivePoller({ fetchStatus, mono });
    poller.start();
    await advance(0);
    expect(poller.getStatus()).toMatchObject({ phase: "waiting", failures: 1 });
    for (const wait of [RETRY_FIRST_FAILURE_MS, 120_000, 240_000, 300_000, 300_000]) {
      const calls = fetchStatus.mock.calls.length;
      await advance(wait - 1);
      expect(fetchStatus).toHaveBeenCalledTimes(calls);
      if (wait === 300_000 && calls === 5) fail = false;
      await advance(1);
      expect(fetchStatus).toHaveBeenCalledTimes(calls + 1);
      if (calls === 1) expect(poller.getStatus()).toMatchObject({ phase: "failed", failures: 2 });
    }
    expect(poller.getStatus()).toMatchObject({ phase: "ok", failures: 0 });
    await advance(POLL_INTERVAL_MS - 1);
    expect(fetchStatus).toHaveBeenCalledTimes(6);
    await advance(1);
    expect(fetchStatus).toHaveBeenCalledTimes(7);
    poller.stop();
  });

  it("a single failure keeps lastGood and ok phase, retries in 5 s, and a null server_time succeeds without syncing the clock", async () => {
    const answers: (RefreshStatus | Error)[] = [status(), new Error("down"), status({ server_time: null })];
    const fetchStatus = vi.fn(async () => {
      const next = answers.shift()!;
      if (next instanceof Error) throw next;
      return next;
    });
    const poller = new LivePoller({ fetchStatus, mono });
    poller.start();
    await advance(0);
    const good = poller.getStatus().lastGood;
    expect(good?.serverMs).toBe(SERVER);

    await advance(POLL_INTERVAL_MS);
    expect(poller.getStatus()).toMatchObject({ phase: "ok", failures: 1 });
    expect(poller.getStatus().lastGood).toBe(good);

    await advance(RETRY_FIRST_FAILURE_MS);
    expect(poller.getStatus().phase).toBe("ok");
    expect(poller.getStatus().failures).toBe(0);
    expect(poller.getStatus().lastGood?.status.server_time).toBeNull();
    expect(poller.getStatus().lastGood?.serverMs).toBe(SERVER);
    // Still the clock of the first answer, run on by monotonic time.
    expect(poller.serverNowMs()).toBe(SERVER + POLL_INTERVAL_MS + RETRY_FIRST_FAILURE_MS);

    // A poller whose only answer had no clock has none at all.
    const clockless = new LivePoller({ fetchStatus: async () => status({ server_time: null }), mono });
    clockless.start();
    await advance(0);
    expect(clockless.getStatus().phase).toBe("ok");
    expect(clockless.getStatus().lastGood?.serverMs).toBeNull();
    expect(clockless.getClock().nowMs).toBeNull();
    clockless.stop();
    poller.stop();
  });

  it("serverNowMs is the last server instant plus monotonic elapsed, whatever the system clock", async () => {
    const poller = new LivePoller({ fetchStatus: async () => status(), mono });
    poller.start();
    await advance(0);
    expect(poller.serverNowMs()).toBe(SERVER);
    vi.setSystemTime(new Date(Date.UTC(2001, 0, 1)));
    monoNow += 45_000;
    expect(poller.serverNowMs()).toBe(SERVER + 45_000);
    // The 30 s ticker publishes it.
    await advance(30_000);
    expect(poller.getClock().nowMs).toBe(SERVER + 75_000);
    poller.stop();
  });

  it("re-syncs the clock on every success", async () => {
    const times = ["2026-10-03T12:03:00Z", "2026-10-03T12:10:00Z"];
    const poller = new LivePoller({ fetchStatus: async () => status({ server_time: times.shift() ?? null }), mono });
    poller.start();
    await advance(0);
    expect(poller.getClock().nowMs).toBe(SERVER);
    await advance(POLL_INTERVAL_MS);
    // The server says 12:10, not 12:03 + 60 s: its own clock wins.
    expect(poller.serverNowMs()).toBe(Date.UTC(2026, 9, 3, 12, 10));
    expect(poller.getClock().nowMs).toBe(Date.UTC(2026, 9, 3, 12, 10));
    poller.stop();
  });

  it("dataVersion rises only on a changed last_tick_finished or a running flip, and on every success when not running", async () => {
    const answers = [
      status(),
      status({ server_time: "2026-10-03T12:04:00Z", queue_depth: 3 }),
      status({ last_tick_finished: "2026-10-03T12:16:00Z" }),
      status({ last_tick_finished: "2026-10-03T12:16:00Z", running: false, disabled_reason: "stopped" }),
      status({ last_tick_finished: "2026-10-03T12:16:00Z", running: false, disabled_reason: "stopped" }),
    ];
    const poller = new LivePoller({ fetchStatus: async () => answers.shift()!, mono });
    poller.start();
    await advance(0);
    expect(poller.getData().dataVersion).toBe(0); // the baseline
    await advance(POLL_INTERVAL_MS);
    expect(poller.getData().dataVersion).toBe(0); // only volatile fields moved
    await advance(POLL_INTERVAL_MS);
    expect(poller.getData().dataVersion).toBe(1);
    await advance(POLL_INTERVAL_MS);
    expect(poller.getData().dataVersion).toBe(2);
    await advance(POLL_INTERVAL_MS);
    expect(poller.getData().dataVersion).toBe(3); // not running: every success
    poller.stop();
  });

  it("tick rises after each settled check except the first", async () => {
    let n = 0;
    const poller = new LivePoller({
      fetchStatus: async () => {
        n += 1;
        if (n === 2) throw new Error("down");
        return status();
      },
      mono,
    });
    const listener = vi.fn();
    poller.subscribe(listener);
    poller.start();
    await advance(0);
    expect(poller.getData().tick).toBe(0);
    await advance(POLL_INTERVAL_MS);
    expect(poller.getData().tick).toBe(1); // a failed check settles too
    await advance(RETRY_FIRST_FAILURE_MS);
    expect(poller.getData().tick).toBe(2);
    expect(listener).toHaveBeenCalled();
    poller.stop();
  });

  it("stop() mid-check leaves no timer, listener or failure, and start() works again", async () => {
    const removeSpy = vi.spyOn(document, "removeEventListener");
    const addSpy = vi.spyOn(document, "addEventListener");
    let resolveFirst: ((s: RefreshStatus) => void) | null = null;
    const fetchStatus = vi.fn((signal: AbortSignal) => {
      if (!resolveFirst) {
        return new Promise<RefreshStatus>((resolve) => {
          resolveFirst = resolve;
          void signal;
        });
      }
      return Promise.resolve(status());
    });
    const poller = new LivePoller({ fetchStatus, mono });
    poller.start();
    poller.start(); // idempotent
    expect(fetchStatus).toHaveBeenCalledTimes(1);
    expect(addSpy.mock.calls.filter((c) => c[0] === "visibilitychange")).toHaveLength(1);
    const before = poller.getStatus();
    poller.stop();
    expect(vi.getTimerCount()).toBe(0);
    expect(removeSpy.mock.calls.filter((c) => c[0] === "visibilitychange")).toHaveLength(1);
    resolveFirst!(status());
    await advance(600_000);
    expect(poller.getStatus()).toBe(before);
    expect(poller.getStatus().failures).toBe(0);
    expect(fetchStatus).toHaveBeenCalledTimes(1);

    poller.start();
    expect(fetchStatus).toHaveBeenCalledTimes(2);
    await advance(0);
    expect(poller.getStatus().phase).toBe("ok");
    expect(poller.getData().tick).toBe(0); // still the first settled check
    poller.stop();
    removeSpy.mockRestore();
    addSpy.mockRestore();
  });

  it("checkNow() never leaves two timers", async () => {
    const fetchStatus = vi.fn(async () => status());
    const poller = new LivePoller({ fetchStatus, mono });
    poller.start();
    await advance(0);
    // One pending check timer plus the 30 s clock ticker.
    expect(vi.getTimerCount()).toBe(2);
    poller.checkNow();
    poller.checkNow(); // ignored: a check is in flight
    await advance(0);
    expect(vi.getTimerCount()).toBe(2);
    expect(fetchStatus).toHaveBeenCalledTimes(2);
    poller.checkNow();
    await advance(0);
    expect(vi.getTimerCount()).toBe(2);
    expect(fetchStatus).toHaveBeenCalledTimes(3);
    await advance(POLL_INTERVAL_MS - 1);
    expect(fetchStatus).toHaveBeenCalledTimes(3);
    await advance(1);
    expect(fetchStatus).toHaveBeenCalledTimes(4);
    poller.stop();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("FreshnessPoller: first idle or fast failure stays ok and retries in 5 s; second consecutive failure enters failed", async () => {
    const summary = (inFlight = false): FreshnessSummaryResponse => ({
      status: "pass",
      server_time: "2026-10-03T12:03:00Z",
      supervisor_alive: true,
      supervisor_heartbeat_at: "2026-10-03T12:02:55Z",
      freshness_revision: 1,
      in_flight: inFlight,
      in_flight_datasets: inFlight ? ["screener_ohlcv"] : [],
      bootstrapping: false,
      supervisor: {
        running: true,
        state: "running",
        disabled_reason: null,
        last_heartbeat_utc: "2026-10-03T12:02:55Z",
        heartbeat_age_seconds: 5,
        heartbeat_threshold_seconds: 120,
        last_refresh_utc: "2026-10-03T12:01:00Z",
        next_refresh_utc: "2026-10-03T12:15:00Z",
        collector_running: true,
        collector_last_heartbeat_utc: null,
        route_feeder_last_heartbeat_utc: null,
      },
      global_banner: inFlight ? "refreshing" : "ok",
      degraded_count: 0,
      unavailable_count: 0,
      domains: {},
    });

    // Case 1: idle check fails first -> stays "ok", retries in 5 s -> 2nd failure enters "failed".
    const idleAnswers: (FreshnessSummaryResponse | Error)[] = [summary(false), new Error("drop"), new Error("still down")];
    const fetchIdle = vi.fn(async () => {
      const next = idleAnswers.shift()!;
      if (next instanceof Error) throw next;
      return next;
    });
    const idlePoller = new FreshnessPoller({ fetchSummary: fetchIdle, mono });
    idlePoller.start();
    await advance(0);
    expect(idlePoller.getState()).toMatchObject({ phase: "ok", failures: 0 });
    await advance(POLL_INTERVAL_MS);
    expect(idlePoller.getState()).toMatchObject({ phase: "ok", failures: 1 });
    await advance(RETRY_FIRST_FAILURE_MS - 1);
    expect(fetchIdle).toHaveBeenCalledTimes(2);
    await advance(1);
    expect(fetchIdle).toHaveBeenCalledTimes(3);
    expect(idlePoller.getState()).toMatchObject({ phase: "failed", failures: 2 });
    idlePoller.stop();

    // Case 2: fast check fails first -> clears fast timer, stays "ok", and STILL schedules 5 s retry (not 60 s).
    const fastAnswers: (FreshnessSummaryResponse | Error)[] = [summary(true), new Error("fast drop"), summary(false)];
    const fetchFast = vi.fn(async () => {
      const next = fastAnswers.shift()!;
      if (next instanceof Error) throw next;
      return next;
    });
    const fastPoller = new FreshnessPoller({ fetchSummary: fetchFast, mono });
    fastPoller.start();
    await advance(0);
    expect(fetchFast).toHaveBeenCalledTimes(1);
    // Fast poll fires at 1.5 s and fails.
    await advance(1_500);
    expect(fetchFast).toHaveBeenCalledTimes(2);
    expect(fastPoller.getState()).toMatchObject({ phase: "ok", failures: 1 });
    await advance(RETRY_FIRST_FAILURE_MS - 1);
    expect(fetchFast).toHaveBeenCalledTimes(2);
    await advance(1);
    expect(fetchFast).toHaveBeenCalledTimes(3);
    expect(fastPoller.getState()).toMatchObject({ phase: "ok", failures: 0 });
    fastPoller.stop();
  });

  it("FreshnessPoller: an idle tick colliding with an in-flight fast poll still reschedules the idle timer", async () => {
    const mkSummary = (inFlight: boolean): FreshnessSummaryResponse => ({
      status: "pass",
      server_time: "2026-10-03T12:03:00Z",
      supervisor_alive: true,
      supervisor_heartbeat_at: "2026-10-03T12:02:55Z",
      freshness_revision: 1,
      in_flight: inFlight,
      in_flight_datasets: inFlight ? ["screener_ohlcv"] : [],
      bootstrapping: false,
      supervisor: {
        running: true,
        state: "running",
        disabled_reason: null,
        last_heartbeat_utc: "2026-10-03T12:02:55Z",
        heartbeat_age_seconds: 5,
        heartbeat_threshold_seconds: 120,
        last_refresh_utc: "2026-10-03T12:01:00Z",
        next_refresh_utc: "2026-10-03T12:15:00Z",
        collector_running: true,
        collector_last_heartbeat_utc: null,
        route_feeder_last_heartbeat_utc: null,
      },
      global_banner: inFlight ? "refreshing" : "ok",
      degraded_count: 0,
      unavailable_count: 0,
      domains: {},
    });

    let releaseFast: (() => void) | null = null;
    let call = 0;
    const fetchSummary = vi.fn(() => {
      call += 1;
      if (call === 1) return Promise.resolve(mkSummary(true)); // starts 60 s idle timer + 1.5 s fast timer
      if (call === 2) {
        // Hold this fast poll in-flight across the 60 s idle tick, then settle with in_flight=false.
        return new Promise<FreshnessSummaryResponse>((resolve) => {
          releaseFast = () => resolve(mkSummary(false));
        });
      }
      return Promise.resolve(mkSummary(false));
    });

    const poller = new FreshnessPoller({ fetchSummary, mono, timeoutMs: 70_000 });
    poller.start();
    await advance(0);
    expect(fetchSummary).toHaveBeenCalledTimes(1);

    // Fast poll starts at 1.5 s and stays in-flight when the 60 s idle timer fires.
    await advance(60_000);
    expect(fetchSummary).toHaveBeenCalledTimes(2);
    releaseFast!();
    await advance(0);

    // The idle timer must still be alive and fire 60 s after the collision (not dead forever).
    await advance(POLL_INTERVAL_MS);
    expect(fetchSummary).toHaveBeenCalledTimes(3);
    poller.stop();
  });
});
