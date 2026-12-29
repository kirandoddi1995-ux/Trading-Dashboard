# PREREG33: "4 hours, 1 hour, 15 minutes" on all F&O stocks
Fixed 29 December 2026, before any result. Program `picture_wide.py` (`prereg33-v1`); every rule comes unchanged from `picture_lab.py` (PREREG29, picture 2).

## Why again
PREREG29 did not judge this picture: 1,317 trades of 99 stocks, and in one month only 12, where 20 were asked for. Nothing of its result was printed or seen. The owner's picture deserves an answer, and more stocks give more trades.

## What is different
1. **All stocks with futures and options today** that have a usual traded value, about 200, in place of the 100 most traded.
2. A month needs at least **10** trades, not 20: with one line in place of two and no peeking in between, a month of ten is a noisy mean but a fair one.
3. Judged alone, with its own part of the lab's error budget, and with the critic.

Same: one-minute bars from Upstox, 3 January 2022 to 31 January 2025; all details of the rule, bought and sold short; entry one minute after the candle; cost 0.20% for both ways, which is too little for the smaller stocks: a "no" is safe.

## Judged, once
Mean result of a month's trades after cost, 37 months. **TOO FEW**: a month under 10. **CANDIDATE** needs all of:
1. chance of luck at most **0.0006%** (0.05 / 2^13; `test_lab.chance_of_luck`, 400,000 draws);
2. above 0 to June 2023 and from July 2023;
3. the critic, above 0 each: entered one candle later; twice the cost; without the stock that gave most; without the best 5% of the months.

**NOT SHOWN**: anything else, and closed on these years.

## Described only
Before cost, side drawn by lot, share with a gain, bought and sold.

## Before the look
`--check` counts stocks and trades of November 2024 to January 2025, no result. Nothing is changed after it but a plain mistake of the program, and that is written here. Outside market hours only.
