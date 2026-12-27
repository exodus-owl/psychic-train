"""Regression guard for QD-24 (F21): type annotations must resolve without NameError.

With `from __future__ import annotations`, undefined names in function
annotations pass import time silently but break `typing.get_type_hints()` and
static type checkers / linters (Ruff F821).
"""
from __future__ import annotations

import typing

from api.data.perp.sources import hyperliquid_funding
from api.scripts import backfill_pytrends_history


def test_hyperliquid_funding_annotations_resolve() -> None:
    hints = typing.get_type_hints(hyperliquid_funding.fetch_funding)
    assert "client" in hints


def test_backfill_pytrends_history_annotations_resolve() -> None:
    hints = typing.get_type_hints(backfill_pytrends_history.chained_daily)
    assert "return" in hints
