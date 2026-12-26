---
name: plan:step-q-e2
description: "Implementation plan for Step Q early part E-2 (What shows something wrong today, 5 PRs): DuckDB thread-connection memory leak + undefined type annotations (API), poll/status/perp busy retries (Status), shared web/lib/format.ts for broken numbers (Numbers), /pairs, /regime, /system & Screener/Equities drawing fixes (Tables & texts), and 6 Pair Trading repairs (one commit per repair)."
date: 26-12-26
feature: ui-verification
complexity: COMPLEX
status: PLANNED
base_commit: 340e650d
spec_source: "origin/claude/quant-step1-specs:process/research/specs/step-Q-ui-craft-and-verification-spec.md"
---

# Step Q, Early Part E-2: What Shows Something Wrong Today — Implementation Plan

- **Date:** 26-12-26
- **Status:** `PLANNED` (awaiting D-53 fresh-session plan check `Gate: PASS` and owner `ENTER EXECUTE MODE`)
- **Base commit verified against:** `origin/main` `340e650d` (PR #375)
- **Builder:** Antigravity (separate worktree; never touches the live checkout `C:\Users\jamir\Documents\my_site`)
- **Spec references:** `step-Q-ui-craft-and-verification-spec.md` §(c) E-2 (L501–511), findings `F3`–`F9`, `F21`, `F34`, `F36`, defects `QD-6`, `QD-7`, `QD-8`, `QD-9`, `QD-10`, `QD-24`, `QD-29`, `QD-30`, flaw rows `GLB-08`, `HOM-02`, `SCR-02`, `SCR-06`, `EQ-01`, `EQ-04`, `REG-01`, `REG-04`, `BTC-01`, `PRS-01`, `PRP-03`, `PRP-05`, `SYS-01`, `PT-07`, `PT-12`, `PT-17`, `PT-20`, `PT-24`, `PT-26`, section (e) 3-tab and server-memory tests (L948–949, L975–978), governance `D-50` & `D-51` (already recorded in `process/context/decisions.md` by E-1 PR 1).

---

## 1. Context, Goals, and Preconditions

### Goal
Repair every defect on today's live site that shows wrong numbers, misleading status/errors, broken layouts/scrolling, or leaks server memory — in **5 scoped PRs** before Step 3 starts (because Steps 3 and 4 build on the same pages). Every repair starts with a test that fails before the fix.

### Entry Preconditions Before Any E-2 Code PR Opens
1. **E-1 PR 3 merged:** Step Q E-1 PR 3 (#376, sharded production-build Playwright CI + Q-G1 3-run proof) merges first so every E-2 PR is verified automatically by CI Playwright shards.
2. **Plan validation (`D-53`):** A fresh session that did not write this plan checks it against `step-Q-ui-craft-and-verification-spec.md` and `origin/main` and writes `Gate: PASS` in §7.
3. **Owner approval:** Explicit `ENTER EXECUTE MODE` from the owner after `Gate: PASS`.
4. **Shared-file lock discipline:** Only one open PR at a time may touch `process/context/current-state.md` or `process/MASTER-PLAN.md` (and E-2 does **not** touch `.github/workflows/ci.yml`, `api/pyproject.toml`, `api/uv.lock`, `web/components/shell/AppNav.tsx`, or `web/e2e/route-inventory.ts`). Therefore the 5 E-2 PRs open sequentially (PR 2 after PR 1 merges, etc.) unless a PR's context updates are deferred until no other PR holds `current-state.md` / `MASTER-PLAN.md`.
5. **PC API restart notice (spec L502–503):** On the owner's Windows PC, `scripts/pc-sync/sync-main.ps1` restarts `mysite-api` only when a Python package changes. Any E-2 PR that changes Python API code (**PR 1 API**, and **PR 4** for `api/analytics/regime/components.py`) MUST state explicitly in its PR description that the repair requires a one-time manual `mysite-api` restart after merge so the owner can approve that restart.

### Explicit Non-Goals and Boundaries
- **No page-frame, navigation, or layout redesign** (belongs to Q-2 and Q-3). Only the specific listed defects (`PRS-01`, `SYS-01`, `QD-8`, `PT-17`, `PT-20`, `PT-24`, etc.) are repaired.
- **No `retries > 0`** in Playwright config; no new `test.skip` calls; no new production or dev dependencies.
- **Not touched:** `api/execution/`, database schemas, data file formats, collectors/schedules, `no_verdict.py`, `AppNav.tsx`, `web/e2e/route-inventory.ts`, `BtcLegChart.tsx` (D-35), live checkout `C:\Users\jamir\Documents\my_site`.
- **Governance:** D-50 and D-51 are already recorded in `process/context/decisions.md` and active in `process/context/north-star.md` (no duplicate entries). No temporary items are planned in E-2; if any temporary shim is ever needed, it gets a row in `process/context/retirement-ledger.md` (D-50).
- **D-12 caps:** Keep `process/MASTER-PLAN.md` <= 19,000 bytes and `process/context/current-state.md` <= 8,000 bytes.

---

## 2. Grounding Against `origin/main` (`340e650d`)

Verified directly against `origin/main` on 26-12-26:

1. **PR 1 — API (`QD-29` / `F34`, `QD-24` / `F21`):**
   - `api/data/cache.py:170–182`: `_CONNECTIONS = threading.local()`; `_connect()` creates one `duckdb.connect()` per thread with `SET TimeZone='UTC'` and `SET enable_external_file_cache=false`, and reuses it indefinitely without ever closing or renewing it. Every Parquet read retains 0.5–3 KB inside DuckDB.
   - `api/data/perp/sources/hyperliquid_funding.py:54`: `client: httpx.AsyncClient` — `httpx` is not imported (works at runtime only because of `from __future__ import annotations`).
   - `api/scripts/backfill_pytrends_history.py:206`: return annotation references `"pytrends_adapter.ChainedValue"` while `pytrends_adapter` is imported inside the function body (L210), not under `if TYPE_CHECKING:`.
2. **PR 2 — Status (`QD-6` / `HOM-02` / `F4`, `QD-10` / `F3`, `QD-30` / `F36`):**
   - `web/lib/live-poll.ts:29–33, 265–302, 515–560`: both `LivePoller` and `FreshnessPoller` transition immediately to `phase: "failed"` on the very first failed/timed-out request (`failures === 1`) and back off to `intervalMs * 2^1 = 120 s`, displaying `"API server unreachable (retrying…)"` for 2 full minutes after one transient drop. Spec requires: retry once after **5 s**; show `"API server unreachable"` only after **two consecutive failures** (`failures >= 2`).
   - `web/lib/refresh-strip.ts:281–290`: `if (isRefreshing) { return { kind: "refreshing", text: "Refreshing…", ... }; }` returns early before evaluating `supervisor_stopped`, degraded/quarantine, or warning banners — hiding active warnings whenever a refresh runs (`F3` / `QD-10`). Note: turning machine words into plain-language sentences belongs to Q-2; E-2 stops `"Refreshing…"` from hiding an active warning.
   - `web/lib/api/perp.ts:14–48` & `web/components/perp/PerpWorkbench.tsx`: `requestJson()` does not retry on HTTP 503/429/busy or transient timeout; when the server is busy under concurrent tabs (`F36`), `/perp` stays empty or missing older history/models. Spec requires: automatic retry after **1 s, 2 s, and 4 s** while showing a waiting/retrying message, then a **"Retry" button** (matching Pair Trading) if all retries fail.
3. **PR 3 — Numbers (`web/lib/format.ts`, `QD-9` / `BTC-01` / `F5`, `PRP-03`, `PRP-05`, `SCR-02`, `EQ-01`, `PT-26`):**
   - `web/lib/format.ts` does not exist yet (D-51 rule 4: numbers and dates written by one shared file, in one language `en-GB` / `en-US` fixed locale — never `undefined` browser locale).
   - `web/components/bitcoin-context/BitcoinContext.tsx:13`: `value.toLocaleString(undefined, { maximumFractionDigits: digits })` uses the browser's locale (`"841,644277"` on European browsers) and prints 6–8 decimals where fixed precision is expected (`QD-9`, `BTC-01`).
   - `web/components/perp/PerpWorkbench.tsx` & `web/lib/chart-number-format.ts`: funding prints scientific notation (`"4.000e-4"`) instead of `"0.040 % per day"` (sum of that day's payments, `PRP-03`), and volatility prints `"0.4646994 annualized fraction"` instead of `"46.5 % per year"` (`PRP-05`). Note: raising the funding pane height to >= 160 px is Q-2; E-2 fixes the number formatting and units.
   - `web/components/screener/CoinPanel.tsx:33` & `web/islands/comparison-lines.svelte:148` (shared by Screener and Equities): negative tiny values round to `"-0.0%"` instead of `"0.0 %"` without a minus sign (`SCR-02`, `EQ-01`).
   - `web/components/pair-trading/pair/EvidenceColumn.tsx:74` & `web/components/pair-trading/timeline/types.ts:146`: small positive unlocks (`0 < pct < 0.01`) format via `toFixed(2)` as `"0.00% of circulating supply"` instead of `"<0.01 % of circulating supply"` (`PT-26`).
4. **PR 4 — Tables and texts (`PRS-01`, `REG-01` / `F6`, `REG-04`, `SYS-01`, `GLB-08` / `SCR-06` / `EQ-04`):**
   - `web/components/pairs/PairsTable.tsx`: table cells (`<td>`) have no horizontal padding/gap, causing adjacent numbers to run together (`"0.000330.040"`, `PRS-01`).
   - `web/components/regime/Readout.tsx:31–41` & `api/analytics/regime/components.py`: cells show bare `"no value"` beside `"coverage 100 %"` without explaining that the index uses the latest fresh value (`REG-01`, `F6`), and a note/text in `api/analytics/regime/components.py` contains raw markdown syntax (`REG-04`).
   - `web/components/system/SystemStatusView.tsx` (+ CSS): the datasets table is ~1,201 px wide inside a 1,160 px container at 1440 px viewport, cutting off the last column (`SYS-01`).
   - Screener & Equities SVG/island drawing error (`GLB-08`, `SCR-06`, `EQ-04`): negative `<rect width>` / plot dimension error logged to browser console during initial/narrow render (clamp widths to `>= 0` before rendering `<rect>` / plot containers in `web/islands/` and Screener/Equities chart components).
5. **PR 5 — Pair Trading, one commit per repair (`QD-8` / `F8`, `PT-20`, `PT-17`, `QD-7` / `PT-12` / `F7`, `PT-07`, `PT-24` / `F9`):**
   - `QD-8` (`F8`): `web/islands/pair-trading-ratio.svelte` + `web/components/pair-trading/pair/PairView.tsx` / `PairCharts.tsx` / CSS — when viewport narrows (812→375 px or 1440→1200 px), the ratio chart/container retains its old pixel width (`min-width: 0` / `ResizeObserver` / responsive SVG viewBox/width), overflowing the page horizontally until reload.
   - `PT-20`: `web/components/pair-trading/evidence/LegEvidencePanel.tsx:114–127` — `"in the Supply tab"` and `"in the Headlines tab"` links switch the active tab state without scrolling up to the tab panel (~1,800 px higher).
   - `PT-17`: `web/components/pair-trading/evidence/LegEvidencePanel.tsx:211–212` & `web/components/pair-trading/pair/PairTimetable.tsx` — compact timetable defaults to the evidence window (`today` to `+90d`), crushing the past into 3 px. Spec: default window is **45 days back and 45 days ahead** (matching `/pair-trading/timeline`), with later events counted and linked to the full Timeline.
   - `QD-7` / `PT-12` (`F7`): `web/components/pair-trading/pairs/PairsTab.tsx` — when settings (e.g. coin set size) change and a new scan is in flight, the previous response stays visible with no loading/stale indicator. Mark the old table immediately as stale/updating (`aria-busy="true"` + visible updating banner/dimming) while the new request loads.
   - `PT-07`: `web/components/pair-trading/screen/` (`ScreenColumns.tsx` / `CoinTable.tsx`) — coins without a price still have active `Long` and `Short` leg-picker buttons. Disable `Long` and `Short` for coins without a price, with an explicit reason (`title` / `aria-describedby` / inline note), while keeping Coin Drawer and Timeline links open.
   - `PT-24` (`F9`): `web/components/pair-trading/timeline/TimelineSection.tsx:750–766` & `web/app/pair-trading/pair-trading.css:667–720` — the CSS legend (`.pt-tl-key--*`) draws different shapes than `MarkDefs.tsx` (e.g. protocol release is a hexagon in the chart and a rounded square in the key; official notice is a stem+cap in the chart and a small circle in the key). Replace CSS approximations with the chart's own `MarkDefs.tsx` SVG symbols, show only kinds present in view, and explain filled/solid/dashed on one sign (keeping the frozen shapes unchanged).

---

## 3. Five-PR Delivery Plan

### PR 1 — API: DuckDB Connection Renewal (`QD-29`) & Type-Note Fixes (`QD-24`)
**Branch:** `agy/step-q-e2-pr1-api`  
**PC API restart required after merge:** **Yes** (changes `api/data/cache.py` and `api/data/perp/sources/hyperliquid_funding.py`; PR description states this explicitly).

**Changes:**
1. **DuckDB per-thread connection renewal (`QD-29` / `F34`):**
   - In `api/data/cache.py`, track per-thread read count on `_CONNECTIONS` (`_CONNECTION_MAX_READS = 200`, configurable via module constant for deterministic tests).
   - At the start of `_connect()`, when `reads >= _CONNECTION_MAX_READS`, explicitly `conn.close()` the old connection and open a fresh one via the same initialization path (`SET TimeZone='UTC'` and `SET enable_external_file_cache=false`), resetting `reads = 0`. Increment `reads` on each `_connect()` call.
   - Add guard test `api/tests/tooling_guards/test_cache_connect_guard.py` verifying that every caller of `_connect()` in `api/` materializes its result in one go (`.df()` / `.fetchall()` / `.fetchone()` / `.pl()`), never holding an open DuckDB cursor across calls.
   - Add stress & memory tests in `api/tests/data/test_cache_connection_renewal.py`:
     - Renewal after every 3rd read with 16 concurrent reader threads beside a writer atomically replacing Parquet files: 960 reads, zero errors, zero stale/wrong rows, UTC timezone preserved on the renewed connection.
     - Server-read memory stability test (60 rounds with counts at 20/40/60; growth <= 0.5 MB per step, proving F34 is fixed).
   - Run the 3-tab concurrent browser check on all views (spec L785, L948–949) and record the result in the PR description.
2. **Undefined names in type annotations (`QD-24` / `F21`):**
   - `api/data/perp/sources/hyperliquid_funding.py`: import `httpx` under `if TYPE_CHECKING:` (or top-level if already a runtime dependency).
   - `api/scripts/backfill_pytrends_history.py`: add `if TYPE_CHECKING: from api.data import pytrends_adapter` so `"pytrends_adapter.ChainedValue"` resolves cleanly.
   - Add regression test verifying `typing.get_type_hints` / Ruff `F821` reports zero undefined names on both files.
3. Update `process/context/current-state.md` and `process/MASTER-PLAN.md` (row P18).

---

### PR 2 — Status: Two-Failure Unreachable, Refresh Preserves Warnings, `/perp` Busy Retries
**Branch:** `agy/step-q-e2-pr2-status`  
**PC API restart required after merge:** No (frontend-only).

**Changes:**
1. **Two-failure threshold + 5 s retry (`QD-6` / `HOM-02` / `F4`):**
   - Update `LivePoller` and `FreshnessPoller` in `web/lib/live-poll.ts`:
     - On the **first** failed/timed-out check (`failures === 1`), keep the last good status visible (do **not** enter `"unreachable"` / `"failed"` banner state) and schedule a quick retry after **5 s** (`RETRY_FIRST_FAILURE_MS = 5_000`).
     - Only after **two consecutive failures** (`failures >= 2`) transition to `phase: "failed"` (`"API server unreachable (retrying…)"`) and apply exponential backoff (`min(intervalMs * 2^(failures - 1), MAX_WAIT_MS)`).
     - Any success resets `failures = 0` and restores normal `POLL_INTERVAL_MS`.
   - Unit tests in `web/lib/__tests__/live-poll.test.ts` + E2E test in `web/e2e/freshness-all-pages.spec.ts` proving 1 failed poll does not show `"API server unreachable"`, retries in 5 s, and 2 consecutive failures do show it.
2. **Refresh never hides an active warning (`QD-10` / `F3`):**
   - Update `web/lib/refresh-strip.ts` (and `FreshnessStrip.tsx` if needed) so that when `isRefreshing` is true **and** a higher-severity state exists (`supervisor_stopped`, `degraded`/`quarantine`, or `alerts.length > 0`), the warning stays visible alongside a compact `"Refreshing…"` indicator instead of being replaced by `"Refreshing…"`.
   - Unit tests in `web/lib/__tests__/refresh-strip.test.ts` + E2E assertion in `web/e2e/freshness-all-pages.spec.ts`.
3. **`/perp` retries on busy (`QD-30` / `F36`):**
   - Update `web/lib/api/perp.ts` and `web/components/perp/PerpWorkbench.tsx`:
     - Retry GET requests automatically on HTTP 503/429/502/504 or transient timeout/network error with delays **1 s, 2 s, and 4 s** (`[1_000, 2_000, 4_000]`), surfacing a visible status message while waiting (e.g. `"Server busy — retrying (attempt 2/4)…"`).
     - If all retries fail, render a working **"Retry"** button (matching Pair Trading's `BlockFailed` pattern) that re-runs the failed fetch(es).
   - Unit tests in `web/lib/api/__tests__/perp.test.ts` & `PerpWorkbench.test.tsx`, plus Playwright test (including 3 simultaneous `/perp` tabs) in `web/e2e/perp.spec.ts`.
4. Update `process/context/current-state.md` and `process/MASTER-PLAN.md` (row P18).

---

### PR 3 — Numbers: First `web/lib/format.ts` for Broken/Unreadable Values
**Branch:** `agy/step-q-e2-pr3-numbers`  
**PC API restart required after merge:** No (frontend-only).

**Changes:**
1. **Create `web/lib/format.ts` (D-51 rule 4):**
   - Fixed locale (`en-GB` / `en-US` with `.` decimal point, never `undefined` browser locale).
   - Helpers with explicit null/non-finite handling (never `0` or `NaN`):
     - `formatNumber(value, { maxDecimals, minDecimals })` — consistent decimal point, no browser-locale commas as decimals.
     - `formatSignedPercent(value, decimals = 1)` — normalizes `-0` / values rounding to zero (`Math.abs(rounded) === 0`) to `"0.0 %"` with **no minus sign** (`SCR-02`, `EQ-01`).
     - `formatFundingDailyPct(dailySumFraction)` — formats daily sum of funding payments as `"0.040 % per day"` (never `"4.000e-4"`, `PRP-03`).
     - `formatAnnualizedVolPct(annualizedFraction)` — formats annualized volatility fraction as `"46.5 % per year"` (never `"0.4646994 annualized fraction"`, `PRP-05`).
     - `formatUnlockPct(pctOfCirculating)` — for `0 < value < 0.01`, returns `"<0.01 %"` instead of `"0.00%"`; for `0`, `"0 %"` or `"0.00 %"` only when truly zero (`PT-26`).
   - Comprehensive unit tests in `web/lib/__tests__/format.test.ts` covering `-0.0001`, `0`, `0.004`, `0.0004`, `0.4646994`, `841.644277`, `null`, `NaN`, `Infinity`, and non-English `Intl` environments.
2. **Wire `web/lib/format.ts` into the 4 broken surfaces:**
   - `/bitcoin-context` (`web/components/bitcoin-context/BitcoinContext.tsx`): replace `toLocaleString(undefined, ...)` with `format.ts` (`QD-9`, `BTC-01`).
   - `/perp` (`web/components/perp/PerpWorkbench.tsx` + `web/lib/perp-view-model.ts` / `perp-pane.svelte`): format funding as `"% per day"` (`PRP-03`) and `rv10` volatility as `"% per year"` (`PRP-05`).
   - `/screener` and `/equities` (`web/components/screener/CoinPanel.tsx`, `web/islands/comparison-lines.svelte`, equities cards): use `formatSignedPercent` so `"-0.0%"` never renders (`SCR-02`, `EQ-01`).
   - Pair Trading unlocks (`web/components/pair-trading/pair/EvidenceColumn.tsx`, `web/components/pair-trading/timeline/types.ts`, `SupplyBlock.tsx`): use `formatUnlockPct` so real small unlocks show `"<0.01 % of circulating supply"` (`PT-26`).
3. Add/update unit + Playwright E2E assertions for each surface (`bitcoin-context`, `perp`, `screener`, `equities`, `pair-trading-supply`/`timeline`).
4. Update `process/context/current-state.md` and `process/MASTER-PLAN.md` (row P18).

---

### PR 4 — Tables and Texts: `/pairs`, `/regime`, `/system`, and Screener/Equities Drawing Error
**Branch:** `agy/step-q-e2-pr4-tables-texts`  
**PC API restart required after merge:** **Yes** (changes `api/analytics/regime/components.py` for `REG-04` text; PR description states this explicitly).

**Changes:**
1. **`/pairs` column spacing (`PRS-01`):**
   - Add explicit horizontal cell padding / column gap and `font-variant-numeric: tabular-nums` to `web/components/pairs/PairsTable.tsx` (and CSS) so adjacent numeric columns never touch (`"0.000330.040"`).
   - E2E bounding-box separation assertion in `web/e2e/pairs.spec.ts` proving adjacent cells have positive horizontal gap between rendered text rects.
2. **`/regime` "no value" explanation (`REG-01` / `F6`) & stray markdown signs (`REG-04`):**
   - In `web/components/regime/Readout.tsx`: when a component has no value on the exact readout date `date` while an earlier fresh observation exists (the value used by the composite), display the latest value with its date AND `"none for <date> yet"` (never carrying forward silently as if it were today's value).
   - In `api/analytics/regime/components.py` (and any UI string rendering it): remove raw markdown characters (`**`, `` ` ``, etc.) from user-facing text (`REG-04`).
   - Unit + E2E tests in `web/components/regime/__tests__/` and `web/e2e/regime.spec.ts` (asserting no stray markdown syntax and explicit latest-date + `"none for ... yet"` wording).
3. **`/system` table fits at 1440 px (`SYS-01`):**
   - Adjust column widths / wrapping / `table-layout` in `web/components/system/SystemStatusView.tsx` and its CSS so the full table fits inside the 1,160 px main content area at 1440 px viewport with zero horizontal clipping of the last column.
   - E2E assertion in `web/e2e/system-status.spec.ts` (or `freshness-all-pages.spec.ts`) at `1440x900` verifying `table.scrollWidth <= container.clientWidth` and the last column header/cells are fully inside the viewport.
4. **Screener & Equities console drawing error (`GLB-08`, `SCR-06`, `EQ-04`):**
   - Clamp computed SVG `<rect>` widths/heights and plot dimensions to `>= 0` in Screener/Equities chart islands (`web/islands/simple-lines.svelte`, `comparison-lines.svelte`, and any other SVG `<rect>` width expression) so narrow/initial mounts emit zero console/SVG errors.
   - Unit + E2E test (under strict `test-base.ts`, which fails on any `console.error`) verifying zero drawing errors on `/screener` and `/equities` across desktop and narrow viewports.
5. Update `process/context/current-state.md` and `process/MASTER-PLAN.md` (row P18).

---

### PR 5 — Pair Trading: Six Repairs (One Commit Per Repair)
**Branch:** `agy/step-q-e2-pr5-pair-trading`  
**PC API restart required after merge:** No (frontend-only, unless a backend helper is needed for PT-17 later-event count — verify against existing `/api/pair-trading/timeline` response first).

Strictly **6 commits**, one per repair, each starting with a failing test:
1. **Commit 1 — Pair page follows viewport resize (`QD-8` / `F8`):**
   - Fix horizontal overflow on `web/components/pair-trading/pair/PairView.tsx`, `PairCharts.tsx`, `web/islands/pair-trading-ratio.svelte`, and `web/app/pair-trading/pair-trading.css` (`min-width: 0` on grid/flex children, `ResizeObserver` / reactive width on ratio chart & inset).
   - E2E test in `web/e2e/pair-trading-pair.spec.ts`: load at 812 px → resize to 375 px AND load at 1440 px → resize to 1200 px; assert `document.documentElement.scrollWidth <= window.innerWidth` and chart width fits container without reload.
2. **Commit 2 — Evidence tab links scroll to the tab (`PT-20`):**
   - In `web/components/pair-trading/evidence/LegEvidencePanel.tsx` (and `PairView.tsx` tab container), when clicking `"in the Supply tab"` or `"in the Headlines tab"`, switch the tab AND scroll the tab bar / panel smoothly (or instantly) into view so the user is not stranded 1,800 px below.
   - E2E test in `web/e2e/pair-trading-pair.spec.ts` verifying the target tab panel's top is within the visible viewport after clicking the link.
3. **Commit 3 — Small timetable shows 45 days back and 45 days ahead (`PT-17`):**
   - In `web/components/pair-trading/evidence/LegEvidencePanel.tsx` (`Q4Slot`) and `web/components/pair-trading/pair/PairTimetable.tsx`: default the compact timetable window to **45 days before today to 45 days after today** (matching `/pair-trading/timeline`), and display a count of later events beyond `+45d` with a link to open them on the full Timeline.
   - Unit test + E2E test in `web/e2e/pair-trading-pair.spec.ts` verifying the 45-back/45-ahead default span and later-events count + link.
4. **Commit 4 — Pairs tab marks old answer while new scan loads (`QD-7` / `PT-12` / `F7`):**
   - In `web/components/pair-trading/pairs/PairsTab.tsx`: as soon as query settings (coin set, timeframe, sort, window) change and a fetch is in flight while previous `data` is still shown, mark the table with `aria-busy="true"`, a visible `"Updating for <new settings>…"` status banner, and dimmed/stale styling until the new response arrives.
   - Unit test + E2E test (with a delayed `/api/pair-trading/pairs` route) in `web/e2e/pair-trading-section.spec.ts` verifying the stale/updating sign appears immediately on click.
5. **Commit 5 — Long & Short disabled for coins without a price (`PT-07`):**
   - In `web/components/pair-trading/screen/` (`ScreenColumns.tsx` / `CoinTable.tsx`): disable the `Long` and `Short` leg buttons for any coin without a price, with an explicit accessible reason (e.g. `"No price series available"`), while leaving Coin Drawer and Timeline links enabled.
   - Unit test + E2E test in `web/e2e/pair-trading-screen.spec.ts` verifying disabled state + reason and that clicking the coin still opens its drawer.
6. **Commit 6 — Timeline key draws the Timeline's own signs (`PT-24` / `F9`):**
   - In `web/components/pair-trading/timeline/TimelineSection.tsx` (replacing `.pt-tl-key--*` CSS approximations with `MarkDefs.tsx` SVG symbols): render the exact same SVG mark shapes used on the canvas, filter the legend to kinds actually present in the current view, and explain filled (observed) / solid outline (scheduled) / dashed outline (announced) on one sign. Shapes stay frozen.
   - Unit test + E2E test in `web/e2e/pair-trading-timeline.spec.ts` verifying SVG symbol parity with `MarkDefs.tsx` and view-filtered legend items.
7. Update `process/context/current-state.md` and `process/MASTER-PLAN.md` (row P18) in the final commit (or dedicated docs commit if preferred).

---

## 4. Proof List (Every E-2 Repair and Planted Mistake)

| ID | Requirement Summary | Target PR | Test / Command That Proves It | Planted Mistake That Must Fail |
|---|---|---|---|---|
| **QD-29** (`F34`) | `_connect()` in `api/data/cache.py` closes & renews thread DuckDB connection every 200 reads with UTC + `enable_external_file_cache=false`; guard verifies all callers materialize in one go; 3-tab check passes | **PR 1** | `uv run --project api pytest api/tests/data/test_cache_connection_renewal.py api/tests/tooling_guards/test_cache_connect_guard.py` + 3-tab Playwright check | Disable renewal in `_connect()` -> renewal & memory test fails; plant a caller returning an un-materialized DuckDB relation -> guard fails |
| **QD-24** (`F21`) | Fix 2 undefined type-annotation names (`hyperliquid_funding.py:54`, `backfill_pytrends_history.py:206`) | **PR 1** | `uv run --project api pytest api/tests/tooling_guards/test_type_annotation_names.py` | Remove `httpx` or `pytrends_adapter` `TYPE_CHECKING` import -> test fails |
| **QD-6** (`HOM-02`, `F4`) | `"API server unreachable"` only after 2 consecutive failures; 1st failure retries after 5 s | **PR 2** | `pnpm --filter web test -- live-poll` + `e2e/freshness-all-pages.spec.ts` | Set threshold back to `failures >= 1` -> unit & E2E tests fail |
| **QD-10** (`F3`) | Refreshing never hides an active warning in `FreshnessStrip` | **PR 2** | `pnpm --filter web test -- refresh-strip` + `e2e/freshness-all-pages.spec.ts` | Restore early `if (isRefreshing) return` before warning check -> tests fail |
| **QD-30** (`F36`) | `/perp` retries busy/503/429 after 1, 2, 4 s with waiting text, then shows Retry button | **PR 2** | `pnpm --filter web test -- perp` + `e2e/perp.spec.ts` (incl. 3-tab test) | Remove retry loop in `web/lib/api/perp.ts` -> unit & 3-tab E2E tests fail |
| **QD-9 / BTC-01** (`F5`) | `web/lib/format.ts` fixes `/bitcoin-context` locale & precision | **PR 3** | `pnpm --filter web test -- format BitcoinContext` + `e2e/bitcoin-context.spec.ts` | Restore `toLocaleString(undefined)` -> locale-independent test fails |
| **PRP-03 / PRP-05** | Funding as `"0.040 % per day"`, volatility as `"46.5 % per year"` | **PR 3** | `pnpm --filter web test -- format PerpWorkbench` + `e2e/perp.spec.ts` | Emit `"4.000e-4"` or `"annualized fraction"` -> unit & E2E tests fail |
| **SCR-02 / EQ-01** | `"-0.0%"` becomes `"0.0 %"` without minus sign | **PR 3** | `pnpm --filter web test -- format CoinPanel` + `e2e/screener.spec.ts` | Pass `-0.0001` without `-0` normalization -> test fails |
| **PT-26** | Small positive unlock shows `"<0.01 %"` instead of `"0.00%"` | **PR 3** | `pnpm --filter web test -- format` + `e2e/pair-trading-supply.spec.ts` | Format `0.004` with raw `toFixed(2)` -> test fails |
| **PRS-01** | `/pairs` numeric columns separated by visible horizontal gap | **PR 4** | `e2e/pairs.spec.ts` (bounding-box gap check) | Remove cell horizontal padding -> bounding-box check fails |
| **REG-01 / REG-04** (`F6`) | `/regime` shows latest value + date + `"none for <date> yet"`; stray markdown signs removed | **PR 4** | `pnpm --filter web test -- Readout` + `uv run --project api pytest api/tests/analytics/regime/` + `e2e/regime.spec.ts` | Render bare `"no value"` or re-insert `**` markdown -> tests fail |
| **SYS-01** | `/system` table fits within 1440 px viewport (no cut-off last column) | **PR 4** | `e2e/system-status.spec.ts` at `1440x900` (`scrollWidth <= clientWidth`) | Force table `min-width: 1201px` -> overflow assertion fails |
| **GLB-08 / SCR-06 / EQ-04** | Zero negative-width SVG drawing console errors on Screener & Equities | **PR 4** | `e2e/screener.spec.ts` + `e2e/equities.spec.ts` under strict `test-base.ts` | Pass negative width to `<rect>` -> `test-base.ts` console-error check fails |
| **QD-8** (`F8`) | Pair page & ratio chart follow viewport resize (812→375, 1440→1200) without overflow | **PR 5** (c1) | `e2e/pair-trading-pair.spec.ts` resize check | Pin fixed pixel width on ratio chart -> `scrollWidth > innerWidth` fails |
| **PT-20** | Evidence tab links scroll the target tab into view | **PR 5** (c2) | `e2e/pair-trading-pair.spec.ts` viewport check after link click | Remove scroll-into-view on tab switch -> tab top remains off-screen, test fails |
| **PT-17** | Small timetable defaults to 45d back / 45d ahead + later-events count & link | **PR 5** (c3) | `pnpm --filter web test -- PairTimetable` + `e2e/pair-trading-pair.spec.ts` | Revert default range to `today..+90d` -> window-span test fails |
| **QD-7 / PT-12** (`F7`) | Pairs tab marks old table stale/updating immediately while new scan loads | **PR 5** (c4) | `pnpm --filter web test -- PairsTab` + delayed-route test in `e2e/pair-trading-section.spec.ts` | Remove `aria-busy` / updating banner while loading -> delayed-route test fails |
| **PT-07** | Long & Short disabled with reason for coins without price; drawer/timeline stay open | **PR 5** (c5) | `pnpm --filter web test -- ScreenColumns` + `e2e/pair-trading-screen.spec.ts` | Keep Long/Short enabled for no-price coin -> disabled assertion fails |
| **PT-24** (`F9`) | Timeline key uses `MarkDefs.tsx` SVG signs, shows only in-view kinds, explains filled/open on one sign | **PR 5** (c6) | `pnpm --filter web test -- TimelineSection` + `e2e/pair-trading-timeline.spec.ts` | Render CSS `.pt-tl-key--hexagon` div instead of `MarkDefs` SVG -> symbol-parity test fails |

---

## 5. Risks and Mitigations

1. **DuckDB renewal during concurrent reads/writes (`QD-29`):**
   - Mitigated by closing and opening only at the entry of `_connect()`, verifying via `test_cache_connect_guard.py` that no caller holds an open cursor across calls, and running the 16-thread × 960-read stress test with renewal every 3rd read.
2. **Existing tests asserting old formatting (`"-0.0%"`, `"4.000e-4"`, `"no value"`, `"0.00% of circulating supply"`):**
   - PR 3 and PR 4 update any unit/E2E snapshot tests that explicitly asserted the old buggy strings, noting each updated test in the PR description.
3. **PC API restart gap after PR 1 and PR 4 merge:**
   - `sync-main.ps1` only restarts `mysite-api` when `uv.lock` changes. Both PR 1 and PR 4 include an explicit **"PC API restart required after merge"** banner in the PR description so the owner approves the one-time restart.
4. **Shared-file collisions (`current-state.md`, `MASTER-PLAN.md`):**
   - Each PR opens only when no other open PR touches `current-state.md` or `MASTER-PLAN.md`.

---

## 6. Validate Contract (D-53)

- **Plan validator:** _(fresh session — not the builder)_
- **Gate:** `PENDING`
- **Checked against:** `origin/claude/quant-step1-specs:process/research/specs/step-Q-ui-craft-and-verification-spec.md` and `origin/main` `340e650d`

### Pre-EXECUTE Gates
- [ ] Step Q E-1 PR 3 (#376) merged (sharded production-build Playwright CI live on `main`)
- [ ] Plan validation `Gate: PASS` written here by a fresh reviewer session
- [ ] Owner explicit `ENTER EXECUTE MODE`

### Per-PR Independent Review Gates (Reviewer runs on each PR's exact head SHA per D-53 Point 3)
- **Every PR:** Full GitHub Actions CI green (`api 1/2`, `api 2/2`, `web`, `e2e-build`, `e2e 1/8–8/8`, `e2e-isolated`, CodeQL), zero new `test.skip`, `retries: 0`, `MASTER-PLAN.md` <= 19,000 bytes, `current-state.md` <= 8,000 bytes.
- **PR 1:** `uv run --project api pytest api/tests/data/test_cache_connection_renewal.py api/tests/tooling_guards/test_cache_connect_guard.py api/tests/tooling_guards/test_type_annotation_names.py` + 3-tab check recorded + PC API restart note in PR description.
- **PR 2:** `pnpm --filter web test -- live-poll refresh-strip perp` + `e2e/freshness-all-pages.spec.ts` + `e2e/perp.spec.ts`.
- **PR 3:** `pnpm --filter web test -- format BitcoinContext PerpWorkbench CoinPanel` + `e2e/bitcoin-context.spec.ts`, `e2e/perp.spec.ts`, `e2e/screener.spec.ts`, `e2e/pair-trading-supply.spec.ts`.
- **PR 4:** `pnpm --filter web test -- Readout` + `uv run --project api pytest api/tests/analytics/regime/` + `e2e/pairs.spec.ts`, `e2e/regime.spec.ts`, `e2e/system-status.spec.ts`, `e2e/screener.spec.ts`, `e2e/equities.spec.ts` + PC API restart note in PR description.
- **PR 5:** Verify 6 distinct commits (one per repair) + `e2e/pair-trading-pair.spec.ts`, `e2e/pair-trading-section.spec.ts`, `e2e/pair-trading-screen.spec.ts`, `e2e/pair-trading-timeline.spec.ts`.
