"""Step V, V-1 PR 2: the four-hour calculation, its own folder, its switch and what the page gets. Disposable stores."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json

import pandas as pd
import pytest

from api.analytics import direction_computed as job, direction_sources
from api.data import cache, direction_computed_store as store, direction_store, supervisor_adapters
from api.data.dataset_registry import REGISTRY, default_toggles_path
from api.data.freshness_supervisor import JobContext
from api.tests.test_direction import TODAY, config, save, world  # noqa: F401 - `world` is a fixture

NOON = datetime(2026, 11, 25, 12, 40, tzinfo=timezone.utc)
H4 = timedelta(hours=4)


def switch(on: bool) -> None:
    path = default_toggles_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'direction_state': on}))


@pytest.fixture
def model(world):  # noqa: F811
    client, bars = world
    switch(True)
    save(client)
    return client, bars


@pytest.mark.parametrize('now, about', [
    ('2026-11-25T12:40', '2026-11-25T12:00'), ('2026-11-25T12:39', '2026-11-25T08:00'), ('2026-11-25T00:39', '2026-11-24T20:00'),
    ('2026-11-25T00:40', '2026-11-25T00:00'), ('2026-11-25T23:59', '2026-11-25T20:00')])
def test_an_evaluation_is_about_the_moment_at_least_40_minutes_ago(now, about):
    parse = lambda text: datetime.fromisoformat(text).replace(tzinfo=timezone.utc)  # noqa: E731
    assert job.moment(parse(now)) == parse(about)


def test_one_line_per_moment_and_the_owners_history_stays_the_same(model):
    path = direction_store.database_path()
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    assert job.run(NOON) == job.Evaluation('current', NOON.replace(minute=0), NOON + H4)
    job.run(NOON + timedelta(minutes=30))
    row, = store.rows(NOON)
    assert (row['evaluated_for_utc'], row['known_at_utc']) == ('2026-11-25T12:00:00+00:00', '2026-11-25T12:40:00+00:00')
    assert {lane: r['word'] for lane, r in row['lanes'].items()} == dict.fromkeys(('cycle', 'htf', 'mtf', 'ltf'), 'calculated')
    profile = json.loads((store.folder() / 'profiles' / f"{row['profile_id']}.json").read_text())
    assert profile['config_version'] == row['config_version']
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_only_bars_that_had_closed_by_then_are_used(model):
    client, _ = model
    job.run(datetime(2026, 11, 25, 0, 40, tzinfo=timezone.utc))
    at_midnight = client.get('/api/direction/computed').json()
    assert {i['data_to'] for i in at_midnight['inputs'] if i['lane'] == 'ltf'} == {'2026-11-24'}
    job.run(datetime(2026, 11, 24, 23, 0, tzinfo=timezone.utc))
    assert {i['data_to'] for i in client.get('/api/direction/computed').json()['inputs'] if i['lane'] == 'ltf'} == {'2026-11-23'}


def test_it_waits_for_yesterdays_bar_and_then_says_what_is_missing(model):
    _, bars = model
    cache.ohlcv_path('BTC', '1d').unlink()
    cache.write_ohlcv('BTC', '1d', bars[bars['timestamp'] < TODAY - pd.Timedelta(days=1)], fetched_at=TODAY)
    early = datetime(2026, 11, 25, 0, 40, tzinfo=timezone.utc)
    assert (job.run(early).status, job.run(early).next_utc) == ('waiting', early + timedelta(minutes=20)) and store.rows(early) == []
    late = early + timedelta(minutes=40)
    assert job.run(late).status == 'current'
    row, = store.rows(late)
    assert (row['lanes']['ltf']['word'], row['lanes']['ltf']['blocked_by']) == ('no data', ['ltf'])
    assert row['known_at_utc'] == '2026-11-25T01:20:00+00:00'


def test_a_line_that_was_cut_off_is_dropped_and_the_next_one_is_whole(model):
    job.run(NOON)
    path, = (store.folder() / 'live').glob('*.jsonl')
    path.write_bytes(path.read_bytes() + b'{"evaluated_for_utc":"2026-11-25T16')
    job.run(NOON + H4)
    assert [r['evaluated_for_utc'][11:13] for r in store.rows(NOON)] == ['12', '16']


def test_going_back_to_an_older_model_shows_that_model_again_without_a_second_line(model):
    client, _ = model
    job.run(NOON)
    first = client.get('/api/direction').json()
    other = config()
    other['inputs'][3]['suggestion']['upper'] = 0.7
    second = save(client, other, first['revision'])
    job.run(NOON + timedelta(minutes=5))
    assert client.get('/api/direction/computed').json()['config_version'] != first['config_version']
    save(client, config(), second)
    job.run(NOON + timedelta(minutes=10))
    assert client.get('/api/direction/computed').json()['config_version'] == first['config_version']
    assert len(store.rows(NOON)) == 2


def test_the_state_that_counts_needs_the_evaluation_just_before(model, monkeypatch):
    monkeypatch.setattr(job, 'values', lambda lanes, fast, rule: (1, 1, 1, 1))
    start = datetime(2026, 10, 31, 20, 40, tzinfo=timezone.utc)
    for step in (0, 1, 2, 4):                                    # over the end of a month, and with one missing
        job.run(start + step * H4)
    rows = store.rows(start) + store.rows(start + H4)
    assert [r['state'] for r in rows] == ['RG1'] * 4
    assert [r['state_that_counts'] for r in rows] == ['RG0', 'RG1', 'RG1', 'RG0']


def test_without_the_fast_lane_the_state_is_unknown(model):
    job.run(NOON)
    assert store.rows(NOON)[0]['state'] == 'RG0' and store.rows(NOON)[0]['fast'] is None


def test_without_a_saved_model_nothing_is_written(world):  # noqa: F811
    client, _ = world
    switch(True)
    assert job.run(NOON).status == 'not-set-up'
    assert not (cache.data_root() / 'state' / 'direction_computed').exists()
    data = client.get('/api/direction/computed').json()
    assert (data['enabled'], data['lanes'], data['chart_health']['state']) == (True, {}, 'unavailable')


def test_the_switch_changes_nothing_on_the_confirmed_side(model):
    client, _ = model
    job.run(NOON)
    def confirmed():
        data = client.get('/api/direction').json()
        data.pop('generated_utc'), data['chart_health'].pop('fetched_at')
        return data
    on = confirmed()
    assert client.get('/api/direction/computed').json()['lanes']['ltf']['word'] == 'calculated'
    switch(False)
    off = client.get('/api/direction/computed').json()
    assert (off['enabled'], off['lanes'], off['inputs']) == (False, {}, []) and confirmed() == on
    default_toggles_path().unlink()
    assert client.get('/api/direction/computed').json()['enabled'] is False          # off until the owner turns it on


def keys_and_texts(value):
    if isinstance(value, dict):
        for key, inner in value.items():
            yield key
            yield from keys_and_texts(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from keys_and_texts(inner)
    elif isinstance(value, str):
        yield value


def test_no_answer_names_a_state_or_counts_lanes(model):
    client, _ = model
    job.run(NOON)
    names = set(job.DirectionComputed.model_fields) | {'state'}
    for route in ('/api/direction', '/api/direction/computed'):
        found = set(keys_and_texts({k: v for k, v in client.get(route).json().items() if k != 'chart_health'}))
        assert not {f for f in found if f.startswith('RG') or 'state' in f or 'total' in f or 'count' in f}, route
    assert 'state' in names - set(job.DirectionComputed.model_fields)
    row = store.rows(NOON)[0]
    with pytest.raises(ValueError):
        job.DirectionComputed(enabled=True, chart_health={}, state=row['state'])     # the planted mistake is refused


def test_the_page_says_when_evaluations_are_missing(model):
    client, _ = model
    job.run(NOON)
    fresh = job.computed(NOON + H4 + timedelta(minutes=10)).chart_health
    assert fresh.state == 'current'
    assert job.computed(NOON + 3 * H4).chart_health.state == 'warning'


def test_the_place_between_the_limits():
    def one(value, higher=True, lower=-1.0, upper=3.0):
        item = {'id': 'x', 'lane': 'ltf', 'contribute': True, 'weight': 3.0, 'suggestion_reading': 1,
                'suggestion': {'lower': lower, 'upper': upper, 'higher_is_positive': higher},
                'source': {'label': '', 'value': value, 'unit': '', 'data_day': '2026-11-23', 'staleness_limit_days': 3}}
        watched = {**item, 'id': 'y', 'contribute': False}
        return job._inputs([item, {**item, 'id': 'z', 'weight': 1.0}, watched], NOON)
    assert [one(v)[0]['position'] for v in (1.0, 3.0, -1.0, 99.0, None)] == [0.0, 1.0, -1.0, 2.0, None]
    assert one(3.0, higher=False)[0]['position'] == -1.0
    first, _, watched = one(3.0)
    assert (first['weight_share'], first['contribution'], first['age_days']) == (0.75, 0.75, 2)
    assert (watched['weight_share'], watched['contribution']) == (None, None)


def test_the_job_tells_the_supervisor_when_to_come_back_and_leaks_no_rules(model, monkeypatch, caplog):
    ctx = JobContext('direction_state', REGISTRY.get('direction_state'), None, NOON)
    done = supervisor_adapters.run_direction_state(ctx)
    assert (done.status, done.expiry_utc) == ('current', NOON + H4)
    def broken(today=None):
        raise ValueError('secret rule 42')
    monkeypatch.setattr(direction_sources, 'build_catalogue', broken)
    bad = supervisor_adapters.run_direction_state(JobContext('direction_state', ctx.spec, None, NOON + H4))
    assert (bad.status, bad.reason) == ('unavailable', 'direction_not_calculated') and 'secret' not in caplog.text


def test_saving_a_model_asks_for_a_calculation_at_once(world, monkeypatch):  # noqa: F811
    from api.routers import direction as router
    client, _ = world
    asked = []
    monkeypatch.setattr(router, 'attach_freshness_headers', lambda response, dataset_id, reason: asked.append(dataset_id))
    save(client)
    assert asked == ['direction_state', 'direction_workbench']
