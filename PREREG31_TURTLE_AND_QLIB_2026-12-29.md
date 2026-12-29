# PREREG31: the Turtle rules, and Qlib's 158 price measures
Fixed 29 December 2026, before any result. Program: `classics_lab.py` (`prereg31-v1`), second look: `critic.py`.

## Data
Daily bars from Upstox of today's NIFTY 500, September 2011 to 28 February 2025 (`touch_model.read`, as PREREG25 and 28); later months stay closed. Bought are only the 100 most traded stocks (`test_lab.groups`, known at the last month's end). Companies that failed since are missing, which flatters: a "no" is safe, a "yes" only a candidate. These years were read by earlier tests with other rules; the level below pays for that.

## The rules
Shares only, no short sales. Every purchase and every sale costs 0.20%. Every result counts **against the average large stock over the same days**, so that a rising market is no merit.

**Turtle, system 1 and system 2** (the published original rules, as in Carm1ne6/quant-strategies). N: 20-day smoothed true range. System 1 buys when the price passes the highest of 20 days and leaves below the lowest of 10; system 2: 55 and 20. Bought at the broken price, or at the opening price when that is higher. Each unit risks 0.02% of the account on one N; a further unit each half N, four at the most; all are sold 2 N below the last purchase. System 1 leaves out a break when the one before it would have won, unless the highest of 55 days is passed too. A new break counts once the one before it has ended. Not taken over: short sales, the limits by market group, the smaller account after losses. When purchase and stop fall on one day the stop counts; a position carried into a day leaves at the first line it meets, or at the opening price when that is already beyond it. A price step outside `reason_guesses.JUMP` ends a position at the last close.

**Qlib, ten a week.** Microsoft Qlib's 158 measures ("Alpha158") from open, high, low, close and volume at the last session of each week; the mean of high, low and close stands for the volume-weighted price, which daily bars do not have. A gradient-boosted model with Qlib's own settings (rate 0.2, 210 leaves, depth 8, L2 581; it has no L1, and draws no part of rows or columns) learns the rank of each stock's next five sessions, open to open, within the 500. One model for each year from 2016, taught on all weeks from July 2012 whose outcome was known before that year; the last 52 of them only tell when to stop. The ten best of the 100 are bought at the next open and kept five sessions, in a week with a holiday until the next ten come; what stays is neither sold nor bought. As in the lab, a stock that opens 4.5% or more away from its last close is not taken (`test_lab.Moves`).

## Judged, once, all three together
Months January 2016 to January 2025 (109). **CANDIDATE** needs all of:
1. chance of luck at most **0.0024%** (0.05 / 2^11, the lab's eleventh part; `test_lab.chance_of_luck`, 400,000 draws);
2. above 0 to June 2020 and from July 2020;
3. **the critic** (new, from the idea in Carm1ne6/quant-desk-24-7): above 0 in every variant: one day later; without the best 5% of the months; Turtle: entry and exit days each halved and raised by half; Qlib: kept two and eight sessions instead of five.

**NOT SHOWN**: anything else, and closed on these years.

## Described only
Before cost, cost, trades, share with a gain, how many of the ten change each week, the model's rank correlation.

## What follows
Candidate: forward with pretend money first. Not shown: said in the app under what was tested. No real money in any case.

## Before the look
`--check`, no result: 109 months, at least 95 large stocks with a price each session, 235 to 252 sessions a year from 2012 to 2024. Nothing is changed after it but a plain mistake of the program, and that is written here.

## From now on
Every new registered test names its variants for `critic.review` before the look.

# The look, 29 December 2026 (run 52438731638 check, 52440499903 study)
The check: 109 months, at least 99 large stocks with a price, 243 to 252 sessions a year. All three: **NOT SHOWN**, closed on these years.

| % a month against the average large stock | Turtle, system 1 | Turtle, system 2 | Qlib, ten a week |
|---|---|---|---|
| after cost | -1.53 | -0.91 | -0.88 |
| before cost | -1.03 | -0.67 | +0.56 |
| cost | 0.49 | 0.24 | 1.44 |
| to June 2020 / from July 2020 | -1.59 / -1.47 | -0.90 / -0.93 | -1.25 / -0.51 |
| chance of luck | 100% | 100% | 100% |
| best variant of the critic | -0.91 (a day later) | -0.55 (a day later) | -0.85 (kept eight sessions) |

Described: Turtle 5,894 and 2,849 trades, 20.6% and 16.5% with a gain. (The Turtle's months are per rupee of account at 0.02% risk a unit, so their size depends on that choice; their sign does not.) Qlib: rank correlation 0.037 over 477 weeks, 83% of the ten change each week.

Two notes. The model learned from the first month in which a member is known (a year of prices is needed, so autumn 2012), not from July 2012 as written above; nothing was judged there. And because the stop counts when purchase and stop fall on one day, the Turtle rules were run once on random prices with a path inside each day, where the truth is 0: -0.07% to +0.21% a month before cost. That rule does not explain the loss.

What is left: Qlib's order is a little better than chance, as other tests of this lab found for short terms, and worth less than half of what trading it costs.
