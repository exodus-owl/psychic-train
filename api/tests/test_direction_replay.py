"""Step V, V-1 PR 5: the replay, its job, and what `/research/direction` gets. Made-up prices, disposable stores."""
from __future__ import annotations

import json
import shutil

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from api import main
from api.analytics import direction_replay as replay, direction_sources, research_direction
from api.analytics.direction_state.accept import CALCULATED, NO_DATA, accept
from api.analytics.direction_state.fast import fast_lane, fast_sources
from api.analytics.direction_state.profile import DirectionProfile
from api.analytics.direction_state.start_model import START_MODEL
from api.data import cache, direction_computed_store as store, direction_fast_bars, experiments_queue as queue
from api.data.dataset_registry import default_toggles_path
from api.data.direction_store import digest
from api.scripts import research_worker
from api.tests.data.test_catalog_store import put
from api.tests.test_direction import world  # noqa: F401 - a fixture

LAST = pd.Timestamp('2026-11-25T20:00Z')
BTC, ETH = replay.CLOSES['BTC'], replay.CLOSES['ETH']


def series(seed=5):
    """Hours since May 2025, and a few after `LAST`."""
    grid, rng = pd.date_range(pd.Timestamp('2025-05-01', tz='UTC'), LAST + pd.Timedelta(hours=6), freq='h'), np.random.default_rng(seed)
    out = {BTC: pd.Series(100 * np.exp(np.cumsum(rng.normal(0, .006, len(grid)))), grid)}
    out[ETH] = out[BTC] * 0.04 * np.exp(np.cumsum(rng.normal(0, .002, len(grid))))
    return out


def profile(**change):
    config = START_MODEL.config.model_dump() | change
    return DirectionProfile.model_validate({'config': config, 'config_version': digest(config), 'fast': START_MODEL.fast.model_dump()})


def rows(data, start, end=LAST, rules=None):
    return replay.evaluations(rules or profile(), data, pd.Timestamp(start, tz='UTC'), end)


def test_the_replay_gives_the_lanes_of_the_site_for_90_days(world):  # noqa: F811
    data = series()
    for symbol, sid in replay.CLOSES.items():
        bars = replay.days_of(data[sid])
        cache.ohlcv_path(symbol, '1d').unlink()
        cache.write_ohlcv(symbol, '1d', bars.assign(open=bars['close'], high=bars['close'], low=bars['close'], volume=1.0), fetched_at=LAST)
    table, _ = rows(data, '2026-08-27')
    assert len(table) == 90 * 6 + 6
    rules = profile()
    for at in table['at'].iloc[::25]:
        site = accept(rules.config.model_dump(), direction_sources.build_catalogue(at), at.to_pydatetime())['lanes']
        fast = fast_lane(rules.fast.model_dump(), fast_sources({'close': data[BTC]}, at.to_pydatetime()), at.to_pydatetime())['lane']
        row = table.set_index('at').loc[at]
        for name, lane in (site | {'fast': fast}).items():
            got = None if pd.isna(row[f'{name}_reading']) else int(row[f'{name}_reading'])
            assert (got, row[f'{name}_code']) == (lane['reading'], lane['code']), (at, name)
    assert {len(set(table[f'{n}_reading'].dropna())) for n in ('mtf', 'ltf', 'fast')} <= {2, 3}       # the prices do move the lanes


def test_a_later_hour_changes_no_earlier_answer():
    data = series()
    cut = pd.Timestamp('2026-11-20T08:00Z')
    changed = {sid: s.where(s.index < cut, s * 3) for sid, s in data.items()}
    before, after = rows(data, '2026-11-15')[0], rows(changed, '2026-11-15')[0]
    pd.testing.assert_frame_equal(before[before['at'] <= cut], after[after['at'] <= cut])
    assert not before.equals(after)


