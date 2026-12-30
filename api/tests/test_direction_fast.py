"""Step V, V-1 PR 3: the fast lane, from hourly rows to a reading, and its saved settings. Disposable stores."""
from __future__ import annotations

from datetime import timedelta
import json

import numpy as np
import pandas as pd
import pytest

from api.analytics import direction, direction_computed as job
from api.analytics.direction_state.fast import HISTORY, SOURCES, fast_lane, fast_sources
from api.analytics.direction_state.start_model import START_MODEL
from api.data import catalog_store as cs, direction_computed_store as store, direction_fast_bars as bars
from api.tests.data.test_catalog_store import put
from api.tests.test_direction import world  # noqa: F401 - a fixture
from api.tests.test_direction_computed import H4, NOON, model  # noqa: F401 - a fixture

AT = pd.Timestamp('2026-11-25T12:00:00Z')
HOUR = pd.Timedelta(hours=1)
START = START_MODEL.fast.model_dump()


def hours(n=2400, seed=3):
    """`n` whole hours up to `AT`, and three more that had not ended by then: those must never be used."""
    rng = np.random.default_rng(seed)
    grid = pd.date_range(end=AT + 2 * HOUR, periods=n + 3, freq='h')
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, .01, len(grid)))), grid)
    volume = pd.Series(rng.uniform(50, 150, len(grid)), grid)
    out = {'close': close, 'volume': volume, 'taker_buy_volume': volume * rng.uniform(.3, .7, len(grid)),
           'open_interest_coin': pd.Series(rng.uniform(900, 1100, len(grid)), grid),
           'premium_index': pd.Series(rng.normal(0, 1e-4, len(grid)), grid),
           'funding': pd.Series(rng.normal(1e-5, 1e-5, len(grid)), grid)}
    return out


def by_id(data, at=AT):
    return {s['id']: s for s in fast_sources(data, at.to_pydatetime())}


# --- the five numbers, written out a second time ----------------------------------------------------------------------

def test_the_five_sources_equal_the_definitions():
    data, got = hours(), by_id(hours())
    assert set(got) == set(SOURCES) and {s['status'] for s in got.values()} == {'ok'}
    ends = [data['close'][AT - HOUR - k * H4] for k in range(181)][::-1]
    returns = [np.log(b / a) for a, b in zip(ends, ends[1:])]
    assert got['fast.move_24h_vol']['value'] == pytest.approx((ends[-1] / ends[-7] - 1) / (np.std(returns, ddof=1) * 6 ** .5))
    day = [AT - k * HOUR for k in range(1, 25)]
    volume, bought = data['volume'][day], data['taker_buy_volume'][day]
    assert got['fast.taker_flow_24h']['value'] == pytest.approx((2 * bought - volume).sum() / volume.sum())
    assert got['fast.basis']['value'] == pytest.approx(100 * data['premium_index'][day].mean())
    oi = data['open_interest_coin']
    assert got['fast.oi_coin_24h']['value'] == pytest.approx(100 * (oi[AT - HOUR] / oi[AT - 25 * HOUR] - 1))
    paid = np.array([data['funding'][[AT - k * H4 - h * HOUR for h in range(24)]].sum() for k in range(540)])
    middle = np.median(paid)
    assert got['fast.funding_24h_rel']['value'] == pytest.approx((paid[0] - middle) / (1.4826 * np.median(np.abs(paid - middle))))


def test_an_hour_that_had_not_ended_changes_nothing():
    data, spoiled = hours(), hours()
    for name, series in spoiled.items():
        series[series.index >= AT + (HOUR if name == 'funding' else pd.Timedelta(0))] = 1e9
    assert {k: v['value'] for k, v in by_id(data).items()} == {k: v['value'] for k, v in by_id(spoiled).items()}


