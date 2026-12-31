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
| D2 | §5.4 says Bitview STH series are *"added to the same adapter (`htf_evidence`), no data set of its own; fetched beside the evidence of Bitcoin Context"*. | Verified in `api/data/bitview_adapter.py:10-16,89-97`: `METRICS` holds 10 core metrics and `fetch()` raises `SourceError` (failing all of `htf_evidence`) if **any** metric fails or returns 404; adding them to `fetch()` would also alter `htf_store`'s manifest, receipts, and generation digest. | Add `STH_METRICS` (`sth_realized_price`, `sth_sopr_24h`) and `fetch_optional(...)` in `bitview_adapter.py`, writing to its own sidecar file apart from `htf_store`'s core manifest and receipts, after core `htf_evidence` finishes. A 404 records status `"retired"` (never `"empty"`) for that series alone; `/bitcoin-context`, `htf_store` manifest, and digest stay byte-identical with or without the extra series (F6). |
| D3 | §5.2 row 6 asks for Farside `issuers_reported_count` and `is_provisional`. | Verified in `api/data/etf_flows_adapter.py:48`: `COLUMNS = ["date", "net_flow_usd_m"]`. Existing `btc_spot.parquet` (~744 days) has no issuer columns, and funds launched/closed at different dates so comparing against `total_fund_columns` would falsely mark every pre-launch day provisional forever. | Extend `etf_flows_adapter.py` to emit `issuers_reported_count: int` and `is_provisional: bool`: a fund counts from its first reported day; it stops counting only after it has had no figure on five table days in a row (it then stopped after its last reported day). A day is provisional when a fund that counts has no figure on it and the day is one of the five newest table days. All-`-` US-holiday rows stay dropped as today (never `0`). Legacy 2-column rows keep `None`/`NaN` (not `"complete"`) until refreshed (F3, F7, R2-1). |
| D4 | §5.2 row 2b & §7.2 say Kraken history reads single files out of the 9.5 GB archive by byte range, then daily API via Pair Trading's client; `kraken-spot` approved 20-11-26. | Verified on 30-12-26 (`step-F-spec-review-r6` F4): `Accept-Ranges: bytes` is supported; `part00`–`part04` share one central directory in the last part and end on **2026-06-30** (the Q3 file is a separate 576 MB archive), while Kraken's public OHLC API (`fx_kraken.py`) returns 720 daily bars (covering 2026-07-01 onward, with the last bar unfinished). `sources.json:1352` approves `kraken-spot` for `"conversion"`. | `kraken_history_adapter.py` reads `XBTUSD_1440.csv`, `ETHXBT_1440.csv`, `SOLUSD_1440.csv` up to **2026-06-30** via ZIP central directory (last part) + HTTP `Range` requests across part boundaries (handling entries spanning two parts), verifies CRC-32 + stores SHA-256, and reads daily bars from **2026-07-01** onward via `fx_kraken.py`'s gated client (seam checked on 90 shared days before 2026-06-30: 0.0 price diff, volume compared to API decimal precision). Update `sources.json` note to record daily research history as a new use under EEA Terms 16-12-2026 §11 (F4, F5, F7). |
| D5 | §5.4 says US Treasury bills *"uses the adapter that Step R plans for the Treasury"*. | **No Treasury adapter exists on `main` (`8affaff4`)** (Step R phase R2 has not been built yet). | F-1 creates `api/data/treasury_bills_adapter.py` as the single US Treasury Fiscal Data adapter (`api.fiscaldata.treasury.gov`), structured cleanly so Step R R2 can reuse its client/session without a second adapter. |
| D6 | TS §4 Step 5 r15 requires `trading_allowed: bool` on every catalog series and direction source. | Verified in `api/models/catalog.py:16-35`: `SeriesMeta` has no `trading_allowed` field. In `direction_sources.py` (`_observation`) and `direction_listed.py` (`described`), `token` is the `digest` of the whole source dict — adding a key inside that dict would change every token and reset the owner's confirmed readings (`direction.py:66-67`). | PR 1 adds one shared function `trading_allowed(id)` in a dedicated module (`api/analytics/trading_policy.py`) importable by catalog and Steps 6/7/8A/9. `SeriesMeta` exposes `trading_allowed: bool`; direction API responses attach it at serialization time **outside** the digested source dict so every source token stays byte-identical (F2). |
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
| **US Treasury Fiscal Data** (`api.fiscaldata.treasury.gov`) | `https://fiscaldata.treasury.gov/api-documentation/` (30-12-26) | US Government public domain data; no key required; free for automated access. No vintage history on past dates. | `true` (stored in one class `immutable_snapshot`: historical backfill rows get `quality_flag="backfill"` and `knowledge_ts_utc = arrival time`, so `as_of` before first download returns empty and only live-captured history is testable; page shows all rows via `latest`, F1) | Keeps stored history; marks `unavailable` on 5xx/timeout. |
| **Bitview** (`bitview.space`) | `https://bitview.space/` & CC BY 4.0 (23-12-2026) | CC BY 4.0, automatic API use allowed, no key. **Provider revises historical values of all series.** | `false` (`mutable_warning`: *"changes its history, for the eye only"*; refused by causal backtests & card confirmation) | 404 on a metric marks that series `"retired"` (never `"empty"`), leaving core `htf_evidence` intact. |
| **Farside Investors** (`farside.co.uk`) | `https://farside.co.uk/bitcoin-etf-flow-all-data/` (RFC-003, 24-09-26) | All rights reserved, personal use only (`redistributable=False`), plain GET only, zero bot-bypass. | `false` (display/context only) | Challenge/403/503 returns `unavailable`, keeps cached parquet. |
| **CoinMetrics** (existing, unchanged) | CC BY-NC 4.0 (30-12-26) | Non-commercial only (judged by purpose, so display/context only — never in a trading rule). | `false` (enforced by catalog & direction metadata; Steps 6/7/8A/9 refuse) | Existing behaviour unchanged. |

