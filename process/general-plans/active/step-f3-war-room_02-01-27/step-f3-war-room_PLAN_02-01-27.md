---
name: plan:step-f3-war-room
description: "Step F slice F-3 PLAN: /btc-war-room monitoring page (Timeline and Cycles beside each other, Price + RSI 14 + Context panes, interactive owner drawings stored via F-2, notes drawer, Step 2 plain indicators, D-56 governance, and hard exit gates F-G3/F-G4/F-G5/F-G6/F-G13)."
date: 02-01-27
status: "Gate: PASS"
metadata:
  node_type: memory
  type: plan
---

# Step F, Slice F-3: BTC War Room — PLAN

- **Date:** 02-01-27
- **Branch:** `agy/f3-war-room-plan` (plan only; no code edits, no commit, no push)
- **Base `main` audited:** `5fb90af3` (02-01-27; includes Step 1, Step 2 + S34, Step 3 PRs 1–4 + fixes `#479`/`#483`, Step F F-1 PRs 1–4, Step F F-2 PRs 1–2 `#475`/`#476`, Step V V-0/V-0a/V-1)
- **Authoritative spec:** `process/research/specs/step-F-finder-btc-war-room-spec.md` (r6, approved 30-12-26 with D-56: §0.4 K13–K15/K17–K20, §1.2, §2.1–§2.5 plain ops, §2.8, §4.1 drawer, §5.2–§5.4, §7.1–§7.6), `process/research/specs/governance-d39-d42-draft.md` (D-56, D-51, D-40), `process/context/planning/big-upgrade-map.md` ("How a step is built", "Every build PR").
- **Page contract (D-51, Step Q):**
  - Route: `/btc-war-room` (monitoring page under D-2, permitted by D-56)
  - Question: *"What did Bitcoin look like at this point in earlier cycles?"*
  - Main surface: the synchronized chart stack (`SyncedStack`) in Timeline view, inside the first screen
  - Budget file: `web/e2e/budgets/btc-war-room.json` (targets: `300 px` at `1440×900`, `360 px` at `1024×768`, `400 px` at `375×812`; `max_layout_shift_px: 0`)
- **Governance:** **D-56** (approved 30-12-26) is not yet in `process/context/decisions.md` and still sits under *"approved, not built"* in `process/context/north-star.md`. PR 1 appends D-56 word-for-word from `governance-d39-d42-draft.md` into `decisions.md` and moves it to *"Exceptions in force"* in `north-star.md`.

---

## 1. What the Owner Sees on the Page

When you open **`/btc-war-room`**, the Bitcoin chart is right there at the top of the screen—nothing pushes it down while freshness data loads.

- **Two views, switched at the top:**
  1. **Timeline (default):** One continuous Bitcoin chart from 2015 to today on **log price scale** (press `l` or click the toggle for linear), with **Daily (`1d`) / Weekly (`1w`, Monday 00:00 UTC)** switching and an explicit *"unfinished week"* note whenever the current week is still open. The page always names which exchange it is showing (Kraken BTC/USD once turned on; never two exchanges stitched together).
     - **Pane 1 — Price:** Candles, your own drawings and labels (*"Your notes"*), existing user date markers shown read-only, and optional plain reference lines (all off by default): EMA 20, EMA 50, middle of the 20-day and 60-day price channels, and highest close of the last 22 days minus 3 × ATR22. Plain lines only—no votes, no exposure, no exit levels.
     - **Pane 2 — RSI 14:** Wilder's RSI-14 with neutral dashed guide lines at 30, 50, and 70, plus your RSI drawings (kept on their own timeframe because daily and weekly RSI are different numbers).
     - **Pane 3 — Context (one series at a time):** Pick one background series from a clean menu—MVRV (with its place among all earlier values), causal MVRV Z, Short-Term Holder realized price, Short-Term Holder SOPR 24h, DefiLlama stablecoin supply, Farside spot-BTC ETF flows (5-day and 14-day sums, with a provisional badge when the newest days have missing issuers), FRED net liquidity, broad dollar (`DTWEXBGS`), `BAA10Y`, VIX / 3-month VIX, US Treasury bills net issuance (4-week and 13-week sums), option skew/volatility, or open interest in coins—with links to `/bitcoin-context` and `/regime`. Every Bitview series shows **"changes its history, for the eye only"**. Any series whose job is switched off or not yet wired shows a plain reason instead of empty zeros.
  2. **Cycles beside each other:** Four aligned curves starting from each cycle low—Cycle 1 (Jan 2015 – Dec 2017), Cycle 2 (Dec 2018 – Nov 2021), Cycle 3 (`21-11-2022` to `06-10-2025`), and **Since the last high** (after `06-10-2025` to today)—with days since start on the x-axis and price multiple on a log y-axis (toggle between one shared pane and four small panes). Its heading always reads: **"3 cycles: context for the eye, cannot be tested"**, with no button to turn a whole-cycle drawing into a card.
- **Drawing on the chart:** A compact toolbar lets you draw a **line through two points** (with *"extend to the right"*), **vertical date line**, **text note** (≤ 280 chars), **ellipse**, or **price range**; assign a role (`base`, `leg`, `distribution`, `support`, `resistance`, `break`, `event`, `other` + optional leg number); hold **`Alt`** while placing or dragging a point to snap to the nearest bar's high, low, or close (or RSI value); move points, undo, delete, or hide the drawing layer. Price lines drawn on daily also appear on weekly and vice versa; RSI lines stay on their own timeframe. Every change saves as a new append-only version into your open study (e.g. `bullrun-2022-2025`, with a `retrospective_reference` flag for your seven historical marks); at 80 % of the 500-drawing / 2 MB study cap a notice appears and nothing is ever pruned automatically; if two tabs edit the same study, the second tab gets a reload notice instead of overwriting.
- **Your notes drawer:** A slide-over drawer lists and saves your plain-text war-room notes (≤ 4,000 chars) and optional local-only pictures (marked private by default; *"Stored locally only; never leaves this machine"*), all shown escaped as your own words.
- **No computer verdicts:** Nothing on `/btc-war-room` computes a phase name, score, agreeing-signal count, directional word, or trade colour. The compass (`/` and `/research/direction`) is untouched and unconnected.
- **On a phone (< 640 px):** Price and RSI appear first, Context is one tap away, and your drawings are viewable read-only (no drawing toolbar).

