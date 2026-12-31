"""Answers of `/api/catalog` (Step 2 spec (a), addendum S34)."""
from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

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
    trading_allowed: bool = False


class CatalogSeriesList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    generated_at: str
    series: list[SeriesMeta]
    next_cursor: str | None = None
    missing: list[str] = []                      # asked by `ids` and not in the catalog
    problems: dict[str, str] = {}                # domain, or `lake` -> why its series may be absent or older


# --- POST /api/catalog/query ------------------------------------------------------------------------------------------

MAX_BODY_BYTES = 65_536
MAX_PANES, MAX_PER_PANE, MAX_SERIES, MAX_STEPS = 8, 6, 24, 6
MAX_SPAN_MS = 20 * 366 * 86_400_000
RETROSPECTIVE = "RETROSPECTIVE · EXPLORATORY ONLY"

# Every `code` of a refused question; the page has one fixed sentence for each.
ErrorCode = Literal[
    "validation-error", "body-too-large", "unknown-series", "unknown-op", "invalid-params", "kind-mismatch", "role-missing",
    "terminal-op-order", "cadence-mismatch", "ohlc-group-incomplete", "availability-not-allowed", "cutoff-without-as-of",
    "decimation-not-allowed", "budget-exceeded", "op-not-allowed-in-scope", "series-not-allowed-in-scope",
    "unknown-domain", "invalid-cursor", "ids-with-filter", "too-many-ids", "invalid-job-id", "unknown-job"]

Ms = Annotated[int, Field(ge=0, le=4_102_444_800_000)]           # up to the year 2100
Id = Annotated[str, Field(min_length=1, max_length=200)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class TransformStep(BaseModel):
    """One operation. Everything besides `op` and `inputs` is a setting of the operation and is checked by it."""
    model_config = ConfigDict(extra="allow", strict=True)

    op: Annotated[str, Field(min_length=1, max_length=40)]
    inputs: dict[Annotated[str, Field(max_length=20)], Id] | None = None


class SeriesQuestion(_Strict):
    ref_id: Annotated[str, Field(min_length=1, max_length=80)]
    kind: Literal["line", "ohlc"]
    series_id: Id | None = None
    ohlc_group: Id | None = None
    availability: Literal["observed", "exchange_close"] = "observed"
    transforms: Annotated[list[TransformStep], Field(max_length=MAX_STEPS)] = []
    decimation: Literal["auto", "minmax", "ohlc", "lttb", "none"] = "auto"


class PaneQuestion(_Strict):
    pane_id: Annotated[str, Field(min_length=1, max_length=80)]
    series: Annotated[list[SeriesQuestion], Field(max_length=MAX_PER_PANE)]


class CatalogQuery(_Strict):
    from_ms: Ms
    to_ms: Ms
    viewport_px: Annotated[int, Field(ge=50, le=4096)]
    scope: Literal["monitoring", "research"] = "monitoring"
    as_of_ms: Ms | None = None                                   # None: the newest values, for looking only
    ingest_cutoff: Annotated[int, Field(ge=0)] | None = None
    panes: Annotated[list[PaneQuestion], Field(max_length=MAX_PANES)]


Numbers = list[float | None]


class OhlcValues(_Strict):
    open: Numbers
    high: Numbers
    low: Numbers
    close: Numbers
    volume: Numbers


class DoneStep(_Strict):
    op: str
    version: int
    op_class: str
    inputs: dict[str, str]
    params: dict[str, Any]


class Decimation(_Strict):
    method: Literal["none", "ohlc", "minmax", "lttb"]
    bucket_ms: int | None
    native_points: int
    output_points: int
    loaded_from_ms: int
    loaded_to_ms: int


class Extras(_Strict):
    aligned: dict[str, Numbers]                                  # as long as `timestamps_ms`
    static: dict[str, Any]


class SeriesAnswer(_Strict):
    ref_id: str
    series_id: str | None
    ohlc_group: str | None
    kind: Literal["line", "ohlc"]
    cadence: str
    native_step_ms: int | None
    state: Literal["ok", "empty", "unavailable", "refused_mutable", "queued", "failed"]
    job_id: str | None = None
    timestamps_ms: list[int] = []
    values: Numbers | None = None
    ohlc: OhlcValues | None = None
    gap_flags: list[bool] = []
    as_of_dates: list[str | None] = []
    transform_chain: list[DoneStep] = []
    causal: bool = True
    badge: str | None = None
    decimation: Decimation | None = None
    extras: Extras | None = None
    anchor_ms: int | None = None                                 # where an operation with a memory began to read
    chart_health: ChartHealth


class PaneAnswer(_Strict):
    pane_id: str
    series: list[SeriesAnswer]


class CatalogMarker(_Strict):
    timestamp_ms: int
    kind: Literal["user", "change_point", "event"]
    label: str | None
    ref_id: str | None
    op: str | None


class CatalogQueryResponse(_Strict):
    generated_at: str
    request_sha256: str
    as_of_mode: Literal["as_of", "latest"]
    as_of_ms: int | None
    ingest_cutoff: int | None
    panes: list[PaneAnswer]
    markers: list[CatalogMarker]
    problems: dict[str, str] = {}                                # `markers` -> why some or all are absent


class CatalogJob(_Strict):
    """A diagnostic at the research worker; `series` is what the question itself would answer now."""
    job_id: str
    status: Literal["queued", "running", "done", "failed", "cancelled"]
    series: SeriesAnswer
