---
name: plan:step-v-v1-compass
description: "Step V phase V-1: the calculated direction model (the compass): one accept rule, the seven states, a starting model of price only, the 4-hour job with its own store and switch, the fast lane, listed sources, and the replay with its page."
date: 28-12-26
status: Gate PASS 29-12-26; the owner gave his go for the build the same night
metadata:
  node_type: memory
  type: plan
---

# Step V, phase V-1: the compass - PLAN

**Date**: 28-12-26
**Complexity**: COMPLEX (five PRs, new store, new routes, one new page; no new dependency, no new provider)

Spec: `process/research/specs/step-V-direction-model-spec.md` at `570e221e`, sections (d), (e), (f) part 4, (j), (n), (o). Read with it: `trading-system-amendments_28-12-26.md` (branch `claude/specs-trading-system`): the direction model is the compass of all strategies. Decision recorded by this step: D-52 (approved 23-12-26), with PR 2. D-55 is not needed for V-1: nothing here proposes or trades.

## Overview

The direction model of today shows a reading only after the owner confirms every input by hand. V-1 calculates the same rules every four hours, stores that apart and calls it "calculated". It adds the fast lane and the seven states as a description, and a replay that shows how often each state occurred. **It never shows a return per state** (spec (e), "First look, then lock").

## Findings on `main` (28-12-26, `9d3c0dc7`)

| # | Finding | Consequence |
|---|---|---|
| F1 | **The owner's saved model has the name "test" and no inputs.** All lanes answer "No contributing inputs selected" | Built to the letter of the spec, the compass would calculate nothing. A starting model is needed (P3) |
| F2 | `direction_sources.build_catalogue(today=...)` already takes a moment and cuts the daily bars before it | A replay of a model of **price only** needs nothing of Step 5. Liquidity inputs do (`catalogue_as_of`) |
| F3 | The catalogue has BTC against its 12-period mean per day, week, month, quarter and year. It has no 200-day average | One listed source more, from the same cached daily bars (P9) |
| F4 | `BTC` and `ETH` 1d in the cache: 2,323 bars, 19 August 2020 to today, one source. **The research worker may not read the cache** (guard `WORKER_READS` and the unit of S1). The research store has hourly Binance futures bars of both coins from January 2020 (`lake_xv_binance_hourly`) | The replay makes its daily bars from the hourly ones, and starts in January 2021 for the monthly 12-period mean. The site itself keeps reading the cache |
| F5 | `evaluate(state, catalogue, now)` is pure apart from `store.digest`. A confirmation needs `reading`, `binding`, `source`, `confirmed_at_utc`, `confirmation_id` | `accept` builds that state from the suggestions and calls `evaluate`; no second rule |
| F6 | The four slow lanes change only with a new daily bar | The 4-hour job is cheap; the fast lane is what moves |
| F7 | `lake_xv_binance_hourly` runs since 28-12-26 | Taker flow for the fast lane is there; funding needs `lake_archive_ingest`, still off |
| F8 | The research worker is off on the PC | The replay job runs on the server. Its code is tested in CI |

## The starting model (the owner said yes, 29-12-26)

