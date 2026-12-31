import fs from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { buildCatalogQuery, shouldRefetch } from "@/lib/quant/stack/request";
import { validateAgainstSchema, type OpenApiDoc } from "@/lib/quant/__tests__/openapi-check";
import type { PaneDef } from "@/lib/quant/stack/types";

const OPENAPI_DOC: OpenApiDoc = JSON.parse(
  fs.readFileSync(path.resolve(__dirname, "catalog-openapi.json"), "utf8"),
);

const SAMPLE_PANES: PaneDef[] = [
  {
    paneId: "price",
    stretch: 2,
    scaleMode: "log",
    series: [
      {
        refId: "btc",
        kind: "ohlc",
        ohlcGroup: "ohlcv:hyperliquid-perp-all:BTC:1h",
        label: "BTC 1h",
        unit: "USD",
      },
    ],
  },
  {
    paneId: "funding",
    stretch: 1,
    series: [
      {
        refId: "btc_fund",
        kind: "line",
        seriesId: "funding:hyperliquid-perp-all:BTC:1h:rate",
        label: "BTC funding",
        unit: "%",
        transforms: [{ op: "ema", span: 24 }],
      },
    ],
  },
];

describe("stack/request (S3-G2)", () => {
  it("builds a CatalogQuery that validates against catalog-openapi.json and preserves scope", () => {
    const mon = buildCatalogQuery({
      fromMs: Date.UTC(2026, 0, 1),
      toMs: Date.UTC(2026, 6, 1),
      viewportPx: 1440,
      scope: "monitoring",
      asOfMs: null,
      panes: SAMPLE_PANES,
    });
    expect(mon.scope).toBe("monitoring");
    expect(validateAgainstSchema(OPENAPI_DOC, "CatalogQuery", mon)).toEqual([]);

    const res = buildCatalogQuery({
      fromMs: Date.UTC(2026, 0, 1),
      toMs: Date.UTC(2026, 6, 1),
      viewportPx: 99999, // clamped to 4096
      scope: "research",
      asOfMs: Date.UTC(2026, 5, 1),
      panes: SAMPLE_PANES,
    });
    expect(res.scope).toBe("research");
    expect(res.viewport_px).toBe(4096);
    expect(res.as_of_ms).toBe(Date.UTC(2026, 5, 1));
    expect(validateAgainstSchema(OPENAPI_DOC, "CatalogQuery", res)).toEqual([]);

    const small = buildCatalogQuery({
      fromMs: Date.UTC(2026, 0, 1),
      toMs: Date.UTC(2026, 6, 1),
      viewportPx: 10, // clamped to 50
      scope: "monitoring",
      panes: SAMPLE_PANES,
    });
    expect(small.viewport_px).toBe(50);
    expect(validateAgainstSchema(OPENAPI_DOC, "CatalogQuery", small)).toEqual([]);
  });

  it("shouldRefetch fires only when visible leaves loaded range or zooms <= 50% on decimated series", () => {
    const loaded = {
      loadedFromMs: 1_000,
      loadedToMs: 11_000,
      hasDecimatedSeries: true,
    };
    // Small pan inside loaded range -> no refetch
    expect(shouldRefetch({ fromMs: 1_500, toMs: 10_500 }, loaded)).toBe(false);
    // Pan past left edge -> refetch
    expect(shouldRefetch({ fromMs: 999, toMs: 10_000 }, loaded)).toBe(true);
    // Pan past right edge -> refetch
    expect(shouldRefetch({ fromMs: 2_000, toMs: 11_001 }, loaded)).toBe(true);
    // Zoom in to exactly 50% on decimated series -> refetch
    expect(shouldRefetch({ fromMs: 3_000, toMs: 8_000 }, loaded)).toBe(true);
    // Zoom in to 51% on decimated series -> no refetch
    expect(shouldRefetch({ fromMs: 3_000, toMs: 8_100 }, loaded)).toBe(false);
    // Zoom in to 20% when NO series is decimated -> no refetch
    expect(shouldRefetch({ fromMs: 4_000, toMs: 6_000 }, { ...loaded, hasDecimatedSeries: false })).toBe(false);
    // 1-grid-step slack absorbs fitContent half-slot padding and 1-bucket pan (S3-G4)
    expect(shouldRefetch({ fromMs: 900, toMs: 11_100 }, { ...loaded, gridStepMs: 100 })).toBe(false);
    expect(shouldRefetch({ fromMs: 899, toMs: 10_000 }, { ...loaded, gridStepMs: 100 })).toBe(true);
    expect(shouldRefetch({ fromMs: 2_000, toMs: 11_101 }, { ...loaded, gridStepMs: 100 })).toBe(true);
  });
});