def test_the_payment_of_the_next_hour_is_not_seen():
    """A funding row stands at the hour that opens its period: the one that begins now is paid in an hour."""
    data, fund = series(), direction_fast_bars.SERIES['funding']
    rng = np.random.default_rng(3)
    data[fund] = pd.Series(rng.normal(1e-5, 1e-5, len(data[BTC])), data[BTC].index)
    fast = {'boundary': 1.0, 'inputs': [{'id': 'f', 'source_id': 'fast.funding_24h_rel', 'contribute': True, 'weight': 1.0,
                                         'suggestion': {'lower': -1.0, 'upper': 1.0, 'higher_is_positive': True}}]}
    rules = profile().model_copy(update={'fast': type(profile().fast).model_validate(fast)})
    cut = pd.Timestamp('2026-11-20T08:00Z')
    before = rows(data, '2026-11-18', rules=rules)[0].set_index('at')['fast_reading']
    assert before[:cut].notna().all()
    for sign in (1, -1):                                                                         # whatever it said at `cut`
        changed = data | {fund: data[fund].where(data[fund].index < cut, float(sign))}           # from the hour that begins there
        after = rows(changed, '2026-11-18', rules=rules)[0].set_index('at')['fast_reading']
        pd.testing.assert_series_equal(before[:cut], after[:cut])
        assert after[cut + pd.Timedelta(hours=4)] == sign


def test_a_missing_hour_gives_no_day_and_never_a_smaller_one():
    data = series()
    hole = pd.Timestamp('2026-11-20T10:00Z')
    data[BTC] = data[BTC].drop(hole)
    assert hole.normalize() not in set(replay.days_of(data[BTC])['timestamp'])
    table = rows(data, '2026-11-20')[0].set_index('at')
    assert table.loc['2026-11-20T08:00Z', 'ltf_code'] != NO_DATA and table.loc['2026-11-21T00:00Z', 'ltf_code'] == NO_DATA
    assert table.loc['2026-11-21T00:00Z', 'state_both'] == 'RG0'


def test_an_input_without_a_past_is_named_and_blocks_its_lane():
    config = START_MODEL.config.model_dump()
    config['inputs'][1]['source_id'] = 'liqtide.1m.net_liquidity'
    table, inputs = rows(series(), '2026-11-24', rules=profile(inputs=config['inputs']))
    answer = replay.summary(profile(inputs=config['inputs']), table, inputs)
    assert (table['htf_code'] == NO_DATA).all()
    assert next(i for i in answer['inputs'] if i['id'] == 'start-htf') == {
        'id': 'start-htf', 'source_id': 'liqtide.1m.net_liquidity', 'first': None, 'missing_share': None}
    assert (answer['from'], answer['rules'], answer['evaluations']) == (None, {}, 0)


def test_the_counts_by_hand():
    at = pd.date_range('2026-12-30', periods=18, freq='4h', tz='UTC')
    states = ['RG1'] * 6 + ['RG6'] * 3 + ['RG1'] * 3 + ['RG0'] * 6
    got = replay._occurrence(pd.Series(states), pd.Series(at.year))
    by = {s['state']: s for s in got['states']}
    assert [s['state'] for s in got['states']] == ['RG1', 'RG2', 'RG3', 'RG4', 'RG7', 'RG5', 'RG6', 'RG0']
    assert (by['RG1']['share'], by['RG1']['stretches'], by['RG1']['typical_days']) == (0.5, 2, 0.75)
    assert (by['RG2']['share'], by['RG2']['stretches'], by['RG2']['typical_days']) == (0.0, 0, None)
    assert by['RG1']['by_year'] == {'2026': 0.75, '2027': 0.0} and sum(s['share'] for s in got['states']) == pytest.approx(1)
    assert got['changes_a_year'] == pytest.approx(3 / (18 / 6) * 365.25)


def test_the_shares_of_a_lane_make_one():
    table, inputs = rows(series(), '2026-11-15')
    for name, lane in replay.summary(profile(), table, inputs)['lanes'].items():
        assert lane['up'] + lane['middle'] + lane['down'] + lane['missing'] == pytest.approx(1), name


# --- the job and the page ---------------------------------------------------------------------------------------------

def fill(data, flag='backfill'):
    put(pd.concat([pd.DataFrame({'series_id': sid, 'event_ts_utc': s.index, 'value': pd.array(s.to_numpy(), dtype='Float64'), 'quality_flag': flag})
                   for sid, s in data.items()], ignore_index=True))


