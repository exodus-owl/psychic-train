---
name: plan:step-3-synced-chart-stack
description: "Step 3 PLAN: site-wide UTC epoch bus, Lightweight Charts v5 synchronized N-pane stack (with F-3 drawing-layer slot and spike S5), /workbench research route, and LayerChart island per-layer imports, live props, cursor bridge and route-scoped bundles."
date: 30-12-26
status: DRAFT — awaiting independent plan check (Claude) and owner ENTER EXECUTE MODE
metadata:
  node_type: memory
  type: plan
---

# Step 3: Synchronized Chart Stack — PLAN

**Date:** 30-12-26
**Complexity:** COMPLEX (5 PRs, 1 new frontend dependency `lightweight-charts`, 1 new route `/workbench`, 0 `api/` changes, 0 new providers)
**Base commit audited:** `origin/main` `b536e4cc` (30-12-26)
**Spec baseline (`origin/claude/quant-step1-specs` `153b67be`):**
- `process/research/specs/step-03-synced-chart-stack-spec.md` (r1.2 + Audit fixes 22-12-26 + Changed on 30-12-26 block)
- `process/research/specs/step-F-finder-btc-war-room-spec.md` (sections 2.3, 2.4, 2.8, 7.1, 7.4 spike S5, 7.5 F-G3/F-G5/F-G13)
- `process/research/specs/trading-system-amendments_28-12-26.md` (section 4 "Not changed": Step 3 is unchanged by D-55)
- `process/research/specs/quant-upgrade-handover_14-12-26.md` (sections 7, 19, 20)
- `process/context/planning/big-upgrade-map.md` ("How a step is built", "Every build PR")

**Governance & ledger:**
- **D-40** (approved 21-12-26): recorded word-for-word from `governance-d39-d42-draft.md` into `process/context/decisions.md` (and moved in `process/context/north-star.md` from "approved, not built" to "in force") by **whichever of Step 3 PR 1 and Step 5 PR 3 lands first** (if already recorded by Step 5 PR 3 when Step 3 PR 1 runs, PR 1 skips re-appending and only verifies it).
- **Retirement ledger (`process/context/retirement-ledger.md`):** rows **T1** (`spread-chart.js` compatibility entry) and **T2** (Pair Trading re-exports of `epoch-sync.ts`, `EpochSyncProvider.tsx`, `ReadoutStrip.tsx`) already exist as `not built yet`; PR 1 flips **T2** to `open` and PR 5 flips **T1** to `open` (and adds an entry for the unused `narrative-panel.svelte` mount).
- **Page contract (D-51, Step Q):** route `/workbench`; page question *"How do these series line up in time?"*; main surface = the synchronized chart stack (`SyncedStack`), inside the first screen; D-40 header line *"Research workspace: data and transforms, no signals."*; budget file `web/e2e/budgets/workbench.json` (targets: 300 px at 1440x900, 360 px at 1024x768, 400 px at 375x812; 0 px layout shift while loading).

---

## 1. Facts Checked on `main` (`b536e4cc`) and Every Difference with the Spec

The Step 3 spec was written against `5f330572` (21-12-26) and audited against `6e68b9db` (22-12-26). Reading `origin/main` at `b536e4cc` (30-12-26) shows **12 concrete differences or updates** that this plan resolves explicitly:

