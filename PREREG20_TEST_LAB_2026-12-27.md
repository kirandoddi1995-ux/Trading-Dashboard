# PREREG20: the test lab, batch 1 (v1, 27 Dec 2026, before any figure was worked out)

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
