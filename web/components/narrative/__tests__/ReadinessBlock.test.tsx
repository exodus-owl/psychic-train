import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ReadinessBlock } from "@/components/narrative/ReadinessBlock";
import type { DiscoveryReadinessResponse } from "@/lib/types/discovery";

const FIXTURE: DiscoveryReadinessResponse = {
  as_of: "2026-12-16",
  window: 30,
  weights_version: 4,
  min_covered_weight: 30,
  status: "ok",
  reason: "",
  total_coins: 3,
  coins_reaching_floor: 1,
  share_reaching_floor: 1 / 3,
  by_coin_type: [
    {
      coin_type: "defi_l1_l2_with_trends",
      label: "DeFi / L1 / L2 with Trends",
      coin_count: 1,
      max_coverable_weight: 39,
      median_coverable_weight: 39,
      min_coverable_weight: 39,
      coins_reaching_floor: 1,
      share_reaching_floor: 1,
    },
    {
      coin_type: "other_with_trends",
      label: "Other coins with Trends",
      coin_count: 1,
      max_coverable_weight: 19,
      median_coverable_weight: 19,
      min_coverable_weight: 19,
      coins_reaching_floor: 0,
      share_reaching_floor: 0,
    },
    {
      coin_type: "without_trends",
      label: "Coins without Trends",
      coin_count: 1,
      max_coverable_weight: 14,
      median_coverable_weight: 14,
      min_coverable_weight: 14,
      coins_reaching_floor: 0,
      share_reaching_floor: 0,
    },
  ],
};

describe("ReadinessBlock", () => {
  it("renders v4 readiness rows and floor counts", async () => {
    const fetchReadiness = vi.fn().mockResolvedValue(FIXTURE);
    render(<ReadinessBlock fetchReadiness={fetchReadiness} />);

    expect(await screen.findByTestId("readiness-block")).toBeInTheDocument();
    expect(screen.getByTestId("readiness-row-defi_l1_l2_with_trends")).toHaveTextContent("39.0");
    expect(screen.getByTestId("readiness-row-other_with_trends")).toHaveTextContent("19.0");
    expect(screen.getByTestId("readiness-row-without_trends")).toHaveTextContent("14.0");
  });

  it("renders error state on fetch failure", async () => {
    const fetchReadiness = vi.fn().mockRejectedValue(new Error("boom"));
    render(<ReadinessBlock fetchReadiness={fetchReadiness} />);

    expect(await screen.findByTestId("readiness-block-error")).toBeInTheDocument();
  });

  it("renders the coin x source coverage table (coverage filler part 3)", async () => {
    const fetchReadiness = vi.fn().mockResolvedValue({
      ...FIXTURE,
      coverage_sources: [
        { source: "perp_oi", weight: 12 },
        { source: "github_dev", weight: 8 },
      ],
      coverage: [
        {
          symbol: "AAA",
          covered_weight: 0,
          cells: [
            { source: "perp_oi", state: "does-not-exist", days: 0, reason: "no-market", checked: "2026-12-31" },
            { source: "github_dev", state: "filling", days: 9, counts_from: "2026-12-30" },
          ],
        },
        {
          symbol: "BBB",
          covered_weight: 20,
          cells: [
            { source: "perp_oi", state: "ok", days: 365 },
            { source: "github_dev", state: "ok", days: 28 },
          ],
        },
      ],
    });
    render(<ReadinessBlock fetchReadiness={fetchReadiness} />);
    expect(await screen.findByTestId("coverage-table")).toBeInTheDocument();
    expect(screen.getByTestId("coverage-table-block")).toHaveTextContent("1 of 2 coins have every source");
    expect(screen.getByTestId("coverage-cell-AAA-perp_oi")).toHaveTextContent("n/a");
    expect(screen.getByTestId("coverage-cell-AAA-perp_oi")).toHaveAttribute("title", "perp_oi: does not exist: no perp market (looked up 2026-12-31)");
    const filling = screen.getByTestId("coverage-cell-AAA-github_dev");
    expect(filling).toHaveTextContent("9d");
    expect(filling).toHaveAttribute("title", expect.stringContaining("can count from 2026-12-30"));
    expect(screen.getByTestId("coverage-cell-BBB-perp_oi")).toHaveTextContent("\u2713");
  });

  it("shows a measured source that does not count, with the reason, and both sums", async () => {
    const fetchReadiness = vi.fn().mockResolvedValue({
      ...FIXTURE,
      coverage_sources: [{ source: "farcaster", weight: 4 }, { source: "trends", weight: 11 }],
      coverage: [
        { symbol: "LEO", covered_weight: 11, measured_weight: 15,
          cells: [{ source: "farcaster", state: "measured", days: 40, reason: "few-voices" }, { source: "trends", state: "ok", days: 90 }] },
      ],
    });
    render(<ReadinessBlock fetchReadiness={fetchReadiness} />);
    const cell = await screen.findByTestId("coverage-cell-LEO-farcaster");
    expect(cell).toHaveTextContent("\u25cb");
    expect(cell).toHaveAttribute("title", "farcaster: measured (40 days), not counted: too few different voices this week");
    expect(screen.getByTestId("coverage-row-LEO")).toHaveTextContent("LEO11.015.0");
    expect(screen.getByTestId("coverage-table-block")).toHaveTextContent("0 of 1 coins have every source");
  });

  it("marks a source the page cannot use today as behind, not scoring", async () => {
    const fetchReadiness = vi.fn().mockResolvedValue({
      ...FIXTURE,
      coverage_sources: [{ source: "defillama", weight: 8 }],
      coverage: [
        { symbol: "KCS", covered_weight: 0,
          cells: [{ source: "defillama", state: "behind", days: 300, last_day: "2026-12-18" }] },
      ],
    });
    render(<ReadinessBlock fetchReadiness={fetchReadiness} />);
    const cell = await screen.findByTestId("coverage-cell-KCS-defillama");
    expect(cell).toHaveTextContent("!");
    expect(cell).toHaveAttribute("title", expect.stringContaining("newest day 2026-12-18"));
    expect(screen.getByTestId("coverage-table-block")).toHaveTextContent("0 of 1 coins have every source");
  });

  it("hides the coverage table when the API sends none", async () => {
    render(<ReadinessBlock fetchReadiness={vi.fn().mockResolvedValue(FIXTURE)} />);
    expect(await screen.findByTestId("readiness-block")).toBeInTheDocument();
    expect(screen.queryByTestId("coverage-table")).toBeNull();
  });
});
