"""`/research/direction`: how often the calculated market states occurred. Never what the price did."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from api.models.screener import ChartHealth


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')


class StateOccurrence(Strict):
    state: str
    name: str
    share: float
    stretches: int
    typical_days: float | None
    by_year: dict[str, float]


class RuleOccurrence(Strict):
    changes_a_year: float
    states: list[StateOccurrence]


class LaneOccurrence(Strict):
    since: str | None = Field(alias='from')
    up: float | None = None
    middle: float | None = None
    down: float | None = None
    missing: float | None = None


class InputPast(Strict):
    id: str
    source_id: str
    first: str | None
    missing_share: float | None


class Occurrence(Strict):
    """The short answer of one replay, as the research worker wrote it."""
    profile_id: str
    config_version: str
    state_map: str
    long_rule: Literal['both', 'no_objection']
    since: str | None = Field(alias='from')
    until: str = Field(alias='to')
    evaluations: int
    calculated_at_utc: str
    lanes: dict[str, LaneOccurrence]
    inputs: list[InputPast]
    rules: dict[str, RuleOccurrence]


class LiveCheck(Strict):
    """The moments that the site calculated live and the replay calculated afterwards."""
    shared: int
    same: int
    different: list[str]


class ReplayJob(Strict):
    status: Literal['queued', 'claimed', 'done', 'failed', 'cancelled']
    error_code: str | None


class ResearchDirection(Strict):
    set_up: bool
    profile_id: str | None = None
    worker_on: bool
    job: ReplayJob | None = None
    result: Occurrence | None = None
    live: LiveCheck | None = None
    chart_health: ChartHealth
