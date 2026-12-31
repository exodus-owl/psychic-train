// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { SeriesPicker } from "@/components/quant/SeriesPicker";
import type { CatalogSeriesList, SeriesMeta } from "@/lib/quant/catalog-client";

const SAMPLE_SERIES: SeriesMeta[] = [
  {
    series_id: "ohlcv:hl:BTC:1d:close",
    domain: "market",
    display_name: "BTC Close (1d)",
    unit: "USD",
    cadence: "1d",
    native_step_ms: 86_400_000,
    default_scale: "log",
    vintage_class: "raw_exchange",
    causal_availability_rule: "exchange_close_backfill_opt_in",
    first_event_ms: 1700000000000,
    last_event_ms: 1767000000000,
    dataset_id: "hl_ohlcv",
    freshness: { state: "current", reasons: [], as_of: "2026-12-30T00:00:00Z", reason: "ok", source: "lake" },
    source_kind: "lake",
    ohlc_group: "ohlcv:hl:BTC:1d",
  },
  {
    series_id: "macro:cg:stablecoins:1w:value",
    domain: "macro",
    display_name: "Stablecoin Supply",
    unit: "USD",
    cadence: "1w",
    native_step_ms: 604_800_000,
    default_scale: "linear",
    vintage_class: "mutable_warning",
    causal_availability_rule: "not_causal_mutable",
    first_event_ms: 1700000000000,
    last_event_ms: 1767000000000,
    dataset_id: "stables",
    freshness: { state: "current", reasons: [], as_of: "2026-12-30T00:00:00Z", reason: "ok", source: "cache" },
    source_kind: "cache",
    ohlc_group: null,
  },
];

describe("SeriesPicker", () => {
  it("renders mutable_warning badge, filters cadence client-side, and emits add callbacks", async () => {
    const fetchImpl = vi.fn(async () => {
      const payload: CatalogSeriesList = {
        generated_at: "2026-12-31T00:00:00Z",
        series: SAMPLE_SERIES,
        next_cursor: null,
        missing: [],
        problems: {},
      };
      return { ok: true, status: 200, json: async () => payload } as unknown as Response;
    });
    const onAdd = vi.fn();

    render(<SeriesPicker onAddSeries={onAdd} paneIds={["pane-1"]} fetchImpl={fetchImpl} />);

    await waitFor(() => {
      expect(screen.getAllByTestId("picker-row")).toHaveLength(2);
    });
    expect(screen.getByTestId("series-mutable-badge").textContent).toBe("may be revised");

    // Client-side cadence filter (debounced + cursor-paginated, R1-5)
    fireEvent.change(screen.getByTestId("picker-cadence"), { target: { value: "1w" } });
    await waitFor(() => {
      expect(screen.getAllByTestId("picker-row")).toHaveLength(1);
    });
    expect(screen.getByText("Stablecoin Supply")).toBeTruthy();

    fireEvent.change(screen.getByTestId("picker-cadence"), { target: { value: "" } });
    await waitFor(() => {
      expect(screen.getAllByTestId("picker-row")).toHaveLength(2);
    });
    fireEvent.click(screen.getByTestId("picker-add-ohlc-ohlcv:hl:BTC:1d:close"));
    expect(onAdd).toHaveBeenCalledWith(SAMPLE_SERIES[0], "ohlc", null);
  });

  it("pages through next_cursor to find matching cadence series and displays hasMore notice (R1-5)", async () => {
    const fetchImpl = vi.fn(async (url: string | URL | Request) => {
      const s = String(url);
      if (!s.includes("cursor=page2")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            generated_at: "2026-12-31T00:00:00Z",
            series: [SAMPLE_SERIES[0]],
            next_cursor: "page2",
            missing: [],
            problems: {},
          }),
        } as unknown as Response;
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          generated_at: "2026-12-31T00:00:00Z",
          series: [SAMPLE_SERIES[1]],
          next_cursor: null,
          missing: [],
          problems: {},
        }),
      } as unknown as Response;
    });

    render(<SeriesPicker onAddSeries={vi.fn()} paneIds={[]} fetchImpl={fetchImpl} />);
    await waitFor(() => expect(screen.getAllByTestId("picker-row")).toHaveLength(1));
    expect(screen.getByTestId("picker-has-more")).toBeTruthy();

    fireEvent.change(screen.getByTestId("picker-cadence"), { target: { value: "1w" } });
    await waitFor(() => {
      expect(screen.getByText("Stablecoin Supply")).toBeTruthy();
    });
    expect(fetchImpl.mock.calls.some((c) => String(c[0]).includes("cursor=page2"))).toBe(true);
  });
});
