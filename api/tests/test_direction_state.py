"""Step V, V-1: the calculated readings, the seven states and the starting model. Disposable stores only."""
from __future__ import annotations

import ast
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import itertools
import json
from pathlib import Path
import random

import pandas as pd
import pytest

from api.analytics import direction, direction_sources, direction_state
from api.analytics.direction_state import state as st
from api.analytics.direction_state.accept import (
    CALCULATED, LATE, NEEDS_LIMITS, NO_DATA, NOT_SET_UP, OPEN, WORDS, accept)
from api.analytics.direction_state.profile import DirectionProfile
from api.analytics.direction_state.start_model import START_MODEL
from api.data import cache, direction_store
from api.models.direction import DirectionConfig
from api.tests.test_direction import TODAY, config, decide, save, world  # noqa: F401 - `world` is a fixture

PACKAGE = Path(direction_state.__file__).parent
NOW = datetime(2026, 11, 25, 12, tzinfo=timezone.utc)
LANES = direction.LANES


def rules(**lanes):
    """One input per lane on a made-up source of that lane, limits ±1. Without Cycle's influence unless asked."""
    out = config()
    for item in out['inputs']:
        item.update(source_id=f"src.{item['lane']}", suggestion={'lower': -1.0, 'upper': 1.0, 'higher_is_positive': True})
        item.update(lanes.get(item['lane'], {}))
    out['cycle_influence'] = dict.fromkeys(('htf', 'mtf', 'ltf'), 0.0)
    return out


def catalogue(day='2026-11-24', **values):
    """A value per lane; None is a missing source, 'late' an old one."""
    out = []
    for lane in LANES:
        value = values.get(lane, 2.0)
        status = 'unavailable' if value is None else 'stale' if value == 'late' else 'ok'
        out.append({'id': f'src.{lane}', 'label': lane, 'lanes': [lane], 'value': 2.0 if value == 'late' else value,
                    'status': status, 'reason': None if status == 'ok' else status, 'data_day': day, 'token': f'{lane}{value}',
                    'source_version': 'x', 'staleness_limit_days': 3})
    return out


# --- accept -----------------------------------------------------------------------------------------------------------

def test_the_calculated_reading_equals_confirming_every_suggestion_by_hand(world):  # noqa: F811
    client, _ = world
    save(client)
    for lane in LANES:
        snapshot = client.get('/api/direction').json()
        suggestion = next(i for i in snapshot['inputs'] if i['id'] == lane)['suggestion_reading']
        assert decide(client, lane, suggestion, snapshot=snapshot).status_code == 200
    confirmed = client.get('/api/direction').json()
    calculated = accept(confirmed['config'], direction_sources.build_catalogue(), NOW)['lanes']
    for lane in LANES:
        for key in ('reading', 'baseline', 'balance', 'data_day'):
            assert calculated[lane][key] == confirmed['lanes'][lane][key], (lane, key)
    assert {lane['word'] for lane in calculated.values()} == {'calculated'}


def test_calculating_changes_no_byte_of_the_owners_history(world):  # noqa: F811
    client, _ = world
    save(client)
    path = direction_store.database_path()
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    accept(direction.snapshot()['config'], direction_sources.build_catalogue(), NOW)
    assert client.get('/api/direction/start-model').status_code == 200
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


@pytest.mark.parametrize('change, values, code, blocked', [
    ({}, {}, CALCULATED, []),
    ({'suggestion': None}, {}, NEEDS_LIMITS, ['htf']),
    ({}, {'htf': 'late'}, LATE, ['htf']),
    ({}, {'htf': None}, NO_DATA, ['htf']),
    ({'contribute': False}, {}, NOT_SET_UP, []),
    ({'suggestion': None}, {'htf': None}, NEEDS_LIMITS, ['htf']),
])
def test_the_word_of_a_lane_names_what_is_in_the_way(change, values, code, blocked):
    lane = accept(rules(htf=change), catalogue(**values), NOW)['lanes']['htf']
    assert (lane['code'], lane['blocked_by']) == (code, blocked)
    assert (lane['reading'] is not None) == (code == CALCULATED)
    assert WORDS[code] == lane['word']


