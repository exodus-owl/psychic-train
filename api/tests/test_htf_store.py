from copy import deepcopy
from datetime import datetime, timezone
import gzip
import hashlib
from pathlib import Path
import sqlite3

import pytest

from api.analytics import htf_view
from api.data import cache, htf_store as store
from api.data.direction_store import digest
from api.models.htf import HtfDataset, HtfSeries
from api.scripts import pack_htf


@pytest.fixture(autouse=True)
def isolated(tmp_path,monkeypatch):
    monkeypatch.setattr(cache,'CACHE_ROOT',tmp_path/'market')
    monkeypatch.setenv('SCREENER_HTF_ROOT',str(tmp_path/'private-htf'))


def packet(reason='No observations'):
    # An honestly unavailable storage fixture; no invented current reading.
    return dict(source_id='justowling_htf_bottom_evidence',algorithm='test-unavailable',
        method_hash=digest('method'),semantic_digest=digest(reason),data_day='2026-11-25',
        evaluated_at='2026-11-26T17:00:00Z',availability_basis='first_seen',profile='full-16',
        status='unavailable',reason=reason,score=None,expected_weight=9.16,available_weight=0,
        components=[],provenance=[],fresh_until='2026-11-28T00:00:00Z')


def dataset():
    return HtfDataset({'price':HtfSeries('CM','1','USD',{'2026-11-25':123.25},
        {'2026-11-25':'2026-11-26T01:00:00Z'})},'2026-11-25',audit={'collected_at':'2026-11-26T17:00:00Z'})


def comparison_packet(source):
    from api.analytics.htf_comparison import comparison_definition
    result = comparison_definition(source)
    result['rows'] = [dict(data_day='2026-11-25', score=None, status='unavailable', reason='No observations',
        btc_price_usd=source.series['price'].values['2026-11-25'],
        missing_factors=[factor['id'] for factor in result['included_factors']], primary_missing_factors=[])]
    return result


def test_absent_read_never_creates_private_data(tmp_path):
    root = tmp_path/'absent'
    assert store.read_evidence(root) is None and store.read_history(root) == []
    assert store.load_dataset(root) is None and not root.exists()


def test_dataset_and_prior_generation_roundtrip_remain_immutable():
    a = packet()
    first = store.publish_generation(dataset(),a,[a])
    root = store.private_root()
    archive = (root/'generations'/f'{first}.json').read_bytes()
    restored = store.load_dataset()
    assert restored.series['price'].values['2026-11-25'] == 123.25
    assert restored.series['price'].first_seen['2026-11-25'] == '2026-11-26T01:00:00Z'
    b = packet('Correction unavailable')
    store.publish_generation(dataset(),b,[b],expected_generation=first)
    assert store.read_evidence()['reason'] == 'Correction unavailable'
    assert (root/'generations'/f'{first}.json').read_bytes() == archive
    with pytest.raises(store.StoreError,match='concurrently'):
        store.publish_generation(dataset(),a,[a],expected_generation=first)
    assert store.read_evidence()['reason'] == 'Correction unavailable'


def test_failed_atomic_commit_keeps_old_evidence_and_history(monkeypatch):
    a,b = packet('old'),packet('new')
    first = store.publish_generation(dataset(),a,[a])
    atomic = cache._atomic_write_bytes
    def fail_pointer(body,path):
        if path.name == 'current.json':
            raise OSError('injected interrupted commit')
        atomic(body,path)
    monkeypatch.setattr(cache,'_atomic_write_bytes',fail_pointer)
    with pytest.raises(OSError,match='interrupted'):
        store.publish_generation(dataset(),b,[b])
    assert store.read_generation()['generation'] == first
    assert store.read_evidence()['reason'] == 'old' and store.read_history()[0]['reason'] == 'old'