---

## 2. Scope and What Stays Out

### In scope (F-3)
- `/btc-war-room` page, `WarRoom.tsx`, `CycleCompareChart.tsx`, `DrawingLayer.tsx`, `NotesDrawer.tsx`, `web/lib/quant/stack/drawings.ts`, `web/lib/api/{war-room,observations}.ts`.
- `api/routers/war_room.py` (`/api/war-room/config`, `/api/war-room/cycles`), `api/models/war_room.py`, `api/analytics/war_room/cycles.py`, owner file `api/data/btc_cycles.json`.
- Step 2 plain causal indicators needed by Panes 1, 2, and 4 (`rsi` delegating to `api/analytics/indicators/rsi.py:compute_rsi`, `ema`, `atr`, `channel_mid`, `high_close_atr_offset`, `expanding_share_below`) + `rolling_sum` added to `MONITORING_OPS` in `api/analytics/transform_scope.py`.
- Derived Monday-00:00-UTC weekly (`1w`) read view of stored Kraken `BTCUSD` `1d` bars in `api/analytics/catalog/{sources,reads}.py` (computed on read, zero duplicate storage).
- Recording **D-56** in `process/context/decisions.md` and `process/context/north-star.md`.
- Guards: `test_war_room_boundary.py` (§1.2, F-G13), `PAGE_ROUTER_CONTRACTS`, `route-inventory.ts`, `freshness-all-pages.spec.ts`, `btc-war-room.json` budget, `btc-war-room.spec.ts` (F-G3, F-G4, F-G5, F-G6, F-G13, Spike S5 performance).

### Explicitly out of scope
- **Pane "Bitcoin against the rest"** (ETH/BTC, SOL/BTC, `btc_dom`, breadth, rotation) → **Slice F-4** (needs `lake_xv_binance_usdm` turned on).
- **Causal event marks** (`owner_line_break`, `falling_line_break`, 20/60d breakout, RSI < 50 after ≥ 70) and **`/research/btc-cycles`** → **Slice F-5**.
- **Interpretation cards, `/research/finder`, confirmation flow** → **Slice F-6**.
- **Campaigns X-A / X-B / X-S & rotation campaign** → **Slice F-7**.
- **`StatePlaybook` in Step 9** → **Slice F-8**.
- **AI picture reading & image re-encoding library (D-57)** → **Slice F-9**.
- **Legacy LayerChart islands** (Step 3 PR 5) and **Quant Mode dock / `/api/workspaces`** (Step 4).
- **Any new data provider, dataset, or background job:** zero new `DatasetSpec` rows in `dataset_registry.py`, zero changes to `api/pyproject.toml` or `web/package.json`.
- **Untouched modules (§7.2):** `api/analytics/direction.py`, `api/data/direction_store.py`, `api/data/direction_computed_store.py`, `api/routers/direction.py`, `api/routers/research_direction.py`, `api/analytics/regime/liquidity_composite.py`, `api/analytics/regime/btc_legs.py` (protected by Step C K12 / D-35), `web/components/screener/BtcLegChart.tsx`, `api/data/discovery.json`, `api/data/pair_trading/bar_store.py`, `api/data/hl_archive.py`, `web/app/layout.tsx`, and every existing page.

---

## 3. Facts Checked on `main` (`5fb90af3`) Before Planning