def test_several_faults_name_every_input_and_show_the_first_word():
    config_ = rules()
    second = {**config_['inputs'][1], 'id': 'second', 'source_id': 'src.mtf', 'lane': 'htf'}
    third = {**config_['inputs'][1], 'id': 'third', 'source_id': 'src.ltf', 'lane': 'htf'}
    config_['inputs'] += [second, third]
    lane = accept(config_, catalogue(htf='late', mtf=None), NOW)['lanes']['htf']
    assert (lane['word'], lane['blocked_by']) == ('no data', ['htf', 'second'])


def test_an_observation_that_is_too_old_on_the_day_itself_is_late():
    assert accept(rules(), catalogue(day='2026-11-21'), NOW)['lanes']['ltf']['code'] == LATE


def test_an_open_cycle_is_an_answer_and_a_lane_that_leans_on_it_says_so():
    config_ = rules()
    config_['cycle_influence']['ltf'] = 0.5
    lanes = accept(config_, catalogue(cycle=0.0), NOW)['lanes']
    assert lanes['cycle']['code'] == OPEN and lanes['cycle']['reading'] is None
    assert (lanes['ltf']['code'], lanes['ltf']['waits_for_cycle'], lanes['ltf']['baseline']) == (OPEN, True, 1.0)
    assert lanes['mtf']['code'] == CALCULATED and not lanes['mtf']['waits_for_cycle']
    lanes = accept(config_, catalogue(cycle=None), NOW)['lanes']
    assert (lanes['ltf']['word'], lanes['ltf']['blocked_by'], lanes['ltf']['waits_for_cycle']) == ('no data', ['cycle'], True)


def test_accept_has_no_memory_and_does_not_touch_what_it_gets():
    config_, first = rules(), catalogue(ltf=-2.0)
    copy = deepcopy((config_, first))
    once = accept(config_, first, NOW)
    accept(config_, catalogue(ltf=2.0), NOW)
    assert accept(config_, first, NOW) == once and (config_, first) == copy


def second_rule(text: str) -> bool:
    """The rule itself: a comparison with a limit, or a weighted sum of readings."""
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Compare) and any(
                isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) and n.slice.value in ('lower', 'upper')
                for n in ast.walk(node)):
            return True
        if isinstance(node, ast.FunctionDef) and node.name in ('accept', '_suggest', 'evaluate'):
            return True
    return False


def test_the_rule_stands_in_one_place():
    root = PACKAGE.parents[1]
    found = {p.relative_to(root).as_posix() for folder in ('analytics', 'data', 'routers', 'scripts')
             for p in (root / folder).rglob('*.py')
             if 'direction' in p.as_posix() and second_rule(p.read_text(encoding='utf-8'))}
    assert found == {'analytics/direction.py', 'analytics/direction_state/accept.py'}
    assert second_rule("def f(v, r):\n    return -1 if v < r['lower'] else 1")          # the planted copy


