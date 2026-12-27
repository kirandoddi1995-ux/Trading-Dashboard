# PREREG19: do option prices make our range better? (v1.1, 27 Dec 2026; result below)

## Why
Kiran, 27 Dec 2026, 03:06: test "which range is right more often: ours, the options', or both together", like an AI expert. PREREG17's range uses only what a stock did. Option prices hold what buyers and sellers expect, results days and other news ahead included. In the markets studied, volatility implied by options forecasts later volatility about as well as or better than its past, and the two together often better than either (Poon and Granger, "Forecasting Volatility in Financial Markets: A Review", 2003; Busch, Christensen and Nielsen, 2011). Whether this holds for single stocks in India, where few strikes trade, is open.

"Right more often" alone is a poor yardstick: a range wide enough is always right. So all ranges are meant to hold 8 cases in 10, and the question is which one does so and is sharper.

## Data
- Prices, stocks of a day, corrections: exactly those of PREREG17 (`old_days`, `month_model.ready`).
- Options: the exchange's end-of-day F&O file of every session from 3 September 2012 to 31 December 2024. Probe of 27 Dec 2026 (run 52012816005, counts only): there for every day asked since 2008; 116 to 222 stocks a day with a call and a put traded near the price from 2012 on. Files of 2025 and later are not asked for.
- Judged: closes from 1 January 2016 to 31 December 2024 (108 months), only stocks among the month's 500 that have an option figure that day. All ranges are judged on the same cases.

## The option figure of a stock and day
- Only contracts traded that day, at their closing price. The forward price is the settlement price of the stock's future of the same expiry.
- Expiry: the first with at least 7 calendar days left; if it has no usable strike, the nearest with at least 2 days left that has one.
- Strikes at which both the call and the put were traded, within 5% of the forward, the 3 nearest to it. The implied volatility (Black 1976, 6% a year, calendar days over 365) of call and put is averaged at each strike, then over the strikes. Below 5% or above 300% a year, or none: no figure.

