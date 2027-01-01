"""v4 shadow readiness report (FR-8, AC-8, D3-5, V-17). Store and config only; no network."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date, timedelta
from pathlib import Path
from statistics import median

from api.analytics.attention import discovery, narratives
from api.analytics.attention.universe import load_universe_rows
from api.analytics.chart_health import chart_health_for_status
from api.data.attention import cannot_exist, defillama_dex, perp_symbols, registry, scoring_settings, source_catalog, wikipedia
from api.models.discovery import (
    DiscoveryReadinessResponse,
    ReadinessCoinTypeRow,
    ReadinessCoverageCell,
    ReadinessCoverageRow,
    ReadinessSourceColumn,
)

V4_CONFIG_PATH = discovery.V4_CONFIG_PATH

COIN_TYPE_ORDER: tuple[tuple[str, str], ...] = (
    ("defi_l1_l2_with_trends", "DeFi / L1 / L2 with Trends"),
    ("other_with_trends", "Other coins with Trends"),
    ("without_trends", "Coins without Trends"),
)

DEFI_L1_L2_NARRATIVES = frozenset({"defi", "l1", "l2", "layer1", "layer2", "layer-1", "layer-2"})


def classify_coin_type(
    symbol: str,
    *,
    has_trends: bool,
    has_defillama: bool,
    narrative_ids: set[str] | None = None,
) -> str:
    """Assign a coin to one of the three V-17 readiness cohorts."""
    if not has_trends:
        return "without_trends"
    nids = {n.lower() for n in (narrative_ids or ())}
    if has_defillama or (nids & DEFI_L1_L2_NARRATIVES):
        return "defi_l1_l2_with_trends"
    return "other_with_trends"


def compute_readiness(
    cfg: dict,
    coin_states: Mapping[str, Mapping[str, str]],
    *,
    coin_types: Mapping[str, str] | None = None,
    as_of: str = "",
    window: int = 30,
) -> DiscoveryReadinessResponse:
    """Pure readiness calculation over v4 config and per-coin source states (`"ok"` counts toward coverable weight)."""
    weights = {src: float(w) for src, w in (cfg.get("source_weights") or {}).items() if w > 0}
    floor = float(cfg.get("min_covered_weight", 30.0))
    wver = int(cfg.get("weights_version", 4))

    buckets: dict[str, list[float]] = {k: [] for k, _ in COIN_TYPE_ORDER}
    all_coverable: list[float] = []

    for sym, states in coin_states.items():
        cov = sum(w for src, w in weights.items() if states.get(src) == "ok")
        all_coverable.append(cov)
        ctype = (coin_types or {}).get(sym)
        if ctype not in buckets:
            ctype = classify_coin_type(
                sym,
                has_trends=(states.get("trends") == "ok"),
                has_defillama=(states.get("defillama") == "ok"),
            )
        buckets[ctype].append(cov)

    rows: list[ReadinessCoinTypeRow] = []
    for ctype, label in COIN_TYPE_ORDER:
        vals = buckets[ctype]
        n = len(vals)
        reaching = sum(1 for v in vals if v >= floor)
        rows.append(
            ReadinessCoinTypeRow(
                coin_type=ctype,  # type: ignore[arg-type]
                label=label,
                coin_count=n,
                max_coverable_weight=round(max(vals), 4) if vals else 0.0,
                median_coverable_weight=round(float(median(vals)), 4) if vals else None,
                min_coverable_weight=round(min(vals), 4) if vals else None,
                coins_reaching_floor=reaching,
                share_reaching_floor=round(reaching / n, 6) if n else None,
            )
        )

    total = len(all_coverable)
    total_reaching = sum(1 for v in all_coverable if v >= floor)
    status = "ok" if total > 0 else "no-data"
    reason = "" if total > 0 else "no-eligible-coins"
    return DiscoveryReadinessResponse(
        as_of=as_of,
        window=window,  # type: ignore[arg-type]
        weights_version=wver,
        min_covered_weight=floor,
        status=status,
        reason=reason,
        total_coins=total,
        coins_reaching_floor=total_reaching,
        share_reaching_floor=round(total_reaching / total, 6) if total else None,
        by_coin_type=rows,
        chart_health=chart_health_for_status(
            status,
            source="attention_discovery_readiness",
            as_of=as_of or None,
            reason=reason or None,
            dataset_id="attention_discovery",
        ),
    )


def build_readiness(
    today: date,
    *,
    window: int = 30,
    config_path: Path | None = None,
    universe_path: Path | None = None,
    probe_path: Path | None = None,
) -> DiscoveryReadinessResponse:
    """Build the v4 shadow readiness report from stored series only (no network)."""
    cfg = discovery.load_config(config_path or V4_CONFIG_PATH)
    end = today - timedelta(days=1)
    as_of = end.isoformat()
    urows, reason = load_universe_rows(universe_path)
    if not urows:
        return DiscoveryReadinessResponse(
            as_of=as_of,
            window=window,  # type: ignore[arg-type]
            weights_version=int(cfg.get("weights_version", 4)),
            min_covered_weight=float(cfg.get("min_covered_weight", 30.0)),
            status="no-data",
            reason=reason or "no-universe-snapshot",
            by_coin_type=[
                ReadinessCoinTypeRow(
                    coin_type=k,  # type: ignore[arg-type]
                    label=lbl,
                    coin_count=0,
                    max_coverable_weight=0.0,
                    coins_reaching_floor=0,
                )
                for k, lbl in COIN_TYPE_ORDER
            ],
            chart_health=chart_health_for_status(
                "no-data",
                source="attention_discovery_readiness",
                as_of=as_of,
                reason=reason or "no-universe-snapshot",
                dataset_id="attention_discovery",
            ),
        )

    u = discovery.eligibility(cfg, urows, today=today)
    eligible = u.eligible
    doc = narratives.load_narratives()
    nm = narratives.memberships(eligible, discovery.min_narrative_coins(cfg), doc, auto=True)
    sym_narratives: dict[str, set[str]] = {}
    for nid, syms in nm.visible.items():
        for s in syms:
            sym_narratives.setdefault(s, set()).add(nid)

    day_settings = discovery.settings_for_day(cfg, end)
    recent, max_lag = int(cfg["recent_days"]), int(cfg["max_source_lag_days"])
    impls = discovery.source_impls(cfg)
    weighted = [src for src, w in cfg["source_weights"].items() if w > 0]

    coin_states: dict[str, dict[str, str]] = {}
    coin_types: dict[str, str] = {}
    cells: dict[str, list[ReadinessCoverageCell]] = {}
    for sym in eligible:
        states: dict[str, str] = {}
        row: list[ReadinessCoverageCell] = []
        for src in weighted:
            s_cfg = day_settings[src]
            if s_cfg.end_date is not None and end > s_cfg.end_date:
                states[src] = "ended"
                row.append(ReadinessCoverageCell(source=src, state="ended"))
                continue
            min_days = scoring_settings.gate_points(s_cfg.history_gate, window)
            if src == discovery.SLOT:
                stores = (*discovery.EXCHANGE_SERIES.values(), discovery.FALLBACK_SERIES)
            else:
                stores = impls[src]
            k = s_cfg.smoothing_k if src != discovery.SLOT else 0.0
            cell = _coverage_cell(src, sym, stores, today, probe_path, min_days,
                                  usable=lambda name, sr, k=k: discovery._series_source(
                                      src, {(name, sym): sr}, name, sym, end, recent, window, max_lag, k=k),
                                  max_lag=max_lag, too_few=lambda name, s, points, src=src, settings=s_cfg: discovery.below_floor(
                                      src, sym, name, s, end, settings, discovery._breadth_for_day, points))
            states[src] = "ok" if cell.state == "ok" else "unavailable"
            row.append(cell)
        coin_states[sym] = states
        cells[sym] = row
        coin_types[sym] = classify_coin_type(
            sym,
            has_trends=(states.get("trends") == "ok"),
            has_defillama=(states.get("defillama") == "ok"),
            narrative_ids=sym_narratives.get(sym),
        )

    resp = compute_readiness(cfg, coin_states, coin_types=coin_types, as_of=as_of, window=window)
    weights = {src: float(cfg["source_weights"][src]) for src in weighted}
    resp.coverage_sources = [ReadinessSourceColumn(source=src, weight=weights[src]) for src in weighted]
    resp.coverage = sorted(
        (ReadinessCoverageRow(symbol=sym, covered_weight=round(sum(weights[c.source] for c in row
                                                                    if c.state == "ok"), 4),
                              measured_weight=round(sum(weights[c.source] for c in row if c.days), 4), cells=row)
         for sym, row in cells.items()),
        key=lambda r: (r.covered_weight, r.symbol),
    )
    return resp


_TOO_FEW = {"voices": "few-voices", "daily_count": "few-trades"}


# Source: the store that stands in its place, the coins it stands for, and what the page calls it. Never in the score.
NEAR = {"dex_activity": ("dex_volume_ctx", defillama_dex.CHAINS, "chain-traffic"),
        "wikipedia": (wikipedia.COMPANY_STORE, wikipedia.COMPANY_PAGES, "company-page")}


def _near_the_coin(src: str, sym: str, today: date, max_lag: int) -> ReadinessCoverageCell | None:
    """What we can measure near the coin when nothing measures the coin itself, as long as it is still coming in."""
    store_name, coins, reason = NEAR.get(src, ("", (), ""))
    points = registry.read_series(store_name, sym, today, min_days=1).points if sym in coins else []
    if not points or (today - points[-1][0]).days - 1 > max_lag:
        return None
    return ReadinessCoverageCell(source=src, state="measured", days=len(points), last_day=points[-1][0].isoformat(), reason=reason)


def _coverage_cell(src: str, sym: str, stores, today: date, probe_path: Path | None,
                   min_days: int, usable=None, too_few=None, max_lag: int = 3) -> ReadinessCoverageCell:
    """The state of the store the page would use, else behind, else filling (most days), else what is
    shown in its place, else does-not-exist, else waiting.

    29-12-26: `usable(store, series)` is the page's own test (newest day within max_source_lag_days, every recent day there,
    a base above 0). A store with enough history that fails it is `behind`: the page leaves it out, so the coverage
    table no longer counts it (it did for APT, STX and FIL fees).
    31-12-26: `usable` gives the change itself, and `too_few(store, change, points)` is the page's breadth floor: such a source is `measured`, shown
    and not counted. The page takes the first store that gives a change, so this does too."""
    best: ReadinessCoverageCell | None = None
    behind: ReadinessCoverageCell | None = None
    for st_name in stores:
        sr = registry.read_series(st_name, sym, today, probe_path, min_days=min_days)
        if sr.state == "ok":
            change = usable(st_name, sr) if usable is not None else True
            if change:
                if too_few is not None and too_few(st_name, change, sr.points):
                    return ReadinessCoverageCell(source=src, state="measured", days=len(sr.points), reason=_TOO_FEW.get(source_catalog.by_id(src).breadth_kind, "too-small"))
                return ReadinessCoverageCell(source=src, state="ok", days=len(sr.points))
            if behind is None:
                last = max(d for d, _ in sr.points).isoformat() if sr.points else None
                behind = ReadinessCoverageCell(source=src, state="behind", days=len(sr.points), last_day=last)
            continue
        if sr.points and (best is None or len(sr.points) > best.days):
            cf = sr.counts_from.isoformat() if sr.counts_from else None
            best = ReadinessCoverageCell(source=src, state="filling", days=len(sr.points), counts_from=cf)
    if behind is not None:
        return behind
    if best is not None:
        return best
    near = _near_the_coin(src, sym, today, max_lag)
    if near is not None:
        return near
    found = cannot_exist.finding(src, sym, today)
    if found is not None:
        return ReadinessCoverageCell(source=src, state="does-not-exist", reason=found.reason, checked=found.checked.isoformat())
    if src == "perp_oi" and perp_symbols.not_applicable(sym, today) is True:
        return ReadinessCoverageCell(source=src, state="does-not-exist", reason="no-market")
    return ReadinessCoverageCell(source=src, state="waiting")
