"""Open interest of coins whose only futures market is a small one (Narrative PR D; owner 31-12-26).

The other futures collectors find a coin by its ticker on Binance, Hyperliquid's main list, Bybit and OKX. These four are on none of
them, so each names its one market here, looked up and tried on 31-12-26:

- PEARL: `io:PRL`, a builder market of Hyperliquid. Coins times price in dollars, in the plain store `perp_oi_builder`.
- BGB, GT, WBT: their own exchange, which we do not ask (terms). CoinGecko states the dollars per exchange, "via CoinGecko". That history
  is only written encrypted (`coingecko_store`), one number a day, and never feeds a trade (`trading_policy`: "perp:coingecko:").

A ticker proves nothing: `PRL` is also Perle, and CoinGecko itself calls that `pearl-2` at three exchanges. So the first day of a market needs
a price within `FIRST_MAX` of CoinGecko's price of the coin. After that only a price more than `LATER_MAX` away stops it: a day that is
not stored is lost, so a missing price of the coin does not.
One coin has one market: a history never changes its source. A market that is gone from a good answer gets the day it ended, never a 0.
The past cannot be asked: a missed day stays missing.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path
import time

import httpx

from api.data import cache
from api.data.attention import perp_fetch, source_halt, web_evidence
from api.data.pair_trading import coingecko_client, coingecko_store, collector

STORE_BUILDER = "perp_oi_builder"
STORE_CG = "perp_oi_cg"                                              # this is a name only: `registry.read_series` asks `history`
CG_SOURCE = "coingecko-derivatives-exchanges"
FIRST_MAX, LATER_MAX = 0.10, 0.30


@dataclass(frozen=True)
class FuturesListing:
    symbol: str
    coin_id: str                                                     # CoinGecko
    exchange: str                                                    # "hyperliquid", or CoinGecko's derivatives exchange id
    name: str                                                        # as the exchange writes it


MARKETS = (
    FuturesListing("PEARL", "pearl-2", "hyperliquid", "io:PRL"),
    FuturesListing("BGB", "bitget-token", "bitget_futures", "BGBUSDT_UMCBL"),
    FuturesListing("GT", "gatechain-token", "gate_futures", "GT_USDT"),
    FuturesListing("WBT", "whitebit", "whitebit_futures", "WBT_PERP"),
)


class MarketChanged(Exception):
    """The history here belongs to another market."""


class Unavailable(Exception):
    """No good answer: nothing is known, so nothing changes."""


@dataclass(frozen=True)
class Seen:
    usd: float
    price: float
    base: float | None = None


def _accepted_path():
    return cache.cache_root() / "attention" / "markets" / "small_futures.json"


def accepted() -> dict[str, dict]:
    path = _accepted_path()
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _positive(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def _cg(ctx: collector.Context, path: str, params: dict, transport: httpx.Client | None):
    res = coingecko_client.get(CG_SOURCE, path, params, ctx=ctx, transport=transport)
    if not res.ok:
        raise Unavailable(res.reason)
    try:
        doc = json.loads(res.body)
    except ValueError as exc:
        raise Unavailable("unreadable body") from exc
    if not isinstance(doc, dict):
        raise Unavailable("unreadable body")
    return doc


def coin_prices(coin_ids: Iterable[str], *, now: datetime, sleep, transport: httpx.Client | None = None, ledger=None) -> dict[str, float]:
    """CoinGecko's price of each coin, to check an address or a market against. Not kept anywhere. {} without an answer."""
    ctx = collector.Context(clock=now.timestamp, sleep=sleep, **({"ledger": ledger} if ledger is not None else {}))
    try:
        return _prices(ctx, coin_ids, transport)
    except Unavailable:
        return {}


def _prices(ctx, coin_ids: Iterable[str], transport) -> dict[str, float]:
    doc = _cg(ctx, "/simple/price", {"ids": ",".join(coin_ids), "vs_currencies": "usd"}, transport)
    return {i: p for i, row in doc.items() if isinstance(row, dict) and (p := _positive(row.get("usd")))}


def _from_coingecko(ctx, market: FuturesListing, transport) -> Seen | None:
    """None: the exchange answered, and does not have the market any more."""
    doc = _cg(ctx, f"/derivatives/exchanges/{market.exchange}", {"include_tickers": "unexpired"}, transport)
    tickers = doc.get("tickers")
    if not isinstance(tickers, list) or not tickers:
        raise Unavailable("no tickers")                              # an exchange without any market is a broken answer
    rows = [t for t in tickers if isinstance(t, dict) and t.get("symbol") == market.name and t.get("contract_type") == "perpetual"]
    if not rows:
        return None
    if len(rows) > 1 or rows[0].get("coin_id") != market.coin_id:
        raise Unavailable("another coin")
    usd, last = _positive(rows[0].get("open_interest_usd")), rows[0].get("converted_last")
    price = _positive(last.get("usd")) if isinstance(last, dict) else None
    if usd is None or price is None:
        raise Unavailable("no number")
    return Seen(usd, price)


