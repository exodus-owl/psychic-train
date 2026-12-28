---
name: plan:step-2-catalog
description: "Step 2 of the big upgrade with MF-3 and S34: a library of calculations that never see the future, cross-section operations for the momentum factor, and one catalog API over every series the site holds. Five PRs, no page change."
date: 27-12-26
status: PLANNED; plan check PASS (27-12-26); waits for ENTER EXECUTE MODE
metadata:
  node_type: memory
  type: plan
---

# Step 2 + MF-3 + S34: series catalog and calculations - PLAN

**Date**: 27-12-26
**Status**: PLANNED, plan check PASS. The Gate line is the checker's; the builder only copied it.
**Complexity**: COMPLEX (five PRs, five new packages, one new router)

Spec: `process/research/specs/step-02-catalog-transforms-spec.md` (spec branches, `570e221e`), called "S2" below, with its addenda MF-3 and S34 and its "Audit fixes" table, which wins over older text. Momentum factor: `momentum-factor_SPEC_14-12-26.md` section 7, AC-MF-15 and AC-MF-16. S2 holds every formula, limit, field and gate. This plan does not repeat them; it fixes the order, the open points and the differences.

## Overview

Steps 3 to 8 need two things. First, one place to ask for any series the site has, with its unit, its freshness and the moment each value became known. Second, one set of calculations that give the same answer in a chart and in a backtest, and that never use a value from the future. Step 2 builds both on the server. No page changes.

## Scope

In: S2 sections (a) to (c), addendum MF-3, addendum S34 rows R1 to R9.
Out: every S2 non-goal; `channel_share` (it comes with the Step V phase that needs it); Step 5's own operations; the domains `direction`, `equities`, `pairs` and `attention`.

## Facts checked for this plan (27-12-26, main `4d583d4e`)

Probes ran in throwaway environments; nothing was installed in the project.