| # | Spec statement / assumption | Observed truth on `main` (`b536e4cc`) | Plan resolution |
|---|---|---|---|
| D1 | Section (f) lists `[STEP-2 REQ]` R1–R7 as pending requirements on Step 2. | **Step 2 + S34 is already merged** (`#389, #392, #394, #401, #405`). Verified in `api/routers/catalog.py`, `api/models/catalog.py`, `api/analytics/catalog/`, `api/analytics/transform_scope.py`: R1 (`scope` default `"monitoring"`, `MONITORING_OPS`, aliases, band-free), R2 (`GET /api/catalog/series?ids=...` ≤ 48 + `missing`), R3 (`cadence`, `native_step_ms`), R4 (`decimation.native_points/output_points/loaded_from_ms/loaded_to_ms`), R5 (`narrative` & `pair_trading` in `CATALOG_DOMAINS`), R6 (`markers` ≤ 512), R7 (`ErrorCode` closed 22-value set). | Zero `api/` files change in Step 3 (matching spec (e) & S3-G11). `web/lib/quant/__tests__/catalog-openapi.json` stores the two catalog routes' OpenAPI slice; `stack-request.test.ts` validates against it with a zero-dependency validator and `workbench.spec.ts` asserts parity against live `/openapi.json`. |
| D2 | Section (c): `SeriesPicker` on `GET /api/catalog/series` filters by `q`, `domain`, `family`, **`cadence`**, `vintage_class`. | `api/routers/catalog.py:66-74` accepts `q`, `domain`, `vintage_class`, `family`, `limit`, `cursor`, `ids` — **there is NO `cadence` query parameter**. Also `ids` cannot be combined with filter params (`ids-with-filter` 422). | `SeriesPicker` sends `q`, `domain`, `family`, `vintage_class` to the API and filters `cadence` **client-side** on `SeriesMeta.cadence` (paging through `cursor` when needed), keeping `api/` completely untouched. |
| D3 | Section (f) R7: 4xx body is `{code, field, message}`. | `api/routers/catalog.py:19-20` raises `HTTPException(status_code=status, detail={"code": ..., "field": ..., "message": ...})`, so FastAPI returns `{"detail": {"code", "field", "message"}}`. | `web/lib/quant/catalog-client.ts` unwraps `body.detail ?? body` and maps all 22 `ErrorCode` values in `api/models/catalog.py:60-64` to fixed plain-English sentences (never printing raw codes). |
| D4 | Section (a) & S3-G1: add `brushMs` and `source` to `createEpochSync`, while keeping existing `epoch-sync.test.ts` green **unchanged**. | `web/components/pair-trading/shared/__tests__/epoch-sync.test.ts:25` asserts exact object and arity match: `expect(seen).toHaveBeenCalledWith({ rangeMs: null, cursorMs: 2_000, anchorMs: 500, asofMs: null })`. Adding `brushMs: null` unconditionally to snapshots OR calling `seen(snapshot, undefined)` with a 2nd argument would break this existing test. | `brushMs` is optional on `EpochState` and omitted from snapshots until set (or initialized); helper `getBrush(s)` returns `s.brushMs ?? null`. `set(change, source?)` passes `source` as a 2nd listener argument **only when `source !== undefined`** (calling `listener(snapshot)` with 1 arg otherwise). Existing `epoch-sync.test.ts` passes byte-for-byte unchanged on both paths. |
| D5 | F3 & (d) 1: four older mounts (`mountSpreadChart`, `mountRegimePanel`, `mountPerpPane`, `mountNarrativePanel`) lack `createLiveProps`/`update`, and their four React wrappers unmount/remount. | Verified in `web/islands/entry.js:24-54`: those four mounts indeed lack `createLiveProps`. **However, `mountNarrativePanel` has ZERO production callers on `main` (`b536e4cc`)**: `/narrative` already moved to `useSimpleLines` (`BasketAttentionChart.tsx`, `DiscoveryHistoryChart.tsx`) and `mountMindshareV2` (`MindshareTab.tsx`, already has `update`). Only **three** active wrappers still unmount/remount: `web/components/pairs/SpreadChart.tsx:53`, `web/components/regime/ComponentPanel.tsx:109`, `web/components/perp/PerpWorkbench.tsx:85`. | PR 5 adds `createLiveProps` + `{ update, setCursor }` to all 4 mounts in `entry.js` (preserving test mock parity for `ComparisonOverlay.test.tsx` / `OnchainDashboard.test.tsx`), updates the 3 live wrappers to call `update(next)`, tests `/narrative` live-props survival via its real wrappers (`BasketAttentionChart` / `MindshareTab`), and logs unused `narrative-panel.svelte` in `retirement-ledger.md` for Step C. |
| D6 | F4 & (d) 2: eight islands import root `layerchart`. | Verified exact 8 files on `main`: `comparison-lines.svelte` (imported by `simple-lines.svelte`), `narrative-panel.svelte`, `onchain-overlay.svelte`, `onchain-panel.svelte`, `perp-pane.svelte`, `regime-panel.svelte`, `simple-lines.svelte`, `spread-chart.svelte`. Three islands (`mindshare-v2`, `pair-trading-ratio`, `pair-trading-screen`) already import `layerchart/svg`; `pair-trading-co-movement` uses no `layerchart`. `layerchart` is `^2.5.0` in `web/package.json:18`. | PR 5 converts all 8 files to per-layer subpath imports (`layerchart/svg` / `layerchart/canvas`, verified by Gemini Prompt 2) and adds `web/lib/__tests__/layerchart-imports-guard.test.ts` (S3-G6). |
| D7 | S3-G5 & Audit fix: tests of `/regime`, `/perp`, `/narrative`, `/pairs/[a]/[b]` were in no run list until Step Q E-1. | **Step Q E-1 & E-2 are already merged.** `web/playwright.config.ts:27-37` already runs `regime.spec.ts`, `perp.spec.ts`, `narrative.spec.ts`, and `pairs.spec.ts` in the standard `COMPARISON_E2E=1` suite (28 specs + 2 isolated = 30 specs). `web/lib/__tests__/e2e-inventory-guard.test.ts` fails if any `web/e2e/*.spec.ts` is omitted from `playwright.config.ts` or does not import from `./test-base`. | PR 4 registers `workbench.spec.ts` and `stack-sync.spec.ts` in `web/playwright.config.ts` (`testMatch`) and imports from `./test-base` with `retries: 0`. |
| D8 | (c) & F9: `<FreshnessStrip />` without `domain`; `freshness-coverage-guard.test.ts`. | `FreshnessStrip` lives at `web/components/screener/FreshnessStrip.tsx:35` (not `components/shell/`); `domain` is optional and defaults to global freshness. `web/lib/__tests__/freshness-coverage-guard.test.ts` enforces `<FreshnessStrip />` on every `web/app/**/page.tsx` and `<ChartStatus />` on every file in `CHART_COMPONENT_FILES` plus every `*Chart.tsx`. `web/e2e/freshness-all-pages.spec.ts` visits every route in `web/e2e/route-inventory.ts` (enforced by `route-inventory-guard.test.ts`). | PR 3 adds `components/quant/SyncedStack.tsx` to `CHART_COMPONENT_FILES`. PR 4 mounts `<FreshnessStrip />` (no `domain`) on `/workbench`, adds `/workbench` to `route-inventory.ts` and `freshness-all-pages.spec.ts` (`chartStatusSelectors`), and verifies `route-inventory-guard.test.ts` and `freshness-coverage-guard.test.ts`. |
| D9 | Audit fix (Step Q Q-D3): create `web/lib/chart-theme.ts` so Lightweight Charts plots follow Paper and Dusk. | `web/lib/chart-theme.ts` does not exist on `main`. `web/app/globals.css:72-180` already defines Paper (`:root`) and Dusk (`:root[data-palette="dusk"] [data-board-surface="comparison"]`) analytical tokens (`--an-bg`, `--an-panel`, `--an-grid`, `--an-axis`, `--an-ink-1..3`, `--series-1..8`). `web/lib/chart-palette.ts` currently holds Paper-only hex constants. | PR 1 creates `web/lib/chart-theme.ts` resolving Paper and Dusk canvas colours from the exact `globals.css` token palette (reading computed CSS variables with deterministic Paper/Dusk fallbacks for jsdom) and observing `data-palette` mutations on `document.documentElement`. |
| D10 | (b) & S3-G10: Apache-2.0 NOTICE in site credits; (e): `web/app/layout.tsx` untouched. | `web/app/layout.tsx:29-31` holds the FRED API notice; `main` has no `/credits` page (font licences live in `web/public/fonts/*-OFL.txt`). | PR 3 adds `web/public/licenses/lightweight-charts-NOTICE.txt` (exact upstream NOTICE text) and renders a compact attribution link inside `/workbench` alongside `attributionLogo: true`, leaving `web/app/layout.tsx` untouched. |
| D11 | Changed on 30-12-26 (Step F / F-3 alignment): drawing tools non-goal amended, Spike S5 + per-pane drawing-layer slot + weekly Monday 00:00 UTC + default log scale support. | `main` has no `SyncedStack` or drawing layer yet. Slice F-2 (drawing store/API) and F-3 (`/btc-war-room`, `DrawingLayer`) are separate follow-on slices after Step 3. | Step 3 runs **Spike S5** alongside its own spikes before PR 3. `SyncedStack` exposes: (1) a per-pane plugin/drawing slot (`paneSlots` / `onPaneReady` callback receiving `{ paneId, paneIndex, chart, primarySeries, scaleMode, timeframe }`), (2) per-pane `scaleMode?: "log" | "linear"` override on `PaneDef`, and (3) Monday 00:00 UTC weekly bar rendering with an explicit `"unfinished week"` marker/readout note when the latest `1w` bar is incomplete. Drawing tools UI & persistence stay in F-2/F-3. |
| D12 | S3-G4 & S3-G9 E2E fixtures without touching `api/`. | `api/tests/comparison_e2e.py` seeds crypto/equities OHLCV, regime, onchain, perp, narrative, and pair trading caches, but does not seed a synthetic 6-pane × 3,200-point decimated multi-cadence (15m/1h/1d/1w) dataset. | Zero `api/` edits: `workbench.spec.ts` and `freshness-all-pages.spec.ts` test `/workbench` against the real seeded `comparison_e2e` `/api/catalog/series` + `/api/catalog/query` endpoints; `stack-sync.spec.ts` intercepts `/api/catalog/*` via Playwright `page.route` (still loopback-only) with the deterministic 6-pane 15m+1h+1d+1w and 6×3,200-point S3-G4/S3-G9 fixtures. |

---