---

## 4. Verified External Facts (30-12-26) — No Gemini Prompts Needed (F4)

All four F-0 data spikes (S1–S4) were already verified on 30-12-26 against primary sources and live checks (`step-F-spec-review-r6`, `gemini_step-F-sources_30-12-26.md`), so **PR 3 and PR 4 do not wait for Gemini**:

- **Kraken archive & API (checked 30-12-26):** `Accept-Ranges: bytes` is supported on the 5-part archive (`part00`–`part04`, one central directory in the last part, ending **2026-06-30**); extracting `XBTUSD_1440.csv` (4,731 days, 12 zero-trade days in 2013–2014, 0 missing since 2015), `ETHXBT_1440.csv`, and `SOLUSD_1440.csv` takes ~5 MB. `fx_kraken.py` already documents Kraken's 720-bar daily OHLC API (last bar unfinished), which covers **2026-07-01** onward. The 90-day overlap seam is verified by a PR 4 test.
- **US Treasury Fiscal Data (S4, checked 30-12-26):** `dts/public_debt_transactions` (`security_market=Marketable`, `security_type=Bills`), daily from `2005-10-03`, `Issues(Regular Series) + Issues(Cash Management Series) - Redemptions` in millions USD, small negative `Issues` corrections (`-13` on `2026-12-28`), published 16:00 `America/New_York` next business day, no old vintages. Page size limit / rate limit is checked in one quick lookup when building PR 3.
- **Bitview STH (S3, checked 30-12-26):** `sth_realized_price` and `sth_sopr_24h` daily since August 2010 (`day1`), revised historically; exact `type` string and retired-metric 404 body (`sth_sopr`) verified in one quick lookup when building PR 2.

---

## 5. PR Split (4 Small PRs)

No `web/` file is touched in any PR. Every PR passes `pytest -n 2` on all touched and guard suites, keeps all new datasets OFF by default, and makes zero live provider calls in tests.