D-34 says: no invented default model. So nothing is installed. The editor gets a button **"Fill in the starting model"**, which writes these inputs in the draft; the owner looks, may change them, and saves. Every number comes from a rule that was fixed before any result (campaign T's `ref-1`, or the research of 28-12-26) and is not adjusted to our prices.

| Lane | Question | Input | Positive above | Negative below | Source of the numbers |
|---|---|---|---|---|---|
| Cycle | Season, slowest | BTC month close against its 12-month mean | +5 % | -5 % | Mean over a year, wide margin |
| HTF | Season | BTC day close against its 200-day average | +2 % | -2 % | Research 28-12-26: the best documented slow rule; with 2 % margin it turns around 3.7 instead of 7.4 times a year (measured, below) |
| MTF | Weeks | BTC week close against its 12-week mean | +3 % | -3 % | `ref-1`, M |
| LTF | Days | BTC day close against its 12-day mean | +1.5 % | -1.5 % | `ref-1`, S |
| Fast | Hours | BTC 24-hour move in units of its own volatility | +0.5 | -0.5 | `ref-1`, P, without taker flow |

One input per lane, weight 1, boundary 1, Cycle influence 0. **Price only.** Taker flow, funding, open interest, liquidity and credit spread are shown as watched inputs; each may join only through the rule of the amendments (alone, one at a time, better than without, counted as an attempt).
How often each lane would have changed (BTC closes of Binance, August 2017 to 27 December 2026; **only how often, no return was looked at**):

| Lane | Up / middle / down | Changes a year | From up to down or back, a year |
|---|---|---|---|
| Cycle, ±5 % | 59 / 9 / 32 % | 2.3 | 1.0 |
| HTF, no margin | 52 / 0 / 48 % | 7.4 | 7.4 |
| HTF, ±2 % | 51 / 4 / 45 % | 15.1, mostly to and from the middle | **3.7** |
| MTF | 44 / 17 / 39 % | 11 | 4.7 |
| LTF | 39 / 27 / 34 % | 93 | 29 |
| Fast (on daily bars here) | 26 / 49 / 24 % | 226 | 93 |

Expected and said beforehand: Cycle and HTF mostly say the same (73 % of days equal, 14 % opposite), both are late (tops 11 to 84 days, lows 53 to 108 days at the 200-day average), and the fast lane changes often. That is what the evidence allows; no input was found that is early.

## Design

| # | What | PR |
|---|---|---|
| P1 | Package `api/analytics/direction_state/`: `accept.py`, `state.py`, `profile.py`, `state_map_v2.json`, exactly as spec (d) and (e). `accept` is the only place with the rule (AST test). Imports no store and never names `mutate` | 1 |
| P2 | The six words of the calculated side (calculated, needs limits, late, no data, open, not set up), their order and `blocked_by` as spec (d) | 1 |
| P3 | `start_model.json` with the table above and its sha256 in a test. `GET /api/direction/start-model` gives it with one sentence per input. The button in `DirectionConfigEditor` puts it in the draft. Nothing is saved by itself. **The source `btc.200d.distance` comes in the same PR** (from the cached daily bars: 200 consecutive closed days, else no value), so the button fills in a model that `_validate_config` accepts from the first day | 1 |
| P4 | `api/data/direction_computed_store.py`: folder `<DataRoot>/state/direction_computed/`, files and rights as spec; writes only through `api/data/cache.py`; a half-written last line is dropped | 2 |
| P5 | Dataset `direction_state` (domain `direction`, no provider), **off by default**, 00:40, 04:40 ... 20:40 UTC, and once after a saved version. It evaluates for the bar that closed 40 minutes before and keeps both times | 2 |
| P6 | `GET /api/direction/computed` as spec, without a state, a name of a state, a count or a total. `enabled: false` when switched off | 2 |
| P7 | The home page shows the calculated word of each lane in small beside the confirmed one, in the existing `DirectionWorkbench`, always with the word "calculated" and its time. The new dial stays V-2 | 2 |
| P8 | Fast lane: `fast.py`, the five sources of the spec, settings with `expected_version` (409 when old), every version kept. Closed 4-hour bars built from the hourly bars of the research store, read-only. A bar older than 8 hours: late | 3 |
| P9 | `direction_source_list.json` and dataset `direction_sources`; first entries, when `lake_fred_alfred` is on, `BAA10Y`, `T10Y2Y`, `DGS10`, VIX / VIX3M. Business-day rule as spec. The page never fails on a missing file; a listed source is retired, never deleted | 4 |
| P10 | Worker job `direction_replay {profile, start, end}`: evaluates every time again. First only for profiles with price inputs (F2); other inputs get the badge "no past" until Step 5 brings `catalogue_as_of`. Output in `<DataRoot>/research/direction/`. **Where the bars come from:** `build_catalogue` gets a parameter for the reader of daily bars. The site gives the cache, as today. The worker gives a reader on the research store: `catalog_store.as_of(..., availability="exchange_close")` on the hourly bars, a day only with all 24 hours. The rules and the calculation stay one piece of code | 5 |
| P11 | `/research/direction`, shell: share of time per state, number of stretches, changes a year, which lane blocks, how often unknown. Header of D-40. **No return, no price line with states on it.** For D-51: *question* "How often does each state occur, and what keeps the compass from a clear answer?"; *main surface* one table of the seven states; *budget* its own entry in the page budget file, measured in the build of PR 5 and set at that value plus the usual margin. The page count and the route guards of `web` go along in PR 5 | 5 |
| P12 | The guard of the units gets one rule more: neither the research worker nor a later `mysite-exec*` unit sees `state/direction_computed/`. For the worker `WORKER_READS` enforces it already; the test names the folder | 2 |

**Different from the spec, on purpose**

1. The spec has no starting model. Without one there is no compass (F1).
2. The spec lets V-1 wait for Step 5. Here only the replay of non-price inputs waits.
3. The spec shows nothing on `/` before V-2. P7 shows the calculated word early, small, because the owner needs to see it work for 60 days.
4. `btc.200d.distance` reads the cached daily bars and not the research store, so that the compass works while the store is off.
5. The replay reads Binance futures, the site the cached daily bars. So an answer near a boundary can differ. PR 5 measures on how many of the shared days since August 2020 each lane is the same; the page shows that number, and a lane below 97 % stops the PR until the cause is known.

## Out

The new dial and editor (V-2), screener (V-3), campaigns (V-4), use by the order program (V-5), other coins than BTC, proposals, sizes, any message when a lane changes, any return per state.

## Tests (each with a planted mistake that must fail)

1. V-G1: live, preview and replay give the same lanes for 90 days of fixtures with every word, with the same bars given through both readers; a copy of the rule elsewhere is found. The replay runs in a folder that has no `cache/` at all; a missing hour gives no day.
2. V-G2: `history.sqlite3` keeps its sha256 in every test and browser run.
3. V-G3: ids, tokens and digests of the 26 sources stay the same; the new one is number 27.
4. V-G4: a bar after `t` changes no answer at or before `t`; a bar that is still forming is not used.
5. V-G5: switch on or off, `GET /api/direction` differs only in its time stamp; `sources.json` missing, broken or old: the page answers.
6. V-G6: 81 combinations, one state each; a missing lane gives RG0; 216 steps up, none gives a worse state.
7. V-G7: a worse answer counts at once, a better one after two, a gap gives RG0, any starting row gives the same tail.
8. Starting model: the numbers equal the table (sha256); every source in it exists in the catalogue of that same PR; opening the button stores nothing; saving it goes through today's `configure`.
9. Fast lane: the same numbers as `ltf` through `evaluate`; one of six bars missing gives no reading, not a smaller sum.
10. Business days: 2010 to 2030, no "late" on a weekend or a US holiday.
11. Page: at 1440, 1280 and 375 px nothing moves when the calculated words arrive late or fail (lesson of #411); the words Bullish, Neutral and Bearish stay in the two files that may hold them.
12. No answer of `/api/direction*` contains a state, a count or a total. `/research/direction` contains no return (test on field names and texts).
13. Rehearsal with a copy of the real data: time and memory of one evaluation, and the replay from 2021 in minutes and MB.

## Acceptance

- PR 2 to 4 live and switched on by the owner: 30 days with all 180 evaluations present or explained (V-G17).
- The owner has saved the starting model or his own version of it.
- After 60 days he sees how the states occur and locks the map with a one-line PR.

## Risks

- **A slow compass is late by nature.** It softens falls more than it adds profit. The strategies must not be built as if it were early.
- **The names look like advice.** They stay on the research page; the home page has only the word per lane.
- **Memory of the PC:** the job runs inside the API. Limit in test 13: 100 MB more at most, else it reads fewer columns.
- **Way back:** the switch off, and the page is as before (V-G5).

## Answers of the owner (29-12-26)

1. The starting model as above: **yes**. He saves it himself and can change every number.
2. The home page shows the calculated word beside the confirmed one now, before the new dial: **yes**.

## Validate Contract

Round 1 (agy, 29-12-26, `e4751ff9`): CONDITIONAL, three findings, all worked in: the replay reads the research store (F4, P10, difference 5, test 1); the 200-day source is in PR 1 (P3, test 8); the D-51 data and the guard (P11, P12).

Gate: PASS (agy, round 2, 29-12-26, on `babdd753`)
