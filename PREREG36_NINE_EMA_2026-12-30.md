# PREREG36: the 9 EMA with price action, 90 ways
Fixed 30 December 2026, before any result. Program: `ema_lab.py` (`prereg36-v1`). Asked for by the owner: "test with 9EMA + price action strategy on multiple stocks in different ways completely not partially".

## What was tested before
PREREG29: a sweep of two lows, a cross of the 9 and 15 averages and a pull back to the 9 (5 minutes, 99 stocks): not shown. PREREG8: candles alone. PREREG34: the 20 and 50 day averages. The usual 9 EMA setups were never tested by themselves.

## Data
One-minute bars from Upstox, 3 January 2022 to 31 January 2025 (37 months; later months stay closed), of all stocks with futures and options today that have a usual traded value, about 210. Companies that lost their contracts since are missing, which flatters: a "no" is safe, a "yes" only a candidate. These months were read by earlier tests with other rules; the level below pays for that. Sessions with more than 5 minutes missing are left out; after a jump of more than 20% overnight the candles begin anew.

## The rules: 6 entries x 3 exits x 5 candles = 90
The average is the exponential one of 9 closes and runs on from day to day; the first 50 candles of a stretch give no signal, so that the averages mean something. Bought as written; sold short is the same upside down. "Touch" = the average is higher than three candles ago, the candle before closed above it, this candle's low reaches it, and it closes above the average and above its own open.

| Entry | At the close of a candle |
|---|---|
| 1 touch | a touch |
| 2 touch and candle | a touch that is also an engulfing candle (its body covers the red body before it), a hammer (lower shadow at least twice the body, upper one no longer than the body), or closes above the high of the candle before |
| 3 touch in a trend | a touch with the 9 average above the 21, the 21 above the 50, and (within the day) the price above the day's average price VWAP |
| 4 cross | the close goes from below to above the average, closing above its own open and above the high of the candle before |
| 5 break and return | a touch within 12 candles after a close broke the last known top (a high above two candles on each side, known two candles later) |
| 6 turn | the candle before stood wholly below the average, and this one closes above that candle's high |

**Stop**: the lower low of the last two candles. **Exits**: A at twice the risk; B when a candle closes on the other side of the average; C at the end. All leave at the stop first.

**Within the day** (3, 5, 15 and 60 minutes): signals from 9:30 to 14:30, entered at the opening price one minute after the candle's end; the first signal of a version and stock each day that can be entered; the end is 15:10; stop between 0.2% and 3% away; stop before target in the same minute; a minute that opens beyond the stop is left there. Cost 0.20% for both ways.

**Daily candles**: entered at the next day's opening price, held up to 20 sessions, one trade a stock at a time; B leaves at the open after the close; stop between 0.5% and 12% away; a day that opens beyond the stop is left there. Cost 0.40% for both ways. What the average of all these stocks did over the same days is taken off (added for a short sale), so that a rising market is no merit. A trade needs 21 further sessions of data. Because of these and of the first 50 days, the daily versions are counted and judged on the 33 months from April 2022 to December 2024.

## Judged, once
The 72 versions within the day together (37 months), and the 18 daily ones together (33 months), each group with half of the lab's part. The mean result of a month's trades after cost (month of the entry). **TOO FEW**: a month under 20 trades; that version is not judged. **CANDIDATE** needs all of:
1. chance that the best of the group's judged versions, if all were worth nothing, looks this good at most **0.00004%** (0.05 / 2^16 / 2; `test_lab.chance_of_luck`, 3,000,000 draws). Part 16 of the lab's error budget;
2. above 0 to June 2023 and from July 2023;
3. the critic, above 0 each: entered one candle later (daily: one day); twice the cost; the average of 5 and of 14 closes in place of 9; without the stock that gave most; without the best 5% of the months.

**NOT SHOWN**: anything else, and closed on these years.

## Described only, for every version
Trades, before cost, share with a gain after cost, bought and sold, each year, share of the stocks with a gain, the same moments with the side drawn by lot, and the averages of 5 and 14. From this table no version may be picked and called good: with 90 of them some look good by luck.

## What follows
Candidate: forward with pretend money first. Not shown: said in the app under what was tested. No real money in any case.

## Before the look
`--check` counts stocks and trades of November 2024 to January 2025, no result. Nothing is changed after it but a plain mistake of the program, and that is written here. Outside market hours only.

Before the first run the program was corrected in eight places reviewers had found (PR 393), among them the months of the daily versions, the full day for a held trade, and the exit of a trade entered one candle later. On invented random prices (160 stocks of 250 days, 30 steps a minute) the first version gave a mean t of -0.14 over the 90 versions, spread 0.92: it makes no gain out of nothing. The corrected one: -0.15 and 0.92.

---
# The look, 30 December 2026 (run 52730684884, once)
214 stocks, 154,868 stock days, no month unread. **All 90 versions NOT SHOWN**, closed on these years.

| | trades | before cost, % a trade (every trade alike) | after cost, % (every month alike, so not simply the first less the cost) | trades with a gain after cost |
|---|---|---|---|---|
| 72 within the day | 8.67 million | -0.009 to +0.037 | -0.209 to -0.163 | 15 to 38% |
| 18 on daily candles, against the average stock | 156,000 | -0.179 to +0.172 | -0.568 to -0.226 | 30 to 40% |

Within the day not one version made as much as half of the cheapest cost we measured (0.10% a trade).

**Can the program find a pattern at all?** Checked on 31 December 2026 (invented prices only): a gain of 0.3% hidden in the hour after a touch was found (t 19.7 after cost, the 15-minute touches on top), one of 0.6% too (t 63), and with nothing hidden none of the 72 was above zero. 13,719 trades worked out a second time by a plain loop were the same to the last digit.
