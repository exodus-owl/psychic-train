"""Answers of `/api/catalog` (Step 2 spec (a), addendum S34)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from api.models.screener import ChartHealth

VintageClass = Literal["bitemporal_alfred", "immutable_snapshot", "raw_exchange", "mutable_warning"]
AvailabilityRule = Literal["as_of_knowledge_ts", "exchange_close_backfill_opt_in", "not_causal_mutable"]
Scale = Literal["linear", "log", "percent", "bps", "zscore", "rank_0_100"]


class SeriesMeta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    series_id: str
    domain: str
    display_name: str
    unit: str
    cadence: str                                 # an interval of the store, `1w`, or `event`
    native_step_ms: int | None                   # None for `event`
    default_scale: Scale
    vintage_class: VintageClass
    causal_availability_rule: AvailabilityRule
    first_event_ms: int | None                   # None: a calculated series whose span is not worked out for a list
    last_event_ms: int | None
    dataset_id: str
    freshness: ChartHealth
    source_kind: Literal["lake", "cache", "page_analytics"]
    ohlc_group: str | None


class CatalogSeriesList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    generated_at: str
    series: list[SeriesMeta]
    next_cursor: str | None = None
    missing: list[str] = []                      # asked by `ids` and not in the catalog
    problems: dict[str, str] = {}                # domain, or `lake` -> why its series may be absent or older
