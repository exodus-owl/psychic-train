import { describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { Suspense } from "react";
import { PairsTab } from "@/components/pair-trading/pairs/PairsTab";
import { QuantModeToggle } from "@/components/pair-trading/shared/QuantModeToggle";
import { LegEvidencePanel } from "@/components/pair-trading/evidence/LegEvidencePanel";
import { LISTING, UNLOCK_DAY, row } from "@/components/pair-trading/timeline/__tests__/fixtures";
import type { EvidenceResponse } from "@/lib/types/pair-trading/timeline";
import { UniverseProvider } from "@/components/pair-trading/coins/UniverseProvider";
import { ScreenProvider } from "@/components/pair-trading/screen/ScreenProvider";
import { CoinTable } from "@/components/pair-trading/coins/CoinTable";
import { SelectionBar } from "@/components/pair-trading/SelectionBar";
import { universeResponse, identityResponse } from "@/components/pair-trading/__tests__/fixtures";
import type { PairScanResponse } from "@/lib/types/pair-trading/pairs";
import type { ScreenResponse } from "@/lib/types/pair-trading/screen";

const nav = vi.hoisted(() => ({ query: "long=BTC&short=ETH", replace: vi.fn() }));

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(nav.query),
  usePathname: () => "/pair-trading",
  useRouter: () => ({ replace: nav.replace }),
}));
vi.mock("@/lib/api/pair-trading/universe", () => ({
  fetchIdentity: () => Promise.resolve(identityResponse()),
  fetchSection: vi.fn(),
  fetchUniverse: vi.fn(),
}));
vi.mock("@/components/screener/LiveProvider", () => ({
  useLiveData: () => ({ dataVersion: 0 }),
  useLiveClock: () => Date.now(),
}));

function scanResponse(tf: "1d" | "4h"): PairScanResponse {
  return {
    generated_at: "2026-12-28T12:00:00Z",
    newest_close: "2026-12-28T12:00:00Z",
    newest_daily_close: "2026-12-28",
    anchor_resolved: { requested: "month", kind: "month", tf, instant: "2026-12-01T00:00:00Z", rounded: false },
    tf,
    z_l: 60,
    hedge: "unit",
    z_fit: "same",
    symbols: ["BTC", "ETH"],
    unknown: [],
    total: 1,
    page: 1,
    pages: 1,
    codes: {},
    sources: [],
    asof: null,
    sort: "pair",
    dir: "asc",
    rows: [],
  };
}

