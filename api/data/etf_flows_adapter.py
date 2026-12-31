"""Farside spot-BTC ETF daily net flows adapter (regime dashboard RFC-003).

Source: https://farside.co.uk/bitcoin-etf-flow-all-data/ — a server-rendered
HTML table (`<table class="etf">`), one column per fund plus `Total`, in US$m.
RFC-003 Stage 0 (`regime-dashboard-farside_FEASIBILITY_24-09-26.md`, VIABLE)
confirmed a plain `httpx` GET with a browser-like User-Agent receives the
full table; no bot-protection bypass is attempted here, ever. A challenge
page, 403 or 503 is reported as `unavailable` with a reason.

Licensing: Farside's terms reserve all rights and grant no reuse licence, so
every result carries `redistributable=False` (personal use only — replace or
license the source before any public launch).

Parsing rules (all from the Stage 0 probe):
- only the `Total` column is kept; `(123.4)` is negative; commas are
  thousands separators (daily cells too, not just the summary row);
- `-` means "no figure" and is never read as zero: a `-` Total drops the row;
- a row whose fund cells are all `-` is "not reported yet" (today's row
  shows `0.0` in Total before the close) and is dropped as well;
- non-date rows (the trailing `Total` summary, headers, `Average` etc.) and
  malformed rows are skipped, never fatal.

Contract (same as the other adapters): typed result, `status` is
`ok | unavailable | stale`, never raises. Cache-first: the live page is
requested at most once per UTC day (a failed attempt counts), and each
successful fetch is merged into `cache/etf_flows/btc_spot.parquet`
(`date, net_flow_usd_m`, overwrite-merge deduped on date — plan §12b),
written all-or-nothing through `cache._atomic_to_parquet` (KG5).
"""
from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterator, Literal

import httpx
import pandas as pd

from api.data import cache
from api.data.reliability import audit

FARSIDE_URL = "https://farside.co.uk/bitcoin-etf-flow-all-data/"
SOURCE = "Farside Investors (farside.co.uk) — personal use only"
REDISTRIBUTABLE = False
COLUMNS = ["date", "net_flow_usd_m", "issuers_reported_count", "is_provisional"]
PROVISIONAL_WINDOW_DAYS = 5
MAX_RETRIES = 3
BACKOFF_BASE_SECONDS = 2.0
TIMEOUT_SECONDS = 30.0
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-GB,en;q=0.9",
}
# Standard Cloudflare interstitial strings. The generic `cloudflare` /
# `challenge-platform` beacon appears on normal pages too, so it is not used.
CHALLENGE_MARKERS = ("just a moment", "checking your browser", "cf-error", "cf-chl-", "captcha")

Status = Literal["ok", "unavailable", "stale"]

_cached_reads_only: ContextVar[bool] = ContextVar("etf_flows_cached_reads_only", default=False)


@contextmanager
def cached_reads_only() -> Iterator[None]:
    """Serve from cache only, without a Farside request (pages and the regime job). The supervisor's `liqtide` run
    makes the day's fetch inside its audit scope, so every audit of this feed is counted (Step R R1-L1)."""
    token = _cached_reads_only.set(True)
    try:
        yield
    finally:
        _cached_reads_only.reset(token)


@dataclass
class EtfFlowsResult:
    df: pd.DataFrame  # columns: date (tz-naive, day-normalised), net_flow_usd_m (US$m)
    status: Status
    reason: str | None = None
    redistributable: bool = REDISTRIBUTABLE
    source: str = SOURCE


# ------------------------------------------------------------------ cache


def cache_path() -> Path:
    return cache.CACHE_ROOT / "etf_flows" / "btc_spot.parquet"


def _attempt_marker_path() -> Path:
    return cache.CACHE_ROOT / "etf_flows" / ".last_attempt"


def _utc_today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _empty_frame() -> pd.DataFrame:
    return pd.DataFrame({
        "date": pd.Series(dtype="datetime64[ns]"),
        "net_flow_usd_m": pd.Series(dtype="float64"),
        "issuers_reported_count": pd.Series(dtype="Int64"),
        "is_provisional": pd.Series(dtype="boolean"),
    })