@pytest.mark.parametrize('name, key', [(n, k) for n, (_, _, _, keys) in SOURCES.items() for k in keys])
def test_one_missing_hour_gives_no_value_and_never_a_smaller_sum(name, key):
    data = hours()
    oldest = {'fast.move_24h_vol': 25, 'fast.oi_coin_24h': 25, 'fast.funding_24h_rel': 23}.get(name, 24)      # the oldest hour it needs
    data[key] = data[key].drop(AT - oldest * HOUR)
    source = by_id(data)[name]
    assert (source['value'], source['status'], source['reason']) == (None, 'unavailable', 'an hour it needs is missing')


def test_the_move_may_miss_thirty_old_bars_but_not_more():
    def drop(k):
        data = hours()
        data['close'] = data['close'].drop([AT - HOUR - i * H4 for i in range(20, 20 + k)])
        return by_id(data)['fast.move_24h_vol']['status']
    assert (drop(29), drop(30)) == ('ok', 'unavailable')                    # 29 missing bars cost 30 returns


@pytest.mark.parametrize('behind, status', [(1, 'unavailable'), (8, 'unavailable'), (9, 'stale')])
def test_old_rows_are_late_after_eight_hours(behind, status):
    data = {k: v[v.index < AT - behind * HOUR] for k, v in hours().items()}
    got = by_id(data)['fast.basis']
    assert (got['value'], got['status'], got['data_to']) == (None, status, (AT - behind * HOUR).isoformat())


def test_nothing_stored_is_said_as_such():
    assert {(s['status'], s['reason']) for s in fast_sources({}, AT.to_pydatetime())} == {('unavailable', 'nothing stored')}


# --- one rule for every lane ------------------------------------------------------------------------------------------

def test_the_fast_lane_equals_the_same_inputs_in_ltf():
    settings = {'boundary': 0.3, 'inputs': [
        {'id': 'a', 'source_id': 'fast.move_24h_vol', 'contribute': True, 'weight': 2.0, 'suggestion': {'lower': -.1, 'upper': .1, 'higher_is_positive': True}},
        {'id': 'b', 'source_id': 'fast.basis', 'contribute': True, 'weight': 1.0, 'suggestion': {'lower': -1e-9, 'upper': 1e-9, 'higher_is_positive': False}},
        {'id': 'c', 'source_id': 'fast.oi_coin_24h', 'contribute': False, 'weight': 1.0, 'suggestion': None}]}
    sources = fast_sources(hours(), AT.to_pydatetime())
    lane = fast_lane(settings, sources, AT.to_pydatetime())['lane']
    value = {s['id']: s['value'] for s in sources}
    a, b = np.sign(value['fast.move_24h_vol']), -np.sign(value['fast.basis'])
    assert lane['word'] == 'calculated' and lane['baseline'] == pytest.approx((2 * a + b) / 3)
    assert lane['reading'] == (1 if lane['baseline'] >= .3 else -1 if lane['baseline'] <= -.3 else 0)
    assert not hasattr(direction, 'fast_lane')
    missing = fast_lane(settings, fast_sources({}, AT.to_pydatetime()), AT.to_pydatetime())['lane']
    assert (missing['word'], missing['blocked_by']) == ('no data', ['a', 'b'])


# --- from the research store ------------------------------------------------------------------------------------------

def fill(data, names=bars.SERIES):
    frames = [pd.DataFrame({'series_id': bars.SERIES[k], 'event_ts_utc': data[k].index, 'value': pd.array(data[k].to_numpy(), dtype='Float64'),
                            'quality_flag': 'ok'}) for k in names]
    put(pd.concat(frames, ignore_index=True))


def test_the_rows_come_out_of_the_store_as_they_were_known(model, monkeypatch):  # noqa: F811
    data = hours(200)
    monkeypatch.setattr(cs, '_now', lambda: pd.Timestamp('2026-11-25T14:00:00Z'))
    fill(data, ('close', 'premium_index'))
    late = pd.Timestamp('2026-11-25T15:00:00Z').to_pydatetime()
    got = bars.read(late, (AT - 100 * HOUR).to_pydatetime())
    assert set(got) == {'close', 'premium_index'}                                       # the others are not in the store
    assert got['close'][AT - HOUR] == data['close'][AT - HOUR]
    assert bars.read(pd.Timestamp('2026-11-25T13:00:00Z').to_pydatetime(), (AT - 100 * HOUR).to_pydatetime()) == {}