def test_the_package_opens_no_store_and_never_decides():
    for path in PACKAGE.glob('*.py'):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        names = {n.module or '' for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        names |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        assert not [n for n in names if n.startswith('api.data') or n == 'sqlite3'], path.name
        assert not [n for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr in ('mutate', 'snapshot', 'transaction')]


# --- the seven states -------------------------------------------------------------------------------------------------

def lane(reading, code=CALCULATED):
    return {'code': code, 'baseline': None if reading is None else float(reading), 'boundary': 1.0, 'reading': reading}


def five(cycle, htf, mtf, ltf, fast):
    return {'cycle': lane(cycle), 'htf': lane(htf), 'mtf': lane(mtf), 'ltf': lane(ltf)}, lane(fast)


def test_the_map_is_the_approved_one():
    raw = (PACKAGE / 'state_map_v2.json').read_bytes().replace(b'\r\n', b'\n')
    assert hashlib.sha256(raw).hexdigest() == 'de568b0f0cdc1b12eac47c6e3db5ce472a44ddfcd19d1ce5245698f8eb8d466e'


def test_every_combination_has_one_state_and_a_better_lane_never_gives_a_worse_one():
    table, rank = st.MAP['long_medium_short_fast'], {n: i for i, n in enumerate(st.MAP['worst_to_best'])}
    every = list(itertools.product((-1, 0, 1), repeat=4))
    assert set(table) == {','.join(map(str, v)) for v in every} and set(rank) == set(st.MAP['names'])
    counts = {name: list(table.values()).count(name) for name in rank}
    assert counts == {'RG0': 0, 'RG1': 1, 'RG2': 5, 'RG3': 21, 'RG4': 4, 'RG7': 19, 'RG5': 9, 'RG6': 22}
    steps = [(v, (*v[:i], v[i] + 1, *v[i + 1:])) for v in every for i in range(4) if v[i] < 1]
    assert len(steps) == 216
    assert not [s for s in steps if rank[st.state_now(s[1])] < rank[st.state_now(s[0])]]


@pytest.mark.parametrize('four, state', [
    ((1, 1, 1, 1), 'RG1'), ((1, 1, 1, -1), 'RG3'), ((1, 0, 1, 0), 'RG2'), ((0, -1, -1, 0), 'RG6'),
    ((0, 1, 1, 0), 'RG4'), ((0, 0, 0, 1), 'RG7'), ((-1, 0, 0, 1), 'RG6'), ((-1, 1, 0, 0), 'RG5')])
def test_the_examples_of_the_spec(four, state):
    assert st.state_now(four) == state


@pytest.mark.parametrize('code', [NEEDS_LIMITS, LATE, NO_DATA, NOT_SET_UP])
@pytest.mark.parametrize('missing', [*LANES, 'fast'])
def test_one_missing_lane_makes_the_state_unknown(missing, code):
    lanes, fast = five(1, 1, 1, 1, 1)
    if missing == 'fast':
        fast = lane(None, code)
    else:
        lanes[missing] = lane(None, code)
    assert st.state_now(st.values(lanes, fast, 'both')) == 'RG0'
    assert st.values(five(1, 1, 1, 1, 1)[0], None, 'both') is None


def test_the_long_value_follows_the_chosen_rule_and_an_open_cycle_counts_as_zero():
    for cycle, htf, both, no_objection in [(1, 1, 1, 1), (1, 0, 0, 1), (1, -1, 0, 0), (0, -1, 0, -1), (-1, -1, -1, -1)]:
        lanes, fast = five(cycle, htf, 0, 0, 0)
        if cycle == 0:
            lanes['cycle'].update(code=OPEN, reading=None)
        assert st.values(lanes, fast, 'both')[0] == both and st.values(lanes, fast, 'no_objection')[0] == no_objection


def test_the_influence_of_cycle_is_left_out_of_the_other_lanes():
    config_ = rules()
    config_['cycle_influence']['mtf'] = 1.0
    lanes = accept(config_, catalogue(cycle=2.0, mtf=0.0), NOW)['lanes']
    assert lanes['mtf']['reading'] == 1                                      # with Cycle's help
    assert st.values(lanes, lane(0), 'both') == (1, 0, 1, 0)                 # by itself: nothing


def test_a_worse_state_counts_at_once_and_a_better_one_after_two():
    assert [st.state_that_counts(a, b) for a, b in [
        ('RG2', 'RG6'), ('RG6', 'RG2'), ('RG2', 'RG2'), ('RG7', 'RG4'), ('RG4', 'RG7'), (None, 'RG1'), ('RG1', 'RG0')]] == [
        'RG6', 'RG6', 'RG2', 'RG7', 'RG7', 'RG0', 'RG0']


def test_the_state_that_counts_depends_on_two_answers_only():
    rng, names = random.Random(7), st.MAP['worst_to_best']
    for _ in range(500):
        tail = rng.choices(names, k=6)
        runs = []
        for head in ([], rng.choices(names, k=5)):
            series = [*head, *tail]
            runs.append([st.state_that_counts(a, b) for a, b in itertools.pairwise(series)][-5:])
        assert runs[0] == runs[1]


# --- profile and starting model ---------------------------------------------------------------------------------------

def test_a_profile_is_one_set_of_rules():
    model = START_MODEL.config
    version = direction_store.digest(model.model_dump())
    one = DirectionProfile(config=model, config_version=version, fast=START_MODEL.fast)
    assert one.profile_id == DirectionProfile.model_validate_json(one.model_dump_json()).profile_id and len(one.profile_id) == 12
    assert one.profile_id != DirectionProfile(config=model, config_version=version, long_rule='no_objection',
                                              fast=START_MODEL.fast).profile_id
    with pytest.raises(ValueError, match='version'):
        DirectionProfile(config=model, config_version='0' * 64)


def test_the_starting_model_is_the_approved_table():
    table = {i.lane: (i.source_id, i.suggestion.lower, i.suggestion.upper) for i in START_MODEL.config.inputs}
    assert table == {'cycle': ('btc.1m.sma12', -5, 5), 'htf': ('btc.200d.distance', -2, 2),
                     'mtf': ('btc.1w.sma12', -3, 3), 'ltf': ('btc.1d.sma12', -1.5, 1.5)}
    fast, = START_MODEL.fast.inputs
    assert (fast.source_id, fast.suggestion.lower, fast.suggestion.upper) == ('fast.move_24h_vol', -0.5, 0.5)
    raw = (PACKAGE / 'start_model.json').read_bytes().replace(b'\r\n', b'\n')
    assert hashlib.sha256(raw).hexdigest() == 'f94ff15510842ae96a6fe1213738de0d983b17e5d7ad7c205520ff4e52680430'


def test_the_starting_model_is_only_a_draft_until_the_owner_saves_it(world):  # noqa: F811
    client, _ = world
    start = client.get('/api/direction/start-model').json()
    assert set(start['reasons']) == {i['id'] for i in [*start['config']['inputs'], *start['fast']['inputs']]}
    assert not direction_store.database_path().exists() and client.get('/api/direction').json()['config'] is None
    save(client, start['config'])
    data = client.get('/api/direction').json()
    assert data['config'] == DirectionConfig.model_validate(start['config']).model_dump()
    assert all(lane['reading'] is None for lane in data['lanes'].values())          # saving confirms nothing
    assert {lane['word'] for lane in accept(data['config'], data['catalogue'], NOW)['lanes'].values()} == {'calculated'}


# --- the new source ---------------------------------------------------------------------------------------------------

def test_the_200_day_source_comes_after_the_26_and_changes_none_of_them(world):  # noqa: F811
    listed = direction_sources.build_catalogue(TODAY)
    assert [s['id'] for s in listed][26:] == ['btc.200d.distance'] and set(direction_sources.LISTED) == {'btc.200d.distance'}
    assert direction_store.digest([[s['id'], s['token']] for s in listed[:26]]) == '992b8be24a5cc2ec33488875f935b4cc2bac70979c016ab7f0056a0a801b77ad'


def test_the_200_day_distance_uses_closed_days_only(world):  # noqa: F811
    _, bars = world
    source = direction_sources.build_catalogue(TODAY)[-1]
    closed = bars['close'][bars['timestamp'] < TODAY].iloc[-200:]                     # today's bar still forms
    assert source['value'] == pytest.approx((closed.iloc[-1] / closed.mean() - 1) * 100)
    assert (source['data_day'], source['lanes'], source['status']) == ('2026-11-24', ['cycle', 'htf'], 'ok')


@pytest.mark.parametrize('keep, status', [(200, 'ok'), (199, 'unavailable')])
def test_the_200_day_distance_needs_200_days_without_a_hole(world, keep, status):  # noqa: F811
    _, bars = world
    hole = TODAY - pd.Timedelta(days=keep + 1)
    path = cache.ohlcv_path('BTC', '1d')
    path.unlink()
    cache.write_ohlcv('BTC', '1d', bars[bars['timestamp'] != hole], fetched_at=TODAY)
    source = direction_sources.build_catalogue(TODAY)[-1]
    assert source['status'] == status and (source['value'] is None) == (status != 'ok')


def test_a_listed_source_counts_for_the_health_line_only_when_the_model_uses_it(world, monkeypatch):  # noqa: F811
    client, _ = world
    real = direction_sources.build_catalogue
    def broken(today=None):
        return [{**s, 'status': 'ok'} if s['id'] not in direction_sources.LISTED else
                {**s, 'status': 'unavailable', 'value': None, 'data_day': '2027-01-01'} for s in real(today)]
    monkeypatch.setattr(direction_sources, 'build_catalogue', broken)
    health = client.get('/api/direction').json()['chart_health']
    assert '2027' not in json.dumps(health) and 'partial' not in json.dumps(health)
