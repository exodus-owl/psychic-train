---
name: plan:step-1-lakehouse
description: "Step 1 of the big upgrade plus MF-1b: a bitemporal DuckLake store on DuckDB 2.0.1 (catalog spec 1.0), full FRED vintages, deep bars, daily snapshots, Hyperliquid universe, perp mirror, the MF-1a archives and full funding history, a research worker and a zero-lookahead canary. Six PRs, everything off by default."
date: 26-12-26
status: Gate PASS (r2) and ENTER EXECUTE MODE 26-12-26; PR 1 built, in review
metadata:
  node_type: memory
  type: plan
---

# Step 1 + MF-1b: bitemporal lakehouse - PLAN

**Date**: 26-12-26
**Status**: check r1 was CONDITIONAL; repaired (see Repairs r1); waits for check r2 (D-53) and the outside review, then ENTER EXECUTE MODE
**Complexity**: COMPLEX (six PRs in order, four new collectors, one new process, two new database openers)

Spec: `process/research/specs/step-01-bitemporal-lakehouse-spec.md` (spec branches, `000fc63d`), called "S1" below. MF-1b: `momentum-factor_SPEC_14-12-26.md` sections 4, 15 and 18, called "MF". Decision: D-39 (approved 21-12-26). The spec holds the exact schema, rules W1 to W6, read rules and gates G1 to G13. This plan does not repeat them; it fixes the order, the open points and the differences.

## Overview

Every page today stores the latest value and forgets what it said before. A backtest on such data sees corrections that nobody knew at the time. Step 1 adds one store where each value carries two times: when it happened and when it became known. No page reads it yet. Everything ships turned off, and the owner turns it on.

## Scope

In: S1 sections (a) to (e), addendum A3 datasets `lake_hl_perp_bars`, `lake_hl_funding_all`, `lake_hl_ctx_hourly` (lake side, equities DEX `xyz` included) and `lake_xv_binance_usdm`.
Out: the DuckDB pin (own PR first), Step V's V-0 data (A3-8: own plan beside PR 5 and PR 6), any reader route (Step 2), every S1 non-goal, and AC-MF-35 (it counts decisions of the MF-4 report, which does not exist yet). The feed `coinbase_volume` is not archived (owner 26-12-26, PR #372).

## Facts checked for this plan (26-12-26)

Probes ran in a throwaway folder with a private `extension_directory`; nothing was installed on the PC.

