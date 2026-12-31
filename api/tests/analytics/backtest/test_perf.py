"""Eight years of hours, six cost cells and two yardsticks in 20 seconds and 1.5 GB (Step 5 gate G16). Made-up prices."""
from __future__ import annotations

from pathlib import Path
import sys
import threading
import time

import numpy as np
import pandas as pd
import pytest

from api.analytics.backtest import run as runs
from api.data import catalog_store as cs
from api.scripts import made_up_store as made
from api.tests.analytics.backtest.test_fast_path import a_spec

LIMIT_S, LIMIT_BYTES = 20.0, int(1.5 * 1024 ** 3)


def eight_years(folder):
    grid, rng = pd.date_range("2019-01-01", "2026-12-01", freq="h", tz="UTC", inclusive="left"), np.random.default_rng(3)
    close = 5_000 * np.exp(np.cumsum(rng.normal(0, 0.004, len(grid))))
    opened = np.r_[5_000, close[:-1]]
    series = {f"ohlcv:hyperliquid-perp-all:BTC:1h:{k}": v for k, v in
              {"open": opened, "close": close, "high": np.maximum(opened, close) * 1.002, "low": np.minimum(opened, close) * 0.998}.items()}
    series |= {f"ohlcv:binance-usdm-hourly:{c}USDT:1h:close": close * k for c, k in (("BTC", 1.0), ("ETH", 0.05))}
    series["funding:hyperliquid-perp-all:BTC:1h:rate"] = rng.normal(1e-5, 3e-5, len(grid))
    series["perp:hyperliquid:BTC:1d:impact_spread_bps"] = rng.lognormal(0, 0.3, len(grid))
    with made.opened(folder):
        cs.lake_root().mkdir(parents=True)
        (cs.lake_root() / made.MARK).write_text("made up", encoding="utf-8")
        for sid, values in series.items():
            day = sid.split(":")[3] == "1d"
            rows = pd.DataFrame({"series_id": sid, "event_ts_utc": grid[::24] if day else grid, "value": values[::24] if day else values, "quality_flag": "backfill"})
            cs.append_batch("raw_exchange", rows, knowledge_ts_utc=None, source_version_base=f"{made.MADE_UP}1#0000000000000003", run_meta={"dataset_id": made.DATASET})


@pytest.mark.timing
def test_eight_years_in_twenty_seconds(tmp_path):
    eight_years(tmp_path / "store")
    peak, stop = [0], threading.Event()

    def watch():
        while not stop.wait(0.05):
            peak[0] = max(peak[0], int(Path("/proc/self/statm").read_text().split()[1]) * 4096 if sys.platform == "linux" else 0)

    thread = threading.Thread(target=watch, daemon=True)
    thread.start()
    with made.opened(tmp_path / "store"):
        spec = a_spec(runs.data.newest_run(), period=dict(start="2019-01-02", end="2026-11-30"), signal_lane="htf", sizing=dict(gross_exposure=0.5, mode="compounding"),
                      margin=dict(mode="isolated", leverage=1))
        began = time.perf_counter()
        got = runs.run(spec, tmp_path / "out")
        took = time.perf_counter() - began
    stop.set()
    thread.join()
    print(f"{took:.1f} s, {peak[0] / 1024 ** 2:.0f} MB")
    assert got["decisions"] == 2_890 and got["results"]["taker-1x"]["fills"] > 1_000
    if sys.platform == "linux":                                       # the owner's PC is slower; the server is measured by hand
        assert took <= LIMIT_S and peak[0] <= LIMIT_BYTES