### PR 1 — No Double Data Guard, `trading_allowed` Mark, and Farside Issuer/Provisional Fields *(3 separate commits so a finding in one never holds up the others, F7)*
- **Scope:**
  1. **Commit 1:** Add `api/tests/tooling_guards/test_no_double_data_guard.py` (§5.4): closed mapping of every `dataset_id` in `dataset_registry.py` to `(question, reason_if_second)`. Fails red if any registered dataset is missing from the table, or if two datasets share a `question` without an explicit non-empty reason.
  2. **Commit 2:** Add `api/analytics/trading_policy.py` exporting `trading_allowed(identifier: str) -> bool` (shared by catalog and Steps 6/7/8A/9, F2). Expose `trading_allowed: bool` on `SeriesMeta` (`api/models/catalog.py`, `api/analytics/catalog/sources.py`) and attach it at API response serialization time for direction sources — **never inside** the digested source dict of `direction_sources._observation` or `direction_listed.described` so all existing source tokens stay byte-identical.
  3. **Commit 3:** Extend `api/data/etf_flows_adapter.py`: parse `issuers_reported_count` (count of non-`-` fund cells on each row) and `is_provisional`: a fund counts from its first reported day; it stops counting only after it has had no figure on five table days in a row (it then stopped after its last reported day); a day is provisional when a fund that counts has no figure on it and the day is one of the five newest table days (F3, R2-1). Keep `-` as "not reported" (never `0`) and keep all-`-` US-holiday rows dropped as today (F7); legacy 2-column rows keep `None`/`NaN` (not `"complete"`) until the page is read again.
- **New files:** `api/analytics/trading_policy.py`, `api/tests/tooling_guards/test_no_double_data_guard.py`, `api/tests/data/test_etf_flows_provisional.py`.
- **Shared files touched:** `api/models/catalog.py`, `api/analytics/catalog/sources.py`, `api/data/etf_flows_adapter.py`, `api/tests/analytics/catalog/test_series_list.py`.

### PR 2 — Bitview Short-Term Holders (`sth_realized_price`, `sth_sopr_24h`) & Causal MVRV Z
- **Scope:**
  1. Extend `api/data/bitview_adapter.py` (no new dataset, per §5.4): add `STH_METRICS` (`sth_realized_price`, `sth_sopr_24h`) and `fetch_optional(...)` called **after and apart from** core `htf_evidence`.
  2. Retired metric handling: HTTP 404 (or explicit retired payload) records status `"retired"` (never `"empty"` and never `0`), marking only that series unavailable while core `htf_evidence` succeeds normally.
  3. Store STH metrics in **their own sidecar file** apart from `htf_store`'s core manifest, receipts, and generation digest (F6) so `/bitcoin-context` and `htf_store`'s digest stay byte-identical with or without them. Expose in Step 2 catalog as `mutable_warning`, `trading_allowed=False`, badge *"changes its history, for the eye only"*.
  4. Expose causal `mvrv_z` in catalog (`(mvrv * realized_cap - realized_cap) / expanding_std(mvrv * realized_cap)` using data strictly `<= t`, never full-history std; `mutable_warning`, `trading_allowed=False`).
- **New files:** `api/tests/data/test_bitview_sth.py`.
- **Shared files touched:** `api/data/bitview_adapter.py`, `api/analytics/catalog/sources.py`.

### PR 3 — US Treasury Bills Net Issuance (`lake_treasury_bills`)
- **Scope:**
  1. Create `api/data/treasury_bills_adapter.py`: fetches `v1/accounting/dts/public_debt_transactions` (`security_market=Marketable`, `security_type=Bills`), computes daily net issuance = `Issues(Regular Series) + Issues(Cash Management Series) - Redemptions` (USD millions, from `2005-10-03`), accepts small negative `Issues` corrections, rejects missing/corrupt fields (never substituting `0`).
  2. Publication clock: 16:00 `America/New_York` on the next business day (DST-aware via `zoneinfo.ZoneInfo("America/New_York")`); never marks a day known before its publication instant.
  3. **Single vintage class `immutable_snapshot` (F1):** `catalog_store.py` forbids changing a series' class and has no observation table for `mutable_warning`. All rows of `macro:ust:bills_net_issuance:1d:usd_m` are stored in `immutable_snapshot`: historical backfill rows carry `quality_flag="backfill"` with `knowledge_ts_utc = arrival time` (so `as_of` before first download returns zero rows, preventing causal backtests from using unverified history, while `latest` shows the full history on the page); live daily captures carry `quality_flag="ok"` and their real arrival `knowledge_ts_utc`.
  4. Register `lake_treasury_bills` in `api/data/dataset_registry.py` (off by default), wire through Step R1 `audit.py`, `lake_ingest.guarded`, `catalog_store.py`, and add to `test_no_double_data_guard.py` + `test_audit_coverage_guard.py`.
  5. Expose in Step 2 catalog (`macro:ust:bills_net_issuance:1d:usd_m`) plus causal 4-week and 13-week rolling sums via catalog transforms.
