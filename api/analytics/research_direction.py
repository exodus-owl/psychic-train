"""What `/research/direction` shows: the newest replay of the owner's present rules, and whether it agrees with the live job.

Reads files and asks for a job; it calculates no state itself."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd

from api.analytics import direction, direction_replay as replay
from api.analytics.chart_health import chart_health_for_status
from api.analytics.direction_computed import DATASET, moment
from api.analytics.direction_state.profile import DirectionProfile
from api.data import dataset_registry, direction_computed_store as store, experiments_queue as queue
from api.models.research_direction import LiveCheck, Occurrence, ReplayJob, ResearchDirection

LANES = ('cycle', 'htf', 'mtf', 'ltf', 'fast')
SHOWN = 5


def _profile() -> DirectionProfile | None:
    config, version = direction.saved_rules()
    if config is None:
        return None
    return DirectionProfile.model_validate({'config': config, 'config_version': version, 'fast': store.fast_settings()[1]})


def _job(profile: DirectionProfile) -> ReplayJob | None:
    job = queue.newest(queue.REPLAY)
    if job is None or DirectionProfile.model_validate(job.params['profile']).profile_id != profile.profile_id:
        return None
    return ReplayJob(status=job.status, error_code=job.error_code)


def _newest(profile_id: str):
    return max(replay.folder().glob(f'{profile_id}_*.json'), key=lambda p: p.name, default=None)


def _live(profile_id: str, table: pd.DataFrame) -> LiveCheck:
    """Per moment the reading of all five lanes; the first few that differ are named."""
    then = {at.isoformat(): tuple(None if pd.isna(v) else int(v) for v in row) for at, *row in
            table[['at', *(f'{name}_reading' for name in LANES)]].itertuples(index=False)}
    shared, different = 0, []
    first = pd.Timestamp(table['at'].iloc[0])
    month = table['at'].iloc[-1].replace(day=1)
    while month >= first.replace(day=1):
        rows = store.rows(month)
        if not rows:
            break                                                   # the live job began after this month
        for row in rows:
            was = then.get(row['evaluated_for_utc'])
            if row['profile_id'] != profile_id or was is None:
                continue
            shared += 1
            lanes = row['lanes'] | {'fast': row['fast']}
            if tuple(lanes[name] and lanes[name]['reading'] for name in LANES) != was:
                different.append(row['evaluated_for_utc'])
        month = (month - timedelta(days=1)).replace(day=1)
    return LiveCheck(shared=shared, same=shared - len(different), different=sorted(different)[-SHOWN:])


def _health(state: str, reason: str | None, **times):
    return chart_health_for_status(state, source=queue.REPLAY, dataset_id=DATASET, reason=reason, **times)


def answer() -> ResearchDirection:
    worker_on = dataset_registry.resolve_system_states()[queue.WORKER_ID].enabled
    profile = _profile()
    if profile is None:
        return ResearchDirection(set_up=False, worker_on=worker_on, chart_health=_health('unavailable', 'no saved direction model'))
    head = {'set_up': True, 'profile_id': profile.profile_id, 'worker_on': worker_on, 'job': _job(profile)}
    path = _newest(profile.profile_id)
    try:
        result = path and Occurrence.model_validate_json(path.read_text(encoding='utf-8'))
        live = path and _live(profile.profile_id, pd.read_parquet(path.with_suffix('.parquet')))
    except (OSError, ValueError):
        return ResearchDirection(**head, chart_health=_health('unavailable', 'the stored answer cannot be read'))
    if result is None:
        return ResearchDirection(**head, chart_health=_health('unavailable', 'not calculated for these rules yet'))
    return ResearchDirection(**head, result=result, live=live, chart_health=_health(
        'ok', None, as_of=result.until, fetched_at=result.calculated_at_utc))


def ask(now: datetime | None = None) -> ResearchDirection:
    """Ask the worker for a replay of the present rules, unless one is waiting or running."""
    profile = _profile()
    if profile is None:
        raise ValueError('Save a direction model first')
    job = _job(profile)
    if job is None or job.status not in ('queued', 'claimed'):
        queue.enqueue(queue.REPLAY, {'profile': profile.model_dump(), 'end': moment(now or datetime.now(timezone.utc)).isoformat()})
    return answer()
