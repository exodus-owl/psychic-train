"""A research store with made-up prices: the only one on which a replay may show a result before Step 6 (plan P7).

    uv run --project api python -m api.scripts.made_up_store <empty folder> [--seed 1]

It is unfriendly on purpose: later corrections, missing hours, jumps, a coin that leaves the exchange, a coin whose funding
period changes, hours without a spread, and live rows that come in some minutes after midnight. The same seed gives the same
values. Never the real store: it takes a folder that is empty or not there yet, and marks it."""
from __future__ import annotations

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pandas as pd

from api.analytics.backtest.data import MADE_UP, MARK
from api.data import cache, catalog_store as cs

START, LIVE, END = (pd.Timestamp(d, tz="UTC") for d in ("2025-01-01", "2026-06-08", "2026-06-29"))
GONE_AT = pd.Timestamp("2026-04-10T12:00Z")                       # the last hour of the coin GONE
FUNDING_FROM = pd.Timestamp("2025-06-01", tz="UTC")               # before it only Binance's, for BTC and ETH
FOUR_HOURLY_FROM = pd.Timestamp("2026-03-01", tz="UTC")           # ETH at Binance is paid every four hours from here
SPREADS_FROM = pd.Timestamp("2026-06-08", tz="UTC")
MISSING = {"BTC": pd.Timestamp("2025-04-07T07:00Z"), "SOL": pd.Timestamp("2026-06-12T09:00Z")}
JUMPS = {"BTC": (pd.Timestamp("2025-10-10T21:00Z"), -0.16), "SOL": (pd.Timestamp("2026-05-05T03:00Z"), 0.22)}
LATE = pd.Timedelta(minutes=5, seconds=30)                        # a day is stored this long after it ended
HOUR, DAY = pd.Timedelta(hours=1), pd.Timedelta(days=1)
DATASET = "lake_made_up"                                          # rows of a `lake_` job may be below zero, as funding is
COINS = {"BTC": (60_000.0, 0.005), "ETH": (3_000.0, 0.006), "SOL": (150.0, 0.009), "GONE": (2.0, 0.012)}


def _walk(rng: np.random.Generator, coin: str, market: np.ndarray, grid: pd.DatetimeIndex) -> pd.DataFrame:
    """Bars of an hour. The open is the last close, except at a jump."""
    first, noise = COINS[coin]
    moves = market * noise * 0.7 + rng.normal(0, noise * 0.7, len(grid))
    gap = np.zeros(len(grid))
    if coin in JUMPS:
        gap[grid.get_loc(JUMPS[coin][0])] = np.log1p(JUMPS[coin][1])
    close = first * np.exp(np.cumsum(moves + gap))
    before = np.r_[first, close[:-1]]
    opened = before * np.exp(gap)
    wick = np.abs(rng.normal(0, noise / 2, (2, len(grid))))
    return pd.DataFrame({"open": opened, "high": np.maximum(opened, close) * (1 + wick[0]), "low": np.minimum(opened, close) * (1 - wick[1]),
                         "close": close, "volume": rng.lognormal(6, 0.5, len(grid))}, index=grid)


def _days(hours: pd.DataFrame) -> pd.DataFrame:
    return hours.resample("1D").agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})


