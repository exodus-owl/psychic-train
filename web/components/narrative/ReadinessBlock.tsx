"use client";

import { useEffect, useState } from "react";
import { fetchDiscoveryReadiness as fetchDefault } from "@/lib/api/discovery";
import type {
  DiscoveryReadinessResponse,
  DiscoveryWindow,
  ReadinessCoverageCell,
} from "@/lib/types/discovery";

export interface ReadinessBlockProps {
  window?: DiscoveryWindow;
  fetchReadiness?: (window: DiscoveryWindow) => Promise<DiscoveryReadinessResponse>;
}

function fmtPct(share: number | null | undefined): string {
  if (share === null || share === undefined || !Number.isFinite(share)) return "\u2014";
  return `${(share * 100).toFixed(1)}%`;
}

function fmtNum(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "\u2014";
  return val.toFixed(1);
}

const CELL_MARK: Record<ReadinessCoverageCell["state"], string> = {
  ok: "\u2713",
  measured: "\u25cb",
  behind: "!",
  filling: "",
  waiting: "\u00b7",
  "does-not-exist": "n/a",
  ended: "\u2014",
};

function cellText(c: ReadinessCoverageCell): string {
  return c.state === "filling" ? `${c.days}d` : CELL_MARK[c.state];
}

const REASON: Record<string, string> = {
  "few-voices": "too few different voices this week",
  "few-trades": "too few trades that day",
  "too-small": "less than 100 dollars of fees a day",
  "chain-traffic": "this is all DEX traffic of its chain, not of the coin",
  "company-page": "this is the article of the company, not of the coin",
};

const NOTHING: Record<string, string> = {
  "no-market": "no perp market",
  "only-a-few-accounts": "only borrowed positions of a few accounts",
  "no-pool": "no DEX pool of the coin",
  "too-thin": "too little of it to say anything",
  "not-the-coin-itself": "what trades is a copy, or another thing with the coin in it",
  "no-public-code": "no public code",
  "no-article": "no article on Wikipedia",
  "too-few-readers": "an article with fewer than 20 readers a day",
};

function cellTitle(c: ReadinessCoverageCell): string {
  switch (c.state) {
    case "ok":
      return `${c.source}: scoring (${c.days} days)`;
    case "measured":
      return `${c.source}: measured (${c.days} days), not counted: ${REASON[c.reason ?? ""] ?? "too little"}`;
    case "behind":
      return `${c.source}: not used today, newest day ${c.last_day ?? "unknown"} (too old or days missing)`;
    case "filling":
      return `${c.source}: filling, ${c.days} days stored${c.counts_from ? `, can count from ${c.counts_from}` : ""}`;
    case "waiting":
      return `${c.source}: nothing stored yet`;
    case "does-not-exist":
      return `${c.source}: does not exist: ${NOTHING[c.reason ?? ""] ?? "nothing to measure"}${c.checked ? ` (looked up ${c.checked})` : ""}`;
    default:
      return `${c.source}: source ended`;
  }
}

/** Coin x source coverage table (coverage filler part 3): which v4 data every universe coin has. */
function CoverageTable({ data }: { data: DiscoveryReadinessResponse }) {
  const cols = data.coverage_sources ?? [];
  const rows = data.coverage ?? [];
  if (rows.length === 0 || cols.length === 0) return null;
  const full = rows.filter((r) => r.cells.every((c) => c.state === "ok" || c.state === "does-not-exist" || c.state === "ended")).length;
  return (
    <div data-testid="coverage-table-block">
      <h3 className="discovery-unranked__title">
        {`Data coverage: ${full} of ${rows.length} coins have every source that can exist`}
      </h3>
      <p className="basket-note">
        {"\u2713 scoring; \u25cb measured, not counted; ! has history but not used today (newest day too old or days missing); Nd filling (days stored so far); \u00b7 nothing stored yet; n/a does not exist (point at it for the reason); \u2014 source ended"}
      </p>
      <div className="table-scroll" role="region" aria-label="Data coverage per coin and source" tabIndex={0}>
        <table className="discovery-coins" data-testid="coverage-table">
          <thead>
            <tr>
              <th scope="col">Coin</th>
              <th scope="col" className="basket-table__num" title="Weight of the sources that count in the score">Counts</th>
              <th scope="col" className="basket-table__num" title="Weight of the sources with at least one stored day">Measured</th>
              {cols.map((c) => (
                <th key={c.source} scope="col" className="basket-table__num" title={`${c.source} (weight ${c.weight})`}>
                  {c.source.replace(/_/g, " ")}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.symbol} data-testid={`coverage-row-${r.symbol}`}>
                <th scope="row">{r.symbol}</th>
                <td className="basket-table__num">{fmtNum(r.covered_weight)}</td>
                <td className="basket-table__num">{fmtNum(r.measured_weight)}</td>
                {r.cells.map((c) => (
                  <td
                    key={c.source}
                    className="basket-table__num"
                    title={cellTitle(c)}
                    data-state={c.state}
                    data-testid={`coverage-cell-${r.symbol}-${c.source}`}
                  >
                    {cellText(c)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** Read-only v4 shadow readiness summary inside the Discovery Sources panel (FR-8, AC-8, D3-9). */
export function ReadinessBlock({ window = 30, fetchReadiness = fetchDefault }: ReadinessBlockProps) {
  const [data, setData] = useState<DiscoveryReadinessResponse | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    let cancelled = false;
    fetchReadiness(window)
      .then((d) => {
        if (!cancelled) setData(d);
      })
      .catch(() => {
        if (!cancelled) setError(true);
      });
    return () => {
      cancelled = true;
    };
  }, [window, fetchReadiness]);

  if (error) {
    return (
      <section data-testid="readiness-block-error" className="discovery-readiness">
        <p className="basket-note basket-note--error">v4 readiness could not be loaded.</p>
      </section>
    );
  }
  if (data === null) {
    return (
      <section data-testid="readiness-block-loading" className="discovery-readiness" aria-busy="true">
        <p className="basket-note">Loading v4 shadow readiness...</p>
      </section>
    );
  }

  return (
    <section data-testid="readiness-block" className="discovery-readiness" aria-label="v4 shadow readiness">
      <h3 className="discovery-unranked__title">
        {`v4 shadow readiness (floor ${data.min_covered_weight} weight): ${data.coins_reaching_floor} of ${data.total_coins} coins (${fmtPct(data.share_reaching_floor)})`}
      </h3>
      <div className="table-scroll" role="region" aria-label="v4 readiness by coin type" tabIndex={0}>
        <table className="discovery-coins" data-testid="readiness-table">
          <thead>
            <tr>
              <th scope="col">Coin type</th>
              <th scope="col" className="basket-table__num">Coins</th>
              <th scope="col" className="basket-table__num">Max weight</th>
              <th scope="col" className="basket-table__num">Median weight</th>
              <th scope="col" className="basket-table__num">{`>= ${data.min_covered_weight} weight`}</th>
            </tr>
          </thead>
          <tbody>
            {data.by_coin_type.map((row) => (
              <tr key={row.coin_type} data-testid={`readiness-row-${row.coin_type}`}>
                <td>{row.label}</td>
                <td className="basket-table__num">{row.coin_count}</td>
                <td className="basket-table__num">{fmtNum(row.max_coverable_weight)}</td>
                <td className="basket-table__num">{fmtNum(row.median_coverable_weight)}</td>
                <td className="basket-table__num">{`${row.coins_reaching_floor} (${fmtPct(row.share_reaching_floor)})`}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <CoverageTable data={data} />
    </section>
  );
}
