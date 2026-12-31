"""Step V, V-1 PR 4: the listed sources, from FRED rows as they were known to the catalogue. Disposable stores."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from pandas.tseries.holiday import GoodFriday

from api.analytics import direction_computed, direction_listed as listed, direction_sources
from api.data import direction_computed_store as store, supervisor_adapters
from api.data.dataset_registry import REGISTRY, default_toggles_path
from api.data.freshness_calendars import _is_federal_business_day
from api.data.freshness_supervisor import JobContext
from api.tests.data.test_catalog_store import put
from api.tests.test_direction import config, world  # noqa: F401 - `world` is a fixture

NOW = datetime(2026, 11, 25, 12, 35, tzinfo=timezone.utc)
BY_ID = {e.id: e for e in listed.LIST}
VIX, BAA, CURVE = 'macro.1w.vix_vix3m', 'macro.1m.baa10y_change_3m', 'macro.1m.t10y2y'
LEVEL = {'VIXCLS': 20.0, 'VXVCLS': 25.0, 'BAA10Y': 1.5, 'T10Y2Y': 0.4, 'DGS10': 4.0}


def utc(text):
    return pd.Timestamp(text, tz='UTC')


def series(rows):
    return pd.Series([float(v) for v in rows.values()], index=pd.DatetimeIndex([utc(d) for d in rows]))


def fred(names=LEVEL, *, first='2026-05-01', last='2026-11-24', extra=()):
    """Business days, each known two days later; the value rises by 0.01 a day. `extra`: (name, day, known, value)."""
    rows = [(n, d, d + pd.Timedelta(days=2), LEVEL[n] + .01 * i) for n in names for i, d in enumerate(pd.bdate_range(first, last, tz='UTC'))]
    rows += [(n, utc(d), utc(k), v) for n, d, k, v in extra]
    df = pd.DataFrame(rows, columns=['n', 'event_ts_utc', 'k', 'value']).sort_values('k', kind='stable', ignore_index=True)
    put(pd.DataFrame({'series_id': 'macro:fred:' + df['n'] + ':-:value', 'event_ts_utc': df['event_ts_utc'],
                      'value': df['value'].astype('Float64'), 'quality_flag': 'ok'}), table='bitemporal_alfred', knowledge_ts_utc=df['k'])


def at(cut):
    return {s['id']: s for s in listed.catalogue(utc(cut).to_pydatetime())}


# --- the list ---------------------------------------------------------------------------------------------------------

def test_the_first_list():
    assert {(e.id, tuple(e.lanes), e.retired) for e in listed.LIST} == {
        (BAA, ('cycle', 'htf'), False), (CURVE, ('cycle', 'htf'), False),
        ('macro.1m.dgs10_change_3m', ('cycle', 'htf'), False), (VIX, ('mtf',), False)}


@pytest.mark.parametrize('change', [
    {'mechanism': ''}, {'transform': 'spread', 'months': None}, {'series': ['DGS10', 'DGS2']}, {'months': None},
    {'lanes': ['ltf']}, {'period': '1w'}, {'id': 'dgs10'}, {'note': 'x'}])
def test_an_entry_without_a_reason_or_with_a_level_is_refused(change):
    good = BY_ID['macro.1m.dgs10_change_3m'].model_dump()
    assert listed.parse_list(json.dumps([good]))
    with pytest.raises(ValueError):
        listed.parse_list(json.dumps([good | change]))
    with pytest.raises(ValueError):
        listed.parse_list(json.dumps([good, good]))


# --- the numbers ------------------------------------------------------------------------------------------------------

def test_the_three_calculations():
    october = utc('2026-10-31')
    assert listed.observe(BY_ID[BAA], {'BAA10Y': series({'2026-07-30': 1.5, '2026-07-31': 1.6, '2026-10-29': 2.0})}, october).model_dump() == {
        'last_day': '2026-10-31', 'value': pytest.approx(0.4), 'data_day': '2026-10-29'}
    assert listed.observe(BY_ID[CURVE], {'T10Y2Y': series({'2026-10-30': -0.2, '2026-11-02': 9})}, october).value == -0.2
    both = {'VIXCLS': series({'2026-11-19': 20, '2026-11-20': 30}), 'VXVCLS': series({'2026-11-19': 25})}
    assert listed.observe(BY_ID[VIX], both, utc('2026-11-22')).model_dump() == {'last_day': '2026-11-22', 'value': 0.8, 'data_day': '2026-11-19'}


@pytest.mark.parametrize('day, value', [('2026-10-26', 1.0), ('2026-10-25', None)])
def test_a_value_is_carried_for_five_days_at_most(day, value):
    assert listed.observe(BY_ID[CURVE], {'T10Y2Y': series({day: 1})}, utc('2026-10-31')).value == value


def test_from_2010_to_2030_no_weekend_or_holiday_makes_a_source_late():
    closed = {d.date() for d in GoodFriday.dates('2009-09-01', '2031-01-31')}
    offices = [d for d in (d.date() for d in pd.date_range('2009-09-01', '2031-01-31')) if _is_federal_business_day(d)]
    known = {d: following + timedelta(days=1) for d, following in zip(offices, offices[1:]) if d not in closed}      # published the next business day
    stamp, since = np.array(list(known), dtype='datetime64[D]'), np.array(list(known.values()), dtype='datetime64[D]')
    for entry in listed.LIST:
        ends = [p.end_time.date() for p in pd.period_range('2010-01-01', '2030-12-31', freq=listed.PERIODS[entry.period][0])]
        newest = {end: stamp[(since <= np.datetime64(end + timedelta(days=1))) & (stamp <= np.datetime64(end))][-1].astype(date) for end in ends}
        for end, following in zip(ends, ends[1:]):                                   # it counts until noon after the next period
            assert (following + timedelta(days=1) - newest[end]).days <= entry.staleness_limit_days, (entry.id, end)
        worst = max(ends, key=lambda end: end - newest[end])
        days = pd.DatetimeIndex(stamp[since <= np.datetime64(worst + timedelta(days=1))]).tz_localize('UTC')
        seen = listed.observe(entry, {name: pd.Series(1.0, days) for name in entry.series}, utc(worst))
        assert seen.data_day == str(newest[worst]) and (worst - newest[worst]).days >= 4, (entry.id, worst)


# --- from the store ---------------------------------------------------------------------------------------------------

def test_only_what_was_known_when_the_period_closed(world):  # noqa: F811
    fred(extra=[('T10Y2Y', '2026-10-30', '2026-11-03', 99.0)])                       # corrected after the month had closed
    assert listed.refresh(NOW, NOW) == (True, datetime(2026, 11, 26, 6, 35, tzinfo=timezone.utc))
    assert (at('2026-11-25')[CURVE]['value'], at('2026-11-25')[CURVE]['data_day']) == (pytest.approx(1.7), '2026-10-30')
    first = (store.folder() / 'sources.json').read_bytes()
    assert b':99.0' not in first
    listed.refresh(NOW + timedelta(hours=12), NOW + timedelta(hours=1))
    assert (store.folder() / 'sources.json').read_bytes() == first                   # it does not change afterwards


def test_what_is_stored_stays_also_when_an_older_value_turns_up(world):  # noqa: F811
    fred(('T10Y2Y',), last='2026-10-28')
    listed.refresh(NOW, NOW)
    first = at('2026-11-25')[CURVE]
    fred(('T10Y2Y',), first='2026-10-29', last='2026-10-29')                         # known on 31 October, stored late
    listed.refresh(NOW + timedelta(hours=1), NOW + timedelta(hours=1))
    assert at('2026-11-25')[CURVE] == first and first['data_day'] == '2026-10-28'
    assert at('2026-11-25')[BAA]['status'] == 'unavailable'
    fred(('BAA10Y',))                                                                # a period without a value is read again
    listed.refresh(NOW + timedelta(hours=2), NOW + timedelta(hours=2))
    assert at('2026-11-25')[BAA]['status'] == 'ok'


def test_a_period_counts_from_noon_on_the_day_after_it_closed(world):  # noqa: F811
    fred()
    monday = datetime(2026, 11, 23, 6, 35, tzinfo=timezone.utc)
    listed.refresh(monday, monday)
    before, after = at('2026-11-23T11:59')[VIX], at('2026-11-23T12:00')[VIX]
    assert (before['status'], after['status']) == ('ok', 'ok')
    assert (before['data_day'], after['data_day']) == ('2026-11-13', '2026-11-20')
    assert before['token'] != after['token'] and at('2026-11-24')[VIX]['token'] == after['token']


def test_it_waits_until_fred_has_been_asked_after_the_period_closed(world):  # noqa: F811
    fred()
    early, monday = datetime(2026, 11, 23, 5, 59, tzinfo=timezone.utc), datetime(2026, 11, 23, 6, 35, tzinfo=timezone.utc)
    assert listed.refresh(monday, None) == (False, monday + timedelta(minutes=20))
    assert not (store.folder() / 'sources.json').exists()
    assert listed.refresh(monday, early)[0] is False                                 # still Sunday in St. Louis
    assert at('2026-11-23T11:00')[VIX]['status'] == 'ok'                             # the week before still counts
    late = at('2026-11-23T13:00')[VIX]
    assert (late['status'], late['data_day']) == ('stale', '2026-11-13')
    assert listed.refresh(monday, monday)[0] is True and at('2026-11-23T13:00')[VIX]['data_day'] == '2026-11-20'


def test_a_series_that_is_not_stored_says_so_and_the_others_go_on(world):  # noqa: F811
    fred(('VIXCLS', 'VXVCLS', 'T10Y2Y'))
    listed.refresh(NOW, NOW)
    now = at('2026-11-25')
    assert (now[BAA]['status'], now[BAA]['value'], now[VIX]['status'], now[CURVE]['status']) == ('unavailable', None, 'ok', 'ok')


# --- the job and the page ---------------------------------------------------------------------------------------------

def job(asked):
    state = SimpleNamespace(get_dataset_state=lambda name: {'last_success_utc': asked} if name == 'lake_fred_alfred' else None)
    return supervisor_adapters.run_direction_sources(JobContext('direction_sources', REGISTRY.get('direction_sources'), state, NOW))


def test_the_job_says_what_it_waits_for_and_leaves_the_file_alone(world):  # noqa: F811
    store.show_sources({VIX: []})
    empty = (store.folder() / 'sources.json').read_bytes()
    gone = job('2026-11-25T12:00:00Z')
    assert (gone.status, gone.error_code) == ('unavailable', 'LakeUnavailable') and (store.folder() / 'sources.json').read_bytes() == empty
    fred()
    assert (job(None).status, job(None).reason) == ('warning', 'waits_for_fred')
    done = job('2026-11-25T12:00:00Z')
    assert (done.status, done.expiry_utc) == ('current', datetime(2026, 11, 26, 6, 35, tzinfo=timezone.utc))
    assert REGISTRY.get('direction_sources').enabled is False


@pytest.mark.parametrize('content', [None, '{"half', '[]', '{"macro.1w.vix_vix3m": [{"last_day": "2026-11-22", "value": "high", "data_day": null}]}',
                                     '{"macro.1w.vix_vix3m": [{"last_day": "2026-11-22", "value": NaN, "data_day": null}]}',
                                     '{"macro.1w.vix_vix3m": [{"last_day": "2026-11-22", "value": 0.8, "data_day": null}]}',
                                     '{"macro.1w.vix_vix3m": [{"last_day": "2026-11-22", "value": 0.8, "data_day": "2026-99-99"}]}',
                                     '{"macro.1w.vix_vix3m": [{"last_day": "2026-11-22", "value": 0.8, "data_day": "2026-11-29"}]}',
                                     '{"macro.1w.vix_vix3m": [{"last_day": "2026-11-22", "value": 0.8, "data_day": "2026-11-16"}]}'])
def test_a_missing_or_broken_file_never_breaks_the_page(world, content):  # noqa: F811
    client, _ = world
    without = direction_sources.build_catalogue(NOW)[:27]
    if content is not None:
        store.folder().mkdir(parents=True)
        (store.folder() / 'sources.json').write_text(content)
    answer = client.get('/api/direction')
    first = answer.json()['catalogue'][:27]
    assert answer.status_code == 200 and all(isinstance(s.get('trading_allowed'), bool) for s in first)
    assert [{k: v for k, v in s.items() if k != 'trading_allowed'} for s in first] == without
    assert {s['status'] for s in answer.json()['catalogue'][27:]} == {'unavailable'}


def test_an_old_file_is_late_and_the_page_stays_up(world):  # noqa: F811
    store.show_sources({VIX: [{'last_day': '2026-10-18', 'value': 0.85, 'data_day': '2026-10-15'}]})
    answer = world[0].get('/api/direction')
    old = next(s for s in answer.json()['catalogue'] if s['id'] == VIX)
    assert (answer.status_code, old['status'], old['value']) == (200, 'stale', 0.85)


def test_the_calculation_waits_a_while_for_a_listed_source_it_uses(world):  # noqa: F811
    client, _ = world
    rules = config()
    rules['inputs'][2] = {**rules['inputs'][2], 'source_id': VIX}
    assert client.post('/api/direction/config', json={'expected_revision': 'empty', 'config': rules}).status_code == 200
    store.show_sources({VIX: [{'last_day': '2026-11-15', 'value': 0.85, 'data_day': '2026-11-13'}]})
    monday = datetime(2026, 11, 23, 12, 40, tzinfo=timezone.utc)
    assert direction_computed.run(monday).status == 'waiting' and store.rows(monday) == []
    assert direction_computed.run(monday + timedelta(minutes=40)).status == 'current'
    assert store.rows(monday)[0]['lanes']['mtf']['word'] == 'late'


def test_a_confirmed_listed_source_does_not_hang_on_the_switch_of_the_calculations(world, monkeypatch):  # noqa: F811
    client, _ = world
    fred()
    listed.refresh(NOW, NOW)
    real = direction_sources.build_catalogue
    monkeypatch.setattr(direction_sources, 'build_catalogue', lambda today=None: real(today or NOW))
    rules = config() | {'cycle_influence': {'htf': 0.0, 'mtf': 0.0, 'ltf': 0.0}}
    rules['inputs'][2] = {**rules['inputs'][2], 'source_id': VIX, 'suggestion': {'lower': .9, 'upper': 1.0, 'higher_is_positive': False}}
    revision = client.post('/api/direction/config', json={'expected_revision': 'empty', 'config': rules}).json()['revision']
    token = next(s['token'] for s in client.get('/api/direction').json()['catalogue'] if s['id'] == VIX)
    asked = client.post('/api/direction/inputs/mtf/reading', json={'expected_revision': revision, 'action': 'confirm', 'source_token': token, 'reading': 1})
    assert asked.status_code == 200, asked.text
    seen = []
    for on in (True, False):
        default_toggles_path().parent.mkdir(parents=True, exist_ok=True)
        default_toggles_path().write_text(json.dumps({'direction_state': on}))
        got = client.get('/api/direction').json()
        assert (got['lanes']['mtf']['reading'], got['lanes']['mtf']['status']) == (1, 'confirmed')
        seen.append({k: v for k, v in got.items() if k not in ('generated_utc', 'chart_health')})
    assert seen[0] == seen[1]


def test_a_retired_source_stays_in_the_catalogue(world, monkeypatch):  # noqa: F811
    fred()
    listed.refresh(NOW, NOW)
    before = at('2026-11-25')[VIX]
    monkeypatch.setattr(listed, 'LIST', tuple(e.model_copy(update={'retired': True}) for e in listed.LIST))
    assert at('2026-11-25')[VIX] == {**before, 'retired': True}                      # same token: a confirmation survives
