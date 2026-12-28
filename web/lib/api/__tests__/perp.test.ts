import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  approvePerpModel,
  confirmPerpModel,
  fetchPerpModels,
  fetchPerpSeries,
} from "@/lib/api/perp";

interface Deferred<T> {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (reason?: unknown) => void;
}

function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("perp API GET deduplication and mutation invalidation", () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("(a) deduplicates two concurrent GETs of the same path into one fetch", async () => {
    const first = deferred<Response>();
    fetchMock.mockReturnValueOnce(first.promise);

    const p1 = fetchPerpModels();
    const p2 = fetchPerpModels();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    first.resolve(jsonResponse({ history_status: "ok", torn_tail: false, models: [{ id: "m1" }] }));
    const [r1, r2] = await Promise.all([p1, p2]);
    expect(r1).toEqual(r2);
    expect(r1.models).toEqual([{ id: "m1" }]);
  });

  it("(b) invalidates an in-flight GET when a POST mutation runs so a subsequent GET fetches fresh data", async () => {
    const staleGet = deferred<Response>();
    const freshGet = deferred<Response>();
    fetchMock
      .mockReturnValueOnce(staleGet.promise)
      .mockResolvedValueOnce(jsonResponse({ appended: true }))
      .mockReturnValueOnce(freshGet.promise);

    const beforeMutation = fetchPerpModels();
    await confirmPerpModel("m1", { model_version: "1", data_day: "2026-11-26", reading: "mora" });
    const afterMutation = fetchPerpModels();

    expect(fetchMock).toHaveBeenCalledTimes(3);

    freshGet.resolve(jsonResponse({ history_status: "ok", torn_tail: false, models: [{ id: "m1", state: "confirmed" }] }));
    staleGet.resolve(jsonResponse({ history_status: "ok", torn_tail: false, models: [{ id: "m1", state: "pending" }] }));

    const [staleRes, freshRes] = await Promise.all([beforeMutation, afterMutation]);
    expect(staleRes.models).toEqual([{ id: "m1", state: "pending" }]);
    expect(freshRes.models).toEqual([{ id: "m1", state: "confirmed" }]);
  });

  it("(c) invalidates an in-flight GET even when the POST mutation fails", async () => {
    const staleGet = deferred<Response>();
    const freshGet = deferred<Response>();
    fetchMock
      .mockReturnValueOnce(staleGet.promise)
      .mockResolvedValueOnce(jsonResponse({ detail: "perp_suggestion_changed" }, 409))
      .mockReturnValueOnce(freshGet.promise);

    const beforeMutation = fetchPerpModels();
    await expect(
      confirmPerpModel("m1", { model_version: "1", data_day: "2026-11-26", reading: "mora" }),
    ).rejects.toThrow(/409/);
    const afterFailedMutation = fetchPerpModels();

    expect(fetchMock).toHaveBeenCalledTimes(3);

    staleGet.resolve(jsonResponse({ history_status: "ok", torn_tail: false, models: [{ id: "m1", version: "1" }] }));
    freshGet.resolve(jsonResponse({ history_status: "ok", torn_tail: false, models: [{ id: "m1", version: "2" }] }));

    const [staleRes, freshRes] = await Promise.all([beforeMutation, afterFailedMutation]);
    expect(staleRes.models).toEqual([{ id: "m1", version: "1" }]);
    expect(freshRes.models).toEqual([{ id: "m1", version: "2" }]);
  });

  it("(d) keeps different query strings as separate fetches", async () => {
    const btc = deferred<Response>();
    const eth = deferred<Response>();
    fetchMock.mockReturnValueOnce(btc.promise).mockReturnValueOnce(eth.promise);

    const pBtc = fetchPerpSeries("BTC");
    const pEth = fetchPerpSeries("ETH");
    expect(fetchMock).toHaveBeenCalledTimes(2);

    btc.resolve(jsonResponse({ symbol: "BTC", series: [] }));
    eth.resolve(jsonResponse({ symbol: "ETH", series: [] }));
    const [rBtc, rEth] = await Promise.all([pBtc, pEth]);
    expect(rBtc.symbol).toBe("BTC");
    expect(rEth.symbol).toBe("ETH");
  });

  it("(e) starts a new GET when a POST has started but not yet settled", async () => {
    const staleGet = deferred<Response>();
    const pendingPost = deferred<Response>();
    const freshGet = deferred<Response>();
    fetchMock
      .mockReturnValueOnce(staleGet.promise)
      .mockReturnValueOnce(pendingPost.promise)
      .mockReturnValueOnce(freshGet.promise);

    const beforeMutation = fetchPerpModels();
    const mutation = confirmPerpModel("m1", { model_version: "1", data_day: "2026-11-26", reading: "mora" });
    const duringMutation = fetchPerpModels();

    expect(fetchMock).toHaveBeenCalledTimes(3);

    pendingPost.resolve(jsonResponse({ appended: true }));
    staleGet.resolve(jsonResponse({ history_status: "ok", torn_tail: false, models: [{ id: "m1", state: "pending" }] }));
    freshGet.resolve(jsonResponse({ history_status: "ok", torn_tail: false, models: [{ id: "m1", state: "confirmed" }] }));

    const [staleRes, freshRes] = await Promise.all([beforeMutation, duringMutation, mutation]);
    expect(staleRes.models).toEqual([{ id: "m1", state: "pending" }]);
    expect(freshRes.models).toEqual([{ id: "m1", state: "confirmed" }]);
  });

  it("(f) retries GET on 503/429 with 1 s, 2 s, 4 s delays and reports each retry", async () => {
    const delays: number[] = [];
    const attempts: Array<{ attempt: number; total: number; status: number }> = [];
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ detail: "busy" }, 503))
      .mockResolvedValueOnce(jsonResponse({ detail: "rate_limited" }, 429))
      .mockResolvedValueOnce(jsonResponse({ symbol: "BTC", series: [] }, 200));

    const res = await fetchPerpSeries("BTC", undefined, undefined, {
      sleep: async (ms) => {
        delays.push(ms);
      },
      onRetry: (attempt, total, status) => {
        attempts.push({ attempt, total, status });
      },
    });
    expect(res.symbol).toBe("BTC");
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(delays).toEqual([1_000, 2_000]);
    expect(attempts).toEqual([
      { attempt: 2, total: 4, status: 503 },
      { attempt: 3, total: 4, status: 429 },
    ]);
  });

  it("(g) stops after 3 busy retries (4 attempts total) and does not retry timeouts or network errors", async () => {
    const delays: number[] = [];
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ detail: "busy" }, 503))
      .mockResolvedValueOnce(jsonResponse({ detail: "busy" }, 503))
      .mockResolvedValueOnce(jsonResponse({ detail: "busy" }, 503))
      .mockResolvedValueOnce(jsonResponse({ detail: "busy" }, 503));

    await expect(
      fetchPerpModels({
        sleep: async (ms) => {
          delays.push(ms);
        },
      }),
    ).rejects.toThrow(/503/);
    expect(fetchMock).toHaveBeenCalledTimes(4);
    expect(delays).toEqual([1_000, 2_000, 4_000]);

    fetchMock.mockReset();
    const timeoutErr = new Error("timed out");
    timeoutErr.name = "TimeoutError";
    fetchMock.mockRejectedValueOnce(timeoutErr);
    await expect(
      fetchPerpModels({
        sleep: async () => {
          throw new Error("should not retry timeout");
        },
      }),
    ).rejects.toThrow(/timed out/);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    fetchMock.mockReset();
    fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    await expect(
      fetchPerpModels({
        sleep: async () => {
          throw new Error("should not retry network error");
        },
      }),
    ).rejects.toThrow(/Failed to fetch/);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("(h) never retries POST decisions on 503 or 429 (F1)", async () => {
    for (const status of [503, 429]) {
      fetchMock.mockReset();
      fetchMock.mockResolvedValueOnce(jsonResponse({ detail: "busy" }, status));
      await expect(approvePerpModel("m1", { model_version: "1" })).rejects.toThrow(new RegExp(String(status)));
      expect(fetchMock).toHaveBeenCalledTimes(1);
    }
  });

  it("(i) notifies every caller joined to an in-flight GET when a 503 retry happens (F2)", async () => {
    const firstResp = deferred<Response>();
    fetchMock
      .mockReturnValueOnce(firstResp.promise)
      .mockResolvedValueOnce(jsonResponse({ symbol: "BTC", series: [] }, 200));

    const seenA: number[] = [];
    const seenB: number[] = [];
    const p1 = fetchPerpSeries("BTC", undefined, undefined, {
      sleep: async () => {},
      onRetry: (attempt) => seenA.push(attempt),
    });
    const p2 = fetchPerpSeries("BTC", undefined, undefined, {
      sleep: async () => {},
      onRetry: (attempt) => seenB.push(attempt),
    });

    firstResp.resolve(jsonResponse({ detail: "busy" }, 503));
    const [r1, r2] = await Promise.all([p1, p2]);
    expect(r1.symbol).toBe("BTC");
    expect(r2.symbol).toBe("BTC");
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(seenA).toEqual([2]);
    expect(seenB).toEqual([2]);
  });
});
