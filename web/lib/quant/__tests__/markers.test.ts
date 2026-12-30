import { describe, expect, it } from "vitest";
import { partitionMarkers } from "@/lib/quant/stack/markers";
import type { CatalogMarker, PaneAnswer } from "@/lib/quant/catalog-client";

const PANES: PaneAnswer[] = [
  {
    pane_id: "price",
    series: [{ ref_id: "btc" } as PaneAnswer["series"][number]],
  },
  {
    pane_id: "funding",
    series: [{ ref_id: "btc_fund" } as PaneAnswer["series"][number]],
  },
];

describe("stack/markers (Step 3 PR 2)", () => {
  it("fans user markers to every pane and routes change_point/event strictly to their ref_id pane", () => {
    const markers: CatalogMarker[] = [
      { timestamp_ms: 1000, kind: "user", label: "Halving", ref_id: null, op: null },
      { timestamp_ms: 2000, kind: "change_point", label: "PELT break", ref_id: "btc_fund", op: "pelt" },
      { timestamp_ms: 3000, kind: "event", label: "FOMC", ref_id: "btc", op: null },
      { timestamp_ms: 4000, kind: "change_point", label: "Orphan", ref_id: "unknown_ref", op: "pelt" },
    ];

    const byPane = partitionMarkers(markers, PANES);
    expect(byPane.price.map((m) => [m.kind, m.timestamp_ms])).toEqual([
      ["user", 1000],
      ["event", 3000],
    ]);
    expect(byPane.funding.map((m) => [m.kind, m.timestamp_ms])).toEqual([
      ["user", 1000],
      ["change_point", 2000],
    ]);
  });
});