## The ranges, for 1, 5 and 20 sessions
- **ours**: PREREG17's forecast unchanged, learnt from all 500 stocks as registered there.
- **both**: PREREG17's six inputs and two more: the stock's option volatility as a daily move (a year's figure over the root of 252, times the root of 2/pi), and the mean of that over the day's stocks. Weights and the 10% and 90% points learnt as in PREREG17 (least squares, move and inputs divided by the stock's 60-session figure, never below a quarter of it), each January, from all earlier cases with an option figure whose move had ended.
- **ours, same cases**: the six inputs, learnt from the same cases as `both`. Without it a gain could come only from learning on large stocks.
- Described only: **options**, the two option inputs alone, learnt the same way; **options as they come**, plus and minus 1.2816 times the volatility times the root of the sessions over 252, nothing learnt.

No other input, expiry rule or form is tried on these years.

## Judged, each horizon alone
`both` PASSED needs all four:
1. **Right as often as it says**: inside in 77% to 83% of all cases, and in 74% to 86% in at least 7 of the 9 years.
2. **Right for calm and wild stocks**: 74% to 86% in each fifth of the day's cases by width.
3. **Sharper than `ours` and than `ours, same cases`**: by month, their pinball loss less that of `both`: `ranked_lists.interval`, blocks 3, 6 and 12 months, 10,000 draws, seed 20270701, points 0.4% and 99.6%, above 0; and above 0 in both halves (to June 2020, from July 2020).
4. **Worth a second source**: the loss at least 1% below that of `ours`.

Described: the same figures for `options` and `options as they come`; the day's cases cut into five by the options' expected size over ours, and how often each range was right in each fifth (does a large gap mean something?); March 2020; width; the learnt weights.

## What follows
- PASSED at a horizon: for stocks with options the app shows the joint range there, made each morning and stored before the open under its own version, counted forward beside the old one. Stocks without options keep PREREG17's range. The options' line on the company page says what was found.
- NOT PASSED: the range stays as it is and the options' range stays a described line beside it, with the result. Not tried again on these years with other inputs.
- No direction, list, score or stop follows from it either way.

## What was seen before
The moves of these years and PREREG17's result on them (inside 79.9 / 79.8 / 79.6%). Of options only 24 December 2026: 215 stocks, the options' width 0.94 times ours in the middle. No option figure of the judged years.

## Limits
Closing prices of options and stock need not be of the same minute. Few strikes traded in the early years. Stocks with options are the larger ones. In a crash the strikes near the new price may not trade: such cases are missing for all ranges alike, counted.

## Before the look
`--check`: sessions without an option figure, stocks with a figure by year and by days to expiry, symbols nobody knows, the figure against the stock's own past move. No outcome. The look is taken only if every year from 2016 has a figure for at least 100 stocks on a usual day and at most 1% of the sessions from 2016 have none.

## v1.1 (27 Dec 2026, 06:30, before any result; figures of September 2012 to September 2013 had been read, for learning only)
v1 allowed no session without a file. The exchange itself has none for 9 October 2013 (it answers "not found"). A look at every session of these years (counts only) found one more, 30 March 2021, and no other fault that lasts. Such a session is named in the log and left out for all ranges alike; at most 1% of the judged sessions, or there is no look. Any other answer than the file or "not found" still stops the reading.

## The check, 27 December 2026, 08:52 IST (run 52049937268), before the look
3,052 sessions. Without a file at the exchange: 9 October 2013 and 30 March 2021, so one of the judged sessions. September 2012 has no figures because the range itself first needs a year of prices. 135 to 193 stocks on a usual day from 2016, fewest 41 (25 March 2020). One unknown symbol, TATAMTRDVR. `ready`: true.

## Result, 27 December 2026, 09:00 IST (one look, run 52050243939)
**NOT PASSED at any horizon.** 108 months, 163 stocks a day, about 364,000 cases each.

| | next session | 5 sessions | 20 sessions |
|---|---|---|---|
| Inside, `both` (it says 80%) | 81.0% | 80.7% | 80.5% |
| 1. Right as often as it says | yes | yes | yes |
| 2. Narrowest to widest fifth | 80.7 to 81.3% | 80.1 to 81.3% | 79.8 to 81.3% |
| 3. Loss below `ours`, both halves and interval above 0 | yes | yes | no: interval includes 0, later half below 0 |
| 3. Loss below `ours, same cases`, the same | yes | yes | no |
| 4. Loss at least 1% below `ours` | **no: 0.908%** | **no: 0.997%** | **no: 0.246%** |

Described, not judged:

| | next session | 5 sessions | 20 sessions |
|---|---|---|---|
| Inside: ours / options learnt / options as they come | 79.9 / 81.2 / 86.7% | 80.9 / 80.9 / 85.6% | 80.8 / 80.5 / 83.9% |
| Usual width: ours / both / options as they come | 4.5 / 4.6 / 5.5% | 10.9 / 10.8 / 12.4% | 22.6 / 22.5 / 24.8% |
| Ours inside, where options expected least / most beside ours (fifths) | 85.1 / 74.0% | 85.5 / 74.9% | 84.0 / 77.0% |
| `both` inside, the same fifths | 81.4 / 80.5% | 80.2 / 80.8% | 80.1 / 81.3% |
| March 2020: ours / both / options as they come | 58 / 65 / 71% | 41 / 48 / 56% | 47 / 54 / 65% |

Reading: option prices do know something that past moves do not, for a day and a week, in both halves of the years. It is worth less than the 1% asked beforehand, at 5 sessions by three thousandths of a percent. The bar was fixed before the look and is not moved. The options' own range is too wide: it held 84 to 87% instead of 80%. The gap between the two means something: where options expected the most beside ours, ours held only 74 to 77%.

What follows, as registered: the range stays as it is; the options' range stays a described line beside it, which now says the above; not tried again on these years.