def test_merge_preserves_first_seen_but_correction_resets_it_and_versions_refuse():
    old = dataset().series['price']
    incoming = deepcopy(old)
    incoming.first_seen['2026-11-25'] = '2026-11-27T01:00:00Z'
    assert store.merge_series(old,incoming).first_seen['2026-11-25'] == '2026-11-26T01:00:00Z'
    incoming.values['2026-11-25'] = 124.5
    assert store.merge_series(old,incoming).first_seen['2026-11-25'] == '2026-11-27T01:00:00Z'
    incoming.version = '2'
    with pytest.raises(store.StoreError,match='method changed'):
        store.merge_series(old,incoming)


def test_rejects_checkout_roots_and_corrupt_objects(tmp_path):
    with pytest.raises(store.StoreError,match='outside'):
        store.private_root(Path(__file__).resolve().parents[2]/'private-test')
    store.publish_generation(dataset(),packet(),[packet()])
    root = store.private_root()
    key = store.read_generation()['evidence']
    (root/'objects'/f'{key}.json.gz').write_bytes(gzip.compress(b'{}'))
    with pytest.raises(store.StoreError,match='digest mismatch'):
        store.read_evidence()


# --- packed objects ---------------------------------------------------------------------------------------------------

def _old_store(*reasons):
    """A store as it was before objects were packed; returns its root and the bytes of every object by name."""
    for reason in reasons:
        store.publish_generation(dataset(), packet(reason), [packet(reason)])
    root = store.private_root()
    objects = {}
    for packed in (root/'objects').glob('*.json.gz'):
        name = packed.name.removesuffix('.json.gz')
        objects[name] = gzip.decompress(packed.read_bytes())
        (root/'objects'/f'{name}.json').write_bytes(objects[name])
        packed.unlink()
    return root, objects


def _names(root, suffix):
    return {p.name.removesuffix(suffix) for p in (root/'objects').glob(f'*{suffix}')}


def test_a_new_object_is_packed_under_the_hash_of_its_own_bytes():
    store.publish_generation(dataset(), packet(), [packet()])
    root = store.private_root()
    assert not _names(root, '.json')
    for name in _names(root, '.json.gz'):
        assert hashlib.sha256(gzip.decompress((root/'objects'/f'{name}.json.gz').read_bytes())).hexdigest() == name


def test_old_objects_stay_readable_and_are_not_stored_twice():
    root, objects = _old_store('a')
    assert store.read_evidence()['reason'] == 'a' and store.load_dataset().series['price'].values['2026-11-25'] == 123.25
    store.publish_generation(dataset(), packet('a'), [packet('a')])
    assert _names(root, '.json') == set(objects) and not _names(root, '.json.gz')


def test_packing_keeps_every_byte_of_every_object_and_a_second_run_does_nothing():
    root, objects = _old_store('a', 'b', 'c')
    payload = root/'objects'/('0'*64 + '.bin')
    payload.write_bytes(b'provider answer')
    said = []
    assert pack_htf.pack(go=False, say=said.append) == 0 and _names(root, '.json') == set(objects)       # counting changes nothing
    assert pack_htf.pack(go=True, say=said.append) == 0
    assert not _names(root, '.json') and {n: store.read_object(root, n) for n in _names(root, '.json.gz')} == objects
    assert payload.read_bytes() == b'provider answer' and store.read_evidence()['reason'] == 'c'
    assert pack_htf.pack(go=True, say=said.append) == 0 and '0 old objects' in said[-2]


@pytest.mark.parametrize('stop', ['write', 'read', 'unlink'])
def test_stopping_at_any_step_loses_nothing_and_the_next_run_finishes(monkeypatch, stop):
    root, objects = _old_store('a')
    with monkeypatch.context() as m:
        def stopped(*_, **__):
            raise KeyboardInterrupt
        if stop == 'write':
            m.setattr(cache, '_atomic_write_bytes', stopped)
        elif stop == 'read':
            m.setattr(store, '_unpack', stopped)
        else:
            m.setattr(Path, 'unlink', stopped)
        with pytest.raises(KeyboardInterrupt):
            pack_htf.pack(go=True, say=lambda *_: None)
    assert _names(root, '.json') == set(objects)
    assert {n: store.read_object(root, n) for n in objects} == objects
    assert pack_htf.pack(go=True, say=lambda *_: None) == 0
    assert not _names(root, '.json') and {n: store.read_object(root, n) for n in objects} == objects


