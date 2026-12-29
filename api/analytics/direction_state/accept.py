"""The calculated reading of every lane: each suggestion that exists at `t` is taken, and `direction.evaluate` does the
rest. The only implementation, for the live job, the replay, a preview and the backtests. No memory: the same rules, the
same catalogue and the same moment give the same answer. It opens no store and writes nothing."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from api.analytics import direction

CALCULATED, NEEDS_LIMITS, LATE, NO_DATA, OPEN, NOT_SET_UP = range(6)
WORDS = ('calculated', 'needs limits', 'late', 'no data', 'open', 'not set up')
FIRST_SHOWN = (NOT_SET_UP, NEEDS_LIMITS, NO_DATA, LATE, OPEN)   # when several apply


def _fault(item: Mapping[str, Any]) -> int | None:
    if item['suggestion'] is None:
        return NEEDS_LIMITS
    if item['source']['status'] == 'unavailable':
        return NO_DATA
    return None if item['status'] == 'confirmed' else LATE


def accept(config: Mapping[str, Any], catalogue: Sequence[Mapping[str, Any]], t: datetime) -> dict[str, Any]:
    """`{'lanes': {lane: ...}, 'inputs': [...]}`. A lane has a reading exactly when its code is `CALCULATED`.

    `blocked_by` names every input that is in the way. `waits_for_cycle` says that the lane itself is fine, but uses
    Cycle's influence while Cycle has no reading; its code is then the one of Cycle."""
    sources = {s['id']: s for s in catalogue}
    taken = {}
    for item in config['inputs']:
        source = sources.get(item['source_id'])
        reading = None if source is None else direction._suggest(item, source)
        if reading is not None:
            taken[item['id']] = {'reading': reading, 'source': source, 'binding': direction._binding(item),
                                 'confirmed_at_utc': t.isoformat(), 'confirmation_id': 'calculated'}
    out = direction.evaluate({'config': config, 'config_version': None, 'confirmed': taken, 'rejected': {}}, catalogue, t)
    lanes: dict[str, dict[str, Any]] = {}
    for lane in direction.LANES:                                  # Cycle first: the others may lean on it
        result = out['lanes'][lane]
        used = [i for i in out['inputs'] if i['lane'] == lane and i['contribute']]
        faults = {i['id']: f for i in used if (f := _fault(i)) is not None}
        waits = result['status'] == 'cycle-unavailable'
        if not used:
            code, blocked = NOT_SET_UP, []
        elif faults:
            code, blocked = next(c for c in FIRST_SHOWN if c in faults.values()), list(faults)
        elif waits:
            code, blocked = lanes['cycle']['code'], lanes['cycle']['blocked_by']
        else:
            code, blocked = CALCULATED if result['reading'] is not None else OPEN, []
        lanes[lane] = {'reading': result['reading'], 'baseline': result['baseline'], 'balance': result['balance'],
                       'boundary': config['boundaries'][lane], 'code': code, 'word': WORDS[code], 'blocked_by': blocked,
                       'waits_for_cycle': waits, 'data_day': result['data_day']}
    return {'lanes': lanes, 'inputs': out['inputs']}
