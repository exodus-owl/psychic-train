import { describe, expect, it, vi } from "vitest";
import {
  ALL_ERROR_CODES,
  CatalogClientError,
  createQueryCoordinator,
  ERROR_MESSAGES,
  fetchCatalogQuery,
  fetchCatalogSeries,
  mapCatalogErrorMessage,
  type CatalogQuery,
  type CatalogQueryResponse,
} from "@/lib/quant/catalog-client";

const SAMPLE_QUERY: CatalogQuery = {
  from_ms: Date.UTC(2026, 0, 1),
  to_ms: Date.UTC(2026, 1, 1),
  viewport_px: 1440,
  scope: "monitoring",
  panes: [],
};

const SAMPLE_RESPONSE: CatalogQueryResponse = {
  generated_at: "2026-12-30T00:00:00Z",
  request_sha256: "abc123",
  as_of_mode: "latest",
  as_of_ms: null,
  ingest_cutoff: null,
  panes: [],
  markers: [],
  problems: {},
};

describe("catalog-client (Step 3 PR 2, R7)", () => {
  it("maps every one of the 22 ErrorCode values to a plain-English sentence without raw codes", () => {
    expect(ALL_ERROR_CODES).toHaveLength(22);
    for (const code of ALL_ERROR_CODES) {
      const msg = ERROR_MESSAGES[code];
      expect(typeof msg).toBe("string");
      expect(msg.length).toBeGreaterThan(8);
      expect(msg).not.toContain(code);
      expect(mapCatalogErrorMessage(code)).toBe(msg);
    }
    expect(mapCatalogErrorMessage("some-unknown-code")).not.toContain("some-unknown-code");
    // F6: prototype properties like "toString" must not leak functions
    expect(typeof mapCatalogErrorMessage("toString")).toBe("string");
    expect(mapCatalogErrorMessage("toString")).toBe(mapCatalogErrorMessage("some-unknown-code"));
  });

  it("unwraps FastAPI detail error payloads and never exposes raw codes in userMessage", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          detail: { code: "op-not-allowed-in-scope", field: "panes.0", message: "Traceback: internal" },
        }),
        { status: 422, headers: { "Content-Type": "application/json" } },
      ),
    );
    await expect(fetchCatalogQuery(SAMPLE_QUERY, { fetchImpl: fetchMock })).rejects.toMatchObject({
      name: "CatalogClientError",
      code: "op-not-allowed-in-scope",
      status: 422,
      userMessage: ERROR_MESSAGES["op-not-allowed-in-scope"],
    });
    try {
      await fetchCatalogQuery(SAMPLE_QUERY, { fetchImpl: fetchMock });
    } catch (err) {
      const e = err as CatalogClientError;
      expect(e.userMessage).not.toContain("Traceback");
      expect(e.userMessage).not.toContain("op-not-allowed-in-scope");
    }
  });

  it("builds /api/catalog/series query strings for filters or ids (<= 48)", async () => {
    const fetchMock = vi.fn().mockImplementation(async () =>
      new Response(
        JSON.stringify({ generated_at: "2026-12-30T00:00:00Z", series: [], next_cursor: null, missing: [], problems: {} }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    await fetchCatalogSeries(
      { q: "btc", domain: "screener", family: "ohlcv", vintage_class: "raw_exchange", limit: 50, cursor: "c1" },
      { fetchImpl: fetchMock },
    );
    expect(fetchMock.mock.calls[0][0]).toBe(
      "http://127.0.0.1:8000/api/catalog/series?q=btc&domain=screener&family=ohlcv&vintage_class=raw_exchange&limit=50&cursor=c1",
    );

    await fetchCatalogSeries({ ids: ["s1", "s2"] }, { fetchImpl: fetchMock });
    expect(fetchMock.mock.calls[1][0]).toBe("http://127.0.0.1:8000/api/catalog/series?ids=s1%2Cs2");

    // F5: > 48 ids are NOT silently truncated (server enforces too-many-ids)
    const fifty = Array.from({ length: 50 }, (_, i) => `s${i}`);
    await fetchCatalogSeries({ ids: fifty }, { fetchImpl: fetchMock });
    expect(fetchMock.mock.calls[2][0]).toContain("s49");
  });

  it("ignores superseded out-of-order responses and swallows AbortError cleanly", async () => {
    const resolvers: Array<(res: Response) => void> = [];
    const signals: AbortSignal[] = [];
    const fetchMock = vi.fn().mockImplementation((_url: string, init?: RequestInit) => {
      if (init?.signal) signals.push(init.signal);
      return new Promise<Response>((resolve, reject) => {
        init?.signal?.addEventListener("abort", () => {
          reject(new DOMException("Aborted", "AbortError"));
        });
        resolvers.push(resolve);
      });
    });

    const coord = createQueryCoordinator({ fetchImpl: fetchMock });
    const p1 = coord.run(SAMPLE_QUERY);
    const p2 = coord.run({ ...SAMPLE_QUERY, viewport_px: 1024 });

    expect(signals[0]?.aborted).toBe(true);
    expect(signals[1]?.aborted).toBe(false);

    // Resolve the second (newer) request
    resolvers[1](new Response(JSON.stringify({ ...SAMPLE_RESPONSE, request_sha256: "second" }), { status: 200 }));

    const [r1, r2] = await Promise.all([p1, p2]);
    expect(r1).toBeNull();
    expect(r2?.request_sha256).toBe("second");

    // Also verify out-of-order non-aborted resolution still ignores older seq
    let resolveA!: (r: Response) => void;
    let resolveB!: (r: Response) => void;
    const noAbortFetch = vi.fn()
      .mockImplementationOnce(() => new Promise<Response>((r) => { resolveA = r; }))
      .mockImplementationOnce(() => new Promise<Response>((r) => { resolveB = r; }));
    const coord2 = createQueryCoordinator({ fetchImpl: noAbortFetch });
    const qA = coord2.run(SAMPLE_QUERY);
    const qB = coord2.run({ ...SAMPLE_QUERY, viewport_px: 800 });
    resolveB(new Response(JSON.stringify({ ...SAMPLE_RESPONSE, request_sha256: "newer" }), { status: 200 }));
    resolveA(new Response(JSON.stringify({ ...SAMPLE_RESPONSE, request_sha256: "stale" }), { status: 200 }));
    expect(await qA).toBeNull();
    expect((await qB)?.request_sha256).toBe("newer");
  });
});
