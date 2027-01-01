import { describe, expect, it } from "vitest";
import {
  MAX_PANES_URL_BYTES,
  collectPaneSeriesIds,
  decodeWorkbenchUrl,
  encodeWorkbenchUrl,
  maxIdNumber,
  type WorkbenchUrlState,
} from "@/lib/quant/workbench-url";

describe("workbench-url codec", () => {
  it("round-trips panes (stripping label/unit), from, to, and asof", () => {
    const state: WorkbenchUrlState = {
      panes: [
        {
          paneId: "pane-1",
          stretch: 2,
          scale: "log",
          series: [{ refId: "s-1", kind: "ohlc", ohlcGroup: "ohlcv:hl:BTC:1d", label: "BTC 1d", unit: "USD" }],
        },
        {
          paneId: "pane-2",
          stretch: 1,
          scale: "linear",
          series: [{ refId: "s-2", kind: "line", seriesId: "macro:fred:WALCL:1w:value", label: "WALCL" }],
        },
      ],
      fromMs: 1735689600000,
      toMs: 1767225600000,
      asOfMs: 1751328000000,
    };

    const encoded = encodeWorkbenchUrl(state);
    expect(encoded.exceededLimit).toBe(false);
    expect(encoded.panesBytes).toBeGreaterThan(0);
    expect(encoded.panesBytes).toBeLessThanOrEqual(MAX_PANES_URL_BYTES);

    const decoded = decodeWorkbenchUrl(encoded.queryString);
    expect(decoded).toEqual({
      panes: [
        {
          paneId: "pane-1",
          stretch: 2,
          scale: "log",
          series: [{ refId: "s-1", kind: "ohlc", ohlcGroup: "ohlcv:hl:BTC:1d" }],
        },
        {
          paneId: "pane-2",
          series: [{ refId: "s-2", kind: "line", seriesId: "macro:fred:WALCL:1w:value" }],
        },
      ],
      fromMs: 1735689600000,
      toMs: 1767225600000,
      asOfMs: 1751328000000,
    });
  });

  it("flags exceededLimit and omits panes when serialized panes exceed 2,048 bytes", () => {
    const hugePanes = Array.from({ length: 30 }, (_, idx) => ({
      paneId: `pane-${idx}`,
      stretch: 2,
      scale: "log" as const,
      series: [
        {
          refId: `s-${idx}`,
          kind: "line" as const,
          seriesId: `domain:source:very-long-series-identifier-${idx}-with-padding-to-exceed-two-kilobytes`,
        },
      ],
    }));

    const encoded = encodeWorkbenchUrl({
      panes: hugePanes,
      fromMs: 1735689600000,
      toMs: 1767225600000,
      asOfMs: null,
    });
    expect(encoded.exceededLimit).toBe(true);
    expect(encoded.panesBytes).toBeGreaterThan(MAX_PANES_URL_BYTES);
    expect(encoded.queryString).not.toContain("panes=");
    expect(encoded.queryString).toContain("from=1735689600000");
  });

  it("rejects out-of-range timestamps (R1-7), deduplicates ids (R1-3), and strips mismatched ohlc/line ids (R1-1)", () => {
    const dirty = [
      {
        paneId: "pane-3",
        series: [
          { refId: "s-5", kind: "ohlc", ohlcGroup: "ohlcv:hl:BTC:1d", seriesId: "should-be-stripped" },
          { refId: "s-5", kind: "line", seriesId: "dup-ref-dropped" },
        ],
      },
      {
        paneId: "pane-3", // duplicate paneId dropped
        series: [{ refId: "s-9", kind: "line", seriesId: "dropped-pane" }],
      },
    ];
    const b64 = Buffer.from(JSON.stringify(dirty)).toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    const decoded = decodeWorkbenchUrl(`panes=${b64}&asof=9007199254740991&from=100&to=1767225600000`);
    expect(decoded.asOfMs).toBeNull();
    expect(decoded.fromMs).toBeNull();
    expect(decoded.toMs).toBe(1767225600000);
    expect(decoded.panes).toEqual([
      {
        paneId: "pane-3",
        series: [{ refId: "s-5", kind: "ohlc", ohlcGroup: "ohlcv:hl:BTC:1d" }],
      },
    ]);
    expect(maxIdNumber(decoded.panes)).toBe(5);
  });

  it("collects unique seriesIds across panes", () => {
    const ids = collectPaneSeriesIds([
      {
        paneId: "p1",
        series: [
          { refId: "a", kind: "line", seriesId: "s1" },
          { refId: "b", kind: "line", seriesId: "s2" },
        ],
      },
      {
        paneId: "p2",
        series: [
          { refId: "c", kind: "line", seriesId: "s1" },
          { refId: "d", kind: "ohlc", ohlcGroup: "g1" },
        ],
      },
    ]);
    expect(ids).toEqual(["s1", "s2", "g1:close"]);
  });
});
