# PREREG25: how likely is it that a price is touched? (v1, 28 Dec 2026, 05:45 IST, before any figure of it)

## Why
PREREG17's range passed: the app knows how far a stock usually ENDS from tonight's price. A stop or a target works differently: it is reached when the price only touches it on the way. Kiran sets stops and targets; "a fall of 4% is touched within a week in 27 of 100 such cases" is what he needs to place them, and a stop inside the ordinary noise is the usual way to lose. This is again how far, never which way, and no buy or sell signal.

## Data
Upstox's daily bars (opening, highest, lowest, closing price; splits and bonuses worked in) of the NIFTY 500 of the day of the run, 1 September 2011 to 28 February 2025. March 2025 onwards stays closed: the last day asked for is 28 February 2025. The exchange's website is not read.
Limits known beforehand: these are the companies that are in the index today. Those that failed are missing, so great falls are a little too rare here. Ordinary dividends are not worked in. The live ranges have the same source and the same stocks. Companies listed after February 2025 have no bars here (the first check, run 52197087457, stopped at 467 of 500 stocks for that reason; nothing but that number was seen).
A session: at least half of the stocks listed by then have a close (`reason_guesses.frames`). A stock's session without a bar counts as no move. A step from close to close outside `ranked_lists.JUMP` blanks every window it touches. A highest or lowest price further from that day's close than `JUMP` is a wrong figure: the higher or lower one of opening and closing price is taken.

## The forecast
Horizons 1, 5 and 20 sessions, from tonight's close. Two sides: the highest price of the horizon against the close (up), the lowest (down).
- The expected size of the move is PREREG17's, made the same way (`range_model.inputs`, `learn`, `expected`), learnt every January from the days before that year whose windows had ended before it, September 2012 on.
- The chance that a distance d is touched is the share of those same past cases, all stocks and days together, whose excursion divided by its expected size was at least log(1 + d), or -log(1 - d) downwards, divided by tonight's expected size. No shape is assumed, nothing is tuned.
- Judged at seven distances: 1, 2, 3, 5, 8, 12 and 20%.

## What it must beat, on the same cases
- `own_year`: how often the stock itself touched that distance in its last 250 windows of that length that had ended by tonight.
- `textbook`: 2 x (1 - normal distribution(distance in logs / (standard deviation of the last 20 daily log moves x root of the sessions))), at most 1.

## Judged, for each horizon alone. Closes from 1 January 2016 to 28 February 2025 whose window is known
PASSED needs all four, on both sides:
1. **It happens as often as it says**: all cases and distances sorted by the chance said, in tenths around 10%, 20%, ... 90% (5 to 15%, ..., 85 to 95%). In each of the nine, touched less said is within 4 points. A group with fewer than 1,000 cases is not judged; at least six must be.
2. **In most years**: over the cases with a chance said between 5 and 95%, touched less said is within 6 points in at least 7 of the 9 full years 2016 to 2024.
3. **For calm and wild stocks**: the same within 4 points in each fifth of the day's stocks by expected size.
4. **Better than both**: the mean squared error of the chance (Brier), both sides and all distances together, is lower than that of `own_year` and of `textbook`. By month (110; 109 for 20 sessions, because no such window begun in February 2025 is over by the last day read): `ranked_lists.interval` of the other's less the forecast's, blocks 3, 6 and 12 months, 10,000 draws, seed 20261229, points 0.05% and 99.95%, above 0, and above 0 in both halves (to July 2020, from August 2020).

This is batch 5 of the test lab: wrong in at most 0.15625% of cases, three horizons at 0.05% each.

Described only: the shares themselves by group, March 2020, how often each distance was touched, cases left out.

## What follows
- PASSED: where a stop or a target is set (position size, plan check, company page, the helper) the app says how many of 100 such cases touched it within the horizon. Live it takes the expected size that PREREG17 stores every morning; its table of excursions is the one this run works out against exactly that expected size (`stock_ranges.LEARNT`) over all windows that ended before 2025. Every morning's stored ranges allow the later count of how often it was right.
- NOT PASSED: that horizon is not shown and not tried again on these years with other inputs or distances.
- The chance that the target comes before the stop is another question; nothing is said about it.

## Before the look
`--check`: sessions of each full year (244 to 252 needed), stocks with a year of prices by year, wrong highs and lows, jumps. No touch is counted.

## Result, 28 December 2026, 07:44 IST (one look, run 52206793627; the check before it, run 52202328821, was clean: 467 stocks with bars, 243 to 252 sessions a year, 108 jumps blanked, 72 wrong highs and 80 wrong lows put right)
**PASSED for one week. NOT PASSED for the next session and for one month.**

| | verdict | cases a side and distance | largest gap in a group, points | in a fifth, points | squared error below `own_year` | below `textbook` |
|---|---|---|---|---|---|---|
| next session | NOT PASSED | 824,040 | 4.4 | 3.5 | 2.08% | 4.38% |
| one week | PASSED | 821,468 | 3.3 | 1.7 | 1.77% | 3.91% |
| one month | NOT PASSED | 811,841 | 1.1 | 2.6 | 3.48% | 4.59% |

- One week, touched when it said about 10 / 20 / ... / 90 in 100: down 9.4 / 19.7 / 29.4 / 39.5 / 49.2 / 58.7 / 68.4 / 78.8 / 83.2 (said 9.3 / 19.8 / 29.9 / 40.1 / 50.2 / 60 / 70.1 / 80.1 / 86.5), up 8.7 / 18.7 / 28.6 / 38.8 / 48.9 / 58.8 / 68.6 / 79.1 / 87.7 (said 9.4 / 19.8 / 29.9 / 40 / 50.1 / 60.1 / 69.9 / 80.3 / 88.9). All nine full years within 6 points on both sides. Both intervals above 0, in both halves.
- Next session: one of the seventeen groups with enough cases was 4.4 points off (rises said to come in 87 of 100 cases came in 82); 4 were allowed. Everything else passed.
- One month: falls were 10.1 points more often than said in 2018 and 6.3 and 8.4 points less often in 2017 and 2023; only six of nine years stayed within 6 points.
- March 2020, one week: falls touched in 77.7 of 100 cases, said 54.5.

Reading: for a week the app can say how often a stop or a target is touched, and it comes true. It says nothing about which way, nor which of the two comes first. The other two horizons are not shown and not tried again on these years. Live: release PR 334, `touch_chance.py`.
