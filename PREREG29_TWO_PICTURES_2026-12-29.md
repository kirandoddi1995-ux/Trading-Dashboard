# PREREG29: the two trading pictures of 28 December 2026, and the hours of the day
Fixed 29 December 2026, before any result. Program: `picture_lab.py` (`prereg29-v1`). The owner was sent three pictures; two hold trading rules, one a table of the "best trading times".

## Question
Would trading these two pictures have earned after costs on the 100 most traded F&O stocks, bought and sold short, within the day?

## Data
One-minute bars from Upstox, 3 January 2022 to 31 January 2025 (37 months, the period PREREG24 read; later months stay closed). The 100 F&O stocks traded most today: some were smaller then, which rather flatters. A session with more than `alert_rule_study.MISSING` minutes missing is left out. After a jump of more than 20% overnight the candles begin anew.

## What the pictures leave open, and how it is fixed here
Common: a turning point is a candle higher (lower) than 2 candles on each side, known 2 candles later, never before. A sale is the same rule upside down. Signals from 9:30 to 14:30, entry at the opening price one minute after the candle's end, the first signal of a rule and stock each day that can be entered, out at the stop, at the target or at 15:10; stop before target in the same minute. No trade when the stop is nearer than 0.2% or farther than 3%. Cost 0.20% for both ways, as in PREREG8.

**Picture 1, "9, 15 EMA + liquidity sweep" (5-minute candles; the picture names none).** Two newest known bottoms within 60 candles and 0.15% of each other; a candle dips under both and it or the next closes above; within 40 candles the 9 average crosses above the 15 average and a close is above the last top known before the dip; within 12 more candles the low touches the 9 average and the close is above the 15 average. Each dip is followed for itself; of two that end in the same candle the newer counts. Stop: lowest low since the candle that closed above the top. Target: 4 times the risk, as drawn.

**Picture 2, "How to analyze" (4 hours, 1 hour, 15 minutes).** Candles begin at 9:15 each day; the last one of a day is shorter. 4 hours: the last two tops and the last two bottoms both rise. 1 hour: the newest break of a known top or bottom was upwards, on more volume than the 20 candles before it had on average. It left a zone: the newest gap between three candles of the way up ("fair value gap"), or else the last falling candle before it ("order block"); at most 35 candles old, no close below it since. If the newest break was downwards, on less volume, or left nothing behind, there is no zone. 15 minutes: the low reaches the zone, the close is above it and above the high of the candle before. Stop: the lower of the zone's bottom and that candle's low. Target: the highest price since the break up to that moment, at least as far away as the stop. One trade a zone; a signal that is not traded does not use it up.

## Judged, once
For each rule the mean result of its trades of a month, after cost; 37 months. **TOO FEW**: a month with under 20 trades; the rule is not judged. **CANDIDATE** needs both:
1. the chance that the better of the rules judged, if all were worth nothing, looks this good is at most **0.0098%** (0.05 / 2^9, the lab's ninth part of the shared error; `test_lab.chance_of_luck`, 200,000 draws);
2. above 0 to June 2023 and from July 2023.
**NOT SHOWN**: anything else, and closed on these years.

## Described only
Before cost; the same trades entered **one candle later** (taken from the "Critic" of Carm1ne6/quant-desk-24-7: a result that hangs on one candle is no result); the same moments with the side drawn by lot; share with a gain; bought and sold; years.

**The hours, no test:** for the windows of the third picture (9:15, 9:45, 11:00, 12:00, 13:00, 14:00, 15:00 to 15:30): mean size of the move, size for the length of the window, share of the day's volume, and how far the price went on in the direction the day had until then (first window: of the night).

## What follows
Candidate: the same rules forward with pretend money first. Not shown: said in the app under what was tested. The hours stand in the app as a description. No real money in any case.

## Not taken
The library joshyattridge/smart-money-concepts marks a turning point at the candle itself with the help of candles that come after it (`shift(-n)`). A test on its marks knows the future; none of its code is used.

## Before the look
`--check` counts the trades of November 2024 to January 2025, without a result. Nothing is changed after it but a plain mistake of the program, and that is written here.

Before the first run the program was brought into line with these rules in nine places a reviewer had found (29 December, PR 355), among them the start of the stop and the close above the zone; the sentences on dips, on a break without a zone and on signals that are not traded were added then.

---
# The look, 29 December 2026, 01:45 IST
Run 52363108942, once; the check before it: run 52361836894. 99 stocks, 72,149 stock days, no month unread.

**Picture 1, 9/15 averages and sweep: NOT SHOWN.** 8,605 trades. Before cost +0.015% a trade, after 0.20% cost **-0.185%** in the mean month (t -19.9; to June 2023 -0.198, later -0.172). The same moments with the side drawn by lot made +0.024%, one candle later +0.016%. 30.6% of the trades gained after cost. Bought +0.005%, sold +0.026%. Years before cost: 2022 +0.030, 2023 -0.009, 2024 +0.027, January 2025 -0.012.

**Picture 2, 4 hours, 1 hour, 15 minutes: TOO FEW.** 1,317 trades, in one month only 12; 20 were asked for each. Not judged, and no result was printed.

**The hours, described (all stock days):**

| window | mean size of the move | share of volume | went on in the direction so far | by |
|---|---|---|---|---|
| 09:15-09:45 | 0.82% | 16.5% | 44.3% (of the night's gap) | -0.089% |
| 09:45-11:00 | 0.61% | 19.0% | 49.7% | +0.004% |
| 11:00-12:00 | 0.41% | 11.6% | 50.0% | +0.012% |
| 12:00-13:00 | 0.38% | 10.8% | 50.2% | +0.006% |
| 13:00-14:00 | 0.37% | 10.9% | 50.3% | +0.005% |
| 14:00-15:00 | 0.42% | 14.1% | 51.3% | +0.025% |
| 15:00-15:30 | 0.36% | 17.2% | 49.3% | +0.003% |

The shares that went on leave out windows without a move and days that stood exactly at their start; the first window also leaves out the first day of each stretch, whose night is not known.

The third picture is right on size and volume: fast at the open, quiet from 11 to 2, busy at the end. It is wrong on direction: no window "goes on" noticeably more often than half of the time. The night's gap is given back a little in the first half hour, by less than half of what a trade costs, and counted from an opening price nobody can be sure to get.
