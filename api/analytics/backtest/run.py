"""One replay from its description to its files (Step 5 spec (a)): six cost cells, and the two yardsticks beside them.

The same description on the same load of the store, with the same code and tables, gives the same bytes; `run_digest` names that."""
from __future__ import annotations

from collections import Counter
import datetime as dt
import hashlib
import json
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd
import pyarrow as pa

from api.analytics.backtest import clock, compass, costs, data, direction_single, engine, margin, market, report, spec as specs
from api.analytics.backtest.ledger import Account
from api.data import cache
from api.data.attention.collector_heartbeat import code_version

YARDSTICKS = ("always-long", "constant-mix")                         # the second: every day the average position of the strategy
MARKS = ("mark-proxy", "oracle-proxy")                               # bars of trades stand in for the exchange's own two prices


def _ms(day: dt.date) -> int:
    return int(pd.Timestamp(day, tz="UTC").value // 1_000_000)


def run_digest(spec: specs.DirectionSingle, commit: str | None) -> str:
    tables = [hashlib.sha256(path.read_bytes()).hexdigest() for path in (margin.PATH, costs.PRIOR_PATH)]
    versions = [np.__version__, pd.__version__, pa.__version__, duckdb.__version__]
    return hashlib.sha256(json.dumps([specs.digest(spec), commit, versions, tables]).encode()).hexdigest()


def run(spec: specs.DirectionSingle, folder: Path, *, walk: type[compass.Compass] = compass.QuickCompass) -> dict[str, Any]:
    """Writes `result.json` and the tables into `folder`, which must not exist yet, and gives the result."""
    data.only_made_up_prices()                                       # before anything is read
    if spec.ingest_cutoff > (newest := data.newest_run()):
        raise specs.SpecError("ingest-cutoff-required", f"the newest load is {newest}")
    book = margin.TierBook.load()
    specs.check(spec, lambda name, day: book.at(name, _ms(day))[0][0].leverage)
    start, end = _ms(spec.period.start), _ms(spec.period.end) + market.DAY
    moments = clock.decisions(spec.period, spec.decision_time)
    times = [pd.Timestamp(int(t), unit="ms", tz="UTC") for t in moments]
    how = {"first": times[0], "last": times[-1]} if walk is compass.QuickCompass else {}
    seen = walk(spec.direction_config, ingest_cutoff=spec.ingest_cutoff, **how)
    readings = [seen.at(t) for t in times]
    lanes = [r.lanes[spec.signal_lane] for r in readings]
    if all(r.known is None for r in readings):
        raise specs.SpecError("no-causal-history", "nothing was known yet at any decision of this period")
    shares = [direction_single.share(spec, lane) for lane in lanes]
    known = [None if r.known is None else int(r.known.value // 1_000_000) for r in readings]
    world = market.load(spec.instruments, spec.venue, start, end, ingest_cutoff=spec.ingest_cutoff)

    def replay(cell: costs.Cell, wanted: list[float | None]) -> engine.Run:
        return engine.replay(world, moments.tolist(), direction_single.decider(spec, wanted), Account(spec.initial_equity), cell, venue=spec.venue,
                             leverage=spec.margin.leverage, execution=spec.execution, tiers=book, knowledge=known,
                             keep_rest=spec.after_liquidation == "by_the_exchange")

    runs = {f"{cell.role}-{cell.times:g}x": replay(cell, shares) for cell in costs.CELLS}
    headline = next(iter(runs.values()))
    beside: dict[str, Any] = {}
    for name, part in zip(YARDSTICKS, (spec.sizing.gross_exposure, headline.exposure)):
        try:
            runs[name] = replay(costs.HEADLINE, [part] * len(shares))
        except engine.DataGap as e:                                  # it holds a position in hours where the strategy had none
            beside[name] = {"not_possible": str(e)}

    days, exact = (end - start) // market.DAY, spec.sizing.mode == "fixed_notional"
    tables, found = {}, {}
    for name, done in runs.items():
        rows = report.ledger(done)
        per_day = report.by_day(rows, start, days, done.account.start)
        (beside if name in YARDSTICKS else found)[name] = report.summary(done, rows, per_day, world.hours, exact=exact)
        tables[f"days-{name}"] = per_day
        if done is headline:
            tables |= {"ledger": rows, "fills": pd.DataFrame(done.fills, columns=engine.Fill._fields)}
    tables["decisions"] = pd.DataFrame({"t_ms": moments, "known_ms": pd.array(known, "Int64"), "share": pd.array(shares, "Float64"),
                                        "code": [lane["code"] for lane in lanes]})
    commit = code_version()
    late = Counter(sid for r in readings for sid, source in r.sources.items() if source["status"] != "ok")
    result = {"label": report.LABEL, "run_digest": run_digest(spec, commit), "spec_sha256": specs.digest(spec), "commit": commit,
              "ingest_cutoff": spec.ingest_cutoff, "spec": spec.model_dump(mode="json"), "decisions": len(shares),
              "without_a_reading": sum(s is None for s in shares), "source_not_ready": dict(sorted(late.items())),
              "marks": sorted({*MARKS, *headline.marks}), "results": found, "yardsticks": beside,
              "clamped_rates": {coin: hours.clamped for coin, hours in world.legs.items()}}
    folder.mkdir(parents=True)
    for name, table in tables.items():
        cache._atomic_to_parquet(table, folder / f"{name}.parquet")
    cache._atomic_write_json(result, folder / "result.json")
    return result
