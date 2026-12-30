"""Does a replay read the owner's compass exactly as the site did? (Step 5 gates G4 and G6.) By hand, on the PC.

    uv run --project api python -m api.scripts.backtest_parity

- **Lanes:** every stored event is evaluated again from the rules, readings and sources that stand in it. Same bytes.
- **Sources:** every price source in an event is made again from the daily bars the store knew at that moment. Same value, day
  and status.

It opens the history read-only and proves that it did not change. It prints counts and differences, writes nothing, and may
not import anything that knows money (`test_real_prices_locked.py`). Ends with 1 when something differs."""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
import datetime as dt
import hashlib
import json
from typing import Any

import pandas as pd

from api.analytics import direction, direction_sources
from api.analytics.backtest.data import decision_frame, newest_run
from api.data import direction_store as store

# The stored readings came from the page's own bars; the store keeps a copy of them.
PAGE_BARS = {"BTC": "ohlcv:hyperliquid-perp:BTC:1d:close", "ETH": "ohlcv:hyperliquid-perp:ETH:1d:close"}
COMPARED = ("value", "data_day", "status")


def _moment(event: Mapping[str, Any]) -> dt.datetime:
    return dt.datetime.fromisoformat(event["created_utc"].replace("Z", "+00:00"))


def lanes(events: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """An event that was written just after midnight may have been evaluated just before it; that is counted, not hidden."""
    same, midnight, wrong = 0, [], []
    for event in events:
        snapshot, now = event["payload"]["snapshot"], _moment(event)
        wanted = store.canonical(snapshot)

        def again(at: dt.datetime) -> str:
            return store.canonical(direction.evaluate(event["payload"]["state"], [i["source"] for i in snapshot["inputs"]], at))

        if again(now) == wanted:
            same += 1
        elif now.time() < dt.time(0, 0, 1) and again(now - dt.timedelta(seconds=1)) == wanted:
            midnight.append(event["seq"])
        else:
            wrong.append(event["seq"])
    return {"same": same, "over_midnight": midnight, "different": wrong}


def stored_bars(at: pd.Timestamp) -> dict[str, pd.DataFrame]:
    frame = decision_frame(PAGE_BARS.values(), at, ingest_cutoff=newest_run(), availability="exchange_close")
    out = {}
    for symbol, sid in PAGE_BARS.items():
        close = frame.series(sid)
        out[symbol] = pd.DataFrame({"timestamp": close.index, "close": close.to_numpy(), "source": "research store"})
    return out


def sources(events: Iterable[Mapping[str, Any]], bars: Callable[[pd.Timestamp], Mapping[str, pd.DataFrame]] = stored_bars) -> dict[str, Any]:
    """`before_the_bars`: the store has no day yet at that moment, so there is nothing to compare."""
    same, before, wrong = 0, 0, []
    for event in events:
        kept = {i["source_id"]: i["source"] for i in event["payload"]["snapshot"]["inputs"] if i["source_id"].startswith(("btc.", "ethbtc."))}
        if not kept:
            continue
        at = pd.Timestamp(_moment(event))
        there = bars(at)
        made = {s["id"]: s for s in direction_sources.price_sources(
            at.normalize(), lambda symbol, today: there[symbol][there[symbol]["timestamp"] < today])}
        for name, source in kept.items():
            if there["BTC"].empty:
                before += 1
            elif all(made[name][k] == source[k] for k in COMPARED):
                same += 1
            else:
                wrong.append({"event": event["seq"], "source": name, **{k: [source[k], made[name][k]] for k in COMPARED}})
    return {"same": same, "before_the_bars": before, "different": wrong}


def main() -> int:
    path = store.database_path()
    checksum = lambda: hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None  # noqa: E731
    before = checksum()
    events = store.read_events()
    report = {"events": len(events), "lanes": lanes(events), "sources": sources(events), "history_unchanged": before == checksum()}
    print(json.dumps(report, indent=1))
    return 0 if report["history_unchanged"] and not report["lanes"]["different"] and not report["sources"]["different"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