- **New files:** `api/data/treasury_bills_adapter.py`, `api/tests/data/test_treasury_bills_adapter.py`.
- **Shared files touched:** `api/data/dataset_registry.py`, `api/data/supervisor_adapters.py`, `api/analytics/catalog/sources.py`, `api/tests/tooling_guards/test_no_double_data_guard.py`, `api/tests/tooling_guards/test_audit_coverage_guard.py`.

### PR 4 — Kraken Long Daily Price History (`lake_kraken_history`)
- **Scope:**
  1. Create `api/data/kraken_history_adapter.py`:
     - Archive reader (F5): reads the shared ZIP central directory from the **last part** (`part04`), locates `XBTUSD_1440.csv`, `ETHXBT_1440.csv`, and `SOLUSD_1440.csv` (covering up to **2026-06-30**), maps each entry's global byte offset across `part00`–`part04` (handling entries that begin in one part and end in the next), fetches only those byte ranges via HTTP `Range` (hard 25 MB cap), verifies ZIP CRC-32 per entry, and records SHA-256 of each extracted CSV in run metadata.
     - Daily incremental tail (F5): reads trailing closed UTC daily bars from **2026-07-01** onward through Pair Trading's existing `fx_kraken.py` / `kraken-spot` gated client (`api.kraken.com`, 720-day OHLC window, drops the unfinished current UTC day).
     - Strict single-source series: `ohlcv:kraken-spot-history:{BTCUSD,ETHBTC,SOLUSD}:1d:{open,high,low,close,volume}` (`raw_exchange`, `trading_allowed=True`, never mixed with Binance/CoinMetrics).
     - Overlap seam verification helper (F7): compares 90 shared days before `2026-06-30` between archive CSV and API response — exact `0.0` diff on OHLC prices, and volume compared to the API's decimal precision; raises `SeamMismatchError` on discrepancy.
  2. Update `api/data/pair_trading/sources.json` (`kraken-spot`) note to record daily research history as a new use alongside conversion under EEA Terms 16-12-2026 §11 + help page 02-11-2026 (F7).
  3. Register `lake_kraken_history` in `api/data/dataset_registry.py` (off by default), wire through Step R1 `audit.py`, `lake_ingest.guarded`, `catalog_store.py`, and add to `test_no_double_data_guard.py` + `test_audit_coverage_guard.py`.
  4. Update `process/context/current-state.md` and `process/MASTER-PLAN.md` (P18) within D-12 size caps.
- **New files:** `api/data/kraken_history_adapter.py`, `api/tests/data/test_kraken_history_adapter.py`.
- **Shared files touched:** `api/data/dataset_registry.py`, `api/data/supervisor_adapters.py`, `api/data/pair_trading/sources.json`, `api/analytics/catalog/sources.py`, `api/tests/tooling_guards/test_no_double_data_guard.py`, `api/tests/tooling_guards/test_audit_coverage_guard.py`, `process/context/current-state.md`, `process/MASTER-PLAN.md`.

---

## 6. Complete Proof List (Test + Planted Mistake per Rule)