def test_a_damaged_object_is_left_alone_and_named():
    root, objects = _old_store('a')
    bad = sorted(objects)[0]
    (root/'objects'/f'{bad}.json').write_bytes(b'damaged')
    said = []
    assert pack_htf.pack(go=True, say=said.append) == 2
    assert _names(root, '.json') == {bad} and (root/'objects'/f'{bad}.json').read_bytes() == b'damaged'
    assert _names(root, '.json.gz') == set(objects) - {bad} and any(bad in x for x in said)


def test_a_packed_file_that_is_not_the_original_never_costs_the_original():
    root, objects = _old_store('a')
    name = sorted(objects)[0]
    (root/'objects'/f'{name}.json.gz').write_bytes(gzip.compress(b'something else'))
    with pytest.raises(store.StoreError, match='not the original'):
        store.pack_object(root, root/'objects'/f'{name}.json')
    assert (root/'objects'/f'{name}.json').read_bytes() == objects[name]


def test_an_object_packed_between_two_looks_is_still_read(monkeypatch):
    root, objects = _old_store('a')
    name = sorted(objects)[0]
    real, looks = store._file, []

    def between(where, relative):
        path = real(where, relative)
        if relative == f'objects/{name}.json' and not looks:
            looks.append(1)
            store.pack_object(root, path)
        return path
    monkeypatch.setattr(store, '_file', between)
    assert store.read_object(root, name) == objects[name] and looks


def test_a_writer_that_is_busy_stops_the_packing_and_keeps_the_object():
    root, objects = _old_store('a')
    db = sqlite3.connect(root/'writer.sqlite3', isolation_level=None)
    try:
        db.execute('BEGIN IMMEDIATE')
        with pytest.raises(store.StoreError, match='busy'):
            store.pack_object(root, root/'objects'/f'{sorted(objects)[0]}.json')
    finally:
        db.close()
    assert _names(root, '.json') == set(objects)


@pytest.mark.parametrize('packed, reason', [
    (gzip.compress(b'x' * 2000), 'size bound'), (gzip.compress(b'{}')[:-4], 'unreadable'),
    (gzip.compress(b'{}') + b'more', 'unreadable'), (b'no gzip', 'unreadable'), (b'', 'unreadable')],
    ids=['too-large', 'cut-off', 'something-after', 'not-gzip', 'empty'])       # gzip bytes hold the time: no stable name
def test_a_packed_file_is_bounded_by_its_unpacked_size_and_must_be_whole(monkeypatch, packed, reason):
    monkeypatch.setattr(store, 'MAX_ARTIFACT', 1000)
    with pytest.raises(store.StoreError, match=reason):
        store._unpack(packed)


def test_one_response_cannot_mix_generation_during_publication(monkeypatch):
    a,b = packet('old'),packet('new')
    old, new = dataset(), dataset()
    new.series['price'].values['2026-11-25'] = 456.75
    store.publish_generation(old,a,[a],comparison=comparison_packet(old))
    original = store._artifact
    advanced = False
    def crossing(root,key,generation=None):
        nonlocal advanced
        result = original(root,key,generation)
        if key == 'evidence' and not advanced:
            advanced = True
            store.publish_generation(new,b,[b],comparison=comparison_packet(new))
        return result
    monkeypatch.setattr(store,'_artifact',crossing)
    response = htf_view.snapshot(datetime(2026,11,26,18,tzinfo=timezone.utc))
    assert response['evidence']['reason'] == 'old'
    assert response['history'][0]['reason'] == 'old'
    assert response['comparison']['rows'][0]['btc_price_usd'] == 123.25
    assert htf_view.snapshot()['comparison']['rows'][0]['btc_price_usd'] == 456.75
    assert store.read_evidence()['reason'] == 'new'