describe("E-2 PR 5b repairs", () => {
  it("QD-7 / PT-12: PairsTab marks old results busy and shows Updating banner while new scan loads", async () => {
    let resolveSecond!: (r: PairScanResponse) => void;
    let calls = 0;
    const fetchData = vi.fn(() => {
      calls += 1;
      if (calls === 1) return Promise.resolve(scanResponse("1d"));
      return new Promise<PairScanResponse>((r) => { resolveSecond = r; });
    });

    render(
      <Suspense fallback={null}>
        <PairsTab fetchData={fetchData} />
      </Suspense>,
    );

    await screen.findByTestId("pt-scan-table");
    expect(screen.queryByTestId("pt-scan-updating")).toBeNull();

    fireEvent.click(screen.getByTestId("pt-scan-tf-4h"));
    expect(screen.getByTestId("pt-scan-results")).toHaveAttribute("aria-busy", "true");
    expect(screen.getByTestId("pt-scan-results").className).toContain("pt-scan-results--stale");
    expect(screen.getByTestId("pt-scan-updating").textContent).toContain("Updating for 4h bars");

    await act(async () => {
      resolveSecond(scanResponse("4h"));
    });
    expect(screen.queryByTestId("pt-scan-updating")).toBeNull();
    expect(screen.getByTestId("pt-scan-results")).not.toHaveAttribute("aria-busy", "true");
  });

  it("PT-07: CoinTable disables Long and Short with readable reason for coins without a price while keeping drawer enabled", async () => {
    const uni = universeResponse();
    const firstSym = uni.coins[0].symbol;
    const screenData = {
      generated_at: "2026-12-28T12:00:00Z",
      universe_as_of: "2026-12-28",
      tf: "1h",
      mode: "usd",
      anchor_resolved: { requested: "month", kind: "month", tf: "1h", instant: "2026-12-01T00:00:00Z", rounded: false },
      times: ["2026-12-01T00:00:00Z"],
      coverage: { total: uni.coins.length, with_bars: 0, own_start: 0, unavailable: 1 },
      list: [],
      own_start_list: [],
      sources: [],
      lines: [
        {
          coin_id: uni.coins[0].coin_id,
          symbol: firstSym,
          state: "no-market-data-source",
          reason: "",
          is_btc_reference: false,
          source_id: null,
          market: null,
          fx_source_id: null,
          own_start: { is_own_start: false, own_start_date: null },
          values: [],
          change: { value: null, state: "no-market-data-source", reason: "", prov: null, unavailable_since: null },
        },
      ],
    } as unknown as ScreenResponse;

    const prevQuery = nav.query;
    nav.query = `long=${firstSym}&short=ETH`;
    render(
      <UniverseProvider fetchData={() => Promise.resolve(uni)}>
        <Suspense fallback={null}>
          <SelectionBar />
          <ScreenProvider fetchData={() => Promise.resolve(screenData)}>
            <CoinTable />
          </ScreenProvider>
        </Suspense>
      </UniverseProvider>,
    );

    await screen.findAllByText("no market data source");
    const spark = screen.getByTestId(`pt-spark-${firstSym}`);
    const longBtn = screen.getByTestId(`pt-choose-long-${firstSym}`);
    const shortBtn = screen.getByTestId(`pt-choose-short-${firstSym}`);
    expect(longBtn).toBeDisabled();
    expect(shortBtn).toBeDisabled();
    expect(longBtn).toHaveAttribute("aria-describedby", `pt-no-price-${firstSym}`);
    expect(spark).toHaveAttribute("id", `pt-no-price-${firstSym}`);
    expect(screen.getByTestId(`pt-detail-${firstSym}`)).not.toBeDisabled();

    // Finding 4: a pre-selected leg without a price can still be cleared from SelectionBar.
    const clearBtn = screen.getByTestId("pt-long-leg").querySelector("button");
    expect(clearBtn).not.toBeNull();
    fireEvent.click(clearBtn!);
    expect(nav.replace).toHaveBeenCalled();
    nav.query = prevQuery;
  });

  it("PT-17: Q4Slot defaults to today ± 45d and shows N later events link to full Timeline window", async () => {
    const lateEv = {
      ...UNLOCK_DAY,
      record: { ...UNLOCK_DAY.record, id: "late-1", start: "2027-02-20" },
    };
    const evidence = {
      generated_at: "2026-12-28T12:00:00Z",
      sources: [],
      chart_health: { state: "current", reasons: [] },
      legs: [
        {
          side: "long", coin_id: "bitcoin", symbol: "BTC",
          unlocks: { items: [], state: "ok", reason: null, sources: [] },
          headlines: { items: [], state: "ok", reason: null, period_start: "2026-12-21T00:00:00Z", period_end: "2026-12-28T00:00:00Z", sources: [] },
          supply: { borrow: [], treasury: [], not_built: [], state: "ok", reason: null, sources: [] },
          narrative: { items: [], state: "ok", reason: null, sources: [] },
          dated_events: { row: row("bitcoin", "BTC", [LISTING, lateEv], "long"), window_start: "2026-11-01", window_end: "2027-06-28", state: "ok", reason: null, sources: [] },
        },
        {
          side: "short", coin_id: "ethereum", symbol: "ETH",
          unlocks: { items: [], state: "ok", reason: null, sources: [] },
          headlines: { items: [], state: "ok", reason: null, period_start: "2026-12-21T00:00:00Z", period_end: "2026-12-28T00:00:00Z", sources: [] },
          supply: { borrow: [], treasury: [], not_built: [], state: "ok", reason: null, sources: [] },
          narrative: { items: [], state: "ok", reason: null, sources: [] },
          dated_events: { row: row("ethereum", "ETH", [lateEv], "short"), window_start: "2026-11-01", window_end: "2027-06-28", state: "ok", reason: null, sources: [] },
        },
      ],
    } as unknown as EvidenceResponse;

    render(
      <Suspense fallback={null}>
        <LegEvidencePanel
          fetchEvidence={() => Promise.resolve(evidence)}
          slot={(p) => <div data-testid="pt-q4-range">{p.range.start}..{p.range.end}</div>}
        />
      </Suspense>,
    );

    const rangeEl = await screen.findByTestId("pt-q4-range");
    expect(rangeEl.textContent).toBe("2026-11-13..2027-02-11");
    const later = screen.getByTestId("pt-pair-timetable-later");
    expect(later.textContent).toBe("1 later event");
    expect(later.getAttribute("href")).toContain("tl_to=2027-06-28");
  });

  it("Stability: QuantModeToggle reserves FoldedCount placeholder before freshness strip mounts", () => {
    const { container } = render(<QuantModeToggle />);
    expect(container.querySelector(".pt-qm-fold--pending")).not.toBeNull();
  });
});