def _series(rng: np.random.Generator) -> tuple[dict[str, pd.Series], dict[str, pd.Series], dict[str, pd.Series]]:
    """Everything that ever happens, by class: exchange rows, snapshots of an hour, FRED values by day."""
    grid = pd.date_range(START, END, freq="h", inclusive="left")
    market = rng.normal(0, 1, len(grid))
    raw: dict[str, pd.Series] = {}
    snaps: dict[str, pd.Series] = {}
    for coin in COINS:
        bars = _walk(rng, coin, market, grid)
        if coin == "GONE":
            bars = bars[:GONE_AT]
        kept = bars.drop(MISSING[coin]) if coin in MISSING else bars
        for field in bars:
            raw[f"ohlcv:hyperliquid-perp-all:{coin}:1h:{field}"] = kept[field]
            raw[f"ohlcv:hyperliquid-perp-all:{coin}:1d:{field}"] = _days(bars)[field]
        rate = pd.Series(rng.normal(1.25e-5, 3e-5, len(bars)), bars.index)
        raw[f"funding:hyperliquid-perp-all:{coin}:1h:rate"] = rate[FUNDING_FROM:]         # at the hour that opens the period
        spread = pd.Series(rng.lognormal(0 if coin in ("BTC", "ETH") else 1.2, 0.3, len(bars)), bars.index)[SPREADS_FROM:]
        if len(spread):
            snaps[f"perp:hyperliquid-ctx:{coin}:1h:impact_spread_bps"] = spread[spread.index.hour != 13]
        if coin in ("BTC", "ETH"):
            pair = f"{coin}USDT"
            other = kept * (1 + rng.normal(0, 2e-4, (len(kept), 1)))
            for field in ("open", "high", "low", "close", "volume"):
                raw[f"ohlcv:binance-usdm-hourly:{pair}:1h:{field}"] = other[field]
                raw[f"ohlcv:binance-usdm:{pair}:1d:{field}"] = _days(other)[field]
            raw[f"ohlcv:binance-usdm-hourly:{pair}:1h:taker_buy_volume"] = other["volume"] * rng.uniform(0.4, 0.6, len(other))
            raw[f"perp:binance-usdm-metrics:{pair}:1h:open_interest_coin"] = pd.Series(80_000 * np.exp(np.cumsum(rng.normal(0, 0.002, len(grid)))), grid)
            raw[f"perp:binance-usdm-metrics:{pair}:1h:premium_index"] = pd.Series(rng.normal(-1e-4, 2e-4, len(grid)), grid)
            eight = pd.Series(rng.normal(1e-4, 1e-4, len(grid[::8])), grid[::8])
            raw[f"funding:binance-usdm:{pair}:8h:rate"] = eight[:FOUR_HOURLY_FROM - HOUR] if coin == "ETH" else eight
            if coin == "ETH":
                four = grid[grid >= FOUR_HOURLY_FROM][::4]
                raw[f"funding:binance-usdm:{pair}:4h:rate"] = pd.Series(rng.normal(5e-5, 5e-5, len(four)), four)
    work = pd.date_range(START - pd.Timedelta(days=200), END - DAY, freq="B")
    level = {"VIXCLS": 18, "VXVCLS": 20, "BAA10Y": 1.8, "T10Y2Y": 0.4, "DGS10": 4.2}
    fred = {f"macro:fred:{name}:-:value": pd.Series(at * np.exp(np.cumsum(rng.normal(0, 0.01, len(work)))), work) for name, at in level.items()}
    return raw, snaps, fred


def _batch(parts: dict[str, pd.Series], first: pd.Timestamp | None, end: pd.Timestamp, flag: str) -> pd.DataFrame | None:
    frames = [pd.DataFrame({"series_id": sid, "event_ts_utc": cut.index, "value": cut.to_numpy(), "quality_flag": flag})
              for sid, rows in parts.items() if len(cut := rows[(rows.index < end) & (True if first is None else rows.index >= first)])]
    return pd.concat(frames, ignore_index=True) if frames else None


@contextmanager
def opened(folder: Path) -> Iterator[None]:
    """The programs of this process use the store in `folder`."""
    before = cache.CACHE_ROOT
    cache.CACHE_ROOT = Path(folder).absolute() / "cache"
    try:
        yield
    finally:
        cache.CACHE_ROOT = before


def make(folder: Path, seed: int = 1) -> None:
    folder = Path(folder).absolute()
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise SystemExit(f"{folder} is not empty: made-up prices never go beside something else")
    version, clock = f"{MADE_UP}1#{seed:016x}", cs._now
    rng = np.random.default_rng(seed)
    raw, snaps, fred = _series(rng)

    def store(table: str, rows: pd.DataFrame | None, at: pd.Timestamp, known: pd.Series | None = None) -> None:
        if rows is not None:
            cs._now = lambda: at
            done = cs.append_batch(table, rows, knowledge_ts_utc=known, source_version_base=version, run_meta={"dataset_id": DATASET})
            assert not done.rows_refused, f"the store refused {done.rows_refused} made-up rows"

    with opened(folder):
        cs.lake_root().mkdir(parents=True)
        (cs.lake_root() / MARK).write_text("Made-up prices. Written by api/scripts/made_up_store.py, never by hand.\n", encoding="utf-8")
        try:
            store("raw_exchange", _batch(raw, None, LIVE, "backfill"), LIVE + LATE)
            values = _batch(fred, None, END, "ok")
            known = values["event_ts_utc"] + DAY + pd.Timedelta(hours=1)
            again = values.sample(200, random_state=seed)                                  # a correction, nine days later
            both = pd.concat([values, again.assign(value=again["value"] * 1.01)], ignore_index=True)
            store("bitemporal_alfred", both, END, pd.concat([known, known[again.index] + pd.Timedelta(days=9)], ignore_index=True))
            for day in pd.date_range(LIVE, END - DAY, freq="D"):
                at = day + DAY + LATE
                store("raw_exchange", _batch(raw, day, day + DAY, "ok"), at)
                store("immutable_snapshot", _batch(snaps, day, day + DAY, "ok"), at + pd.Timedelta(seconds=20))
                if day.day in (12, 21):                                                     # the exchange corrects a day it gave before
                    late = _batch({s: v for s, v in raw.items() if "hourly:BTCUSDT" in s}, day - DAY, day, "ok")
                    store("raw_exchange", late.assign(value=late["value"] * 1.003), at + pd.Timedelta(hours=5))
        finally:
            cs._now = clock


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="A research store with made-up prices")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args(argv)
    make(args.folder, args.seed)
    print(f"made-up store in {args.folder}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