| Area | Verified in repo | Consequence for F-3 |
|---|---|---|
| **Chart stack** | `web/components/quant/SyncedStack.tsx`, `web/lib/quant/stack/{types,grid,request,response,readout,markers}.ts` (Step 3 PRs 1–4 merged). Exposes `paneSlots?: Record<string, DrawingLayerSlot>` with `PaneSlotHandle` (`paneId`, `paneIndex`, `paneElement`, `chart`, `primarySeries`, `scaleMode`, `timeframe`, `setInteractive`, `timeToX`, `xToTime`, `onViewChange`), `isUnfinishedWeek` flag, `minBarSpacing: 0.05`, Paper/Dusk theme (`web/lib/chart-theme.ts`), and `Shift+drag` brush selection (`SyncedStack.tsx:1066`). | F-3 reuses `SyncedStack` as-is (zero changes to `SyncedStack.tsx` needed unless a real bug appears). Because `Shift+drag` is brush selection, snap-to-OHLC uses **`Alt`** hold. Because `SyncedStack` re-runs `paneSlots` when `responseState` updates (`SyncedStack.tsx:1007`), `DrawingLayer` keeps state/undo in React outside the slot disposer. |
| **Workbench** | `web/app/workbench/page.tsx`, `web/e2e/budgets/workbench.json`, `web/e2e/workbench.spec.ts` (PR #479 moved `<FreshnessStrip />` below stack for 0 px shift; PR #483 clipped chart width). | `/btc-war-room` follows the exact same `<FreshnessStrip />`-below-stack pattern, footer Lightweight Charts LICENSE/NOTICE links, and zero-`crypto.subtle` / zero-`navigator.clipboard` plain-HTTP rule. |
| **Saved drawings & notes (F-2)** | `api/routers/observations.py`, `api/data/observations_store.py`, `api/models/observations.py`, `api/data/revision_guard.py` (`#475`, `#476` merged). Endpoints: `/api/observations/studies`, `/api/observations/studies/{study}`, `POST/PUT/DELETE .../drawings`, `/api/observations`, `PUT /{id}/picture`, `GET /pictures/{id}`. CSRF `Origin` + `Content-Type` guards, CAS `revision`, 500 active / 2 MB / 80 % `near_limit`. | F-3 builds the frontend client (`web/lib/api/observations.ts`) and UI directly on top of F-2's live endpoints. Zero backend changes to `observations_store.py` or `observations.py` needed. |
| **Compass & history (V-1)** | `api/routers/direction.py`, `api/routers/research_direction.py`, `api/data/direction_computed_store.py`, `web/app/research/direction/page.tsx`, `web/components/research/DirectionStates.tsx`. | Completely separate from `/btc-war-room` (D-52, D-56). Untouched by F-3. |
| **Catalog & transforms** | `api/analytics/catalog/{registry,sources,reads,query}.py`, `api/analytics/transforms/registry.py`, `api/analytics/transform_scope.py`, `api/analytics/indicators/rsi.py`. `MONITORING_OPS` has 13 ops today—does **not** yet include `rsi`, `ema`, `atr`, `channel_mid`, `rolling_sum`. `test_query.py:379` loops over every op in `MONITORING_OPS` using `cases.PARAMS` and checks `no_verdict`. `test_query.py:131` pins `rolling_mean` as research-only and `htf:justowling:BTC:1d:mvrv_rank` as refused in monitoring scope. | PR 1 adds `rsi` (wrapping `compute_rsi`), `ema`, `atr`, `channel_mid`, `high_close_atr_offset`, `expanding_share_below` to `TRANSFORMS` + `cases.PARAMS` + `MONITORING_OPS` (plus existing `rolling_sum`), leaving `rolling_mean` research-only. `catalog-openapi.json` stays unchanged because `TransformStep.op` is `str`. |
| **F-1 series on `main`** | `kraken_history_adapter.py` (`lake_kraken_history`, `ohlcv:kraken-spot-history:{BTCUSD,ETHBTC,SOLUSD}:1d:*`, **off by default**); `treasury_bills_adapter.py` (`lake_treasury_bills`, `macro:ust:bills_net_issuance:1d:usd_m`, **off by default**); `bitview_adapter.py` (`htf:bitview:BTC:1d:{sth_realized_price,sth_sopr_24h}` + `htf:justowling:BTC:1d:mvrv_z`); `etf_flows_adapter.py` (`issuers_reported_count`, `is_provisional` in `btc_spot.parquet`, not yet exposed in catalog). | `lake_kraken_history` stores `1d` only—PR 1 derives `1w` on read (`W-MON`, `closed="left"`, `label="left"`). `sources.py:100` labels `mvrv_z` as `"Z-score"` (contains `"score"` in `no_verdict.FIELD_WORDS`), so `war_room.py` uses `"MVRV Z (causal expanding)"`. |
| **Decisions & guards** | `decisions.md` ends at D-40 (no D-56 yet). `test_perp_label_scope.py` scans all production `.py`/`.ts`/`.tsx` files for `aggressive|delta-neutral|passive|bullish|bearish`. `route-inventory-guard.test.ts` and `freshness-coverage-guard.test.ts` enforce every `page.tsx` and `*Chart.tsx`. | PR 1 records D-56. No F-3 source file (including comments/strings) may contain any `LABEL_PATTERN` token. |

---

## 4. Table of Decisions

| # | Decision | Reason | Spec source |
|---|---|---|---|
| **D1** | **Record D-56 verbatim in PR 1** (`decisions.md` + `north-star.md`). | F-2 did not record D-56; `big-upgrade-map.md` requires the first PR adding the page or store to record it. | Spec §7.3, `governance-d39-d42-draft.md` D-56 |
| **D2** | **Reuse `SyncedStack` (`scope="monitoring"`) with 3 panes in F-3** (Price, RSI 14, Context). | Spec §7.1 puts "Bitcoin against the rest" in F-4; keeping F-3 to 3 panes avoids building a half-wired rotation pane and keeps the first screen readable. | Spec §2.3, §7.1 |
| **D3** | **Add plain ops (`rsi`, `ema`, `atr`, `channel_mid`, `high_close_atr_offset`, `expanding_share_below`) + `rolling_sum` to Step 2 `TRANSFORMS` and `MONITORING_OPS`.** | No second transform registry (§1.2); `rsi` delegates to `api/analytics/indicators/rsi.py:compute_rsi` (§2.5); neutral names avoid `no_verdict.FIELD_WORDS` (`score`, `rank`, `stop`, `exit`). | Spec §1.2, §2.3, §2.5, K15, D-2 |
| **D4** | **Derive weekly (`1w`, Monday 00:00 UTC) Kraken BTC/USD bars on read in Python** (`W-MON`, `closed="left"`, `label="left"`), never stored twice and never computed in JS. | `lake_kraken_history` stores `1d` only; reusing `ccxt_adapter._derive_weekly_from_daily`'s Monday-open rule avoids duplicate storage (§5.4) and preserves `isUnfinishedWeek` (F-G5). | Spec §2.3, §5.4, North Star Inv. 2, F-G5 |
| **D5** | **Strict single-source price rule (Kraken first; named single-source fallback if off/empty; never stitched).** | Stitching Kraken and Binance puts a seam across RSI, ATR, and drawings (K17, §2.3, F-G1). Naming the active exchange honestly handles both live PC before toggle-on and CI E2E fixtures. | Spec §2.3, §2.4, §5.2 (2b), K17 |
| **D6** | **Dedicated read-only `/api/war-room` router (`config`, `cycles`) registered in `PAGE_ROUTER_CONTRACTS`.** | Keeps cycle-alignment math in Python (North Star Inv. 2), surfaces Farside `is_provisional` / `issuers_reported_count`, Bitview badges, and honest unavailable reasons without bloating `/api/catalog/*` or touching `catalog-openapi.json`. | Spec §2.2, §2.3, §5.3, §7.2 |
| **D7** | **Owner file `api/data/btc_cycles.json`** with Cycle 1, Cycle 2, Cycle 3 (`2022-11-21` → `2025-10-06`), and `"since-last-high"` (after `2025-10-06`). | Cycle limits are reference data owned by the owner, never computed on the page; `"Since the last high"` avoids falsely calling a post-high drawdown a new bull cycle. | Spec §2.2, §7.2, O-5 |
| **D8** | **Single manager `ISeriesPrimitive` per pane + separate transparent drag-overlay `<canvas>`** attached via `SyncedStack`'s `paneSlots`. | Matches Step 3 C7 / Spike S5: 200 drawings stay fast because dragging 1 object never redraws the other 199; `setInteractive(false)` is always restored on `pointerup`/`pointercancel`/`blur`/unmount. | Spec §2.4, §2.8, §7.4 S5 |
| **D9** | **True mathematical log/linear line rendering across scale switches.** | A straight line on `log` is a curve on `linear` (§2.4); sampling `v(t)` along the drawing's saved `scale` when viewing the opposite scale guarantees F-G3 exactness and `extend_right` fidelity. | Spec §2.4, F-G3 |
| **D10** | **`Alt`-key hold for OHLC/RSI point snapping; `l` key for log/linear toggle.** | `Shift+drag` is already bound to `SyncedStack` brush selection (`SyncedStack.tsx:1066`); `Alt` avoids collision cleanly. `l` matches Step 4 keymap noted in §2.3. | Spec §2.3, §2.4 |
| **D11** | **RSI 30 / 50 / 70 neutral dashed guide lines rendered in Pane 2's slot primitive (no shaded bands).** | Keeps `SyncedStack` general and band-free (Step 3 / D-40) while delivering Pane 2's exact guide lines without directional colouring. | Spec §2.3, D-2 |
| **D12** | **Owner text isolated with `data-owner-note="true"`, always escaped, never `dangerouslySetInnerHTML`.** | Satisfies F-G2 (XSS) and F-G6 (computed page text is audited against `no_verdict` + phase words while owner's own words like `"base"` or `"distribution"` live on a closed exception selector). | Spec §2.4, §4.1, D-56, F-G6 |
| **D13** | **AST boundary guard `test_war_room_boundary.py` covering war-room and observations modules.** | Enforces §1.2 (zero imports from `backtest`, `strategies`, `research_agent`, `execution`) and K23 (zero `scikit-learn`, `jumpmodels`, `skfolio`) with planted-violation negative tests. | Spec §1.2, K23, F-G13 |

---

## 5. Requirements and Proof List

Every F-3 spec requirement and hard exit gate has an automated test (with a planted mistake that must fail red) or an explicit owner/browser measurement.

| Requirement / Gate | PR | Proof (test file or measurement) | Planted mistake that must fail red |
|---|---|---|---|
| **D-56 governance recorded** (§7.3) | PR 1 | `process/context/decisions.md` + `north-star.md` diff check against `governance-d39-d42-draft.md` D-56; D-12 byte-cap check. | Missing D-56 entry or altered wording → review check fails. |
| **F-G5 — Wilder RSI-14 parity & unfinished week** (§2.3, §7.5) | PR 1, PR 6 | `api/tests/analytics/transforms/test_war_room_indicators.py`: Wilder RSI-14 matches recorded 100-day reference to ≤ `0.1`; `ema`, `atr`, `channel_mid`, `high_close_atr_offset`, `expanding_share_below` pass prefix invariance (`0.0` diff) and `test_causal_canary.py`; weekly resampling stamps Monday 00:00 UTC and flags a Wednesday partial week as unfinished while closed weeks are not. `web/e2e/btc-war-room.spec.ts` checks unfinished-week note in UI. | Use SMA instead of Wilder smoothing for RSI, compute expanding share using future points, or omit `isUnfinishedWeek` on an open week → test fails red. |
| **§2.5 Plain ops in `MONITORING_OPS` & `no_verdict` clean** | PR 1 | `api/tests/analytics/catalog/test_query.py::test_on_a_page_of_the_site_no_answer_judges` runs automatically over every op in `MONITORING_OPS` using `cases.PARAMS`, verifying `state == "ok"`, no bands, and zero `no_verdict` hits; `rolling_mean` remains research-only. | Name a field `score`/`rank`/`stop` or add `rolling_mean` to `MONITORING_OPS` → `test_query.py` fails red. |
| **§2.2 Cycles beside each other** | PR 2, PR 5, PR 6 | `api/tests/routers/test_war_room.py`: verifies `day_offset`, `multiple = close / start_close`, gaps stay `null`, `"Since the last high"` starts after `2025-10-06`, heading `"3 cycles: context for the eye, cannot be tested"`. `btc-war-room.spec.ts`: switches views, verifies log y-axis, heading, and zero "make card" button. | Label post-`2025-10-06` as `"Cycle 4"`, zero-fill a gap, or render a card button → test fails red. |
| **§2.3 Single-source price & Context badges** | PR 2, PR 5, PR 6 | `api/tests/routers/test_war_room.py` + `btc-war-room.spec.ts`: Kraken preferred when stored; named single-source fallback when absent (never two sources merged); Bitview series always carry `"changes its history, for the eye only"`; Farside provisional days show issuer count + provisional badge without highlighting one day; off/unwired context series return explicit `unavailable_reason`, never `0`. | Mix Binance and Kraken bars, omit Bitview mutable badge, or zero-fill an off series → test fails red. |
| **§2.4 Drawing rules (5 tools, timeframe rule, read-only user markers, CAS & 80 % warning)** | PR 3, PR 4, PR 6 | `web/lib/quant/__tests__/drawings.test.ts` + `drawing-layer.test.tsx` + `btc-war-room.spec.ts`: all 5 tools + `extend_right` + `role`/`leg_number` + `Alt`-snap + undo/delete/hide layer; `price` line drawn on `1d` appears on `1w` and vice versa; `rsi14` line on `1d` does **not** appear on `1w`; existing `/api/chart-markers` shown read-only; 80 % `near_limit` banner and 409 conflict banner shown; HTML `<script>` in text renders escaped. | Show `1d` RSI drawing on `1w`, silently swallow HTTP 409, or use `dangerouslySetInnerHTML` → test fails red. |
| **F-G3 — Log vs linear coordinate round-trip ≤ 1 px** (§2.4, §7.5) | PR 3, PR 6 | `web/lib/quant/__tests__/drawings.test.ts` (500 seeded pairs across daily & weekly) + `web/e2e/btc-war-room.spec.ts`: line saved on `log` returns within `≤ 1 px` after reload on `1d` and `1w`; saving the exact same two `(t, v)` points on `linear` produces a measurably distinct midpoint (> 5 px apart across a 5× price span) matching linear vs exponential interpolation. | Draw a straight pixel line regardless of `drawing.scale`, or use `timeToCoordinate` instead of `PaneSlotHandle.timeToX` → test fails red. |
| **F-G4 — Owner's daily example redrawn** (§2.4, §7.5) | PR 6 | Automated E2E rehearsal in `btc-war-room.spec.ts` saves and reloads 7 date lines, 4 lines, 1 ellipse, and 7 text labels in study `bullrun-2022-2025` (`retrospective_reference: true`) and asserts all 19 survive reload intact. Final exit check: **owner redraws his own daily chart on the live page and confirms it is right.** | Drop any of the 5 tool kinds or lose `retrospective_reference` on reload → E2E fails red. |
| **F-G6 — `no_verdict` words, computed phase words & colour check** (§7.5, D-2, D-56) | PR 2, PR 6 | `api/tests/routers/test_war_room.py` runs `no_verdict.schema_problems` + `no_verdict.payload_problems` + computed phase-word check (`base`, `leg 1..3`, `distribution`) over all `/api/war-room/*` responses. `web/e2e/btc-war-room.spec.ts` checks all visible DOM text outside `[data-owner-note="true"]` against `no_verdict` + phase words AND verifies chart overlays/guides use neutral theme palette (no red/green verdict colouring). `perp-label-scope.spec.ts` and `test_perp_label_scope.py` stay green unchanged. | Plant `"distribution"` or `"Z-score"` in a `/api/war-room` response or outside `[data-owner-note="true"]` → test fails red. |
| **§2.8 Phone layout (< 640 px) & Spike S5 perf (200 drawings)** | PR 4, PR 6 | `web/e2e/btc-war-room.spec.ts`: at `375×812`, Price + RSI render, Context is hidden behind 1 tap, drawing toolbar is absent (drawings still visible read-only), 0 horizontal overflow. At `1440×900` with 200 mixed drawings (≥ 50 off-grid, ≥ 20 `extend_right`): first draw after response `≤ 150 ms`, pointermove-to-readout `≤ 16 ms` p95, 30-frame drag restores scroll/scale cleanly. | Render all 200 objects as 200 separate primitives or show drawing toolbar at 375 px → perf/mobile test fails red. |
| **F-G13 — Zero network, import boundary, guards, budget & 0 px shift** (§1.2, §7.5, D-51) | PR 2, PR 5, PR 6 | `api/tests/tooling_guards/test_war_room_boundary.py` (with planted violation tests); `test_freshness_coverage_guards.py` (`PAGE_ROUTER_CONTRACTS`); `test_no_double_data_guard.py`; `test_tooling_isolation.py`; `web/lib/__tests__/freshness-coverage-guard.test.ts`; `route-inventory-guard.test.ts`; `e2e-inventory-guard.test.ts`; `web/e2e/budgets/btc-war-room.json` checked at `375`, `1280`, and `1440` px with `0 px` layout shift while `/api/freshness/summary` is held back; `contrast.spec.ts` + axe 0 serious/critical in Paper & Dusk; loopback-only & `deny_network`. | Plant `import api.analytics.backtest` in `api/routers/war_room.py`, omit `war_room.py` from `PAGE_ROUTER_CONTRACTS`, or place `<FreshnessStrip />` above the stack causing layout shift → guard/E2E fails red. |

---

## 6. PR Plan (6 Small PRs, Each ≤ ~600 Lines, In Order)

Every PR keeps full CI green (`pytest`, `vitest`, `tsc --noEmit`, `build:islands`, Playwright specs) and passes an independent review before merge (D-53).

### PR 1 — Governance (D-56), Step 2 Plain Indicators, and Derived Weekly Kraken BTC (~450 lines)
- **Purpose:** Put D-56 in force and give `/api/catalog/query` (`scope="monitoring"`) the plain causal indicators and Monday-00:00-UTC weekly Kraken BTC series that Panes 1, 2, and 4 need, with zero duplicate data.
- **Files:**
  - *Modified:* `process/context/decisions.md` (append D-56 verbatim), `process/context/north-star.md` (move D-56 to *Exceptions in force*), `api/analytics/transforms/registry.py`, `api/analytics/transform_scope.py` (add `rsi`, `ema`, `atr`, `channel_mid`, `high_close_atr_offset`, `expanding_share_below`, `rolling_sum` to `MONITORING_OPS`), `api/analytics/catalog/sources.py` & `api/analytics/catalog/reads.py` (expose derived `ohlcv:kraken-spot-history:BTCUSD:1w:{open,high,low,close,volume}` on read via `W-MON` `closed="left"` `label="left"` when `1d` exists in lake), `api/tests/analytics/transforms/cases.py`.
  - *New:* `api/analytics/transforms/causal/indicators.py`, `api/tests/analytics/transforms/test_war_room_indicators.py`.
- **Checks:** `pytest` on `api/tests/analytics/transforms/`, `api/tests/analytics/catalog/`, `api/tests/tooling_guards/test_causal_canary.py`, `test_perp_label_scope.py`, `test_no_double_data_guard.py`.

### PR 2 — War Room API (`/api/war-room`), Owner Cycle File, and Boundary / `no_verdict` Guards (~500 lines)
- **Purpose:** Serve single-source BTC price resolution, Pane 4 context catalog (with honest unavailable reasons, Bitview mutable badge, Farside provisional metadata), read-only existing user markers, and Python-computed cycle comparison curves, locked down by the §1.2 AST import guard and F-G6 `no_verdict` checks.
- **Files:**
  - *New:* `api/data/btc_cycles.json`, `api/models/war_room.py`, `api/analytics/war_room/__init__.py`, `api/analytics/war_room/cycles.py`, `api/routers/war_room.py`, `api/tests/tooling_guards/test_war_room_boundary.py`, `api/tests/routers/test_war_room.py`.
  - *Modified:* `api/main.py` (mount `war_room.router`), `api/tests/tooling_guards/test_freshness_coverage_guards.py` (add `war_room.py` to `PAGE_ROUTER_CONTRACTS`).
- **Checks:** `pytest` on `api/tests/routers/test_war_room.py`, `api/tests/tooling_guards/`.

### PR 3 — Pure Drawing Math, Geometry, Snapping, Undo & Frontend API Clients (~520 lines)
- **Purpose:** Deliver 100 % unit-tested drawing math (log/linear cross-scale rendering, `extend_right`, hit-testing, `Alt`-snap, `price` vs `rsi14` timeframe filtering, undo/redo) and typed clients for `/api/observations/*` and `/api/war-room/*` before any canvas UI.
- **Files:**
  - *New:* `web/lib/api/observations.ts`, `web/lib/api/war-room.ts`, `web/lib/quant/stack/drawings.ts`, `web/lib/quant/__tests__/drawings.test.ts`, `web/lib/api/__tests__/observations-client.test.ts`.
  - *Modified:* none.
- **Checks:** `pnpm --dir web test`, `pnpm --dir web exec tsc --noEmit`.

### PR 4 — Interactive `DrawingLayer.tsx` (Single Manager Primitive + Drag Overlay, Spike S5) & RSI Guides (~580 lines)
- **Purpose:** Build the interactive drawing layer for `SyncedStack`'s `paneSlots` (5 tools, single manager primitive + drag overlay canvas, `Alt`-snap, role/text editor, study switcher, CAS conflict & 80 % notices, read-only mobile mode, and neutral RSI 30/50/70 guide lines).
- **Files:**
  - *New:* `web/components/war-room/DrawingLayer.tsx`, `web/components/war-room/DrawingToolbar.tsx`, `web/components/war-room/war-room-drawings.css`, `web/components/war-room/__tests__/drawing-layer.test.tsx`.
  - *Modified:* none.
- **Checks:** `pnpm --dir web test`, `pnpm --dir web exec tsc --noEmit`, `pytest api/tests/tooling_guards/test_perp_label_scope.py`.

### PR 5 — `CycleCompareChart.tsx`, `NotesDrawer.tsx`, `WarRoom.tsx` & `/btc-war-room` Route (~560 lines)
- **Purpose:** Assemble the complete `/btc-war-room` page (Timeline + Cycles beside each other + Context pane + DrawingLayer + NotesDrawer + FreshnessStrip below stack + nav entry + route inventory wiring).
- **Files:**
  - *New:* `web/components/war-room/CycleCompareChart.tsx`, `web/components/war-room/NotesDrawer.tsx`, `web/components/war-room/WarRoom.tsx`, `web/app/btc-war-room/page.tsx`, `web/app/btc-war-room/war-room.css`.
  - *Modified:* `web/components/shell/AppNav.tsx` (add `BTC War Room` link), `web/e2e/route-inventory.ts`, `web/e2e/freshness-all-pages.spec.ts` (`chartStatusSelectors`), `web/lib/__tests__/freshness-coverage-guard.test.ts` (verify `CycleCompareChart.tsx` / `SyncedStack.tsx`).
- **Checks:** `pnpm --dir web test`, `pnpm --dir web exec tsc --noEmit`, `pnpm --dir web build:islands`, `pytest api/tests/tooling_guards/test_perp_label_scope.py`.

### PR 6 — Budget File, Full Playwright E2E (F-G3, F-G4, F-G5, F-G6, F-G13, Spike S5 Perf) & Context Update (~450 lines)
- **Purpose:** Lock in every browser exit gate, measure first-screen top / 0 px layout shift / 200-drawing perf in real Chromium, and update `current-state.md` and `MASTER-PLAN.md` (P18).
- **Files:**
  - *New:* `web/e2e/budgets/btc-war-room.json`, `web/e2e/btc-war-room.spec.ts`.
  - *Modified:* `web/playwright.config.ts` (register `btc-war-room.spec.ts`), `process/context/current-state.md`, `process/MASTER-PLAN.md`.
- **Checks:** Full `web` vitest + tsc + islands build, Playwright `btc-war-room.spec.ts`, `freshness-all-pages.spec.ts`, `perp-label-scope.spec.ts`, `contrast.spec.ts`, `workbench.spec.ts`, `stack-sync.spec.ts`, plus full API guard suite.

---

## 7. How It Stays Fast (6-Core / 8 GB Home Server)

- **Zero new services or packages:** Drawings and war-room reads run inside `mysite-api` (no new daemon, no new Python or npm dependency).
- **Bounded server work:**
  - Kraken daily BTC/USD (~4,800 bars from 2013 to today) occupies `< 300 KB` in RAM; deriving weekly bars (`W-MON`) takes `< 5 ms` and `< 2 MB` peak RAM; Wilder RSI-14, EMA, ATR, and channel mid over 4,800 rows take `< 10 ms`.
  - `/api/catalog/query` already guards concurrency with `_calculating = BoundedSemaphore(2)` and caps payload points (`MAX_POINTS = 2_000_000`).
  - `/api/war-room/cycles` reads BTC daily close once and returns ~4,400 normalized points (`< 80 KB` before gzip).
  - `/api/observations/studies/{study}` loads only the open study (capped at 2 MB on disk and 500 active drawings by F-2).
- **Bounded browser work:**
  - `lightweight-charts` is dynamically imported only on `/workbench` and `/btc-war-room` (zero transfer cost on all other routes).
  - `DrawingLayer` uses **one** manager primitive per pane + one lightweight transparent overlay `<canvas>` for the single object being dragged (Spike S5 / Step 3 C7), keeping 200 drawings within Step 3's S3-G9 targets (`≤ 150 ms` first draw after response, `≤ 16 ms` p95 pointermove-to-readout).
  - Crosshair readout updates via `ReadoutStrip` `textContent` refs (0 React re-renders per pointer move); visible-range refetches debounce 250 ms with `AbortController`.
  - Context pane loads **one** series at a time by default; phone (< 640 px) loads only Price + RSI until Context is tapped.

---

## 8. What Is Missing in Our Data (Said Openly, Never Filled In)

Every gap below was checked directly in `D:/my_site-f3` at `5fb90af3`. F-3 never invents, interpolates, stitches, or zero-fills any of them:

| # | Item (Spec §2.2–§2.4) | Verified state on `main` (`5fb90af3`) | What `/btc-war-room` shows in F-3 |
|---|---|---|---|
| **M1** | **Kraken long daily BTC/USD** (`lake_kraken_history`, `ohlcv:kraken-spot-history:BTCUSD:1d:*`) | Adapter merged (F-1 PR 4), **switched OFF by default** in `dataset_registry.py`. | Uses Kraken once turned on (stored from `2013-10-06`, shown from `2015-01-01`). While off/empty, falls back to one single existing BTC daily series (or empty state—see Owner Question 4), naming the exchange and its real start date; never stitches two exchanges. |
| **M2** | **Exact Cycle 1 & Cycle 2 dates** (Spec §2.2 `[REPO SYNC VERIFY]`) | Cycle 3 (`2022-11-21` → `2025-10-06`) is exact; Cycles 1 (Jan 2015 – Dec 2017) & 2 (Dec 2018 – Nov 2021) await reading the owner's stored Kraken bars + owner confirmation. | `api/data/btc_cycles.json` carries a `dates_verified` flag; exact Kraken low/high dates are confirmed once `lake_kraken_history` runs (Owner Question 1). |
| **M3** | **Today's running BTC bar (Binance) & `running_bar_at_save` on Kraken** | `lake_kraken_history` drops unfinished UTC days; `lake_xv_binance_hourly` is OFF; live Screener cache is Hyperliquid, not Binance. F-2 `observations_store.py:CACHE_SOURCE_TO_ID` maps only Hyperliquid/Gate/MEXC/BigONE/Bitfinex, so Kraken drawings record `running_bar_at_save = null`. | No fake today bar is appended onto Kraken candles. Drawings on Kraken save with `running_bar_at_save = null` (`unknown`) as designed in F-2 P4 until a live bar reader is wired. |
| **M4** | **FRED `BAA10Y` and VIX / 3M VIX (`VIXCLS` / `VXVCLS`)** | Stored only in `lake_fred_alfred` (`fred_alfred_adapter.py:29`, **OFF by default**, requires free FRED API key); absent from keyless `fred_liquidity`. | Available automatically once `lake_fred_alfred` has rows; otherwise Pane 4 shows `"Unavailable — turn on lake_fred_alfred (needs free FRED key)"`. |
| **M5** | **US Treasury bills net issuance** (`lake_treasury_bills`, `macro:ust:bills_net_issuance:1d:usd_m`) | Adapter merged (F-1 PR 3), **OFF by default**. Historical backfill rows have `quality_flag="backfill"` (unknown arrival time). | Available once turned on, with an explicit note on backfill history; otherwise Pane 4 shows `"Unavailable — turn on lake_treasury_bills"`. |
| **M6** | **DefiLlama stablecoin double-counting** (`[REPO SYNC VERIFY]` §2.3) | `defillama_adapter.py:114` reads aggregate `stablecoincharts/all` (`totalCirculatingUSD.peggedUSD`) and does **not** filter wrapped/double-counted stablecoins yet. | Shown from existing `stablecoins:defillama:all:1d:circulating_usd` with a plain note: *"DefiLlama aggregate USD-pegged supply; double-counted coins are not filtered out yet."* |
| **M7** | **Option skew/IV & Binance `BVOLIndex`** | `direction_option_marks` writes `.jsonl.gz` archives since 25-12-26 with no catalog summary series yet; Binance `BVOLIndex` has no adapter or files on `main`. | Pane 4 lists it as explicitly unavailable (*"Option archive summary not wired yet; too short for a comparison between cycles"*), never zero-filled. |
| **M8** | **Open interest / circulating supply** | `perp:binance-usdm-metrics:BTCUSDT:1h:open_interest_coin` is in `lake_xv_binance_hourly` (**OFF by default**); exact BTC circulating supply (`SplyCur`) is not stored (only Bitview's `subsidy_cumulative` exists in `htf_evidence`). | Shows raw OI in coins when `lake_xv_binance_hourly` is on, with a plain note that circulating-supply ratio is not wired yet (see Owner Question 3). |
| **M9** | **Owner's 7 daily example marks (`bullrun 2022-2025`)** | Only 3 dates (`21-11-2022`, `17-10-2023`, `06-10-2025`) appear in the spec. | E2E rehearses 7 dates, 4 lines, 1 ellipse, 7 words on a seeded fixture; the owner draws his own 7 marks on the live page for F-G4 sign-off. |

---

## 9. Risks and Mitigations

| Risk | Mitigation |
|---|---|
| **Spike S5 drag / coordinate glitch on log scale** (e.g. `priceToCoordinate` returning `null` outside plot or `handleScroll` stuck disabled after a cancelled drag) | All coordinate conversions guard `null` (never `?? 0`); positive-price validation on log scale; drag runs on a separate overlay canvas with `setInteractive(true)` restored in `pointerup`, `pointercancel`, `blur`, and unmount cleanup; tested in Playwright Chromium with 200 mixed drawings before merging PR 4/6. |
| **`SyncedStack` re-invoking `paneSlots` on zoom/pan refetch** (`SyncedStack.tsx:1007`) | Keep drawing records, active tool, selection, and undo stack in React state outside the slot disposer so a refetch seamlessly re-attaches the primitive without dropping work in progress. |
| **Accidental `no_verdict` or `test_perp_label_scope.py` violation** (e.g. `"Z-score"` in `sources.py:100`, `"stop"` in ATR band label, or a comment word) | Neutral identifiers throughout (`high_close_atr_offset`, `expanding_share_below`, `"MVRV Z (causal expanding)"`); F-G6 automated test runs `no_verdict` + phase-word checks on both API payloads and rendered DOM outside `[data-owner-note="true"]`. |
| **Plain-HTTP / Tailscale missing browser APIs** (`crypto.subtle`, `navigator.clipboard`) | Zero calls to `crypto.subtle` or `navigator.clipboard` anywhere in F-3; drawing IDs are server-generated UUIDv4s from F-2. |
| **8 GB server memory pressure** if owner enables multiple backfills at once | F-3 enables no dataset on its own; `lake_ingest.guarded` already enforces `≥ 3 GB` free disk, `≥ 500 MB` free RAM, and `HEAVY_LOCK` (one heavy job at a time). |

---

## 10. The Way Back (Rollback)

- Every PR (PR 1 through PR 6) is cleanly revertible via `git revert` in reverse order.
- Zero schema migrations, zero changes to existing lake tables or page caches, and zero changes to `observations/` storage format.
- Reverting `/btc-war-room` leaves every existing page, `/workbench`, `/research/direction`, `/api/observations`, and dormant `btc_legs.py` / `BtcLegChart.tsx` byte-identical, while preserving all saved owner drawings and notes safely on disk under `<SCREENER_DATA_ROOT>/observations/`.

---

## 11. Questions for the Owner (Plain Words + Advice)

1. **Cycle 1 and Cycle 2 dates (Spec O-5):** Should we take the exact daily low and high dates from Kraken BTC/USD once `lake_kraken_history` runs (Jan 2015 – Dec 2017 and Dec 2018 – Nov 2021), keep Cycle 3 as `21-11-2022` to `06-10-2025`, and call the time after `06-10-2025` *"Since the last high"*—or do you prefer to give your own dates?
   - **Advice:** Yes—let Kraken's stored daily bars set the exact Cycle 1 & 2 dates and keep *"Since the last high"* for now, so the chart never calls a drawdown a new bull cycle.
2. **Turning on `lake_kraken_history` (and optionally `lake_treasury_bills`):** Both F-1 datasets ship turned off. Should we switch on `lake_kraken_history` (~5 MB one-time download, ~1.5 MB on disk) so `/btc-war-room` has the full 2015–today single-exchange Bitcoin chart on day 1?
   - **Advice:** Yes, turn on `lake_kraken_history` (and `lake_treasury_bills`, ~20 MB one-time / ~0.5 MB on disk, if you want Treasury bills right away); leave `lake_xv_binance_usdm` off until F-4.
3. **Open interest in Pane 4 while BTC circulating supply is missing:** We have `open_interest_coin` (when `lake_xv_binance_hourly` is on) and Bitview's `subsidy_cumulative` (cumulative minted BTC), but no exact circulating-supply series. Should Pane 4 show raw OI in coins with a note, or divide by `subsidy_cumulative` labelled *"approx. minted BTC"*?
   - **Advice:** Show raw OI in coins (when available) with a plain note, so we never quietly substitute an approximation for circulating supply.
4. **If Kraken history is still off when you open `/btc-war-room`:** Should the chart show one single existing BTC daily series (e.g. Screener's Hyperliquid BTC bars, clearly labelled with exchange and start date) or stay empty with a message to turn Kraken on?
   - **Advice:** Fall back to one single existing BTC daily series with a clear exchange banner (never mixing two exchanges), so you can use the page and draw right away.
5. **Sidebar position:** Put **BTC War Room** right below **Bitcoin Context** in the left rail (`AppNav.tsx`)?
   - **Advice:** Yes—both study Bitcoin's bigger picture.

---

## 12. Open Questions About the Outside World (No Search Done)

None of these blocks F-3 PRs 1–6 (F-3 states each missing item openly instead of filling it in). If you want any of them addressed later, hand them to Gemini Deep Research first:

1. **DefiLlama double-counted stablecoins:** Which keyless DefiLlama endpoint/fields separate native USD-pegged stablecoins from wrapped/collateralized copies (e.g. sDAI, sUSDe), and what are the free-tier limits and terms?
2. **Binance `BVOLIndex`:** What are the official public API endpoint, earliest date (20-06-2023?), rate limits, and private-research terms for Binance's `BVOLIndex`?
3. **BTC circulating supply (`SplyCur`):** Which free, keyless, non-revising source provides daily BTC circulating supply under terms that allow private personal research use?

---

## 13. Independent check (Claude, 02-01-27)

Checked against the spec (2.2 to 2.5, 2.8, 7.1 to 7.6) and the code at `5fb90af3`: the lists `MONITORING_OPS` and `REFUSED_WORDS`, the loop in `test_query.py`, the exit gates F-G3 to F-G6 and F-G13, the order of the slices.

- **N1 (PR 1):** the weekly bars use the one function that makes Screener's weekly bars, moved to a shared place when that is needed. No second rule for a week.
- **N2 (PR 1):** `rolling_sum` in monitoring scope sums flows. It gives no answer for a window with a missing day, and says so; a test plants the gap.
- **N3 (PR 2):** `btc_cycles.json` stands in the repository and is read only. The dates of cycles 1 and 2 are written in it after they were read from Kraken's stored days, with the day and the value beside them.
- **N4 (PR 4):** a drawing that could not be saved stays on the screen, marked as not saved, until the owner saves it again or throws it away.

**The owner's questions.** 2, Kraken: yes, 02-01-27. 1, 3, 4 and 5: as advised, unless he says otherwise; each is one line to change. Treasury bills: only after his own yes.

Gate: PASS
