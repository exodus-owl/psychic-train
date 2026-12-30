---
name: plan:step-f-f1-data
description: "Step F slice F-1 PLAN: missing historical & macro data (Kraken long daily OHLCV, US Treasury bills net issuance, Bitview STH realized price & SOPR, Farside provisional/issuer counts, trading_allowed mark, and No Double Data guard)."
date: 31-12-26
status: DRAFT — awaiting independent plan check (Claude) and owner ENTER EXECUTE MODE
metadata:
  node_type: memory
  type: plan
---

# Step F, Slice F-1 (Missing Data) — PLAN

**Date:** 31-12-26
**Complexity:** COMPLEX (4 small PRs, 2 new `DatasetSpec` rows both off by default, 0 new Python dependencies, 0 `web/` changes)
**Base commit audited:** `origin/main` `8affaff4` (31-12-26)
**Spec baseline (`origin/claude/quant-step1-specs` `7457314b`):**
- `process/research/specs/step-F-finder-btc-war-room-spec.md` (r6b: §2.3, §5.1–§5.4, §7.1–§7.5, F-G1, F-G13)
- `process/research/specs/trading-system-amendments_28-12-26.md` (r15: §4 Step 5 `trading_allowed` mark)
- `process/context/planning/big-upgrade-map.md` ("How a step is built", "Every build PR")

**Governance:**
- **D-56** (approved 30-12-26) is recorded by slice F-2 (or whichever of F-1 and F-2 lands first if F-1 needs it; F-1 adds no `/btc-war-room` route and stays strictly inside D-39's lake & Step R1's audit rules).
- **No Double Data (owner, 30-12-26; Step F §5.4):** PR 1 adds a CI guard (`test_no_double_data_guard.py`) listing every registered dataset in `api/data/dataset_registry.py` with its question and explicit reason for any second dataset.
- **All new datasets ship turned OFF** in `system_toggles.json` (`lake_kraken_history`, `lake_treasury_bills`); merging F-1 triggers zero automatic downloads on the live PC.

---

## 1. Facts Checked on `main` (`8affaff4`) and Differences from the Spec