def _from_builder(market: FuturesListing, client, sleep, now) -> Seen | None:
    notes: list[str] = []
    try:
        listed = perp_fetch.fetch_hl_ctx(client=client, sleep=sleep, now=now, dex=market.name.split(":")[0], notes=notes)
    except perp_fetch.SourceStopped as exc:
        raise Unavailable(exc.reason) from exc
    if not listed:
        raise Unavailable("no answer")
    ctx = listed.get(market.name)
    if ctx is None:
        return None
    usd = _positive(ctx.open_interest * ctx.oracle_px)
    if usd is None:
        raise Unavailable("no number")
    return Seen(usd, ctx.oracle_px, ctx.open_interest)


def _record(symbol: str) -> dict | None:
    got = coingecko_store.newest_key(CG_SOURCE, symbol)
    if got is not None and got[1].value is None:
        raise OSError(coingecko_store.UNREADABLE)
    return got[1].value if got else None


def history(symbol: str) -> list[tuple[date, float]]:
    """The days of a coin that comes via CoinGecko. A file that does not open raises, it is never "no history"."""
    return [(date.fromisoformat(d), float(v)) for d, v in (_record(symbol) or {"days": []})["days"]]


def files(symbol: str) -> list[Path]:
    """The encrypted file of a coin that comes via CoinGecko, if there is one: another file is another history."""
    return coingecko_store.key_files(CG_SOURCE, symbol)


def _store(market: FuturesListing, day: date, seen: Seen, now: datetime) -> bool:
    if market.exchange == "hyperliquid":
        return web_evidence.commit_points(
            STORE_BUILDER, market.symbol,
            [(day, seen.usd, False, "hyperliquid", {"window_end_utc": now.isoformat(), "base_oi": seen.base, "scale": 1})],
            now=now, method="hl-builder-meta-and-ctxs", positive=True) == 1
    record = _record(market.symbol)
    if record and (record["exchange"], record["market"]) != (market.exchange, market.name):
        raise MarketChanged                                          # also when the list of accepted markets was lost
    days = history(market.symbol)
    if any(d >= day for d, _ in days):
        return False                                                 # the first answer of a day counts
    coingecko_store.replace_newest(CG_SOURCE, market.symbol, {
        "coin_id": market.coin_id, "exchange": market.exchange, "market": market.name,
        "days": [*((d.isoformat(), v) for d, v in days), (day.isoformat(), seen.usd)]}, fetched_at=now)
    return True


def run(symbols: Iterable[str], client: httpx.Client | None, today: date, sleep: Callable[[float], None] = time.sleep, *,
        now: datetime | None = None, universe_counts: Mapping[str, int] | None = None, cg_transport: httpx.Client | None = None,
        ledger=None) -> str:
    """One fixed-token line: how many of the markets were stored, and what was wrong with the others."""
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    wanted = {str(s).strip().upper() for s in symbols}
    markets = [m for m in MARKETS if m.symbol in wanted and (universe_counts or {}).get(m.symbol, 1) == 1]
    if not markets:
        return "ok 0/0"
    ctx = collector.Context(clock=now_utc.timestamp, sleep=sleep, **({"ledger": ledger} if ledger is not None else {}))
    known, wrong, stored = accepted(), {}, 0
    try:
        prices = _prices(ctx, [m.coin_id for m in markets], cg_transport)
    except Unavailable:
        prices = {}
    hyperliquid_off = source_halt.is_halted("perp_oi", now=now_utc)[0]
    for m in markets:
        have = known.get(m.symbol)
        if have and (have["exchange"], have["market"]) != (m.exchange, m.name):
            wrong[m.symbol] = "market-changed"                       # the old history would go on with another source
            continue
        try:
            if m.exchange == "hyperliquid" and hyperliquid_off:
                raise Unavailable("halted")
            seen = _from_builder(m, client, sleep, now_utc) if m.exchange == "hyperliquid" else _from_coingecko(ctx, m, cg_transport)
        except Unavailable:
            wrong[m.symbol] = "unavailable"
            continue
        if seen is None:
            wrong[m.symbol] = "ended"
            if have and not have.get("ended"):
                have["ended"] = today.isoformat()
            continue
        price = prices.get(m.coin_id)
        off = abs(seen.price / price - 1) if price else None
        if off is None and not have:
            wrong[m.symbol] = "no-price"
            continue
        if off is not None and off > (LATER_MAX if have else FIRST_MAX):
            wrong[m.symbol] = "price-differs"
            continue
        try:
            stored += _store(m, today - timedelta(days=1), seen, now_utc)
        except MarketChanged:
            wrong[m.symbol] = "market-changed"
            continue
        except OSError:
            wrong[m.symbol] = "locked"
            continue
        if have:
            have.pop("ended", None)
        else:
            known[m.symbol] = {"coin_id": m.coin_id, "exchange": m.exchange, "market": m.name, "since": today.isoformat(), "price_off": round(off, 4)}
    if known:
        _accepted_path().parent.mkdir(parents=True, exist_ok=True)
        cache._atomic_write_json(known, _accepted_path())
    said = ",".join(f"{s}:{w}" for s, w in sorted(wrong.items())) or "none"
    return f"{'partial' if wrong else 'ok'} {stored}/{len(markets)} wrong={said}"