| Rule / Gate | PR | Test file & what it proves | Planted mistake that must fail red |
|---|---|---|---|
| **§5.4 No Double Data guard** | PR 1 | `api/tests/tooling_guards/test_no_double_data_guard.py`: every `DatasetSpec` in `REGISTRY` has a documented question and reason for any second dataset. | Register a dummy dataset without an entry, or add a second dataset for an existing question with empty reason → guard fails red. |
| **TS §4 Step 5 `trading_allowed` & token invariance (F2)** | PR 1 | `api/tests/analytics/catalog/test_series_list.py` + direction token test: CoinMetrics, Bitview, and Farside carry `trading_allowed=False`; raw exchange & bitemporal FRED carry `trading_allowed=True`; tokens of all 22 price sources and every listed source equal recorded tokens from `main`. | Flip CoinMetrics `trading_allowed` to `True`, or place `trading_allowed` inside the digested source dict → fails red. |
| **§5.2 row 6 Farside provisional & issuers (F3, F7, R2-1)** | PR 1 | `api/tests/data/test_etf_flows_provisional.py`: a fund counts from its first reported day and stops counting only after five table days in a row with no figure (it then stopped after its last reported day); a day is provisional when a fund that counts has no figure on it and the day is one of the five newest table days. Tests: fund launching mid-history and fund closing mid-history do not mark earlier/later days provisional; newest day with 7 of 11 is provisional (`issuers_reported_count=7`, `is_provisional=True`); the same day is complete once the four figures come in; a fund silent for five days no longer makes any day provisional; all-`-` US-holiday row dropped (never `0`); legacy 2-col parquet keeps `None`/`NaN` (not `"complete"`). | Count each fund only "until its last reported day", compare against total column count, or treat `-` as `0` → fails red. |
| **§5.2 row 5 & §5.4 Bitview STH + retired + isolation (F6)** | PR 2 | `api/tests/data/test_bitview_sth.py`: `sth_realized_price` and `sth_sopr_24h` parse and expose as `mutable_warning` (`trading_allowed=False`); HTTP 404 on `sth_sopr` records `"retired"` (not `"empty"`); `htf_store` manifest, digest, and `/bitcoin-context` are byte-identical with and without extra metrics (also when extra call fails or times out). | Map 404 to `"empty"`, or write STH into `htf_store` manifest changing its digest → fails red. |
| **§2.3 Causal MVRV Z** | PR 2 | `api/tests/data/test_bitview_sth.py`: `mvrv_z` on day `t` equals `(mvrv*rcap - rcap) / std(mcap[:t+1])` and is unchanged when later days `> t` are multiplied by 10. | Use full-series `std(mcap)` instead of expanding `<= t` → prefix invariance test fails red. |
| **§5.2 row 7 US Treasury bills math, clock, single class (F1)** | PR 3 | `api/tests/data/test_treasury_bills_adapter.py`: `Issues(Regular) + Issues(Cash Management) - Redemptions` exact; negative `Issues` correction (`-13`) accepted; missing day stays absent (never `0`); Friday value not known before Monday 16:00 `America/New_York` (EST & EDT); single class `immutable_snapshot` with `as_of` 1 day before first download returning 0 rows and 1 minute after returning full history (`latest` returns all). | Drop `Cash Management Series`, reject negative `Issues`, or stamp backfill `knowledge_ts_utc` to publication day instead of arrival time → fails red. |
| **F-G1 Kraken multi-part Range, CRC/SHA, API seam, no mixing (F5, F7)** | PR 4 | `api/tests/data/test_kraken_history_adapter.py`: central-directory Range extractor reads an entry spanning two archive parts (rejects full-file fetch); corrupt CRC fails; SHA-256 stored; archive to 2026-06-30 + API from 2026-07-01 (unfinished UTC day dropped); 90-day seam passes at 0.0 price diff (volume to API precision) and fails on planted 1-cent mismatch; planted Binance bar mixed into series fails; 2013–2014 gaps stay empty. | Mix a Binance bar into `ohlcv:kraken-spot-history:BTCUSD:1d:close`, keep today's unfinished UTC bar, fail to cross part boundary, or zero-fill a 2013 gap → fails red. |
| **§5.1 / §5.3 Off by default & Step R1 audit** | PR 3, PR 4 | `test_audit_coverage_guard.py` + adapter tests: `lake_treasury_bills` and `lake_kraken_history` default to `enabled=False` in `system_toggles.json`, go through Step R1 `audit.py` and `catalog_store.py`, and make zero live network calls in tests (F-G13). | Remove a new dataset from `audit_coverage_guard` or enable it by default → guard fails red. |

---

## 7. Risks, Resource Impact (7.9 GB PC), and Rollback

- **Live PC safety (7.9 GB RAM):** All new datasets ship OFF by default; peak RAM per run is < 50 MB; total new disk storage is ~2.3 MB; `lake_ingest.guarded` enforces 5 GB free disk and 500 MB free RAM.
- **No accidental 9.5 GB download:** `kraken_history_adapter.py` enforces a hard download byte ceiling (e.g. 25 MB) and aborts if the host ignores `Range` headers (returning HTTP 200 instead of 206).
- **Rollback:** Turning off `lake_treasury_bills` and `lake_kraken_history` in `system_toggles.json` (or reverting any PR) leaves every existing page and endpoint byte-identical.

---

## 8. Validate Contract

- **Status:** `Gate: PENDING` (r2 finding R2-1 repaired; awaiting Claude's r3 check).
- **Entry gates before EXECUTE:**
  1. Independent plan check gives `Gate: PASS`.
  2. Owner types `ENTER EXECUTE MODE`. (No Gemini wait needed, F4.)
