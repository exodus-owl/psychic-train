"""Our own Google Trends history, stitched from the daily pulls (29-12-26).

For a little-searched term Google answers 0 for days older than about two weeks, also for days it answered 3 to 34
for while they were recent. One pull therefore only knows its last FRESH_DAYS days. Each daily pull is kept whole in
the raw pull archive (`trends_raw`, every pull that passed the fetch checks, whatever its interest verdict) and, for
older dates, the `trends` pull archive of accepted pulls. This module chains their fresh days into one series:

- every pull is scaled to the series so far by the median ratio of the fresh days both know with a value above 0
  (at least MIN_OVERLAP_DAYS); a pull whose shared fresh days are all 0 on both sides keeps its own scale;
- a day keeps the first value it got (when it was recent); later pulls only add days;
- a pull that cannot be scaled (too few shared days) starts nothing and adds nothing;
- the result is rescaled so its highest day is 100, like a single pull.

Read-only over the archives; nothing here sends a request. Values only matter as ratios (recent mean / base mean).
"""
from __future__ import annotations

import statistics
from datetime import date, timedelta

from api.data.attention import store
from api.data.attention.types import SourceSeries

RAW_SOURCE = "trends_raw"
HISTORY_SOURCE = "trends_history"
FRESH_DAYS = 14
MIN_OVERLAP_DAYS = 3
LOOKBACK_PULLS = 120


def _pulls(symbols: list[str], today: date) -> dict[str, list[tuple[date, list[tuple[date, float]]]]]:
    """symbol -> (pull date, points), oldest first: the raw archive, else the accepted-pull archive. Each archive
    file is read once."""
    syms = {s.upper() for s in symbols}
    out: dict[str, list] = {s: [] for s in syms}
    for back in range(LOOKBACK_PULLS, 0, -1):
        day = today - timedelta(days=back - 1)
        raw, accepted = store.read_pull_archive(RAW_SOURCE, day), store.read_pull_archive("trends", day)
        for sym in syms:
            pts = raw.get(sym) or accepted.get(sym)
            if pts:
                out[sym].append((day, sorted(pts)))
    return out


def stitch(pulls: list[tuple[date, list[tuple[date, float]]]]) -> list[tuple[date, float]]:
    """The chained fresh days of `pulls` (oldest first), highest day 100. Pure."""
    series: dict[date, float] = {}
    for _, pts in pulls:
        fresh = pts[-FRESH_DAYS:]
        if not fresh:
            continue
        if series:
            shared = [(series[d], v) for d, v in fresh if d in series]
            ratios = [a / b for a, b in shared if a > 0 and b > 0]
            if len(ratios) >= MIN_OVERLAP_DAYS:
                factor = statistics.median(ratios)
            elif len(shared) >= MIN_OVERLAP_DAYS and not any(a or b for a, b in shared):
                factor = 1.0
            else:
                continue
        else:
            factor = 1.0
        for d, v in fresh:
            series.setdefault(d, v * factor)
    top = max(series.values(), default=0.0)
    if top <= 0:
        return []
    return [(d, round(100.0 * series[d] / top, 4)) for d in sorted(series)]


def rebuild(symbols: list[str], today: date) -> int:
    """Stitch every symbol and store it as the `trends_history` series (replaced whole). Returns the coins
    written. Run once a day after the Trends pulls are archived."""
    written = 0
    for sym, pulls in _pulls(symbols, today).items():
        pts = stitch(pulls)
        if pts and store.write_series(SourceSeries(HISTORY_SOURCE, sym, pts, "ok"), today=today,
                                      mode="replace-history"):
            written += 1
    return written


def fill_faded(points: list[tuple[date, float]], kept: list[tuple[date, float]],
               symbol: str) -> list[tuple[date, float]]:
    """`kept` is `points` with the zeros Google faded out removed. Days removed are filled from our own stored
    history, scaled to `kept` by the median ratio of the days both have above 0 (at least MIN_OVERLAP_DAYS);
    without such a history they stay missing."""
    if len(kept) == len(points):
        return kept
    try:
        hist = dict(store.read_points(HISTORY_SOURCE, symbol.upper()))
    except store.StoreReadError:
        return kept
    have = dict(kept)
    ratios = [have[d] / hist[d] for d in have if d in hist and have[d] > 0 and hist[d] > 0]
    if len(ratios) < MIN_OVERLAP_DAYS:
        return kept
    factor = statistics.median(ratios)
    for d, _ in points:
        if d not in have and d in hist:
            have[d] = round(min(100.0, hist[d] * factor), 4)
    return sorted(have.items())