@pytest.fixture
def page(world, monkeypatch):  # noqa: F811
    default_toggles_path().parent.mkdir(parents=True, exist_ok=True)
    default_toggles_path().write_text(json.dumps({'mysite_research_worker': True}))
    monkeypatch.setattr(replay, 'FIRST', pd.Timestamp('2026-11-18', tz='UTC'))
    monkeypatch.setattr('api.analytics.research_direction.moment', lambda now: LAST.to_pydatetime())
    return TestClient(main.app), world[0]


def save_model(client):
    out = client.post('/api/direction/config', json={'expected_revision': 'empty', 'config': START_MODEL.config.model_dump()})
    assert out.status_code == 200, out.text
    assert client.post('/api/direction/fast-settings', json={'expected_version': 'empty', 'settings': START_MODEL.fast.model_dump()}).status_code == 200


def test_from_the_button_to_the_table_without_a_page_cache(page):
    client, direction = page
    assert client.get('/api/research/direction').json()['set_up'] is False
    assert client.post('/api/research/direction/replay').status_code == 422
    save_model(direction)
    first = client.get('/api/research/direction').json()
    assert (first['set_up'], first['job'], first['result'], first['chart_health']['state']) == (True, None, None, 'unavailable')
    for _ in range(2):                                                   # asked twice, calculated once
        assert client.post('/api/research/direction/replay').json()['job'] == {'status': 'queued', 'error_code': None}
    assert queue.counts()['queued'] == 1
    fill(series())
    shutil.rmtree(cache.CACHE_ROOT)
    assert research_worker.work_once(research_worker.Heart('w1'))
    assert not cache.CACHE_ROOT.exists()
    got = client.get('/api/research/direction').json()
    assert (got['job']['status'], got['chart_health']['state'], got['live']) == ('done', 'current', {'shared': 0, 'same': 0, 'different': []})
    assert (got['result']['from'], got['result']['to']) == ('2026-11-18T00:00:00+00:00', LAST.isoformat())
    assert got['result']['evaluations'] == 48


def test_hours_that_came_in_after_the_last_moment_still_count(page):
    """A live hour is known when it is stored, minutes after it closed."""
    data = series()
    cut = LAST - pd.Timedelta(hours=5)
    fill({k: v[:cut] for k, v in data.items()})
    fill({k: v[cut + pd.Timedelta(hours=1):] for k, v in data.items()}, 'ok')
    replay.run({'profile': profile().model_dump(), 'end': LAST.isoformat()})
    table = pd.read_parquet(next(replay.folder().glob('*.parquet')))
    expected, _ = rows(data, replay.FIRST.date().isoformat())
    pd.testing.assert_frame_equal(table, expected, check_dtype=False)
    assert table['at'].iloc[-1] == LAST and table['fast_code'].iloc[-1] == CALCULATED


def test_without_prices_the_job_says_so(page):
    client, direction = page
    save_model(direction)
    client.post('/api/research/direction/replay')
    fill({ETH: series()[ETH]})
    research_worker.work_once(research_worker.Heart('w1'))
    assert client.get('/api/research/direction').json()['job'] == {'status': 'failed', 'error_code': 'no_hourly_prices'}


def test_it_counts_where_the_live_job_said_the_same(page):
    client, direction = page
    save_model(direction)
    client.post('/api/research/direction/replay')
    fill(series())
    research_worker.work_once(research_worker.Heart('w1'))
    found = next(replay.folder().glob('*.parquet'))
    table = pd.read_parquet(found).set_index('at')
    for k, at in enumerate(table.index[-3:]):
        read = {n: None if pd.isna(table.loc[at, f'{n}_reading']) else int(table.loc[at, f'{n}_reading']) for n in replay.LANES}
        read['ltf'] = 7 if k == 0 else read['ltf']                       # the planted difference
        store.append(at.to_pydatetime(), {'evaluated_for_utc': at.isoformat(), 'profile_id': found.name.split('_')[0],
                                          'lanes': {n: {'reading': read[n]} for n in replay.LANES[:4]}, 'fast': {'reading': read['fast']}})
    assert client.get('/api/research/direction').json()['live'] == {'shared': 3, 'same': 2, 'different': [table.index[-3].isoformat()]}