def test_dotdot_cannot_place_provider_data_in_a_checkout():
    repo = Path(__file__).resolve().parents[2]
    disguised = repo.parent / 'nonexistent-decoy' / '..' / repo.name / 'web' / 'public' / 'never-write'
    with pytest.raises(store.StoreError,match='outside'):
        store.private_root(disguised)


def test_acquisition_checkpoint_is_unpublished_and_resumes_exact_data():
    from api.data import htf_checkpoint
    a = packet('active prior')
    base = store.publish_generation(dataset(),a,[a])
    context = {'base_generation':base,'changes':['2026-11-25'],'full':False}
    htf_checkpoint.save(dataset(),[{'provider':'recorded-test','body':b'exact original payload'}],context)
    assert store.read_evidence()['reason'] == 'active prior'
    restored,raw,state = htf_checkpoint.load()
    assert restored.series['price'].values['2026-11-25'] == 123.25
    assert raw[0]['body'] == b'exact original payload' and state == context
    store.publish_generation(dataset(),packet('new active'),[packet('new active')])
    with pytest.raises(store.StoreError,match='changed before'):
        htf_checkpoint.save(restored,raw,context)


def test_checkpoint_does_not_replace_an_unrecognized_private_file():
    from api.data import htf_checkpoint
    root = store.private_root()
    root.mkdir()
    pending = root/'pending.json'
    pending.write_bytes(b'unrelated preserved bytes')
    with pytest.raises(store.StoreError):
        htf_checkpoint.save(dataset(),[],{'base_generation':None,'changes':['2026-11-25'],'full':True})
    assert pending.read_bytes() == b'unrelated preserved bytes'


def test_comparison_date_mismatch_and_invalid_prices_preserve_active_generation():
    source, a = dataset(), packet()
    first = store.publish_generation(source,a,[a],comparison=comparison_packet(source))
    bad = comparison_packet(source)
    bad['rows'][0]['data_day'] = '2026-11-24'
    with pytest.raises(store.StoreError, match='same dated generation'):
        store.publish_generation(source,a,[a],comparison=bad,expected_generation=first)
    bad = comparison_packet(source)
    bad['rows'][0]['btc_price_usd'] = 0
    with pytest.raises(store.StoreError, match='score or price'):
        store.publish_generation(source,a,[a],comparison=bad,expected_generation=first)
    assert store.read_generation()['generation'] == first
    assert htf_view.snapshot()['comparison']['rows'][0]['btc_price_usd'] == 123.25


def _seed_refresh_generation():
    ds = HtfDataset(
        {
            'price': HtfSeries('CM', '1', 'USD', {'2026-11-25': 123.25}, {'2026-11-25': '2026-11-26T01:00:00Z'}),
            'mvrv': HtfSeries('Bitview', '1', 'ratio', {'2026-11-25': 1.5}, {'2026-11-25': '2026-11-26T01:00:00Z'}, metadata={'index': 'day1'}),
            'ofr': HtfSeries('OFR', '1', 'index', {'2026-11-25': 0.1}, {'2026-11-25': '2026-11-26T01:00:00Z'}),
            'etf_flow_btc': HtfSeries('BG', '1', 'BTC', {'2026-11-25': 10.0}, {'2026-11-25': '2026-11-26T01:00:00Z'}),
        },
        '2026-11-25',
        halvings={},
        audit={'collected_at': '2026-11-26T17:00:00Z'},
    )
    a = packet()
    return store.publish_generation(ds, a, [a], comparison=comparison_packet(ds))