def _ensure_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize schema; legacy 2-column rows keep pd.NA (never 'complete') until refreshed."""
    out = df.copy()
    if "issuers_reported_count" not in out.columns:
        out["issuers_reported_count"] = pd.Series(pd.NA, index=out.index, dtype="Int64")
    else:
        out["issuers_reported_count"] = out["issuers_reported_count"].astype("Int64")
    if "is_provisional" not in out.columns:
        out["is_provisional"] = pd.Series(pd.NA, index=out.index, dtype="boolean")
    else:
        out["is_provisional"] = out["is_provisional"].astype("boolean")
    return out[COLUMNS]


def read_cached() -> pd.DataFrame:
    path = cache_path()
    if not path.exists():
        return _empty_frame()
    try:
        df = cache._connect().sql(
            f"SELECT * FROM read_parquet('{path.as_posix()}') ORDER BY date"
        ).df()
    except Exception:
        return _empty_frame()
    df["date"] = pd.to_datetime(df["date"]).dt.normalize()
    return _ensure_columns(df)


def merge_into_cache(fetched: pd.DataFrame) -> pd.DataFrame:
    """Overwrite-merge: union with the cached rows, newest fetch wins per date."""
    parts = [p for p in (read_cached(), _ensure_columns(fetched)) if not p.empty]
    if not parts:
        merged = _empty_frame()
    else:
        merged = pd.concat(parts, ignore_index=True)
        merged["date"] = pd.to_datetime(merged["date"]).dt.normalize()
        merged = merged.drop_duplicates(subset="date", keep="last").sort_values("date").reset_index(drop=True)
        merged = _ensure_columns(merged)
    path = cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    cache._atomic_to_parquet(merged, path)
    return merged


def _todays_attempt() -> tuple[bool, str | None]:
    """(attempted today?, failure reason or None if that attempt succeeded)."""
    try:
        text = _attempt_marker_path().read_text(encoding="utf-8").strip()
    except OSError:
        return False, None
    day, _, outcome = text.partition("|")
    if day != _utc_today():
        return False, None
    return True, (None if outcome == "ok" else (outcome or "earlier attempt failed"))


def _record_attempt(outcome: str) -> None:
    try:
        marker = _attempt_marker_path()
        marker.parent.mkdir(parents=True, exist_ok=True)
        cache._atomic_write_bytes(f"{_utc_today()}|{outcome}".encode("utf-8"), marker)
    except OSError:
        pass


# ---------------------------------------------------------------- parsing


class _EtfTableParser(HTMLParser):
    """Collects the text of every cell of every row inside `<table class="etf">`."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._depth = 0  # table nesting depth while inside the etf table
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            if self._depth:
                self._depth += 1
            elif "etf" in (dict(attrs).get("class") or "").split():
                self._depth = 1
            return
        if not self._depth:
            return
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag):
        if not self._depth:
            return
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None
        elif tag == "table":
            self._depth -= 1

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def parse_value(text: str) -> float | None:
    """`(95.1)` -> -95.1, `1,234.5` -> 1234.5, `-`/blank/garbage -> None."""
    t = (text or "").strip().replace(",", "").replace(" ", "")
    if t in ("", "-", "–", "—"):
        return None
    negative = t.startswith("(") and t.endswith(")")
    if negative:
        t = t[1:-1].strip()
    try:
        value = float(t)
    except ValueError:
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return -value if negative else value


def parse_date(text: str) -> pd.Timestamp | None:
    try:
        return pd.Timestamp(datetime.strptime((text or "").strip(), "%d %b %Y"))
    except ValueError:
        return None


def _mark_provisional(reported_matrix: list[list[bool]]) -> tuple[list[int], list[bool]]:
    """Compute `(issuers_reported_count, is_provisional)` per chronologically ordered table day.

    A fund counts from its first reported day. It stops counting only after it has had no figure on
    `PROVISIONAL_WINDOW_DAYS` (5) table days in a row; it then stopped after its last reported day.
    A day is provisional when a fund that counts has no figure on it and the day is one of the
    `PROVISIONAL_WINDOW_DAYS` (5) newest table days.
    """
    n_days = len(reported_matrix)
    n_funds = max((len(r) for r in reported_matrix), default=0)
    active_spans: list[tuple[int, int, int]] = []
    for j in range(n_funds):
        days_present = [i for i, r in enumerate(reported_matrix) if j < len(r) and r[j]]
        if not days_present:
            continue
        first_day, last_day = days_present[0], days_present[-1]
        stopped = (n_days - 1 - last_day) >= PROVISIONAL_WINDOW_DAYS
        end_day = last_day if stopped else (n_days - 1)
        active_spans.append((j, first_day, end_day))

    counts: list[int] = []
    provs: list[bool] = []
    window_start = max(0, n_days - PROVISIONAL_WINDOW_DAYS)
    for i, row_flags in enumerate(reported_matrix):
        counts.append(sum(1 for flag in row_flags if flag))
        if i < window_start:
            provs.append(False)
        else:
            missing_active = any(
                first_day <= i <= end_day and not (j < len(row_flags) and row_flags[j])
                for j, first_day, end_day in active_spans
            )
            provs.append(missing_active)
    return counts, provs


