# Does a crowded coin announce trouble? A test on the past (SIMPLE plan)

- **Date**: 01-01-27. **Status**: PLANNED, no result seen. **Written by**: Claude. **Checked by**: Gemini (reviewer).
- **Owner's decision, 01-01-27**: "we can test the warning, no conclusions yet, reddit stays as it stays a valid source to measure narrative, mindshare".

## In plain words

Two studies of the literature say: a crowd around a coin does not tell that it will rise, but it may tell that wild weeks or a fall come. Some signs of a crowd have years of history for free. We test those on the past, with rules fixed here. The result says something about a **warning**. It says nothing about whether a source measures narrative or mindshare well: no source is removed or loses weight because of it.

## What cannot be tested yet

Telegram, Reddit, news, YouTube, TikTok and Farcaster have days or weeks of history. They get exactly this test later, unchanged, when 52 weeks are complete. Until then the page says "not tested".

## Data

| What | From | Size |
|---|---|---|
| Candles of a day: price, dollars, number of trades, share of buyers | Binance Vision, USD-M, monthly files, all 935 USDT markets, also those that disappeared | measured for BTC 0.18 MB; all together under 0.2 GB |
| Funding | same, monthly files | under 0.1 GB |
| Open interest in coins, all accounts and large traders, one file a week (Sunday) | same, `metrics`, only for a coin in a week in which it takes part, and the four Sundays before | about 6 KB a file, estimated under 0.6 GB |
| Wikipedia views by people (`agent=user`), English | Wikimedia, the article list we have; only coins on it | small |

Terms of Binance Vision 1.1 (21-12-26), clause 4.2, allow this for the owner's own use. Nothing goes into the live stores: one folder of its own on the PC, not in git. Coins on excluded venues do not matter here; only Binance is read.

## Who takes part

Each Sunday (UTC, after the close): the 76 USDT markets with the most dollars traded in the 30 days before, with at least 60 days of candles, without stablecoins, gold, stocks and indices (the list of excluded names is saved before the calculation). Chosen with what was known that day, so dead coins take part. A market that stops trading in the week after: its last price counts, and the week counts as a fall if that price is at or below the line of Y2. How often this happens is reported.

## The six signs, all known on that Sunday

Ratio = ln(mean of the last 7 days / mean of the last 30 days). High = more crowded.

| # | Sign | Exactly |
|---|---|---|
| S1 | More trades | ratio of the number of trades |
| S2 | Smaller trades | minus the ratio of dollars per trade |
| S3 | More open futures | ln(open interest in coins on Sunday / mean of the four Sundays before), last reading of each day |
| S4 | Buyers pay more | mean funding of 7 days, per day |
| S5 | The public more bullish than large traders | ln(`count_long_short_ratio`) − ln(`sum_toptrader_long_short_ratio`), last reading |
| S6 | More people read about it | ratio of Wikipedia views, for coins with an article |

Each sign becomes a rank among the coins of that day, as a normal score. A missing sign is left out, never filled.

## The two questions

- **Y1, wild**: ln of the realized volatility of the next 7 days (root of the sum of squared daily log returns, with 0.0001 under the logarithm as a floor).
- **Y2, fall**: 1 when the log return of the next 7 days is below −1.5 × (volatility of the last 30 days × √7), else 0.

**What the price already tells** goes in beside it every time: ln volatility of 1, 7 and 30 days; return of 7 and of 30 days; the size of the 7-day return without its direction; ln dollars traded of 30 days; the ratio (7/30) of dollars traded. For S1 and S2 the last one is essential: trades = dollars / size.

## The sum

1. Every Sunday one regression over the coins (ordinary least squares, all columns standardized on that day) of Y on one sign plus the controls. One number per week: the coefficient of the sign. A week with fewer than 30 coins that have the sign is left out (S6: 20).
2. The mean of those numbers, with a Newey-West error over 8 weeks.
3. **First part: 2021-01-03 to 2024-12-22. Second part: 2025-01-05 to 2026-12-20.** The second part is calculated once, after the first part is saved with its digest. There is a gap of one Sunday between them so that no outcome of the first part lies in the second.
4. 6 signs × 2 questions = 12 tests. In the first part: one-sided 5 % after Holm over the 12. Only what passes goes to the second part: one-sided 5 % after Holm over those that passed.
5. **Large enough to matter**, in the second part, for what passed both: with the sign, the squared error of Y1 (or the Brier score of Y2) for weeks not used to estimate is at least **1 % lower** than without it. Estimated with the average coefficients of the 104 weeks before each week; columns standardized on the day; Y1 measured against the average of that day.

**Warning works** for a sign and a question = points 3, 4 and 5 all hold. Otherwise: "not shown". Nothing in between, and no second try with other windows; another rule is another test with its own plan, and the count of 12 goes on.

## Reported, decides nothing

Every one of the 12 outcomes with its interval, also the failures; the same per year; how often a fall came in the 10 % most crowded coins against coins with the same volatility (nearest neighbour on the three volatilities); how many coins have each sign; the smallest effect this test can find (calculated from the first part's error, before the second part is opened).

## What is not in it

No strategy, no position, no profit: no such number is calculated, so the rule "no strategy return before the ledger of Step 6" holds. The page and the score do not change; what we do with the result is a new decision of the owner.

## Steps

1. `api/analytics/attention/warning_test.py`: pure functions (signs, controls, outcomes, weekly regression, Newey-West, Holm, error out of sample). NumPy only.
2. `api/scripts/warning_test.py fetch | first | second | report`. `second` refuses without the saved first part and refuses a second run. `first` refuses when the code differs from a commit on `main`, and writes the commit, the digest of the data and the time.
3. Tests with made-up data (below), review, merge. **Only then** `fetch` (at most 0.9 GB, stops there), `first`, `second`, `report`, on the PC.

## Proof

| # | Requirement | Test |
|---|---|---|
| T1 | Nothing from after Sunday is in a sign or a control | Change every value after the Sunday: signs and controls stay the same to the last bit |
| T2 | No false warnings | 400 made-up markets in which the signs follow volatility and volume but add nothing: at most 7 % give any pass in the first part |
| T3 | A real effect is found | Made-up markets with a planted effect of 0.05 standard deviations on Y1: found in at least 80 % |
| T4 | Dead coins take part | A market that stops and falls is counted; a market that did not exist yet is not |
| T5 | Newey-West, Holm and the regression | Against a second, plain way of calculating, equal to 1e-10 |
| T6 | The order | `second` without `first`, twice, or with other data or code is refused |
| T7 | Missing signs | Left out, never zero; too few coins leaves the week out |

T2 and T3 run short in CI with fixed seeds and once in full on the PC; the full numbers go into the report.

## Risks

- Today's list of Wikipedia articles is made from coins that still live: S6 is too rosy. It is reported with that remark and can pass only as "shown among coins of today".
- Binance may have repaired old files later. The digest fixes what we used.
- Crowds on Binance futures are not all crowds.

## Validate Contract

Gate: (waits for the reviewer)