def _patch_refresh_env(monkeypatch, *, bv_version='1', bv_unit='ratio'):
    from api.scripts import refresh_htf
    cm_calls, bv_calls, etf_calls, reserve_calls = [], [], [], []
    monkeypatch.setattr(refresh_htf.time, 'sleep', lambda _s: None)
    monkeypatch.setattr(refresh_htf, 'score_dataset', lambda _ds, cut, basis: packet())
    monkeypatch.setattr(refresh_htf, 'score_history', lambda _ds, _first, _last: [packet()])
    monkeypatch.setattr(refresh_htf, 'build_comparison', lambda ds, _rev, previous=None: comparison_packet(ds))

    def fake_cm(_client, begin, end):
        cm_calls.append((begin, end))
        return HtfSeries('CM', '1', 'USD', {'2026-11-25': 123.25}, {'2026-11-25': '2026-11-26T01:00:00Z'}), {'provider': 'CM', 'body': b'{}'}

    def fake_bv(_client, begin, boundary_end):
        bv_calls.append((begin, boundary_end))
        bv = {'mvrv': HtfSeries('Bitview', bv_version, bv_unit, {'2026-11-25': 1.5}, {'2026-11-25': '2026-11-26T01:00:00Z'}, metadata={'index': 'day1'})}
        return bv, '2026-11-25', {}, [{'provider': 'Bitview', 'body': b'{}'}], {'tip': 1}

    def fake_ofr(_client):
        return HtfSeries('OFR', '1', 'index', {'2026-11-25': 0.1}, {'2026-11-25': '2026-11-26T01:00:00Z'}), {'provider': 'OFR', 'body': b'{}'}

    def fake_etf(_client, begin, end):
        etf_calls.append((begin, end))
        return HtfSeries('BG', '1', 'BTC', {'2026-11-25': 10.0}, {'2026-11-25': '2026-11-26T01:00:00Z'}), {'provider': 'BG', 'body': b'{}'}

    def fake_reserve(_now):
        reserve_calls.append(True)
        return True

    monkeypatch.setattr(refresh_htf.coinmetrics_adapter, 'fetch', fake_cm)
    monkeypatch.setattr(refresh_htf.bitview_adapter, 'fetch', fake_bv)
    monkeypatch.setattr(refresh_htf.ofr_adapter, 'fetch', fake_ofr)
    monkeypatch.setattr(refresh_htf.htf_etf_adapter, 'fetch', fake_etf)
    monkeypatch.setattr(refresh_htf, 'reserve_etf_request', fake_reserve)
    return refresh_htf, cm_calls, bv_calls, etf_calls, reserve_calls


def test_daily_refresh_version_bump_promotes_to_origin_reconciliation(monkeypatch):
    first = _seed_refresh_generation()
    refresh_htf, cm_calls, bv_calls, etf_calls, reserve_calls = _patch_refresh_env(monkeypatch, bv_version='2')

    result = refresh_htf.refresh(backfill=False, client=object())

    assert result['generation'] != first
    assert len(cm_calls) == 2
    assert cm_calls[0][0] == '2026-11-18'
    assert cm_calls[1][0] == '2010-07-18'
    assert len(bv_calls) == 2
    assert bv_calls[0][0] == '2026-11-18'
    assert bv_calls[1][0] == '2010-07-18'
    assert len(reserve_calls) == 1
    assert len(etf_calls) == 1 and etf_calls[0][0] == '2024-01-11'
    restored = store.load_dataset()
    assert restored.series['mvrv'].version == '2'
    assert restored.audit['reconciliation'] == 'explicit full/backfill'


def test_daily_refresh_method_change_fails_before_reserving_etf_budget(monkeypatch):
    first = _seed_refresh_generation()
    refresh_htf, cm_calls, bv_calls, etf_calls, reserve_calls = _patch_refresh_env(monkeypatch, bv_unit='percent')

    with pytest.raises(store.StoreError, match='Provider method changed; explicit full backfill/reconciliation is required'):
        refresh_htf.refresh(backfill=False, client=object())

    assert len(cm_calls) == 1
    assert len(bv_calls) == 1
    assert reserve_calls == []
    assert etf_calls == []
    assert store.read_generation()['generation'] == first