def test_funding_counts_at_the_hour_it_is_paid(model, monkeypatch):  # noqa: F811
    """The store has it at the hour that opens the period (`lake_archive_ingest`). At noon the payment of noon is in it."""
    data = hours()
    monkeypatch.setattr(cs, '_now', lambda: AT + pd.Timedelta(minutes=30))
    paid = data['funding'][data['funding'].index <= AT]
    fill({'funding': paid.shift(freq='-1h')}, ('funding',))
    got = bars.read((AT + pd.Timedelta(minutes=40)).to_pydatetime(), (AT - HISTORY).to_pydatetime())
    assert got['funding'].index[-1] == AT and got['funding'].iloc[-1] == paid.iloc[-1]
    source = {s['id']: s for s in fast_sources(got, AT.to_pydatetime())}['fast.funding_24h_rel']
    assert source['status'] == 'ok'
    assert source['value'] == pytest.approx({s['id']: s for s in fast_sources(data, AT.to_pydatetime())}['fast.funding_24h_rel']['value'])


def test_without_a_store_the_slow_lanes_still_answer(model):  # noqa: F811
    client, _ = model
    store.save_fast_settings('empty', START)
    assert job.run(NOON).status == 'waiting' and store.rows(NOON) == []                 # it waits for the fast bar first
    assert job.run(NOON + timedelta(minutes=40)).status == 'current'
    lanes = client.get('/api/direction/computed').json()['lanes']
    assert (lanes['fast']['word'], lanes['ltf']['word']) == ('no data', 'calculated')
    assert store.rows(NOON)[0]['state'] == 'RG0'


def test_with_the_fast_lane_there_is_a_state_and_the_page_still_shows_none(model, monkeypatch):  # noqa: F811
    client, _ = model
    monkeypatch.setattr(bars, 'read', lambda known_by, start: hours())
    store.save_fast_settings('empty', START)
    job.run(NOON)
    row, page = store.rows(NOON)[0], client.get('/api/direction/computed').json()
    assert row['state'] != 'RG0' and row['fast']['word'] == 'calculated'
    assert page['lanes']['fast']['reading'] == row['fast']['reading'] and 'RG' not in json.dumps(page)
    assert [i['data_to'] for i in page['inputs'] if i['lane'] == 'fast'] == [AT.isoformat()]
    assert page['fast_version'] == store.fast_settings()[0]


# --- the settings -----------------------------------------------------------------------------------------------------

def test_every_version_is_kept_and_an_older_view_cannot_overwrite(model, monkeypatch):  # noqa: F811
    client, _ = model
    def post(version, settings):
        return client.post('/api/direction/fast-settings', json={'expected_version': version, 'settings': settings})
    assert client.get('/api/direction/fast-settings').json() == {'version': 'empty', 'settings': None}
    first = post('empty', START).json()['version']
    second = post(first, {'inputs': [], 'boundary': 1.0}).json()['version']
    assert post(first, START).status_code == 409 and client.get('/api/direction/fast-settings').json()['version'] == second
    assert {p.stem for p in (store.folder() / 'fast_settings').glob('*.json')} == {first, second, 'current'}
    assert post(second, START).json()['version'] == first                                # back to an older version
    unknown = json.loads(json.dumps(START).replace('move_24h_vol', 'made_up'))
    assert post(first, unknown).status_code == 422
    assert client.get('/api/direction').json()['config_version'] and 'fast' not in client.get('/api/direction').json()


def test_a_new_fast_version_is_calculated_for_the_same_moment(model):  # noqa: F811
    job.run(NOON)
    store.save_fast_settings('empty', START)
    job.run(NOON + timedelta(minutes=45))
    assert [r['fast_version'] == 'empty' for r in store.rows(NOON)] == [True, False]
