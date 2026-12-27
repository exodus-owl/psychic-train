---
name: plan:step-2-catalog
description: "Step 2 of the big upgrade with MF-3 and S34: a library of calculations that never see the future, cross-section operations for the momentum factor, and one catalog API over every series the site holds. Five PRs, no page change."
date: 27-12-26
status: PLANNED; waits for the plan check (D-53) and ENTER EXECUTE MODE
metadata:
  node_type: memory
  type: plan
---

# Step 2 + MF-3 + S34: series catalog and calculations - PLAN

**Date**: 27-12-26
**Status**: PLANNED. The builder writes no Gate line.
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
| F2 | DuckDB 2.0.1: `.arrow()` gives a reader that is not read yet and keeps the connection busy; the next query raises `ResourceInUseException`. `.to_arrow_table()` reads whole and leaves the connection free. On `execute()` it warns about an extra copy; on `sql()` it does not | P1 |
| F3 | Polars `rolling_mean(2, min_samples=1)` on `[1, 2, null, 4]` gives 2.0 at the empty place | P2 |
| F4 | `PageHinkley` with river's own settings (threshold 50) gives 6 false alarms per 10,000 points on average over 12 seeds, 9 at most. The gate allows 1. Threshold 100: 2 at most. Threshold 150: 1 at most, and a shift of 2 standard deviations is found within 91 points. ADWIN: 0 false alarms | P3 |
| F5 | `river.drift` takes 9 s to import the first time and brings `scipy` and `narwhals`. `dcor`, `stumpy` and `ruptures` together take 60 s the first time and 13 s after that | P4 |
| F6 | `catalog_store.as_of` leaves its own `effective_ts` out of the answer. `as_of_dates` (S2 (a)) needs it, and under `exchange_close` it differs from `knowledge_ts_utc` | P1 |
| F7 | The refused words (`VALUE_WORDS`) live only in `api/tests/pair_trading/no_verdict.py:37`. S34 R9 needs them at run time | P5 |
| F8 | On-chain has three providers now (`growthepie`, `coinmetrics`, and `aws-bnb` with PR #386), each with its own dataset, and the check series `ethbeat`. S2's inventory names only growthepie | P6 |
| F9 | `cached_reads_only()` exists in `fred_adapter`, `defillama_adapter`, `etf_flows_adapter` and `ccxt_adapter` | The `regime` source uses the first three |
| F10 | `catalog_store.SERIES_ID` does not know `1w`, which S2 adds for the catalog only | The catalog has its own pattern; a test keeps the two equal apart from `1w` |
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
| P9 | Order | Calculations first, then the API. Only PR 5 needs Step 1's worker (Step 1 PR 4), so Step 2 can start now |

## The five PRs

| PR | Contents | Gates | Needs |
|---|---|---|---|
| 1 Calculations | `transforms/` base, registry, pipeline, `causal/` with the 11 feature operations; Arrow output (P1); canary over every feature operation; import guards; `polars` and `river` | S2-G7, G8, G9, G10 (part), G14 (part) | Step 1 PR 1 (merged) |
| 2 Cross-section (MF-3) | `causal/derive/`, `causal/xs/`, the plain MF-3 features, `panel_pipeline`, the panel canary | AC-MF-15, AC-MF-16, G10 extended | PR 1 |
| 3 Catalog list | `api/models/catalog.py`, `api/routers/catalog.py` with `GET /series` and `ids=` (R2), `registry.py`, `sources.py` for the eight domains of S2's inventory | S2-G1, G2, R3 | PR 1 |
| 4 Catalog query | `POST /query`, `query.py`, `decimate.py`, `transform_scope.py` (R1, R8, R9), error form (R7), markers (R6), loaded range (R4), `event_composite` | S2-G3, G4, G5, G6, G7b, G12 (CI part), G13 | PR 2 and 3 |
| 5 Diagnostics | `retrospective/`, `jobs.py`, `GET /jobs/{id}`, queue schema 2, worker dispatch; `ruptures`, `stumpy`, `dcor` | S2-G10, G11, G12, G14 | PR 4, Step 1 PR 4 |

PR 2 and PR 3 touch different files and may be reviewed at the same time.

## Touchpoints

- **New and changed files:** S2 "Touched", plus `api/analytics/transform_scope.py`, `transforms/causal/derive/` and `transforms/causal/xs/` with their tests.
- **Docs per PR:** `current-state.md` and `MASTER-PLAN.md` (P18), within the D-12 sizes. Step 2 records no decision of its own.
- **Untouched:** S2 "Strictly untouched", and all of `web/`.

## Blast Radius

- One new router. No existing answer, page, job, dataset or file format changes.
- `api/pyproject.toml` and `api/uv.lock` change in PR 1 and PR 5: the PC then installs the packages and restarts the API by itself. PR 2, 3 and 4 need one restart by hand after the merge, and say so.
- New packages take disk space on the PC; not measured yet. PR 1 and PR 5 write down the number.
- **Shared files:** `api/uv.lock`, `test_freshness_coverage_guards.py` and `test_causal_canary.py` with Step 1's PRs; `current-state.md` and `MASTER-PLAN.md` with E-2. Whoever merges second takes over the first.
- Way back: remove one `include_router` line. Nothing is stored except diagnostic job files, which delete themselves after 7 days.

## Implementation Checklist (failing test first, one commit each)

**PR 1 Calculations**
1. Pins of `polars` and `river`; compare the lock with F1. A subprocess proves that `import api.main` loads neither.
2. Arrow output (P1), with the canary over both forms.
3. `base.py`: the grid, windows, gap rules M1 to M7 and the helper of P2, each with a planted mistake.
4. `robust_z` (179 flat points, then a breakout), `pct_rank` (equal to `htf_evidence.normalized`, bit for bit), `fisher_corr` (equal to `co_movement`, bit for bit).
5. `kalman_beta`, `cusum`, `page_hinkley` (P3), `adwin`.
6. The three volatility operations and `drawdown`, against closed formulas.
7. `registry.py`, `run_chain`, `feature_pipeline`, `as_of_transformed` with its `CAUSAL_READERS`; canary and prefix test over every registered feature operation; a planted centred window is red.
8. Import guards of S2-G10, each red on a planted import.

**PR 2 Cross-section**
9. The plain features; `log_return(L=1, s=0)` is the one definition that Step 5 takes over.
10. `daily_notional`: a day counts only with all six 4-hour bars, and is known when the last one is.
11. The `xs_` operations inside a mask, against `scipy.stats.rankdata` and a NumPy reference.
12. `panel_pipeline` in the fixed order of stages; the panel canary with every instrument disturbed after `t0`.

**PR 3 Catalog list**
13. Models; the router with its guard entry; `CATALOG_DOMAINS` equal to the registered sources, both ways.
14. One source per commit: lake, screener, regime (inside F9's `cached_reads_only()`), bitcoin context, on-chain (P6), perp, narrative and pair trading. Each passes the no-network fixture and leaves the data root unchanged.
15. `GET /series` with filters, cursor and `ids`; 2,000 series within 300 ms.

**PR 4 Catalog query**
16. Checks and error form, one failing case per rule. 17. Reading, bars, `as_of_dates`. 18. Decimation, against pandas for bars. 19. Scope, other names and refused words (P5). 20. `event_composite`. 21. Speed test; every existing page answer byte for byte as before.

**PR 5 Diagnostics**
22. Queue schema 2 and job files, with a kill between two writes. 23. The five diagnostics against their references. 24. Worker dispatch and heartbeat (P4). 25. Thirty minutes of mixed questions on the PC.

## Public Contracts

- HTTP: `GET /api/catalog/series`, `POST /api/catalog/query`, `GET /api/catalog/jobs/{job_id}`, exactly as in S2 (a) with S34. Internal use on this site; no page calls them before Step 3.
- Python, for Steps 5 to 8: `TRANSFORMS`, `feature_pipeline`, `panel_pipeline`, `as_of_transformed`, `MONITORING_OPS`.
- `catalog_store.as_of` and `latest` get one optional argument, `output`. Without it nothing changes.

## Phase Completion Rules

As in Step 1's plan: gates green on the exact head in CI, tests seen failing first, a reviewer who built nothing approves that head, the owner merges, main is green, and the live site still answers.

## Acceptance criteria

- S2-G1 to S2-G14, AC-MF-15 and AC-MF-16 pass in the PR named above.
- Canary: largest difference exactly 0.0 for every feature operation and every cross-section operation.
- No strategy return on real prices is shown or computed (D-52).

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

## Validate Contract (D-53)

- **Plan validator:** _(a session that did not write this plan)_
- **Gate:** PENDING
