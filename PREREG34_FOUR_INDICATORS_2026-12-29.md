# PREREG34: moving-average cross, Supertrend, ADX and the engulfing candle on daily bars
Fixed 29 December 2026, before any result. Program: `indicator_lab.py` (`prereg34-v1`), second look: `critic.py`.

## Why
The owner saw good backtests of such rules on a website, each the best of some 850 to 1,100 settings. Four well-known kinds are tested here with the settings the textbooks and chart programs begin with. No setting was searched for, and the website's own settings are not used.

## Data
Daily bars from Upstox of today's NIFTY 500, September 2011 to 28 February 2025 (`funds_lab.read`, as PREREG32); later months stay closed. Bought are the 500 most traded stocks known at the last month's end (`test_lab.groups`, "all"). Companies that failed since are missing, which flatters: a "no" is safe, a "yes" only a candidate. These years were read by earlier tests with other rules; the level below pays for that.

## The rules
Shares only, bought, never sold short. Seen at a day's close, done at the next opening price; a stock that opens 4.5% or more away from its last close is not bought (`test_lab.Moves`). The first 200 bars of a stock give no purchase. A price step outside `reason_guesses.JUMP` ends a position and its history begins anew.

1. **Averages cross**: buy when the 20-day exponential average rises above the 50-day one; sell when it falls below.
2. **Supertrend (10, 3)**: buy when it turns up; sell when it turns down.
3. **ADX (14)**: buy when +DI rises above -DI while ADX is above 25; sell when +DI falls below -DI.
4. **Engulfing candle**: buy when a green candle covers the body of the red one before it and closes above the 200-day average; sell after 20 sessions.

Indicators: `technical_indicators.py`, the app's own.

**The money** is split evenly over all stocks held, at most 5% in one; what is not used rests without interest. A purchase or a sale costs 0.20%. Small trims to keep the parts even are not charged, which flatters.
**Every result counts against the average of the 500 over the same days**, for the money that is in stocks, so that a rising market is no merit.

## Judged, once, all four together
Months January 2016 to January 2025 (109). **CANDIDATE** needs all of:
1. chance of luck at most **0.0003%** (0.05 / 2^14, the lab's fourteenth part; `test_lab.chance_of_luck`, 400,000 draws);
2. above 0 to June 2020 and from July 2020;
3. the critic, above 0 each: one day later; twice the cost; each setting halved and raised by half; without the stock that gave most; without the best 5% of the months.

**NOT SHOWN**: anything else, and closed on these years.

## Described only
Before cost, cost, trades, share with a gain, the average trade after cost, the same against the average stock, sessions held, and what the money made a year beside the average stock (without the comparison taken off).

## What follows
Candidate: forward with pretend money first. Not shown: said in the app under what was tested. No real money in any case.

## Before the look
`--check`, no result: the demands of PREREG31 and at least 500 trades of each rule. Nothing is changed after it but a plain mistake of the program, and that is written here.