| # | Fact | Consequence |
|---|---|---|
| F1 | DuckDB 2.0.1 accepts `DUCKLAKE_VERSION '1.0'`, `META_BUSY_TIMEOUT 15000` and `META_JOURNAL_MODE 'WAL'` in one ATTACH; `lake.options()` gives `version 1.0` and `data_inlining_row_limit 0`; the catalog stays in WAL | Three S1 spikes closed. That the timeout value reaches SQLite is not proven; M2's lock stays the guard |
| F2 | DuckDB 1.5.6 opens and counts that catalog read-only | The way back of S1 F9 works |
| F3 | DuckLake enforces NOT NULL and refuses PRIMARY KEY and CHECK. A one-row insert writes a Parquet file. READ_ONLY refuses writes. `allow_extension_repositories = 'forbidden'` works after LOAD | As S1 assumed; uniqueness stays in `catalog_store` |
| F4 | `sqlite_version()` does not exist in the 2.0.1 extension | Drop that check; record `extension_version` from `duckdb_extensions()` (there the SQLite extension is named `sqlite_scanner`) in `ingest_runs.meta_json` |
| F5 | M6 on this PC, 10 minutes, two processes: 569 commits and 2,804 reads, 0 errors, no read went back; commit p95 0.10 s, read p95 0.03 s, largest WAL 0.08 MB | M6 passed |
| F6 | The MF-1a bar archive (57 MB) loaded with W2's comparison, 1 thread, 512 MB, 200,000 rows a commit: 2,139,023 candles, 10,637,604 rows, 3,415 series, 102 s, peak memory 293 MB, slowest commit 2.8 s, 87 MB in 1,275 files; merging took 9 s and left 77 files, 127 MB | Storage budget holds. Peak memory is above MF's 150 MB (P9). The two sizes are kept as measured; the larger one counts |
| F7 | One 1h series (5,114 rows) reads in 0.43 s from the merged lake | Good enough for the worker; Step 2 sets page budgets |
| F8 | Archive lines are not all data: each run also stores a `{"type":"meta"}` answer (a dict), and 243 candle answers are empty lists | Ingest goes by `request.type`, never by position |
| F9 | Funding `time` is the payment, at the end of its period, with milliseconds of jitter (`1797278400045` = 20:00:00.045 for the period 19:00 to 20:00; so far 0 to 112 ms late, never early) | Rule P13 |
| F10 | Hyperliquid paid more than 0.5 %/hour before the cap change: OM -0.0132 (13-02-2026), CANTO 0.0104 (12-08-2024), IP -0.0055 (29-06-2026). PNUT hit exactly -0.005 on 16-12-2026 | S1 A3-1 and MF 4.2 ("above 0.005 raises") would stop the full backfill (P5) |
| F11 | All 58 delisted coins still return daily candles to their last day; LOOM funding starts 28-09-2023 | Delisted coins join the funding backfill |
| F12 | The hourly context archive holds `marginTables` and `marginTableId` | Dated margin tiers need no new call |
| F13 | `audit_batch(dataset_id, df, ctx)` is in `api/data/reliability/audit.py:531`; the supervisor opens `audit_run` around each handler. `test_audit_coverage_guard.py` exempts the MF-1a archives and `direction_option_marks` with "the lake audits on ingest (Step 1)" | The lake writer calls it; the guard rows change in PR 2, PR 3, PR 5 and PR 6 |
| F14 | Pins on main: 7 SQLite openers, 2 DuckDB openers (`test_p0_guards.py:146-147`); the `research_lake` set (`test_hl_archive.py:262`); dataset ids (`test_p1a_dataset_specs.py`, `test_p1b_dataset_specs.py`) | Each PR moves its own pins |
| F15 | `C:` has 13 GB free of 119 GB; the PC has 8 GB of memory | P10 |
| F16 | `ci.yml` runs pytest in two shards with `-n auto`; there is no `timing` marker | PR 1 adds the marker and its own `-n 0` step |
| F17 | `hl_archive`'s weight bucket and `HEAVY_LOCK` are objects inside one process (`threading.Lock`, `hl_archive.py:95, 150`) | A separate program would share neither: P7 |
| F18 | Binance USD-M `fundingInfo` (26-12-26): of 854 symbols 465 pay every 4 h, 376 every 8 h, 13 every hour | One `8h` series per symbol (S1 A3-7) is wrong for more than half: P14 |
| F19 | `deploy/migrate-data-root.ps1:38-61` refuses while a `mysite-*` task runs or a port listens. It copies from the old repo places to the data root (`cache`, `htf`, `htf-budget`, `direction`, two files). `lake/`, `archive/` and `state/` were never in those places | S1 (c) N5 answered: P15 |

## Decisions taken in this plan (owner may override before EXECUTE)