## 2. Open Outside Facts — Ready Gemini Deep Research Prompts

Per `process/context/planning/big-upgrade-map.md` ("Outside facts", owner 26-12-26), these outside library/version facts were **not** looked up by this session. Hand both prompts to Gemini Deep Research before executing PR 2/PR 3; check key claims against primary sources and write a brief change note if anything changes the pinned version or API shapes below.

### Prompt 1 — Lightweight Charts 5.4.0 licence/attribution, known issues, whitespace grid, and Pane Primitive drag performance (Spike S5)

*(Note: npm confirms `lightweight-charts@5.4.0`, updated 09-12-2026, is the latest release, and exact TypeScript method signatures are read directly from `dist/typings.d.ts` in Spike S3-1 — neither needs Gemini.)*

```text
Research TradingView's `lightweight-charts` 5.4.0 npm package and GitHub repository (`tradingview/lightweight-charts`) as of late December 2026. Use primary sources only (GitHub releases, issues, PRs, official v5 docs, LICENSE and NOTICE files). Date every source and mark anything you cannot verify directly as UNVERIFIED.

Answer these four specific questions:
1. Licence & attribution: Confirm the exact Apache-2.0 NOTICE text shipped with `lightweight-charts@5.4.0` and whether keeping `layout.attributionLogo: true` plus reproducing NOTICE in our site credits satisfies TradingView's attribution requirement in v5.
2. Status of four known issues and any new v5 multi-pane bugs: Check exact current status (open/closed, fixed version, and recommended workaround) of GitHub issues #1938 (removing a pane vs removing its series first), #2227 (live ticks on panes), #2232 (`setData()` throwing "Value is null" when pointer/crosshair rests on a candlestick series), and #2257 (custom series). List any other open high-impact bugs affecting 5.4.0 multi-pane charts, whitespace data grids, or candlestick `setData()`.
3. Regular whitespace grid performance: Are there documented limits or performance issues in 5.4.0 when passing ~16,000 whitespace/value slots across 6 panes to preserve a linear time axis across mixed cadences?
4. Pane/Series primitives for interactive drawings (Spike S5): In 5.4.0, compare `IPanePrimitive` (`pane.attachPrimitive`) vs `ISeriesPrimitive` (`series.attachPrimitive`) for rendering, hit-testing (`hitTest`), selecting, and dragging ~200 geometric objects (trend lines, vertical lines, ellipses, price ranges, text) on BOTH logarithmic and linear price scales. Document any known pitfalls with `priceToCoordinate`/`coordinateToPrice` on log scales, pointer event interception during drag vs chart pan/zoom (`handleScroll`/`handleScale`), and redraw throttling.
```

### Prompt 2 — LayerChart 2.5.x subpath imports and Vite 6 multi-entry island chunking

```text
Research `layerchart` (npm package `layerchart`, GitHub `techniq/layerchart`, version 2.5.x) and Vite 6 / Rollup library mode as of late December 2026. Use primary sources only (package.json `exports` map, official docs, GitHub releases/issues). Date every source and mark anything you cannot verify directly as UNVERIFIED.

Answer these two specific questions:
1. Exact `layerchart` 2.5.x subpath exports: Which exact subpath(s) export `Chart`, `Svg`, `Canvas`, `Axis`, `Spline`, `Points`, `Area`, and `Rule` without importing the root `"layerchart"` barrel? Specifically, for Svelte 5 components that render both `<Canvas>` (for data lines/points) and `<Svg>` (for axes/rules) inside one `<Chart>`, what is the exact supported import split (`layerchart/svg` vs `layerchart/canvas` vs component subpaths), and does importing from those subpaths actually tree-shake unused Geo/Hierarchy/Calendar modules in Vite 6?
2. Vite 6 `build.lib.entry` with multiple ES entries + `cssCodeSplit: false`: Are there any known Rollup/Vite 6 issues with multiple named entries emitting stable entry filenames (`[name].js`) alongside shared hashed chunks (`chunks/[name]-[hash].mjs`) and a single `assetFileNames` CSS file when Svelte 5 (`@sveltejs/vite-plugin-svelte` 5.x) emits component CSS?
```

---

## 3. Pre-Execution Spikes (Run on Owner PC Before PR 3 Code)

After Gemini's report is verified and the owner gives `ENTER EXECUTE MODE`, run three short throwaway spikes (kept out of production code; results recorded in the PR 3 description):

