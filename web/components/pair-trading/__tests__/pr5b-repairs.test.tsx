import { describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { Suspense } from "react";
import { PairsTab } from "@/components/pair-trading/pairs/PairsTab";
import { QuantModeToggle } from "@/components/pair-trading/shared/QuantModeToggle";
import { PairTimetable } from "@/components/pair-trading/pair/PairTimetable";
import { UniverseProvider } from "@/components/pair-trading/coins/UniverseProvider";
import { ScreenProvider } from "@/components/pair-trading/screen/ScreenProvider";
import { CoinTable } from "@/components/pair-trading/coins/CoinTable";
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

    render(
      <UniverseProvider fetchData={() => Promise.resolve(uni)}>
        <Suspense fallback={null}>
          <ScreenProvider fetchData={() => Promise.resolve(screenData)}>
            <CoinTable />
          </ScreenProvider>
        </Suspense>
      </UniverseProvider>,
    );

    const note = await screen.findByTestId(`pt-no-price-${firstSym}`);
    const longBtn = screen.getByTestId(`pt-choose-long-${firstSym}`);
    const shortBtn = screen.getByTestId(`pt-choose-short-${firstSym}`);
    expect(longBtn).toBeDisabled();
    expect(shortBtn).toBeDisabled();
    expect(longBtn).toHaveAttribute("aria-describedby", `pt-no-price-${firstSym}`);
    expect(note.textContent).toContain("no market data source");
    expect(screen.getByTestId(`pt-detail-${firstSym}`)).not.toBeDisabled();
  });

  it("PT-17: PairTimetable shows N later events link to full Timeline window", async () => {
    render(
      <Suspense fallback={null}>
        <PairTimetable
          long="BTC"
          short="ETH"
          range={{ start: "2026-11-13", end: "2027-02-11" }}
          anchor={null}
          onAnchorChange={() => undefined}
          laterCount={4}
          fullRangeEnd="2027-06-28"
          fetchTimeline={() => new Promise(() => undefined)}
          fetchContext={() => new Promise(() => undefined)}
        />
      </Suspense>,
    );

    const later = await screen.findByTestId("pt-pair-timetable-later");
    expect(later.textContent).toBe("4 later events");
    expect(later.getAttribute("href")).toContain("tl_to=2027-06-28");
  });

  it("Stability: QuantModeToggle reserves FoldedCount placeholder before freshness strip mounts", () => {
    const { container } = render(<QuantModeToggle />);
    expect(container.querySelector(".pt-qm-fold--pending")).not.toBeNull();
  });
});