| # | Spec statement / assumption | Observed truth on `main` (`8affaff4`) | Plan resolution |
|---|---|---|---|
| D1 | §7.1 lists F-1 content as *"Data 2b, 3, 5, 6, 7 of 5.2"*. | **Item 3 (Bitcoin's share of covered coins) was dropped in r6** (§5.2 row 3, §5.4): CoinMetrics lacks SOL/TRX/AVAX. CoinMetrics stays unchanged, with `trading_allowed=False` added per TS §4 Step 5 r15. | F-1 builds **2b + 2c** (Kraken BTC/USD, ETH/BTC, SOL/USD), **5** (Bitview STH), **6** (Farside issuer count + provisional), **7** (US Treasury bills), plus `trading_allowed` and the §5.4 No Double Data guard. Item 3 is omitted (not built). |
| D2 | §5.4 says Bitview STH series are *"added to the same adapter (`htf_evidence`), no data set of its own; fetched beside the evidence of Bitcoin Context"*. | Verified in `api/data/bitview_adapter.py:10-16,89-97`: `METRICS` holds 10 core metrics and `fetch()` raises `SourceError` (failing all of `htf_evidence`) if **any** metric fails or returns 404. | Add `STH_METRICS = {"sth_realized_price": ..., "sth_sopr_24h": ...}` and a separate sidecar helper `fetch_optional(...)` in `bitview_adapter.py` called beside core `htf_evidence`. A 404 records status `"retired"` (never `"empty"`) for that series alone and never fails `/bitcoin-context`. |
| D3 | §5.2 row 6 asks for Farside `issuers_reported_count` and `is_provisional`. | Verified in `api/data/etf_flows_adapter.py:48`: `COLUMNS = ["date", "net_flow_usd_m"]`. The HTML parser already inspects every fund cell (`-` vs number) to drop all-`-` rows, then discards the per-fund counts. | Extend `etf_flows_adapter.py` to emit `issuers_reported_count: int` (count of non-`-` fund cells on that date row) and `is_provisional: bool` (`issuers_reported_count < total_fund_columns` for that table), keeping `read_cached()` backwards-compatible with existing 2-column `btc_spot.parquet` files. |
| D4 | §5.2 row 2b & §7.2 say Kraken history reads single files out of the 9.5 GB archive by byte range, then daily API via Pair Trading's client; `kraken-spot` approved 20-11-26. | Verified in `api/data/pair_trading/sources.json:1352-1370`: `kraken-spot` is approved (`2026-11-20`, `api.kraken.com`, `collect/retain/display: true`, `retain_raw: false`). `api/data/pair_trading/fx_kraken.py` already implements gated `api.kraken.com` OHLC fetching. | `kraken_history_adapter.py` extracts only `XBTUSD_1440.csv`, `ETHXBT_1440.csv`, `SOLUSD_1440.csv` via ZIP central directory + HTTP `Range` requests (never downloading 9.5 GB; see Gemini Prompt 1 to verify host Range support), verifies per-file CRC-32 + stores SHA-256, and uses `fx_kraken.py`'s gated `kraken-spot` client for daily bars from `2026-10-01` onward. Update `sources.json` record with EEA Terms 16-12-2026 §11 + help page 02-11-2026. |
| D5 | §5.4 says US Treasury bills *"uses the adapter that Step R plans for the Treasury"*. | **No Treasury adapter exists on `main` (`8affaff4`)** (Step R phase R2 has not been built yet). | F-1 creates `api/data/treasury_bills_adapter.py` as the single US Treasury Fiscal Data adapter (`api.fiscaldata.treasury.gov`), structured cleanly so Step R R2 can reuse its client/session without a second adapter. |
| D6 | TS §4 Step 5 r15 requires `trading_allowed: bool` on every catalog series and direction source. | Verified in `api/models/catalog.py:16-35`: `SeriesMeta` currently has **no `trading_allowed` field**. | PR 1 adds `trading_allowed: bool = True` to `SeriesMeta` (and sets `False` for CC BY-NC 4.0 CoinMetrics series and `mutable_warning` Bitview series) plus direction source metadata. |
| D7 | §5.2 row 4b (`lake_xv_binance_usdm`, daily Binance perps) is listed under §5.2. | Verified on `main` (`8affaff4`): `lake_xv_binance_usdm` is already built and registered (`dataset_registry.py:852`), switched off. | Stays untouched and off in F-1; owner switches it on separately after measuring size when F-4 or campaign X is near (O-9). |
| D8 | §7.2 says `api/data/dataset_registry.py` has 44 datasets. | Verified on `main` (`8affaff4`): exact count checked against `dataset_registry.py` (all existing datasets enumerated in `test_no_double_data_guard.py`). | Guard iterates `REGISTRY.all_specs()` dynamically so any future unregistered dataset fails CI red immediately. |

---

## 2. Download, Storage, and Resource Budget (7.9 GB PC)

| Source | Initial history download (wire) | Steady-state daily download | Stored size on disk (Parquet + metadata) | Peak RAM during run | Request rate / cadence |
|---|---|---|---|---|---|
| **Kraken archive + API** (`BTC/USD` from 2013-10-06, `ETH/BTC` from 2015-08-07, `SOL/USD` from 2021-06-17) | **~5 MB** (3 CSV entries via HTTP Range from 9.5 GB 5-part archive; *fallback if host rejects Range: owner-approved one-time manual download of only the needed part, never automatic*) | **~60 KB/day** (3 `OHLC` calls, 1 per pair, `interval=1440`, 720-day window) | **~1.5 MB** (~9,800 daily OHLCV rows × 5 fields across 3 pairs) | **< 40 MB** | 1 run/day after 00:05 UTC; paced via `kraken-spot` budget |
| **US Treasury Fiscal Data** (`dts/public_debt_transactions`, `Marketable` + `Bills`, from 2005-10-03) | **~15–25 MB** JSON (~5,300 business days × 3–5 rows/day = ~20,000 rows, paginated at `page[size]=1000` -> ~20–25 GET requests) | **~10 KB/day** (last 10 business days window, 1 GET request) | **~0.5 MB** (~5,300 daily net-issuance rows) | **< 50 MB** | 1 run/business day after 16:30 `America/New_York` (21:30/22:30 UTC) |
| **Bitview STH** (`sth_realized_price`, `sth_sopr_24h`, from Aug 2010) | **~0.4 MB** JSON (2 GET requests, ~5,970 daily points each, `limit=10000`) | **~2 KB/day** (incremental tail beside `htf_evidence`) | **~0.3 MB** (~12,000 daily rows) | **< 20 MB** | 1 run/day beside `htf_evidence`, 1 s pause per request |
| **Farside ETF flows** (existing HTML page, `issuers_reported_count` + `is_provisional`) | **0 MB extra** (same single daily HTML GET already made by `etf_flows_adapter.py`) | **0 KB extra** | **+0.02 MB** (2 extra columns on ~750 rows) | **0 MB extra** | Unchanged (≤ 1 GET/UTC day) |
| **Total F-1 footprint** | **~20–30 MB** one-time | **~72 KB/day** | **~2.3 MB** on disk | **< 50 MB** peak | All runs well within 5 GB disk & 500 MB RAM guards |

---

## 3. Source Terms & Licensing Record

Every source's terms were read at the source (30-12-26) and are recorded in adapter metadata / `sources.json`:

| Source | Terms URL & date checked | Licence / usage rule | `trading_allowed` | Withdrawal / failure behaviour |
|---|---|---|---|---|
| **Kraken** (archive + public OHLC API) | `https://www.kraken.com/legal/eea-terms` §11 (16-12-2026); `https://support.kraken.com/articles/360047124832` (02-11-2026) | Own private benefit only; no redistribution, no scraping/harvesting; only the offered downloadable file and documented API (help page explicitly permits use in code & charting apps). Permission revocable at any time. | `true` (exchange market data, private use; used by war room & research) | If revoked/403: adapter marks `unavailable` with reason, keeps stored history intact, page displays existing history with notice. |
| **US Treasury Fiscal Data** (`api.fiscaldata.treasury.gov`) | `https://fiscaldata.treasury.gov/api-documentation/` (30-12-26) | US Government public domain data; no key required; free for automated access. No vintage history on past dates. | `true` (for live `immutable_snapshot` rows with real `knowledge_ts_utc`); backfill before first live day tagged `mutable_warning` (`false` for causal backtests) | Keeps stored history; marks `unavailable` on 5xx/timeout. |
| **Bitview** (`bitview.space`) | `https://bitview.space/` & CC BY 4.0 (23-12-2026) | CC BY 4.0, automatic API use allowed, no key. **Provider revises historical values of all series.** | `false` (`mutable_warning`: *"changes its history, for the eye only"*; refused by causal backtests & card confirmation) | 404 on a metric marks that series `"retired"` (never `"empty"`), leaving core `htf_evidence` intact. |
| **Farside Investors** (`farside.co.uk`) | `https://farside.co.uk/bitcoin-etf-flow-all-data/` (RFC-003, 24-09-26) | All rights reserved, personal use only (`redistributable=False`), plain GET only, zero bot-bypass. | `false` (display/context only) | Challenge/403/503 returns `unavailable`, keeps cached parquet. |
| **CoinMetrics** (existing, unchanged) | CC BY-NC 4.0 (30-12-26) | Non-commercial only (judged by purpose, so display/context only — never in a trading rule). | `false` (enforced by catalog & direction metadata; Steps 6/7/8A/9 refuse) | Existing behaviour unchanged. |

---

## 4. Open Outside Facts — Ready Gemini Deep Research Prompts

Per `big-upgrade-map.md` ("Outside facts"), hand these two short prompts to Gemini Deep Research before PR 3 / PR 4 EXECUTE so we do not guess host HTTP Range behaviour or exact API edge cases:

### Prompt 1 — Kraken downloadable OHLCVT archive hosting & HTTP Range support + API seam

```text
Research Kraken's official downloadable OHLCVT historical CSV archive (`support.kraken.com/articles/360047124832`) and public `GET /0/public/OHLC` endpoint (`interval=1440`) as of late December 2026. Primary sources only; date every source and mark anything unverified as UNVERIFIED.

Answer three specific questions:
1. Archive hosting & HTTP Range requests: Where are the 5 split/part ZIP files currently hosted (e.g. Google Drive, Cloudflare R2, S3, Kraken CDN)? Do those direct download URLs support standard HTTP `Range` requests (`Accept-Ranges: bytes`, 206 Partial Content) without an interactive virus-scan confirmation page, so a Python script can read the ZIP central directory and extract only `XBTUSD_1440.csv`, `ETHXBT_1440.csv`, and `SOLUSD_1440.csv` (~5 MB) without downloading the full 9.5 GB?
2. Daily bar timestamp convention: In `XBTUSD_1440.csv` and `GET /0/public/OHLC?pair=XBTUSD&interval=1440`, confirm the exact timestamp column meaning (UTC day open 00:00 vs close), column order (`timestamp,open,high,low,close,volume,trades`), and whether the API returns the current unfinished UTC day as its last row.
3. Exact 90-day seam: Are there any documented differences (rounding, volume units, or zero-trade days) between the downloadable `*_1440.csv` daily bars and the `GET /0/public/OHLC?interval=1440` daily bars for the same UTC dates?
```

### Prompt 2 — US Treasury Fiscal Data `dts/public_debt_transactions` & Bitview STH schema

```text
Research two public APIs as of late December 2026 using primary documentation only; date every source and mark anything unverified as UNVERIFIED:

1. US Treasury Fiscal Data API (`https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/dts/public_debt_transactions`):
   - Exact query filter syntax (`filter=record_date:gte:...,security_market:eq:Marketable,security_type:eq:Bills`), maximum `page[size]`, rate limits (requests per minute/hour), and exact field names for `transaction_type` (`Issues` vs `Redemptions`), `security_type_desc` (`Regular Series` vs `Cash Management Series` vs any other bill sub-series since 2005), and `transaction_today_amt` (units: millions USD, whether negative numbers occur as prior-day corrections).
   - Confirm exact daily publication schedule (16:00 ET next business day) and whether the endpoint ever revises already-published `record_date` rows.
2. Bitview API (`https://bitview.space/api/series/<metric>/day1`):
   - Confirm the exact `type` field string returned by `sth_realized_price` and `sth_sopr_24h` (e.g. `Dollars`, `Float`, `Ratio`), whether both use `index: "day1"` from `2009-01-01`, and the exact HTTP status code and JSON body returned for a retired metric such as `sth_sopr`.
```

---

## 5. PR Split (4 Small PRs)

No `web/` file is touched in any PR. Every PR passes `pytest -n 2` on all touched and guard suites, keeps all new datasets OFF by default, and makes zero live provider calls in tests.

### PR 1 — No Double Data Guard, `trading_allowed` Mark, and Farside Issuer/Provisional Fields
- **Scope:**
  1. Add `api/tests/tooling_guards/test_no_double_data_guard.py` (§5.4): closed mapping of every `dataset_id` in `dataset_registry.py` to `(question, reason_if_second)`. Fails red if any registered dataset is missing from the table, or if two datasets share a `question` without an explicit non-empty reason.
  2. Add `trading_allowed: bool = True` to `SeriesMeta` (`api/models/catalog.py`) and populate it in `api/analytics/catalog/sources.py` (`False` for CoinMetrics `onchain:coinmetrics:*`, `htf_evidence` CoinMetrics/Bitview series, Farside ETF flows, and `mutable_warning` series; `True` for raw exchange & bitemporal FRED series). Propagate `trading_allowed` in direction source metadata (`api/analytics/direction_sources.py` / `direction_listed.py`).
  3. Extend `api/data/etf_flows_adapter.py`: parse `issuers_reported_count` (count of non-`-` fund cells on each row) and `is_provisional` (`issuers_reported_count < total_fund_columns`); keep `-` as "not reported" (never `0`); backfill missing columns as `None`/`NaN` when reading legacy 2-column `btc_spot.parquet`.
- **New files:** `api/tests/tooling_guards/test_no_double_data_guard.py`, `api/tests/data/test_etf_flows_provisional.py`.
- **Shared files touched:** `api/models/catalog.py`, `api/analytics/catalog/sources.py`, `api/data/etf_flows_adapter.py`, `api/tests/analytics/catalog/test_series_list.py`.

### PR 2 — Bitview Short-Term Holders (`sth_realized_price`, `sth_sopr_24h`) & Causal MVRV Z
- **Scope:**
  1. Extend `api/data/bitview_adapter.py` (no new dataset, per §5.4): add `STH_METRICS` (`sth_realized_price`, `sth_sopr_24h`) and `fetch_optional(...)` called beside core `htf_evidence`.
  2. Retired metric handling: HTTP 404 (or explicit retired payload) records status `"retired"` (never `"empty"` and never `0`), marking only that series unavailable while core `htf_evidence` succeeds normally.
  3. Store in `htf_store.py` (and mirror/expose in Step 2 catalog as `mutable_warning`, `trading_allowed=False`, badge *"changes its history, for the eye only"*).
  4. Expose causal `mvrv_z` in catalog (`(mvrv * realized_cap - realized_cap) / expanding_std(mvrv * realized_cap)` using data strictly `<= t`, never full-history std; `mutable_warning`, `trading_allowed=False`).
- **New files:** `api/tests/data/test_bitview_sth.py`.
- **Shared files touched:** `api/data/bitview_adapter.py`, `api/data/htf_store.py`, `api/analytics/catalog/sources.py`.

### PR 3 — US Treasury Bills Net Issuance (`lake_treasury_bills`)
- **Scope:**
  1. Create `api/data/treasury_bills_adapter.py`: fetches `v1/accounting/dts/public_debt_transactions` (`security_market=Marketable`, `security_type=Bills`), computes daily net issuance = `Issues(Regular Series) + Issues(Cash Management Series) - Redemptions` (USD millions, from `2005-10-03`), accepts small negative `Issues` corrections, rejects missing/corrupt fields (never substituting `0`).
  2. Publication clock: 16:00 `America/New_York` on the next business day (DST-aware via `zoneinfo.ZoneInfo("America/New_York")`); never marks a day known before its publication instant.
  3. Dual vintage class boundary: historical backfill up to first live capture day stored as `mutable_warning`; live days captured with real `knowledge_ts_utc` stored as `immutable_snapshot` (`trading_allowed=True`).
  4. Register `lake_treasury_bills` in `api/data/dataset_registry.py` (off by default), wire through Step R1 `audit.py`, `lake_ingest.guarded`, `catalog_store.py`, and add to `test_no_double_data_guard.py` + `test_audit_coverage_guard.py`.
  5. Expose in Step 2 catalog (`macro:ust:bills_net_issuance:1d:usd_m`) plus causal 4-week and 13-week rolling sums via catalog transforms.
- **New files:** `api/data/treasury_bills_adapter.py`, `api/tests/data/test_treasury_bills_adapter.py`.
- **Shared files touched:** `api/data/dataset_registry.py`, `api/data/supervisor_adapters.py`, `api/analytics/catalog/sources.py`, `api/tests/tooling_guards/test_no_double_data_guard.py`, `api/tests/tooling_guards/test_audit_coverage_guard.py`.

### PR 4 — Kraken Long Daily Price History (`lake_kraken_history`)
- **Scope:**
  1. Create `api/data/kraken_history_adapter.py`:
     - Archive reader: reads ZIP central directory + targeted HTTP `Range` slices for `XBTUSD_1440.csv`, `ETHXBT_1440.csv`, `SOLUSD_1440.csv` only (hard byte cap so it can never download 9.5 GB), verifies ZIP CRC-32 per entry, records SHA-256 of each extracted CSV in run metadata.
     - Daily incremental tail: reads trailing closed UTC daily bars from `2026-10-01` onward through Pair Trading's existing `fx_kraken.py` / `kraken-spot` gated client (`api.kraken.com`, drops the unfinished current UTC day).
     - Strict single-source series: `ohlcv:kraken-spot-history:{BTCUSD,ETHBTC,SOLUSD}:1d:{open,high,low,close,volume}` (`raw_exchange`, `trading_allowed=True`, never mixed with Binance/CoinMetrics).
     - Overlap seam verification helper: compares 90 shared days between archive CSV and API response; raises `SeamMismatchError` on discrepancy.
  2. Update `api/data/pair_trading/sources.json` (`kraken-spot`) approval note with EEA Terms 16-12-2026 §11 + help page 02-11-2026.
  3. Register `lake_kraken_history` in `api/data/dataset_registry.py` (off by default), wire through Step R1 `audit.py`, `lake_ingest.guarded`, `catalog_store.py`, and add to `test_no_double_data_guard.py` + `test_audit_coverage_guard.py`.
  4. Update `process/context/current-state.md` and `process/MASTER-PLAN.md` (P18) within D-12 size caps.
- **New files:** `api/data/kraken_history_adapter.py`, `api/tests/data/test_kraken_history_adapter.py`.
- **Shared files touched:** `api/data/dataset_registry.py`, `api/data/supervisor_adapters.py`, `api/data/pair_trading/sources.json`, `api/analytics/catalog/sources.py`, `api/tests/tooling_guards/test_no_double_data_guard.py`, `api/tests/tooling_guards/test_audit_coverage_guard.py`, `process/context/current-state.md`, `process/MASTER-PLAN.md`.

---

## 6. Complete Proof List (Test + Planted Mistake per Rule)

| Rule / Gate | PR | Test file & what it proves | Planted mistake that must fail red |
|---|---|---|---|
| **§5.4 No Double Data guard** | PR 1 | `api/tests/tooling_guards/test_no_double_data_guard.py`: every `DatasetSpec` in `REGISTRY` has a documented question and reason for any second dataset. | Register a dummy dataset without an entry, or add a second dataset for an existing question with empty reason → guard fails red. |
| **TS §4 Step 5 `trading_allowed`** | PR 1 | `api/tests/analytics/catalog/test_series_list.py`: CoinMetrics (`onchain:coinmetrics:*`), Bitview (`mutable_warning`), and Farside carry `trading_allowed=False`; raw exchange & bitemporal FRED carry `trading_allowed=True`. | Flip CoinMetrics `trading_allowed` to `True` → fails red. |
| **§5.2 row 6 Farside provisional & issuers** | PR 1 | `api/tests/data/test_etf_flows_provisional.py`: partial row (7 of 11 issuers reported, 4 `-`) yields `issuers_reported_count=7`, `is_provisional=True`; full row yields `11`, `False`; all-`-` row dropped (never `0`); legacy 2-col parquet loads cleanly. | Treat `-` as `0` (counting it as a reported issuer) → `issuers_reported_count` and `is_provisional` fail red. |
| **§5.2 row 5 & §5.4 Bitview STH + retired** | PR 2 | `api/tests/data/test_bitview_sth.py`: `sth_realized_price` and `sth_sopr_24h` parse and expose as `mutable_warning` (`trading_allowed=False`); HTTP 404 on `sth_sopr` records `"retired"` (not `"empty"`) and leaves core `htf_evidence` `ok`. | Map 404 to `"empty"` or raise out of `fetch_optional` aborting `htf_evidence` → fails red. |
| **§2.3 Causal MVRV Z** | PR 2 | `api/tests/data/test_bitview_sth.py`: `mvrv_z` on day `t` equals `(mvrv*rcap - rcap) / std(mcap[:t+1])` and is unchanged when later days `> t` are multiplied by 10. | Use full-series `std(mcap)` instead of expanding `<= t` → prefix invariance test fails red. |
| **§5.2 row 7 US Treasury bills math & clock** | PR 3 | `api/tests/data/test_treasury_bills_adapter.py`: `Issues(Regular) + Issues(Cash Management) - Redemptions` exact; negative `Issues` correction (`-13`) accepted; missing day stays absent (never `0`); Friday value not known before Monday 16:00 `America/New_York` (both EST and EDT tested); backfill tagged `mutable_warning`, live capture `immutable_snapshot`. | Drop `Cash Management Series`, reject negative `Issues`, or stamp Friday's value as known on Friday 23:59 UTC → fails red. |
| **F-G1 Kraken archive Range, CRC/SHA, API seam, no mixing** | PR 4 | `api/tests/data/test_kraken_history_adapter.py`: Range extractor reads only 3 CSVs from a multi-entry fixture ZIP (rejects full-file fetch); corrupt CRC fails; SHA-256 stored; unfinished current UTC day dropped from API; 90-day overlap seam passes at 0.0 diff and fails on planted 1-cent mismatch; planted second source mixed into one series fails (`no-mixed-sources`); missing days in 2013–2014 stay empty (never `0`). | Mix a Binance bar into `ohlcv:kraken-spot-history:BTCUSD:1d:close`, keep today's unfinished UTC bar, or zero-fill a 2013 gap → fails red. |
| **§5.1 / §5.3 Off by default & Step R1 audit** | PR 3, PR 4 | `test_audit_coverage_guard.py` + adapter tests: `lake_treasury_bills` and `lake_kraken_history` default to `enabled=False` in `system_toggles.json`, go through Step R1 `audit.py` and `catalog_store.py`, and make zero live network calls in tests (F-G13). | Remove a new dataset from `audit_coverage_guard` or enable it by default → guard fails red. |

---

## 7. Risks, Resource Impact (7.9 GB PC), and Rollback

- **Live PC safety (7.9 GB RAM):** All new datasets ship OFF by default; peak RAM per run is < 50 MB; total new disk storage is ~2.3 MB; `lake_ingest.guarded` enforces 5 GB free disk and 500 MB free RAM.
- **No accidental 9.5 GB download:** `kraken_history_adapter.py` enforces a hard download byte ceiling (e.g. 25 MB) and aborts if the host ignores `Range` headers (returning HTTP 200 instead of 206).
- **Rollback:** Turning off `lake_treasury_bills` and `lake_kraken_history` in `system_toggles.json` (or reverting any PR) leaves every existing page and endpoint byte-identical.

---

## 8. Validate Contract

- **Status:** `Gate: PENDING` (awaiting independent plan check by Claude and Gemini Deep Research answers for Prompts 1 & 2 before PR 3 / PR 4 EXECUTE).
- **Entry gates before EXECUTE:**
  1. Independent plan check gives `Gate: PASS`.
  2. Owner types `ENTER EXECUTE MODE` (PR 1 and PR 2 can start immediately after PASS + go; PR 3 and PR 4 after Gemini Prompts 1 & 2 are checked).
