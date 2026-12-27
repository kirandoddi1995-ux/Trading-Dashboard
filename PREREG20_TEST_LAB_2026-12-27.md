# PREREG20: the test lab, batch 1 (v1, 27 Dec 2026; result below)

## Why
Kiran, 27 December 2026, 10:18: go on testing without stopping, many kinds, many scenarios. His question is always the same: which 1 to 10 stocks go up or down, and how often is that right?
Thousands of tests find hundreds of "winners" by luck alone. So the lab searches in one stretch of years and judges in another, and all its batches together may be wrong once in twenty.
This replaces points 1 to 3 of the decision of 25 December (one idea at a time). Point 4 stays: stop date 30 June 2027, no real money before something passes.

## Data
The exchange's daily files kept for PREREG12 (12 September 2011 to 7 March 2025: open, close, traded value, delivered share; bonuses, splits and dividends worked in) and the option figures kept for PREREG19 (from September 2012). Stocks: the 500 most traded of the last month's end (`month_model.members`); `large` = the 100 most traded of them.
Nothing of after 7 March 2025 is read.

## One test
Each evening the 10 stocks at one end of one signal are chosen. In at the next session's open. A test is one combination of:
- **signal**: 44, listed in `test_lab.signals`: past moves of 1 day to 1 year, day and night parts, distance from averages, highs and lows, swings, best and worst day, runs, tie to the market, traded value, delivery, size, the same month a year ago, option prices;
- **end**: the 10 highest or the 10 lowest;
- **side**: bought from all 500, bought from `large`, or sold short from `large`;
- **held**: the same day to its close; 1, 5 or 20 sessions, to the open (a new tenth, fifth or twentieth every day, so that every day counts);
- **scenario**, known the evening before: always; the average stock above or below its 200-session mean; calm or wild (20-session swings of the average stock against their own last year's middle); after a day on which the average stock fell or rose by more than 1%.

44 x 2 x 3 x 4 x 7 = 7,392 tests. A stock that opens 4.5% or more from its last close, or does not open, is not traded. Not measured: whether the open price could be had, and whether a stock locked at its limit could be sold.

**Result of a test**: by month, the sum over the sessions of what the ten made less what the average stock of the same group made (sold short: the other way round), after cost. Cost: same day 0.20% in and out; bought and held 0.25% a side for `large`, 0.50% for others; sold short and held 0.20% a side (futures). A purchase keeps its number of shares until its day of sale. A stock chosen again on that day is kept: only what is really bought and sold costs. What ends at the first open of 2019 does not count for the search.

## Search: January 2013 to December 2018 (72 months)
t = mean over its standard error. The best test of each signal, end and side; of these the 20 with the highest t, if t is at least 2 and they traded on at least 200 sessions.

## AI models
Two that learn from all 44 signals at once (each as its rank among the day's stocks): a weighted sum, and decision trees that also see the four market states. They learn to order the stocks of a day by what they did after it. For each year from 2019 they learn from January 2013 up to the last case that had ended before that year. The 10 best of `large` are bought, the 10 worst sold short, for each of the four holding times: 16 tests. No other setting is tried.

## Judged: January 2019 to January 2025 (73 months), once
The chosen tests, the 16 of the models, and the mean of the chosen ones (each over its own spread in the search): at most 37, one family.
**CANDIDATE** needs both:
1. the chance that the best of 37 lucky tests looks this good is at most **2.5%** (circular block bootstrap of the months, all tests drawn together, highest t of each draw, blocks 3, 6 and 12 months, the largest of the three, 10,000 draws, seed 20270820);
2. above 0 in both halves (to December 2021, from January 2022).

A CANDIDATE is no signal yet: it goes to the sealed months (March 2025 to November 2026), once, under its own rules written before, and then forward.

## Further batches
Other signals, stocks, times or scenarios are a new batch with its own rules, written before. Batch n may be wrong in 5% / 2^n: 2.5%, 1.25%, 0.63% ... so that all batches together stay under 5%, however many there are. A batch may not reuse a test of an earlier one. Every batch, also the empty ones, is listed in the app.

## Described only
How many of the 7,392 looked good in the search (t of 2 or more), how many luck alone gives, and how many of those were still above 0, and still at 2, in the years judged: counts, no names. For each judged test: how often its stocks went the called way and how often they beat the average stock.

## What was seen before
2016 to February 2025 was read by PREREG11 to 13, 15 to 17 and 19, and 2019 to 2023 by PREREG9: monthly signals (strength, near the high, swings, delivery and others) held a month, 50 stocks, not shown. Their results are known; signals held a month here are related to them. Published work on most of these signals covers years before 2019.

## Before the look
`--check`, no result: sessions, stocks a day in both groups, how much of each signal is known, how often each scenario holds. The look is taken only if every signal except the three from options is known for at least 90% of the stocks from 2013 on, the option ones for at least 60% of `large`, and each scenario holds on at least 5% of the sessions of both stretches.

## The check, 27 December 2026, 11:17 IST (run 52064079761), before the look
`ready`: true. 1,483 and 1,511 sessions; signals known for 99.8 to 100%, the option ones 91%; each scenario on at least 14% of the sessions; 1.35% of the choices not tradable at the open. In the weakest month only 276 stocks traded enough, not 500 (PREREG12's rule).

## Result, 27 December 2026, 11:50 IST (one look, run 52064456103)
**No CANDIDATE.** 7,392 tests searched. 5 looked good (t of 2 or more); luck alone, if trading cost nothing extra, gives about 214. Costs push almost everything below 0. Of the 5, 3 were still above 0 in the years judged and 0 still good. Three were different enough to be judged, with their mean and the 16 of the models: a family of 20.

| test | % a month after cost | t | chance of luck | halves | went the called way % | further than the average stock % |
|---|---|---|---|---|---|---|
| decision trees, short, same day | +1.48 | 2.56 | 9.4% | +1.83 / +1.14 | 59.5 | 60.0 |
| weighted sum, short, 20 sessions | +1.17 | 1.72 | 31.1% | +1.91 / +0.45 | 50.6 | 57.7 |
| decision trees, short, 5 sessions | +0.96 | 1.42 | 45.1% | +1.36 / +0.56 | 52.7 | 57.4 |
| decision trees, short, 20 sessions | +0.92 | 1.39 | 46.5% | +1.64 / +0.23 | 51.6 | 58.3 |
| move_year, highest, bought of 500, 20 sessions, wild | +0.28 | 0.76 | 79.6% | +0.65 / -0.08 | 54.2 | 48.4 |
| from_low_year, highest, bought of 500, 20 sessions, wild | +0.20 | 0.56 | 87.0% | +0.40 / +0.01 | 53.3 | 48.0 |
| mean of the chosen | +0.04 | 0.44 | 90.7% | +0.14 / -0.06 |  |  |
| weighted sum, short, 5 sessions | +0.09 | 0.15 | 96.7% | +0.45 / -0.25 | 50.9 | 55.8 |
| weighted sum, short, same day | -0.04 | -0.07 | 98.6% | +0.32 / -0.38 | 58.3 | 58.7 |
| from_low_year, lowest, short of large, 20 sessions, calm | -0.07 | -0.30 | 99.6% | +0.14 / -0.28 | 45.7 | 52.7 |
| decision trees, short, 1 session | -0.39 | -0.56 | 99.9% | +0.75 / -1.50 | 54.7 | 58.5 |
| weighted sum, bought, 20 sessions | -0.33 | -0.79 | 100.0% | -0.23 / -0.43 | 56.6 | 49.3 |
| decision trees, bought, 20 sessions | -0.37 | -0.97 | 100.0% | -0.01 / -0.72 | 56.6 | 48.2 |
| decision trees, bought, 5 sessions | -0.68 | -1.94 | 100.0% | -0.53 / -0.81 | 55.3 | 49.7 |
| decision trees, bought, same day | -0.81 | -2.20 | 100.0% | -0.95 / -0.69 | 49.1 | 52.0 |
| weighted sum, bought, 5 sessions | -0.97 | -2.55 | 100.0% | -0.91 / -1.03 | 55.5 | 49.6 |
| weighted sum, short, 1 session | -2.29 | -3.46 | 100.0% | -1.32 / -3.23 | 53.0 | 56.0 |
| weighted sum, bought, same day | -1.69 | -4.82 | 100.0% | -2.16 / -1.24 | 48.3 | 51.7 |
| decision trees, bought, 1 session | -4.60 | -10.16 | 100.0% | -4.39 / -4.80 | 53.6 | 50.9 |
| weighted sum, bought, 1 session | -4.75 | -12.43 | 100.0% | -4.58 / -4.92 | 52.7 | 49.4 |

(The mean of the chosen is in units of their own spread, not in %.)

**What an ordinary stock of the 100 largest did in the same years** (no signal used, run 52068223064, 149,391 cases): from open to close it fell in 54.5% of cases, 0.13% a day in the mean, and ended below the average stock in 52.8%. After 1, 5 and 20 sessions it had risen in 50.1, 52.7 and 54.8%.

Reading:
- Nothing passes: the best needs a chance of luck of at most 2.5% and has 9.4%.
- The best is the question asked: the ten stocks the decision trees expect to do worst, sold short from open to close. They fell in 59.5% of 14,684 cases against 54.5% for an ordinary large stock, and did worse than the average one in 60.0% against 52.8%. After cost they beat the average stock in both halves. Before cost that is 0.27% a trade; 0.20% goes in cost.
- The bought lists of the models also went the called way a little more often than ordinary stocks (decision trees, same day: 49.1% rose, against 45.0%), but none of them beat the average stock after cost.
- The open is the weak point: it was taken as the price had. If openings are simply too high for these stocks, nobody can sell at them.

What follows: these years are read; none of this is tried on them again to look for something better. The one trace may be tried where it can only fail (with real prices some minutes after the open) and on days that do not exist yet, under its own rules.