def parse_flows_html(html: str) -> pd.DataFrame:
    """Parse Farside's etf table into `date, net_flow_usd_m, issuers_reported_count, is_provisional`."""
    parser = _EtfTableParser()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:
        pass
    total_idx: int | None = None
    records: dict[pd.Timestamp, tuple[float, list[bool]]] = {}
    for row in parser.rows:
        if total_idx is None:
            if "Total" in row and row and row[0].strip().lower() == "date":
                total_idx = row.index("Total")
            continue
        if len(row) <= total_idx:
            continue  # malformed
        date = parse_date(row[0])
        if date is None:
            continue  # Total / Average / repeated header rows
        total = parse_value(row[total_idx])
        if total is None:
            continue  # `-`: no figure, never zero
        fund_cells = row[1:total_idx]
        fund_flags = [parse_value(c) is not None for c in fund_cells]
        if fund_cells and not any(fund_flags):
            continue  # not reported yet / US holiday (Total shows 0.0 before the close)
        records[date] = (total, fund_flags)
    if not records:
        return _empty_frame()
    ordered_dates = sorted(records)
    totals = [records[d][0] for d in ordered_dates]
    reported_matrix = [records[d][1] for d in ordered_dates]
    counts, provs = _mark_provisional(reported_matrix)
    return pd.DataFrame({
        "date": ordered_dates,
        "net_flow_usd_m": totals,
        "issuers_reported_count": pd.array(counts, dtype="Int64"),
        "is_provisional": pd.array(provs, dtype="boolean"),
    })


# ---------------------------------------------------------------- fetching


def _is_challenge(text: str) -> bool:
    lowered = (text or "")[:20000].lower()
    return any(marker in lowered for marker in CHALLENGE_MARKERS)


def _fetch_html(client: httpx.Client, sleep=time.sleep) -> tuple[str | None, str | None]:
    """Return (html, None) or (None, reason). Retries only transient failures."""
    reason = "unknown failure"
    for attempt in range(MAX_RETRIES):
        try:
            resp = client.get(FARSIDE_URL, headers=HEADERS, timeout=TIMEOUT_SECONDS, follow_redirects=True)
        except httpx.TimeoutException:
            reason = "request timed out"
        except httpx.HTTPError as exc:
            reason = f"network error: {type(exc).__name__}"
        except Exception as exc:  # never raise past the adapter
            return None, f"unexpected error: {type(exc).__name__}"
        else:
            if resp.status_code in (403, 503) or (resp.status_code == 200 and _is_challenge(resp.text)):
                # Bot protection: report it, never try to get around it.
                return None, f"blocked by source (HTTP {resp.status_code}, bot-protection page)"
            if resp.status_code == 200:
                return resp.text, None
            reason = f"HTTP {resp.status_code}"
            if resp.status_code != 429 and resp.status_code < 500:
                return None, reason
        if attempt < MAX_RETRIES - 1:
            sleep(BACKOFF_BASE_SECONDS * (2**attempt))
    return None, reason


def fetch_btc_spot_flows(client: httpx.Client | None = None, force: bool = False) -> EtfFlowsResult:
    """Daily US spot-BTC ETF net flows (US$m), cache-first.

    The page is requested at most once per UTC day (a failed attempt counts)
    unless `force=True`. Fresh parse -> merged into the cache -> `ok`. Any
    failure falls back to the cache as `stale`, or `unavailable` when nothing
    is cached. Never raises.
    """
    try:
        cached = read_cached()
        if _cached_reads_only.get():
            _, earlier_failure = _todays_attempt()
            if cached.empty:
                return EtfFlowsResult(cached, "unavailable", earlier_failure or "not fetched yet (the supervisor fetches it)")
            if earlier_failure:
                return EtfFlowsResult(cached, "stale", f"today's fetch failed ({earlier_failure}); showing cached data")
            return EtfFlowsResult(cached, "ok")
        if not force:
            attempted, earlier_failure = _todays_attempt()
            if attempted:
                if cached.empty:
                    return EtfFlowsResult(cached, "unavailable", earlier_failure or "nothing cached")
                if earlier_failure:
                    return EtfFlowsResult(cached, "stale", f"today's fetch failed ({earlier_failure}); showing cached data")
                return EtfFlowsResult(cached, "ok")

        own_client = client is None
        client = client or httpx.Client()
        try:
            html, reason = _fetch_html(client)
        finally:
            if own_client:
                client.close()

        if html is not None:
            fetched = parse_flows_html(html)
            if not fetched.empty:
                # Step R (R1): Write-Audit-Publish before the overwrite-merge. A refused batch is the day's attempt.
                verdict = audit.audit_batch(
                    "liqtide",
                    fetched,
                    audit.AuditContext(
                        provider="farside",
                        subsource_id="farside/btc_spot",
                        now_utc=datetime.now(timezone.utc),
                        history=cached,
                        time_column="date",
                        series_classes={"net_flow_usd_m": "flow_volume"},
                        payload_head=html[:4096],
                    ),
                )
                if verdict.verdict != "quarantine":
                    merged = merge_into_cache(verdict.accepted)
                    _record_attempt("ok")
                    return EtfFlowsResult(merged, "ok")
                reason = verdict.note
            else:
                reason = "page fetched but no flow rows parsed (layout changed?)"

        _record_attempt(reason or "unknown failure")
        if cached.empty:
            return EtfFlowsResult(pd.DataFrame(columns=COLUMNS), "unavailable", reason)
        return EtfFlowsResult(cached, "stale", f"latest fetch failed ({reason}); showing cached data")
    except Exception as exc:  # pragma: no cover - last-resort guard
        return EtfFlowsResult(pd.DataFrame(columns=COLUMNS), "unavailable", f"adapter error: {type(exc).__name__}")
