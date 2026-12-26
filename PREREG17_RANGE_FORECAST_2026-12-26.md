# PREREG17: how far will a stock move? (v1, 26 Dec 2026, before any figure was computed)

## Why
Kiran, 26 Dec 2026, 17:18: the app must predict more, like an AI expert would. Which way a stock goes is nearly luck in all tests here (PREREG7 to 13). How far it goes is another matter: calm and wild times last, in every market studied (Bollerslev, Hood, Huss and Pedersen, "Risk Everywhere", 2018). A forecast that can be right is a range with a chance: "in 8 of 10 cases the price will be between A and B". It does not say up or down and is no buy or sell signal. It answers whether a stop or a target lies inside the usual noise, and how much one position can lose.

## Data
The daily files of the exchange kept for PREREG12: September 2011 to 7 March 2025, every share, dead companies included, moves corrected for splits, bonuses and dividends (`results_hold.returns`). Stocks of a day: the month's 500 (`month_model.members`, ranked on the last session of the month before). Judged: closes from 1 January 2016 to 28 February 2025. March 2025 onwards stays closed.

## The forecast
Three horizons, from tonight's close: 1, 5 and 20 sessions. The move is the sum of the daily log moves; every one of the days must be known.
- Six inputs, all known at the close: the stock's usual daily move (mean of the absolute log moves) over the last 5, 20, 60 and 250 sessions, and the mean of the 5- and 20-session figures over the day's stocks (is the whole market calm or wild).
- The expected size of the move is a weighted sum of the six. Weights: least squares over all stocks and days together, move and inputs both divided by the stock's 60-session figure so that calm and wild stocks count the same; never below a quarter of that 60-session figure.
- The range: expected size times the 10% and the 90% point of (move / expected size) in the years learnt from.
- Learnt every January from all days before that year whose move had ended before it, September 2012 on. No other version, no other input, nothing tuned.

## What it must beat, on the same stocks and days
- `own_year`: the 10% and 90% points of the stock's own moves of that length ended in the last 250 sessions. What a careful person reads from a year's chart.
- `textbook`: plus and minus 1.2816 times the spread (standard deviation) of the last 20 daily moves times the root of the number of sessions.

## Judged, for each horizon alone
PASSED needs all three:
1. **Right as often as it says**: the price ends inside the range in 77% to 83% of all cases, and in 74% to 86% of the cases of at least 7 of the 9 full years 2016 to 2024.
2. **Right for calm and for wild stocks**: each day's judged stocks (those whose move is known) cut into five by the width of the range; inside in 74% to 86% of the cases in each fifth.
3. **Sharper than both**: the usual penalty for a range (pinball loss of its two ends, in % of price) is lower than that of `own_year` and of `textbook`. By month (110), penalty of the other less penalty of the forecast: `ranked_lists.interval`, blocks 3, 6 and 12 months, 10,000 draws, seed 20270601, points 0.4% and 99.6% (three horizons), above 0, and above 0 in both halves (to July 2020, from August 2020).

Described: width, how often the wildest and the calmest fifth moved more than 5%, the share that ended higher, March 2020, cases left out because a day was missing.

## What follows
- PASSED: the app shows this range for each stock at that horizon, made every evening and stored before the next session, and beside it how often the stored ranges of the last days were right. "What is proven" gets its first yes, with the words "how far, not which way".
- NOT PASSED: that horizon is not shown and not tried again on these years with other inputs.
- Either way no list, score or stop of a running count changes.

## What was seen before
These years were read for returns many times, never for ranges. That calm and wild times last is known beforehand; the open questions are whether the range is right as often as it says and beats the two simple ways.

## Limits
Results days, budgets and other known dates are not used: on such days the range is too narrow. A range says nothing about the worst case beyond it: 1 in 10 ends below it. End of the horizon only, not the path to it. A session without a trade counts as no move, and so does the time after a stock stops trading; a move over an ex-date that cannot be read is left out (counted), and so are the closes of February 2025 whose 20 sessions go beyond 7 March 2025.

## Before the look
`--check` gives the sessions of each full year and the longest gap between two sessions. A trading day missing from the files would make a move of two sessions look like one. The look is taken only if every full year has as many sessions as the exchange held (between 244 and 252 in these years) and no gap is longer than 5 days that a weekend and holidays do not explain.

## Result, 26 December 2026, 18:26 IST (one look, run 51950584291; the check before it, run 51950275712, was clean)
**PASSED for all three horizons.** 9 years and 2 months, 500 stocks a day, about 1.1 million cases each.

| | next session | 5 sessions | 20 sessions |
|---|---|---|---|
| Inside the range (it says 80%) | 79.9% | 79.8% | 79.6% |
| Full years within 74 to 86% (7 of 9 needed) | 9 | 9 | 8 (2020: 73.7%) |
| Calmest to wildest fifth | 78.7 to 81.5% | 79.2 to 80.6% | 79.2 to 79.8% |
| Penalty below `own_year`, interval | 3.1%, above 0 | 2.9%, above 0 | 5.8%, above 0 |
| Penalty below `textbook`, interval | 3.8%, above 0 | 3.7%, above 0 | 4.7%, above 0 |
| Usual width, low to high end | 5.2% | 12.6% | 26.2% |
| Moved over 5%: calmest / wildest fifth | 1.7 / 11.9% | 16.0 / 44.1% | 47.1 / 69.5% |
| Ended higher | 48.1% | 50.2% | 53.0% |
| March 2020 | 64% | 44% | 47% |

Reading: the range is right as often as it says, for calm and wild stocks alike. It is only a little sharper than the two simple ways. In a sudden crash it is wrong half of the time. It says nothing about the way: over a day or a week a stock ended higher about half of the time.

## Live (fixed before the first stored morning)
`range_live.py`, each morning before 09:00: the NIFTY 500 instead of the month's 500 most traded; Upstox's adjusted daily closes (ordinary dividends not worked in) instead of the exchange's files; the weights and points of the look's last year of learning (to December 2024), never learnt anew without a new version. Beside the ranges the app shows how many of the stored ones were right. If after 60 stored days fewer than 74% or more than 86% of the one-session ranges were right, the app says so.
