"""Every four hours: what the owner's saved rules say, if nobody touches anything (Step V, V-1).

It reads the saved model and the cached observations, and writes only its own folder (`direction_computed_store`). The
owner's confirmed readings stay as they are. What the page gets holds no state, no name of a state and no count."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from api.analytics import direction, direction_sources
from api.analytics.chart_health import chart_health_for_status
from api.analytics.direction_state.accept import accept
from api.analytics.direction_state.fast import HISTORY, fast_lane, fast_sources
from api.analytics.direction_state.profile import DirectionProfile
from api.analytics.direction_state.state import state_now, state_that_counts, values
from api.data import direction_computed_store as store, direction_fast_bars
from api.data.dataset_registry import get_system_state
from api.models.direction import DirectionComputed

DATASET = 'direction_state'
EVERY = timedelta(hours=4)
DELAY = timedelta(minutes=40)           # by then the bars of that moment are in
PATIENCE = timedelta(minutes=40)        # how much longer yesterday's bar may take
RETRY = timedelta(minutes=20)


@dataclass(frozen=True)
class Evaluation:
    status: str
    about: datetime                     # the moment it is about
    next_utc: datetime
    reason: str | None = None


def moment(now: datetime) -> datetime:
    """The last 00, 04, 08, 12, 16 or 20 UTC that lies at least 40 minutes back."""
    at = (now - DELAY).astimezone(timezone.utc)
    return at.replace(hour=at.hour - at.hour % 4, minute=0, second=0, microsecond=0)


def _inputs(inputs: Sequence[Mapping[str, Any]], about: datetime) -> list[dict[str, Any]]:
    total: dict[str, float] = {}
    for i in inputs:
        if i['contribute']:
            total[i['lane']] = total.get(i['lane'], 0.0) + i['weight']
    out = []
    for i in inputs:
        source, rule, reading = i['source'], i['suggestion'], i['suggestion_reading']
        share = i['weight'] / total[i['lane']] if i['contribute'] else None
        position = None
        if rule is not None and source['value'] is not None:        # 0 halfway, 1 at the positive limit, never past 2
            half = (rule['upper'] - rule['lower']) / 2
            position = max(-2.0, min(2.0, (source['value'] - rule['lower'] - half) / half)) * (1 if rule['higher_is_positive'] else -1)
        out.append({
            'id': i['id'], 'lane': i['lane'], 'label': source['label'], 'value': source['value'], 'unit': source['unit'],
            'lower': rule and rule['lower'], 'upper': rule and rule['upper'], 'reading': reading, 'weight_share': share,
            'contribution': None if share is None or reading is None else share * reading, 'position': position,
            'data_to': source.get('data_to') or source['data_day'], 'late_after_days': source['staleness_limit_days'],
            'age_days': source['data_day'] and (about.date() - datetime.fromisoformat(source['data_day']).date()).days})
    return out


def run(now: datetime) -> Evaluation:
    """At most one line per moment and per set of rules, however often it is asked."""
    about = moment(now)
    following = about + EVERY + DELAY
    config, version = direction.saved_rules()
    if config is None:
        return Evaluation('not-set-up', about, following, 'no saved direction model')
    fast_version, settings = store.fast_settings()
    profile = DirectionProfile.model_validate({'config': config, 'config_version': version, 'fast': settings})
    known = any(r['evaluated_for_utc'] == about.isoformat() and r['profile_id'] == profile.profile_id for r in store.rows(about))
    shown = store.latest() or {}
    if known and (shown.get('evaluated_for_utc'), shown.get('config_version'), shown.get('fast_version')) == (about.isoformat(), version, fast_version):
        return Evaluation('current', about, following)
    catalogue = direction_sources.build_catalogue(about)
    newest_day = next(s for s in catalogue if s['id'] == 'btc.1d.close')
    sources = [] if not settings or not settings['inputs'] else fast_sources(direction_fast_bars.read(now, about - HISTORY.to_pytimedelta()), about)
    used = {i['source_id'] for i in (settings or {'inputs': ()})['inputs'] if i['contribute']}
    listed = {i['source_id'] for i in config['inputs'] if i['contribute']} & direction_sources.LISTED
    behind = (newest_day['status'] != 'ok' or any(s['id'] in used and s['status'] != 'ok' for s in sources)
              or any(s['id'] in listed and s['status'] == 'stale' for s in catalogue))
    if now < about + DELAY + PATIENCE and behind:
        return Evaluation('waiting', about, now + RETRY, 'the last bars are not there yet')
    accepted = accept(config, catalogue, about)
    fast = None if settings is None else fast_lane(settings, sources, about)
    state = state_now(values(accepted['lanes'], fast and fast['lane'], profile.long_rule))
    head = {'evaluated_for_utc': about.isoformat(), 'known_at_utc': now.astimezone(timezone.utc).isoformat(timespec='seconds'),
            'config_version': version, 'fast_version': fast_version}
    if not known:                       # known: the owner went back to rules that were calculated already
        before = store.last_before(about, profile.profile_id)
        if before is not None and before['evaluated_for_utc'] != (about - EVERY).isoformat():
            before = None               # a gap: no answer to compare with
        store.keep_profile(profile.profile_id, profile.model_dump())
        store.append(about, {**head, 'profile_id': profile.profile_id, 'lanes': accepted['lanes'], 'fast': fast and fast['lane'], 'state': state,
                             'state_that_counts': state_that_counts(before and before['state'], state)})
    store.show({**head, 'lanes': accepted['lanes'] | ({'fast': fast['lane']} if fast else {}),
                'inputs': _inputs([*accepted['inputs'], *(fast['inputs'] if fast else ())], about)})
    return Evaluation('current', about, following)


def computed(now: datetime | None = None) -> DirectionComputed:
    """For the page. Switched off, or never run: the same shape without lanes."""
    now = now or datetime.now(timezone.utc)
    if not get_system_state(DATASET).enabled:
        return DirectionComputed(enabled=False, chart_health=chart_health_for_status('off', source=DATASET, dataset_id=DATASET, reason='switched off'))
    last = store.latest()
    if last is None:
        return DirectionComputed(enabled=True, next_evaluation_utc=(moment(now) + EVERY + DELAY).isoformat(), chart_health=chart_health_for_status(
            'unavailable', source=DATASET, dataset_id=DATASET, reason='nothing calculated yet'))
    late = moment(now) - datetime.fromisoformat(last['evaluated_for_utc']) > EVERY
    return DirectionComputed(
        enabled=True, next_evaluation_utc=(moment(now) + EVERY + DELAY).isoformat(), **last, chart_health=chart_health_for_status(
            'stale' if late else 'ok', source=DATASET, dataset_id=DATASET, as_of=last['evaluated_for_utc'],
            fetched_at=last['known_at_utc'], reason='evaluations missing' if late else None))