| Spike | What it proves | Pass condition | Fallback if it fails |
|---|---|---|---|
| **S3-1 (v5 Pane API & Bug Guards)** | Read exact method signatures from `lightweight-charts@5.4.0` `dist/typings.d.ts`; mount 8 panes, mix `log` and `normal` right price scales, test `setStretchFactor`, remove pane 3 via `removePane(3)` alone (#1938), and call `setData()` on a candlestick pane while the crosshair sits on a candle after `clearCrosshairPosition()` (#2232). | Zero exceptions, exact visual pane order and independent scales, clean removal and redraw. | If #2232 still throws despite `clearCrosshairPosition()`, also clear pointer tracking / detach & re-attach crosshair listener around `setData()`; error boundary catches any residual library fault. |
| **S3-2 (16k Regular Draw Grid Perf)** | Feed 6 panes × 16,000 regular-grid slots (mixed 15m/1h/1d/1w + whitespace gaps + Min-Max half-slots) in Playwright Chromium at 1440 px. | First draw after response ≤ 150 ms; pointermove-to-readout ≤ 16 ms p95 (S3-G9). | Tighten grid floor from `(to - from) / (4 * viewport_px)` to `(to - from) / (2 * viewport_px)` (≤ 8,192 slots) while verifying ≤ 1 px linearity at 1440 px. |
| **S5 (Step F 7.4 — 200 Drawings on Log & Linear)** | Attach a prototype `ISeriesPrimitive` / `IPanePrimitive` using `PaneSlotHandle.timeToX(ms)` / `xToTime(px)` to render 200 mixed objects (at least 50 off-grid and 20 with `extend_right`: trend lines, date lines, ellipses, price ranges, labels) on pane 0, toggle `log` ↔ `linear`, hit-test, select, and drag an object across 30 pointermove frames. | S3-G9 limits still hold (`≤ 150 ms` draw, `≤ 16 ms` p95 pointermove); log/linear round-trip coordinate accuracy within 1 px across off-grid and `extend_right` objects. | Render static objects on a cached offscreen layer and live-redraw only the selected/dragged object, or cap interactive drag to the selected object (per Step F 7.4 fallback). |

---

## 4. Design Decisions & PR Split (5 Small PRs)

No `api/` file is touched in any PR. Every PR runs `pnpm --dir web test`, `pnpm --dir web exec tsc --noEmit`, `pnpm --dir web build:islands`, and the relevant Playwright specs + API guards (`test_perp_label_scope.py`), keeping CI green at every step.

### PR 1 — Governance (D-40), Epoch Bus Lift, ReadoutStrip Move, and Chart Theme

- **Scope:**
  1. Record **D-40** word-for-word from `governance-d39-d42-draft.md` into `process/context/decisions.md` and update `process/context/north-star.md`, unless Step 5 PR 3 already landed and recorded it (whichever of Step 3 PR 1 and Step 5 PR 3 lands first records D-40).
  2. Flip retirement-ledger row **T2** from `not built yet` to `open` in `process/context/retirement-ledger.md`.
  3. Move `web/components/pair-trading/shared/epoch-sync.ts` → `web/lib/quant/epoch-sync.ts`:
     - Keep all existing fields (`rangeMs`, `cursorMs`, `anchorMs`, `asofMs`) and integer UTC ms validation unchanged.
     - Add optional `brushMs?: readonly [number, number] | null` (validated with `checkMs` on both endpoints when non-null; omitted from snapshots until explicitly set so existing exact-match tests pass unchanged).
     - Add optional `source?: EpochSource` (`"pointer" | "keyboard" | "url" | \`island:${string}\``) as a 2nd argument to `set(change, source?)`; pass `source` to listeners only when defined so 1-arg callers/tests stay identical. Update `subscribeCursor(bus, handle, selfSource?)` so an island skips echoes matching its own `source`.
  4. Move `EpochSyncProvider.tsx` and `ReadoutStrip.tsx` to `web/components/quant/`. Leave 1-line re-exports at the three Pair Trading paths (`web/components/pair-trading/shared/{epoch-sync.ts, EpochSyncProvider.tsx, ReadoutStrip.tsx}`).
  5. Create `web/lib/chart-theme.ts` (Step 3 audit fix + Step Q Q-D3):
     - Exports `resolveChartTheme(palette: "paper" | "dusk")` and `subscribeChartTheme(onChange)` reading `data-palette` on `document.documentElement` via `MutationObserver`, returning background, panel, grid, axis, text, crosshair, marker, and 8 series hex colours matching `web/app/globals.css`'s Paper and Dusk plot tokens (`--an-bg`, `--an-grid`, `--an-axis`, `--an-ink-1..3`, `--series-1..8`).
- **New files:** `web/lib/quant/epoch-sync.ts`, `web/lib/chart-theme.ts`, `web/components/quant/EpochSyncProvider.tsx`, `web/components/quant/ReadoutStrip.tsx`, `web/lib/quant/__tests__/epoch-sync.test.ts`, `web/lib/__tests__/chart-theme.test.ts`.
- **Shared files touched:** `process/context/decisions.md`, `process/context/north-star.md`, `process/context/retirement-ledger.md`, `web/components/pair-trading/shared/{epoch-sync.ts, EpochSyncProvider.tsx, ReadoutStrip.tsx}`.

### PR 2 — Pure Quant Stack Data & Math Layer (No Chart Library Yet)

- **Scope:** Pure TypeScript modules under `web/lib/quant/` with 100% unit-testable contracts before adding `lightweight-charts`:
  1. `web/lib/quant/catalog-client.ts`:
     - Typed wrappers for `GET /api/catalog/series` (supporting `q`, `domain`, `family`, `vintage_class`, `limit`, `cursor`, and separate `ids` lookup ≤ 48) and `POST /api/catalog/query`.
     - Exact closed map of all 22 `ErrorCode` values (`api/models/catalog.py:60-64`) to plain-English UI messages; unwraps FastAPI `detail` object; never exposes raw codes or server trace text.
     - Single in-flight request coordinator (`AbortController` + monotonic `seq` number; ignores aborted or superseded responses; StrictMode-safe clean start).
  2. `web/lib/quant/stack/types.ts` + `web/lib/quant/stack/grid.ts`:
     - `PaneDef` (with optional `scaleMode?: "log" | "linear"` override for F-3), `SeriesDef`, and `DrawingLayerSlot` / `PaneSlotHandle` (`{ paneId, paneIndex, chart, primarySeries, scaleMode, timeframe, setInteractive, timeToX, xToTime, onViewChange }`).
     - `PaneSlotHandle` exposes **`timeToX(ms: number): number`** and **`xToTime(px: number): number`**, both exact for any time — including times between grid points, before the first bar, and after the last bar (`extend_right`). Both come from one pure module `web/lib/quant/stack/grid.ts` that maps `(gridOriginSec, gridStepSec, ms)` to a fractional logical index and interpolates/extrapolates via Lightweight Charts' `logicalToCoordinate` / `coordinateToLogical` between two neighbouring whole indices (avoiding `timeToCoordinate`'s `null` return for off-grid times). `onViewChange(cb)` fires on every change of visible range, plot size, grid step, or price scale mode.
  3. `web/lib/quant/stack/request.ts`:
     - Builds `CatalogQuery` JSON (`from_ms`, `to_ms`, clamped `viewport_px` 50–4096, `scope`, `as_of_ms`, `panes`).
     - Pure `shouldRefetch(visible, loaded)` predicate: returns `true` iff `visible` leaves `[loadedFromMs, loadedToMs]` OR any visible series has `decimation.method !== "none"` and `(visible.to - visible.from) <= 0.5 * (loadedToMs - loadedFromMs)`.
     - Ships `web/lib/quant/__tests__/catalog-openapi.json` (the `/openapi.json` slice for `GET /api/catalog/series`, `POST /api/catalog/query`, and their referenced schemas) plus a small zero-dependency schema validator `web/lib/quant/__tests__/openapi-check.ts` (no new npm package).
  4. `web/lib/quant/stack/response.ts`:
     - Exact `ms -> UTCTimestamp` (integer seconds) conversion.
     - **Linear draw grid (validation H-1, via `stack/grid.ts`):** `s_min` = the smallest distance between two drawn points of one series: `native_step_ms`, or `bucket_ms / 2` when decimated, over all series of the stack. `g_raw = (to_ms - from_ms) / (4 * viewport_px - 1)`. **`g` is the largest nice step that is not larger than `s_min` and not smaller than `g_raw`.** Nice steps: 3600, 7200, 10800, 14400, 21600, 28800, 43200 seconds and whole numbers of days. Is there none, then `s_min` rounded **down** to a whole second. Slots count from Monday 1970-01-05 00:00 UTC. Two points of one series are at least `g` apart, so they never share a slot. Only when `s_min < g_raw` (a caller that switched decimation off) does `g_raw`, rounded up to a whole second, win; then the points of one slot are merged: a line keeps the last one, a bar the first open, highest high, lowest low and last close. A slot is at most a quarter of a pixel wide in time, so a point stands less than one pixel from its true place, also when a week does not divide by `g`. The readout uses the true times. Snaps drawn points to grid slots (Min-Max pairs placed into the bucket's two half-slots in ascending time order), emits whitespace items for empty slots, inserts a whitespace item immediately before every `gap_flags[i] === true` point (never bridges gaps), converts null OHLC bars to whitespace, and sets `LineType.WithSteps` for non-OHLC lines.
     - **Weekly bars (Changed on 30-12-26):** preserves Monday 00:00 UTC alignment and flags the trailing `1w` bar as `isUnfinishedWeek` when its close (`ts_ms + 7 * 86_400_000`) is strictly after `referenceMs` (`as_of_ms ?? generated_at`).
     - **Pane health:** computes each pane's worst-state `ChartHealth` from its series for `<ChartStatus />`.
  5. `web/lib/quant/stack/readout.ts`:
     - Pure binary search (`lastAtOrBefore(timestampsMs, cursorMs)`) on **unsnapped** server arrays: returns exact index `i` with max `timestamps_ms[i] <= cursorMs` (or `null` before first point); never returns a point after `cursorMs` and never interpolates.
     - Formats values through `web/lib/format.ts` with unit suffix, UTC timestamp (`"YYYY-MM-DD HH:MM UTC"`) + device local cursor time, `as_of_dates[i]` (`"known YYYY-MM-DD HH:MM UTC"`), unfinished-week note when applicable, and staleness age phrase whenever `cursorMs - timestamps_ms[i] > 2 * native_step_ms`.
  6. `web/lib/quant/stack/markers.ts`:
     - Partitions `CatalogQueryResponse.markers`: `kind === "user"` fanned out to every pane; `change_point` and `event` routed strictly to their `ref_id`'s pane.
- **New files:** `web/lib/quant/{catalog-client.ts, stack/{types.ts, grid.ts, request.ts, response.ts, readout.ts, markers.ts}}`, `web/lib/quant/__tests__/{catalog-openapi.json, openapi-check.ts, catalog-client.test.ts, stack-grid.test.ts, stack-request.test.ts, stack-response.test.ts, readout.test.ts, markers.test.ts}`.
- **Shared files touched:** none outside `web/lib/quant/`.

### PR 3 — Lightweight Charts v5 Pin, `SyncedStack`, `BrushActions`, and Attribution NOTICE

- **Scope:** (Runs after Spikes S3-1, S3-2, S5 pass.)
  1. Pin exact `lightweight-charts` version (from Prompt 1, expected `5.4.0`) in `web/package.json` + `web/pnpm-lock.yaml`; add `web/public/licenses/lightweight-charts-NOTICE.txt`.
  2. Build `web/components/quant/SyncedStack.tsx`:
     - Dynamically imports `lightweight-charts` inside `useEffect` (`import("lightweight-charts")`), so Next.js code-splits it completely off routes without a stack (S3-G8).
     - Enforces limits: ≤ 8 panes, ≤ 6 series/pane, ≤ 24 total; minimum stack height so every pane stays ≥ 30 px readable.
     - One `createChart` with `CrosshairMode.Normal` and `attributionLogo: true`; applies live Paper/Dusk theme via `web/lib/chart-theme.ts`.
     - Per-pane `setStretchFactor(stretch)` and independent right price scales (`scaleMode` override or `SeriesMeta.default_scale`: `log` → logarithmic, others → normal with unit formatter). Zero horizontal reference lines or bands drawn by Step 3.
     - **Bug guards (Handover §19):** remove pane via `removePane(index)` only without removing its series first (#1938); clear crosshair before every `setData()` (#2232) and wrap chart mount in a React ErrorBoundary; no custom series (#2257); no live ticks (#2227).
     - **Data & zoom/pan lifecycle:** debounces visible-range change 250 ms; refetches only when `shouldRefetch` is true; keeps previous data rendered until response arrives; aborts superseded requests cleanly on rapid wheel/StrictMode remount.
     - **States & freshness:** preserves each pane's slot with clear non-raw phrases for `empty`, `unavailable`, `refused_mutable` (*"Not recorded as known on that date"*), `queued`/`failed`; renders `<ChartStatus />` per pane (added to `CHART_COMPONENT_FILES`).
     - **Crosshair, readout & keyboard:** pointer moves update `bus.set({ cursorMs }, "pointer")` at most once per rAF; readout updates via `ReadoutStrip`'s `textContent` ref with zero React renders per pointer move; focusable `role="application"` container with `aria-describedby` key hint, Left/Right stepping one bar of the fastest series, Home/End to range ends, and a hidden `aria-live="polite"` region announcing keyboard moves only.
     - **Markers & brush:** pane primitives draw vertical dashed lines for user markers (every pane) and `change_point`/`event` markers (own pane only), with labels in the readout, never cluttering the canvas. Shift+drag sets `brushMs` on the bus and renders a synced shaded window across all panes with `BrushActions`.
     - **F-3 drawing-layer slot:** exposes `paneSlots?: Record<string, (handle: PaneSlotHandle) => (() => void) | void>` passing `{ paneId, paneIndex, chart, primarySeries, scaleMode, timeframe, setInteractive, timeToX, xToTime, onViewChange }` so F-3 attaches/detaches `DrawingLayer` primitives per pane cleanly on mount, pane reorder, zoom/pan/resize, scale toggle, and unmount.
  3. Build `web/components/quant/BrushActions.tsx`:
     - Actions: `"Zoom to selection"` (sets `rangeMs` on bus), `"Clear"`, monitoring-only `"Open in workbench"` (`/workbench?...`), and workbench-only `"Event study"` / `"Backtest"` buttons shown **only** when their routes answer HTTP 200 on initial load (PT 8.8 rule).
- **New files:** `web/components/quant/{SyncedStack.tsx, BrushActions.tsx}`, `web/components/quant/__tests__/synced-stack.test.tsx`, `web/public/licenses/lightweight-charts-NOTICE.txt`.
- **Shared files touched:** `web/package.json`, `web/pnpm-lock.yaml`, `web/lib/__tests__/freshness-coverage-guard.test.ts`.

### PR 4 — `/workbench` Research Route, `SeriesPicker`, Nav Entry, Budget File, & E2E

- **Scope:**
  1. Build `web/components/quant/SeriesPicker.tsx`:
     - Queries `GET /api/catalog/series` with `q`, `domain`, `family`, `vintage_class` and filters `cadence` client-side (D2).
     - Displays each series' freshness state, `vintage_class`, and a visible `"may be revised"` badge on `mutable_warning` entries.
     - Resolves saved URL series ids in one batch call via `GET /api/catalog/series?ids=...` (R2), showing a clear notice for any id in `missing`.
  2. Build `web/app/workbench/page.tsx` + `web/app/workbench/workbench.css` (+ pure URL codec `web/lib/quant/workbench-url.ts`):
     - D-40 route (no directional labels, no backtest statistics, zero allowance added to `test_perp_label_scope.py`).
     - Header line: *"Research workspace: data and transforms, no signals."*
     - `<FreshnessStrip />` without `domain` (global freshness).
     - Pane controls: add/remove/reorder panes, stretch factor (0.5–4), log/linear toggle per pane, UTC `"As known on"` control (PT `AsofControl` pattern) setting `asofMs` on the bus (mutable series show `refused_mutable`).
     - Compact URL state: `panes` (base64url UTF-8 JSON, ≤ 2,048 bytes), `from`, `to`, `asof` (integer UTC ms). If serialized `panes` exceeds 2 KB, show a clear notice and keep state in memory without corrupting the URL. Plain-HTTP / Tailscale rule (F8): zero use of `crypto.subtle` or `navigator.clipboard` (any link-sharing control reads/selects the URL text without requiring secure-context clipboard APIs).
     - Compact attribution line linking `/licenses/lightweight-charts-NOTICE.txt` (keeping `web/app/layout.tsx` untouched).
     - Zero new datasets added (owner rule 30-12-26 "no double data"): `/workbench` reads exclusively from Step 2's `/api/catalog/*`.
     - Reserve stable min-heights on header/control strip/stack container so layout shift while loading is 0 px at 1440, 1024, and 375 px.
  3. Add one nav entry `{ href: "/workbench", label: "Workbench" }` directly after `"System"` in `web/components/shell/AppNav.tsx` (S34-Q4; stays there until Step Q Q-2).
  4. Register `/workbench` in `web/e2e/route-inventory.ts` and `web/e2e/freshness-all-pages.spec.ts` (`chartStatusSelectors`).
  5. Create `web/e2e/budgets/workbench.json` with targets (300 / 360 / 400 px) and measured values from the production build.
  6. Add `web/e2e/workbench.spec.ts` and `web/e2e/stack-sync.spec.ts` (importing `./test-base`, listed in `web/playwright.config.ts`).
- **New files:** `web/components/quant/SeriesPicker.tsx`, `web/lib/quant/workbench-url.ts`, `web/lib/quant/__tests__/workbench-url.test.ts`, `web/app/workbench/{page.tsx, workbench.css}`, `web/e2e/budgets/workbench.json`, `web/e2e/{workbench.spec.ts, stack-sync.spec.ts}`.
- **Shared files touched:** `web/components/shell/AppNav.tsx`, `web/e2e/route-inventory.ts`, `web/e2e/freshness-all-pages.spec.ts`, `web/playwright.config.ts`.

### PR 5 — Legacy Islands: Per-Layer Imports, Live Props, Cursor Bridge, and Route-Scoped Bundles

- **Scope:**
  1. **Per-layer LayerChart imports (S3-G6):** Convert all 8 root-importing islands (`comparison-lines`, `narrative-panel`, `onchain-overlay`, `onchain-panel`, `perp-pane`, `regime-panel`, `simple-lines`, `spread-chart`) to subpath imports (`layerchart/svg`, `layerchart/canvas`, exact subpaths per Prompt 2). Add `web/lib/__tests__/layerchart-imports-guard.test.ts` (fails red on any `from "layerchart"` or `from 'layerchart'` under `web/islands/`).
  2. **Live props (S3-G5):** Add `createLiveProps` + `{ update, setCursor }` to `mountSpreadChart`, `mountRegimePanel`, `mountPerpPane`, `mountNarrativePanel` in `web/islands/entry.js` (and in their route entries). Update `web/components/pairs/SpreadChart.tsx`, `web/components/regime/ComponentPanel.tsx`, and `web/components/perp/PerpWorkbench.tsx` to call `handle.update(next)` instead of unmounting/remounting on data refresh.
  3. **Cursor bridge (d.3):** Add `setCursor(epochMs | null)` on every non-PT island handle and `onCursor(epochMs | null)` callback (flushed at most once per rAF). For `panel-sync.svelte.js` islands (`/regime`, `/onchain`, `/perp`), convert at the boundary (`index -> gridDates[index] -> ms` out; `ms -> greatest index with gridDate <= ms` in) without rewriting `panel-sync.svelte.js` internals. Wire `EpochSyncProvider` on multi-island pages that share a cursor.
  4. **Route-scoped bundles (S3-G8):** Split `web/vite.islands.config.mjs` into named ES entries: `regime`, `onchain`, `perp`, `narrative`, `pairs`, `screener-lines`, `pair-trading`, plus thin compatibility entry `spread-chart` (re-exporting the non-PT mounts until Step C retires T1). Keep `cssCodeSplit: false` and hashed shared chunks (`chunks/[name]-[hash].mjs`). Add per-entry URL constants and loaders in `web/lib/island-loader.ts` and switch every route family's wrappers to its own loader.
  5. **Docs & ledger:** Flip **T1** to `open` (and record unused `narrative-panel.svelte`) in `process/context/retirement-ledger.md`; update `process/context/current-state.md` and `process/MASTER-PLAN.md` (P18) within D-12 size caps. Build the islands of `5f330572` once in a throwaway folder and record both baselines (`5f330572` and `b536e4cc`) in the PR 5 body and E2E test; S3-G8 passes when initial island JS transfer of `/regime`, `/perp`, `/onchain`, `/pairs/[a]/[b]`, and `/screener` is strictly lower than both baselines.
- **New files:** `web/islands/entries/{regime,onchain,perp,narrative,pairs,screener-lines}.js`, `web/lib/__tests__/layerchart-imports-guard.test.ts`, `web/components/{pairs,regime,perp}/__tests__/*live-props*.test.tsx`, `web/e2e/island-bundles.spec.ts` (or added to `stack-sync.spec.ts` + `playwright.config.ts`).
- **Shared files touched:** `web/vite.islands.config.mjs`, `web/lib/island-loader.ts`, `web/islands/entry.js`, `web/islands/*.svelte`, `web/components/{pairs/SpreadChart,regime/ComponentPanel,perp/PerpWorkbench,onchain/*,narrative/*,screener/*}.tsx`, `web/playwright.config.ts`, `process/context/{retirement-ledger,current-state}.md`, `process/MASTER-PLAN.md`.

---

## 5. Complete Proof List (Every Spec Rule & Hard Exit Gate)

Every requirement and exit gate (`S3-G1`–`S3-G11` plus 30-12-26 Step F hooks) has an automated test and a planted mistake that must fail red.

| Gate / Rule | PR | Test file & what it proves | Planted mistake that must fail red |
|---|---|---|---|
| **S3-G1** Bus + backward compat + echo guard (`(a)`) | PR 1 | `web/components/pair-trading/shared/__tests__/epoch-sync.test.ts` (unchanged) + `web/lib/quant/__tests__/epoch-sync.test.ts` (both import paths): integer UTC ms enforced on `brushMs`, `source` echo guard terminates feedback loop after 1 flush. | Remove integer check on `brushMs[1]` or drop `source` check → test fails red (loop exceeds 1 flush / float accepted). |
| **Chart Theme** Paper & Dusk (`Audit fix Q-D3`) | PR 1 | `web/lib/__tests__/chart-theme.test.ts`: Dusk resolves dark plot ground `#1d1b18` matching `globals.css`; toggling `data-palette` fires subscriber once with new colours. | Return Paper `#fffdf8` under `data-palette="dusk"` → assertion fails red. |
| **S3-G2** Request / response / linear draw grid / gaps / OHLC / step lines (`(b)`) | PR 2, PR 4 | `web/lib/quant/__tests__/stack-request.test.ts` (validates every generated request against `web/lib/quant/__tests__/catalog-openapi.json` via zero-dependency `openapi-check.ts`, and verifies `scope` `"monitoring"` / `"research"` passes through unchanged) + `web/e2e/workbench.spec.ts` (fetches `/openapi.json` from the running test API and asserts its catalog slice equals `catalog-openapi.json`, failing red with the renewal command on drift) + `stack-response.test.ts` (500 random ranges: every grid slot is a whole second, equally spaced from Monday `1970-01-05 00:00 UTC`, no two points of one series share a slot, at most `4 * viewport_px` slots, every series keeps its number of points, pan-invariant slot timestamps, linear x within 1 px at 1440 px over gaps, weekly points & Min-Max pairs; whitespace before every `gap_flags=true`; null OHLC → whitespace; `LineType.WithSteps` on non-OHLC). | Rounding up `g`, drop whitespace before a `gap_flags=true` bar, hardcode `scope: "research"` when caller asks `"monitoring"`, set grid origin to `from_ms`, or drift `catalog-openapi.json` → fails red. |
| **Drawing layer coordinates** (`Changed 30-12-26`, F-3 `PaneSlotHandle`) | PR 2, PR 3 | `web/lib/quant/__tests__/stack-grid.test.ts` + `synced-stack.test.tsx`: 500 seeded times (between grid points, 10 years before first bar, 1 year after last bar) at three zoom levels: `xToTime(timeToX(t))` within 1 px; the same line after zooming in and out stands on the same dates; `onViewChange` fires on range, resize, grid, and scale changes. | Replace `timeToX(t)` with Lightweight Charts' `timeToCoordinate(t)` → off-grid & `extend_right` cases return `null` and fail red. |
| **Weekly bars & unfinished week** (`Changed 30-12-26`) | PR 2, PR 3 | `web/lib/quant/__tests__/stack-response.test.ts` + `readout.test.ts`: Monday 00:00 UTC weekly bar stamps preserved; trailing week with `ts + 7d > refMs` flagged `isUnfinishedWeek` and labelled in readout. | Mark a closed Monday–Sunday week as unfinished, or omit the flag on a Wednesday partial week → fails red. |
| **ErrorCode closed map & abort safety** (`(b) Data flow`, `R7`) | PR 2 | `web/lib/quant/__tests__/catalog-client.test.ts`: all 22 `ErrorCode` values map to non-raw sentences; superseded response (out-of-order promise resolution) is ignored; aborted request throws no unhandled error. | Remove 1 `ErrorCode` entry or let slower earlier promise overwrite newer state → fails red. |
| **S3-G3** Readout anti-lookahead (`(b) Crosshair & readout`) | PR 2 | `web/lib/quant/__tests__/readout.test.ts` (500 seeded random cases across irregular cadences & gaps): for cursor `c`, returns max `t <= c` with matching `as_of_dates[i]`, never `t > c`, never interpolated value, shows staleness age when `c - t > 2 * native_step_ms`. | Change `<=` to nearest-neighbour lookup (picking `t > c` when closer) → property test fails red. |
| **Markers routing & no-canvas clutter** (`(b) Markers`) | PR 2, PR 3 | `web/lib/quant/__tests__/markers.test.ts` + `synced-stack.test.tsx`: `user` markers appear on every pane; `change_point`/`event` appear only on `ref_id`'s pane; labels rendered in readout, not as text on canvas. | Broadcast a `change_point` marker to all panes → fails red. |
| **v5 bug guards (#1938, #2232) & F-3 `paneSlots`** (`(b)`, `Changed 30-12-26`) | PR 3 | `web/components/quant/__tests__/synced-stack.test.tsx`: pane removal calls `removePane` without `removeSeries` first (#1938); `setData()` calls `clearCrosshairPosition()` first (#2232); ErrorBoundary catches simulated library throw; `paneSlots` mounts/unmounts cleanly on log/linear scale switch; `refused_mutable`/`empty`/`unavailable` keep pane slot with fixed text. | Call `removeSeries` before `removePane`, or omit `clearCrosshairPosition()` before `setData()` → mock spy assertion fails red. |
| **Brush & feature-detected links** (`(b) Brush`, PT 8.8) | PR 3, PR 4 | `synced-stack.test.tsx` + `workbench.spec.ts`: Shift+drag sets `brushMs`; "Zoom to selection" updates `rangeMs`; "Event study"/"Backtest" buttons stay hidden when `/backtest` / `/research/event-study` return 404. | Show "Backtest" button when route returns 404 → fails red. |
| **S3-G4** Sync E2E (`(b)`) | PR 4 | `web/e2e/stack-sync.spec.ts` (6 panes: 15m OHLC + 1h funding + 1d on-chain + 1w macro): pointer move aligns crosshair within ±1 px across all 6 panes at 1440 px; readout matches fixture; zoom in sends 1 refetch honouring `native_points`; 1-bucket pan sends 0 requests; 20 rapid wheel steps yield ≤ 2 answered requests and last range wins; refetch with pointer resting on candle throws 0 errors and keeps stack drawn. | Remove 250 ms debounce or remove abort sequence check → rapid wheel request count / final range assertion fails red. |
| **Workbench URL, picker, as-of & budget** (`(c)`, `D-51`) | PR 4 | `web/lib/quant/__tests__/workbench-url.test.ts` + `web/e2e/workbench.spec.ts`: URL round-trips `panes`/`from`/`to`/`asof`; > 2 KB shows notice and keeps state in memory; `asof` makes mutable series show `"Not recorded as known on that date"`; `SeriesPicker` filters `q`/`domain`/`family`/`vintage_class`/`cadence` and tags `mutable_warning` with `"may be revised"`; first-screen top within `web/e2e/budgets/workbench.json` at 1440/1024/375 px with 0 px shift. | Drop `mutable_warning` tag or exceed budget by > 4 px → fails red. |
| **S3-G5** Live props & zoom survival (`(d) 1`) | PR 5 | Wrapper unit tests (`SpreadChart`, `ComponentPanel`, `PerpWorkbench`, `BasketAttentionChart`/`MindshareTab`) + E2E refresh checks on `/regime`, `/perp`, `/narrative`, `/pairs/[a]/[b]`: 0 unmount calls on data refresh; user zoom range survives refresh. | Restore unmount/remount in `ComponentPanel.tsx` `useEffect` → unmount count > 0 and zoom reset fail red. |
| **Cursor bridge** (`(d) 3`) | PR 5 | Island unit tests + E2E check: `setCursor(ms)` and `onCursor(ms)` convert `index <-> gridDates[index]` accurately at boundary, at most 1 flush per rAF, zero loop. | Omit `source` echo guard or round to future date `gridDate > ms` → fails red. |
| **S3-G6** Per-layer LayerChart imports (`(d) 2`) | PR 5 | `web/lib/__tests__/layerchart-imports-guard.test.ts`: 0 root `from "layerchart"` imports under `web/islands/`. | Plant `import { Chart } from "layerchart";` in a temp fixture → guard fails red. |
| **S3-G7** Freshness & ChartStatus (`(c)`, `F9`) | PR 3, PR 4 | `web/lib/__tests__/freshness-coverage-guard.test.ts` + `web/e2e/freshness-all-pages.spec.ts`: `/workbench` mounts `<FreshnessStrip />` and `<ChartStatus />` per pane, Brussels clock visible, 0 console/page errors, loopback-only. | Remove `<FreshnessStrip />` from `web/app/workbench/page.tsx` or `<ChartStatus />` from `SyncedStack.tsx` → guard fails red. |
| **S3-G8** Route-scoped bundles (`(b)`, `(d) 4`) | PR 4, PR 5 | Build size report (measuring both `5f330572` built in a throwaway folder and `b536e4cc`) + Playwright network log assertion: routes without a stack fetch 0 `lightweight-charts` chunks; each non-PT page fetches only its own island entry (+ hashed shared chunks), never another route's entry; initial island JS transfer of `/regime`, `/perp`, `/onchain`, `/pairs/[a]/[b]`, and `/screener` is lower than **both** `5f330572` and `b536e4cc`. | Statically import `lightweight-charts` in `AppNav.tsx` or load `spread-chart.js` on `/regime` → network assertion fails red. |
| **S3-G9** Performance (`(b)`, `S5`) | PR 4 | `web/e2e/stack-sync.spec.ts` perf probe (6 panes × 3,200 points at 1,600 px in CI Chromium): first draw after response ≤ 150 ms; pointermove-to-readout ≤ 16 ms p95; 0 React re-renders during pointer sweep. | Trigger `setState` on every `pointermove` → render-count / 16 ms p95 check fails red. |
| **S3-G10** Licence, D-33/D-40 scope, route inventory, axe | PR 3, PR 4 | `lightweight-charts` exact Apache-2.0 pin + `web/public/licenses/lightweight-charts-NOTICE.txt` + `attributionLogo: true`; `api/tests/tooling_guards/test_perp_label_scope.py` unchanged and green; `route-inventory-guard.test.ts` green; `e2e-inventory-guard.test.ts` green; axe check in `workbench.spec.ts`: 0 serious/critical in Paper and Dusk; `contrast.spec.ts` green on `/workbench`. | Add `"bullish"` to `web/app/workbench/page.tsx` → `test_perp_label_scope.py` fails red; omit `/workbench` from `route-inventory.ts` → `route-inventory-guard.test.ts` fails red. |
| **S3-G11** Zero regressions & zero API edits | All PRs | Full `pnpm --dir web test`, `tsc --noEmit`, `build:islands`, full Playwright suite (`COMPARISON_E2E=1` + isolated), full API pytest suite; `git diff origin/main -- api/` empty. | Any API file diff or dropped test count fails CI/review gate. |

---

## 6. Out of Scope (Explicit Non-Goals)

- Transform dock UI, site-wide Quant Mode toggle/keymap/command palette, `/api/workspaces` (Step 4).
- Drawing tools UI (trend line / ellipse / text creation), drawing JSONL store (`observations/drawings/`), and `/btc-war-room` page (slices F-2 and F-3; Step 3 delivers only Spike S5 + `paneSlots` hook + log/linear override + weekly bar marker).
- Backtesting or event-study engines (Steps 5–6); WebSockets/streaming; trading/order UI; directional labels, scores, ranks, or return statistics anywhere on `/workbench`.
- Any edit under `api/` or `web/app/layout.tsx`; rewriting `panel-sync.svelte.js` internals; replacing LayerChart on existing pages.

---

## 7. Risks, Resource Impact (7.9 GB PC), and Rollback

- **Live PC memory & CPU (7.9 GB):** Zero Python dependencies added; `api/` untouched; `lightweight-charts` is browser-side only and dynamically imported on stack routes only; regular draw grid caps slots at `4 * viewport_px` (≤ 16,384); single in-flight catalog request per stack prevents request pile-ups on the API.
- **Zero breakage to existing pages:** Pair Trading keeps 1-line re-exports (**T2**) so zero Pair Trading components break; `spread-chart.js` stays as a thin compatibility entry (**T1**) while wrappers migrate to per-route entries.
- **Rollback:** Every PR is independently revertible (`git revert`) with no schema migration, no stored data changes, and no API changes.

---

## 8. Repairs r1 (after Claude's check of `12d84142`)

| Finding | Action | Where updated |
|---|---|---|
| F1 (High) — `PaneSlotHandle` coordinate mapping | Taken in full: added `timeToX(ms)`, `xToTime(px)`, `onViewChange(cb)` via pure `stack/grid.ts`, 500-seed drawing-layer proof row, and S5 off-grid + `extend_right` requirement | §3 S5, §4 PR 2 item 2 & PR 3, §5 Drawing layer row |
| F2 (High) — whole-second grid step & fixed origin | Taken in full: `g` rounded up to whole seconds / day-divisor (≥ 1 h) / whole days from fixed origin Monday `1970-01-05 00:00 UTC`; explained why rounding up keeps `<= 4 * viewport_px` slots; added 500-range proof + `origin = from_ms` planted mistake | §4 PR 2 item 4, §5 S3-G2 row |
| F3 (Medium) — S3-G2 OpenAPI check in web CI | Taken in full: committed `web/lib/quant/__tests__/catalog-openapi.json` + zero-dependency `openapi-check.ts`; `workbench.spec.ts` asserts parity with live `/openapi.json` | §1 D1, §4 PR 2 item 3, §5 S3-G2 row |
| F4 (Medium) — S3-G8 baseline `5f330572` | Taken in full: PR 5 builds `5f330572` islands in a throwaway folder and requires lower JS transfer than both `5f330572` and `b536e4cc` on all 5 routes | §4 PR 5 item 5, §5 S3-G8 row |
| F5 (Low) — Gemini Prompt 1 version & signatures | Taken in full: removed version & API-signature questions (5.4.0 confirmed on npm; signatures read from `dist/typings.d.ts` in S3-1); kept licence/logo, issues #1938/#2227/#2232/#2257, 16k grid, and S5 primitives | §2 Prompt 1, §3 S3-1 |
| F6 (Low) — D-40 double recording with Step 5 | Taken in full: recorded by whichever of Step 3 PR 1 and Step 5 PR 3 lands first | Header, §4 PR 1 item 1 |
| R1 (High, r2) — rounding `g` up collides decimated points | Taken word-for-word from `step-3-plan-check-r2_30-12-26.md`: `g` is the largest nice step `<= s_min` and `>= g_raw` (else `s_min` rounded down to a whole second), removed "weekly bars always lie exactly on a slot", added 3 assertions and rounding-up planted mistake to `stack-response.test.ts` | §4 PR 2 item 4, §5 S3-G2 row |

## 9. Validate Contract

- **Status:** `Gate: PENDING` (r1 findings F1–F6 repaired; awaiting Claude's r2 check).
- **Owner approval required before execution:** Gemini Deep Research reports for Prompts 1 & 2 checked → Claude `Gate: PASS` → owner `ENTER EXECUTE MODE`.
