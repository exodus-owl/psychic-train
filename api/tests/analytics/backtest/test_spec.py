"""The description of a replay: what is refused, and with which code (part of G2)."""
from __future__ import annotations

import json
import subprocess
import sys

import pandas as pd
import pytest

from api.analytics.backtest import spec as sp

CONFIG = {"name": "m", "inputs": [{"id": "vix", "source_id": "btc.1m.sma12", "lane": "htf", "contribute": True, "weight": 1.0,
                                   "suggestion": {"lower": -5.0, "upper": 5.0, "higher_is_positive": True}}],
          "boundaries": {"cycle": 0.3, "htf": 0.3, "mtf": 0.3, "ltf": 0.3}, "cycle_influence": {"htf": 0.0, "mtf": 0.0, "ltf": 0.0}}
SINGLE = {"kind": "direction_single", "v": 1, "period": {"start": "2026-01-01", "end": "2026-06-30"}, "venue": "hyperliquid",
          "decision_time": "00:05:00", "execution": {"mode": "next_open", "latency_bars": 0},
          "margin": {"mode": "isolated", "leverage": 2.0}, "sizing": {"gross_exposure": 1.0, "mode": "compounding"},
          "initial_equity": 10000.0, "ingest_cutoff": 42, "instrument": "hl:BTC", "direction_config": CONFIG, "signal_lane": "htf"}
BASKET = {**{k: v for k, v in SINGLE.items() if k not in ("instrument", "signal_lane")}, "kind": "basket", "signal": {"lane": "htf"},
          "legs": [{"instrument": "hl:SOL", "weight": 0.5}, {"instrument": "hl:HYPE", "weight": -0.5}], "hedge": {"instrument": "hl:BTC", "window_days": 60},
          "short_policy": "short"}


def changed(base, path, value):
    out = json.loads(json.dumps(base))
    at = out
    *way, last = path.split(".")
    for step in way:
        at = at[int(step)] if step.isdigit() else at[step]
    if value is None:
        del at[last]
    else:
        at[last] = value
    return out


def code(raw, most=40.0):
    try:
        sp.check(sp.parse(json.dumps(raw)), lambda name, day: most)
    except sp.SpecError as e:
        return e.code
    return None


def test_the_two_examples_are_good():
    assert code(SINGLE) is None and code(BASKET) is None
    single = sp.parse(json.dumps(SINGLE))
    assert (single.short_policy, single.degraded_policy) == ("flat", "flat")
    assert sp.parse(json.dumps(BASKET)).instruments == ("hl:SOL", "hl:HYPE", "hl:BTC")


@pytest.mark.parametrize(("path", "value", "expected"), [
    ("ingest_cutoff", None, "ingest-cutoff-required"),
    ("margin.mode", "cross", "cross-margin-unsupported"),
    ("margin.leverage", None, "validation-error"),
    ("sizing.gross_exposure", None, "validation-error"),
    ("sizing.gross_exposure", 2.1, "gross-above-leverage"),
    ("decision_time", "00:00:59", "clock-before-availability"),
    ("decision_time", "00:05:00Z", "clock-before-availability"),
    ("direction_config.inputs.0.source_id", "liqtide.1m.net_liquidity", "unsupported-source"),
    ("direction_config.inputs.0.source_id", "justowling_htf_bottom_evidence", "unsupported-source"),
    ("direction_config.inputs.0.source_id", "coinmetrics:btc", "unsupported-source"),
    ("direction_config.inputs.0.source_id", "btc.1d.sma50", "unsupported-source"),
    ("direction_config.inputs.0.suggestion", None, "validation-error"),
    ("period.end", "2025-12-31", "validation-error"),
    ("execution.twap_bars", 4, "validation-error"),
    ("execution.mode", "twap", "validation-error"),
    ("initial_equity", 0, "validation-error"),
    ("fee_bps", 1, "validation-error"),
])
def test_what_is_refused(path, value, expected):
    assert code(changed(SINGLE, path, value)) == expected


def test_the_sources_are_the_ones_of_the_compass():
    """Its own two lists, and the model the owner saved on 30-12-26 goes through."""
    from api.analytics import direction_listed, direction_sources
    from api.analytics.direction_state.start_model import START_MODEL

    made = direction_sources.price_sources(pd.Timestamp("2026-12-30T00:00:00Z"), daily=lambda symbol, today: pd.DataFrame())
    assert sp.SOURCES == {s["id"] for s in made} | {s.id for s in direction_listed.LIST}
    assert code({**SINGLE, "direction_config": START_MODEL.config.model_dump(mode="json")}) is None
    assert code(changed(SINGLE, "direction_config.inputs.0.source_id", direction_listed.LIST[0].id)) is None


def test_a_source_that_counts_needs_its_limits():
    raw = json.loads(json.dumps(SINGLE))
    raw["direction_config"]["inputs"][0]["suggestion"] = None
    assert code(raw) == "missing-suggestion-rule"
    raw["direction_config"]["inputs"][0]["contribute"] = False
    assert code(raw) is None


def test_more_leverage_than_the_exchange_allows():
    assert code(SINGLE, most=1.5) == "leverage-exceeds-tier"


@pytest.mark.parametrize(("path", "value"), [
    ("legs.0.weight", 0.6), ("legs.1.instrument", "hl:SOL"), ("hedge.instrument", "hl:SOL"), ("hedge.window_days", None), ("short_policy", None), ("direction_config", None),
    ("signal", {"series": "lake:my-positions", "max_age_hours": 48}), ("signal", {"series": "lake:my-positions"})])
def test_a_basket_that_does_not_add_up(path, value):
    assert code(changed(BASKET, path, value)) == "validation-error"


def test_the_name_follows_the_content():
    a, b = sp.parse(json.dumps(SINGLE)), sp.parse(json.dumps(dict(reversed(SINGLE.items()))))
    assert sp.digest(a) == sp.digest(b) != sp.digest(sp.parse(json.dumps(changed(SINGLE, "ingest_cutoff", 43))))


def test_the_api_can_import_it_without_the_calculation():
    """The site may offer and check a description; pandas and the store stay with the worker. NumPy comes with the settings of the strategies,
    which stand beside their rules (plan P8); the API has it loaded anyway."""
    seen = subprocess.run([sys.executable, "-c", "import sys, api.analytics.backtest.spec; print(sorted({'pandas', 'duckdb', 'httpx'} & set(sys.modules)))"],
                          capture_output=True, text=True, check=True)
    assert seen.stdout.strip() == "[]"