| # | Fact | Consequence |
|---|---|---|
| F1 | `uv lock` with the five pins resolves. The only existing package that changes is `narwhals` 2.26.0 to 2.31.0. New besides the pins: `polars-runtime-32`, `numba` 0.68.1, `llvmlite` 0.50.0, `joblib`, `cloudpickle`, `array-api-compat` | S2-G14 can pass as written |
| F2 | DuckDB 2.0.1: `con.sql(...).arrow()` gives a reader that is not read yet and keeps the connection busy; the next query raises `ResourceInUseException`. (`con.execute(...)` has no `.arrow()`.) `.to_arrow_table()` reads whole and leaves the connection free. On `execute()` it warns about an extra copy; on `sql()` it does not | P1; step 2 adds the open readers to the DuckDB guard |
| F3 | Polars `rolling_mean(2, min_samples=1)` on `[1, 2, null, 4]` gives 2.0 at the empty place | P2 |
| F4 | `PageHinkley` with river's own settings (threshold 50) gives 6 false alarms per 10,000 points on average over 12 seeds, 9 at most. The gate allows 1. Threshold 100: 2 at most. Threshold 150: 1 at most, and a shift of 2 standard deviations is found within 91 points. ADWIN: 0 false alarms | P3 |
| F5 | `river.drift` takes 9 s to import the first time and brings `scipy` and `narwhals`. `dcor`, `stumpy` and `ruptures` together take 60 s the first time and 13 s after that | P4 |
| F6 | `catalog_store.as_of` leaves its own `effective_ts` out of the answer. `as_of_dates` (S2 (a)) needs it, and under `exchange_close` it differs from `knowledge_ts_utc` | P1 |
| F7 | The refused words (`VALUE_WORDS`) live only in `api/tests/pair_trading/no_verdict.py:37`. S34 R9 needs them at run time | P5 |
| F8 | On-chain has three providers now (`growthepie`, `coinmetrics`, and `aws-bnb` with PR #386), each with its own dataset, and the check series `ethbeat`. S2's inventory names only growthepie | P6 |
| F9 | `cached_reads_only()` exists in `fred_adapter`, `defillama_adapter`, `etf_flows_adapter` and `ccxt_adapter` | The `regime` source uses the first three |
| F10 | `catalog_store.SERIES_ID` does not know `1w`, which S2 adds for the catalog only. Step 1 PR 6 adds `2h` (Binance funding), which S2's lists do not have | P10 |
| F11 | Since #376 every PR runs the browser tests on a production build | S2-G13's page proof runs by itself |

## Points decided here

| # | Point | Choice |
|---|---|---|
| P1 | Arrow output | `as_of(..., output="arrow")` and `latest(..., output="arrow")` give a whole `pyarrow.Table` from `to_arrow_table()`, with one more column, `effective_ts`. The pandas answer does not change. The canary covers both forms |
| P2 | Empty input gives empty output (M2) | One helper in `base.py` puts the null back after every rolling calculation. No operation may skip it; a property test checks all of them |
| P3 | Page-Hinkley's default threshold | 150. The gate's planted shift is 2 standard deviations. The settings used stand in `transform_chain` |
| P4 | Slow imports | Drift operations load `river` on first use, inside the request; the first answer may be slow and says nothing false. The worker loads its three libraries before it takes a job, and its heartbeat runs in a thread of its own, because S2 calls it offline after 60 s |
| P5 | Refused words at run time | `api/analytics/transform_scope.py` holds the words. A test keeps them equal to `no_verdict.py`. Production code never imports from `api/tests` |
| P6 | On-chain series | The source reads `onchain_sources.SOURCES` and the cross-check names, so a new provider appears by itself, with its own `dataset_id`. A series whose name does not fit the pattern is logged and left out; it never breaks the list |
| P7 | Licence | `SeriesMeta` gets no licence field. growthepie and Coin Metrics allow non-commercial use only; the owner decides before Step 11 whether such a series may steer an order |
| P8 | Lake off | It is off until the owner's switch-on. All tests build their own lake. On the site every series then comes from today's caches as `mutable_warning`, and a question with `as_of_ms` answers `refused_mutable` |
| P9 | Order | Calculations first, then the API. PR 1, 2 and 3 need nothing that is not on main, so Step 2 can start now. PR 4 needs Step 1 PR 2 (`maintain()`), PR 5 needs Step 1's worker (Step 1 PR 4) |
| P10 | Intervals (differs from S2, which writes them out) | No list of intervals is written again. The grid in `base.py`, `cadence`, `native_step_ms` and the catalog's id pattern all come from `catalog_store.INTERVAL_SECONDS` plus `1w` (604,800 s); `cadence` also has `event`. `2h` then works the moment Step 1 PR 6 merges, before or after any PR of Step 2 |

## The five PRs

| PR | Contents | Gates | Needs |
|---|---|---|---|
| 1 Calculations | `transforms/` base, registry, pipeline, `causal/` with the 11 feature operations; Arrow output (P1); canary over every feature operation; import guards; `polars` and `river` | S2-G7, G8, G9, G10 (part), G14 (part) | Step 1 PR 1 (merged) |
| 2 Cross-section (MF-3) | `causal/derive/`, `causal/xs/`, the plain MF-3 features, `panel_pipeline`, the panel canary | AC-MF-15, AC-MF-16, G10 extended | PR 1 |
| 3 Catalog list | `api/models/catalog.py`, `api/routers/catalog.py` with `GET /series` and `ids=` (R2), `registry.py`, `sources.py` for the eight domains of S2's inventory | S2-G1, G2, R3 | PR 1 |
| 4 Catalog query | `POST /query`, `query.py`, `decimate.py`, `transform_scope.py` (R1, R8, R9), error form (R7), markers (R6), loaded range (R4), `event_composite` | S2-G3, G4, G5, G6, G7b, G12 (CI part), G13 | PR 2 and 3, Step 1 PR 2 |
| 5 Diagnostics | `retrospective/`, `jobs.py`, `GET /jobs/{id}`, queue schema 2, worker dispatch; `ruptures`, `stumpy`, `dcor` | S2-G10, G11, G12, G14 | PR 4, Step 1 PR 4 |

PR 2 and PR 3 touch different files and may be reviewed at the same time.

## Touchpoints

- **New and changed files:** S2 "Touched", plus `api/analytics/transform_scope.py`, `transforms/causal/derive/` and `transforms/causal/xs/` with their tests.
- **Docs per PR:** `current-state.md` and `MASTER-PLAN.md` (P18), within the D-12 sizes. Step 2 records no decision of its own.
- **Untouched:** S2 "Strictly untouched", and all of `web/`.

## Blast Radius

- One new router. No existing answer, page, job or dataset changes. One file format does: PR 5 takes the research queue from schema 1 to 2.
- `api/pyproject.toml` and `api/uv.lock` change in PR 1 and PR 5: the PC then installs the packages and restarts the API by itself. PR 2, 3 and 4 need one restart by hand after the merge, and say so.
- **Disk.** C: has about 10.6 GB free (27-12-26), and Step 1's store stops below 3 GB. Before PR 1 and before PR 5 merge, the builder installs the new lock in a throwaway environment on the PC and writes down the growth of the environment and of the `uv` cache. If less than 5 GB would stay free on C:, the PR waits for the owner.
- **Memory.** The PC has 7.9 GB, about 1.5 GB of it free with the site running. Step 25 measures it; its limits stand there.
- **Shared files:** `api/uv.lock`, `test_freshness_coverage_guards.py` and `test_causal_canary.py` with Step 1's PRs; `current-state.md` and `MASTER-PLAN.md` with E-2. Whoever merges second takes over the first.
- Way back, PR 1 to 4: remove one `include_router` line. Nothing is stored.
- Way back, PR 5, once it has run: `experiments.sqlite3` is then at schema 2, and Step 1's code refuses it (`queue_schema:2`), so the worker would stop. After the revert: stop the API and the worker, rename `state/research/experiments.sqlite3` with its `-wal` and `-shm` files, delete `state/research/job_blobs/`, start both; an empty queue at schema 1 is made by itself. Only queue rows and diagnostic answers are lost, and they can be calculated again. PR 5 puts these steps in `BOOTSTRAP.md`, and step 22 tests them.

## Implementation Checklist (failing test first, one commit each)

**PR 1 Calculations**
1. Pins of `polars` and `river`; compare the lock with F1. A subprocess proves that `import api.main` loads neither.
2. Arrow output (P1), with the canary over both forms. `as_of([], ...)` and `latest([])` give an empty `pyarrow.Table` with every column and type, `effective_ts` included. `open_result_calls` in `test_duckdb_2_rules.py` also refuses `arrow`, `to_arrow_reader`, `fetch_arrow_reader` and `fetch_record_batch`, red on a planted call.
3. `base.py`: the grid (intervals from P10; a test adds an interval to `INTERVAL_SECONDS` and finds it in the grid), windows, gap rules M1 to M7 and the helper of P2, each with a planted mistake.
4. `robust_z` (179 flat points, then a breakout), `pct_rank` (equal to `htf_evidence.normalized`, bit for bit), `fisher_corr` (equal to `co_movement`, bit for bit).
5. `kalman_beta`, `cusum`, `page_hinkley` (P3), `adwin`.
6. The three volatility operations and `drawdown`, against closed formulas.
7. `registry.py`, `run_chain`, `feature_pipeline`, `as_of_transformed` with its `CAUSAL_READERS`; canary and prefix test over every registered feature operation; a planted centred window is red. Two subprocesses, one with `POLARS_MAX_THREADS=1` and one with the default, give identical bytes for every feature operation.
8. Import guards of S2-G10, each red on a planted import. `test_transform_separation.py::test_no_strategy_returns` guards D-52: the registered names equal the closed list of S2, MF-3 and S34, so a new operation is a deliberate change, and nothing under `transforms/`, `analytics/catalog/` or `routers/catalog.py` imports `api.analytics.backtest`. Red on a planted `strategy_return` operation and on a planted import. PR 2, 4 and 5 extend the list with their own operations only.

**PR 2 Cross-section**
9. The plain features; `log_return(L=1, s=0)` is the one definition that Step 5 takes over.
10. `daily_notional`: a day counts only with all six 4-hour bars, and is known when the last one is.
11. The `xs_` operations inside a mask, against `scipy.stats.rankdata` and a NumPy reference.
12. `panel_pipeline` in the fixed order of stages; the panel canary with every instrument disturbed after `t0`.

**PR 3 Catalog list**
13. Models, with `cadence` and the id pattern from P10 (a `2h` series is listed as soon as the store knows `2h`); the router with its guard entry; `CATALOG_DOMAINS` equal to the registered sources, both ways.
14. One source per commit: lake, screener, regime (inside F9's `cached_reads_only()`), bitcoin context, on-chain (P6), perp, narrative and pair trading. Each passes the no-network fixture and leaves the data root unchanged.
15. `GET /series` with filters, cursor and `ids`; 2,000 series within 300 ms.

**PR 4 Catalog query**
16. Checks and error form, one failing case per rule.
17. Reading, bars, `as_of_dates`.
18. Decimation, against pandas for bars.
19. Scope, other names and refused words (P5).
20. `event_composite`.
21. Load and safety (S2-G12, G13):
    - the speed test: 6 series of 100,000 points, p95 at most 1.5 s;
    - a question above 2,000,000 native points answers `budget-exceeded` before it reads them, not a timeout;
    - 8 questions at once while `catalog_store.maintain()` runs: no open lake connection overlaps the `sqlite3` window (Step 1 G8's instruments), and a blocked question answers `lake_maintenance` within 5 s;
    - every existing page answer byte for byte as before.

**PR 5 Diagnostics**
22. Queue schema 2 and job files (S2-G11), each case red first:
    - a kill between two writes leaves no half job and no orphan file;
    - worker off, or heartbeat older than 60 s: `unavailable` with its reason, no row and no file;
    - the same question while a job is `queued`, `claimed` or `done`, also from several callers at once: one job, one `in.arrow`;
    - a `job_id` that is not a canonical UUID4: 422;
    - the API process never runs a diagnostic itself (`retrospective` stays out of its `sys.modules`);
    - each new `job_blobs/<job_id>/` has mode `2770` (POSIX only; skipped on Windows, runs in CI);
    - the way back of "Blast Radius": a schema 1 queue starts after the rename.
23. The five diagnostics against their references.
24. Worker dispatch and heartbeat (P4).
25. Thirty minutes of mixed questions and diagnostic jobs on the PC: 0 restarts of `mysite-api`, largest heartbeat gap under 60 s. Written down: the highest memory of `mysite-api` with `polars` and `river` loaded, that of `mysite-research-worker` with its libraries loaded, both before and after, and the lowest free memory of the PC. If free memory falls below 500 MB at any moment, the step fails and the owner decides.

## Public Contracts

- HTTP: `GET /api/catalog/series`, `POST /api/catalog/query`, `GET /api/catalog/jobs/{job_id}`, exactly as in S2 (a) with S34. Internal use on this site; no page calls them before Step 3.
- Python, for Steps 5 to 8: `TRANSFORMS`, `feature_pipeline`, `panel_pipeline`, `as_of_transformed`, `MONITORING_OPS`.
- `catalog_store.as_of` and `latest` get one optional argument, `output`. Without it nothing changes.

## Phase Completion Rules

As in Step 1's plan: gates green on the exact head in CI, tests seen failing first, a reviewer who built nothing approves that head, the owner merges, main is green, and the live site still answers.

## Acceptance criteria

- S2-G1 to S2-G14, AC-MF-15 and AC-MF-16 pass in the PR named above.
- Canary: largest difference exactly 0.0 for every feature operation and every cross-section operation.
- No strategy return on real prices is shown or computed (D-52): `test_no_strategy_returns`, step 8.

## Verification Evidence

| What | Command or check | Tier | Result |
|---|---|---|---|
| Each PR's own test files | `uv run --project api pytest <files> -q` | Fully-Automated | pending |
| DuckDB and guard rules | `uv run --project api pytest api/tests/data/test_duckdb_2_rules.py api/tests/tooling_guards -q` | Fully-Automated | pending |
| Canary | `uv run --project api pytest api -m timing -n 0 -q` | Fully-Automated | pending |
| Whole suite and browser tests | GitHub CI on the exact head | Fully-Automated | pending |
| Lock and licences | `uv lock --check`, list in the PR | Fully-Automated | pending |
| Thirty minutes on the PC | step 25 | Hybrid | pending |

## Test Infra Improvement Notes

- The local full suite has known failures from this PC's environment; CI decides.
- `test_duckdb_2_rules.py` scans every module that opens DuckDB, SQLite calls inside it included. Run it for each PR (Step 1 PR 2 went red on it).

## Open items for the owner

None before the build. Before Step 11: P7.

## Entry gate (to EXECUTE)

1. Step 1 PR 1 is merged (#383, 27-12-26).
2. The plan check gives `Gate: PASS`.
3. The owner types ENTER EXECUTE MODE.

## Resume and Execution Handoff

- One branch per PR from the newest `main`: `claude/step2-pr<n>-<slug>`.
- Read S2 again before each PR, with its addenda and "Audit fixes"; the code moves.

## Found while building PR 1 (builder, 27-12-26)

Branch `claude/step2-pr1-calculations`. The lock changes exactly as in F1: `polars`, `polars-runtime-32` and `river` are new, `narwhals` goes to 2.31.0. Disk: the environment grows by about 107 MB; C: keeps 11 GB free.

| # | Point | What the code does |
|---|---|---|
| B1 | **`import api.main` now loads `polars`, against step 1 and S2-G10.** Not by our code: `statsmodels` 0.15 (Pairs page) imports it when it is installed. Measured: 15 MB more memory, no longer start | Accepted; stopping it needs a change inside another package. The guard starts the API with `polars` blocked, so an import of our own at start fails. **The reviewer confirms this** |
| B2 | A rolling function of Polars has a separate path for series with gaps. Old values could have changed in the last digit when a later gap appears | Checked before use: 0 of 459,000 values change. Polars is used for the rolling mean and maximum |
| B3 | `robust_z` with a sort per window: 0.75 to 0.9 s for 100,000 points on the PC | 32 neighbouring windows share one sort: 0.4 to 0.5 s, the same numbers. Step 21 asks 1.5 s for six such lines on CI; one after another they take 2.5 s on the PC, so PR 4 calculates lines side by side |
| B4 | The other operations at 100,000 points: `page_hinkley` 4.5 s (Python code of river), `pct_rank` 2.8 s, all others under 0.5 s | PR 4 limits or counts these when it sets the budget of a question |
| B5 | `fisher_corr` has no value where the variance of returns is at most 1e-12 (M4). The Pairs page only refuses exactly 0 | Equal bit for bit wherever both have a value; tested |
| B6 | `cusum` starts again after an alarm | `s_pos` and `s_neg` show the value that raised the alarm, the next bar starts from 0 |
| B7 | `drawdown` from the series start needs the whole series | `warmup_points` says 500,000, its limit; PR 4 reads from the first row |

## Found while building PR 2 (builder, 28-12-26)

Branch `claude/step2-pr2-cross-section`. No new package. `panel_pipeline` is in `transforms/panel.py`.

| # | Point | What the code does |
|---|---|---|
| B8 | A daily row stands at the start of its day, like every daily bar, but holds bars of later that day. Read by its own time it would look into the future | On the 4-hour grid a day is used from its 20:00 bar on, the one that completes it, and for 24 hours at most. The panel canary runs on that grid |
| B9 | MF spec 5.2 says a return is empty when an end is missing; 5.0 says when any bar in between is | 5.0, the stricter one |
| B10 | `xs_floor_pct` does not say whether it gives the floor or the floored value | Both: `floored` (used by the score) and `level`. The lowest floor, 1e-4, is a setting |
| B11 | `floor(5 * share)` in decimals can put a name on the edge one fifth too low | Counted in whole numbers |
| B12 | Equal values in a universe give a z-score made of rounding noise | They get 0 |
| B13 | The order of stages is a rule | It is the shape of the call: `derive`, `features`, `size`, `cross`. A step in the wrong place is refused before data is read |
| B14 | U1 to U6 (who is eligible) need the listing data | They come in as a table of yes and no; Step 5 builds them (MF-4) |
| B15 | "At least 10 names" (5.5) | A rule of the decision, not of the rank; Step 5 |

## Found while building PR 3 (builder, 28-12-26)

Branch `claude/step2-pr3-catalog-list`, on top of PR 2. No new package. Tried read-only on the owner's real data with the network closed: about 2,000 series in all eight domains. The first build after a start takes about 25 s, nearly all of it reading perp history and first imports; after that about 1 s, once a minute at most.

| # | Point | What the code does |
|---|---|---|
| B16 | One series, two places | `sources.describe` gives name, unit and scale from the id alone, for the lake and for today's files; what the lake was told by the provider wins |
| B17 | A Screener key such as `PEPE` is not the venue's name (`kPEPE`). Only the exchange's market list knows, and a source may not ask for it | The list that the refresh worker has loaded is used (`ccxt_adapter.loaded_exchange`). Until then the coin is left out and `problems` says `market_list_not_loaded`; a wrong name would be worse |
| B18 | One unreadable store must not hide the rest, and may not go unnoticed | The answer has `problems`: domain, or `lake`, with the reason. No path or message of the error itself |
| B19 | A series that only the lake holds, while its job is off | It stays in the list, from the lake. S2: turning the lake off removes no series |
| B20 | `onchain_cmp` ids in S2 do not say which of the two metrics | The field does: `transactions_rolling_z_180_ema28` |
| B21 | Span of a calculated series | Given when it costs little. For the Bitcoin ranks and the 30-day correlation it is empty; working those out for a list would load the whole calculation |
| B22 | Google Trends keeps categories under names with spaces | Those have no valid id (P6) and are left out; `pytrends-blended` has the same categories with proper names |
| B23 | `sources` "never write": the bar store repairs its own small summary file when a bar file changed outside it | Existing behaviour of every page that reads it. With a correct summary nothing is written, which the test checks |
| B24 | S2 puts `read()` in each source | It comes with PR 4, which needs it, together with its tests |
| B25 | Perp rows | Made by the functions of the lake's own mirror job (`funding_rows`, `snapshot_rows`), so an id means the same in both |

## Found while building PR 4 (builder, 28-12-26)

Branch `claude/step2-pr4-catalog-query`, on top of PR 3. No new package. Tried on a copy of the owner's real data with the network closed: all 2,448 listed series can be read, and all 595 Screener series are equal to their file, value for value.

| # | Point | What the code does |
|---|---|---|
| B26 | S2's bucket length can give one bucket more than the screen is wide, because a window may start inside a bucket. G6 allows 2 points per pixel at most | The width counts one pixel less |
| B27 | Lake off, and a series that needs the exchange's market list just after a start | Not "unknown": the series answers `unavailable` with the reason that the list gives in `problems` |
| B28 | B4: slow operations | `page_hinkley` counts ten times and `pct_rank` six times for the limit of 2,000,000 points. The limit is checked on the largest possible number of points, before anything is read |
| B29 | S2: at most 2 questions calculate at one time, and a question blocked by maintenance answers within 5 s. Both cannot hold when questions wait for each other while reading | Reading stands outside that limit, calculating inside |
| B30 | Speed: 6 series of 100,000 points with `robust_z` | 1.8 to 2.0 s on the PC, lines side by side. S2 asks 1.5 s on CI; the reviewer reads it there |
| B31 | Dollar bars of Pair Trading: the site has open and close in dollars, each at its own rate, and no high or low | All four prices at the rate of the bar's close. With two rates a high could lie under its open, and the bar would be refused |
| B32 | `event_composite`: S2 leaves the form of a trigger open | Settings `trigger` (`rule`, `markers`, `times`), `trigger_op`, `trigger_params`, `level`. A rule may be any feature of one line; the position before must have a value below the level |
| B33 | User markers "for every request" | Those inside the window |
| B34 | More than 512 markers, or a marker store that cannot be read | `problems.markers` says so |
| B35 | `catalog_store.latest` read a whole series for a small window | It takes `start` and `end` |
| B36 | A question has 48 different series at most, so 9 charts with bars | As S2 says; Step 3 must keep to it |

## Found while building PR 5 (builder, 28-12-26)

Branch `claude/step2-pr5-diagnostics`. New packages: `ruptures`, `stumpy`, `dcor`, with `numba`, `llvmlite`, `joblib`, `cloudpickle`, `array-api-compat`; no locked version changes; all MIT or BSD (`llvmlite` also Apache-2.0 with the LLVM exception). The environment grows by 74 MB.

| # | Point | What the code does |
|---|---|---|
| B37 | A diagnostic has no line of its own | `extras.static` holds the answer; `timestamps_ms` and `values` stay empty. A page asks the line as its own series |
| B38 | P4: load the libraries before the first job | They load with the first diagnostic: up to 530 MB would otherwise lie idle on a PC of 7.9 GB. The heartbeat has its own thread; largest gap in the rehearsal 15 s |
| B39 | S2's penalty for PELT, `2 sigma^2 ln n`, holds for `l2` | The other models work on the series in units of its noise. `normal` fits two numbers per stretch and gets `4 ln n`: at `2 ln n` 13 of 40 series of pure noise got a break, at `4 ln n` none |
| B40 | A series without a break makes PELT quadratic (2,500 points: 81 s; 5,000: 385 s) | Most points: `l2` 2,500, `normal` 1,500, `rbf` 500; else `budget-exceeded`. Other diagnostics 100,000, `matrix_profile` 20,000 |
| B41 | Newey-West per cell | Weights follow the real distance in time, not the place in the list of the cell |
| B42 | Which question is the same | The input file also names the series and the steps before, so equal numbers of two series stay two questions |
| B43 | An answer that says something about the numbers (`flat-series`, `too-few-points`, `dependency-unavailable`) | `unavailable`; any other failure is `failed` |
| B44 | A writer that died leaves `pending_input` | Replaced after 2 minutes by the next question, or by the worker's hourly tidying |
| B45 | Step 25, thirty minutes on the PC | Rehearsed on a copy of real prices with a real worker process: first answers 5 to 41 s, worker at most 533 MB, lowest free memory 1,273 MB. The thirty minutes themselves follow after the merge, when the owner turns the worker on |
| B46 | Seen on the live site on 28-12-26 after a restart, on a busy PC | The first `GET /api/catalog/series` took 40 to 49 s, the next ones 0.01 to 2.4 s: the list is made at the first question. No page asks it yet. Before Step 3 uses it, the list must be made after the start, not by the first visitor |
| B47 | `main` went red after #405: numba crashed while `dcor` loaded | Processes that share numba's folder with compiled code can crash or run each other's code (numba issue 11016). Measured on GitHub: 5 of 200 processes crashed with one folder, 0 of 200 with a folder each. Now every process has its own; the first analysis after a start takes about 40 to 80 s |

## Repairs r1 (builder, 27-12-26)

Plan check r1 by agy on `00f4de6d`: CONDITIONAL, four findings (`step-2-plan-review-r1_27-12-26.md`). Each was checked against the code and the spec; all four are right and taken over.

| Finding | Repair |
|---|---|
| 1 `2h` | F10, new P10, steps 3 and 13 |
| 2a maintenance and point cap | PR 4 needs Step 1 PR 2; P9; step 21 |
| 2b Polars threads | step 7 |
| 2c jobs | step 22 |
| 2d D-52 | step 8, acceptance criteria |
| 3 disk, memory, way back | Blast Radius, steps 22 and 25. The limit of 500 MB free memory is the builder's choice |
| 4a open readers | F2, step 2. Three other DuckDB calls that also give an open reader are refused too |
| 4b empty Arrow answer | step 2 |

## Validate Contract (D-53)

- **Plan validator:** agy (Antigravity), which did not write this plan. r1 on `00f4de6d`: CONDITIONAL, four findings. r2 on `741534e7`: all resolved, no new mistake (`step-2-plan-review-r2_27-12-26.md`). Copied here by the builder, 27-12-26.
- **Gate:** PASS
