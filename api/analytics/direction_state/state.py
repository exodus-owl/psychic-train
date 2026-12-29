"""Five lanes to one of the seven states. A description on a research page: no forecast, and nothing trades on it.

The map is a file, not a rule in code, so that nothing can tune it. A different map is a new version and a new file."""
from __future__ import annotations

from collections.abc import Mapping
import json
from pathlib import Path
from typing import Any, Literal

from api.analytics.direction_state.accept import CALCULATED, OPEN

LongRule = Literal['both', 'no_objection']
Values = tuple[int, int, int, int]

MAP = json.loads(Path(__file__).with_name('state_map_v2.json').read_text(encoding='utf-8'))
UNKNOWN = 'RG0'
_RANK = {name: i for i, name in enumerate(MAP['worst_to_best'])}


def _own(lane: Mapping[str, Any]) -> int:
    """A lane by its own inputs, without Cycle's influence: otherwise Cycle would count several times."""
    return 1 if lane['baseline'] >= lane['boundary'] else -1 if lane['baseline'] <= -lane['boundary'] else 0


def values(lanes: Mapping[str, Mapping[str, Any]], fast: Mapping[str, Any] | None, long_rule: LongRule) -> Values | None:
    """Long, medium, short and fast, each -1, 0 or 1. None when any of the five lanes is missing. An open Cycle is an
    answer and counts as 0."""
    five = (*lanes.values(), fast)
    if any(lane is None or lane['code'] not in (CALCULATED, OPEN) for lane in five):
        return None
    cycle, htf = _own(lanes['cycle']), _own(lanes['htf'])
    if long_rule == 'both':
        long = cycle if cycle == htf else 0
    else:
        long = max(-1, min(1, cycle + htf))
    return long, _own(lanes['mtf']), _own(lanes['ltf']), _own(fast)


def state_now(four: Values | None) -> str:
    return UNKNOWN if four is None else MAP['long_medium_short_fast'][','.join(map(str, four))]


def state_that_counts(before: str | None, now: str) -> str:
    """The worse of the last two answers: a worse one counts at once, a better one when it is given twice. `before` is
    None when the evaluation before this one is missing."""
    return UNKNOWN if before is None else min(before, now, key=_RANK.__getitem__)
