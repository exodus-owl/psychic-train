"""Coin Metrics Community: the bitcoin PriceUSD fixing (day D is the D+1 midnight), and daily chain activity."""
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx

from api.data.htf_transport import SourceError, iso_day, number, request_json, utc_stamp
from api.models.htf import HtfSeries

URL = 'https://community-api.coinmetrics.io/v4/timeseries/asset-metrics'
ORIGIN = '2010-07-18'
ATTRIBUTION = 'Source: Coin Metrics Community, https://coinmetrics.io/.'
# Our metric name -> theirs. AdrActCnt counts an address once a day, as sender or as receiver.
ACTIVITY_METRICS = {'active_addresses': 'AdrActCnt', 'transactions': 'TxCnt'}


@dataclass
class ActivitySeries:
    status: str                                                         # "ok" or "unavailable"
    points: list[tuple[str, float]] = field(default_factory=list)       # (YYYY-MM-DD UTC, value), ascending
    reason: str | None = None


def _activity_rows(asset: str, metrics: tuple[str, ...], client: httpx.Client) -> tuple[list[dict], str | None]:
    try:
        resp = client.get(URL, params={
            'assets': asset, 'metrics': ','.join(ACTIVITY_METRICS[m] for m in metrics), 'frequency': '1d',
            'paging_from': 'start', 'page_size': 10000})
    except httpx.HTTPError as exc:
        return [], f'fetch-failed: {type(exc).__name__}'
    if resp.status_code != 200:
        return [], f'http-{resp.status_code}'
    try:
        payload = resp.json()
    except ValueError:
        return [], 'invalid-json'
    rows = payload.get('data') if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not all(
            isinstance(r, dict) and r.get('asset') == asset and isinstance(r.get('time'), str) for r in rows):
        return [], 'unexpected-shape'
    if payload.get('next_page_url'):
        return [], 'truncated'                      # 10,000 days in one page; more would be a silent cut
    return rows, None


def fetch_activity(asset: str, metrics: tuple[str, ...], client: httpx.Client) -> dict[str, ActivitySeries]:
    """The whole daily history of the asked metrics in one request. Never raises for a bad answer."""
    rows, problem = _activity_rows(asset, metrics, client)
    out = {}
    for metric in metrics:
        points = {}
        for row in rows:
            try:
                value = float(row.get(ACTIVITY_METRICS[metric]))        # numbers arrive as text
                day = iso_day(row['time'][:10])
            except (TypeError, ValueError, SourceError):
                continue
            if math.isfinite(value) and value >= 0:
                points[day] = value
        out[metric] = ActivitySeries('ok', sorted(points.items())) if points else ActivitySeries(
            'unavailable', reason=problem or 'no-data')
    return out


def parse(payload, *, observed_at):
    if not isinstance(payload, dict) or not isinstance(payload.get('data'), list):
        raise SourceError('Coin Metrics response has no data array')
    if payload.get('next_page_url') or payload.get('next_page_token'):
        raise SourceError('Coin Metrics bounded query was truncated; narrow the explicit range')
    result = HtfSeries('Coin Metrics Community', 'PriceUSD-1d-next-midnight-v1', 'USD', metadata={
        'metric': 'PriceUSD', 'asset': 'btc', 'origin': ORIGIN,
        'fixing': '00:00 UTC on day D+1, labelled D; not venue OHLC',
        'license': 'CC BY-NC 4.0; noncommercial purpose only',
        'url': 'https://coinmetrics.io/', 'license_url': 'https://creativecommons.org/licenses/by-nc/4.0/'})
    observed = datetime.fromisoformat(utc_stamp(observed_at).replace('Z', '+00:00'))
    seen = set()
    for row in payload['data']:
        if not isinstance(row, dict) or row.get('asset') != 'btc' or not isinstance(row.get('time'), str):
            raise SourceError('Unexpected Coin Metrics asset/time')
        stamp = row['time']
        day = iso_day(stamp[:10])
        # Nanosecond zero strings are valid; any non-midnight timestamp is not.
        suffix = stamp[10:]
        if suffix not in ('T00:00:00Z', 'T00:00:00+00:00') and not (
                suffix.startswith('T00:00:00.') and suffix.endswith('Z') and set(suffix[10:-1]) == {'0'}):
            raise SourceError('Coin Metrics day is not UTC midnight')
        if day in seen or day < ORIGIN:
            raise SourceError('Duplicate or unsupported Coin Metrics day')
        seen.add(day)
        if day >= observed.date().isoformat():
            continue
        try:
            value = None if row.get('PriceUSD') is None else number(row['PriceUSD'], positive=True)
        except SourceError as exc:
            value = None
            result.issues[day] = str(exc)
        result.values[day] = value
        result.first_seen[day] = utc_stamp(observed)
    return result


def fetch(client, start, end, *, now=None):
    iso_day(start); iso_day(end)
    payload, raw = request_json(client, URL, provider='Coin Metrics', now=now, params={
        'assets': 'btc', 'metrics': 'PriceUSD', 'frequency': '1d', 'start_time': start,
        'end_time': end, 'paging_from': 'start', 'page_size': 10000})
    series = parse(payload, observed_at=datetime.fromisoformat(raw['retrieved_at'].replace('Z', '+00:00')))
    series.values = {d: v for d, v in series.values.items() if start <= d <= end}
    return series, raw