| # | Decision | Why |
|---|---|---|
| P1 | Six PRs, each off by default and mergeable alone (table below) | One PR would be too large to review on one exact head |
| P2 | **MF-1b is a separate dataset `lake_archive_ingest`** (no provider call, disabled by default). It reads finished archive files and writes the lake. The three capture jobs do not change. **Cadence:** `crypto_24x7`, checked every 15 minutes, late after 2 hours. No new file: it ends without opening the lake or taking a lock. No `upstream_ids`: a failed capture must not block what other captures stored. It tries `HEAVY_LOCK` for at most 60 s, else retries in 5 minutes; works at most 10 minutes, commits in parts and resumes from its cursor | Capture must never fail because of the lake: a missed context hour is lost for good. Differs from S1's sync log ("gain lake ingest"). Funding is captured from :35 for about 16 minutes, so the 16:00 data can be in the lake before 17:00 (MF 4.6). PR 5 measures it; AC-MF-35 judges it in MF-4 |
| P3 | **Live or backfill is decided by origin, then by time.** (a) Go-live = start of the first `lake_archive_ingest` run, stored once. (b) Files of the three capture jobs are read per dataset in order of `received_at_utc`: answers from before go-live give `backfill` rows, later answers live rows. (c) `first_live_mirror` = the earliest event of the first live commit that adds a key the lake did not hold; set once, never moved. A live correction of a backfilled key does not set it. (d) Rows from a backfill (`lake_hl_funding_backfill`, `lake_backfill_ohlcv.py`, Binance bulk files) are `backfill` when the event is before `first_live_mirror` (before go-live when the series has none), whenever they were fetched. At or after it, `lake_backfill_ohlcv.py` refuses them (S1 b2); the other two write them as live rows and count them as `late_backfill` (S1 b5's rule). (e) Every row, `backfill` too, has the commit time as `knowledge_ts_utc` (W6), never `received_at_utc` | Finding F-1: with a time rule alone, 2023 funding fetched after go-live would count as live, be invisible to every backtest and block all later backfills |
| P4 | A bar enters the lake only if `t + step + 60 s <= received_at_utc`. `T` is not used. A bar inside the margin comes with the next answer | Finding F-3: `T` is 1 ms before the close. The 60 s also cover an answer that left the venue just before the close; it is the same margin as read rule 4 |
| P5 | Funding is stored as received. A **live** rate above the cap of its date gets `quality_flag = 'provider_flagged'` and keeps its value; a **backfilled** one keeps `backfill` and its hour goes to `meta_json.over_cap` (B7). The run goes on. Cap: 0.04 until the first proven 0.005 cap (16-12-2026 18:00 UTC), 0.005 after it | F10; H1 judged 26-12-26, text now in S1 A3-1 (`570e221e`). The backfill half is newer than the judgement: the reviewer confirms it |
| P6 | **W2** loads stored rows within the batch's own event range and compares with the row of the greatest `knowledge_ts_utc`. **W3** (only for full-history answers: b1, b3, b4) loads every stored date from the first date of the answer on, **without an upper limit**, so a withdrawn newest date is seen. Backfills are sorted by series and time, in parts of at most 200,000 rows | F6 was measured this way; finding F-3 |
| P7 | **The full funding backfill is a second capture dataset, `lake_hl_funding_backfill`**, inside `mysite-api`, not a separate program. It only writes archive files in its own folder; `lake_archive_ingest` loads them. All listed and delisted names; the end of each name is the first event already archived; a name that is delisted later is fetched once more to its last payment. Same weight bucket and `HEAVY_LOCK` as the captures (AC-MF-2), write-once files with sha256 (AC-MF-3). It works 00:30 to 07:30 local time, 10 minutes, then 5 minutes pause so that captures get their turn; resumes from its cursor and ends itself. About 8 nights with the PC on | F17: a separate program would use its own limit beside the captures' 300 a minute. The own folder is the origin mark of P3 |
| P8 | `lake_xv_binance_usdm` reads `data.binance.vision` for the past and `fapi` for the newest days. The two must agree on 20 overlapping days, else `venue-mismatch` and no write | The bulk files keep delisted symbols (MF spike) and their terms allow personal backtests |
| P9 | Memory limit for a lake job: 300 MB peak, measured in PR 5, one heavy job at a time through `hl_archive.HEAVY_LOCK`, held at most 10 minutes (captures wait up to 25), deferred below 512 MB free | F6 measured 293 MB with pandas-free Arrow batches. MF's 150 MB is kept for fetch jobs |
| P10 | Lake jobs refuse to start with `low-disk` (status `warning`) when the data disk has less than 3 GB free. Captures are not touched | F15. A full disk would also stop the captures that cannot be repeated |
| P11 | Lake timestamps are read through Arrow or `.df()`, never `fetchall()` | S1 audit fixes; also keeps the pin PR's rule |
| P12 | D-39 is recorded in `decisions.md` and moved in `north-star.md` by PR 1 | "Every build PR" rule |
| P13 | **Funding time.** `payment_hour` = `time` rounded to the **nearest** hour; more than 60 s away from it: `provider_flagged` when live, listed in `meta_json` when backfilled (B7). `event_ts_utc = payment_hour - period`, the period open (Hyperliquid 1 h). A payment before 2023-06-08 is spread over the hours of its period | Finding F-2: rounding down would store the period one hour late, and an answer a few ms early would store it one hour too early (lookahead) |
| P14 | **Binance funding by its real period.** Each payment goes to `funding:binance-usdm:<SYM>:{1h,4h,8h}:rate` for the period it paid, with `event_ts_utc = payment_hour - period`. The period comes from the bulk file's interval column when present (the builder confirms the column), else from the distance to the previous payment. Unknown: no row, counted | F18. The three intervals are already in the `series_id` grammar. **Differs from S1 A3-7; agy judges it in check r2** |
| P15 | No lake lock check in `migrate-data-root.ps1`. `deploy/README.md` gets the steps for moving a data root that holds a lake: stop all tasks, copy `lake/`, `archive/` and `state/` too, attach (step 2) | F19: the script never copies a lake |

## The six PRs

| PR | Content | Gates |
|---|---|---|
| 1 Core | `catalog_store.py` (bootstrap, attach, writer lock, lake gate M7, `append_batch`, `as_of`, `latest`, `legacy_views`, `normalize_instrument`), `install_duckdb_extensions.py`, one CI install step, `timing` marker and step, lake guard, canary, D-39 | G1, G2, G8 (lock, gate), G9, G10 |
| 2 Existing feeds | `lake_ingest.py`, `hl_universe_adapter.py`; datasets `lake_ohlcv_mirror`, `lake_snapshot_archive`, `lake_hl_universe`, `lake_perp_mirror`, `lake_maintenance` | G4, G5, G6, G6b, G8 (maintenance), G11 |
| 3 FRED | `fred_alfred_adapter.py`, `set-fred-key.ps1`, key load in `start-api.ps1`, the notice in `web/app/layout.tsx`; dataset `lake_fred_alfred` | G3, G12 |
| 4 Worker | `experiments_queue.py`, `research_worker.py`, start and register scripts, systemd unit, `lake_soak.py` | G7 |
| 5 MF-1b | `lake_archive_ingest`, `lake_hl_funding_backfill`, `lake_backfill_ohlcv.py` | G4b, AC-MF-2 and 3 (built in MF-1a, here for the backfill), 4 (with P5), 5, 6 |
| 6 Binance | `binance_usdm_xv_adapter.py`, dataset `lake_xv_binance_usdm` | P8, P14, AC-MF-5 for the new series |

PR 2 needs PR 1. PR 3, 4 and 5 need PR 2. PR 6 needs PR 5. After PR 6: the owner's switch-on, then G13 and AC-MF-7.

## Touchpoints

- **New:** the files in the table above; tests as named in S1 (e), plus `api/tests/data/test_lake_archive_ingest.py`, `test_hl_funding_backfill.py`, `test_binance_usdm_xv.py`.
- **Changed:** `api/data/dataset_registry.py`, `api/data/supervisor_adapters.py` (`build_default_handlers`), `api/tests/tooling_guards/{test_freshness_coverage_guards,test_p0_guards,test_audit_coverage_guard}.py`, the dataset pins of F14, `test_cache_split_roots.py`, `api/pyproject.toml` (marker only), `.github/workflows/ci.yml`, `deploy/start-api.ps1`, `deploy/README.md`, `api/scripts/BOOTSTRAP.md`, `web/app/layout.tsx`.
- **Docs per PR:** `current-state.md`, `MASTER-PLAN.md` (P18), within the D-12 sizes. PR 1 also `decisions.md` and `north-star.md`.
- **Untouched:** the S1 "Strictly untouched" list, and the MF-1a capture modules `hl_archive.py`, `hl_perp_bars_adapter.py`, `hl_funding_all_adapter.py`, `hl_ctx_hourly_adapter.py`.

## Blast Radius

- With every lake dataset off (default), no lake, queue or new archive file is opened (G11). A merge changes no page and no running job.
- When on: up to nine more supervisor datasets share the four job threads of `mysite-api`. Limits: 1 DuckDB thread, 512 MB, one heavy job at a time, disk stop (P10).
- `web/app/layout.tsx` changes every page by one line (PR 3).
- **Shared files with Antigravity:** E-1 PR 2 changes `api/pyproject.toml`; E-1 PR 3 changes `ci.yml`. PR 1 changes both. Only one of them may be open at a time: PR 1 opens after E-1 PR 2 has merged, and E-1 PR 3 and PR 1 agree on the order in MASTER-PLAN before either opens.
- Way back: turn the datasets off, or delete `lake/`. The archives stay and can fill a new lake.

## Implementation Checklist (failing test first, one commit each)

**Step zero (before PR 1 code; results go into the PR text)**
1. On merged DuckDB 2.0.1, repeat F1 to F3 against the locked version.
2. Data-root move: copy a lake to another path and attach it. Record whether `OVERRIDE_DATA_PATH` is needed on every attach.
3. Orphan delete on Windows with `dry_run`, then for real, with a trailing `/`.
4. Time of `audit_batch` for 3,415 series of one batch. Above 30 s, group series of the same class in one call, still with one verdict per series, and record it.

**PR 1 Core**
5. Guard tests first: opener lists (8 SQLite with `catalog_store.py`, 3 DuckDB; the ninth SQLite opener comes with PR 4), no `INSTALL` at runtime, no `AUTOMATIC_MIGRATION` or `ducklake_default_version`, no lake write outside `catalog_store.py`; each red on a planted file.
6. `install_duckdb_extensions.py`, the CI step, the `timing` marker and its `-n 0` step.
7. Bootstrap, attach, version check, writer lock (killed child process frees it), lake gate.
8. `normalize_instrument` and the `series_id` rules, including `8h` and `xyz:AAPL` to `xyz.AAPL`.
9. `append_batch` with W1 to W6, `audit_batch`, cut-off answer, moving window, W3 with a withdrawn **newest** date (P6); then `as_of`, `latest`, `legacy_views`. Legacy-view connections set `enable_external_file_cache=false`; one test rewrites a file in place.
10. The canary with N1 to N5 red as specified. Record D-39.

**PR 2 Existing feeds**
11. OHLCV mirror with gaps. 12. Snapshot archive and `first_seen_audit`. 13. Universe adapter, with `margin_table_id` (F12, if agy approves H4). 14. Perp mirror. 15. Maintenance, disk stop, 14 backups. 16. Registry rows, handlers, audit guard rows, rollback test G11.

**PR 3 FRED**
17. Recorded fixtures and the vintage pull with stitch, retraction, `count` and pacing tests. 18. The two PLAN VERIFY probes of S1 b1 with the owner's key; without a key they are marked open and the dataset stays off. 19. Key script, notice line and its test.

**PR 4 Worker**
20. Queue with leases (fake clock), then the worker with `lake_probe` and `canary_selftest`. 21. Start and register scripts, systemd unit, isolation guard, `lake_soak.py`.

**PR 5 MF-1b**
22. Archive reader: by request type (F8), closed bars only (P4, tests at 1 ms before and 59 s after the close), sha256 checked, a damaged file is reported and skipped. 23. Bars, funding (P5, P13; tests with the payment 45 ms late and 10 ms early) and contexts, with P3 (tests: 2023 funding fetched after go-live is `backfill` and visible under `exchange_close`; a live correction does not move `first_live_mirror`; a kill between two files). 24. BTC and ETH agree with the b2 and b5 series. 25. `lake_backfill_ohlcv.py`; like `lake_soak.py` and the worker's commands it calls `cache.require_single_root()` first and joins `test_cache_split_roots.py`. 26. `lake_hl_funding_backfill` with fake clock: shared bucket at most 300 in any 60 s together with a capture, pause, night window, kill and resume, delisted names. 27. Load a copy of the real archive in a scratch data root on the PC; record rows, size, time and memory against F6.

**PR 6 Binance**
28. Bulk and REST readers, checksum check, overlap check (P8), delisted symbols, funding with periods of 1, 4 and 8 h and a symbol that changes its period (P14).

## Public Contracts

- Python, for later steps: `catalog_store.as_of(series_ids, t0, *, ingest_cutoff, start, availability)`, `catalog_store.append_batch(...)`, `catalog_store.normalize_instrument(raw, source_id)`, `CAUSAL_READERS`, and the six observation columns, exactly as in S1 (a).
- New dataset ids shown on `/system`, all turned off: `lake_ohlcv_mirror`, `lake_snapshot_archive`, `lake_hl_universe`, `lake_perp_mirror`, `lake_maintenance`, `lake_fred_alfred`, `lake_archive_ingest`, `lake_hl_funding_backfill`, `lake_xv_binance_usdm`, and the worker `mysite_research_worker`.
- No HTTP route is added or changed.

## Phase Completion Rules

A PR counts as done only when all of these hold:
1. Its gates pass on the exact head in CI, and the tests were seen failing before the code existed.
2. A reviewer who built nothing in this step has approved that head, and every finding is fixed.
3. It is merged by the owner, main's CI is green, and the live site still answers with the lake off.
4. `current-state.md` and P18 say what is built. "Built" is not "live": Step 1 is live only after the switch-on and the 72-hour check.

The next PR starts after that. Test context: `process/context/all-context.md` and `process/context/tests/all-tests.md`.

## Acceptance criteria

- Every gate G1 to G12 of S1 (e) passes in the PR named above, with the numbers measured in S1's table. AC-MF-4 is read with P5.
- Canary: largest difference exactly 0.0 for every series class, never skipped.
- With everything off, page answers are byte-identical to the state before Step 1.
- Loading the real archive gives 0 new rows on the second run.
- After switch-on: 72 hours with no API restart caused by lake jobs and a supervisor heartbeat gap under 60 s (G13); lake size within 1.5 times the MF 4.5 estimate after 30 days (AC-MF-7).

## Verification Evidence

| What | Command or check | Tier | Result |
|---|---|---|---|
| Core, guards, canary | `uv run --project api pytest api/tests/data/test_catalog_store.py api/tests/tooling_guards -q` | Fully-Automated | pending |
| Each PR's own test files | `uv run --project api pytest <files> -q` | Fully-Automated | pending |
| Timing tests | `uv run --project api pytest api -m timing -n 0 -q` | Fully-Automated | pending |
| Whole suite | GitHub CI on the exact head | Fully-Automated | pending |
| No page change | Playwright `freshness-all-pages`, `system-status`; Vitest | Fully-Automated | pending |
| FRED probes | one hand run with the owner's key | Hybrid | pending |
| Real archive load | step 27 on the PC | Hybrid | pending |
| Switch-on and 72 h | `/system`, API log, heartbeat | Agent-Probe | pending |

## Test Infra Improvement Notes

- CI needs the DuckLake, SQLite and Parquet extensions: one install step, no runtime download. A missing extension fails the canary; it never skips it.
- Tests build their lakes under `tmp_path` and never use the real data root.
- The local full suite has known failures from this PC's environment; CI decides.

## Open items for the owner

1. The free FRED key: needed for step 18 and for turning on `lake_fred_alfred`, not for merging.
2. One run of the extension install on the PC, at switch-on.
3. Disk space: 13 GB free is enough for the first year (about 1 GB once and 2 GB a year), but it is also shared with everything else on `C:`.

## Entry gate (to EXECUTE)

1. The DuckDB 2.0.1 PR is merged (#370, 26-12-26) and its live check is done.
2. agy has judged `wave3-hyperliquid-charts-terms-change-note_26-12-26.md`, items H1 and H4.
3. Check r2 of this plan gives `Gate: PASS`, and the outside review of Step 1 (D-53, point 4) is answered.
4. The owner types ENTER EXECUTE MODE.

## Resume and Execution Handoff

- Branch `claude/step1-lakehouse`, worktree `C:\Users\jamir\Documents\my_site-step1`. Each PR gets its own branch from the newest `main`: `claude/step1-pr<n>-<slug>`.
- Read S1 and MF sections 4, 15 and 18 again before each PR; the code moves.
- The builder writes no Gate line. A reviewer who built nothing checks each PR's exact head.

## Found while building PR 1 (builder, 26-12-26)

Step zero, on DuckDB 2.0.1 in a throwaway folder: F1 to F3 hold on the locked version. A copied lake opens only with `OVERRIDE_DATA_PATH`, and the option holds for one attach, so **every** attach passes it. The orphan delete lists with `dry_run` and removes without it, on Windows, with a trailing `/`. `audit_batch` takes 1.2 to 1.5 ms per series, about 5 s for 3,415: no grouping needed.

| # | Point | What the code does |
|---|---|---|
| B1 | Step R's audit refuses every one-value series below 0. Negative funding and ETF outflows would never have entered | `contracts.py` gets `SERIES_FINITE` for dataset ids starting with `lake_` |
| B2 | W2 compares the flag too. The first live run would then store every seeded and backfilled bar a second time | `ok`, `backfill` and `seeded_from_cache` count as one state; any other flag change is a new row |
| B3 | W4 writes a rewritten old vintage at the commit time. If the key's newest value did not change, that would make an outdated value the current one | Written only when the key's current value differs as well; otherwise the run notes `vintage_rewritten:<series_id>`. Both give `warning` |
| B4 | `PEPE` resolves to a Hyperliquid **spot** market; the perpetual is `KPEPE`, name `kPEPE` (live check) | Only a perpetual gives a name; everything else is skipped |
| B5 | `append_batch` takes `knowledge_ts_utc=None` for all but ALFRED, plus `full_history`, `series_classes`, `series_meta` | W6 is enforced, not trusted |
| B6 | A shared connection helper replaces a fourth DuckDB opener in the install script | `bare_connection()` |
| B7 | A row holds one flag. A backfilled row marked `provider_flagged` loses `backfill`: `exchange_close` would hide it from history, and it would start the live mirror, after which the rest of the backfill is refused | Only an `ok` row starts `first_live_mirror`. Backfills keep their flag and list flagged hours in the run (P5, P13) |

## Found while building PR 2 (builder, 26-12-26)

The owner let PR 2 start before PR 1 merged ("i want to continue building", 26-12-26). Branch `claude/step1-pr2-feeds`, on top of PR 1; it opens after PR 1 has merged and takes over what the review changes there.

Tried on a copy of the real caches in a temporary data root: 392,000 values in 8 MB; bars 10.7 s, perp stores 12.5 s, daily copies 4.1 s; a second run adds 0 rows; peak memory 201 MB above the start.

| # | Point | What the code does |
|---|---|---|
| B8 | The supervisor drops `internal_gaps` of a `forward_only` dataset | The two mirrors are registered as `derived`, which is also what they are |
| B9 | With `upstream_ids`, a feed that stays on `warning` (on-chain does since 14-12-26) would stop its copy as well | No `upstream_ids`. The daily copy runs from 06:00 UTC, after the daily feeds |
| B10 | Sending all cached bars every hour is 268,000 rows | After the first run only the newest 48 stored bars and the new ones. An older bar that the venue corrects later is not seen |
| B11 | The first run took 309 MB in one batch (P9: 300) | Stored in parts of about 100,000 rows |
| B12 | A daily file that exists means "done today" | It is written last, so a run that stopped halfway is repeated and adds nothing twice |
| B13 | Funding of the perp stores says itself what was collected live | `append_batch(first_live=...)` sets the boundary; bars keep the rule of the first new `ok` row |
| B14 | Step 18, live on 26-12-26: `count` is the total over all pages; periods are cut at the edges of the asked window; a window of `vintagedates` without a vintage answers 500, and one after today 400 | Each run asks for the whole list of vintages: still one request when there is no news |
| B15 | The spec says windows follow each other. With cut periods, the end of one window cannot be told from a withdrawal | Windows share one day. On that day both must say the same, else nothing is written |
| B16 | `SP500` has no vintages in ALFRED (400). WRESBAL is in millions, `fred_adapter.py` says billions in a comment | Not in the series list; Step V needs another way for the S&P 500. The comment is corrected separately |

## Found while building PR 4 (builder, 27-12-26)

Branch `claude/step1-pr4-worker`, on top of PR 2. It needs nothing from PR 3.

| # | Point | What the code does |
|---|---|---|
| B17 | `/system` shows heartbeats from `supervisor.sqlite3`, which the worker may never open, and the API opens the queue only from Step 2 on (S1 (c)) | The worker is listed on `/system` with its switch, without a heartbeat. `research_worker status` prints it. Step 2 reads it from the queue |
| B18 | `canary_selftest` must run "against a temp lake", but the data root is one setting per process | It starts itself once more as a small process with a data root of its own. It refuses a root that already holds a lake |
| B19 | The lease can run out while a job computes | The heartbeat thread renews it. A worker that lost its lease cannot store an answer |
| B20 | A job that ends in an error is not tried again: the same question gives the same error. Only a lost lease leads to another try, three at most | `error_code` holds the reason |

## Found while building PR 5 (builder, 27-12-26)

Branch `claude/step1-pr5-archive`, on top of PR 2. It needs nothing from PR 3 or PR 4.

Step 27, on a copy of the real archive in a scratch data root (95 bar, 53 funding and 163 context files, 27-12-26): 10,878,153 values in 99 commits, 429 s, peak memory 224 MB above the start, 82 MB in 2,398 files; upkeep took 8 s. A full second read adds 0 rows. All 5,432 closes that BTC and ETH share with the page cache are equal.

| # | Point | What the code does |
|---|---|---|
| B21 | **P13 and S1 A3-1 say "before 2023-06-08". The payment of 2023-06-08 00:00 UTC still covers eight hours** (BTC, read live 27-12-26); as an hourly rate it would be 8 times too high | Spread up to and including that payment. The period is 8 h, not taken from the spacing: every payment hour before it is 00, 08 or 16 |
| B22 | DuckDB makes only the last folder of its spill path. `lake/tmp` did not exist, so the first large question stopped the job. This is in main since PR 1 | `_attach` makes it; a test with 30 MB of memory spills |
| B23 | W2 read the batch's whole time range for every series. A batch with one long and 3,000 short series took 1.35 GB | Each series has its own range |
| B24 | A state file inside `lake/` holds go-live and the files that are done (P2, P3). A lake that is deleted or moved takes it along | When it is lost, go-live comes from the first run in the store |
| B25 | The capture counts a bar as done when it closed before the run began. If the answer comes within 60 s of the close, P4 refuses the bar and no later answer holds it. Did not happen in 2.13 million archived bars | The bar becomes a gap `answered_within_60s_of_close` |
| B26 | Contexts have no hour of their own | `event_ts_utc` is the hour in which the answer was received. Delisted coins are left out: their numbers never change again. Open interest is in oracle price, as on `/narrative` |
| B27 | P7: "at most 300 in any 60 s". The shared bucket may also save up 60, and learns a surcharge (25) after the answer | The test allows 385. The bucket is not changed |
| B28 | A new coin has no first archived payment yet | The backfill waits until the capture has seen it |
| B29 | The bars of `lake_backfill_ohlcv.py` belong to `lake_ohlcv_mirror`, one owner per series | Its runs carry that dataset id; its cursor is found by its own `source_version` |

## Found while building PR 6 (builder, 27-12-26)

Branch `claude/step1-pr6-binance`, on top of PR 5. Tried against the real Binance in a scratch data root: one live day of all contracts and the whole history of 40, delisted ones included.

| # | Point | What the code does |
|---|---|---|
| B30 | The bulk funding files have the period column `funding_interval_hours` in every file since 2020 (P14) | Used for history. `fapi` has no such field: there it is the distance to the payment before, else to the next. Equal to the column in 99.9 % of 41,827 payments |
| B31 | **Some contracts paid every 2 hours** (CYBER in September 2023, AERGO 16 to 25-04-2025: 106 payments, together -75 %). By A3-7 they would give no row | `2h` joins the `series_id` grammar and `INTERVAL_SECONDS`. **Differs from A3-7; the reviewer confirms it** |
| B32 | Stock contracts are paid a dividend as a second, `Special` payment one second after the regular one | The period gets the sum; `meta_json.special` lists it |
| B33 | After a contract stops, both sources go on giving flat bars without volume for years | A day without a trade is no bar, so a contract ends at its last trade (AC-MF-5). Funding is kept as received, also where Binance goes on paying its default rate |
| B34 | 18 folders `<symbol>SETTLED` hold an earlier contract of the same symbol and mostly repeat its bars | They only fill days the symbol's own files lack |
| B35 | The two sources differ up to 0.2 % in volume on single days (DGB, 27 and 28-03-2024); prices are equal | Margins for P8: prices 0.1 %, volumes 1 %, funding 1e-8. A contract without a file yet, or no longer known to `fapi`, has nothing to compare |
| B36 | A `.CHECKSUM` file per file would double about 47,000 requests | The file listing already gives the MD5 of each file; every file is checked against it |
| B37 | Requests go through the ledger with the shares it has: 30 a minute for the files, 240 weight for `fapi`. The approval text of the `fapi` share names other uses | The numbers are unchanged; D-39 and momentum Q7 approve the use. **The owner may want it added to that text** |
| B38 | Five listed contracts have a Chinese name, which the grammar does not take | Not stored, listed in `meta_json.unnamed` |
| B39 | One contract can take 6 minutes at 30 files a minute | No new contract starts after 5 minutes; then 5 minutes pause for the other jobs |

## Repairs r1 (builder, 26-12-26)

| Finding | Repair |
|---|---|
| F-1 | P3, P7, steps 23 and 26 |
| F-2 | F9, P13, P14, steps 23 and 28 |
| F-3 | P4, P6, steps 9 and 22 |
| F-4.1 | P2, P9 |
| F-4.2 | Scope (AC-MF-35), PR 5 gates (AC-MF-2, AC-MF-3) |
| F-4.3 | F19, P15 |
| F-4.4 | F4, steps 9 and 25 |
| New, found while repairing | F17 with P7 (limit and lock work inside one process only); F18 with P14 (Binance funding periods) |

The contract below is the judge's text of r1 and is not changed here.

## Validate Contract

- **Validator:** Antigravity (D-53 independent plan check, rounds 1–2, 26-12-26)
- **Checked heads:** r1 `4a6cab10` (`CONDITIONAL`, `~/Documents/step1-plan-check-r1_26-12-26.md`); r2 `e4a7534a` (`PASS`, `~/Documents/step1-plan-check-r2_26-12-26.md`) on `claude/step1-lakehouse` (base `main` `cdeb25ef`)
- **Gate: PASS**
- **Summary (r2):** All four r1 findings (F-1 through F-4) are cleanly repaired in `e4a7534a`. New decisions P7 (in-process `lake_hl_funding_backfill` sharing `hl_archive` bucket & `HEAVY_LOCK`), P13 (nearest-hour rounding + `payment_hour - period`), P14 (Binance `{1h, 4h, 8h}` real-period funding), and P15 (`migrate-data-root.ps1` answered + `deploy/README.md` runbook) are verified and approved. Wave 3 change note items H1 and H4 are approved in `~/Documents/change-notes-judgement-3_26-12-26.md`, clearing Entry Gate #2.