@pytest.mark.parametrize('broken', ['answer', 'table', 'no rows', 'no columns', 'no table'])
def test_a_broken_answer_never_breaks_the_page(page, broken):
    client, direction = page
    save_model(direction)
    client.post('/api/research/direction/replay')
    fill(series())
    research_worker.work_once(research_worker.Heart('w1'))
    answer, table = next(replay.folder().glob('*.json')), next(replay.folder().glob('*.parquet'))
    whole = pd.read_parquet(table)
    if broken == 'answer':
        answer.write_text('{"half')
    elif broken == 'table':
        table.write_bytes(b'PAR1')
    elif broken == 'no table':
        table.unlink()
    else:
        (whole.iloc[:0] if broken == 'no rows' else whole[['at']]).to_parquet(table)
    got = client.get('/api/research/direction')
    assert got.status_code == 200 and got.json()['chart_health']['state'] == 'unavailable' and got.json()['result'] is None


def test_the_comparison_goes_past_a_month_without_the_live_job(world):  # noqa: F811
    at = pd.date_range('2026-09-30T16:00Z', '2026-12-01T00:00Z', freq='4h')
    table = pd.DataFrame({'at': at} | {f'{n}_reading': pd.array([1] * len(at), dtype='Int8') for n in replay.LANES})
    for k in (0, 1):                                                     # nothing in October, November or December
        store.append(at[k].to_pydatetime(), {'evaluated_for_utc': at[k].isoformat(), 'profile_id': 'p', 'fast': {'reading': 1},
                                             'lanes': {n: {'reading': 1} for n in replay.LANES[:4]}})
    assert research_direction._live('p', table).model_dump() == {'shared': 2, 'same': 2, 'different': []}


def test_going_back_to_earlier_rules_finds_their_job_and_asks_no_second_one(page):
    client, direction = page
    save_model(direction)
    ask = lambda: client.post('/api/research/direction/replay').json()['job']['status']                              # noqa: E731
    other = START_MODEL.config.model_dump() | {'name': 'other'}
    def switch(config, expected):
        return direction.post('/api/direction/config', json={'expected_revision': expected, 'config': config}).json()['revision']
    assert ask() == 'queued'
    revision = switch(other, direction.get('/api/direction').json()['revision'])
    assert client.get('/api/research/direction').json()['job'] is None and ask() == 'queued' and queue.counts()['queued'] == 2
    switch(START_MODEL.config.model_dump(), revision)
    assert client.get('/api/research/direction').json()['job']['status'] == 'queued'
    assert ask() == 'queued' and queue.counts()['queued'] == 2


@pytest.mark.parametrize('names, said', [
    (['x'] * 21, ['x', 'x']), (['z', 'a'] * 10 + ['z'], ['a, z', 'a, z']), (['a'] * 11 + ['b'] * 10, ['a', 'b']),
    ([None] * 21, ['None', 'None']), ([None] + ['x'] * 20, ['x', 'x']), (['x'] * 12 + [None] * 9, ['x', 'nan, x'])])
def test_the_source_of_a_week_names_every_source_in_it(names, said):
    days = pd.date_range('2026-11-05', periods=21, tz='UTC')                     # two whole weeks: 9 to 15 and 16 to 22 November
    daily = pd.DataFrame({'timestamp': days, 'close': 1.0, 'source': names})
    bars = direction_sources.closed_bars(daily, '1w', pd.Timestamp('2026-11-26', tz='UTC'))
    assert list(bars['date']) == ['2026-11-15', '2026-11-22'] and list(bars['origin']) == said
    assert direction_sources.closed_bars(daily.iloc[:0], '1w', days[-1]).empty and direction_sources.closed_bars(daily.iloc[:3], '1w', days[-1]).empty


def test_no_answer_speaks_of_a_result():
    """Spec V, (e): no return on any page before the map is locked and the campaigns have run."""
    text = json.dumps(client_schema()).lower()
    assert not [w for w in ('return', 'profit', 'pnl', 'sharpe', 'drawdown', 'price', 'gain', 'performance') if w in text]


def client_schema():
    from api.models.research_direction import ResearchDirection
    return ResearchDirection.model_json_schema()
