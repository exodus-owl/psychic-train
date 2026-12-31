import { describe, expect, it } from "vitest";
import {
  MAX_PANES_URL_BYTES,
  collectPaneSeriesIds,
  decodeWorkbenchUrl,
  encodeWorkbenchUrl,
  type WorkbenchUrlState,
} from "@/lib/quant/workbench-url";

describe("workbench-url codec", () => {
  it("round-trips panes, from, to, and asof", () => {
    const state: WorkbenchUrlState = {
      panes: [
        {
          paneId: "p1",
          stretch: 2,
          scale: "log",
          series: [{ refId: "btc", kind: "ohlc", ohlcGroup: "ohlcv:hl:BTC:1d", label: "BTC 1d" }],
        },
        {
          paneId: "p2",
          stretch: 1,
          scale: "linear",
          series: [{ refId: "liq", kind: "line", seriesId: "macro:fred:WALCL:1w:value", label: "WALCL" }],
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
    expect(decoded).toEqual(state);
  });

  it("flags exceededLimit and omits panes when serialized panes exceed 2,048 bytes", () => {
    const hugePanes = Array.from({ length: 24 }, (_, idx) => ({
      paneId: `pane-${idx}`,
      stretch: 1,
      scale: "linear" as const,
      series: [
        {
          refId: `ref-${idx}`,
          kind: "line" as const,
          seriesId: `domain:source:very-long-series-identifier-${idx}-with-padding-to-exceed-two-kilobytes`,
          label: `Series ${idx} with long descriptive title`,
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

  it("rejects malformed base64url, non-integer timestamps, and invalid scales cleanly", () => {
    const decoded = decodeWorkbenchUrl("panes=!!!not-base64!!!&from=123.45&to=abc&asof=1751328000000");
    expect(decoded.panes).toEqual([]);
    expect(decoded.fromMs).toBeNull();
    expect(decoded.toMs).toBeNull();
    expect(decoded.asOfMs).toBe(1751328000000);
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
    expect(ids).toEqual(["s1", "s2"]);
  });
});
